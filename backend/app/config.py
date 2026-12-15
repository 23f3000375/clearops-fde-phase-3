"""Environment settings loader for ClearOps Phase 3 Enterprise Integration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List

from dotenv import load_dotenv

load_dotenv()


def _as_bool(raw: str, default: bool = True) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _normalize_database_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return "sqlite:///./clearops.db"
    # Render / Heroku / Neon sometimes provide postgres:// which SQLAlchemy 2.0 requires as postgresql://
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


@dataclass(frozen=True)
class Settings:
    """Typed runtime configuration sourced from environment variables."""

    app_name: str
    database_url: str
    jwt_secret: str
    jwt_algorithm: str
    jwt_expire_minutes: int
    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_text_model: str
    groq_vision_model: str
    demo_mode: bool
    cors_origins: List[str]
    max_upload_bytes: int
    llm_timeout_seconds: float
    mock_erp_secret: str
    webhook_max_attempts: int
    webhook_backoff_base_seconds: float


def load_settings() -> Settings:
    raw_cors = os.getenv("CORS_ORIGINS", "*").strip()
    cors_list = ["*"] if (not raw_cors or raw_cors == "*") else [x.strip() for x in raw_cors.split(",") if x.strip()]

    return Settings(
        app_name="ClearOps Phase 3 — Enterprise Integration API",
        database_url=_normalize_database_url(os.getenv("DATABASE_URL", "sqlite:///./clearops.db")),
        jwt_secret=os.getenv("JWT_SECRET", "clearops-dev-fde-jwt-secret-change-in-prod-2026"),
        jwt_algorithm="HS256",
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "720")),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_text_model=os.getenv("GROQ_TEXT_MODEL", "llama-3.3-70b-versatile").strip(),
        groq_vision_model=os.getenv("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip(),
        demo_mode=_as_bool(os.getenv("DEMO_MODE", "true"), default=True),
        cors_origins=cors_list,
        max_upload_bytes=int(os.getenv("MAX_UPLOAD_MB", "5")) * 1024 * 1024,
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "28.0")),
        mock_erp_secret=os.getenv("MOCK_ERP_SECRET", "whsec_clearops_mock_erp_hmac_2026"),
        webhook_max_attempts=int(os.getenv("WEBHOOK_MAX_ATTEMPTS", "3")),
        webhook_backoff_base_seconds=float(os.getenv("WEBHOOK_BACKOFF_BASE_SECONDS", "1.0")),
    )


settings = load_settings()
