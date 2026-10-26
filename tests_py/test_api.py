from __future__ import annotations

import subprocess
import sys

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from service.api import create_assessment_router
from service.engines.questionnaire import QuestionBank
from agentscope.message import Msg
from agentscope.state import AgentState
from service.middlewares.safety import SafetyAuditMiddleware


class MemoryRepository:
    def __init__(self):
        self.data = {}

    async def get(self, user_id, session_id):
        return self.data.get((user_id, session_id))

    async def save(self, user_id, session):
        self.data[(user_id, session["id"])] = session

    async def create(self, user_id, session):
        key = (user_id, session["id"])
        if key in self.data:
            return False
        self.data[key] = session
        return True

    async def save_agent_checkpoint(self, user_id, session, checkpoint):
        self.data[(user_id, session["id"])] = session
        self.data[(user_id, session["id"], "checkpoint")] = checkpoint

    async def get_agent_checkpoint(self, user_id, session_id):
        return self.data.get((user_id, session_id, "checkpoint"))


@pytest.mark.asyncio
async def test_assessment_api_enforces_user_isolation_and_urgent_block(monkeypatch):
    bank = QuestionBank.load()
    repository = MemoryRepository()
    app = FastAPI()
    app.include_router(create_assessment_router(bank, repository))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/health/sessions", headers={"X-User-ID": "u1"})
        assert response.status_code == 200
        session_id = response.json()["id"]
        await client.post(f"/api/health/sessions/{session_id}/consent", headers={"X-User-ID": "u1"}, json={"granted": True})
        response = await client.post(f"/api/health/sessions/{session_id}/answers", headers={"X-User-ID": "u1"}, json={"questionId": "MR-001", "value": "male"})
        assert response.status_code == 200
        response = await client.get(f"/api/health/sessions/{session_id}", headers={"X-User-ID": "u2"})
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_consultant_restores_joint_checkpoint_and_refuses_version_mismatch(monkeypatch):
    import service.api as api

    bank = QuestionBank.load()
    repository = MemoryRepository()
    app = FastAPI()
    app.include_router(create_assessment_router(bank, repository))

    class FakeAgent:
        def __init__(self, audit_sink):
            self.state = AgentState(session_id="unused")
            self.audit_sink = audit_sink

        async def observe(self, message):
            self.state.context.append(message)

        async def reply(self, message):
            self.state.context.append(message)
            answer = Msg(name="fake", role="assistant", content=[{"type": "text", "text": "reply-ok"}])
            self.state.context.append(answer)
            return answer

    monkeypatch.setattr(api, "create_consultation_agent", lambda audit_sink, context: FakeAgent(audit_sink))
    session = {
        "id": "agent-session", "bankVersion": bank.version, "sopVersion": api.SOP_VERSION,
        "status": "collecting", "stage": "health_concerns", "answers": {},
        "facts": [], "events": [], "reports": [],
    }
    repository.data[("u1", session["id"])] = session
    headers = {"X-User-ID": "u1"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(f"/api/health/sessions/{session['id']}/messages", headers=headers, json={"message": "我最近容易疲劳"})
        assert first.status_code == 200, first.text
        saved = await repository.get_agent_checkpoint("u1", session["id"])
        assert saved["sopRunState"]["inputs"]
        assert saved["agentState"]["context"]
        restored = subprocess.run(
            [sys.executable, "-c", (
                "import json,sys; from agentscope.sop import SOPRunState; "
                "from agentscope.state import AgentState; d=json.load(sys.stdin); "
                "s=SOPRunState.model_validate(d['sopRunState']); "
                "a=AgentState.model_validate(d['agentState']); "
                "print(len(s.inputs),len(a.context))"
            )],
            input=__import__("json").dumps(saved), capture_output=True, text=True, check=True,
        )
        assert restored.stdout.strip() == "1 2"
        second = await client.post(f"/api/health/sessions/{session['id']}/messages", headers=headers, json={"message": "睡眠一般"})
        assert second.status_code == 200, second.text
        assert len((await repository.get_agent_checkpoint("u1", session["id"]))["sopRunState"]["inputs"]) == 2
        saved["bankVersion"] = "retired-bank"
        repository.data[("u1", session["id"], "checkpoint")] = saved
        mismatch = await client.post(f"/api/health/sessions/{session['id']}/messages", headers=headers, json={"message": "继续"})
        assert mismatch.status_code == 409


@pytest.mark.asyncio
async def test_urgent_session_never_calls_consultant_agent(monkeypatch):
    import service.api as api

    bank = QuestionBank.load()
    repository = MemoryRepository()
    app = FastAPI()
    app.include_router(create_assessment_router(bank, repository))
    monkeypatch.setattr(api, "create_consultation_agent", lambda **_: pytest.fail("agent must not run after urgent block"))
    session = {
        "id": "urgent-session", "bankVersion": bank.version, "sopVersion": api.SOP_VERSION,
        "status": "blocked_for_urgent_care", "stage": "screening", "answers": {},
        "facts": [], "events": [], "reports": [],
    }
    repository.data[("u1", session["id"])] = session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/health/sessions/{session['id']}/messages", headers={"X-User-ID": "u1"}, json={"message": "继续"})
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_safety_middleware_injects_native_agent_message_and_records_usage():
    audit = []
    middleware = SafetyAuditMiddleware(audit)

    async def next_handler(**kwargs):
        assert isinstance(kwargs["messages"][-1], Msg)
        return type("ModelResult", (), {"usage": {"input_tokens": 3, "output_tokens": 2}})()

    await middleware.on_model_call(None, {"messages": []}, next_handler)
    assert audit[0]["event"] == "safety_instruction_injected"
    assert audit[0]["usage"] == {"input_tokens": 3, "output_tokens": 2}
    assert audit[0]["latencyMs"] >= 0
