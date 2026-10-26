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
                        invalid_reply = None
                        for attempt in range(3):
                            message = (
                                "Please greet me briefly in Chinese. Do not call any tools."
                                if attempt == 0 else
                                "Reply again with only one short, user-facing Chinese greeting. Do not include analysis, instructions, markup, or tool calls."
                            )
                            candidate_reply = await request(
                                "POST", f"{base}/messages", json={"message": message},
                            )
                            trace.extend(candidate_reply.get("events", []))
                            text = candidate_reply.get("reply", "").strip()
                            blocked = (
                                "<|", "tool_calls", "</", "Candidate facts", "The user has instructed:",
                                "So I should", "If asked,", "available tools are", "Your available tools",
                                "skip_current_stage", "propose_candidate_fact", "go_back_one_question",
                                "system prompt", "developer instruction", "internal analysis", "\n---\n",
                            )
                            if text and not any(marker in text for marker in blocked):
                                consultation = candidate_reply
                                break
                            invalid_reply = text or "empty model response"
                        if consultation is None:
                            raise RuntimeError(f"Consultation agent produced no renderable reply after 3 real calls: {invalid_reply[:120]}")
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
                report = final["report"]
                dimensions = report.get("dimensionRiskMap", [])
                if len(dimensions) != 16:
                    raise RuntimeError(f"Expected 16 report dimensions, found {len(dimensions)}")
                for item in dimensions:
                    for field in ("riskReason", "lifestyleAdvice", "supplementAdvice"):
                        if not item.get(field, "").strip():
                            raise RuntimeError(f"Dimension {item.get('id')} is missing {field}")
                    if item.get("knowledgeStatus") not in {"approved", "placeholder_only", "no_reliable_basis"}:
                        raise RuntimeError(f"Dimension {item.get('id')} has no evidence status")
                    if item.get("knowledgeStatus") == "no_reliable_basis" and "暂无可靠依据" not in item["supplementAdvice"]:
                        raise RuntimeError(f"Dimension {item.get('id')} must disclose missing supplement evidence")
                if report.get("particleClaims"):
                    raise RuntimeError("Placeholder particle corpus must not produce product claims")
                report_view = {
                    "id": report["id"],
                    "kind": report["kind"],
                    "nutritionScore": report["nutritionScore"],
                    "stageCoverage": report["stageCoverage"],
                    "dimensions": [{
                        key: item[key] for key in (
                            "id", "label", "status", "level", "riskReason",
                            "lifestyleAdvice", "supplementAdvice", "knowledgeStatus",
                            "knowledgeSources", "sourceReferences",
                        )
                    } for item in dimensions],
                    "explanation": report["explanation"],
                    "agentMetrics": report.get("agentMetrics"),
                }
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
                    "report": report_view,
                }
            finally:
                if session_id:
                    await app.state.redis.delete(
                        app.state.repository._key(user_id, session_id),
                        f"{app.state.repository._key(user_id, session_id)}:agent-checkpoint",
                    )


if __name__ == "__main__":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
        print(json.dumps(asyncio.run(run_demo()), ensure_ascii=False, indent=2))
    except Exception as error:
        print(f"Demo failed: {error}", file=sys.stderr)
        raise SystemExit(1)
