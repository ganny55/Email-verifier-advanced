from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

_EMAIL_COLUMN_NAME_PATTERN = re.compile(
    r"^(e[-_]?mail([-_]?address)?|mail|email[-_]?id)$", re.IGNORECASE
)
_EMAIL_VALUE_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class ParsedFile:
    dataframe: "pd.DataFrame"
    candidate_columns: list[str]
    auto_detected_column: str | None


def load_spreadsheet(path: str | Path) -> "pd.DataFrame":
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        # Read everything as string to avoid pandas silently coercing/mangling values.
        return pd.read_csv(path, dtype=str, keep_default_na=False, encoding_errors="replace")
    if suffix in (".xlsx", ".xls"):
        return pd.read_excel(path, dtype=str, engine="openpyxl" if suffix == ".xlsx" else None)
    raise ValueError(f"Unsupported file type: {suffix}. Only .csv and .xlsx are supported.")


def _looks_like_email_column(series: "pd.Series", sample_size: int = 200) -> float:
    """Returns the fraction of sampled non-empty values that look like emails."""
    sample = series.dropna().astype(str)
    sample = sample[sample.str.strip() != ""].head(sample_size)
    if sample.empty:
        return 0.0
    matches = sample.apply(lambda v: bool(_EMAIL_VALUE_PATTERN.match(v.strip())))
    return matches.mean()


def detect_email_column(df: "pd.DataFrame") -> ParsedFile:
    columns = list(df.columns)

    # 1. Exact/near-exact name match
    name_matches = [c for c in columns if _EMAIL_COLUMN_NAME_PATTERN.match(str(c).strip())]

    # 2. Content-based detection — score every column by how "email-like" its values are
    content_scores = {c: _looks_like_email_column(df[c]) for c in columns}
    content_candidates = [c for c, score in content_scores.items() if score >= 0.6]

    candidates = list(dict.fromkeys(name_matches + content_candidates))  # de-duplicated, order-preserved

    auto_detected: str | None = None
    if len(columns) == 1:
        auto_detected = columns[0]
    elif len(name_matches) == 1:
        auto_detected = name_matches[0]
    elif len(candidates) == 1:
        auto_detected = candidates[0]
    elif name_matches and content_scores.get(name_matches[0], 0) >= 0.5:
        auto_detected = name_matches[0]
    elif content_candidates:
        # pick the column with the highest email-likeness score
        auto_detected = max(content_candidates, key=lambda c: content_scores[c])

    return ParsedFile(dataframe=df, candidate_columns=candidates or columns, auto_detected_column=auto_detected)
