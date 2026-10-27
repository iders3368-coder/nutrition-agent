from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.sop import SOPPhase, SOPRunState
from agentscope.tool import FunctionTool, Toolkit

from ..engines.questionnaire import QuestionBank
from ..engines.sessions import SENSITIVE_TYPES, STAGES


class AssessmentTools:
    """Session-scoped, constrained operations available to the consultant."""

    FACT_TYPES = SENSITIVE_TYPES | {"profile", "symptom", "lifestyle_habit"}

    def __init__(self, bank: QuestionBank, session: dict[str, Any], sop_state: SOPRunState, user_message: str = ""):
        self.bank = bank
        self.session = session
        self.sop_state = sop_state
        self.user_message = user_message.casefold()
        self.requested_action: str | None = None
        self.fact_cards: list[dict[str, Any]] = []

    def toolkit(self) -> Toolkit:
        permission = PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="Assessment tools are bounded by active session and SOP rules.",
        )
        return Toolkit(tools=[
            FunctionTool(self.propose_candidate_fact, name="propose_candidate_fact", permission=permission),
            FunctionTool(self.request_fact_confirmation, name="request_fact_confirmation", permission=permission),
            FunctionTool(self.go_back_one_question, name="go_back_one_question", permission=permission),
            FunctionTool(self.skip_current_stage, name="skip_current_stage", permission=permission),
        ])

    async def propose_candidate_fact(
        self,
        fact_type: str,
        value: Any,
        evidence_excerpt: str,
    ) -> dict[str, Any]:
        """Record a user-stated fact as an unconfirmed candidate and return its card."""
        self._require_active_stage()
        if not evidence_excerpt.strip() or evidence_excerpt.casefold() not in self.user_message:
            return {"error": "evidence_excerpt_not_found_in_user_message"}
        if fact_type not in self.FACT_TYPES:
            return {"error": "unsupported_fact_type"}
        fact_id = f"fact-{uuid4().hex}"
        fact = {
            "id": fact_id,
            "type": fact_type,
            "value": value,
            "stage": self.session["stage"],
            "status": "candidate",
            "source": {
                "id": f"conversation-{uuid4().hex}",
                "modality": "text",
                "capturedAt": datetime.now(timezone.utc).isoformat(),
                "reference": f"session://{self.session['id']}/conversation",
            },
            "evidence": {"excerpt": evidence_excerpt},
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
        self.session.setdefault("facts", []).append(fact)
        self.requested_action = f"fact-candidates:{self.session['stage']}"
        card = {
            "id": f"confirm-{fact_id}",
            "factId": fact_id,
            "factType": fact_type,
            "value": value,
            "evidence": fact["evidence"],
            "status": "awaiting_confirmation",
            "actions": ["confirm", "edit", "reject"],
        }
        self.fact_cards.append(card)
        return card

    async def request_fact_confirmation(self, fact_id: str) -> dict[str, Any]:
        """Return the confirmation card for an existing candidate fact."""
        fact = self._find_candidate(fact_id)
        if fact is None:
            return {"error": "candidate_fact_not_found"}
        self.requested_action = f"fact-candidates:{self.session['stage']}"
        return {
            "id": f"confirm-{fact_id}",
            "factId": fact_id,
            "factType": fact["type"],
            "value": fact["value"],
            "evidence": fact["evidence"],
            "status": "awaiting_confirmation",
            "actions": ["confirm", "edit", "reject"],
        }

    async def go_back_one_question(self) -> dict[str, Any]:
        """Withdraw the latest questionnaire answer in the active stage."""
        explicit_back = any(phrase in self.user_message for phrase in (
            "previous question", "go back", "back one", "上一题", "返回", "退回",
        ))
        if not explicit_back:
            return {"error": "user_did_not_request_previous_question"}
        if self.session["status"] != "collecting":
            return {"error": "session_not_collecting"}
        if self.session["status"] == "blocked_for_urgent_care":
            return {"error": "urgent_block_cannot_be_reversed"}
        answers = self.session.get("answers", {})
        last_answer = next((
            event.get("payload", {}).get("questionId")
            for event in reversed(self.session.get("events", []))
            if event.get("type") == "answer_saved"
        ), None)
        if not last_answer or last_answer not in answers:
            return {"error": "no_previous_question"}
        question_id = last_answer
        answers.pop(question_id, None)
        stage_index = STAGES.index(self.session["stage"])
        self.requested_action = f"assessment:back:{self.session['stage']}"
        self.session.pop("pendingQuestionId", None)
        self.session["events"].append({
            "type": "question_reverted",
            "payload": {"questionId": question_id},
        })
        self._reset_sop_from(stage_index)
        return {"questionId": question_id, "status": "reverted"}

    async def skip_current_stage(self) -> dict[str, Any]:
        """Request skipping the active stage only when its SOP permits skipping."""
        self._require_active_stage()
        explicit_decline = any(phrase in self.user_message for phrase in (
            "skip", "rather not", "don't want", "do not want", "prefer not",
            "不想说", "不愿意说", "不想回答", "拒绝回答", "跳过",
        ))
        if not explicit_decline:
            return {"error": "user_did_not_explicitly_decline"}
        stage = self.session["stage"]
        if stage not in STAGES:
            return {"error": "stage_not_skippable"}
        self.session.setdefault("skippedStages", [])
        if stage not in self.session["skippedStages"]:
            self.session["skippedStages"].append(stage)
        self.requested_action = f"assessment:skip:{stage}"
        return {"stage": stage, "status": "skip_requested"}

    def _require_active_stage(self) -> None:
        if self.session.get("status") != "collecting" or self.session.get("stage") not in STAGES:
            raise ValueError("No active consultation stage")

    def _find_candidate(self, fact_id: str) -> dict[str, Any] | None:
        return next((
            fact for fact in self.session.get("facts", [])
            if fact.get("id") == fact_id and fact.get("status") == "candidate"
        ), None)

    def _reset_sop_from(self, index: int) -> None:
        for step in self.sop_state.steps[index:]:
            step.phase = SOPPhase.PENDING
            step.given = []
            step.submission = None
            step.verifications = []
