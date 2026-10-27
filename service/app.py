from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from agentscope.app import create_app as create_agentscope_app
from agentscope.app.message_bus import RedisMessageBus
from agentscope.app.storage import RedisStorage
from agentscope.app.workspace_manager import LocalWorkspaceManager
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from .api import create_assessment_router
from .engines.questionnaire import QuestionBank
from .repository import AssessmentRepository
from .settings import redis_connection


def create_app(question_selector=None):
    host, port, db, password = redis_connection()
    bank = QuestionBank.load()
    redis = Redis(host=host, port=port, db=db, password=password, decode_responses=True)
    repository = AssessmentRepository(redis)

    app = create_agentscope_app(
        storage=RedisStorage(host=host, port=port, db=db, password=password),
        message_bus=RedisMessageBus(host=host, port=port, db=db, password=password),
        workspace_manager=LocalWorkspaceManager(
            str(Path(__file__).resolve().parents[1] / ".nutrition-agent-workspaces"),
        ),
        enable_index_worker=False,
        enable_channel_worker=False,
        enable_scheduler=False,
        title="JsRight Nutrition Agent",
        version="0.1.0",
    )
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application):
            await redis.ping()
            yield
            await redis.aclose()

    app.router.lifespan_context = lifespan
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8080", "http://localhost:8080"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-User-ID"],
    )
    app.state.bank = bank
    app.state.redis = redis
    app.state.repository = repository
    app.include_router(create_assessment_router(bank, repository, question_selector))

    @app.get("/api/health")
    async def health():
        await redis.ping()
        return {"status": "ok", "bankVersion": bank.version, "redis": "ok"}

    return app


app = create_app()
