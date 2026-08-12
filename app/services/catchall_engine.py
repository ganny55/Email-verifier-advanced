"""
Catch-all engine (v2).

Probes a domain with randomly generated, almost-certainly-nonexistent
local-parts. If the server accepts RCPT TO for all of them, the domain
is flagged CATCH_ALL. The classifier NEVER promotes a catch-all
address to VALID no matter how high its other scores are — it lands
in RISKY instead (a catch-all "accept" is not proof the specific
mailbox exists).

v2: shares the same per-domain rate limiter / concurrency budget as
smtp_engine.verify_mailbox (via that function), and reads its cache
TTL from config/rules.yaml (catch_all.cache_ttl_seconds) instead of a
hard-coded constant.
"""
from __future__ import annotations

import secrets
import string
import time
from dataclasses import dataclass
from threading import RLock

from app.config import get_rules
from app.services.smtp_engine import verify_mailbox

_lock = RLock()
_domain_cache: dict[str, tuple[float, "CatchAllResult"]] = {}


@dataclass(frozen=True)
class CatchAllResult:
    status: str  # CATCH_ALL | NOT_CATCH_ALL | UNKNOWN
    detail: str
    probes_accepted: int = 0
    probes_sent: int = 0


def _random_local_part() -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "verifyprobe-" + "".join(secrets.choice(alphabet) for _ in range(20))


def check_catch_all(domain: str, mx_hosts: list[str]) -> CatchAllResult:
    cfg = get_rules()
    if not cfg["network"].get("smtp_enabled", True):
        return CatchAllResult("UNKNOWN", "SMTP verification disabled; catch-all status cannot be probed.")

    cache_ttl = int(cfg["catch_all"].get("cache_ttl_seconds", 21600))
    now = time.time()
    with _lock:
        cached = _domain_cache.get(domain)
        if cached and now - cached[0] < cache_ttl:
            return cached[1]

    probes = int(cfg["catch_all"].get("probes_per_domain", 2))
    if not mx_hosts:
        result = CatchAllResult("UNKNOWN", "No MX hosts available to probe.")
        with _lock:
            _domain_cache[domain] = (now, result)
        return result

    accepted = 0
    inconclusive = 0
    for _ in range(probes):
        probe_email = f"{_random_local_part()}@{domain}"
        smtp_result = verify_mailbox(probe_email, mx_hosts)
        if smtp_result.status == "SMTP_ACCEPTED":
            accepted += 1
        elif smtp_result.status not in ("SMTP_REJECTED",):
            # blocked / timeout / uncertain / temp-failure on a probe doesn't
            # tell us anything definitive about catch-all behavior
            inconclusive += 1

    if accepted == probes and probes > 0:
        result = CatchAllResult(
            "CATCH_ALL", f"All {probes} random-address probes were accepted by the server.",
            probes_accepted=accepted, probes_sent=probes,
        )
    elif inconclusive == probes and probes > 0:
        result = CatchAllResult(
            "UNKNOWN", f"All {probes} catch-all probes were inconclusive (blocked/timeout/temp-failure).",
            probes_accepted=accepted, probes_sent=probes,
        )
    else:
        result = CatchAllResult(
            "NOT_CATCH_ALL", f"{accepted}/{probes} random-address probes accepted.",
            probes_accepted=accepted, probes_sent=probes,
        )

    with _lock:
        _domain_cache[domain] = (now, result)
    return result
