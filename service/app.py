from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from .api import create_assessment_router
from .engines.formal_profile import FormalQuestionBank
from .repository import AssessmentRepository
from .settings import formal_question_bank_path, redis_connection

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    """正式评测服务。

    会话与档案都在本地 SQLite（profiles.sqlite3），Redis 只是旧会话的兼容缓存，
    所以这里不再用 agentscope 的 app 外壳（它会强制连 Redis message bus，
    本机没有 redis-server 时启动会一直卡住）。
    """
    host, port, db, password = redis_connection()
    formal_bank = FormalQuestionBank.load(formal_question_bank_path())
    redis = Redis(host=host, port=port, db=db, password=password, decode_responses=True)
    repository = AssessmentRepository(redis)

    @asynccontextmanager
    async def lifespan(application):
        yield
        try:
            await redis.aclose()
        except Exception:
            pass

    app = FastAPI(title="JsRight Nutrition Agent", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8080", "http://localhost:8080"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-User-ID"],
    )
    app.state.formal_bank = formal_bank
    app.state.redis = redis
    app.state.repository = repository
    app.include_router(create_assessment_router(repository, formal_bank=formal_bank))

    @app.get("/api/health")
    async def health():
        # 探活的重点是 API 本身；Redis 只是可选缓存，探测必须限时，不能拖住健康检查。
        try:
            await asyncio.wait_for(redis.ping(), timeout=1)
            redis_state = "ok"
        except Exception:
            redis_state = "unavailable"
        model_values = [os.getenv(name) for name in ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")]
        model_configured = all(model_values)
        return {"status": "ok", "bankVersion": formal_bank.version, "redis": redis_state,
                "model": os.getenv("SIRIO_MODEL") if model_configured else None,
                "modelConfigured": bool(model_configured)}

    return app


app = create_app()
