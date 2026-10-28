from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from agentscope.message import UserMsg
from agentscope.state import AgentState
from agentscope.sop import SOPRunState

from ..data_loader import persona_data, persona_template
from ..agents.reply import (
    describe_candidates,
    generate_consultant_reply,
    parse_basic_profile,
    profile_candidates,
)
from ..agents.understanding import (
    concern_candidate,
    lifestyle_candidate,
    parse_medical_history,
    parse_health_concerns,
    parse_lifestyle,
)
from ..agents.extension import classify_extension_answer, propose_extension
from ..agents.probe import probe_topic
from ..engines.analysis import compute_bmi
from ..engines.questionnaire import QuestionBank
from ..engines.sessions import add_candidate_fact, confirm_fact, apply_interpretation
from .definition import SOP_VERSION
from .runtime import run_assessment_sop


REFUSAL_PATTERN = re.compile(
    r"^(没有|没了|没啦|没有了|没别的|没其他|没有要补充的|没有补充|不知道|不清楚|无|没有了|"
    r"就这些|这样|就这样|不用了|暂时不了)[。！.!~～]?$"
)


def is_refusal(text: str) -> bool:
    """用户明确表示没有更多补充：必须作为追问出口，不得继续追问。"""
    cleaned = (text or "").strip()
    return bool(cleaned) and len(cleaned) <= 12 and bool(REFUSAL_PATTERN.match(cleaned))


