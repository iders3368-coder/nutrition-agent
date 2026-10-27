from __future__ import annotations

from pydantic import BaseModel
from agentscope.message import UserMsg

from .model import create_chat_model


class RuleMatch(BaseModel):
    rule_id: str
    triggerFactIds: list[str]


class RuleMatchList(BaseModel):
    matches: list[RuleMatch]


async def match_rules(rules: dict, facts: list[dict]) -> list[dict]:
    confirmed = [fact for fact in facts if fact.get("status") == "confirmed"]
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="rule-matcher", content=(
            "根据规则触发条件和已确认事实做语义匹配，只返回确实触发的 rule_id 与引用事实 ID。"
            "不得使用其他状态事实，不得计算分数或输出风险等级。stage_skipped 规则引用使用 stage:<stage>。"
            f"\n规则：{rules['rules']}\n已确认事实：{confirmed}"
        ))],
        structured_model=RuleMatchList,
    )
    proposed = RuleMatchList.model_validate(result.content).matches
    known_rules = {rule["id"] for rule in rules["rules"]}
    known_facts = {fact["id"] for fact in confirmed}
    valid = []
    for match in proposed:
        if match.rule_id not in known_rules:
            raise ValueError(f"Rule matcher returned unknown rule id: {match.rule_id}")
        unknown_refs = [ref for ref in match.triggerFactIds if ref not in known_facts and not ref.startswith("stage:")]
        if unknown_refs:
            raise ValueError(f"Rule matcher referenced unconfirmed or unknown facts: {unknown_refs}")
        trigger = next(rule["trigger"] for rule in rules["rules"] if rule["id"] == match.rule_id)
        if any(ref.startswith("stage:") for ref in match.triggerFactIds) and trigger["kind"] != "stage_skipped":
            raise ValueError("Only stage_skipped rules may reference stage markers")
        refs = list(match.triggerFactIds)
        if trigger["kind"] == "stage_skipped" and f"stage:{trigger['stage']}" in match.triggerFactIds:
            refs.append(f"stage:{trigger['stage']}")
        if refs:
            valid.append({"rule_id": match.rule_id, "triggerFactIds": list(dict.fromkeys(refs))})
    return valid
