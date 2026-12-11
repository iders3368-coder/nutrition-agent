from __future__ import annotations

import re
from typing import Any

from ..data_loader import dimension_data

def dimensions() -> list[dict[str, Any]]:
    return sorted(dimension_data()["dimensions"], key=lambda item: item["order"])


def dimension_labels() -> dict[str, str]:
    return {item["id"]: item["label"] for item in dimensions()}

_DOMAIN_ALIASES = {
    "nutrition": "baseline",
    "activity": "energy",
    "safety": "safety",
    "metabolism": "cardiometabolic",
}


def _confirmed(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [fact for fact in facts if fact.get("status") == "confirmed"]


def _fact_dimensions(fact: dict[str, Any]) -> set[str]:
    value = fact.get("value")
    if not isinstance(value, dict):
        value = {"value": value}
    dimension_ids: set[str] = set()
    topic = fact.get("topic") or fact.get("domain") or value.get("topic") or value.get("domain") or value.get("dimension")
    if isinstance(topic, str):
        topic = _DOMAIN_ALIASES.get(topic, topic)
        if topic in dimension_labels():
            dimension_ids.add(topic)

    if fact.get("type") == "profile" or any(
        key in value for key in ("age", "heightCm", "height_cm", "weightKg", "weight_kg", "sex", "bmi")
    ):
        dimension_ids.add("baseline")
    if any(key in value for key in ("sleepHours", "sleep_hours")):
        dimension_ids.add("sleep")

    raw_tokens = [str(key) for key in value]
    for item in value.values():
        if isinstance(item, str):
            raw_tokens.append(item)
        elif isinstance(item, list):
            raw_tokens.extend(str(part) for part in item if isinstance(part, str))
    tokens = {
        token.casefold()
        for raw in raw_tokens
        for token in re.split(r"[^a-zA-Z0-9]+", raw)
        if token
    }
    chinese_text = " ".join(raw_tokens)
    for definition in dimensions():
        dimension, aliases = definition["id"], definition.get("aliases", [])
        if any(
            alias.casefold() in tokens if alias.isascii()
            else alias in chinese_text
            for alias in aliases
        ):
            dimension_ids.add(dimension)
    if fact.get("type") in {"allergy", "medication"}:
        dimension_ids.add("safety")
    return dimension_ids


def assess_risks(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return deterministic risk findings; never infer from unconfirmed facts.

    正式题库把风险信号写在题目 `safety` 配置里，由 formal_profile 直接产生安全停机；
    这里只保留事实驱动维度评估的入口，不再从旧题库读取信号。
    """
    return []


def assess_risk_dimensions(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the complete report dimension set with evidence coverage."""
    confirmed = _confirmed(facts)
    findings = assess_risks(confirmed)
    catalog = dimensions()
    by_topic: dict[str, list[dict[str, Any]]] = {item["id"]: [] for item in catalog}
    evidence: dict[str, list[str]] = {item["id"]: [] for item in catalog}
    source_refs: dict[str, list[str]] = {item["id"]: [] for item in catalog}
    for fact in confirmed:
        for topic in _fact_dimensions(fact):
            if topic in evidence and fact.get("id") and fact["id"] not in evidence[topic]:
                evidence[topic].append(fact["id"])
    for finding in findings:
        topic = finding.get("topic")
        if topic in by_topic:
            by_topic[topic].append(finding)

    result = []
    for item in catalog:
        topic, label = item["id"], item["label"]
        topic_findings = by_topic[topic]
        ids = [finding["id"] for finding in topic_findings]
        refs = list(dict.fromkeys([
            ref for finding in topic_findings for ref in finding.get("sourceReferences", [])
        ] + source_refs[topic]))
        levels = {"low": 0, "medium": 1, "high": 2}
        level = max(
            (finding["level"] for finding in topic_findings if finding.get("level") in levels),
            key=levels.get,
            default=None,
        )
        has_evidence = bool(evidence[topic] or source_refs[topic] or topic_findings)
        result.append({
            "id": topic,
            "label": label,
            "status": "assessed" if level is not None else "insufficient_evidence" if has_evidence else "not_assessed",
            "level": level,
            "riskIds": ids,
            "evidenceFactIds": evidence[topic],
            "sourceReferences": refs,
        })
    return result
