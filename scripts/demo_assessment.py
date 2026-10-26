from __future__ import annotations

import asyncio
from collections import Counter
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from agentscope.message import Msg, TextBlock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.app import create_app  # noqa: E402
from service.engines.questionnaire import QuestionBank  # noqa: E402


class PlaceholderReportAgent:
    async def reply(self, message):
        return Msg(
            name="demo-report-placeholder",
            role="assistant",
            content=[TextBlock(text="演示占位：报告说明由已确认事实与规则结果生成；未调用模型。")],
        )


def safe_answer(question: dict, answers: dict, bank: QuestionBank):
    kind = question["answerType"]
    if kind == "single_choice":
        candidates = [option["value"] for option in question["options"]]
    elif kind == "multi_choice":
        candidates = [[option["value"]] for option in question["options"]]
    else:
        candidates = [False, True]

    for value in candidates:
        signals = bank.triggered_signals({**answers, question["id"]: value})
        if not any(signal["level"] == "urgent" for signal in signals):
            return value
    if not question.get("required", True):
        return None
    raise RuntimeError(f"No non-urgent answer is available for {question['id']}")


async def run_demo() -> dict:
    gateway_configured = all(os.getenv(name) for name in (
        "SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL",
    ))
    if not gateway_configured:
        import service.sop.runtime as sop_runtime

        sop_runtime.create_report_agent = PlaceholderReportAgent
    app = create_app()
    bank: QuestionBank = app.state.bank
    user_id = f"demo-{uuid4().hex}"
    session_id = None
    trace: list[dict] = []

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://demo.local") as client:
            headers = {"X-User-ID": user_id}

            async def request(method: str, path: str, **kwargs):
                response = await client.request(method, path, headers=headers, **kwargs)
                if response.is_error:
                    raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
                return response.json()

            try:
                session = await request("POST", "/api/health/sessions")
                session_id = session["id"]
                base = f"/api/health/sessions/{session_id}"
                await request("POST", f"{base}/consent", json={"granted": True})

                for _ in range(len(bank.questions) + 5):
                    result = await request("GET", f"{base}/next-question")
                    trace.extend(result.get("events", []))
                    if result["type"] == "urgent":
                        raise RuntimeError("Demo answers unexpectedly triggered urgent blocking")
                    if result["type"] == "stage_complete":
                        break
                    if result["type"] == "topic_opened":
                        continue
                    question = result["question"]
                    value = safe_answer(question, session["answers"], bank)
                    answer = await request("POST", f"{base}/answers", json={
                        "questionId": question["id"],
                        "value": value,
                        "skipped": value is None,
                    })
                    session = answer["session"]
                    trace.extend(answer.get("events", []))
                else:
                    raise RuntimeError("Screening did not reach its completion condition")

                examples = [
                    ("basic_info", "profile", {"age": 35, "height_cm": 170, "weight_kg": 68}, "已确认的基础信息示例"),
                    ("health_concerns", "symptom", {"concern": "希望改善日常精力"}, "用户希望改善日常精力"),
                    ("lifestyle", "lifestyle_habit", {"sleep_hours": 7}, "平均每晚睡眠约七小时"),
                    ("medical_history", "disease", {"condition": "无已知慢性病"}, "用户表示目前无已知慢性病"),
                ]
                for stage, fact_type, value, excerpt in examples:
                    current = await request("GET", base)
                    if current["stage"] != stage:
                        raise RuntimeError(
                            f"Expected stage {stage}, found {current['stage']}; "
                            f"recent SOP events: {trace[-8:]}"
                        )
                    interpreted = await request("POST", f"{base}/interpretations", json={
                        "input": {
                            "id": f"demo-input-{uuid4().hex}",
                            "modality": "text",
                            "capturedAt": datetime.now(timezone.utc).isoformat(),
                            "reference": f"demo://{session_id}/{stage}",
                        },
                        "interpretation": {
                            "candidates": [{
                                "id": f"demo-fact-{uuid4().hex}",
                                "type": fact_type,
                                "value": value,
                                "stage": stage,
                                "evidence": {"excerpt": excerpt},
                            }],
                            "analysisEvents": [],
                        },
                    })
                    trace.extend(interpreted.get("events", []))
                    for card in interpreted.get("factCards", []):
                        if card["status"] == "awaiting_confirmation":
                            resolved = await request(
                                "POST", f"{base}/facts/{card['factId']}",
                                json={"action": "confirm"},
                            )
                            trace.extend(resolved.get("events", []))
                final_session = await request("GET", base)
                if final_session["status"] != "report_ready":
                    raise RuntimeError(f"SOP finished in unexpected state: {final_session['status']}")
                final = await request("POST", f"{base}/reports")
                return {
                    "modelMode": "sirio_gateway" if gateway_configured else "fallback_placeholder_report",
                    "sessionId": session_id,
                    "bankVersion": final_session["bankVersion"],
                    "sopVersion": final_session["sopVersion"],
                    "screeningAnswerCount": len(final_session["answers"]),
                    "confirmedFactCount": sum(f.get("status") == "confirmed" for f in final_session["facts"]),
                    "eventCounts": dict(Counter(event["type"] for event in trace)),
                    "report": final["report"],
                }
            finally:
                if session_id:
                    await app.state.redis.delete(
                        app.state.repository._key(user_id, session_id),
                        f"{app.state.repository._key(user_id, session_id)}:agent-checkpoint",
                    )


if __name__ == "__main__":
    try:
        print(json.dumps(asyncio.run(run_demo()), ensure_ascii=False, indent=2))
    except Exception as error:
        print(f"Demo failed: {error}", file=sys.stderr)
        raise SystemExit(1)
