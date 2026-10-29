from __future__ import annotations

from time import perf_counter
from typing import Any, AsyncGenerator

from agentscope.event import CustomEvent
from agentscope.message import Msg, TextBlock
from agentscope.sop import SOP, SOPPhase, SOPEngine, SOPRunState, SOPStepBase, SOPStepRunState

from ..agents.roles import create_report_agent
from ..agents.rule_matcher import match_rules
from ..agents.recommendation_agent import recommend
from ..data_loader import dimension_data, persona_data, persona_error, persona_template
from ..engines.analysis import compute_bmi
from ..engines.questionnaire import QuestionBank
from ..engines.report import build_report_shell, validate_report
from ..engines.risk import assess_risks, assess_risk_dimensions
from ..engines.scoring import calculate_score, deterministic_matches, facts_with_confirmed_answers, load_rules
from ..engines.recommendation import apply_safety_gate, load_particles
from ..kb.retrieval import KnowledgeRetriever
from ..engines.sessions import STAGES


STAGE_STEP_IDS = (*STAGES, "report")


class AssessmentStepState(SOPStepRunState):
    step_id: str = ""


class AssessmentStep(SOPStepBase):
    state_type = AssessmentStepState

    def __init__(self, step_id: str, subject: str, description: str, session: dict[str, Any], max_attempts: int = 3):
        super().__init__(subject, description, max_attempts=max_attempts)
        self.step_id = step_id
        self.session = session

    def _event(self, name: str, value: dict[str, Any]) -> CustomEvent:
        payload = {"stepId": self.step_id, **value}
        if self.step_id in STAGES:
            payload.setdefault("entryPoints", ["voice_input", "photo_upload", "report_upload"])
        return CustomEvent(name=name, value=payload)


