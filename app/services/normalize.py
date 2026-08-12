"""
Normalization engine.

Produces a canonical form of an email address used for deduplication
and downstream analysis, WITHOUT mutating the value the user actually
gets back in their report — `original_email` is always preserved
alongside `normalized_email`.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class NormalizedEmail:
    original: str
    normalized: str
    local_part: str
    domain: str
    is_empty: bool
    had_whitespace: bool


def normalize_email(raw: object) -> NormalizedEmail:
    """Never raises. Malformed/empty input becomes is_empty=True rather
    than corrupting or silently dropping the record."""
    if raw is None:
        return NormalizedEmail("", "", "", "", True, False)

    original = str(raw)
    stripped = original.strip()
    had_whitespace = stripped != original

    if not stripped:
        return NormalizedEmail(original, "", "", "", True, had_whitespace)

    # Normalize unicode (NFKC) so visually-identical addresses collapse,
    # then lowercase for canonical comparison. We keep `original` as-is
    # for reporting.
    try:
        canon = unicodedata.normalize("NFKC", stripped)
    except Exception:
        canon = stripped

    canon = canon.lower()

    if "@" not in canon:
        return NormalizedEmail(original, canon, "", "", False, had_whitespace)

    local_part, _, domain = canon.rpartition("@")
    domain = domain.strip().rstrip(".")  # trailing-dot FQDN artifacts

    normalized = f"{local_part}@{domain}" if local_part and domain else canon

    return NormalizedEmail(
        original=original,
        normalized=normalized,
        local_part=local_part,
        domain=domain,
        is_empty=False,
        had_whitespace=had_whitespace,
    )
