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

    def screening_question_ids(self) -> list[str]:
        return [
            question["id"] for question in self.questions
            if question["answerType"] in {"single_choice", "multi_choice", "boolean"}
            and "主流程" in question["tags"]
        ]

    def next_question(self, answers: dict[str, Any]) -> dict[str, Any]:
        urgent = [signal for signal in self.triggered_signals(answers) if signal["level"] == "urgent"]
        if urgent:
            return {"type": "urgent", "signals": urgent}
        eligible = self.question_candidates(answers)
        if eligible:
            return {"type": "question", "question": eligible[0]}
        return {"type": "review"}

    def question_candidates(self, answers: dict[str, Any], topic: str | None = None) -> list[dict[str, Any]]:
        """Return only unanswered, visible questions allowed by the audited route."""
        screening_ids = set(self.screening_question_ids())
        main_concerns = _answer_value(answers, "MR-009")
        selected_domains = {
            TOPIC_MAP[value]
            for value in (main_concerns if isinstance(main_concerns, list) else [main_concerns])
            if value in TOPIC_MAP
        }
        eligible = []
        for question in self.questions:
            if _is_answered(answers, question["id"]) or not self.visible(question, answers):
                continue
            if question["answerType"] not in {"single_choice", "multi_choice", "boolean"}:
                continue
            if question["id"] in screening_ids:
                eligible.append(question)
            elif question["domain"] in selected_domains and (topic is None or question["domain"] == topic):
                eligible.append(question)
        return eligible

    def eligible_topics(self, answers: dict[str, Any]) -> list[str]:
        screening_ids = set(self.screening_question_ids())
        if any(question["id"] in screening_ids for question in self.question_candidates(answers)):
            return []
        return list(dict.fromkeys(
            question["domain"] for question in self.question_candidates(answers)
            if question["id"] not in screening_ids
        ))

    def next_screening_question(self, answers: dict[str, Any]) -> dict[str, Any]:
        return self.next_question(answers)

    def is_assessment_question(self, question: dict[str, Any], answers: dict[str, Any]) -> bool:
        if question["id"] in self.screening_question_ids():
            return True
        main_concerns = _answer_value(answers, "MR-009")
        selected = main_concerns if isinstance(main_concerns, list) else [main_concerns]
        selected_domains = {TOPIC_MAP[value] for value in selected if value in TOPIC_MAP}
        return question["domain"] in selected_domains
