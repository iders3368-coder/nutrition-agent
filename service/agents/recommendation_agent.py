from __future__ import annotations

from pydantic import BaseModel, Field
from agentscope.message import UserMsg

from .model import create_chat_model


class RecommendationCandidate(BaseModel):
    particleId: str
    dailyUnits: int = Field(ge=1, le=8)
    reason: str
    factIds: list[str] = []
    sourceIds: list[str] = []


class RecommendationList(BaseModel):
    candidates: list[RecommendationCandidate]


async def recommend(rules: dict, facts: list[dict], dimensions: list[dict], evidence: list[dict]) -> list[dict]:
    allowed_facts = [fact for fact in facts if fact.get("status") == "confirmed"]
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="particle-recommender", content=(
            "结合已确认档案、评估维度和检索证据，从粒子数据中选择候选。仅输出候选 particleId、每日粒数、简短理由、"
            "理由引用事实 factIds 和语料 sourceIds。不得声称诊断、治疗或疗效。" 
            f"\n粒子：{rules['particles']}\n档案：{allowed_facts}\n评估：{dimensions}\n知识库证据：{evidence}"
        ))],
        structured_model=RecommendationList,
    )
    items = RecommendationList.model_validate(result.content).candidates
    return [item.model_dump() for item in items]
