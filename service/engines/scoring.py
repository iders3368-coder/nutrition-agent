from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "scoring_rules.json"
LEVEL_RANK = {"low": 0, "medium": 1, "high": 2}


def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def confirmed_facts(facts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {fact["id"]: fact for fact in facts if fact.get("status") == "confirmed" and fact.get("id")}


def facts_with_confirmed_answers(facts: list[dict[str, Any]], bank, answers: dict[str, Any]) -> list[dict[str, Any]]:
    result = list(facts)
    existing = {fact.get("id") for fact in result}
    profile_values: dict[str, Any] = {}
    for question_id, raw in answers.items():
        value = raw.get("value") if isinstance(raw, dict) and "value" in raw else raw
        if isinstance(raw, dict) and raw.get("skipped") or value is None:
            continue
        try:
            question = bank.question(question_id)
        except KeyError:
            continue
        fields = question.get("profileFields", [])
        if not fields or f"answer:{question_id}" in existing:
            continue
        if question_id == "MR-009":
            domains = {
                "bone_joint": "bone_joint", "eye": "eye", "stress": "sleep", "cognition": "immune_aging",
                "function_decline": "immune_aging", "immunity": "immune_aging", "male_health": "male_health",
                "female_health": "female_health", "menstruation": "female_health", "appearance": "appearance",
                "weight": "weight_management", "hair_nails": "hair_nails", "digestion": "digestion",
                "cardiometabolic": "cardiometabolic", "uric_acid": "cardiometabolic", "liver": "liver", "sleep": "sleep",
            }
            for concern in value if isinstance(value, list) else [value]:
                if concern in domains:
                    result.append({
                        "id": f"answer:MR-009:{concern}", "type": "symptom", "stage": "health_concerns",
                        "status": "confirmed", "topic": domains[concern],
                        "value": {"dimension": domains[concern], "concern": concern},
                        "source": {"questionId": question_id}, "evidence": {"questionId": question_id},
                    })
            continue
        if question_id == "MR-004":
            profile_values["height_cm"] = value
        elif question_id == "MR-005":
            profile_values["weight_kg"] = value
        elif question_id == "MR-002":
            profile_values["age"] = value
        elif question_id == "MR-001":
            profile_values["sex"] = value
        result.append({
            "id": f"answer:{question_id}", "type": "profile", "stage": "basic_info",
            "status": "confirmed", "topic": question["domain"], "value": {
                fields[0].split(".")[-1]: value,
                "height_cm" if question_id == "MR-004" else "weight_kg" if question_id == "MR-005" else fields[0].split(".")[-1]: value,
            }, "source": {"questionId": question_id}, "evidence": {"questionId": question_id},
        })
    if profile_values:
        result.append({
            "id": "answer:profile", "type": "profile", "stage": "basic_info",
            "status": "confirmed", "value": profile_values,
            "source": {"questionIds": [key for key in answers if key.startswith("MR-")]},
            "evidence": {"questionnaire": True},
        })
    return result


def deterministic_matches(rules: dict[str, Any], facts: list[dict[str, Any]], answers: dict[str, Any], skipped_stages: list[str]) -> list[dict[str, Any]]:
    confirmed = confirmed_facts(facts)
    matches = []
    for rule in rules["rules"]:
        trigger = rule["trigger"]
        kind, references = trigger["kind"], []
        if kind == "concern":
            references = [fid for fid, fact in confirmed.items() if fact.get("type") in {"symptom", "health_concern"} and (fact.get("topic") or fact.get("value", {}).get("dimension")) == trigger["dimension"]]
        elif kind == "profile":
            values = {}
            for fact in confirmed.values():
                if fact.get("type") == "profile":
                    values.update(fact.get("value", {}))
            if "height_cm" in values and "weight_kg" in values and values["height_cm"]:
                values["bmi"] = values["weight_kg"] / ((values["height_cm"] / 100) ** 2)
            actual = values.get(trigger["field"])
            if actual is not None and {">=": actual >= trigger["value"], "<=": actual <= trigger["value"], "==": actual == trigger["value"]}.get(trigger["op"], False):
                references = [fid for fid, fact in confirmed.items() if fact.get("type") == "profile"]
        elif kind == "lifestyle":
            for fid, fact in confirmed.items():
                value = fact.get("value", {})
                project = str(value.get("project", ""))
                frequency = str(value.get("frequency", ""))
                duration = str(value.get("duration", ""))
                if trigger["keyword"] not in project:
                    continue
                if "minPerDay" in trigger:
                    import re
                    duration_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:小时|小時|h)", duration, re.IGNORECASE)
                    if ("每日" in frequency or "每天" in frequency) and duration_match and float(duration_match.group(1)) >= trigger["minPerDay"]:
                        references.append(fid)
                    continue
                if not frequency:
                    continue
                count = _weekly_frequency(frequency)
                if count is None:
                    continue
                if "minPerWeek" in trigger and count >= trigger["minPerWeek"]:
                    references.append(fid)
                if "maxPerWeek" in trigger and count <= trigger["maxPerWeek"]:
                    references.append(fid)
        elif kind == "medical":
            references = [fid for fid, fact in confirmed.items() if fact.get("type") == trigger["type"] and fact.get("value") not in (None, "", "none", "无", False, [])]
        elif kind == "stage_skipped" and trigger["stage"] in skipped_stages:
            references = [f"stage:{trigger['stage']}"]
        if references:
            matches.append({"rule_id": rule["id"], "triggerFactIds": sorted(set(references))})
    return matches


def _weekly_frequency(frequency: str) -> float | None:
    import re
    match = re.search(r"每周\s*(\d+(?:\.\d+)?)\s*次", frequency)
    if match:
        return float(match.group(1))
    if "每日" in frequency or "每天" in frequency:
        return 7.0
    match = re.search(r"每月\s*(\d+(?:\.\d+)?)\s*次", frequency)
    return float(match.group(1)) / 4.345 if match else None


def calculate_score(rules: dict[str, Any], matches: list[dict[str, Any]]) -> dict[str, Any]:
    rule_by_id = {rule["id"]: rule for rule in rules["rules"]}
    selected = [rule_by_id[item["rule_id"]] for item in matches if item["rule_id"] in rule_by_id]
    levels = {}
    for rule in selected:
        dimension = rule["dimension"]
        if dimension not in levels or LEVEL_RANK[rule["level"]] > LEVEL_RANK[levels[dimension]]:
            levels[dimension] = rule["level"]
    return {
        "value": max(0, rules["scoreBase"] + sum(rule["score"] for rule in selected)),
        "scaleMax": rules["scoreBase"],
        "status": "scored",
        "matchedRuleIds": [rule["id"] for rule in selected],
        "dimensionLevels": levels,
        "reviewStatus": rules.get("reviewStatus", "unknown"),
    }
