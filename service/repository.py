from __future__ import annotations

import json
from typing import Any


class AssessmentRepository:
    def __init__(self, redis_client):
        self.redis = redis_client

    @staticmethod
    def _key(user_id: str, session_id: str) -> str:
        return f"nutrition-assessment:{user_id}:{session_id}"

    async def get(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        raw = await self.redis.get(self._key(user_id, session_id))
        return json.loads(raw) if raw else None

    async def save(self, user_id: str, session: dict[str, Any]) -> None:
        await self.redis.set(self._key(user_id, session["id"]), json.dumps(session, ensure_ascii=False))

    async def create(self, user_id: str, session: dict[str, Any]) -> bool:
        return bool(await self.redis.set(
            self._key(user_id, session["id"]),
            json.dumps(session, ensure_ascii=False),
            nx=True,
        ))

    async def save_agent_checkpoint(
        self,
        user_id: str,
        session: dict[str, Any],
        checkpoint: dict[str, Any],
    ) -> None:
        """Persist the business session and both runtime states atomically."""
        session_key = self._key(user_id, session["id"])
        checkpoint_key = f"{session_key}:agent-checkpoint"
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.set(session_key, json.dumps(session, ensure_ascii=False))
            pipeline.set(checkpoint_key, json.dumps(checkpoint, ensure_ascii=False))
            await pipeline.execute()

    async def get_agent_checkpoint(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        raw = await self.redis.get(f"{self._key(user_id, session_id)}:agent-checkpoint")
        return json.loads(raw) if raw else None
