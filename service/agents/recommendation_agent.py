from __future__ import annotations

from typing import Literal

from pydantic import Field, create_model
from agentscope.message import UserMsg

from .model import create_chat_model


async def recommend(rules: dict, facts: list[dict], dimensions: list[dict], evidence: list[dict]) -> list[dict]:
    allowed_facts = [fact for fact in facts if fact.get("status") == "confirmed"]
    allowed_source_ids = sorted({
        item["id"] for item in evidence
        if item.get("kb") == "particle" and item.get("recommendationEligible") is True
    })
    if not allowed_source_ids:
        return []

    source_id_type = Literal.__getitem__(tuple(allowed_source_ids))
    CandidateOutput = create_model(
        "RecommendationCandidateOutput",
        particleId=(str, ...),
        dailyUnits=(int, Field(ge=1, le=8)),
        reason=(str, ...),
        factIds=(list[str], Field(default_factory=list)),
        sourceIds=(list[source_id_type], Field(min_length=1)),
    )
    RecommendationOutput = create_model(
        "RecommendationOutput",
        candidates=(list[CandidateOutput], Field(default_factory=list)),
    )
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="particle-recommender", content=(
            "结合已确认档案、评估维度和检索证据，从粒子数据中选择候选。仅输出候选 particleId、每日粒数、简短理由、"
            "理由引用事实 factIds 和语料 sourceIds。sourceIds 只能从下方粒子知识来源白名单中选择，不能引用目录 ID、"
            "未列出的来源或其他知识库条目；每个候选必须引用至少一个与其粒子对应的来源。若睡眠和精力均有已确认困扰，"
            "且候选未显示安全门禁忌，至少提出一个覆盖相关维度的候选。不得声称诊断、治疗或疗效。"
            f"\n允许的 sourceId 白名单：{allowed_source_ids}"
            f"\n粒子目录：{rules['particles']}\n档案：{allowed_facts}\n评估：{dimensions}\n粒子知识证据：{evidence}"
        ))],
        structured_model=RecommendationOutput,
    )
    items = RecommendationOutput.model_validate(result.content).candidates
    allowed = set(allowed_source_ids)
    candidates = [item.model_dump() for item in items]
    if any(not set(item["sourceIds"]).issubset(allowed) for item in candidates):
        raise ValueError("Recommendation model referenced a source outside the retrieved particle KB allowlist")
    return candidates
