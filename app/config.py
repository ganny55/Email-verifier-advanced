"""
Central configuration. Loads environment variables (.env) and the
hot-editable rules.yaml. Nothing else in the codebase should read
os.environ or the yaml file directly — go through `get_settings()` /
`get_rules()` so there is exactly one source of truth.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_secret_key: str = "insecure-dev-key-change-me"
    log_level: str = "INFO"

    database_url: str = f"sqlite:///{BASE_DIR}/results/app.db"

    job_backend: str = "thread"  # "thread" | "celery"
    redis_url: str | None = None

    smtp_enabled: bool = True  # v2 default — see .env.example for the outbound-:25 caveat
    dns_timeout_seconds: float = 4.0
    smtp_timeout_seconds: float = 8.0
    max_concurrency: int = 20

    max_upload_mb: int = 50
    upload_dir: str = str(BASE_DIR / "uploads")
    results_dir: str = str(BASE_DIR / "results")

    uploaded_file_retention_hours: int = 24
    result_retention_hours: int = 168

    rules_path: str = str(BASE_DIR / "config" / "rules.yaml")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.results_dir).mkdir(parents=True, exist_ok=True)
    return settings


@lru_cache
def get_rules() -> dict[str, Any]:
    """Load config/rules.yaml, then apply .env overrides for the handful of
    network settings that are also exposed as environment variables
    (SMTP_ENABLED, DNS_TIMEOUT_SECONDS, SMTP_TIMEOUT_SECONDS,
    MAX_CONCURRENCY) so ops can flip them per-deployment without editing
    the yaml file. Everything else (retries, backoff, per-domain limits,
    blocked/greylist keyword lists, all scoring weights/thresholds) is
    yaml-only by design — see config/rules.yaml.

    Cached — restart the process to pick up edits (or call
    get_rules.cache_clear() from an admin endpoint if hot-reload is needed)."""
    settings = get_settings()
    path = Path(settings.rules_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    with open(path, "r", encoding="utf-8") as f:
        rules = yaml.safe_load(f)

    network = rules.setdefault("network", {})
    network["smtp_enabled"] = settings.smtp_enabled
    network["dns_timeout_seconds"] = settings.dns_timeout_seconds
    network["smtp_timeout_seconds"] = settings.smtp_timeout_seconds
    network["max_concurrency"] = settings.max_concurrency

    return rules


def resolve_data_path(relative: str) -> Path:
    p = Path(relative)
    if p.is_absolute():
        return p
    return BASE_DIR / p
