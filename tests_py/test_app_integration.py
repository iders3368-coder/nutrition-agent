from __future__ import annotations

from fastapi.testclient import TestClient

from service.app import app


def test_redis_backed_assessment_flow_and_urgent_stop():
    headers = {"X-User-ID": "integration-poc-user"}
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["redis"] == "ok"

        created = client.post("/api/health/sessions", headers=headers)
        assert created.status_code == 200
        session_id = created.json()["id"]
        consent = client.post(
            f"/api/health/sessions/{session_id}/consent",
            headers=headers,
            json={"granted": True},
        )
        assert consent.status_code == 200
        early_advance = client.post(
            f"/api/health/sessions/{session_id}/advance",
            headers=headers,
            json={},
        )
        assert early_advance.status_code == 409

        answers = [
            ("MR-001", "male"),
            ("MR-006", []),
            ("MR-007", []),
            ("MR-008", []),
            ("MR-009", ["digestion"]),
            ("MR-010", ["none"]),
        ]
        for question_id, value in answers:
            response = client.post(
                f"/api/health/sessions/{session_id}/answers",
                headers=headers,
                json={"questionId": question_id, "value": value},
            )
            assert response.status_code == 200, response.text

        next_item = client.get(
            f"/api/health/sessions/{session_id}/next-question",
            headers=headers,
        ).json()
        assert next_item["question"]["id"] == "DG-001"

        for question_id, value in [
            ("DG-001", ["none"]),
            ("DG-002", "daily"),
            ("DG-003", "bloody"),
        ]:
            response = client.post(
                f"/api/health/sessions/{session_id}/answers",
                headers=headers,
                json={"questionId": question_id, "value": value},
            )
            assert response.status_code == 200, response.text

        session = client.get(f"/api/health/sessions/{session_id}", headers=headers).json()
        assert session["status"] == "blocked_for_urgent_care"
        denied = client.get(
            f"/api/health/sessions/{session_id}/next-question",
            headers=headers,
        )
        assert denied.status_code == 409
