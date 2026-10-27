from __future__ import annotations

from typing import Literal
from pydantic import BaseModel
from agentscope.message import UserMsg

from ..data_loader import persona_template
from .model import create_chat_model


class ExtensionDecision(BaseModel):
    questionText: str | None = None
    dimension: Literal[
        "baseline", "eye", "digestion", "energy", "hair_nails", "sleep", "mood",
        "bone_joint", "cardiometabolic", "female_health", "male_health", "immune_aging",
        "appearance", "weight_management", "liver",
    ] | None = None


async def propose_extension(message: str, facts: list[dict], default_dimension: str | None = None) -> ExtensionDecision:
    confirmed = [fact for fact in facts if fact.get("status") == "confirmed"]
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="extension-question", content=persona_template(
            "extensionPrompt", message=message, facts=confirmed,
        ))],
        structured_model=ExtensionDecision,
    )
    decision = ExtensionDecision.model_validate(result.content)
    if decision.questionText and decision.dimension is None:
        decision.dimension = default_dimension
        if decision.dimension is None:
            decision.questionText = None
    return decision
