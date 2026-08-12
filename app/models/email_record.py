from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class EmailRecord(Base):
    """One row per (deduplicated) email address processed for a job.
    Full pipeline output is stored here; Excel exports are generated
    from this table so a job's results can be re-exported at any time."""

    __tablename__ = "email_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("verification_jobs.job_id"), index=True)

    original_email: Mapped[str] = mapped_column(String(320))
    normalized_email: Mapped[str] = mapped_column(String(320), index=True)
    domain: Mapped[str] = mapped_column(String(255), index=True)
    local_part: Mapped[str] = mapped_column(String(64))

    # --- engine outputs ---
    syntax_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    syntax_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    mx_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    mx_hosts: Mapped[str | None] = mapped_column(Text, nullable=True)

    disposable_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    role_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    role_match: Mapped[str | None] = mapped_column(String(64), nullable=True)

    generic_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    generic_match: Mapped[str | None] = mapped_column(String(64), nullable=True)

    smtp_status: Mapped[str] = mapped_column(String(32), default="SMTP_UNAVAILABLE")
    smtp_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    catch_all_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    provider: Mapped[str] = mapped_column(String(64), default="UNKNOWN")

    person_likelihood_score: Mapped[float] = mapped_column(Float, default=0.0)
    person_likelihood_band: Mapped[str] = mapped_column(String(16), default="LOW")

    deliverability_score: Mapped[float] = mapped_column(Float, default=0.0)
    risk_score: Mapped[float] = mapped_column(Float, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(16), default="UNKNOWN")

    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_band: Mapped[str] = mapped_column(String(16), default="LOW")

    # v2: authoritative 4-tier result. VALID | INVALID | RISKY | UNKNOWN
    verification_tier: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    # comma-separated risk_flags, e.g. "ROLE_BASED_ADDRESS,SMTP_PROVIDER_BLOCKED"
    risk_flags: Mapped[str | None] = mapped_column(Text, nullable=True)

    final_category: Mapped[str] = mapped_column(String(32), default="UNCERTAIN")
    # PERSONAL_VALID | INVALID_OR_UNUSABLE | UNCERTAIN (file-routing view of verification_tier)
    final_status: Mapped[str] = mapped_column(String(64), default="UNCERTAIN")
    reason: Mapped[str] = mapped_column(Text, default="")

    # v2: duplicates are still deduplicated for verification (each unique
    # normalized email is only probed once), but every original input row
    # gets its own EmailRecord carrying the canonical result — is_duplicate
    # marks rows 2..N of a repeated address for transparency, it no longer
    # excludes them from the exported reports.
    is_duplicate: Mapped[bool] = mapped_column(Integer, default=0)
    duplicate_of_normalized_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    source_row_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
