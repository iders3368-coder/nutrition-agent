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


# 演示脚本：一个「睡眠+精力困扰、想减重、久坐」的 35 岁女性档案。
# 话术集中在此处，后端换文案或换阶段闸口时只改这里，不改驱动逻辑。
OPENING_REPLIES = {
    "OPENING_INTRO": "为我自己评测",
    "OPENING_NAME_INPUT": "小明",
    "OPENING_SEX": "女",
    "OPENING_PROFILE_ASK": "35岁，170cm，76kg",
}
STAGE_NARRATIVES = {
    "health_concerns": "我最近睡眠不好，入睡慢，白天精力也不足，想减掉几公斤体重，已经持续两周了。",
    "lifestyle": "我每周运动三次，每次跑步30分钟，平时久坐，每天盯屏幕8小时，晚上经常熬夜刷手机。",
    "medical_history": "我没有确诊疾病，目前没有在用药物，也没有过敏史。",
}
FOLLOWUP_REPLY = "大概就是这样，持续两周左右了，没有其他要补充的。"
MEDICAL_MISSING_REPLIES = {
    "disease": "我没有确诊疾病。",
    "medication": "目前没有在用药物。",
    "allergy": "我没有过敏史。",
}
BANK_VALUES = {
    "NQ-001": "female", "NQ-002": 35, "NQ-003": 170, "NQ-004": 76,
    "NQ-005": "none", "NQ-006": "sedentary",
}
NUMERIC_BY_UNIT = {"cm": 170, "kg": 76, "岁": 35}
NO_like = ("none", "no", "never", "null")


def scripted_answer(question: dict) -> tuple:
    """返回 (value, skipped)。题库外的新题按题型推导，推不出就显式报错而不是悄悄跳过。"""
    question_id = question["id"]
    if question_id in BANK_VALUES:
        return BANK_VALUES[question_id], False
    kind = question.get("answerType")
    options = question.get("options") or []
    if kind == "single_choice":
        for option in options:
            if str(option.get("value", "")).lower() in NO_like:
                return option["value"], False
        if options:
            return options[0]["value"], False
    if kind == "multi_choice":
        none_values = [o["value"] for o in options if str(o.get("value", "")).lower() in NO_like]
        if none_values:
            return none_values, False
        return ([options[0]["value"]] if options else []), False
    if kind in {"short_text", "text"}:
        return "无", False
    if kind == "boolean":
        return False, False
    if kind in {"number", "integer", "decimal"}:
        default = NUMERIC_BY_UNIT.get(str(question.get("unit", "")))
        if default is None:
            default = question.get("min")
        if default is not None:
            return default, False
    if not question.get("required", True):
        return None, True
    raise RuntimeError(f"Demo has no scripted answer for required question: {question}")


