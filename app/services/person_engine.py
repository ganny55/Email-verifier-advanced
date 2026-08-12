"""
Person-like email engine.

Produces a PERSON_LIKELIHOOD_SCORE (0-100) via a weighted-signal model.
This NEVER asserts identity — it only estimates how much the local-part
*resembles* a human first/last-name pattern versus a role, generic,
test, or random-string pattern. See app/services/classifier.py and the
project README for the identity-claim disclaimer that must accompany
every use of this score.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.config import get_rules
from app.rules import lists
from app.services.generic_engine import GenericResult, _digit_run_length, _has_low_vowel_ratio, _looks_like_keyboard_walk

_SEPARATORS = re.compile(r"[._+\-]")


@dataclass(frozen=True)
class PersonResult:
    score: float
    band: str  # LOW | MEDIUM | HIGH | VERY_HIGH
    signals: list[str]


def _band(score: float, thresholds: dict) -> str:
    if score <= thresholds["low"]:
        return "LOW"
    if score <= thresholds["medium"]:
        return "MEDIUM"
    if score <= thresholds["high"]:
        return "HIGH"
    return "VERY_HIGH"


def score_person_likelihood(
    local_part: str,
    role_status: str,
    generic_result: GenericResult,
) -> PersonResult:
    rules = get_rules()["scoring"]["person_likelihood"]
    weights = rules["weights"]
    thresholds = rules["thresholds"]

    local = (local_part or "").lower().strip()
    signals: list[str] = []
    score = 0.0

    if not local:
        return PersonResult(0.0, "LOW", ["Empty local-part."])

    tokens = [t for t in _SEPARATORS.split(local) if t]
    first_names = lists.first_name_hints()
    surnames = lists.surname_hints()

    # --- positive signals ---
    has_separator = bool(_SEPARATORS.search(local)) and len(tokens) >= 2
    if has_separator:
        alpha_tokens = [t for t in tokens if t.isalpha() and 2 <= len(t) <= 15]
        if len(alpha_tokens) >= 2:
            score += weights["has_separator_firstname_lastname"]
            signals.append("Separator-delimited multi-token local-part resembles firstname.lastname.")

    matched_first = next((t for t in tokens if t in first_names), None)
    if not matched_first and local in first_names:
        matched_first = local
    if matched_first:
        score += weights["matches_known_first_name"]
        signals.append(f"Token '{matched_first}' matches a common first-name pattern.")

    matched_surname = next((t for t in tokens if t in surnames), None)
    if matched_surname:
        score += weights["matches_known_surname"]
        signals.append(f"Token '{matched_surname}' matches a common surname pattern.")

    # concatenated name-like: no separators, but a known first name is a
    # leading substring of the local part (e.g. "johnsmith")
    if not has_separator:
        for fn in first_names:
            if len(fn) >= 3 and local.startswith(fn) and len(local) > len(fn) + 1:
                score += weights["concatenated_name_like"]
                signals.append(f"Local-part starts with common first-name pattern '{fn}' (concatenated form).")
                break

    alpha_tokens_all = [t for t in (tokens or [local]) if t.isalpha()]
    if alpha_tokens_all and all(2 <= len(t) <= 15 for t in alpha_tokens_all):
        score += weights["reasonable_token_length"]
        signals.append("Token length(s) fall within a typical human-name range.")

    trailing_digits = re.search(r"(\d{1,2})$", local)
    if trailing_digits and not re.search(r"\d{3,}$", local):
        score += weights["has_trailing_number_1_to_2_digits"]
        signals.append("Short trailing digit suffix (common for disambiguating personal accounts).")

    # --- negative signals ---
    if role_status == "ROLE_BASED":
        score += weights["penalty_role_term_present"]
        signals.append("Local-part matched a role-based term (strong negative signal).")

    if generic_result.status == "GENERIC":
        score += weights["penalty_generic_term_present"]
        signals.append("Local-part matched a generic term (strong negative signal).")
    elif generic_result.status == "TEST":
        score += weights["penalty_test_term_present"]
        signals.append("Local-part matched a test-account term (strong negative signal).")
    elif generic_result.status == "PLACEHOLDER":
        score += weights["penalty_placeholder_term_present"]
        signals.append("Local-part matched a placeholder term (strong negative signal).")

    if _looks_like_keyboard_walk(local) or _has_low_vowel_ratio(local):
        score += weights["penalty_random_string_heuristic"]
        signals.append("Random-string heuristics triggered (keyboard-walk or low vowel ratio).")

    if _digit_run_length(local) >= 5:
        score += weights["penalty_excessive_digits"]
        signals.append("Excessive consecutive digits reduce person-likelihood.")

    if len(local) <= 1:
        score += weights["penalty_single_char_local_part"]
        signals.append("Single-character local-part is atypical for a personal address.")

    score = max(0.0, min(100.0, score))
    return PersonResult(score=round(score, 1), band=_band(score, thresholds), signals=signals)
