from __future__ import annotations

import re

from app.rules import lists

_SEPARATORS = re.compile(r"[._+\-]")


def check_role(local_part: str) -> tuple[str, str, str | None]:
    """Returns (status, reason, matched_prefix)."""
    local = (local_part or "").lower().strip()
    if not local:
        return "UNKNOWN", "No local-part to evaluate.", None

    roles = lists.role_prefixes()

    # Exact match
    if local in roles:
        return "ROLE_BASED", f"Local-part matches configured organizational role: '{local}'.", local

    # Pattern match: role prefix followed by separator/department/number
    # e.g. "support-team", "info2", "hr.department", "sales_uk"
    tokens = [t for t in _SEPARATORS.split(local) if t]
    if tokens and tokens[0] in roles:
        return "ROLE_BASED", f"Local-part starts with configured role token: '{tokens[0]}'.", tokens[0]

    # Bare prefix + digits, e.g. "info2", "sales01"
    stripped_digits = re.sub(r"\d+$", "", local)
    if stripped_digits in roles and stripped_digits != local:
        return "ROLE_BASED", f"Local-part is role token '{stripped_digits}' with trailing digits.", stripped_digits

    return "NOT_ROLE_BASED", "No match against configured role-prefix list.", None
