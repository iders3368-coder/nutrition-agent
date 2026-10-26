from __future__ import annotations

from time import perf_counter
from typing import Any, AsyncGenerator

from agentscope.event import CustomEvent
from agentscope.message import Msg, TextBlock
from agentscope.sop import SOP, SOPPhase, SOPEngine, SOPRunState, SOPStepBase, SOPStepRunState

from ..agents.roles import create_report_agent
from ..engines.questionnaire import QuestionBank
from ..engines.report import build_report_shell, validate_report
from ..engines.risk import assess_risks, assess_risk_dimensions
from ..kb.retrieval import KnowledgeRetriever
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
            self.session["pendingQuestionId"] = decision["question"]["id"]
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
        has_confirmed_fact = any(
            fact.get("stage") == self.step_id and fact.get("status") == "confirmed"
            for fact in self.session["facts"]
        )
        explicitly_skipped = self.step_id in self.session.get("skippedStages", [])
        if not has_confirmed_fact and not explicitly_skipped:
            state.phase = SOPPhase.AWAITING
            self.session["stage"] = self.step_id
            yield self._event("STAGE_AWAITING", {"stage": self.step_id, "required": self.required})
            return

        state.submission = [TextBlock(text=f"{self.step_id} 阶段已完成。")]
        self.record(state, True, verifier="assessment-stage-verifier")
        yield self._event("STAGE_COMPLETED", {"stage": self.step_id, "skipped": explicitly_skipped})


class ReportStep(AssessmentStep):
    def __init__(self, bank: QuestionBank, session: dict[str, Any]):
        super().__init__("report", "报告生成", "生成通过确定性校验的评测报告。", session)
        self.bank = bank

    async def reply_stream(self, inputs, state: AssessmentStepState) -> AsyncGenerator:
        state.step_id = self.step_id
        started = perf_counter()
        risks = assess_risks(self.session["facts"], self.bank, self.session["answers"])
        dimensions = assess_risk_dimensions(self.session["facts"], self.bank, self.session["answers"])
        retriever = KnowledgeRetriever()
        report = build_report_shell(self.session, risks, dimensions, retriever)
        validate_report(report, risks, dimensions=dimensions)
        writer = create_report_agent()
        narrative = await writer.reply(Msg(
            name="user",
            role="user",
            content=[{"type": "text", "text": (
                "仅根据确定性评测结果和随附检索证据撰写不超过三句的报告总述。逐项风险、原因、建议和来源已在结构化报告字段中，"
                "不要重复维度表。不得新增风险等级、事实、建议或来源。只能把 reviewStatus=approved 的来源描述为可靠依据；"
                "placeholder_unreviewed 只可明确称作未审核占位材料，不得据其作健康结论；检索不到可靠材料时必须写‘暂无可靠依据’。"
                f"\n确定性风险摘要：{report['risks']}\n覆盖状态：{report['stageCoverage']}\n"
                f"可用检索来源：{[row['knowledgeSources'] for row in report['dimensionRiskMap']]}"
            )}],
        ))
        report["explanation"] = "".join(getattr(block, "text", "") for block in narrative.content).strip()
        if not report["explanation"]:
            raise ValueError("Report agent returned no explanation")
        usage = narrative.usage
        report["agentMetrics"] = {
            "latencyMs": round((perf_counter() - started) * 1000, 2),
            "inputTokens": usage.input_tokens if usage else None,
            "outputTokens": usage.output_tokens if usage else None,
            "usageAvailable": usage is not None,
        }
        validate_report(report, risks, dimensions=dimensions)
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
        ReportStep(bank, session),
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


def _question_render_payload(question: dict[str, Any]) -> dict[str, Any]:
    fields = ("id", "text", "answerType", "required", "options", "unit", "min", "max")
    return {key: question[key] for key in fields if key in question}
