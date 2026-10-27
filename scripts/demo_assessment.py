from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.app import create_app  # noqa: E402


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


async def run_demo() -> dict:
    load_windows_user_environment()
    app = create_app()
    user_id = f"demo-v4-{uuid4().hex}"
    session_id = None
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://demo.local") as client:
            headers = {"X-User-ID": user_id}

            async def request(method: str, path: str, **kwargs):
                response = await client.request(method, path, headers=headers, **kwargs)
                if response.is_error:
                    raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
                return response.json()

            async def confirm_cards(base: str, cards: list[dict]) -> None:
                current = await request("GET", base)
                candidates = {
                    fact["id"] for fact in current.get("facts", [])
                    if fact.get("status") == "candidate"
                }
                for card in cards:
                    fact_id = card.get("factId")
                    if card.get("status") == "awaiting_confirmation" and fact_id in candidates:
                        await request("POST", f"{base}/facts/{fact_id}", json={"action": "confirm"})

            async def skip_optional_questions_for_active_stage(base: str) -> dict:
                while True:
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        return {"type": "terminal", "stage": current.get("stage")}
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] != "question" or nxt.get("stage") != current["stage"]:
                        return nxt
                    if nxt["question"].get("required", True):
                        return nxt
                    await request("POST", f"{base}/answers", json={
                        "questionId": nxt["question"]["id"], "value": None, "skipped": True,
                    })

            session = await request("POST", "/api/health/sessions")
            session_id = session["id"]
            base = f"/api/health/sessions/{session_id}"
            try:
                await request("POST", f"{base}/consent", json={"granted": True})

                # Basic information: answer required questions and skip optional ones.
                answers = {
                    "MR-001": "female", "MR-002": 35, "MR-003": "none",
                    "MR-004": 170, "MR-005": 76, "MR-006": [],
                }
                while True:
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] == "awaiting" and nxt["stage"] == "health_concerns":
                        break
                    if nxt["type"] != "question":
                        raise RuntimeError(f"Unexpected basic-info event: {nxt}")
                    question = nxt["question"]
                    value = answers.get(question["id"])
                    await request("POST", f"{base}/answers", json={
                        "questionId": question["id"], "value": value,
                        "skipped": value is None or (question["id"] == "MR-006" and value == []),
                    })

                # Health narrative uses the real parser/feedback/extension path.
                result = await request("POST", f"{base}/messages", json={
                    "message": "我最近睡眠不好，入睡慢，白天精力也不足，已经持续两周。",
                })
                await confirm_cards(base, result.get("factCards", []))
                for event in result.get("events", []):
                    if event.get("type") == "EXTENSION_MESSAGE":
                        extension = await request("POST", f"{base}/messages", json={
                            "message": "最近两周几乎每天如此。",
                        })
                        await confirm_cards(base, extension.get("factCards", []))

                # Finish remaining health questions by explicit answers/skips.
                while True:
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] == "awaiting" and nxt["stage"] != "health_concerns":
                        break
                    if nxt["type"] == "stage_complete":
                        break
                    if nxt["type"] != "question":
                        raise RuntimeError(f"Unexpected health event: {nxt}")
                    question = nxt["question"]
                    value = (
                        "none" if question["answerType"] == "single_choice"
                        and any(option["value"] == "none" for option in question.get("options", []))
                        else [] if question["answerType"] == "multi_choice" else False
                    )
                    await request("POST", f"{base}/answers", json={
                        "questionId": question["id"], "value": value,
                        "skipped": not question["required"],
                    })

                # Lifestyle and medical facts use the structured candidate/confirmation protocol.
                current = await request("GET", base)
                if current["stage"] != "lifestyle":
                    raise RuntimeError(f"Expected lifestyle stage, found {current['stage']}")
                await skip_optional_questions_for_active_stage(base)
                lifestyle = await request("POST", f"{base}/messages", json={
                    "message": "我每周运动3次，每次30分钟，平时每天屏幕8小时。",
                })
                await confirm_cards(base, lifestyle.get("factCards", []))
                for _ in range(3):
                    current = await request("GET", base)
                    if current["stage"] != "lifestyle":
                        break
                    await skip_optional_questions_for_active_stage(base)
                    current = await request("GET", base)
                    if current["stage"] != "lifestyle":
                        break
                    confirmed = any(
                        fact.get("stage") == "lifestyle" and fact.get("status") == "confirmed"
                        for fact in current.get("facts", [])
                    )
                    if confirmed:
                        break
                    followup = await request("POST", f"{base}/messages", json={
                        "message": "运动频率每周3次，项目是跑步，每次时长30分钟。",
                    })
                    await confirm_cards(base, followup.get("factCards", []))

                current = await request("GET", base)
                if current["stage"] != "medical_history":
                    raise RuntimeError(f"Expected medical_history stage, found {current['stage']}")
                await skip_optional_questions_for_active_stage(base)
                medical = await request("POST", f"{base}/messages", json={
                    "message": "确诊疾病无，在用药物无，过敏史无。",
                })
                await confirm_cards(base, medical.get("factCards", []))
                for _ in range(3):
                    current = await request("GET", base)
                    confirmed_types = {
                        fact.get("type") for fact in current.get("facts", [])
                        if fact.get("stage") == "medical_history" and fact.get("status") == "confirmed"
                    }
                    missing = {
                        "disease": "确诊疾病无。", "medication": "目前没有在用药物。",
                        "allergy": "过敏史无。",
                    }
                    next_type = next((kind for kind in missing if kind not in confirmed_types), None)
                    if next_type is None:
                        break
                    followup = await request("POST", f"{base}/messages", json={"message": missing[next_type]})
                    await confirm_cards(base, followup.get("factCards", []))

                current = await request("GET", base)
                if current["status"] == "collecting":
                    await skip_optional_questions_for_active_stage(base)
                    current = await request("GET", base)
                    if current["status"] == "collecting":
                        await request("POST", f"{base}/advance", json={"stage": current["stage"]})
                final_session = await request("GET", base)
                if final_session["status"] != "report_ready":
                    raise RuntimeError(
                        f"SOP did not reach report_ready: {final_session['status']} / "
                        f"{final_session['stage']} / {final_session.get('events', [])[-8:]}"
                    )
                final = await request("POST", f"{base}/reports")
                report = final["report"]
                return {
                    "modelMode": "sirio_gateway",
                    "sopVersion": final_session["sopVersion"],
                    "bankVersion": final_session["bankVersion"],
                    "nutritionScore": report["nutritionScore"],
                    "matchedRuleIds": report["nutritionScore"]["matchedRuleIds"],
                    "recommendations": report["recommendations"],
                    "excludedCandidates": report["excludedCandidates"],
                    "reviewStatus": sorted({row["reviewStatus"] for row in report["dimensionRiskMap"]}),
                    "agentMetrics": report.get("agentMetrics"),
                }
            finally:
                if session_id:
                    key = app.state.repository._key(user_id, session_id)
                    await app.state.redis.delete(key, f"{key}:agent-checkpoint")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        print(json.dumps(asyncio.run(run_demo()), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"Demo failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
