from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .questionnaire import QuestionBank
from ..sop.definition import SOP_VERSION
from ..data_loader import persona_error


STAGES = ["basic_info", "health_concerns", "lifestyle", "medical_history"]
SENSITIVE_TYPES = {"disease", "medication", "allergy", "lab_indicator", "skin_observation"}
MODALITIES = {"option", "text", "text_message", "voice_transcript", "report_extract", "skin_photo"}
ANALYSIS_KINDS = {"reply", "processed", "finding", "next_action", "quality_issue"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_session(session_id: str | None = None, bank_version: str | None = None) -> dict[str, Any]:
    return {
        "id": session_id or str(uuid4()), "bankVersion": bank_version,
        "sopVersion": SOP_VERSION, "status": "consent_pending", "stage": "basic_info",
        "answers": {}, "facts": [], "events": [], "reports": [], "priorityDimensions": [],
        "skippedStages": [], "healthNarrativeReceived": False, "createdAt": now_iso(),
        "openingStep": "whose", "whoseChoice": None, "assessedPerson": None, "openingSex": None,
        "conversation": [],
    }


def grant_consent(session: dict[str, Any], granted: bool) -> dict[str, Any]:
    updated = dict(session)
    updated["status"] = "collecting" if granted else "consent_declined"
    updated["stage"] = "basic_info" if granted else "consent_pending"
    _event(updated, "consent", {"granted": granted})
    return updated


def answer_question(session: dict[str, Any], bank: QuestionBank, question_id: str, value: Any, skipped: bool = False) -> dict[str, Any]:
    if session["status"] != "collecting" or session["stage"] not in STAGES:
        raise ValueError(persona_error("notActiveStage"))
    question = bank.question(question_id)
    if skipped and question.get("required", True):
        raise ValueError(persona_error("requiredNotSkippable"))
    if not bank.visible(question, session["answers"]):
        raise ValueError(persona_error("notVisible"))
    if not bank.is_assessment_question(question, session["answers"], session["stage"]):
        raise ValueError(persona_error("outsideRoute"))
    pending_question_id = session.get("pendingQuestionId")
    if pending_question_id is not None and pending_question_id != question_id:
        raise ValueError(persona_error("onlyCurrentQuestion"))
    if pending_question_id is None:
        expected = bank.next_stage_question(session["stage"], session["answers"], session.get("priorityDimensions"))
        if expected.get("type") != "question" or expected["question"]["id"] != question_id:
            raise ValueError(persona_error("onlyCurrentQuestion"))
    if skipped:
        answer = {"skipped": True, "value": None}
    else:
        _validate_answer(question, value)
        answer = value
    updated = {**session, "answers": {**session["answers"], question_id: answer}}
    medical_type = next((tag for tag in question.get("tags", []) if tag in {"disease", "medication", "allergy"}), None)
    if medical_type and not skipped:
        updated["facts"] = [
            *updated["facts"],
            {
                "id": f"answer:{question_id}",
                "type": medical_type,
                "stage": session["stage"],
                "status": "confirmed",
                "value": {"value": value},
                "evidence": {"questionId": question_id},
                "source": {"questionId": question_id, "modality": "option"},
                "createdAt": now_iso(),
                "confirmedAt": now_iso(),
            },
        ]
    updated.pop("pendingQuestionId", None)
    signals = bank.triggered_signals(updated["answers"])
    urgent = [signal for signal in signals if signal["level"] == "urgent"]
    _event(updated, "answer_saved", {"questionId": question_id})
    if urgent:
        updated["status"] = "blocked_for_urgent_care"
        _event(updated, "urgent_block", {"signals": urgent})
    return updated


def add_candidate_fact(session: dict[str, Any], candidate: dict[str, Any], input_record: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if session["status"] != "collecting" or session["stage"] not in STAGES:
        raise ValueError(persona_error("factStageOnly"))
    if not candidate.get("id") or not candidate.get("type") or "value" not in candidate or not candidate.get("evidence"):
        raise ValueError(persona_error("factFieldsRequired"))
    if candidate.get("stage", session["stage"]) != session["stage"]:
        raise ValueError(persona_error("factStageMismatch"))
    _validate_modality_fact(candidate, input_record)
    status = "candidate" if (
        candidate.get("type") in SENSITIVE_TYPES | {"symptom", "lifestyle_habit", "profile"}
        or input_record["modality"] in {"report_extract", "skin_photo", "voice_transcript"}
    ) else "confirmed"
    fact = {
        **candidate, "stage": session["stage"], "status": status,
        "source": {**input_record, "evidence": candidate["evidence"]},
        "createdAt": now_iso(),
    }
    updated = {**session, "facts": [*session["facts"], fact]}
    _event(updated, "fact_candidate_created", {"factId": fact["id"], "status": status})
    card = {
        "id": f"confirm-{fact['id']}", "factId": fact["id"], "status": "awaiting_confirmation" if status == "candidate" else "recorded",
        "factType": fact["type"], "value": fact["value"], "evidence": fact["evidence"],
        "actions": ["confirm", "edit", "reject"] if status == "candidate" else [],
    }
    return updated, card


def register_input(session: dict[str, Any], input_record: dict[str, Any]) -> dict[str, Any]:
    if session["status"] != "collecting" or session["stage"] not in STAGES:
        raise ValueError(persona_error("inputStageOnly"))
    updated = dict(session)
    updated["inputs"] = [*session.get("inputs", []), input_record]
    updated.setdefault("events", []).append({
        "id": input_record["id"], "type": "INPUT_ACCEPTED", "stage": session["stage"],
        "modality": input_record["modality"], "adapter": "mock", "status": "awaiting_interpretation",
        "createdAt": input_record["capturedAt"],
    })
    return updated


def confirm_fact(session: dict[str, Any], fact_id: str, action: str, value: Any = None) -> dict[str, Any]:
    if action not in {"confirm", "edit", "reject"}:
        raise ValueError(persona_error("actionUnsupported"))
    found = False
    facts = []
    for fact in session["facts"]:
        if fact["id"] != fact_id:
            facts.append(fact)
            continue
        found = True
        if fact["status"] != "candidate":
            raise ValueError(persona_error("onlyCandidateConfirm"))
        changed = dict(fact)
        if action == "reject":
            changed["status"] = "rejected"
        else:
            if action == "edit":
                if value is None:
                    raise ValueError(persona_error("editNeedsValue"))
                changed["value"] = value
            changed["status"] = "confirmed"
        changed["confirmedAt"] = now_iso()
        facts.append(changed)
    if not found:
        raise KeyError(fact_id)
    updated = {**session, "facts": facts}
    _event(updated, "fact_confirmation", {"factId": fact_id, "action": action})
    return updated


def apply_interpretation(session: dict[str, Any], input_record: dict[str, Any], interpretation: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if input_record.get("modality") not in MODALITIES or not all(input_record.get(key) for key in ("id", "capturedAt", "reference")):
        raise ValueError(persona_error("inputInvalid"))
    if session["status"] != "collecting":
        raise ValueError(persona_error("interpretStageOnly"))
    if not isinstance(interpretation.get("candidates"), list) or not isinstance(interpretation.get("analysisEvents"), list):
        raise ValueError(persona_error("interpretShape"))
    for event in interpretation["analysisEvents"]:
        if event.get("kind") not in ANALYSIS_KINDS or not event.get("message"):
            raise ValueError(persona_error("analysisEventInvalid"))
    modality = input_record["modality"]
    if modality == "skin_photo":
        quality = interpretation.get("photoQuality") or {}
        if quality.get("status") not in {"passed", "failed"} or (quality["status"] == "failed" and not quality.get("reason")):
            raise ValueError(persona_error("photoQualityFailed"))
        if quality["status"] == "failed":
            return session, {"factCards": [], "analysisEvents": interpretation["analysisEvents"], "retry": {"modality": modality, "reason": quality["reason"]}}
    updated, cards = session, []
    for candidate in interpretation["candidates"]:
        updated, card = add_candidate_fact(updated, candidate, input_record)
        cards.append(card)
    updated = dict(updated)
    updated["events"] = [*updated["events"], *[
        {"id": str(uuid4()), "type": item["kind"], "message": item["message"], "createdAt": now_iso()}
        for item in interpretation["analysisEvents"]
    ]]
    return updated, {"factCards": cards, "analysisEvents": interpretation["analysisEvents"], "retry": None}


def _validate_answer(question: dict[str, Any], value: Any) -> None:
    kind = question["answerType"]
    option_values = {option["value"] for option in question["options"]}
    if kind == "single_choice" and value not in option_values:
        raise ValueError(persona_error("answerOptionInvalid"))
    if kind == "multi_choice":
        if not isinstance(value, list) or any(item not in option_values for item in value):
            raise ValueError(persona_error("answerOptionsInvalid"))
        exclusive = {option["value"] for option in question["options"] if option.get("exclusive")}
        if any(item in exclusive for item in value) and len(value) != 1:
            raise ValueError(persona_error("answerExclusiveConflict"))
    if kind == "boolean" and not isinstance(value, bool):
        raise ValueError(persona_error("answerBooleanRequired"))
    if kind == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(persona_error("answerNumericRequired"))
        low, high = question.get("min"), question.get("max")
        if (low is not None and value < low) or (high is not None and value > high):
            unit = question.get("unit") or "数值"
            span = f"{low if low is not None else '不限'}–{high if high is not None else '不限'}"
            raise ValueError(persona_error("answerOutOfRange", unit=unit, span=span))
    if kind in {"short_text", "text"} and (not isinstance(value, str) or not value.strip()):
        raise ValueError(persona_error("answerTextRequired"))


def _validate_modality_fact(candidate: dict[str, Any], source: dict[str, Any]) -> None:
    modality = source["modality"]
    if modality == "skin_photo" and candidate["type"] != "skin_observation":
        raise ValueError(persona_error("skinTypeOnly"))
    if modality == "report_extract" and candidate["type"] == "lab_indicator":
        val, evidence = candidate["value"], candidate["evidence"]
        if not all(val.get(key) not in (None, "") for key in ("name", "number", "unit", "observedAt")):
            raise ValueError(persona_error("labFieldsRequired"))
        if not evidence.get("page") or not evidence.get("location"):
            raise ValueError(persona_error("labEvidenceRequired"))


def _event(session: dict[str, Any], event_type: str, payload: dict[str, Any]) -> None:
    session.setdefault("events", []).append({"id": str(uuid4()), "type": event_type, "payload": payload, "createdAt": now_iso()})
