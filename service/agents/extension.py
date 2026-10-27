from __future__ import annotations

from pydantic import BaseModel
from agentscope.message import UserMsg

from .model import create_chat_model


class ExtensionDecision(BaseModel):
    questionText: str | None = None
    dimension: str | None = None


async def propose_extension(message: str, facts: list[dict]) -> ExtensionDecision:
    confirmed = [fact for fact in facts if fact.get("status") == "confirmed"]
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="extension-question", content=(
            "判断是否需要针对用户刚才说的健康诉求补充问一个题库外澄清问题。若信息已足够则questionText返回null。"
            "只能问持续时间、频率、日常影响、是否已就医/是否在用药或其他非诊断事实；一次只问一件事；"
            "不得诊断、处方、承诺效果，也不得代替题库原题。dimension只能使用已有健康维度。"
            f"\n用户刚才的话：{message}\n已确认事实：{confirmed}"
        ))],
        structured_model=ExtensionDecision,
    )
    decision = ExtensionDecision.model_validate(result.content)
    if decision.questionText and not decision.dimension:
        raise ValueError("An extension question must identify its health dimension")
    return decision
