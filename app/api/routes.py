from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.job import JobStatus
from app.repositories import job_repository as repo
from app.schemas.job import JobCreatedResponse, JobProgressResponse, JobResultsSummary
from app.services.parser import detect_email_column, load_spreadsheet
from app.workers.job_runner import submit_job as submit_job_thread

router = APIRouter(prefix="/api")

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(name: str) -> str:
    name = Path(name).name  # strip any path components — prevents traversal
    name = _SAFE_NAME.sub("_", name)
    return name[-200:] or "upload"


def _dispatch_job(job_id: str, email_column_override: str | None) -> None:
    """Routes to the thread-pool backend (default) or Celery, per JOB_BACKEND.
    See README "Scaling to Celery"."""
    settings = get_settings()
    if settings.job_backend == "celery":
        from app.workers.celery_app import run_job_task

        run_job_task.delay(job_id, email_column_override)
    else:
        submit_job_thread(job_id, email_column_override)


@router.post("/jobs", response_model=JobCreatedResponse, status_code=201)
async def create_job(
    file: UploadFile = File(...),
    email_column: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    settings = get_settings()

    if not file.filename or not file.filename.lower().endswith((".csv", ".xlsx", ".xls")):
        raise HTTPException(400, "Only .csv and .xlsx files are supported.")

    contents = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(contents) > max_bytes:
        raise HTTPException(413, f"File exceeds the {settings.max_upload_mb}MB upload limit.")
    if len(contents) == 0:
        raise HTTPException(400, "Uploaded file is empty.")

    job_id = str(uuid.uuid4())
    safe_name = _safe_filename(file.filename)
    stored_path = Path(settings.upload_dir) / f"{job_id}__{safe_name}"
    stored_path.write_bytes(contents)

    try:
        df = load_spreadsheet(stored_path)
    except Exception as e:
        raise HTTPException(400, f"Could not parse the uploaded file: {e}")

    if df.empty or len(df.columns) == 0:
        raise HTTPException(400, "Uploaded file has no data.")

    parsed = detect_email_column(df)

    job = repo.create_job(db, filename=file.filename, stored_path=str(stored_path), job_id=job_id)

    chosen_column = email_column or parsed.auto_detected_column
    if chosen_column and chosen_column in df.columns:
        _dispatch_job(job.job_id, chosen_column)
        message = f"Verification started using column '{chosen_column}'."
    else:
        message = (
            "Could not automatically determine the email column. "
            "Re-submit with `email_column` set to one of the candidate_columns."
        )

    return JobCreatedResponse(
        job_id=job.job_id,
        filename=job.filename,
        status=job.status.value if chosen_column and chosen_column in df.columns else "AWAITING_COLUMN_SELECTION",
        candidate_columns=parsed.candidate_columns,
        auto_detected_column=parsed.auto_detected_column,
        message=message,
    )


@router.post("/jobs/{job_id}/start", response_model=JobCreatedResponse)
def start_job_with_column(job_id: str, email_column: str = Form(...), db: Session = Depends(get_db)):
    job = repo.get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    if job.status != JobStatus.QUEUED:
        raise HTTPException(409, f"Job is already in status {job.status.value}.")

    _dispatch_job(job.job_id, email_column)
    return JobCreatedResponse(
        job_id=job.job_id,
        filename=job.filename,
        status=JobStatus.QUEUED.value,
        candidate_columns=[],
        auto_detected_column=email_column,
        message=f"Verification started using column '{email_column}'.",
    )


@router.get("/jobs/{job_id}", response_model=JobProgressResponse)
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = repo.get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    return JobProgressResponse(
        job_id=job.job_id,
        status=job.status.value,
        total_records=job.total_records,
        processed_records=job.processed_records,
        duplicate_records=job.duplicate_records,
        valid_count=job.valid_count,
        invalid_count=job.invalid_count,
        uncertain_count=job.uncertain_count,
        risky_count=job.risky_count,
        unknown_count=job.unknown_count,
        error_count=job.error_count,
        progress_percent=job.progress_percent,
        started_at=job.started_at,
        completed_at=job.completed_at,
        error_message=job.error_message,
    )


@router.get("/jobs/{job_id}/progress", response_model=JobProgressResponse)
def get_progress(job_id: str, db: Session = Depends(get_db)):
    return get_job(job_id, db)


@router.get("/jobs/{job_id}/results", response_model=JobResultsSummary)
def get_results(job_id: str, db: Session = Depends(get_db)):
    job = repo.get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(409, f"Job is not completed yet (status: {job.status.value}).")

    return JobResultsSummary(
        job_id=job.job_id,
        status=job.status.value,
        total_records=job.total_records,
        valid_count=job.valid_count,
        invalid_count=job.invalid_count,
        uncertain_count=job.uncertain_count,
        risky_count=job.risky_count,
        unknown_count=job.unknown_count,
        duplicate_records=job.duplicate_records,
        error_count=job.error_count,
        download_urls={
            "personal_valid": f"/api/jobs/{job_id}/download/personal",
            "invalid": f"/api/jobs/{job_id}/download/invalid",
            "uncertain": f"/api/jobs/{job_id}/download/uncertain",
        },
    )


def _download(job_id: str, path_attr: str, filename: str, db: Session):
    job = repo.get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    path = getattr(job, path_attr)
    if not path or not Path(path).exists():
        raise HTTPException(404, "Result file not available yet.")
    return FileResponse(path, filename=filename, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/jobs/{job_id}/download/personal")
def download_personal(job_id: str, db: Session = Depends(get_db)):
    return _download(job_id, "personal_valid_path", "PERSONAL_VALID_EMAILS.xlsx", db)


@router.get("/jobs/{job_id}/download/invalid")
def download_invalid(job_id: str, db: Session = Depends(get_db)):
    return _download(job_id, "invalid_path", "INVALID_OR_UNUSABLE_EMAILS.xlsx", db)


@router.get("/jobs/{job_id}/download/uncertain")
def download_uncertain(job_id: str, db: Session = Depends(get_db)):
    return _download(job_id, "uncertain_path", "UNCERTAIN_EMAILS.xlsx", db)


@router.post("/jobs/{job_id}/cancel", response_model=JobProgressResponse)
def cancel_job(job_id: str, db: Session = Depends(get_db)):
    job = repo.get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    repo.request_cancel(db, job)
    return get_job(job_id, db)
