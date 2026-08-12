"""
Accuracy benchmarking module (v2 — 4-tier).

Takes a labelled CSV (`email,expected_status` where expected_status is
one of VALID / INVALID / RISKY / UNKNOWN, or a granular status like
ROLE_BASED/DISPOSABLE/CATCH_ALL/etc. which is mapped to its parent
tier), runs the full pipeline against it, and reports precision/recall/
F1/accuracy per tier plus overall false-positive rate, false-negative
rate, and the combined RISKY+UNKNOWN ("uncertain") rate. Never claim
production accuracy numbers without running this against a real
labelled set — see README "Benchmarking".

Compares against `record.verification_tier` (the authoritative 4-tier
result), not the 3-file `final_category` — this is what the
requirement "precision, recall, false-positive, false-negative and
UNCERTAIN rate" is measuring.
"""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.services.pipeline import process_single_email

_TIER_ALIASES = {
    "VALID": "VALID",
    "PERSONAL_VALID": "VALID",
    "INVALID": "INVALID",
    "INVALID_OR_UNUSABLE": "INVALID",
    "RISKY": "RISKY",
    "UNCERTAIN": "RISKY",  # legacy v1 labelled sets used a single UNCERTAIN bucket
    "UNKNOWN": "UNKNOWN",
    # granular statuses -> parent tier, for convenience when labelling by hand
    "ROLE_BASED": "RISKY", "DISPOSABLE": "RISKY", "GENERIC": "RISKY",
    "TEST": "RISKY", "PLACEHOLDER": "RISKY", "CATCH_ALL": "RISKY",
    "PROVIDER_RESTRICTED": "RISKY", "TEMPORARY_FAILURE": "RISKY",
    "INVALID_SYNTAX": "INVALID", "NO_MX": "INVALID", "DOMAIN_INVALID": "INVALID",
    "SMTP_REJECTED": "INVALID",
}


@dataclass
class ClassMetrics:
    label: str
    true_positive: int = 0
    false_positive: int = 0
    false_negative: int = 0

    @property
    def precision(self) -> float:
        denom = self.true_positive + self.false_positive
        return round(self.true_positive / denom, 4) if denom else 0.0

    @property
    def recall(self) -> float:
        denom = self.true_positive + self.false_negative
        return round(self.true_positive / denom, 4) if denom else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return round(2 * p * r / (p + r), 4) if (p + r) else 0.0


@dataclass
class BenchmarkReport:
    total: int = 0
    correct: int = 0
    per_class: dict[str, ClassMetrics] = field(default_factory=dict)
    mismatches: list[dict] = field(default_factory=list)
    duration_seconds: float = 0.0
    engine_label: str = "unlabelled"

    @property
    def accuracy(self) -> float:
        return round(self.correct / self.total, 4) if self.total else 0.0

    def _false_positive_rate(self) -> float:
        fp = sum(m.false_positive for m in self.per_class.values())
        tn_plus_fp = self.total - sum(m.true_positive for m in self.per_class.values())
        return round(fp / tn_plus_fp, 4) if tn_plus_fp else 0.0

    def _false_negative_rate(self) -> float:
        fn = sum(m.false_negative for m in self.per_class.values())
        pos = sum(m.true_positive + m.false_negative for m in self.per_class.values())
        return round(fn / pos, 4) if pos else 0.0

    def _uncertain_rate(self) -> float:
        # fraction of ACTUAL results (not expected) that landed in RISKY or UNKNOWN
        risky_unknown = sum(1 for m in self.mismatches if m["actual"] in ("RISKY", "UNKNOWN"))
        risky_unknown += sum(
            self.per_class[label].true_positive for label in ("RISKY", "UNKNOWN") if label in self.per_class
        )
        return round(risky_unknown / self.total, 4) if self.total else 0.0

    def to_dict(self) -> dict:
        return {
            "engine_label": self.engine_label,
            "total": self.total,
            "accuracy": self.accuracy,
            "duration_seconds": round(self.duration_seconds, 2),
            "per_class": {
                label: {"precision": m.precision, "recall": m.recall, "f1": m.f1,
                        "true_positive": m.true_positive, "false_positive": m.false_positive,
                        "false_negative": m.false_negative}
                for label, m in self.per_class.items()
            },
            "false_positive_rate": self._false_positive_rate(),
            "false_negative_rate": self._false_negative_rate(),
            "uncertain_rate": self._uncertain_rate(),
            "mismatch_count": len(self.mismatches),
        }


def run_benchmark(labelled_csv_path: str | Path, engine_label: str = "unlabelled") -> BenchmarkReport:
    report = BenchmarkReport(engine_label=engine_label)
    rows: list[tuple[str, str, str, str]] = []  # email, expected, actual, reason

    start = time.time()
    with open(labelled_csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            email = row.get("email", "").strip()
            expected_raw = row.get("expected_status", "").strip().upper()
            expected = _TIER_ALIASES.get(expected_raw, expected_raw)
            if not email or not expected:
                continue

            record = process_single_email(job_id="benchmark", raw_value=email)
            actual = record.verification_tier
            rows.append((email, expected, actual, record.reason))
    report.duration_seconds = time.time() - start

    labels_seen = {expected for _, expected, _, _ in rows} | {actual for _, _, actual, _ in rows}
    for label in labels_seen:
        report.per_class[label] = ClassMetrics(label)

    for email, expected, actual, reason in rows:
        report.total += 1
        if actual == expected:
            report.correct += 1
            report.per_class[expected].true_positive += 1
        else:
            report.per_class[actual].false_positive += 1
            report.per_class[expected].false_negative += 1
            report.mismatches.append({"email": email, "expected": expected, "actual": actual, "reason": reason})

    return report
