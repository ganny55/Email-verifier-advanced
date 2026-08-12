"""
Provider-aware engine. Maps a domain (and, where useful, its MX hosts)
to a known mailbox-provider profile so downstream logic (SMTP engine,
catch-all engine, risk scoring) can apply provider-specific policy
instead of assuming every mail server behaves identically.
"""
from __future__ import annotations

_DOMAIN_PROVIDER_MAP = {
    "gmail.com": "Gmail",
    "googlemail.com": "Gmail",
    "outlook.com": "Microsoft",
    "hotmail.com": "Microsoft",
    "live.com": "Microsoft",
    "msn.com": "Microsoft",
    "yahoo.com": "Yahoo",
    "ymail.com": "Yahoo",
    "rocketmail.com": "Yahoo",
    "icloud.com": "Apple",
    "me.com": "Apple",
    "mac.com": "Apple",
    "zoho.com": "Zoho",
    "protonmail.com": "Proton",
    "proton.me": "Proton",
    "aol.com": "AOL",
    "gmx.com": "GMX",
    "yandex.com": "Yandex",
}

_MX_SUBSTRING_PROVIDER_MAP = {
    "google.com": "Google Workspace",
    "googlemail.com": "Google Workspace",
    "outlook.com": "Microsoft 365",
    "protection.outlook.com": "Microsoft 365",
    "mail.protection.outlook.com": "Microsoft 365",
    "pphosted.com": "Proofpoint (hosted)",
    "mimecast.com": "Mimecast (hosted)",
    "zoho.com": "Zoho",
    "cloudflare.net": "Cloudflare Email Routing",
    "amazonses.com": "Amazon SES (outbound only, not a mailbox host)",
}

# Providers known to commonly run in catch-all/accept-all mode, used as a
# weak prior by the catch-all engine (never a substitute for an actual probe).
_CATCH_ALL_PRONE_PROVIDER_HINTS = {"Proofpoint (hosted)", "Mimecast (hosted)"}


def detect_provider(domain: str, mx_hosts: list[str] | None = None) -> str:
    domain = (domain or "").lower()
    if domain in _DOMAIN_PROVIDER_MAP:
        return _DOMAIN_PROVIDER_MAP[domain]

    for host in mx_hosts or []:
        host = host.lower()
        for needle, provider in _MX_SUBSTRING_PROVIDER_MAP.items():
            if needle in host:
                return provider

    if mx_hosts:
        return "Other hosted mail"
    return "Unknown"


def is_catch_all_prone(provider: str) -> bool:
    return provider in _CATCH_ALL_PRONE_PROVIDER_HINTS
