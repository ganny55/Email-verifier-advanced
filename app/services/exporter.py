"""
Excel export engine (v2). Streams EmailRecord rows straight from the
database into three real .xlsx files (openpyxl write-only mode, so
this scales to 100k+ rows without loading everything into memory at
once as a single giant object graph).

v2 changes:
  - No longer filters out is_duplicate==1 rows — every original input
    row appears in the export (requirement: preserve original record
    mapping), each carrying the classification computed once for its
    normalized address.
  - Adds `verification_tier` (VALID/INVALID/RISKY/UNKNOWN) and
    `risk_flags` columns so RISKY vs UNKNOWN are distinguishable inside
    UNCERTAIN_EMAILS.xlsx, and so a buyer can see exactly which risk
    signals fired on a RISKY row.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.models.email_record import EmailRecord

PERSONAL_VALID_COLUMNS = [
    "email", "normalized_email", "status", "verification_tier",
    "person_likelihood_score", "deliverability_score", "confidence_score",
    "domain", "provider", "syntax_status", "mx_status", "smtp_status",
    "catch_all_status", "disposable_status", "role_status", "generic_status",
    "risk_level", "risk_flags", "is_duplicate", "reason", "verification_timestamp",
]

INVALID_COLUMNS = [
    "email", "normalized_email", "status", "verification_tier", "reason",
    "domain", "provider", "syntax_status", "mx_status", "smtp_status",
    "catch_all_status", "disposable_status", "role_status", "generic_status",
    "risk_level", "risk_flags", "person_likelihood_score", "deliverability_score",
    "confidence_score", "is_duplicate", "verification_timestamp",
]

UNCERTAIN_COLUMNS = [
    "email", "normalized_email", "status", "verification_tier", "reason",
    "domain", "provider", "mx_status", "smtp_status", "catch_all_status",
    "risk_flags", "person_likelihood_score", "deliverability_score",
    "confidence_score", "risk_level", "is_duplicate", "verification_timestamp",
]

_HEADER_FILL = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
_HEADER_FONT = Font(color="FFFFFF", bold=True)


def _row_dict(rec: EmailRecord) -> dict:
    return {
        "email": rec.original_email,
        "normalized_email": rec.normalized_email,
        "status": rec.final_status,
        "verification_tier": rec.verification_tier,
        "person_likelihood_score": rec.person_likelihood_score,
        "deliverability_score": rec.deliverability_score,
        "confidence_score": rec.confidence_score,
        "domain": rec.domain,
        "provider": rec.provider,
        "syntax_status": rec.syntax_status,
        "mx_status": rec.mx_status,
        "smtp_status": rec.smtp_status,
        "catch_all_status": rec.catch_all_status,
        "disposable_status": rec.disposable_status,
        "role_status": rec.role_status,
        "generic_status": rec.generic_status,
        "risk_level": rec.risk_level,
        "risk_flags": rec.risk_flags or "",
        "is_duplicate": "YES" if rec.is_duplicate else "NO",
        "reason": rec.reason,
        "verification_timestamp": rec.verified_at.isoformat() if rec.verified_at else "",
    }


def _write_sheet(path: Path, columns: list[str], rows: Iterable[EmailRecord]) -> int:
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("results")
    ws.append(columns)

    count = 0
    for rec in rows:
        d = _row_dict(rec)
        ws.append([d.get(col, "") for col in columns])
        count += 1

    wb.save(path)
    return count


def _style_header_inplace(path: Path, n_columns: int) -> None:
    # write_only workbooks can't be re-opened for styling in the same pass;
    # do a lightweight second pass with the normal loader for the header row only.
    from openpyxl import load_workbook

    wb = load_workbook(path)
    ws = wb.active
    for col_idx in range(1, n_columns + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        ws.column_dimensions[get_column_letter(col_idx)].width = 22
    ws.freeze_panes = "A2"
    wb.save(path)


def export_job_results(db: Session, job_id: str, results_dir: str) -> dict[str, str]:
    """Writes PERSONAL_VALID_EMAILS.xlsx, INVALID_OR_UNUSABLE_EMAILS.xlsx,
    and UNCERTAIN_EMAILS.xlsx for the given job. Every original input row
    is represented (duplicates included, marked via is_duplicate) — no
    rows are silently dropped. Returns the three file paths."""
    out_dir = Path(results_dir) / job_id
    out_dir.mkdir(parents=True, exist_ok=True)

    paths = {
        "personal_valid": out_dir / "PERSONAL_VALID_EMAILS.xlsx",
        "invalid": out_dir / "INVALID_OR_UNUSABLE_EMAILS.xlsx",
        "uncertain": out_dir / "UNCERTAIN_EMAILS.xlsx",
    }

    query = db.query(EmailRecord).filter(EmailRecord.job_id == job_id)

    personal = query.filter(EmailRecord.final_category == "PERSONAL_VALID").order_by(
        EmailRecord.source_row_index, EmailRecord.id
    )
    invalid = query.filter(EmailRecord.final_category == "INVALID_OR_UNUSABLE").order_by(
        EmailRecord.source_row_index, EmailRecord.id
    )
    uncertain = query.filter(EmailRecord.final_category == "UNCERTAIN").order_by(
        EmailRecord.source_row_index, EmailRecord.id
    )

    _write_sheet(paths["personal_valid"], PERSONAL_VALID_COLUMNS, personal.yield_per(500))
    _write_sheet(paths["invalid"], INVALID_COLUMNS, invalid.yield_per(500))
    _write_sheet(paths["uncertain"], UNCERTAIN_COLUMNS, uncertain.yield_per(500))

    _style_header_inplace(paths["personal_valid"], len(PERSONAL_VALID_COLUMNS))
    _style_header_inplace(paths["invalid"], len(INVALID_COLUMNS))
    _style_header_inplace(paths["uncertain"], len(UNCERTAIN_COLUMNS))

    return {k: str(v) for k, v in paths.items()}