class AssessmentOrchestrator:
    def __init__(self, bank: QuestionBank, repository, question_selector=None):
        self.bank = bank
        self.repository = repository
        self.question_selector = question_selector

    def _stage_label(self, stage: str) -> str:
        return persona_data()["templates"].get("stageLabels", {}).get(stage, stage)

    @staticmethod
    def _remember(session: dict[str, Any], role: str, text: str) -> None:
        """统一会话记忆：所有模型调用共享同一份对话记录，避免重复提问。"""
        cleaned = (text or "").strip()
        if not cleaned:
            return
        history = session.setdefault("conversation", [])
        if history and history[-1].get("role") == role and history[-1].get("text") == cleaned:
            return
        history.append({"role": role, "text": cleaned[:400]})
        del history[:-24]

    @staticmethod
    def _known_summary(session: dict[str, Any]) -> str:
        """已确认事实 + 已答题，作为"不要再问这些"的依据。"""
        parts = []
        for fact in session.get("facts", []):
            if fact.get("status") != "confirmed":
                continue
            parts.append(f"{fact.get('type')}={fact.get('value')}")
        for question_id, answer in (session.get("answers") or {}).items():
            parts.append(f"{question_id}={answer}")
        return "；".join(parts) if parts else "（暂无）"

    def _pending_text(self, session: dict[str, Any]) -> str:
        """本轮需要用户补什么。有未确认卡片时不再抛新问题（单交互闸口）。"""
        open_candidates = [
            fact for fact in session.get("facts", [])
            if fact.get("stage") == session["stage"] and fact.get("status") == "candidate"
        ]
        if open_candidates:
            return "（无，请先确认上方卡片）"
        pending_extension = session.get("pendingExtension")
        if pending_extension:
            return pending_extension["questionText"]
        if session.get("pendingLifestyleEvidence"):
            return persona_template("lifestyleMissing")
        return "（无）"

    def _analysis_text(self, session: dict[str, Any]) -> str:
        """纯代码分析结果（当前为 BMI），只在尚未播报过时告知一次，避免每轮重复。"""
        if session.get("analysisShared"):
            return ""
        profile = self._profile_values(session)
        bmi = compute_bmi(profile.get("height"), profile.get("weight"))
        if bmi:
            return f"BMI {bmi['bmi']}，处于{bmi['label']}"
        return ""

    def _profile_values(self, session: dict[str, Any]) -> dict[str, Any]:
        """已确认事实 + 已答题答案中的 profile 字段值（题库 profileFields 为映射来源）。"""
        values: dict[str, Any] = {}
        by_field: dict[str, dict[str, Any]] = {}
        for question in self.bank.questions:
            for field in question.get("profileFields", []):
                by_field.setdefault(field, question)
        for fact in session.get("facts", []):
            if fact.get("type") != "profile" or fact.get("status") != "confirmed":
                continue
            values.update(fact.get("value") or {})
        for field, question in by_field.items():
            answer = session.get("answers", {}).get(question["id"])
            if answer is not None and not isinstance(answer, dict):
                values.setdefault(field, answer)
        return values

    def _sync_profile_answers(self, session: dict[str, Any]) -> None:
        """已确认的 profile 事实自动满足对应题库题（校验选项值/数值范围），不重复提问。"""
        by_field: dict[str, dict[str, Any]] = {}
        for question in self.bank.questions:
            for field in question.get("profileFields", []):
                by_field.setdefault(field, question)
        for fact in session.get("facts", []):
            if fact.get("type") != "profile" or fact.get("status") != "confirmed":
                continue
            for field, value in (fact.get("value") or {}).items():
                question = by_field.get(field)
                if not question or question["id"] in session["answers"]:
                    continue
                if question["answerType"] == "single_choice" and value in {
                    option["value"] for option in question["options"]
                }:
                    session["answers"][question["id"]] = value
                elif question["answerType"] == "number" and isinstance(value, (int, float)) \
                        and (question.get("min") is None or value >= question["min"]) \
                        and (question.get("max") is None or value <= question["max"]):
                    session["answers"][question["id"]] = value

    async def restore(self, user_id: str, session: dict[str, Any]) -> tuple[SOPRunState, AgentState]:
        checkpoint = await self.repository.get_agent_checkpoint(user_id, session["id"])
        if checkpoint is None:
            return SOPRunState(id=session["id"]), AgentState(session_id=session["id"])
        if checkpoint.get("sopVersion") != SOP_VERSION or checkpoint.get("bankVersion") != self.bank.version:
            raise ValueError("The agent checkpoint SOP or question-bank version is no longer available")
        return (
            SOPRunState.model_validate(checkpoint["sopRunState"]),
            AgentState.model_validate(checkpoint["agentState"]),
        )

    async def run(
        self,
        user_id: str,
        session: dict[str, Any],
        inputs: Msg | None = None,
        states: tuple[SOPRunState, AgentState] | None = None,
    ) -> list[dict[str, Any]]:
        sop_state, agent_state = states or await self.restore(user_id, session)
        engine, events = await run_assessment_sop(
            self.bank,
            session,
            sop_state,
            inputs,
            self.question_selector,
        )
        await self.persist(user_id, session, engine.state, agent_state)
        return events

    async def resolve_fact(
        self,
        user_id: str,
        session: dict[str, Any],
        fact_id: str,
        action: str,
        value: Any = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        session = confirm_fact(session, fact_id, action, value)
        self._sync_profile_answers(session)
        events = await self.run(
            user_id,
            session,
            UserMsg(name="fact-confirmation", content=f"fact-resolved:{fact_id}"),
        )
        fact = next(item for item in session["facts"] if item["id"] == fact_id)
        if action == "reject":
            response = persona_template("refusalAck")
        else:
            response = persona_template("confirmEcho", fact=fact.get("value", {}))
        events.append({"type": "FACT_RESOLUTION", "factId": fact_id, "action": action, "text": response})
        return session, events

    async def interpret(
        self,
        user_id: str,
        session: dict[str, Any],
        input_record: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        modality = input_record.get("modality")
        transcript = input_record.get("transcript")
        if modality not in {"voice_transcript", "text_message"} or not transcript:
            analysis_events = [{
                "kind": "quality_issue",
                "message": persona_template(
                    "externalReferenceOnly", modality=modality or "input", reference=input_record.get("reference", "")
                ),
            }]
            result = {"factCards": [], "analysisEvents": analysis_events, "retry": None}
        else:
            candidates = []
            analysis_events = []
            self._remember(session, "user", transcript)
            conversation_lines = [
                f"{'用户' if item.get('role') == 'user' else '兮兮'}：{item.get('text')}"
                for item in session.get("conversation", []) if item.get("text")
            ][-10:]
            pending_extension = session.pop("pendingExtension", None)
            # 只释放属于当前阶段的暂存候选；跨阶段遗留（如推进后残留）直接丢弃，
            # 否则 add_candidate_fact 会抛 422 且会话不落盘，导致后续每轮重复报同一错误
            pending_candidates = [
                candidate for candidate in session.pop("pendingCandidates", [])
                if candidate.get("stage") == session["stage"]
            ]
            if pending_extension and pending_extension.get("stage") != session["stage"]:
                pending_extension = None
            consume_extension = False
            extension_value = ""
            if pending_extension:
                judgement = await classify_extension_answer(
                    pending_extension["questionText"], transcript, pending_extension.get("dimension"),
                )
                consume_extension = judgement.answersPending
                extension_value = (judgement.value or "").strip() or transcript.strip()
            if is_refusal(transcript):
                session.pop("pendingLifestyleEvidence", None)
                # 用户明确表示没有补充：记录阶段收尾，作为该阶段叙述采集的出口
                # （健康诉求阶段的"先述说"闸口也必须能被拒绝回答打开）
                closed = session.setdefault("narrativeClosedStages", [])
                if session["stage"] not in closed:
                    closed.append(session["stage"])
                # 拒绝补充 = 该阶段叙述已开启，三阶段统一置位，否则开场白会反复重发
                narrative_flags = {"health_concerns": "healthNarrativeReceived",
                                   "lifestyle": "lifestyleNarrativeReceived",
                                   "medical_history": "medicalNarrativeReceived"}
                if session["stage"] in narrative_flags:
                    session[narrative_flags[session["stage"]]] = True
                if pending_candidates:
                    for candidate in pending_candidates:
                        value = dict(candidate.get("value") or {})
                        if value.get("duration") in (None, ""):
                            value["duration"] = "未说明"
                        candidate["value"] = value
                    candidates = pending_candidates
                analysis_events.append({
                    "kind": "processed",
                    "message": persona_template(
                        "extensionSkipped" if pending_extension else "narrativeClosed"
                    ),
                })
            elif consume_extension and pending_extension:
                answer = extension_value
                if pending_candidates:
                    asked = pending_extension.get("dimension")
                    for candidate in pending_candidates:
                        value = dict(candidate.get("value") or {})
                        if candidate.get("topic") == asked and value.get("duration") in (None, ""):
                            value["duration"] = answer
                            value["extensionAnswer"] = answer
                        candidate["value"] = value
                    candidates = pending_candidates
                else:
                    fact = {
                        "id": f"fact-{uuid4().hex}", "type": "symptom", "stage": session["stage"],
                        "topic": pending_extension["dimension"], "status": "confirmed",
                        "value": {"dimension": pending_extension["dimension"], "concern": answer},
                        "evidence": {"excerpt": answer},
                        "source": {"modality": modality, "reference": input_record["reference"]},
                        "audit": {"triggeringInputId": pending_extension["inputId"], "questionText": pending_extension["questionText"]},
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                        "confirmedAt": datetime.now(timezone.utc).isoformat(),
                    }
                    session.setdefault("facts", []).append(fact)
                analysis_events.append({
                    "kind": "finding",
                    "message": persona_template("extensionAnswerConfirmed", summary=answer),
                })
            elif session["stage"] == "health_concerns":
                parsed = await parse_health_concerns(transcript)
                session["priorityDimensions"] = list(dict.fromkeys(
                    parsed.priorityDimensions or [item.dimension for item in parsed.items]
                ))
                session["healthNarrativeReceived"] = True
                candidates = [concern_candidate(item, session["stage"]) for item in parsed.items]
                if parsed.items:
                    # 追问循环：围绕诉求持续追问直至信息足够（轮数上限防死循环）
                    topic = "；".join(f"{item.dimension}:{item.concern}" for item in parsed.items)
                    loops = session.get("topicFollowupCount", 0)
                    probe = await probe_topic(self._stage_label(session["stage"]), topic, conversation_lines)
                    if not probe.topicComplete and loops < 3 and probe.followUpQuestion:
                        session["topicFollowupCount"] = loops + 1
                        session["pendingExtension"] = {
                            "dimension": parsed.items[0].dimension,
                            "inputId": input_record["id"],
                            "questionText": probe.followUpQuestion,
                            "stage": session["stage"],
                        }
                        session["pendingCandidates"] = [*pending_candidates, *candidates]
                        candidates = []
                        analysis_events.append({
                            "kind": "next_action",
                            "message": persona_template("derivationIntro") + probe.followUpQuestion,
                            "extensionQuestion": probe.followUpQuestion,
                            "guards": persona_data()["derivationGuards"],
                        })
                    else:
                        session["topicFollowupCount"] = 0
                        analysis_events.append({
                            "kind": "finding",
                            "message": persona_template("narrationFeedback", summary=transcript),
                        })
            elif session["stage"] == "lifestyle":
                session["lifestyleNarrativeReceived"] = True
                # 话题历史累积：追问必须看到之前说过的内容，否则会重复问（用户已说跑步还问几次）
                history = session.setdefault("topicHistory", {}).setdefault("lifestyle", [])
                history.append(transcript.strip())
                combined = "\n".join(history[-6:])
                parsed = await parse_lifestyle(combined)
                complete = [item for item in parsed.items if item.frequency and item.project and item.duration]
                if parsed.items and len(complete) == len(parsed.items):
                    session.pop("pendingLifestyleEvidence", None)
                    session.pop("topicPending", None)
                    session["topicFollowupCount"] = 0
                    session["topicHistory"]["lifestyle"] = []
                    candidates = [lifestyle_candidate(item, session["stage"]) for item in complete]
                else:
                    loops = session.get("topicFollowupCount", 0)
                    probe = await probe_topic(self._stage_label(session["stage"]), combined, conversation_lines)
                    if not probe.topicComplete and loops < 3 and probe.followUpQuestion:
                        # 话题未完：挂起题库题，只等这一个追问的回答（避免双问冲突）
                        session["topicFollowupCount"] = loops + 1
                        session["topicPending"] = {"stage": session["stage"], "questionText": probe.followUpQuestion}
                        session["pendingLifestyleEvidence"] = [combined]
                        analysis_events.append({
                            "kind": "next_action",
                            "message": probe.followUpQuestion,
                            "extensionQuestion": probe.followUpQuestion,
                        })
                    else:
                        # 追问到上限或话题已足够：已收集信息交确认卡，未收集部分交给题库
                        session["topicFollowupCount"] = 0
                        session.pop("topicPending", None)
                        session.pop("pendingLifestyleEvidence", None)
                        session["topicHistory"]["lifestyle"] = []
                        candidates = [lifestyle_candidate(item, session["stage"]) for item in parsed.items]
            elif session["stage"] == "medical_history":
                session["medicalNarrativeReceived"] = True
                parsed = await parse_medical_history(transcript)
                candidates = [{
                    "id": f"fact-{uuid4().hex}", "type": item.factType, "stage": session["stage"],
                    "value": {"value": item.value}, "evidence": {"excerpt": item.evidence},
                } for item in parsed.items]
            elif session["stage"] == "basic_info" and session.get("openingStep") in {
                "whose", "other_name", "sex", "profile_ask",
            }:
                step = session["openingStep"]
                if step == "whose":
                    lowered = transcript.strip()
                    if persona_template("openingWhoseSelf") in lowered or "自己" in lowered:
                        session["whoseChoice"] = "self"
                    elif persona_template("openingWhoseOther") in lowered or "他人" in lowered or "家人" in lowered or "别人" in lowered:
                        session["whoseChoice"] = "other"
                    else:
                        session["whoseChoice"] = "other" if "他" in lowered else "self"
                    session["openingStep"] = "other_name" if session["whoseChoice"] == "other" else "sex"
                    analysis_events.append({"kind": "processed", "message": ""})
                elif step == "other_name":
                    session["assessedPerson"] = transcript.strip()[:20]
                    session["openingStep"] = "sex"
                    analysis_events.append({"kind": "processed", "message": ""})
                elif step == "sex":
                    lowered = transcript.strip().casefold()
                    if "女" in lowered or "f" == lowered:
                        session["openingSex"] = "female"
                    else:
                        session["openingSex"] = "male"
                    session.setdefault("facts", []).append({
                        "id": f"fact-{uuid4().hex}", "type": "profile", "stage": "basic_info",
                        "status": "confirmed", "value": {"sex": session["openingSex"]},
                        "evidence": {"field": "sex", "label": "性别"},
                        "source": {"modality": modality, "reference": input_record["reference"]},
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                        "confirmedAt": datetime.now(timezone.utc).isoformat(),
                    })
                    session["openingStep"] = "profile_ask"
                    analysis_events.append({"kind": "processed", "message": ""})
                else:  # profile_ask：一句话基本信息
                    parsed_profile = await parse_basic_profile(transcript)
                    if parsed_profile.sex is None:
                        parsed_profile.sex = session.get("openingSex")
                    # 性别已在开场确认过，不再重复生成候选
                    if parsed_profile.sex is not None and any(
                        fact.get("type") == "profile" and fact.get("status") == "confirmed"
                        and "sex" in (fact.get("value") or {})
                        for fact in session.get("facts", [])
                    ):
                        parsed_profile.sex = None
                    candidates = profile_candidates(parsed_profile, session["stage"])
                    if candidates:
                        session["openingStep"] = "bmi_report"
                    else:
                        analysis_events.append({
                            "kind": "processed",
                            "message": persona_template("profileInputNeedsQuestionnaire"),
                        })
            elif session["stage"] == "basic_info":
                # 设计稿逻辑：用户可一句话给出多项基本信息（如“40岁，176cm，82kg”），
                # 解析为 profile 候选事实，经确认卡确认后自动满足对应题库题（_sync_profile_answers）。
                parsed_profile = await parse_basic_profile(transcript)
                candidates = profile_candidates(parsed_profile, session["stage"])
                if not candidates:
                    analysis_events.append({
                        "kind": "processed",
                        "message": persona_template("profileInputNeedsQuestionnaire"),
                    })
            cards = []
            for candidate in candidates:
                session, card = add_candidate_fact(session, candidate, input_record)
                cards.append(card)
            analysis = self._analysis_text(session)
            if session["stage"] == "basic_info":
                # 开场序列的提示语由 SOP 事件（性别/一句话信息/BMI）给出，
                # 不再让模型自由提问，否则会出现"抢问年龄"与结构化提问重复
                analysis = ""
                consultant = None
            else:
                consultant = await generate_consultant_reply({
                    "message": transcript,
                    "stage": session["stage"],
                    "stageLabel": self._stage_label(session["stage"]),
                    "parsed": describe_candidates(candidates),
                    "pending": self._pending_text(session),
                    "analysis": analysis,
                    "history": [{"role": "user", "text": line} for line in conversation_lines],
                    "known": self._known_summary(session),
                })
            reply = consultant.get("reply") if consultant else None
            if reply:
                self._remember(session, "assistant", reply)
                if analysis:
                    session["analysisShared"] = True
                # 兮兮对话回复成功：以它为主消息，替换模板化的 finding/next_action（保留质量类事件）
                kept = [event for event in analysis_events if event.get("kind") == "quality_issue"]
                analysis_events = [{"kind": "reply", "message": reply}, *kept]
            confirmed_count = len([f for f in session.get("facts", []) if f.get("status") == "confirmed"])
            pending_now = self._pending_text(session)
            trace = [
                f"收到用户输入：{transcript[:60]}",
                (f"解析出 {len(cards)} 条待确认信息：{describe_candidates(candidates)}"
                 if cards else "本轮未新增结构化信息（可能仍在等待确认或话题追问）"),
                f"当前已确认事实：{confirmed_count} 条；已答题：{len(session.get('answers', {}))} 题",
                (f"下一步等待用户回答：{pending_now}" if pending_now not in ("（无）", "（无，请先确认上方卡片）")
                 else "下一步：继续题库未覆盖项或进入下一阶段"),
            ]
            model_thinking = (consultant or {}).get("thinking") if consultant else None
            result = {"factCards": cards, "analysisEvents": analysis_events, "retry": None,
                      "thinkingTrace": [model_thinking] if model_thinking else trace}
        events = await self.run(
            user_id,
            session,
            UserMsg(name="input-interpretation", content="external-input-interpreted"),
        )
        result["events"] = events
        return session, result

    async def persist(
        self,
        user_id: str,
        session: dict[str, Any],
        sop_state: SOPRunState,
        agent_state: AgentState,
    ) -> None:
        await self.repository.save_agent_checkpoint(user_id, session, {
            "sopVersion": session["sopVersion"],
            "bankVersion": session["bankVersion"],
            "sopRunState": sop_state.model_dump(mode="json"),
            "agentState": agent_state.model_dump(mode="json"),
        })
