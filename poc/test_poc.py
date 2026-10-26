from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentscope.app import create_app
from agentscope.app.message_bus import RedisMessageBus
from agentscope.app.storage import RedisStorage
from agentscope.app.workspace_manager import LocalWorkspaceManager
from agentscope.app.deps import get_chat_service
from agentscope.middleware import MiddlewareBase
from agentscope.message import UserMsg


ROOT = Path(__file__).resolve().parents[1]
POC = Path(__file__).resolve().parent


class PromptAuditMiddleware(MiddlewareBase):
    """Verify the on-model-call hook can inject safety context and audit it."""

    def __init__(self):
        self.audit = []

    async def on_model_call(self, agent, input_kwargs, next_handler):
        input_kwargs.setdefault("messages", []).append(
            {"role": "system", "content": "PoC safety marker"},
        )
        self.audit.append("safety marker injected")
        return await next_handler(**input_kwargs)


def test_sop_state_survives_new_process(tmp_path):
    state_file = tmp_path / "sop-state.json"
    subprocess.run(
        [sys.executable, str(POC / "sop_restart.py"), "park", str(state_file)],
        cwd=ROOT,
        check=True,
    )
    result = subprocess.run(
        [sys.executable, str(POC / "sop_restart.py"), "resume", str(state_file)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "cross-process SOP resume passed" in result.stdout


def test_create_app_exposes_expected_rest_and_sse_routes(tmp_path):
    app = create_app(
        storage=RedisStorage(),
        message_bus=RedisMessageBus(),
        workspace_manager=LocalWorkspaceManager(str(tmp_path / "workspaces")),
        enable_index_worker=False,
        enable_channel_worker=False,
        enable_scheduler=False,
    )
    paths = set(app.openapi()["paths"])
    assert "/agent/" in paths
    assert "/credential/" in paths
    assert "/sessions/" in paths
    assert "/chat/" in paths
    assert "/sessions/{session_id}/stream" in paths

    class ChatServiceStub:
        async def run(self, **_):
            await __import__("asyncio").Event().wait()

    app.dependency_overrides[get_chat_service] = lambda: ChatServiceStub()
    message = UserMsg(name="user", content="hello")
    payload = {
        "agent_id": "poc-agent",
        "session_id": "poc-session",
        "input": message.model_dump(mode="json"),
    }
    with TestClient(app) as client:
        headers = {"X-User-ID": "poc-user"}
        first = client.post("/chat/", json=payload, headers=headers)
        second = client.post("/chat/", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    assert second.status_code == 409


def test_model_and_gateway_configuration_is_explicit():
    names = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        pytest.skip("Missing external gateway configuration: " + ", ".join(missing))
    subprocess.run(
        [sys.executable, str(POC / "run_gateway_smoke.py")],
        cwd=ROOT,
        check=True,
    )


@pytest.mark.asyncio
async def test_safety_middleware_injects_and_audits():
    middleware = PromptAuditMiddleware()
    kwargs = {"messages": [{"role": "user", "content": "hello"}]}
    async def next_handler(**input_kwargs):
        return input_kwargs

    result = await middleware.on_model_call(None, kwargs, next_handler)
    assert any(message.get("content") == "PoC safety marker" for message in result["messages"])
    assert middleware.audit == ["safety marker injected"]
