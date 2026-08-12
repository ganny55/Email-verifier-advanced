"""
Retention cleanup — run on a schedule (cron / Celery beat) to delete
uploaded source files and result exports past their configured
retention window. See config/rules.yaml: retention.*

Usage:
    python scripts/cleanup_retention.py
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from app.config import get_settings
from app.database import SessionLocal
from app.models.job import VerificationJob


def cleanup() -> None:
    settings = get_settings()
    now = time.time()
    upload_cutoff = now - settings.uploaded_file_retention_hours * 3600
    result_cutoff = now - settings.result_retention_hours * 3600

    upload_dir = Path(settings.upload_dir)
    results_dir = Path(settings.results_dir)

    removed_uploads = 0
    for f in upload_dir.glob("*"):
        if f.is_file() and f.stat().st_mtime < upload_cutoff:
            f.unlink(missing_ok=True)
            removed_uploads += 1

    removed_results = 0
    for d in results_dir.glob("*"):
        if d.is_dir() and d.stat().st_mtime < result_cutoff:
            shutil.rmtree(d, ignore_errors=True)
            removed_results += 1

    # Also null out DB paths so the API stops offering dead download links.
    db = SessionLocal()
    try:
        jobs = db.query(VerificationJob).all()
        for job in jobs:
            for attr in ("personal_valid_path", "invalid_path", "uncertain_path"):
                path = getattr(job, attr)
                if path and not Path(path).exists():
                    setattr(job, attr, None)
            if job.stored_upload_path and not Path(job.stored_upload_path).exists():
                job.stored_upload_path = ""
        db.commit()
    finally:
        db.close()

    print(f"Retention cleanup complete. Removed {removed_uploads} uploaded file(s), {removed_results} result folder(s).")


if __name__ == "__main__":
    cleanup()
