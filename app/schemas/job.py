from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class JobCreatedResponse(BaseModel):
    job_id: str
    filename: str
    status: str
    candidate_columns: list[str]
    auto_detected_column: str | None
    message: str


class JobProgressResponse(BaseModel):
    job_id: str
    status: str
    total_records: int
    processed_records: int
    duplicate_records: int
    valid_count: int
    invalid_count: int
    uncertain_count: int
    risky_count: int
    unknown_count: int
    error_count: int
    progress_percent: float
    started_at: datetime | None
    completed_at: datetime | None
    error_message: str | None

    class Config:
        from_attributes = True


class JobResultsSummary(BaseModel):
    job_id: str
    status: str
    total_records: int
    valid_count: int
    invalid_count: int
    uncertain_count: int
    risky_count: int
    unknown_count: int
    duplicate_records: int
    error_count: int
    download_urls: dict[str, str]

    class Config:
        from_attributes = True
