from __future__ import annotations

from app.rules import lists


def is_disposable(domain: str) -> tuple[str, str]:
    """Returns (status, reason). Checks the exact domain and, since
    disposable providers often use subdomains of a known base domain,
    also checks registrable-domain suffixes."""
    domain = (domain or "").lower().strip()
    if not domain:
        return "UNKNOWN", "No domain to evaluate."

    known = lists.disposable_domains()
    if domain in known:
        return "DISPOSABLE", f"Domain '{domain}' matches known disposable-email provider list."

    parts = domain.split(".")
    for i in range(1, len(parts) - 1):
        suffix = ".".join(parts[i:])
        if suffix in known:
            return "DISPOSABLE", f"Domain '{domain}' is a subdomain of known disposable provider '{suffix}'."

    return "NOT_DISPOSABLE", "No match in disposable-domain list."