class CollectionStep(AssessmentStep):
    def __init__(self, step_id: str, subject: str, session: dict[str, Any], bank: QuestionBank):
        super().__init__(step_id, subject, persona_data()["templates"]["stageReasons"][step_id], session)
        self.bank = bank

    def _address(self) -> str:
        """按已确认性别取称呼；未知时中性。"""
        for fact in self.session.get("facts", []):
            if fact.get("type") == "profile" and fact.get("status") == "confirmed":
                value = fact.get("value") or {}
                if value.get("sex") == "male":
                    return persona_template("addressMale")
                if value.get("sex") == "female":
                    return persona_template("addressFemale")
        answers = self.session.get("answers", {})
        if answers.get("NQ-001") == "male":
            return persona_template("addressMale")
        if answers.get("NQ-001") == "female":
            return persona_template("addressFemale")
        return ""

    def _basic_opening_done(self) -> bool:
        """开场序列完成判定：性别 + 年龄/身高/体重齐备，且 BMI 已播报
        （或数据确实不足以计算）。完成后 basic_info 回到题库主干，
        补齐孕产、职业等剩余必答题。"""
        sex = None
        profile: dict = {}
        for fact in self.session.get("facts", []):
            if fact.get("type") == "profile" and fact.get("status") == "confirmed":
                value = fact.get("value") or {}
                sex = value.get("sex") or sex
                profile.update(value)
        answers = self.session.get("answers", {})
        age = profile.get("age") if profile.get("age") is not None else answers.get("NQ-002")
        height = profile.get("height") if profile.get("height") is not None else answers.get("NQ-003")
        weight = profile.get("weight") if profile.get("weight") is not None else answers.get("NQ-004")
        if sex is None or age is None or height is None or weight is None:
            return False
        return self.session.get("analysisShared") or compute_bmi(height, weight) is None

    async def _basic_info_flow(self, state: AssessmentStepState) -> AsyncGenerator:
        """开场序列（照产品参考图）：介绍 → 为谁评测 → 性别 → 一句话基本信息 → BMI 播报。
        播报完成后交回题库主干（_basic_opening_done）。"""
        self.session["stage"] = "basic_info"
        profile = {
            key: value
            for fact in self.session.get("facts", [])
            if fact.get("type") == "profile" and fact.get("status") == "confirmed"
            for key, value in (fact.get("value") or {}).items()
        }
        sex = profile.get("sex") or self.session.get("answers", {}).get("NQ-001")
        answers = self.session.get("answers", {})
        # 与通用路径一致的确认闸口：有未确认候选时先等确认，不得重复索要基本信息
        pending_profile = [
            fact for fact in self.session.get("facts", [])
            if fact.get("stage") == "basic_info" and fact.get("status") == "candidate"
        ]
        if pending_profile:
            state.phase = SOPPhase.AWAITING
            yield self._event("FACT_CONFIRMATION_REQUIRED", {
                "stage": "basic_info",
                "factIds": [fact["id"] for fact in pending_profile],
                "factCards": [{
                    "id": f"confirm-{fact['id']}",
                    "factId": fact["id"],
                    "factType": fact["type"],
                    "value": fact["value"],
                    "evidence": fact.get("evidence"),
                    "status": "awaiting_confirmation",
                    "actions": ["confirm", "edit", "reject"],
                } for fact in pending_profile],
            })
            return
        if not self.session.get("openingIntroDone"):
            self.session["openingIntroDone"] = True
            state.phase = SOPPhase.AWAITING
            yield self._event("OPENING_INTRO", {
                "stage": "basic_info",
                "text": persona_template("openingIntro"),
                "whoseOptions": [
                    {"value": "self", "label": persona_template("openingWhoseSelf")},
                    {"value": "other", "label": persona_template("openingWhoseOther")},
                ],
                "questionText": persona_template("openingWhose"),
            })
            return
        if not self.session.get("assessedPerson") and self.session.get("whoseChoice") == "other":
            state.phase = SOPPhase.AWAITING
            yield self._event("OPENING_NAME_INPUT", {
                "stage": "basic_info",
                "title": persona_template("openingOtherNameTitle"),
                "text": persona_template("openingOtherNamePrompt"),
            })
            return
        if sex is None:
            state.phase = SOPPhase.AWAITING
            yield self._event("OPENING_SEX", {
                "stage": "basic_info",
                "text": persona_template(
                    "openingSexForSelf" if self.session.get("whoseChoice") != "other" else "openingSex"
                ),
                "whose": self.session.get("whoseChoice"),
            })
            return
        if not profile.get("age") and "NQ-002" not in answers:
            state.phase = SOPPhase.AWAITING
            yield self._event("OPENING_PROFILE_ASK", {
                "stage": "basic_info",
                "text": persona_template("openingProfileAsk", address=self._address()),
            })
            return
        bmi = compute_bmi(profile.get("height") or (answers.get("NQ-003") if isinstance(answers.get("NQ-003"), (int, float)) else None),
                          profile.get("weight") or (answers.get("NQ-004") if isinstance(answers.get("NQ-004"), (int, float)) else None))
        if bmi and not self.session.get("analysisShared"):
            self.session["analysisShared"] = True
            state.phase = SOPPhase.AWAITING
            yield self._event("BMI_REPORT", {
                "stage": "basic_info",
                "text": persona_template("bmiReport", bmi=bmi["bmi"], label=bmi["label"]),
                "bmi": bmi,
            })
            return
        # BMI 已播报或不可算：交回题库主干（补齐孕产/职业等必答题）
        return

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
        urgent = [signal for signal in self.bank.triggered_signals(self.session["answers"]) if signal["level"] == "urgent"]
        if urgent:
            self.session["status"] = "blocked_for_urgent_care"
            state.phase = SOPPhase.FAILED
            self.record(state, False, persona_template("urgentStopReason"), "question-bank-risk-engine")
            yield self._event("URGENT_BLOCKED", {"signals": urgent})
            return
        if self.step_id == "basic_info" and not self._basic_opening_done():
            async for event in self._basic_info_flow(state):
                yield event
            return
        explicitly_skipped = self.step_id in self.session.get("skippedStages", [])
        # 三段对话阶段：确认卡 > 对话话题（追问/选项格）> 阶段收尾
        pending = [
            fact for fact in self.session.get("facts", [])
            if fact.get("stage") == self.step_id and fact.get("status") == "candidate"
        ]
        if pending:
            state.phase = SOPPhase.AWAITING
            yield self._event("FACT_CONFIRMATION_REQUIRED", {
                "stage": self.step_id,
                "factIds": [fact["id"] for fact in pending],
                "factCards": [{
                    "id": f"confirm-{fact['id']}",
                    "factId": fact["id"],
                    "factType": fact["type"],
                    "value": fact["value"],
                    "evidence": fact["evidence"],
                    "status": "awaiting_confirmation",
                    "actions": ["confirm", "edit", "reject"],
                } for fact in pending],
            })
            return
        # 对话优先：本阶段尚未开启对话（开场白）→ 发开场白并带「提供选项」按钮
        # （basic_info 走开场序列，不适用阶段叙述闸口）
        narrative_keys = {"health_concerns": "healthNarrativeReceived",
                          "lifestyle": "lifestyleNarrativeReceived",
                          "medical_history": "medicalNarrativeReceived"}
        if self.step_id in narrative_keys and not self.session.get(narrative_keys[self.step_id]) \
                and self.step_id not in self.session.get("narrativeClosedStages", []):
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            text_keys = {"health_concerns": "healthConcernsOpen",
                         "lifestyle": "lifestyleOpen",
                         "medical_history": "medicalOpen"}
            yield self._event("STAGE_OPENING", {
                "stage": self.step_id,
                "text": persona_template(text_keys[self.step_id]),
                "offerOptions": self.step_id == "health_concerns",
                "offerOptionsText": persona_template("healthConcernsOfferOptions"),
            })
            return
        # 对话中：有未答话题追问 → 只等这一问，不推题库卡片（避免双问冲突）
        topic_pending = self.session.get("topicPending")
        if topic_pending and topic_pending.get("stage") == self.step_id and not explicitly_skipped:
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            yield self._event("STAGE_AWAITING", {
                "stage": self.step_id,
                "required": True,
                "blocking": "topic_question",
                "questionText": topic_pending.get("questionText"),
            })
            return
        # 对话中：有未答追问 → 只等追问（不发题库题）
        pending_extension = self.session.get("pendingExtension")
        if pending_extension and not explicitly_skipped:
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            yield self._event("STAGE_AWAITING", {
                "stage": self.step_id,
                "required": True,
                "blocking": "extension_question",
                "questionText": pending_extension.get("questionText"),
            })
            return
        has_confirmed_fact = any(
            fact.get("stage") == self.step_id and fact.get("status") == "confirmed"
            for fact in self.session["facts"]
        )
        candidates = self.bank.stage_question_candidates(
            self.step_id, self.session["answers"], self.session.get("priorityDimensions"),
        )
        if candidates and not explicitly_skipped:
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            question = candidates[0]
            self.session["pendingQuestionId"] = question["id"]
            yield self._event("ASSESSMENT_QUESTION", {
                "stage": self.step_id,
                "question": _question_render_payload(question),
                "selectionSource": "stage_question_bank",
                "skip": {"allowed": not question.get("required", True)},
                "entryPoints": ["voice_input", "photo_upload", "report_upload"],
            })
            return
        needs_fact = self.step_id in {"health_concerns", "lifestyle", "medical_history"}
        # 出口：用户已明确表示无补充（narrativeClosedStages）时，不再因缺事实而卡住本阶段
        narrative_closed = self.step_id in self.session.get("narrativeClosedStages", [])
        medical_missing = []
        if self.step_id == "medical_history":
            confirmed_types = {
                fact.get("type") for fact in self.session.get("facts", [])
                if fact.get("stage") == self.step_id and fact.get("status") == "confirmed"
            }
            medical_missing = sorted({"disease", "medication", "allergy"} - confirmed_types)
        if needs_fact and not narrative_closed and (not has_confirmed_fact or medical_missing) and not explicitly_skipped:
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            yield self._event("STAGE_AWAITING", {
                "stage": self.step_id,
                "required": True,
                "blocking": "narrative_request",
                "missingTypes": medical_missing,
                "reason": persona_template(
                    "stageAwaitingReason" if medical_missing
                    else "stageNarrativeRequest",
                    stage=self.step_id,
                    types="、".join(medical_missing),
                ),
                "entryPoints": ["voice_input", "photo_upload", "report_upload"],
            })
            return

        state.submission = [TextBlock(text=persona_template("stageComplete", stage=self.step_id))]
        self.record(state, True, verifier="assessment-stage-verifier")
        yield self._event("STAGE_COMPLETED", {
            "stage": self.step_id,
            "skipped": explicitly_skipped,
            "entryPoints": ["voice_input", "photo_upload", "report_upload"],
        })


