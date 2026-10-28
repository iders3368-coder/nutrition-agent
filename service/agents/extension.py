from __future__ import annotations

from pydantic import BaseModel
from agentscope.message import UserMsg

from ..data_loader import persona_template
from ..data_loader import dimension_data
from .model import create_chat_model


class ExtensionDecision(BaseModel):
    questionText: str | None = None
    dimension: str | None = None


class ExtensionAnswerJudgement(BaseModel):
    answersPending: bool
    value: str | None = None


async def classify_extension_answer(
    question_text: str, transcript: str, dimension: str | None
) -> ExtensionAnswerJudgement:
    """判断用户这句话是否真的在回答待答的引申追问。
    不是答案时必须放行给正常解析，否则会把新话题误填进 duration。"""
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="extension-answer-judge", content=persona_template(
            "extensionAnswerJudgePrompt",
            question=question_text,
            dimension=dimension or "健康",
            message=transcript,
        ))],
        structured_model=ExtensionAnswerJudgement,
    )
    return ExtensionAnswerJudgement.model_validate(result.content)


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
