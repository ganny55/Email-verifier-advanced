"""
DNS / MX engine.

Resolves MX records for a domain with a bounded timeout and a
process-local TTL cache (per requirement #6 and #29 — DNS results are
cacheable but must not be cached indefinitely).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import RLock

import dns.exception
import dns.resolver

from app.config import get_rules

_lock = RLock()
_cache: dict[str, tuple[float, "MxResult"]] = {}


@dataclass(frozen=True)
class MxResult:
    status: str  # MX_FOUND | MX_NOT_FOUND | DNS_ERROR | DNS_TIMEOUT | DOMAIN_INVALID
    hosts: list[str] = field(default_factory=list)
    detail: str = ""


def _ttl_seconds() -> int:
    return int(get_rules()["network"]["dns_cache_ttl_seconds"])


def _timeout() -> float:
    return float(get_rules()["network"]["dns_timeout_seconds"])


def resolve_mx(domain: str) -> MxResult:
    if not domain or "." not in domain:
        return MxResult("DOMAIN_INVALID", [], "Domain has no valid structure.")

    now = time.time()
    with _lock:
        cached = _cache.get(domain)
        if cached and now - cached[0] < _ttl_seconds():
            return cached[1]

    timeout = _timeout()
    resolver = dns.resolver.Resolver()
    resolver.timeout = timeout
    resolver.lifetime = timeout

    result: MxResult
    try:
        answers = resolver.resolve(domain, "MX")
        hosts = sorted(
            (str(r.exchange).rstrip(".") for r in answers),
            key=lambda h: h,
        )
        result = MxResult("MX_FOUND", hosts, f"{len(hosts)} MX host(s) found.")
    except dns.resolver.NXDOMAIN:
        result = MxResult("DOMAIN_INVALID", [], "Domain does not exist (NXDOMAIN).")
    except dns.resolver.NoAnswer:
        # Fall back: some domains (rare, non-compliant) accept mail via A record.
        try:
            resolver.resolve(domain, "A")
            result = MxResult(
                "MX_NOT_FOUND", [], "No MX record; domain has an A record (fallback, non-standard)."
            )
        except Exception:
            result = MxResult("MX_NOT_FOUND", [], "No MX record and no A-record fallback.")
    except dns.exception.Timeout:
        result = MxResult("DNS_TIMEOUT", [], f"DNS lookup exceeded {timeout}s timeout.")
    except Exception as e:  # noqa: BLE001 - never let one bad domain kill a batch
        result = MxResult("DNS_ERROR", [], f"DNS resolution error: {e}")

    with _lock:
        _cache[domain] = (now, result)
    return result


def clear_cache() -> None:
    with _lock:
        _cache.clear()