async def run_demo() -> dict:
    load_windows_user_environment()
    app = create_app()
    user_id = f"demo-v4-{uuid4().hex}"
    session_id = None
    demo_output = None
    transcript: list[tuple] = []
    bmi_announcements: list[str] = []
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://demo.local") as client:
            headers = {"X-User-ID": user_id}

            async def request(method: str, path: str, **kwargs):
                response = await client.request(method, path, headers=headers, **kwargs)
                if response.is_error:
                    raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
                return response.json()

            async def send_message(base: str, message: str) -> dict:
                accepted = await request("POST", f"{base}/messages", json={"message": message})
                if accepted.get("blocked"):
                    return accepted
                return await request("POST", f"{base}/interpretations", json={"inputId": accepted["input"]["id"]})

            async def confirm_all_candidates(base: str) -> None:
                """演示用户对所有确认卡一律点「确认」，直到本会话再无候选。
                这是唯一的确认出口：确认响应里可能捎带 BMI_REPORT 等播报事件，必须在此收集，
                只看卡片不读事件的确认写法会把播报吞掉。"""
                for _ in range(12):
                    current = await request("GET", base)
                    pending = [
                        fact["id"] for fact in current.get("facts", [])
                        if fact.get("status") == "candidate"
                    ]
                    if not pending:
                        return
                    for fact_id in pending:
                        result = await request("POST", f"{base}/facts/{fact_id}", json={"action": "confirm"})
                        for event in result.get("events", []):
                            if event.get("type") == "BMI_REPORT":
                                bmi_announcements.append(event.get("text") or "")
                                transcript.append(("bmi_report", event.get("text")))

            async def reply(base: str, label: str, message: str) -> dict:
                transcript.append((label, message[:24]))
                result = await send_message(base, message)
                await confirm_all_candidates(base)
                return result

            async def collect_conversation(base: str) -> None:
                """事件驱动的收集主干：任何时刻只处理后端给出的那一个待答交互。
                开场序列 / 阶段开场白 / 话题追问 / 确认卡 / 题库题 / 阶段收尾各有出口，
                因此后端调整对话流时不需要再改驱动逻辑（旧版按「阶段==题库题」硬写，
                开场序列一加进来就当场崩在第一步）。"""
                narrative_attempts: dict[str, int] = {}
                report_pends = 0
                for _ in range(90):
                    current = await request("GET", base)
                    if current.get("status") != "collecting":
                        return
                    stage = current["stage"]
                    nxt = await request("GET", f"{base}/next-question")
                    kind = nxt.get("type")
                    awaiting = nxt.get("awaiting") or {}
                    await_type = awaiting.get("type")

                    if kind == "question":
                        question = nxt["question"]
                        value, skipped = scripted_answer(question)
                        transcript.append(("question", question["id"]))
                        await request("POST", f"{base}/answers", json={
                            "questionId": question["id"], "value": value, "skipped": skipped,
                        })
                        continue
                    if await_type in OPENING_REPLIES:
                        await reply(base, "opening", OPENING_REPLIES[await_type])
                        continue
                    if await_type == "FACT_CONFIRMATION_REQUIRED":
                        await confirm_all_candidates(base)
                        continue
                    if await_type == "STAGE_OPENING":
                        narrative_attempts[stage] = narrative_attempts.get(stage, 0) + 1
                        await reply(base, f"narrative:{stage}", STAGE_NARRATIVES[stage])
                        continue
                    if await_type == "BMI_REPORT":
                        # BMI 由 next-question 直接给出时（未经确认卡）同样计入播报次数
                        bmi_announcements.append(awaiting.get("text") or "")
                        continue
                    if await_type == "REPORT_PENDING":
                        # 报告步骤在 SOP 内部已算完分并把状态翻到 report_ready，
                        # 这里不再向用户索要任何输入，只让外层循环回读一次状态。
                        transcript.append(("report_pending", stage))
                        report_pends += 1
                        if report_pends > 2:
                            raise RuntimeError("REPORT_PENDING repeated without reaching report_ready")
                        continue
                    if await_type == "STAGE_AWAITING":
                        blocking = awaiting.get("blocking")
                        if blocking in {"topic_question", "extension_question"}:
                            await reply(base, f"followup:{blocking}", FOLLOWUP_REPLY)
                            continue
                        if blocking == "narrative_request":
                            missing = awaiting.get("missingTypes") or []
                            if missing:
                                kinds = [MEDICAL_MISSING_REPLIES[item] for item in missing]
                                await reply(base, "medical_missing", " ".join(kinds))
                                continue
                            if narrative_attempts.get(stage, 0) < 2:
                                narrative_attempts[stage] = narrative_attempts.get(stage, 0) + 1
                                await reply(base, f"narrative:{stage}", STAGE_NARRATIVES[stage])
                                continue
                            await reply(base, f"stage_exit:{stage}", "我没有要补充的了。")
                            continue
                        raise RuntimeError(f"Unhandled STAGE_AWAITING blocking: {awaiting}")
                    raise RuntimeError(f"Unhandled awaiting state: {nxt}")
                    if kind == "stage_complete":
                        if nxt.get("nextStage") != stage:
                            continue
                        await request("POST", f"{base}/advance", json={"stage": stage})
                        continue
                    if kind == "urgent":
                        return
                    raise RuntimeError(f"Unhandled next-question state: {nxt}")
                raise RuntimeError("Demo collection exceeded 90 interactions without finishing")

            session = await request("POST", "/api/health/sessions")
            session_id = session["id"]
            base = f"/api/health/sessions/{session_id}"
            try:
                await request("POST", f"{base}/consent", json={"granted": True})

                # 对话式收集：不再假设「阶段 == 题库题」，由统一状态机按后端事件驱动。
                # 开场序列、阶段开场白、话题追问、确认卡、题库题、阶段收尾各走各的出口。
                await collect_conversation(base)
                # 铁律：BMI 必须被正式播报，且整场只播报一次
                if len(bmi_announcements) != 1:
                    raise RuntimeError(f"BMI must be announced exactly once, got {bmi_announcements}")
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
                # 安全门演示要验的是「过敏原命中即剔除」这条确定性逻辑，不是检索质量。
                # 早先用模型解析出的事实拼 query 再语义检索 P-CoQ10，事实措辞一变就取不到，
                # 整个断言随之随机翻转；改为直接从粒子语料按 particleId 取该条证据。
                retriever = KnowledgeRetriever()
                coq_entry = next(
                    (entry for entry in retriever.entries["particle"] if entry.get("particleId") == "P-CoQ10"),
                    None,
                )
                if coq_entry is None:
                    raise RuntimeError("P-CoQ10 is absent from the particle corpus")
                particle_evidence = [{"kb": "particle", **coq_entry, "retrievalScore": 0}]
                coq_source = particle_evidence[0]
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
                    "interactionTrace": transcript[:80],
                    "interactionCount": len(transcript),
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
    # 对话式主干每轮都要过模型（解析 / 话题探测 / 兮兮回复），整场比旧的「逐题作答」慢得多，
    # 且耗时随模型时延波动很大（实测 2.5 分钟到 7 分钟以上都出现过），上界放宽到 900 秒；
    # 仍然必须有上界，不能挂死。超时可用 DEMO_TIMEOUT_SECONDS 调。
    timeout_seconds = float(os.getenv("DEMO_TIMEOUT_SECONDS", "900"))
    try:
        print(json.dumps(asyncio.run(asyncio.wait_for(run_demo(), timeout=timeout_seconds)),
                         ensure_ascii=False, indent=2))
    except (asyncio.TimeoutError, TimeoutError):
        # TimeoutError 的 str() 是空串，早先只打 {exc} 会输出「Demo failed: 」这种无信息行
        print(f"Demo failed [TimeoutError]: 超过 {timeout_seconds:.0f} 秒未完成，"
              f"可用 DEMO_TIMEOUT_SECONDS 放宽上界", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"Demo failed [{type(exc).__name__}]: {exc}", file=sys.stderr)
        raise SystemExit(1)
