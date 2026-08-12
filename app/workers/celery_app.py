"""
Optional Celery backend for JOB_BACKEND=celery. Wraps the exact same
`run_job()` used by the default thread backend, so classification
behavior is identical — only the scheduler changes. Start with:

    celery -A app.workers.celery_app worker --loglevel=info --concurrency=4

and set JOB_BACKEND=celery + REDIS_URL in .env so app/api/routes.py
dispatches through `run_job_task.delay(...)` instead of the in-process
thread pool. See README "Scaling to Celery".
"""
from __future__ import annotations

from celery import Celery

from app.config import get_settings
from app.workers.job_runner import run_job

settings = get_settings()

celery_app = Celery(
    "email_verifier",
    broker=settings.redis_url or "redis://localhost:6379/0",
    backend=settings.redis_url or "redis://localhost:6379/0",
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_default_queue="email_verification",
)


@celery_app.task(name="email_verifier.run_job", bind=True, max_retries=0)
def run_job_task(self, job_id: str, email_column_override: str | None = None) -> None:
    run_job(job_id, email_column_override)
