from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from agentscope.message import Msg, UserMsg

from .engines.questionnaire import QuestionBank
from .engines.sessions import (
    STAGES, answer_question, create_session, grant_consent,
)
from .sop.definition import ASSESSMENT_MILESTONES, SOP_VERSION
from .sop.orchestrator import AssessmentOrchestrator
from .engines.urgent import detect_urgent_text
from .data_loader import bundle_data, dimension_data, persona_data, persona_error, persona_template


class ConsentRequest(BaseModel):
    granted: bool


class AnswerRequest(BaseModel):
    questionId: str
    value: Any = None
    skipped: bool = False


class InterpretationRequest(BaseModel):
    inputId: str


class FactRequest(BaseModel):
    action: str
    value: Any = None


class AdvanceRequest(BaseModel):
    stage: str | None = None
    skipped: bool = False


class AgentMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ExternalInputRequest(BaseModel):
    modality: str
    reference: str = Field(min_length=1)
    transcript: str | None = None


def session_status_label(status: str) -> str:
    """会话状态的中文标签，供错误文案填充。

    内部枚举（collecting / report_ready …）不得拼进用户可见文案；
    映射缺失时回落原值，是为了让新增状态先可见再补文案，而不是直接报错。
    """
    return persona_data()["templates"].get("sessionStatusLabels", {}).get(status, status)