class ReportStep(AssessmentStep):
    def __init__(self, bank: QuestionBank, session: dict[str, Any]):
        super().__init__("report", persona_template("stageSubjectReport"), persona_template("stageReasonReport"), session)
        self.bank = bank

    def _guard_validation(self, state: AssessmentStepState, report: dict[str, Any], risks: list[dict[str, Any]],
                          recommendations: list[dict[str, Any]], dimensions: list[dict[str, Any]],
                          score: dict[str, Any]) -> None:
        """报告校验失败时把技术原因留在审计记录里，只把中文提示交给用户。

        validate_report 的断言（引用值与确定性引擎不一致等）是给工程和审计看的，
        经 HTTPException(str(exc)) 原样透出去会把内部术语丢给终端用户，
        也违反「用户可见文案一律来自 persona.json」。
        """
        try:
            validate_report(report, risks, recommendations, dimensions=dimensions, expected_score=score)
        except ValueError as exc:
            self.record(state, False, f"报告校验未通过：{exc}", "deterministic-report-validator")
            raise ValueError(persona_error("reportValidationFailed")) from exc

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
        started = perf_counter()
        yield self._event("REPORT_PENDING", {"stage": "report", "text": persona_template("reportPending")})
        facts = facts_with_confirmed_answers(self.session["facts"], self.bank, self.session["answers"])
        rule_data = load_rules()
        model_matches = await match_rules(rule_data, facts)
        code_matches = deterministic_matches(rule_data, facts, self.session["answers"], self.session.get("skippedStages", []))
        allowed_refs = {item["rule_id"]: set(item["triggerFactIds"]) for item in code_matches}
        matches = [
            item for item in model_matches
            if item["rule_id"] in allowed_refs
            and set(item["triggerFactIds"]).intersection(allowed_refs[item["rule_id"]])
        ]
        matched_ids = {item["rule_id"] for item in matches}
        matches.extend(
            item for item in code_matches
            if item["rule_id"] not in matched_ids
            and next(rule for rule in rule_data["rules"] if rule["id"] == item["rule_id"])["trigger"]["kind"] == "stage_skipped"
        )
        score = calculate_score(rule_data, matches)
        dimension_labels = {item["id"]: item["label"] for item in dimension_data()["dimensions"]}
        dimensions = [{
            "id": dimension_id,
            "label": dimension_labels.get(dimension_id, dimension_id),
            "status": "assessed" if dimension_id in score["dimensionLevels"] else "not_assessed",
            "level": score["dimensionLevels"].get(dimension_id),
            "riskIds": [item["rule_id"] for item in matches if next(rule for rule in rule_data["rules"] if rule["id"] == item["rule_id"])["dimension"] == dimension_id],
            "evidenceFactIds": list(dict.fromkeys(
                ref for item in matches
                if next(rule for rule in rule_data["rules"] if rule["id"] == item["rule_id"])["dimension"] == dimension_id
                for ref in item["triggerFactIds"] if not ref.startswith("stage:")
            )),
            "sourceReferences": [],
        } for dimension_id in dict.fromkeys(rule["dimension"] for rule in rule_data["rules"])]
        risks = [{
            "id": item["rule_id"],
            "topic": next(rule["dimension"] for rule in rule_data["rules"] if rule["id"] == item["rule_id"]),
            "level": next(rule["level"] for rule in rule_data["rules"] if rule["id"] == item["rule_id"]),
            "label": next(rule["description"] for rule in rule_data["rules"] if rule["id"] == item["rule_id"]),
            "summary": next(rule["description"] for rule in rule_data["rules"] if rule["id"] == item["rule_id"]),
            "ruleId": item["rule_id"], "evidenceFactIds": item["triggerFactIds"], "sourceReferences": [],
            "disclaimer": persona_template("reportDisclaimer"),
        } for item in matches]
        retriever = KnowledgeRetriever()
        particle_data = load_particles()
        # 检索 query 必须包含风险维度与风险项：仅有 profile 事实时（用户没做叙述）
        # 单靠原文会与粒子库关键词零重合，导致推荐静默为空
        risk_terms = [
            f"{dimension['label']} {dimension['level']}"
            for dimension in dimensions if dimension.get("level")
        ]
        concern_terms = [str(risk.get("label") or "") for risk in risks]
        query = " ".join([
            *(str(fact.get("value", "")) for fact in facts),
            *risk_terms, *concern_terms,
        ])
        evidence = retriever.search(query, ("particle", "nutrition", "medical", "drug"), 12)
        particle_evidence = retriever.search(query, ("particle",), 50)
        recommendation_candidates = await recommend(particle_data, facts, dimensions, particle_evidence)
        recommendation_result = apply_safety_gate(recommendation_candidates, particle_data, facts, particle_evidence)
        report = build_report_shell(self.session, risks, dimensions, retriever, score, recommendation_result)
        if any(dimension.get("level") for dimension in dimensions) \
                and not recommendation_result.get("recommendations") \
                and not recommendation_result.get("excludedCandidates"):
            report["recommendationNote"] = persona_template("recommendationNoEvidence")
        self._guard_validation(state, report, risks, recommendation_result.get("recommendations", []), dimensions, score)
        writer = create_report_agent()
        narrative = await writer.reply(Msg(
            name="user",
            role="user",
            content=[{"type": "text", "text": persona_template(
                "reportNarrativeInstruction",
                risks=report["risks"],
                coverage=report["stageCoverage"],
                sources=[row["knowledgeSources"] for row in report["dimensionRiskMap"]],
            )}],
        ))
        report["explanation"] = "".join(getattr(block, "text", "") for block in narrative.content).strip()
        if not report["explanation"]:
            raise ValueError(persona_error("reportNarrativeEmpty"))
        usage = narrative.usage
        report["agentMetrics"] = {
            "latencyMs": round((perf_counter() - started) * 1000, 2),
            "inputTokens": usage.input_tokens if usage else None,
            "outputTokens": usage.output_tokens if usage else None,
            "usageAvailable": usage is not None,
        }
        self._guard_validation(state, report, risks, recommendation_result.get("recommendations", []), dimensions, score)
        self.session.setdefault("reports", []).append(report)
        self.session["status"] = "report_ready"
        self.session["stage"] = "report_ready"
        state.submission = [TextBlock(text=report["id"])]
        self.record(state, True, verifier="deterministic-report-validator")
        yield self._event("REPORT_READY", {"report": report})


