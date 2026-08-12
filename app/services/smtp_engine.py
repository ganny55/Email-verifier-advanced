"""
SMTP-level verification engine (v2).

Performs a conservative SMTP *protocol* probe: connect to the domain's
MX host, HELO/EHLO, MAIL FROM, RCPT TO — then QUIT without ever sending
a DATA payload, so no message is actually delivered to the mailbox.
This is the same connect/RCPT technique any MTA uses to decide whether
to accept a message; it does not "spam-check" or deliver mail.

v2 changes over the original engine:
  - Retries each MX host with exponential backoff (network.smtp_max_retries,
    smtp_backoff_base_seconds, smtp_backoff_max_seconds) before falling
    back to the next MX host in priority order.
  - Distinguishes SMTP_BLOCKED (provider/network-level restriction — rate
    limiting, IP reputation, policy) from SMTP_REJECTED (server explicitly
    says the mailbox doesn't exist) by matching response text against
    network.blocked_response_keywords. This is what stops a blocked
    verifying-server IP from producing false INVALID results.
  - Distinguishes greylisting specifically within SMTP_TEMPORARY_FAILURE
    via network.greylist_response_keywords, for a clearer report reason.
  - Runs every connection through app.services.rate_limiter.domain_limiter
    so one large domain in a batch can't be hammered, and so the same
    per-domain politeness budget is shared between real-address probes
    and catch-all probes.

Every response is interpreted conservatively: a 250 on RCPT TO means
"the server currently accepts mail for this address" — it does NOT
prove a human owns the mailbox, and catch-all servers will 250 anything
(handled by catch_all_engine.py + classifier.py, which never let a
catch-all domain reach VALID).

Gated by network.smtp_enabled in rules.yaml (default: true as of v2).
When disabled — or when outbound :25 is blocked by the host/network,
which shows up as connection timeouts/refusals — `verify_mailbox`
returns SMTP_UNAVAILABLE / SMTP_TIMEOUT rather than ever silently
treating "couldn't check" as "invalid". See classifier.py: SMTP_UNAVAILABLE
and SMTP_TIMEOUT both route to UNKNOWN, never INVALID, when nothing else
disqualifies the address.
"""
from __future__ import annotations

import re
import smtplib
import socket
import time
from dataclasses import dataclass

from app.config import get_rules
from app.services.rate_limiter import domain_limiter

# Recognized statuses:
#   SMTP_ACCEPTED           - 250 on RCPT TO
#   SMTP_REJECTED            - 5xx, definitively "no such user" (no blocked-keyword match)
#   SMTP_BLOCKED              - 4xx/5xx response text matches a provider/network-restriction
#                                pattern (rate limit, IP reputation, policy) — NOT a
#                                statement that the mailbox doesn't exist
#   SMTP_TEMPORARY_FAILURE    - 4xx without a blocked-keyword match (incl. greylisting)
#   SMTP_TIMEOUT               - connection/response exceeded the configured timeout
#   SMTP_UNCERTAIN              - connected but got an unrecognized/unexpected response
#   SMTP_UNAVAILABLE            - SMTP verification is disabled, or no MX host to probe


@dataclass(frozen=True)
class SmtpResult:
    status: str
    code: int | None
    detail: str
    host_tried: str | None = None


def _cfg():
    return get_rules()["network"]


def _matches_any(text: str, keywords: list[str]) -> bool:
    text_low = text.lower()
    return any(kw.lower() in text_low for kw in keywords)


def _classify_response(code: int, message: str, cfg: dict) -> tuple[str, str]:
    """Returns (status, detail) for a completed RCPT TO response."""
    blocked_kw = cfg.get("blocked_response_keywords", [])
    greylist_kw = cfg.get("greylist_response_keywords", [])

    if code == 250:
        return "SMTP_ACCEPTED", f"Server accepted RCPT TO ({code}): {message}"

    if code in (421, 450, 451, 452):
        if _matches_any(message, blocked_kw):
            return "SMTP_BLOCKED", f"Provider/network restriction detected ({code}): {message}"
        if _matches_any(message, greylist_kw):
            return "SMTP_TEMPORARY_FAILURE", f"Greylisted — retry later ({code}): {message}"
        return "SMTP_TEMPORARY_FAILURE", f"Temporary failure ({code}): {message}"

    if code in (550, 551, 552, 553, 554):
        if _matches_any(message, blocked_kw):
            return "SMTP_BLOCKED", f"Provider/network restriction detected ({code}): {message}"
        return "SMTP_REJECTED", f"Server rejected RCPT TO ({code}): {message}"

    return "SMTP_UNCERTAIN", f"Unrecognized response ({code}): {message}"


