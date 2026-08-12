from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.config import get_settings
from app.database import init_db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("email_verifier")

settings = get_settings()

app = FastAPI(
    title="Bulk Email Verification SaaS",
    description=(
        "Multi-signal bulk email verification and person-like classification. "
        "Verification estimates deliverability and person-likelihood from "
        "syntax, DNS/MX, disposable/role/generic detection, optional SMTP "
        "probing, catch-all detection, and provider-aware policy — it does "
        "not and cannot prove a mailbox belongs to a specific real person."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.app_env == "development" else [],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    logger.info("Database initialized. SMTP verification enabled: %s", settings.smtp_enabled)


app.include_router(api_router)
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")
