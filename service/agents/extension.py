from __future__ import annotations

from pydantic import BaseModel
from agentscope.message import UserMsg

from ..data_loader import persona_template
from ..data_loader import dimension_data
from .model import create_chat_model


class ExtensionDecision(BaseModel):
    questionText: str | None = None
    dimension: str | None = None


async def propose_extension(message: str, facts: list[dict], default_dimension: str | None = None) -> ExtensionDecision:
    confirmed = [fact for fact in facts if fact.get("status") == "confirmed"]
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="extension-question", content=persona_template(
            "extensionPrompt", message=message, facts=confirmed,
            dimensions=", ".join(item["id"] for item in dimension_data()["dimensions"] if item.get("inQuestionBank")),
        ))],
        structured_model=ExtensionDecision,
    )
    decision = ExtensionDecision.model_validate(result.content)
    catalog = dimension_data()["dimensions"]
    aliases = {alias.casefold(): item["id"] for item in catalog for alias in [item["id"], *item.get("aliases", [])]}
    if decision.dimension is not None:
        normalized = aliases.get(decision.dimension.casefold())
        if normalized is None:
            raise ValueError("Extension model returned an unknown health dimension")
        decision.dimension = normalized
    if decision.questionText and decision.dimension is None:
        decision.dimension = default_dimension
        if decision.dimension is None:
            decision.questionText = None
    return decision
