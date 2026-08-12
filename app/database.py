from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

settings = get_settings()

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    # Import models so they're registered on Base.metadata before create_all.
    from app.models import job as _job  # noqa: F401
    from app.models import email_record as _email_record  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _run_additive_migrations()


def _run_additive_migrations() -> None:
    """Lightweight, additive-only migration for the columns introduced in
    v2 (verification_tier, risk_flags, duplicate/source-row tracking,
    risky_count/unknown_count). create_all() only creates missing TABLES,
    not missing COLUMNS on an existing SQLite/Postgres table — this adds
    any columns the running database doesn't have yet, so an existing
    v1 database keeps working after upgrading instead of crashing on the
    first query that touches a new column. For anything beyond simple
    additive columns, switch to a real Alembic migration."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    statements: list[str] = []

    if "email_records" in inspector.get_table_names():
        existing = {c["name"] for c in inspector.get_columns("email_records")}
        additions = {
            "verification_tier": "VARCHAR(16) DEFAULT 'UNKNOWN'",
            "risk_flags": "TEXT",
            "duplicate_of_normalized_email": "VARCHAR(320)",
            "source_row_index": "INTEGER",
        }
        for col, ddl in additions.items():
            if col not in existing:
                statements.append(f"ALTER TABLE email_records ADD COLUMN {col} {ddl}")

    if "verification_jobs" in inspector.get_table_names():
        existing = {c["name"] for c in inspector.get_columns("verification_jobs")}
        additions = {
            "risky_count": "INTEGER DEFAULT 0",
            "unknown_count": "INTEGER DEFAULT 0",
        }
        for col, ddl in additions.items():
            if col not in existing:
                statements.append(f"ALTER TABLE verification_jobs ADD COLUMN {col} {ddl}")

    if statements:
        with engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))
