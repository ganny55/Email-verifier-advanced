"""
Background job runner (v2, JOB_BACKEND=thread — the default,
zero-external-dependency backend). Suitable for local dev and
small-to-mid deployments without Redis/Postgres.

v2 change: verification is deduplicated (each unique normalized email
is run through compute_verification() exactly once — this is what
makes SMTP probing affordable on lists with heavy repetition), but
every original input row still gets its own EmailRecord in the export
via build_record(), so row count in == row count out (minus rows that
were truly empty).

For higher-throughput production deployments, swap in
app/workers/celery_app.py (JOB_BACKEND=celery) which distributes the
same `run_job()` body across Celery workers backed by Redis — see
README "Scaling to Celery". The pipeline and classification code is
identical either way; only the scheduling layer changes.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.config import get_rules, get_settings
from app.database import SessionLocal
from app.models.job import JobStatus
from app.repositories import job_repository as repo
from app.services.exporter import export_job_results
from app.services.normalize import normalize_email
from app.services.parser import detect_email_column, load_spreadsheet
from app.services.pipeline import _empty_verification_result, build_record, compute_verification

logger = logging.getLogger("email_verifier.worker")

_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="job-runner")


def submit_job(job_id: str, email_column_override: str | None = None) -> None:
    """Non-blocking: hands the job off to a background thread and returns immediately."""
    _executor.submit(_safe_run_job, job_id, email_column_override)


def _safe_run_job(job_id: str, email_column_override: str | None) -> None:
    try:
        run_job(job_id, email_column_override)
    except Exception:
        logger.exception("Job %s crashed outside the normal error-handling path", job_id)
        db = SessionLocal()
        try:
            job = repo.get_job(db, job_id)
            if job:
                repo.mark_failed(db, job, "Unexpected internal error. See server logs.")
        finally:
            db.close()


def run_job(job_id: str, email_column_override: str | None = None) -> None:
    settings = get_settings()
    rules = get_rules()
    db = SessionLocal()
    try:
        job = repo.get_job(db, job_id)
        if job is None:
            logger.error("Job %s not found", job_id)
            return

        df = load_spreadsheet(job.stored_upload_path)
        parsed = detect_email_column(df)
        email_column = email_column_override or parsed.auto_detected_column
        if not email_column:
            repo.mark_failed(db, job, "Could not auto-detect an email column and none was specified.")
            return

        raw_values = df[email_column].fillna("").astype(str).tolist()
        total = len(raw_values)
        repo.mark_started(db, job, total_records=total, email_column=email_column)

        # --- Stage 1: normalize every row, group by unique normalized key ---
        # (dedup happens here so an address repeated 500 times in the source
        # file is only ever SMTP-probed once — the other 499 rows reuse the
        # same VerificationResult in Stage 3.)
        row_norms = [normalize_email(v) for v in raw_values]
        unique_keys: dict[str, tuple[str, str]] = {}  # normalized -> (local_part, domain)
        first_seen: dict[str, int] = {}
        for idx, norm in enumerate(row_norms):
            if norm.is_empty or not norm.normalized:
                continue
            if norm.normalized not in unique_keys:
                unique_keys[norm.normalized] = (norm.local_part, norm.domain)
                first_seen[norm.normalized] = idx

        max_workers = min(int(rules["network"].get("max_concurrency", 20)), max(1, len(unique_keys)))

        # --- Stage 2: verify every unique key concurrently ---
        verification_by_key: dict[str, object] = {}
        processed_unique = 0
        last_progress_update = time.time()

        def _verify(key: str):
            local_part, domain = unique_keys[key]
            return key, compute_verification(key, local_part, domain)

        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
            futures = [pool.submit(_verify, key) for key in unique_keys]
            for future in as_completed(futures):
                if repo.is_cancel_requested(db, job_id):
                    for f in futures:
                        f.cancel()
                    repo.update_job(db, job, status=JobStatus.CANCELLED, completed_at=None)
                    return
                try:
                    key, verification = future.result()
                    verification_by_key[key] = verification
                except Exception:
                    logger.exception("Unique-key verification failed unexpectedly")
                processed_unique += 1

                if processed_unique % 100 == 0 or (time.time() - last_progress_update) > 2:
                    # progress during Stage 2 is tracked against unique keys as a proxy;
                    # Stage 3 (row materialization) is fast (no network calls) so the
                    # final progress jump to 100% happens quickly after this stage ends.
                    pct = round((processed_unique / max(1, len(unique_keys))) * 90, 1)
                    repo.update_job(db, job, progress_percent=pct)
                    last_progress_update = time.time()

        # --- Stage 3: materialize one EmailRecord per original row ---
        valid = invalid = risky = unknown = errors = duplicates = 0
        for idx, (raw, norm) in enumerate(zip(raw_values, row_norms)):
            if norm.is_empty or not norm.normalized:
                verification = _empty_verification_result("Empty or missing email value.")
                record = build_record(job_id, raw, norm.normalized, norm.domain, norm.local_part, idx, verification, is_duplicate=False)
            else:
                verification = verification_by_key.get(norm.normalized)
                if verification is None:
                    continue  # should not happen, but never let a missing key crash the job
                is_dup = first_seen[norm.normalized] != idx
                record = build_record(job_id, raw, norm.normalized, norm.domain, norm.local_part, idx, verification, is_duplicate=is_dup)
                if is_dup:
                    duplicates += 1

            db.add(record)

            tier = record.verification_tier
            if tier == "VALID":
                valid += 1
            elif tier == "INVALID":
                invalid += 1
            elif tier == "RISKY":
                risky += 1
            else:
                unknown += 1
            if record.processing_error:
                errors += 1

        db.commit()

        export_paths = export_job_results(db, job_id, settings.results_dir)

        repo.mark_completed(
            db, job,
            processed_records=total,
            duplicate_records=duplicates,
            valid_count=valid,
            invalid_count=invalid,
            uncertain_count=risky + unknown,
            risky_count=risky,
            unknown_count=unknown,
            error_count=errors,
            personal_valid_path=export_paths["personal_valid"],
            invalid_path=export_paths["invalid"],
            uncertain_path=export_paths["uncertain"],
        )

    except Exception as e:  # noqa: BLE001
        logger.exception("Job %s failed", job_id)
        job = repo.get_job(db, job_id)
        if job:
            repo.mark_failed(db, job, f"{type(e).__name__}: {e}")
    finally:
        db.close()
