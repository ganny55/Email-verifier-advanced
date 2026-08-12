from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.job import JobStatus, VerificationJob


def create_job(db: Session, filename: str, stored_path: str, job_id: str | None = None) -> VerificationJob:
    job = VerificationJob(filename=filename, stored_upload_path=stored_path, status=JobStatus.QUEUED)
    if job_id:
        job.job_id = job_id
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def get_job(db: Session, job_id: str) -> VerificationJob | None:
    return db.get(VerificationJob, job_id)


def update_job(db: Session, job: VerificationJob, **fields) -> VerificationJob:
    for key, value in fields.items():
        setattr(job, key, value)
    db.commit()
    db.refresh(job)
    return job


def mark_started(db: Session, job: VerificationJob, total_records: int, email_column: str) -> VerificationJob:
    return update_job(
        db, job,
        status=JobStatus.PROCESSING,
        total_records=total_records,
        email_column=email_column,
        started_at=datetime.now(timezone.utc),
    )


def mark_completed(db: Session, job: VerificationJob, **counts) -> VerificationJob:
    return update_job(
        db, job,
        status=JobStatus.COMPLETED,
        completed_at=datetime.now(timezone.utc),
        progress_percent=100,
        **counts,
    )


def mark_failed(db: Session, job: VerificationJob, error_message: str) -> VerificationJob:
    return update_job(
        db, job,
        status=JobStatus.FAILED,
        error_message=error_message,
        completed_at=datetime.now(timezone.utc),
    )


def request_cancel(db: Session, job: VerificationJob) -> VerificationJob:
    return update_job(db, job, cancel_requested=1)


def is_cancel_requested(db: Session, job_id: str) -> bool:
    job = db.get(VerificationJob, job_id)
    return bool(job and job.cancel_requested)