def _probe_once(host: str, email: str, cfg: dict) -> SmtpResult:
    connect_timeout = float(cfg.get("smtp_connect_timeout_seconds", 6.0))
    read_timeout = float(cfg.get("smtp_timeout_seconds", 8.0))
    helo_domain = cfg.get("smtp_helo_domain", "verify.example.com")
    mail_from = cfg.get("smtp_mail_from", "verify-probe@verify.example.com")

    try:
        with smtplib.SMTP(host, 25, timeout=connect_timeout) as smtp:
            if smtp.sock is not None:
                smtp.sock.settimeout(read_timeout)

            smtp.ehlo_or_helo_if_needed()
            smtp.mail(mail_from)
            code, msg = smtp.rcpt(email)
            detail_text = msg.decode(errors="replace") if isinstance(msg, bytes) else str(msg)
            try:
                smtp.quit()
            except Exception:
                pass

            status, detail = _classify_response(code, detail_text, cfg)
            return SmtpResult(status, code, detail, host_tried=host)

    except socket.timeout:
        return SmtpResult("SMTP_TIMEOUT", None, f"Timed out connecting/talking to {host}.", host_tried=host)
    except smtplib.SMTPResponseException as e:
        detail_text = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        status, detail = _classify_response(e.smtp_code, detail_text, cfg)
        return SmtpResult(status, e.smtp_code, detail, host_tried=host)
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, ConnectionRefusedError, OSError) as e:
        return SmtpResult("SMTP_UNCERTAIN", None, f"Could not establish SMTP session with {host}: {e}", host_tried=host)
    except Exception as e:  # noqa: BLE001 — never let one bad host break the batch
        return SmtpResult("SMTP_UNCERTAIN", None, f"Unexpected SMTP probe error on {host}: {e}", host_tried=host)


def _probe_with_retry(host: str, email: str, cfg: dict) -> SmtpResult:
    max_retries = int(cfg.get("smtp_max_retries", 2))
    backoff_base = float(cfg.get("smtp_backoff_base_seconds", 1.5))
    backoff_max = float(cfg.get("smtp_backoff_max_seconds", 20.0))

    last: SmtpResult | None = None
    for attempt in range(max_retries + 1):
        result = _probe_once(host, email, cfg)
        last = result

        # Only timeouts / uncertain connection-level errors are worth retrying —
        # a definitive ACCEPTED/REJECTED/BLOCKED response never needs a retry.
        if result.status not in ("SMTP_TIMEOUT", "SMTP_UNCERTAIN"):
            return result

        if attempt < max_retries:
            sleep_for = min(backoff_base * (2**attempt), backoff_max)
            time.sleep(sleep_for)

    return last  # type: ignore[return-value]


def verify_mailbox(email: str, mx_hosts: list[str]) -> SmtpResult:
    cfg = _cfg()
    if not cfg.get("smtp_enabled", True):
        return SmtpResult("SMTP_UNAVAILABLE", None, "SMTP verification disabled in this environment (network.smtp_enabled=false).")

    if not mx_hosts:
        return SmtpResult("SMTP_UNCERTAIN", None, "No MX hosts to probe.")

    domain = email.rsplit("@", 1)[-1] if "@" in email else (mx_hosts[0] if mx_hosts else "unknown")
    hosts_to_try = mx_hosts[: max(1, int(cfg.get("smtp_mx_hosts_to_try", 2)))]

    last_result: SmtpResult | None = None
    for host in hosts_to_try:
        with domain_limiter.acquire(domain):
            result = _probe_with_retry(host, email, cfg)
        last_result = result

        # A definitive/conclusive result from any MX host is final — don't
        # keep trying other hosts once we have a real answer.
        if result.status in ("SMTP_ACCEPTED", "SMTP_REJECTED", "SMTP_BLOCKED", "SMTP_TEMPORARY_FAILURE"):
            return result

    return last_result or SmtpResult("SMTP_UNCERTAIN", None, "Could not complete SMTP probe against any MX host.")
