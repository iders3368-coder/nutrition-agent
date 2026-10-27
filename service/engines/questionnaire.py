from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[2]
ACTIVE_BANK = ROOT / "question-bank" / "active" / "questions.jsright-legacy-20260428.json"
SCHEMA_FILE = ROOT / "question-bank" / "schema.json"
TOPIC_MAP = {
    "bone_joint": "bone_joint",
    "eye": "eye",
    "stress": "sleep",
    "cognition": "immune_aging",
    "function_decline": "immune_aging",
    "immunity": "immune_aging",
    "male_health": "male_health",
    "female_health": "female_health",
    "menstruation": "female_health",
    "appearance": "appearance",
    "weight": "weight_management",
    "hair_nails": "hair_nails",
    "digestion": "digestion",
    "cardiometabolic": "cardiometabolic",
    "uric_acid": "cardiometabolic",
    "liver": "liver",
    "sleep": "sleep",
}
STAGE_DOMAINS = {
    "basic_info": {"baseline", "activity", "nutrition", "safety"},
    "health_concerns": set(TOPIC_MAP.values()) | {"baseline", "safety"},
    "lifestyle": {"activity", "nutrition"},
    "medical_history": {"cardiometabolic", "safety", "liver", "female_health", "male_health"},
}


def _answer_value(answers: dict[str, Any], question_id: str) -> Any:
    answer = answers.get(question_id)
    return answer.get("value") if isinstance(answer, dict) and "value" in answer else answer


def _is_answered(answers: dict[str, Any], question_id: str) -> bool:
    answer = answers.get(question_id)
    if isinstance(answer, dict) and answer.get("skipped") is True:
        return True
    return _answer_value(answers, question_id) is not None


def matches_condition(condition: dict[str, Any], answers: dict[str, Any]) -> bool:
    actual = _answer_value(answers, condition["questionId"])
    expected = condition.get("value")
    operator = condition["operator"]
    if operator == "answered":
        return actual is not None and actual != ""
    if operator == "equals":
        return actual == expected
    if operator == "notEquals":
        return actual != expected
    if operator == "contains":
        return isinstance(actual, list) and expected in actual
    if operator == "greaterThan":
        return isinstance(actual, (int, float)) and not isinstance(actual, bool) and actual > expected
    if operator == "lessThan":
        return isinstance(actual, (int, float)) and not isinstance(actual, bool) and actual < expected
    raise ValueError(f"Unsupported question condition operator: {operator}")


@dataclass(frozen=True)
class QuestionBank:
    data: dict[str, Any]

    @classmethod
    def load(cls, path: Path = ACTIVE_BANK) -> "QuestionBank":
        data = json.loads(path.read_text(encoding="utf-8"))
        schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(data)
        return cls(data)

    @property
    def version(self) -> str:
        return self.data["bankVersion"]

    @property
    def questions(self) -> list[dict[str, Any]]:
        return self.data["questions"]

    def question(self, question_id: str) -> dict[str, Any]:
        for question in self.questions:
            if question["id"] == question_id:
                return question
        raise KeyError(question_id)

    def visible(self, question: dict[str, Any], answers: dict[str, Any]) -> bool:
        return all(matches_condition(condition, answers) for condition in question["showIf"])

    def triggered_signals(self, answers: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"questionId": question["id"], **signal}
            for question in self.questions
            for signal in question["riskSignals"]
            if matches_condition(signal["trigger"], answers)
        ]

    def stage_question_candidates(
        self,
        stage: str,
        answers: dict[str, Any],
        priority_dimensions: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return the audited question-bank items for one v4 stage."""
        priority = {item: index for index, item in enumerate(priority_dimensions or [])}
        candidates = []
        for question in self.questions:
            if _is_answered(answers, question["id"]) or not self.visible(question, answers):
                continue
            if stage == "basic_info":
                allowed = question["id"] in {"MR-001", "MR-002", "MR-003", "MR-004", "MR-005", "MR-006"}
            elif stage == "health_concerns":
                allowed = question["id"] == "MR-009" or (
                    "主流程" not in question.get("tags", []) and question["domain"] in STAGE_DOMAINS[stage]
                    and "习惯" not in question.get("tags", [])
                    and not any(key.startswith("medical.") or key.startswith("safety.") for key in question.get("profileFields", []))
                )
            elif stage == "lifestyle":
                allowed = question["id"] in {"MR-007", "MR-008"} or "习惯" in question.get("tags", [])
            elif stage == "medical_history":
                allowed = question["id"] == "MR-010" or any(
                    key.startswith("medical.") or key.startswith("safety.")
                    for key in question.get("profileFields", [])
                )
            else:
                allowed = False
            if allowed:
                candidates.append(question)
        candidates.sort(key=lambda item: (priority.get(item.get("domain"), 10_000), self.questions.index(item)))
        return candidates

    def next_stage_question(
        self,
        stage: str,
        answers: dict[str, Any],
        priority_dimensions: list[str] | None = None,
    ) -> dict[str, Any]:
        urgent = [signal for signal in self.triggered_signals(answers) if signal["level"] == "urgent"]
        if urgent:
            return {"type": "urgent", "signals": urgent}
        candidates = self.stage_question_candidates(stage, answers, priority_dimensions)
        return {"type": "question", "question": candidates[0]} if candidates else {"type": "stage_complete"}

    def is_assessment_question(self, question: dict[str, Any], answers: dict[str, Any], stage: str = "basic_info") -> bool:
        return question["id"] in {
            item["id"] for item in self.stage_question_candidates(stage, answers)
        }
