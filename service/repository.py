from __future__ import annotations

import json
import logging
import os
import asyncio
from pathlib import Path
from datetime import datetime
from typing import Any

from .profile_store import ProfileStore
from .settings import ROOT

logger = logging.getLogger(__name__)


class AssessmentRepository:
    def __init__(self, redis_client, profile_database_path=None):
        self.redis = redis_client
        self.profiles = ProfileStore(Path(profile_database_path or os.getenv('PROFILE_DATABASE_PATH') or ROOT / '.nutrition-agent-workspaces' / 'profiles.sqlite3'))

    @staticmethod
    def _key(user_id: str, session_id: str) -> str:
        return f"nutrition-assessment:{user_id}:{session_id}"

    @staticmethod
    def _report_index_key(user_id: str) -> str:
        return f"nutrition-assessment:{user_id}:report-index"

    async def get(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        stored = await asyncio.to_thread(self.profiles.get, user_id, session_id)
        if stored is not None:
            return stored
        try:
            raw = await self.redis.get(self._key(user_id, session_id))
        except Exception:
            logger.warning('Legacy session cache unavailable')
            return None
        session = json.loads(raw) if raw else None
        if session and session.get('workflow') == 'formal_profile_collection':
            await asyncio.to_thread(self.profiles.save, user_id, session)
        return session

    async def save(self, user_id: str, session: dict[str, Any]) -> None:
        if session.get('workflow') == 'formal_profile_collection':
            await asyncio.to_thread(self.profiles.save, user_id, session)
            return
        await self.redis.set(self._key(user_id, session["id"]), json.dumps(session, ensure_ascii=False))

    async def create(self, user_id: str, session: dict[str, Any]) -> bool:
        if session.get('workflow') == 'formal_profile_collection':
            return await asyncio.to_thread(self.profiles.save, user_id, session, True)
        return bool(await self.redis.set(
            self._key(user_id, session["id"]),
            json.dumps(session, ensure_ascii=False),
            nx=True,
        ))

    async def index_report(self, user_id: str, session: dict[str, Any]) -> None:
        """Index completed reports by owner only; the session remains canonical."""
        if session.get('workflow') == 'formal_profile_collection':
            await asyncio.to_thread(self.profiles.save, user_id, session)
            return
        completed = session.get("completedAt") or session.get("createdAt")
        try:
            score = datetime.fromisoformat(completed.replace("Z", "+00:00")).timestamp()
        except (AttributeError, ValueError):
            score = 0
        await self.redis.zadd(self._report_index_key(user_id), {session["id"]: score})

    async def list_reports(self, user_id: str) -> list[dict[str, Any]]:
        """Return this account's completed sessions, rebuilding a missing index lazily."""
        sessions = await asyncio.to_thread(self.profiles.reports, user_id)
        try:
            session_ids = await self.redis.zrevrange(self._report_index_key(user_id), 0, -1)
        except Exception:
            logger.warning('Legacy report cache unavailable; returning durable profiles')
            return sessions
        for session_id in session_ids:
            session = await self.get(user_id, session_id)
            if session and session.get("reports"):
                if session['id'] not in {item['id'] for item in sessions}:
                    sessions.append(session)
        # Compatibility for reports completed before report indexing was added.
        indexed_ids = {session.get("id") for session in sessions}
        pattern = f"nutrition-assessment:{user_id}:*"
        async for key in self.redis.scan_iter(match=pattern):
            if key.endswith(":agent-checkpoint") or key.endswith(":report-index"):
                continue
            raw = await self.redis.get(key)
            if not raw:
                continue
            try:
                session = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(session, dict) and session.get("reports") and session.get("id") not in indexed_ids:
                await self.index_report(user_id, session)
                sessions.append(session)
        return sorted(sessions, key=lambda item: item.get("completedAt") or item.get("createdAt") or "", reverse=True)

    async def get_report_session(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        session = await self.get(user_id, session_id)
        return session if session and session.get("reports") else None

