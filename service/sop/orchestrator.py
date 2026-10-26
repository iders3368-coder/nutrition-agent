from __future__ import annotations

from time import perf_counter
from typing import Any, Callable

from agentscope.message import Msg, UserMsg
from agentscope.state import AgentState
from agentscope.sop import SOPRunState

from ..agents.roles import create_consultation_agent
from ..engines.questionnaire import QuestionBank
from ..engines.sessions import confirm_fact, apply_interpretation
from ..tools.assessment import AssessmentTools
from .definition import SOP_VERSION
from .runtime import run_assessment_sop


class AssessmentOrchestrator:
    def __init__(self, bank: QuestionBank, repository, question_selector=None, agent_factory: Callable | None = None):
        self.bank = bank
        self.repository = repository
        self.question_selector = question_selector
        self.agent_factory = agent_factory or create_consultation_agent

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

    async def consult(self, user_id: str, session: dict[str, Any], message: str) -> dict[str, Any]:
        sop_state, agent_state = await self.restore(user_id, session)
        toolbox = AssessmentTools(self.bank, session, sop_state, user_message=message)
        active_questions = [
            {"id": question["id"], "text": question["text"], "options": question["options"]}
            for question in self.bank.questions
            if self.bank.visible(question, session["answers"])
            and self.bank.is_assessment_question(question, session["answers"])
        ]
        confirmed = [fact for fact in session["facts"] if fact["status"] == "confirmed"]
        context = (
            f"Active stage: {session['stage']}. Approved questions: {active_questions}. "
            f"Confirmed facts: {confirmed}. Use propose_candidate_fact for user-stated facts; "
            "never confirm a fact yourself. Use the skip tool only after the user explicitly declines. "
            "Use previous-question tool only when the user asks to go back."
        )
        try:
            agent = self.agent_factory(
                audit_sink=[],
                context=context,
                toolkit=toolbox.toolkit(),
            )
        except TypeError as exc:
            if "toolkit" not in str(exc):
                raise
            agent = self.agent_factory(audit_sink=[], context=context)
        agent.state = agent_state
        sop_state.inputs.append(UserMsg(name="user", content=message))
        started = perf_counter()
        reply = await agent.reply(UserMsg(name="user", content=message))
        latency = round((perf_counter() - started) * 1000, 2)
        usage = reply.usage
        action = toolbox.requested_action
        events = []
        if action is not None:
            events = await self.run(
                user_id,
                session,
                UserMsg(name="consultation-agent", content=action),
                states=(sop_state, agent.state),
            )
        else:
            await self.persist(user_id, session, sop_state, agent.state)
        return {
            "reply": "".join(getattr(block, "text", "") for block in reply.content).strip(),
            "stage": session["stage"],
            "events": [{
                "type": "CONSULTANT_MESSAGE",
                "messageId": reply.id,
                "role": "assistant",
                "stage": session["stage"],
                "text": "".join(getattr(block, "text", "") for block in reply.content).strip(),
                "metrics": {
                    "latencyMs": latency,
                    "inputTokens": usage.input_tokens if usage else None,
                    "outputTokens": usage.output_tokens if usage else None,
                    "usageAvailable": usage is not None,
                },
            }, *events],
            "factCards": toolbox.fact_cards,
            "metrics": {
                "latencyMs": latency,
                "inputTokens": usage.input_tokens if usage else None,
                "outputTokens": usage.output_tokens if usage else None,
                "usageAvailable": usage is not None,
            },
        }

    async def resolve_fact(
        self,
        user_id: str,
        session: dict[str, Any],
        fact_id: str,
        action: str,
        value: Any = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        session = confirm_fact(session, fact_id, action, value)
        events = await self.run(
            user_id,
            session,
            UserMsg(name="fact-confirmation", content=f"fact-resolved:{fact_id}"),
        )
        return session, events

    async def interpret(
        self,
        user_id: str,
        session: dict[str, Any],
        input_record: dict[str, Any],
        interpretation: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        session, result = apply_interpretation(session, input_record, interpretation)
        events = await self.run(
            user_id,
            session,
            UserMsg(name="input-interpretation", content=f"fact-candidates:{session['stage']}"),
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
