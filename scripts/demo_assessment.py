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
from service.engines.recommendation import apply_safety_gate, load_particles  # noqa: E402
from service.kb.retrieval import KnowledgeRetriever  # noqa: E402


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
    demo_output = None
    terminal_events: list[dict] = []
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

            async def send_message(base: str, message: str) -> dict:
                accepted = await request("POST", f"{base}/messages", json={"message": message})
                if accepted.get("blocked"):
                    return accepted
                return await request("POST", f"{base}/interpretations", json={"inputId": accepted["input"]["id"]})

            async def skip_optional_questions_for_active_stage(base: str) -> dict:
                while True:
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        terminal_events.append(current)
                        return {"type": "terminal", "stage": current.get("stage"), "events": terminal_events}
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
                    "NQ-001": "female", "NQ-002": 35, "NQ-003": 170,
                    "NQ-004": 76, "NQ-005": "none",
                }
                while True:
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        break
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] == "awaiting" and nxt["stage"] == "health_concerns":
                        break
                    if nxt["type"] != "question":
                        raise RuntimeError(f"Unexpected basic-info event: {nxt}")
                    question = nxt["question"]
                    value = answers.get(question["id"])
                    await request("POST", f"{base}/answers", json={
                        "questionId": question["id"], "value": value,
                        "skipped": value is None,
                    })

                # Health narrative uses the real parser/feedback/extension path.
                result = await send_message(base, "我最近睡眠不好，入睡慢，白天精力也不足，已经持续两周。")
                await confirm_cards(base, result.get("factCards", []))
                for event in result.get("events", []):
                    if event.get("type") == "EXTENSION_MESSAGE":
                        extension = await send_message(base, "最近两周几乎每天如此。")
                        await confirm_cards(base, extension.get("factCards", []))

                # Finish remaining health questions by explicit answers/skips.
                while True:
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        break
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] == "awaiting" and nxt["stage"] != "health_concerns":
                        break
                    if nxt["type"] == "stage_complete":
                        break
                    if nxt["type"] != "question":
                        raise RuntimeError(f"Unexpected health event: {nxt}")
                    question = nxt["question"]
                    value = (
                        next((option["value"] for option in question.get("options", []) if option["value"] == "none"), question.get("options", [{}])[0].get("value")) if question["answerType"] == "single_choice"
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
                lifestyle = await send_message(base, "我每周运动3次，每次30分钟，平时每天屏幕8小时。")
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
                    followup = await send_message(base, "运动频率每周3次，项目是跑步，每次时长30分钟。")
                    await confirm_cards(base, followup.get("factCards", []))

                current = await request("GET", base)
                for _ in range(3):
                    if current["stage"] != "lifestyle":
                        break
                    followup = await send_message(base, "运动频率每周3次，项目是跑步，每次时长30分钟。")
                    await confirm_cards(base, followup.get("factCards", []))
                    current = await request("GET", base)
                if current["stage"] != "medical_history":
                    raise RuntimeError(f"Expected medical_history stage, found {current['stage']}")
                while True:
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        break
                    nxt = await request("GET", f"{base}/next-question")
                    if nxt["type"] != "question":
                        break
                    question = nxt["question"]
                    if question["answerType"] == "multi_choice":
                        value = [option["value"] for option in question.get("options", []) if option["value"] == "none"]
                    elif question["answerType"] in {"short_text", "text"}:
                        value = "无"
                    else:
                        value = question.get("options", [{}])[0].get("value")
                    await request("POST", f"{base}/answers", json={"questionId": question["id"], "value": value})
                current = await request("GET", base)
                medical = {"factCards": []}
                if current.get("status") == "collecting":
                    medical = await send_message(base, "确诊疾病无，在用药物无，过敏史无。")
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
                    followup = await send_message(base, missing[next_type])
                    await confirm_cards(base, followup.get("factCards", []))

                for _ in range(5):
                    current = await request("GET", base)
                    if current["status"] != "collecting":
                        break
                    await skip_optional_questions_for_active_stage(base)
                    current = await request("GET", base)
                    if current["status"] != "collecting":
                        break
                    await request("POST", f"{base}/advance", json={"stage": current["stage"]})
                final_session = await request("GET", base)
                if final_session["status"] != "report_ready":
                    raise RuntimeError(
                        f"SOP did not reach report_ready: {final_session['status']} / "
                        f"{final_session['stage']} / {final_session.get('events', [])[-8:]}"
                    )
                final = await request("POST", f"{base}/reports")
                report = final["report"]
                if not report["recommendations"]:
                    raise RuntimeError("Sleep+energy demo profile produced no safety-gated recommendation")

                confirmed_facts = [fact for fact in final_session.get("facts", []) if fact.get("status") == "confirmed"]
                allergy_fact = next((fact for fact in confirmed_facts if fact.get("type") == "allergy"), None)
                if allergy_fact is None:
                    raise RuntimeError("The demo safety scenario requires an explicitly confirmed allergy status")
                allergy_facts = [dict(fact) for fact in confirmed_facts]
                allergy_facts[allergy_facts.index(allergy_fact)]["value"] = "大豆过敏"
                query = " ".join(str(fact.get("value", "")) for fact in confirmed_facts)
                particle_evidence = KnowledgeRetriever().search(query, ("particle",), 50)
                coq_source = next((row for row in particle_evidence if row.get("particleId") == "P-CoQ10"), None)
                if coq_source is None:
                    raise RuntimeError("P-CoQ10 source was not retrieved for the allergy safety scenario")
                coq_candidate = {
                    "particleId": "P-CoQ10",
                    "dailyUnits": 1,
                    "reason": "演示安全门：已确认精力困扰时核验辅酶Q10候选，并使用独立的大豆过敏档案。",
                    "factIds": [fact["id"] for fact in confirmed_facts if fact.get("stage") == "health_concerns"][:1],
                    "sourceIds": [coq_source["id"]],
                }
                allergy_scenario = apply_safety_gate(
                    [coq_candidate], load_particles(), allergy_facts, particle_evidence,
                )
                if allergy_scenario["recommendations"] or not any(
                    "allergen:soy" in item.get("exclusionReasons", [])
                    for item in allergy_scenario["excludedCandidates"]
                ):
                    raise RuntimeError("The allergy safety scenario did not exclude P-CoQ10 for allergen:soy")
                demo_output = {
                    "modelMode": "sirio_gateway",
                    "sopVersion": final_session["sopVersion"],
                    "bankVersion": final_session["bankVersion"],
                    "nutritionScore": report["nutritionScore"],
                    "matchedRuleIds": report["nutritionScore"]["matchedRuleIds"],
                    "recommendations": report["recommendations"],
                    "excludedCandidates": report["excludedCandidates"],
                    "allergySafetyScenario": allergy_scenario,
                    "reviewStatus": sorted({row["reviewStatus"] for row in report["dimensionRiskMap"]}),
                    "agentMetrics": report.get("agentMetrics"),
                }
                return demo_output
            finally:
                if session_id:
                    key = app.state.repository._key(user_id, session_id)
                    cleanup_task = asyncio.create_task(
                        app.state.redis.delete(key, f"{key}:agent-checkpoint")
                    )
                    done, _ = await asyncio.wait({cleanup_task}, timeout=2)
                    if done:
                        cleanup_task.result()
                        cleanup_status = "completed"
                    else:
                        cleanup_task.cancel()
                        cleanup_status = "cleanup_timeout"
                    if demo_output is not None:
                        demo_output["cleanupStatus"] = cleanup_status


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        print(json.dumps(asyncio.run(asyncio.wait_for(run_demo(), timeout=90)), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"Demo failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
