from __future__ import annotations

from time import perf_counter
from typing import Any, AsyncGenerator

from agentscope.event import CustomEvent
from agentscope.message import Msg, TextBlock
from agentscope.sop import SOP, SOPPhase, SOPEngine, SOPRunState, SOPStepBase, SOPStepRunState

from ..agents.roles import create_report_agent
from ..engines.questionnaire import QuestionBank
from ..engines.report import build_report_shell, validate_report
from ..engines.risk import assess_risks
from ..engines.sessions import STAGES


STAGE_STEP_IDS = ("screening", *STAGES, "report")


class AssessmentStepState(SOPStepRunState):
    step_id: str = ""


class AssessmentStep(SOPStepBase):
    state_type = AssessmentStepState

    def __init__(self, step_id: str, subject: str, description: str, session: dict[str, Any], max_attempts: int = 3):
        super().__init__(subject, description, max_attempts=max_attempts)
        self.step_id = step_id
        self.session = session

    def _event(self, name: str, value: dict[str, Any]) -> CustomEvent:
        return CustomEvent(name=name, value={"stepId": self.step_id, **value})


class ScreeningStep(AssessmentStep):
    def __init__(self, bank: QuestionBank, session: dict[str, Any], question_selector=None):
        super().__init__("screening", "初步评测", "完成审核题库筛查，未命中 urgent 阻断。", session)
        self.bank = bank
        self.question_selector = question_selector

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
        signals = self.bank.triggered_signals(self.session["answers"])
        urgent = [signal for signal in signals if signal["level"] == "urgent"]
        if urgent:
            self.session["status"] = "blocked_for_urgent_care"
            self.record(state, False, "命中 urgent 风险，立即停止后续 SOP。", "question-bank-risk-engine")
            state.phase = SOPPhase.FAILED
            yield self._event("URGENT_BLOCKED", {"signals": urgent})
            return

        active_topic = self.session.get("activeTopic")
        candidates = self.bank.question_candidates(self.session["answers"], active_topic)
        if not candidates and active_topic:
            self.session.pop("activeTopic", None)
            candidates = self.bank.question_candidates(self.session["answers"])
        topics = self.bank.eligible_topics(self.session["answers"])
        if self.question_selector is None:
            decision = (
                {"action": "question", "question": candidates[0], "source": "priority_fallback"}
                if candidates else {"action": "stop", "source": "deterministic"}
            )
        else:
            decision = await self.question_selector.choose(candidates, topics)
        if decision["action"] == "open_topic":
            self.session["activeTopic"] = decision["topic"]
            state.phase = SOPPhase.AWAITING
            yield self._event("TOPIC_OPENED", {"topic": decision["topic"], "selectionSource": decision["source"]})
            return
        if decision["action"] == "question":
            state.phase = SOPPhase.AWAITING
            yield self._event("ASSESSMENT_QUESTION", {
                "question": _question_render_payload(decision["question"]),
                "selectionSource": decision["source"],
            })
            return

        state.submission = [TextBlock(text="审核题库筛查完成，未命中 urgent。")]
        self.record(state, True, verifier="question-bank-coverage")


class CollectionStep(AssessmentStep):
    def __init__(self, step_id: str, subject: str, session: dict[str, Any]):
        super().__init__(step_id, subject, f"完成或明确跳过{subject}采集。", session)
        self.required = False

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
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
        command = _message_text(inputs)
        if not command.startswith("assessment:"):
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            yield self._event("STAGE_AWAITING", {"stage": self.step_id, "required": self.required})
            return

        _, action, requested_stage = command.split(":", 2)
        if requested_stage != self.step_id:
            state.phase = SOPPhase.AWAITING
            yield self._event("STAGE_AWAITING", {"stage": self.step_id, "required": self.required})
            return

        if action == "skip":
            if self.required:
                self.record(state, False, "必需阶段不可跳过。", "assessment-stage-verifier")
                yield self._event("VERIFICATION_REJECTED", {"stage": self.step_id, "attempt": len(state.verifications)})
                return
            self.session.setdefault("skippedStages", [])
            if self.step_id not in self.session["skippedStages"]:
                self.session["skippedStages"].append(self.step_id)
        elif action == "advance":
            has_confirmed_fact = any(
                fact.get("stage") == self.step_id and fact.get("status") == "confirmed"
                for fact in self.session["facts"]
            )
            explicitly_skipped = self.step_id in self.session.get("skippedStages", [])
            if not has_confirmed_fact and not explicitly_skipped:
                self.record(state, False, "本阶段没有已确认事实；补充确认事实或显式跳过。", "assessment-stage-verifier")
                yield self._event("VERIFICATION_REJECTED", {"stage": self.step_id, "attempt": len(state.verifications)})
                return
        else:
            state.phase = SOPPhase.AWAITING
            yield self._event("STAGE_AWAITING", {"stage": self.step_id, "required": self.required})
            return

        state.submission = [TextBlock(text=f"{self.step_id} 阶段已完成。")]
        self.record(state, True, verifier="assessment-stage-verifier")
        yield self._event("STAGE_COMPLETED", {"stage": self.step_id, "skipped": action == "skip"})


class ReportStep(AssessmentStep):
    def __init__(self, session: dict[str, Any]):
        super().__init__("report", "报告生成", "生成通过确定性校验的评测报告。", session)

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
        started = perf_counter()
        risks = assess_risks(self.session["facts"])
        report = build_report_shell(self.session, risks)
        validate_report(report, risks)
        writer = create_report_agent()
        narrative = await writer.reply(Msg(
            name="user",
            role="user",
            content=[{"type": "text", "text": (
                "仅根据确定性评测结果写简短健康教育说明，不得新增风险或建议。 "
                f"结果：{report}"
            )}],
        ))
        report["explanation"] = "".join(getattr(block, "text", "") for block in narrative.content).strip()
        usage = narrative.usage
        report["agentMetrics"] = {
            "latencyMs": round((perf_counter() - started) * 1000, 2),
            "inputTokens": usage.input_tokens if usage else None,
            "outputTokens": usage.output_tokens if usage else None,
            "usageAvailable": usage is not None,
        }
        validate_report(report, risks)
        self.session.setdefault("reports", []).append(report)
        self.session["status"] = "report_ready"
        self.session["stage"] = "report_ready"
        state.submission = [TextBlock(text=report["id"])]
        self.record(state, True, verifier="deterministic-report-validator")
        yield self._event("REPORT_READY", {"report": report})


def build_assessment_sop(bank: QuestionBank, session: dict[str, Any], question_selector=None) -> SOP:
    steps: list[SOPStepBase] = [
        ScreeningStep(bank, session, question_selector),
        CollectionStep("basic_info", "基础信息", session),
        CollectionStep("health_concerns", "健康诉求", session),
        CollectionStep("lifestyle", "生活习惯", session),
        CollectionStep("medical_history", "疾病用药", session),
        ReportStep(session),
    ]
    return SOP(name="jsright-health-assessment", description="六步确定性健康评测流程", steps=steps)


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


def _message_text(inputs: Any) -> str:
    messages = inputs if isinstance(inputs, list) else [inputs]
    parts = []
    for message in messages:
        for block in getattr(message, "content", []):
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
    return "\n".join(parts)


def _question_render_payload(question: dict[str, Any]) -> dict[str, Any]:
    fields = ("id", "text", "answerType", "required", "options", "unit", "min", "max")
    return {key: question[key] for key in fields if key in question}
