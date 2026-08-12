"""
Syntax engine — uses the `email-validator` library (RFC-aware, not a
hand-rolled regex) to determine structural validity and to normalize
punycode/IDN domains.
"""
from __future__ import annotations

from dataclasses import dataclass

from email_validator import EmailNotValidError, validate_email


@dataclass(frozen=True)
class SyntaxResult:
    status: str  # VALID_FORMAT | INVALID
    reason: str
    ascii_domain: str | None = None


def check_syntax(email: str) -> SyntaxResult:
    if not email or "@" not in email:
        return SyntaxResult("INVALID", "Missing '@' or empty local-part/domain.")

    try:
        result = validate_email(
            email,
            check_deliverability=False,  # DNS/MX is a separate, cacheable engine step
            allow_smtputf8=True,
        )
        return SyntaxResult("VALID_FORMAT", "Well-formed per RFC 5321/5322 syntax rules.", result.ascii_email.split("@")[1])
    except EmailNotValidError as e:
        return SyntaxResult("INVALID", str(e))
