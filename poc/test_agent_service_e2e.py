from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from agentscope.message import UserMsg

from service.app import app


@pytest.mark.skipif(os.getenv("RUN_AGENT_SERVICE_E2E") != "1", reason="explicit live Agent Service smoke")
def test_agent_credential_session_chat_and_sse():
    required = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        pytest.skip("Missing gateway settings: " + ", ".join(missing))

    user_id = "poc-e2e-" + uuid.uuid4().hex
    headers = {"X-User-ID": user_id}
    credential_id = agent_id = session_id = None

    with TestClient(app) as client:
        try:
            response = client.post(
                "/credential/",
                headers=headers,
                json={"data": {
                    "type": "openai_credential",
                    "name": "temporary-poc-credential",
                    "api_key": os.environ["SIRIO_API_KEY"],
                    "base_url": os.environ["SIRIO_BASE_URL"],
                }},
            )
            assert response.status_code == 201, response.text
            payload = response.json()
            credential_id = payload.get("credential_id") or payload.get("id")
            assert credential_id

            response = client.post(
                "/agent/",
                headers=headers,
                json={
                    "name": "temporary-poc-agent",
                    "system_prompt": "Reply briefly. This is a service integration test.",
                },
            )
            assert response.status_code == 201, response.text
            payload = response.json()
            agent_id = payload.get("agent_id") or payload.get("id")
            assert agent_id

            response = client.post(
                "/sessions/",
                headers=headers,
                json={
                    "agent_id": agent_id,
                    "name": "temporary-poc-session",
                    "chat_model_config": {
                        "type": "chat_model",
                        "credential_id": credential_id,
                        "model": os.environ["SIRIO_MODEL"],
                        "parameters": {"max_tokens": 64},
                    },
                },
            )
            assert response.status_code == 201, response.text
            payload = response.json()
            session_id = payload.get("session_id") or payload.get("id")
            assert session_id

            chat_payload = {
                "agent_id": agent_id,
                "session_id": session_id,
                "input": UserMsg(name="user", content="Reply with ready.").model_dump(mode="json"),
            }
            response = client.post("/chat/", headers=headers, json=chat_payload)
            assert response.status_code == 200, response.text
            duplicate = client.post("/chat/", headers=headers, json=chat_payload)
            assert duplicate.status_code == 409, duplicate.text

            with client.stream(
                "GET",
                f"/sessions/{session_id}/stream",
                headers=headers,
                params={"agent_id": agent_id},
            ) as stream:
                assert stream.status_code == 200
                first_data = next((line for line in stream.iter_lines() if line.startswith("data:")), None)
                assert first_data is not None, "SSE stream produced no event data"
                assert "text/event-stream" in stream.headers.get("content-type", "")
        finally:
            if session_id:
                client.delete(f"/sessions/{session_id}", headers=headers)
            if agent_id:
                client.delete(f"/agent/{agent_id}", headers=headers)
            if credential_id:
                client.delete(f"/credential/{credential_id}", headers=headers)
