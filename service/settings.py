from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]


def profile_debug_enabled() -> bool:
    default = '0' if os.getenv('APP_ENV', 'development').lower() in {'production', 'prod'} else '1'
    return os.getenv('PROFILE_DEBUG_ENABLED', default).lower() in {'1', 'true', 'yes'}


def redis_connection() -> tuple[str, int, int, str | None]:
    url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    parsed = urlparse(url)
    if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
        raise ValueError("REDIS_URL must be a redis:// or rediss:// URL")
    db_text = parsed.path.removeprefix("/") or "0"
    return parsed.hostname, parsed.port or 6379, int(db_text), parsed.password


def sirio_credentials() -> tuple[str, str, str]:
    names = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    values = [os.getenv(name) for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    if missing:
        raise RuntimeError("Missing model configuration: " + ", ".join(missing))
    return values[0], values[1], values[2]


def formal_question_bank_path() -> Path:
    configured = os.getenv("FORMAL_QUESTION_BANK_PATH")
    if configured:
        path = Path(configured)
        return path if path.is_absolute() else ROOT / path
    return ROOT / "question-bank" / "active" / "questions.nutrition-profile-v3.json"