def build_assessment_sop(bank: QuestionBank, session: dict[str, Any], question_selector=None) -> SOP:
    steps: list[SOPStepBase] = [
        CollectionStep("basic_info", persona_template("stageSubjectBasic"), session, bank),
        CollectionStep("health_concerns", persona_template("stageSubjectHealth"), session, bank),
        CollectionStep("lifestyle", persona_template("stageSubjectLifestyle"), session, bank),
        CollectionStep("medical_history", persona_template("stageSubjectMedical"), session, bank),
        ReportStep(bank, session),
    ]
    return SOP(name="jsright-health-assessment", description=persona_template("sopDescription"), steps=steps)


async def run_assessment_sop(
    bank: QuestionBank,
    session: dict[str, Any],
    state: SOPRunState | None = None,
    inputs: Msg | None = None,
    question_selector=None,
) -> tuple[SOPEngine, list[dict[str, Any]]]:
    engine = SOPEngine(build_assessment_sop(bank, session, question_selector), state)
    events = []
    async for event in engine.reply_stream(inputs):
        if isinstance(event, CustomEvent):
            events.append({"type": event.name, **event.value})
    active = next(
        (STAGE_STEP_IDS[index] for index, step in enumerate(engine.state.steps)
         if step.phase is not SOPPhase.COMPLETED),
        "report_ready",
    )
    if session["status"] != "blocked_for_urgent_care":
        session["stage"] = active
    return engine, events


def _question_render_payload(question: dict[str, Any]) -> dict[str, Any]:
    fields = ("id", "text", "answerType", "required", "options", "unit", "min", "max")
    return {key: question[key] for key in fields if key in question}
