from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from agentscope.message import Msg, UserMsg

from .engines.questionnaire import QuestionBank
from .engines.sessions import (
    STAGES, answer_question, create_session, grant_consent,
)
from .sop.definition import SOP_VERSION
from .sop.orchestrator import AssessmentOrchestrator
from .agents.roles import create_consultation_agent


class ConsentRequest(BaseModel):
    granted: bool


class AnswerRequest(BaseModel):
    questionId: str
    value: Any = None
    skipped: bool = False


class InterpretationRequest(BaseModel):
    input: dict[str, Any]
    interpretation: dict[str, Any]


class FactRequest(BaseModel):
    action: str
    value: Any = None


class AdvanceRequest(BaseModel):
    stage: str | None = None
    skipped: bool = False


class AgentMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


def create_assessment_router(bank: QuestionBank, repository, question_selector=None) -> APIRouter:
    router = APIRouter(prefix="/api/health/sessions", tags=["assessment"])
    orchestrator = AssessmentOrchestrator(
        bank,
        repository,
        question_selector,
        agent_factory=lambda **kwargs: create_consultation_agent(**kwargs),
    )

    async def load(user_id: str, session_id: str) -> dict[str, Any]:
        session = await repository.get(user_id, session_id)
        if session is None:
            raise HTTPException(404, "Assessment session not found")
        if session["bankVersion"] != bank.version or session["sopVersion"] != SOP_VERSION:
            raise HTTPException(409, "The session SOP or question-bank version is no longer available")
        return session

    async def run_sop(user_id: str, session: dict[str, Any], inputs: Msg | None = None):
        try:
            return await orchestrator.run(user_id, session, inputs)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("")
    async def create(user_id: str = Header(alias="X-User-ID")):
        session = create_session(bank_version=bank.version)
        if not await repository.create(user_id, session):
            raise HTTPException(409, "Session id collision")
        return session

    @router.get("/{session_id}")
    async def get_session(session_id: str, user_id: str = Header(alias="X-User-ID")):
        return await load(user_id, session_id)

    @router.post("/{session_id}/consent")
    async def consent(session_id: str, request: ConsentRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "consent_pending":
            raise HTTPException(409, "Consent has already been recorded")
        session = grant_consent(session, request.granted)
        await repository.save(user_id, session)
        return session

    @router.get("/{session_id}/next-question")
    async def next_question(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting":
            raise HTTPException(409, f"Session is {session['status']}")
        events = await run_sop(user_id, session)
        question = next((event for event in events if event["type"] == "ASSESSMENT_QUESTION"), None)
        if question:
            return {"type": "question", "question": question["question"], "events": events}
        topic = next((event for event in events if event["type"] == "TOPIC_OPENED"), None)
        if topic:
            return {"type": "topic_opened", "topic": topic["topic"], "events": events}
        if session["status"] == "blocked_for_urgent_care":
            return {"type": "urgent", "events": events}
        return {"type": "stage_complete", "nextStage": session["stage"], "events": events}

    @router.post("/{session_id}/answers")
    async def save_answer(session_id: str, request: AnswerRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session = answer_question(session, bank, request.questionId, request.value, request.skipped)
        except KeyError as exc:
            raise HTTPException(404, "Question not found in active bank") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        events = await run_sop(user_id, session, UserMsg(name="assessment-api", content="answer-recorded"))
        next_question = next((event for event in events if event["type"] == "ASSESSMENT_QUESTION"), None)
        topic = next((event for event in events if event["type"] == "TOPIC_OPENED"), None)
        return {"session": session, "next": next_question, "topic": topic, "events": events}

    @router.post("/{session_id}/advance")
    async def advance(session_id: str, request: AdvanceRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting":
            raise HTTPException(409, f"Session is {session['status']}")
        if request.stage is not None and request.stage != session["stage"]:
            raise HTTPException(422, "The requested stage is not the active SOP step")
        if session["stage"] == "screening":
            raise HTTPException(409, "Complete the screening step before advancing")
        if request.skipped:
            if session["stage"] not in STAGES:
                raise HTTPException(422, "The active stage cannot be skipped")
            session.setdefault("skippedStages", [])
            if session["stage"] not in session["skippedStages"]:
                session["skippedStages"].append(session["stage"])
        events = await run_sop(user_id, session)
        if any(event["type"] == "VERIFICATION_REJECTED" for event in events):
            raise HTTPException(409, "The active SOP step did not pass its verifier")
        return {"session": session, "events": events}

    @router.post("/{session_id}/interpretations")
    async def interpretation(session_id: str, request: InterpretationRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session, result = await orchestrator.interpret(user_id, session, request.input, request.interpretation)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"session": session, **result}

    @router.post("/{session_id}/messages")
    async def message_agent(session_id: str, request: AgentMessageRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting" or session["stage"] not in {"basic_info", "health_concerns", "lifestyle", "medical_history"}:
            raise HTTPException(409, "The consultation agent is unavailable in this session state")
        if any(signal["level"] == "urgent" for signal in bank.triggered_signals(session["answers"])):
            raise HTTPException(409, "Urgent risk blocks the consultation agent")
        try:
            result = await orchestrator.consult(user_id, session, request.message)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not result["reply"]:
            raise HTTPException(502, "Consultation agent returned no text")
        return result

    @router.post("/{session_id}/facts/{fact_id}")
    async def resolve_fact(session_id: str, fact_id: str, request: FactRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session, events = await orchestrator.resolve_fact(
                user_id, session, fact_id, request.action, request.value,
            )
        except KeyError as exc:
            raise HTTPException(404, "Fact not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"session": session, "events": events}

    @router.post("/{session_id}/reports")
    async def generate_report(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "report_ready" or not session["reports"]:
            raise HTTPException(409, "The report SOP step has not completed")
        return {"session": session, "report": session["reports"][-1]}

    return router
