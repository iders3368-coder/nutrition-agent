from __future__ import annotations

from typing import Any


class StageQuestionService:
    """Thin adapter over the deterministic, stage-scoped question bank."""

    def __init__(self, bank):
        self.bank = bank

    def next(self, stage: str, answers: dict[str, Any], priority_dimensions: list[str] | None = None):
        return self.bank.next_stage_question(stage, answers, priority_dimensions)
