from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ..data_loader import dimension_data
from ..settings import question_bank_path


ROOT = Path(__file__).resolve().parents[2]
ACTIVE_BANK = ROOT / "question-bank" / "active" / "questions.jsright-v5-draft-20261027.json"
SCHEMA_FILE = ROOT / "question-bank" / "schema.json"
LIFESTYLE_TAGS = frozenset({"diet", "exercise", "frequency", "screen", "alcohol", "outfood", "习惯"})
MEDICAL_TAGS = frozenset({"medical", "disease", "medication", "allergy"})


def _health_domains() -> set[str]:
    return {
        item["id"] for item in dimension_data()["dimensions"]
        if item.get("inQuestionBank") and item["id"] != "baseline"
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
    def load(cls, path: Path | None = None) -> "QuestionBank":
        path = path or question_bank_path()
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
            tags = set(question.get("tags", []))
            if stage == "basic_info":
                allowed = question.get("domain") == "baseline"
            elif stage == "health_concerns":
                allowed = (
                    question.get("domain") in _health_domains()
                    and not tags.intersection(LIFESTYLE_TAGS | MEDICAL_TAGS)
                )
            elif stage == "lifestyle":
                allowed = bool(tags.intersection(LIFESTYLE_TAGS)) or question.get("domain") in {"activity", "nutrition"}
            elif stage == "medical_history":
                allowed = question.get("domain") == "safety" or bool(tags.intersection(MEDICAL_TAGS))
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