def create_assessment_router(bank: QuestionBank, repository, question_selector=None) -> APIRouter:
    router = APIRouter(prefix="/api/health/sessions", tags=["assessment"])
    orchestrator = AssessmentOrchestrator(bank, repository, question_selector)

    async def load(user_id: str, session_id: str) -> dict[str, Any]:
        session = await repository.get(user_id, session_id)
        if session is None:
            raise HTTPException(404, persona_error("sessionNotFound"))
        if session["bankVersion"] != bank.version or session["sopVersion"] != SOP_VERSION:
            raise HTTPException(409, persona_error("sessionVersionMismatch"))
        return session

    async def run_sop(user_id: str, session: dict[str, Any], inputs: Msg | None = None):
        try:
            events = await orchestrator.run(user_id, session, inputs)
            await repository.save(user_id, session)
            return events
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("")
    async def create(user_id: str = Header(alias="X-User-ID")):
        session = create_session(bank_version=bank.version)
        if not await repository.create(user_id, session):
            raise HTTPException(409, persona_error("sessionIdCollision"))
        return session

    @router.get("/catalog")
    async def catalog():
        return {
            "dimensions": dimension_data(), "bundles": bundle_data(), "bankVersion": bank.version,
            "stages": [item for item in ASSESSMENT_MILESTONES if item["id"] != "report"],
        }

    @router.get("/{session_id}")
    async def get_session(session_id: str, user_id: str = Header(alias="X-User-ID")):
        return await load(user_id, session_id)

    @router.post("/{session_id}/consent")
    async def consent(session_id: str, request: ConsentRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "consent_pending":
            raise HTTPException(409, persona_error("consentAlreadyRecorded"))
        session = grant_consent(session, request.granted)
        await repository.save(user_id, session)
        return session

    @router.get("/{session_id}/next-question")
    async def next_question(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting":
            raise HTTPException(409, persona_error("sessionStatusBlocked", status=session_status_label(session["status"])))
        events = await run_sop(user_id, session)
        question = next((event for event in events if event["type"] == "ASSESSMENT_QUESTION"), None)
        if question:
            return {
                "type": "question", "stage": question["stepId"],
                "question": question["question"], "skip": question.get("skip", {"allowed": False}),
                "entryPoints": question.get("entryPoints", ["voice_input", "photo_upload", "report_upload"]),
                "events": events,
            }
        awaiting = next((event for event in events if event["type"] in {
            "STAGE_AWAITING", "FACT_CONFIRMATION_REQUIRED",
            "STAGE_OPENING", "OPENING_INTRO", "OPENING_NAME_INPUT", "OPENING_SEX",
            "OPENING_PROFILE_ASK", "BMI_REPORT", "REPORT_PENDING",
        }), None)
        if awaiting:
            return {"type": "awaiting", "stage": session["stage"], "awaiting": awaiting, "events": events}
        if session["status"] == "blocked_for_urgent_care":
            return {"type": "urgent", "events": events}
        return {
            "type": "stage_complete", "nextStage": session["stage"],
            "entryPoints": ["voice_input", "photo_upload", "report_upload"], "events": events,
        }

    @router.get("/{session_id}/stage-options")
    async def stage_options(session_id: str, user_id: str = Header(alias="X-User-ID")):
        """「请提供一些选项」按钮：只读地返回当前阶段未答的题库题，不推进 SOP。"""
        session = await load(user_id, session_id)
        if session["status"] != "collecting":
            raise HTTPException(409, persona_error("sessionStatusBlocked", status=session_status_label(session["status"])))
        fields = ("id", "text", "answerType", "required", "options", "unit", "min", "max")
        questions = [
            {key: question[key] for key in fields if key in question}
            for question in bank.stage_question_candidates(
                session["stage"], session["answers"], session.get("priorityDimensions"),
            )
        ]
        return {
            "stage": session["stage"],
            "intro": persona_template("offerOptionsIntro"),
            "questions": questions[:3],
        }

    @router.post("/{session_id}/answers")
    async def save_answer(session_id: str, request: AnswerRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session = answer_question(session, bank, request.questionId, request.value, request.skipped)
        except KeyError as exc:
            raise HTTPException(404, persona_error("questionNotInBank")) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        events = await run_sop(user_id, session, UserMsg(name="assessment-api", content="answer-recorded"))
        next_question = next((event for event in events if event["type"] == "ASSESSMENT_QUESTION"), None)
        return {"session": session, "next": next_question, "events": events}

    @router.post("/{session_id}/advance")
    async def advance(session_id: str, request: AdvanceRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting":
            raise HTTPException(409, persona_error("sessionStatusBlocked", status=session_status_label(session["status"])))
        if request.stage is not None and request.stage != session["stage"]:
            raise HTTPException(422, persona_error("stageNotActive"))
        if request.skipped:
            if session["stage"] not in STAGES:
                raise HTTPException(422, persona_error("stageNotSkippable"))
            required_pending = [
                question for question in bank.stage_question_candidates(
                    session["stage"], session["answers"], session.get("priorityDimensions"),
                ) if question.get("required", True)
            ]
            if required_pending:
                raise HTTPException(422, persona_error("requiredQuestionsPending"))
            session.setdefault("skippedStages", [])
            if session["stage"] not in session["skippedStages"]:
                session["skippedStages"].append(session["stage"])
        # 阶段推进即视为放弃上一阶段的暂存追问/候选，避免跨阶段释放触发阶段不匹配
        session.pop("pendingExtension", None)
        session.pop("pendingCandidates", None)
        events = await run_sop(user_id, session)
        if any(event["type"] == "VERIFICATION_REJECTED" for event in events):
            raise HTTPException(409, persona_error("sopVerifierRejected"))
        return {"session": session, "events": events}

    @router.post("/{session_id}/inputs")
    async def external_input(session_id: str, request: ExternalInputRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        modalities = {
            "voice_input": "voice_transcript",
            "photo_upload": "skin_photo",
            "report_upload": "report_extract",
        }
        if request.modality not in modalities:
            raise HTTPException(422, persona_error("modalityUnsupported"))
        if request.modality == "voice_input" and not request.transcript:
            raise HTTPException(422, persona_error("voiceNeedsTranscript"))
        if request.modality != "voice_input" and request.transcript:
            raise HTTPException(422, persona_error("transcriptOnlyForVoice"))
        input_record = {
            "id": f"mock-input-{uuid4().hex}",
            "stage": session["stage"],
            "modality": modalities[request.modality],
            "capturedAt": datetime.now(timezone.utc).isoformat(),
            "reference": request.reference,
        }
        if request.transcript:
            input_record["transcript"] = request.transcript
        session.setdefault("inputs", []).append(input_record)
        event = {"id": input_record["id"], "type": "INPUT_ACCEPTED", "stage": session["stage"],
                 "modality": request.modality, "adapter": "mock", "status": "awaiting_interpretation"}
        session.setdefault("events", []).append(event)
        await repository.save(user_id, session)
        return {"input": input_record, "events": [event], "next": "POST /interpretations"}

    @router.post("/{session_id}/interpretations")
    async def interpretation(session_id: str, request: InterpretationRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            input_record = next((item for item in session.get("inputs", []) if item["id"] == request.inputId), None)
            if input_record is None:
                raise ValueError(persona_error("inputNotStored"))
            if input_record.get("stage") != session["stage"]:
                raise ValueError(persona_error("inputStageMismatch"))
            if input_record.get("interpretedAt"):
                raise ValueError(persona_error("inputAlreadyInterpreted"))
            input_record["interpretedAt"] = datetime.now(timezone.utc).isoformat()
            session, result = await orchestrator.interpret(user_id, session, input_record)
            await repository.save(user_id, session)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"session": session, **result}

    @router.post("/{session_id}/messages")
    async def message_agent(session_id: str, request: AgentMessageRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "collecting" or session["stage"] not in STAGES:
            raise HTTPException(409, persona_error("textInputUnavailable"))
        if any(signal["level"] == "urgent" for signal in bank.triggered_signals(session["answers"])):
            raise HTTPException(409, persona_error("urgentBlocksInput"))
        urgent = detect_urgent_text(request.message)
        if urgent:
            session["status"] = "blocked_for_urgent_care"
            session["urgentSignals"] = urgent
            session.setdefault("events", []).append({"type": "urgent_block", "payload": {"signals": urgent}, "stage": session["stage"]})
            await repository.save(user_id, session)
            return {"blocked": True, "events": [{"type": "URGENT_BLOCKED", "stepId": session["stage"], "signals": urgent}]}
        input_record = {
            "id": f"mock-input-{uuid4().hex}", "stage": session["stage"], "modality": "text_message",
            "capturedAt": datetime.now(timezone.utc).isoformat(),
            "reference": f"session://{session_id}/messages/{uuid4().hex}",
            "transcript": request.message,
        }
        session.setdefault("inputs", []).append(input_record)
        event = {"id": input_record["id"], "type": "INPUT_ACCEPTED", "stage": session["stage"],
                 "modality": "text_message", "adapter": "mock", "status": "awaiting_interpretation"}
        session.setdefault("events", []).append(event)
        await repository.save(user_id, session)
        return {"input": input_record, "events": [event], "next": "POST /interpretations"}

    @router.post("/{session_id}/facts/{fact_id}")
    async def resolve_fact(session_id: str, fact_id: str, request: FactRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session, events = await orchestrator.resolve_fact(
                user_id, session, fact_id, request.action, request.value,
            )
        except KeyError as exc:
            raise HTTPException(404, persona_error("factNotFound")) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        await repository.save(user_id, session)
        return {"session": session, "events": events}

    @router.post("/{session_id}/reports")
    async def generate_report(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "report_ready" or not session["reports"]:
            raise HTTPException(409, persona_error("reportNotReady"))
        return {"session": session, "report": session["reports"][-1]}

    return router
