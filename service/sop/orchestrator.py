from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable
from time import perf_counter
from uuid import uuid4

from agentscope.message import Msg, UserMsg
from agentscope.state import AgentState
from agentscope.sop import SOPRunState

from ..agents.roles import create_consultation_agent
from ..data_loader import persona_data, persona_template
from ..agents.understanding import (
    concern_candidate,
    lifestyle_candidate,
    MedicalHistoryItem,
    parse_medical_history,
    parse_health_concerns,
    parse_lifestyle,
)
from ..agents.extension import propose_extension
from ..engines.questionnaire import QuestionBank
from ..engines.sessions import add_candidate_fact, confirm_fact, apply_interpretation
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
        understanding_events: list[dict[str, Any]] = []
        parsed_cards: list[dict[str, Any]] = []
        if session["stage"] == "health_concerns":
            session["healthNarrativeReceived"] = True
        extension_answer_event = None
        pending_extension = session.pop("pendingExtension", None)
        if pending_extension:
            fact_id = f"fact-{uuid4().hex}"
            confirmed_fact = {
                "id": fact_id, "type": "symptom", "stage": session["stage"],
                "topic": pending_extension["dimension"], "status": "confirmed",
                "value": {"dimension": pending_extension["dimension"], "concern": message.strip()},
                "evidence": {"excerpt": message.strip()},
                "source": {"modality": "text", "reference": f"session://{session['id']}/conversation"},
                "audit": {"triggeringAnswer": pending_extension["triggeringAnswer"], "questionText": pending_extension["questionText"]},
                "createdAt": datetime.now(timezone.utc).isoformat(), "confirmedAt": datetime.now(timezone.utc).isoformat(),
            }
            session.setdefault("facts", []).append(confirmed_fact)
            session.setdefault("events", []).append({
                "id": fact_id, "type": "extension_answer_confirmed", "stage": session["stage"],
                "payload": {"triggeringAnswer": pending_extension["triggeringAnswer"], "questionText": pending_extension["questionText"], "factId": fact_id},
                "createdAt": datetime.now(timezone.utc).isoformat(),
            })
            extension_answer_event = {
                "type": "EXTENSION_ANSWER_RECORDED", "stage": session["stage"],
                "factId": fact_id, "summary": persona_template("extensionAnswerConfirmed", summary=message.strip()),
            }
        if session["stage"] == "health_concerns" and len(message.strip()) >= 4:
            parsed = await parse_health_concerns(message)
            session["priorityDimensions"] = list(dict.fromkeys(parsed.priorityDimensions or [item.dimension for item in parsed.items]))
            if parsed.items:
                understanding_events.append({
                    "type": "HEALTH_CONCERN_FEEDBACK",
                    "stage": session["stage"],
                    "text": persona_template("narrationFeedback", summary=message.strip()),
                    "hitDimensions": session["priorityDimensions"],
                    "followUpPrompts": [persona_template("followUpPrompt", dimension=item) for item in session["priorityDimensions"]],
                })
                for item in parsed.items:
                    session, card = add_candidate_fact(session, concern_candidate(item, session["stage"]), {
                        "id": f"conversation-{uuid4().hex}", "modality": "text",
                        "capturedAt": datetime.now(timezone.utc).isoformat(),
                        "reference": f"session://{session['id']}/conversation",
                    })
                    parsed_cards.append(card)
        elif session["stage"] == "lifestyle" and len(message.strip()) >= 4:
            combined = "\n".join([*session.get("pendingLifestyleEvidence", []), message.strip()])
            parsed = await parse_lifestyle(combined)
            incomplete = []
            for item in parsed.items:
                if item.frequency is None or item.project is None or item.duration is None:
                    incomplete.append(item)
            if incomplete:
                session["pendingLifestyleEvidence"] = [combined]
                missing = list(dict.fromkeys(
                    key for item in incomplete for key, value in {
                        "frequency": item.frequency, "project": item.project, "duration": item.duration,
                    }.items() if value is None
                ))
                understanding_events.append({
                    "type": "LIFESTYLE_FIELD_REQUIRED", "stage": session["stage"],
                    "missingFields": missing,
                    "text": persona_template("lifestyleMissingWithFields", fields="、".join(missing)),
                })
            else:
                session.pop("pendingLifestyleEvidence", None)
                for item in parsed.items:
                    session, card = add_candidate_fact(session, lifestyle_candidate(item, session["stage"]), {
                        "id": f"conversation-{uuid4().hex}", "modality": "text",
                        "capturedAt": datetime.now(timezone.utc).isoformat(),
                        "reference": f"session://{session['id']}/conversation",
                    })
                    parsed_cards.append(card)
        elif session["stage"] == "medical_history" and len(message.strip()) >= 2:
            parsed = await parse_medical_history(message)
            found_types = set()
            for item in parsed.items:
                found_types.add(item.factType)
                fact = {
                    "id": f"fact-{uuid4().hex}", "type": item.factType,
                    "stage": session["stage"], "value": {"value": item.value},
                    "evidence": {"excerpt": item.evidence},
                }
                session, card = add_candidate_fact(session, fact, {
                    "id": f"conversation-{uuid4().hex}", "modality": "text",
                    "capturedAt": datetime.now(timezone.utc).isoformat(),
                    "reference": f"session://{session['id']}/conversation",
                })
                parsed_cards.append(card)
            required_types = {"disease", "medication", "allergy"}
            missing_types = sorted(required_types - found_types)
            if missing_types:
                understanding_events.append({
                    "type": "MEDICAL_HISTORY_FIELD_REQUIRED", "stage": session["stage"],
                    "missingTypes": missing_types,
                    "text": persona_template("medicalHistoryMissing", types="、".join(missing_types)),
                })
                session, card = add_candidate_fact(session, lifestyle_candidate(item, session["stage"]), {
                    "id": f"conversation-{uuid4().hex}", "modality": "text",
                    "capturedAt": datetime.now(timezone.utc).isoformat(),
                    "reference": f"session://{session['id']}/conversation",
                })
                parsed_cards.append(card)
        extension_event = None
        if session["stage"] == "health_concerns" and not pending_extension:
            decision = await propose_extension(
                message, session.get("facts", []),
                next(iter(session.get("priorityDimensions", [])), None),
            )
            if decision.questionText:
                session["pendingExtension"] = {
                    "dimension": decision.dimension,
                    "triggeringAnswer": message,
                    "questionText": decision.questionText,
                }
                extension_event = {
                    "type": "EXTENSION_MESSAGE", "stage": session["stage"],
                    "messageId": f"extension-{uuid4().hex}",
                    "triggerEvidence": message,
                    "questionText": decision.questionText,
                    "audit": {"userAnswer": message, "questionText": decision.questionText},
                }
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
        all_cards = [*parsed_cards, *toolbox.fact_cards]
        return {
            "reply": "".join(getattr(block, "text", "") for block in reply.content).strip(),
            "stage": session["stage"],
            "events": [*understanding_events, *([extension_answer_event] if extension_answer_event else []), {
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
            }, *([extension_event] if extension_event else []), *events],
            "factCards": all_cards,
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
            pending_extension = session.pop("pendingExtension", None)
            if pending_extension:
                fact = {
                    "id": f"fact-{uuid4().hex}", "type": "symptom", "stage": session["stage"],
                    "topic": pending_extension["dimension"], "status": "confirmed",
                    "value": {"dimension": pending_extension["dimension"], "concern": transcript.strip()},
                    "evidence": {"excerpt": transcript.strip()},
                    "source": {"modality": modality, "reference": input_record["reference"]},
                    "audit": {"triggeringInputId": pending_extension["inputId"], "questionText": pending_extension["questionText"]},
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                    "confirmedAt": datetime.now(timezone.utc).isoformat(),
                }
                session.setdefault("facts", []).append(fact)
                analysis_events.append({
                    "kind": "finding",
                    "message": persona_template("extensionAnswerConfirmed", summary=transcript.strip()),
                })
            elif session["stage"] == "health_concerns":
                parsed = await parse_health_concerns(transcript)
                session["priorityDimensions"] = list(dict.fromkeys(
                    parsed.priorityDimensions or [item.dimension for item in parsed.items]
                ))
                session["healthNarrativeReceived"] = True
                candidates = [concern_candidate(item, session["stage"]) for item in parsed.items]
                if parsed.items:
                    analysis_events.append({
                        "kind": "finding",
                        "message": persona_template("narrationFeedback", summary=transcript),
                    })
                    decision = await propose_extension(
                        transcript, session.get("facts", []),
                        next(iter(session["priorityDimensions"]), None),
                    )
                    if decision.questionText:
                        session["pendingExtension"] = {
                            "dimension": decision.dimension,
                            "inputId": input_record["id"],
                            "questionText": decision.questionText,
                        }
                        analysis_events.append({
                            "kind": "next_action",
                            "message": persona_template("derivationIntro") + decision.questionText,
                            "extensionQuestion": decision.questionText,
                            "guards": persona_data()["derivationGuards"],
                        })
            elif session["stage"] == "lifestyle":
                combined = "\n".join([*session.get("pendingLifestyleEvidence", []), transcript.strip()])
                parsed = await parse_lifestyle(combined)
                complete = [item for item in parsed.items if item.frequency and item.project and item.duration]
                if not parsed.items or len(complete) != len(parsed.items):
                    session["pendingLifestyleEvidence"] = [combined]
                    analysis_events.append({
                        "kind": "next_action",
                        "message": persona_template("lifestyleMissing"),
                    })
                else:
                    session.pop("pendingLifestyleEvidence", None)
                    candidates = [lifestyle_candidate(item, session["stage"]) for item in complete]
            elif session["stage"] == "medical_history":
                parsed = await parse_medical_history(transcript)
                candidates = [{
                    "id": f"fact-{uuid4().hex}", "type": item.factType, "stage": session["stage"],
                    "value": {"value": item.value}, "evidence": {"excerpt": item.evidence},
                } for item in parsed.items]
            elif session["stage"] == "basic_info":
                # Profile values are collected from the approved questionnaire. Free text
                # is retained as an auditable input, but is not guessed into profile fields.
                analysis_events.append({
                    "kind": "processed",
                    "message": persona_template("profileInputNeedsQuestionnaire"),
                })
            cards = []
            for candidate in candidates:
                session, card = add_candidate_fact(session, candidate, input_record)
                cards.append(card)
            result = {"factCards": cards, "analysisEvents": analysis_events, "retry": None}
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
