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
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.app import create_app  # noqa: E402
from service.agents.question_selector import ModelQuestionSelector  # noqa: E402
from service.engines.questionnaire import QuestionBank  # noqa: E402


def load_windows_user_environment() -> None:
    names = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                for name in names:
                    if not os.getenv(name):
                        try:
                            value, _ = winreg.QueryValueEx(key, name)
                        except FileNotFoundError:
                            continue
                        if value:
                            os.environ[name] = value
        except FileNotFoundError:
            pass
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing model configuration in process and Windows user environment: " + ", ".join(missing))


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
    load_windows_user_environment()
    app = create_app(question_selector=ModelQuestionSelector(strict=True))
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
                consultation = None
                for stage, fact_type, value, excerpt in examples:
                    current = await request("GET", base)
                    if current["stage"] != stage:
                        raise RuntimeError(
                            f"Expected stage {stage}, found {current['stage']}; "
                            f"recent SOP events: {trace[-8:]}"
                        )
                    if stage == "health_concerns":
                        consultation = await request(
                            "POST", f"{base}/messages",
                            json={"message": "本轮只做友好开场，不采集或记录事实，也不要调用工具。请用简短中文回复：您好，我会陪您一步步了解情况。"},
                        )
                        if not consultation.get("reply", "").strip():
                            raise RuntimeError("Consultation agent returned no real model response")
                        if any(marker in consultation["reply"] for marker in ("<|", "tool_calls", "</")):
                            raise RuntimeError("Consultation agent response contains unrendered tool-call markup")
                        trace.extend(consultation.get("events", []))
                        for card in consultation.get("factCards", []):
                            if card["status"] == "awaiting_confirmation":
                                resolved = await request(
                                    "POST", f"{base}/facts/{card['factId']}",
                                    json={"action": "confirm"},
                                )
                                trace.extend(resolved.get("events", []))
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
                model_selected_questions = [
                    event for event in trace
                    if event.get("type") == "ASSESSMENT_QUESTION"
                    and event.get("selectionSource") == "model"
                ]
                if not model_selected_questions:
                    raise RuntimeError("No initial-assessment question was selected by the model")
                if not consultation or not consultation.get("events"):
                    raise RuntimeError("No real consultation-agent event was observed")
                if not final["report"].get("explanation", "").strip():
                    raise RuntimeError("Report agent returned no generated explanation")
                if "演示占位" in final["report"]["explanation"]:
                    raise RuntimeError("Report explanation came from a placeholder instead of the model")
                return {
                    "modelMode": "sirio_gateway",
                    "modelSelectedQuestionCount": len(model_selected_questions),
                    "consultation": {
                        "reply": consultation["reply"],
                        "metrics": consultation["metrics"],
                    },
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
