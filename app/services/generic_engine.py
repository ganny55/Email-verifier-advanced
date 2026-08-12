from __future__ import annotations

import re
from dataclasses import dataclass

from app.rules import lists

_SEPARATORS = re.compile(r"[._+\-]")
_KEYBOARD_ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890"]


@dataclass(frozen=True)
class GenericResult:
    status: str  # GENERIC | TEST | PLACEHOLDER | NOT_GENERIC
    reason: str
    matched_term: str | None
    suspicion_score: int  # 0-100, used as a negative signal by the person-scoring engine


def _tokens(local: str) -> list[str]:
    return [t for t in _SEPARATORS.split(local) if t]


def _looks_like_keyboard_walk(s: str) -> bool:
    s = s.lower()
    for row in _KEYBOARD_ROWS:
        for i in range(len(row) - 3):
            if row[i : i + 4] in s:
                return True
    return False


def _digit_run_length(s: str) -> int:
    runs = re.findall(r"\d+", s)
    return max((len(r) for r in runs), default=0)


def _has_low_vowel_ratio(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 4:
        return False
    vowels = sum(1 for c in letters if c in "aeiou")
    return (vowels / len(letters)) < 0.15


def _is_repeated_char(s: str) -> bool:
    core = re.sub(r"\d", "", s)
    return len(core) >= 4 and len(set(core)) <= 1


def analyze_generic(local_part: str) -> GenericResult:
    local = (local_part or "").lower().strip()
    if not local:
        return GenericResult("NOT_GENERIC", "No local-part to evaluate.", None, 0)

    tokens = _tokens(local) or [local]
    generic = lists.generic_prefixes()
    test_terms = lists.test_prefixes()
    placeholders = lists.placeholder_patterns()

    # 1. Exact / token match against configured lists (highest confidence)
    for token in tokens + [local]:
        if token in placeholders:
            return GenericResult("PLACEHOLDER", f"Local-part token '{token}' matches placeholder pattern list.", token, 90)
    for token in tokens + [local]:
        if token in test_terms:
            return GenericResult("TEST", f"Local-part token '{token}' matches test-account pattern list.", token, 90)
    for token in tokens + [local]:
        if token in generic:
            return GenericResult("GENERIC", f"Local-part token '{token}' matches generic/placeholder-like list.", token, 85)

    # 2. Prefix match with trailing digits, e.g. "test123", "demo01"
    stripped = re.sub(r"\d+$", "", local)
    if stripped and stripped != local:
        if stripped in test_terms:
            return GenericResult("TEST", f"Local-part is test token '{stripped}' with trailing digits.", stripped, 85)
        if stripped in generic:
            return GenericResult("GENERIC", f"Local-part is generic token '{stripped}' with trailing digits.", stripped, 80)
        if stripped in placeholders:
            return GenericResult("PLACEHOLDER", f"Local-part is placeholder token '{stripped}' with trailing digits.", stripped, 85)

    # 3. Heuristic scoring for patterns not on any explicit list
    score = 0
    reasons = []
    if _looks_like_keyboard_walk(local):
        score += 45
        reasons.append("keyboard-walk pattern (e.g. qwerty-style sequence)")
    if _is_repeated_char(local):
        score += 40
        reasons.append("repeated-character pattern (e.g. 'aaaaaa')")
    if _digit_run_length(local) >= 5:
        score += 25
        reasons.append("long numeric run")
    if _has_low_vowel_ratio(local):
        score += 20
        reasons.append("very low vowel ratio (random-string-like)")
    if len(local) <= 2:
        score += 20
        reasons.append("extremely short local-part")

    if score >= 60:
        return GenericResult(
            "PLACEHOLDER",
            "Heuristic scoring flagged local-part as random/placeholder-like: " + ", ".join(reasons) + ".",
            None,
            min(score, 100),
        )
    if score >= 35:
        return GenericResult(
            "GENERIC",
            "Heuristic scoring flagged local-part as likely generic: " + ", ".join(reasons) + ".",
            None,
            min(score, 100),
        )

    return GenericResult("NOT_GENERIC", "No generic/test/placeholder signals detected.", None, score)
