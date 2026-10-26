from __future__ import annotations

import re
from typing import Any

from .questionnaire import QuestionBank


# Stable report dimensions. Missing evidence is not equivalent to low risk.
DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("baseline", "基础营养与身体指标"),
    ("eye", "眼部健康"),
    ("digestion", "肠胃健康"),
    ("energy", "精力与体能"),
    ("hair_nails", "毛发与指甲"),
    ("sleep", "睡眠"),
    ("mood", "情绪与压力"),
    ("bone_joint", "骨骼与关节"),
    ("cardiometabolic", "代谢与心血管"),
    ("female_health", "女性健康"),
    ("male_health", "男性健康"),
    ("immune_aging", "免疫与机能"),
    ("appearance", "皮肤与外观"),
    ("weight_management", "体重管理"),
    ("liver", "肝脏与饮酒习惯"),
    ("safety", "过敏与用药安全"),
)

_DOMAIN_ALIASES = {
    "nutrition": "baseline",
    "activity": "energy",
    "safety": "safety",
    "metabolism": "cardiometabolic",
}
_VALUE_ALIASES = {
    "eye": ("eye", "vision", "dryness", "blurred", "眼"),
    "digestion": ("digestion", "bowel", "stomach", "digestive", "肠胃", "消化"),
    "energy": ("energy", "fatigue", "fitness", "activity", "精力", "疲劳"),
    "hair_nails": ("hair", "nails", "毛发", "指甲"),
    "sleep": ("sleep", "nocturnal", "睡眠", "失眠"),
    "mood": ("mood", "stress", "anxiety", "emotion", "情绪", "压力"),
    "bone_joint": ("bone", "joint", "骨骼", "关节"),
    "cardiometabolic": ("cardiometabolic", "metabolic", "blood_pressure", "glucose", "lipid", "代谢", "血糖", "血压"),
    "female_health": ("female", "menstruation", "reproductive", "women", "女性", "月经"),
    "male_health": ("male", "prostate", "男性"),
    "immune_aging": ("immune", "immunity", "aging", "cognition", "免疫", "抗衰"),
    "appearance": ("appearance", "skin", "wrinkle", "皮肤", "外观"),
    "weight_management": ("weight", "obesity", "体重", "减重"),
    "liver": ("liver", "alcohol", "肝", "饮酒"),
    "baseline": ("baseline", "nutrition", "profile", "allergy", "medication", "基础", "营养", "过敏", "用药"),
    "safety": ("safety", "allergy", "medication", "过敏", "用药"),
}


def _confirmed(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [fact for fact in facts if fact.get("status") == "confirmed"]


def _fact_dimensions(fact: dict[str, Any], bank: QuestionBank | None = None) -> set[str]:
    value = fact.get("value")
    if not isinstance(value, dict):
        value = {"value": value}
    dimensions: set[str] = set()
    topic = fact.get("topic") or fact.get("domain") or value.get("topic") or value.get("domain") or value.get("dimension")
    if isinstance(topic, str):
        topic = _DOMAIN_ALIASES.get(topic, topic)
        if topic in dict(DIMENSIONS):
            dimensions.add(topic)

    source = fact.get("source") or {}
    question_id = source.get("questionId") or fact.get("questionId")
    if bank is not None and question_id:
        try:
            domain = bank.question(question_id)["domain"]
        except KeyError:
            domain = None
        if domain:
            domain = _DOMAIN_ALIASES.get(domain, domain)
            if domain in dict(DIMENSIONS):
                dimensions.add(domain)

    if fact.get("type") == "profile" or any(
        key in value for key in ("age", "heightCm", "height_cm", "weightKg", "weight_kg", "sex", "bmi")
    ):
        dimensions.add("baseline")
    if any(key in value for key in ("sleepHours", "sleep_hours")):
        dimensions.add("sleep")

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
    for dimension, aliases in _VALUE_ALIASES.items():
        if any(
            alias.casefold() in tokens if alias.isascii()
            else alias in chinese_text
            for alias in aliases
        ):
            dimensions.add(dimension)
    if fact.get("type") in {"allergy", "medication"}:
        dimensions.add("safety")
    return dimensions


def assess_risks(
    facts: list[dict[str, Any]],
    bank: QuestionBank | None = None,
    answers: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return deterministic risk findings; never infer from unconfirmed facts."""
    confirmed = _confirmed(facts)
    findings: list[dict[str, Any]] = []

    sleep_facts = []
    for fact in confirmed:
        value = fact.get("value")
        if not isinstance(value, dict):
            continue
        hours = value.get("sleepHours", value.get("sleep_hours"))
        if isinstance(hours, (int, float)) and not isinstance(hours, bool):
            sleep_facts.append((fact, hours))
    fatigue_facts = [
        fact for fact in confirmed
        if isinstance(fact.get("value"), dict) and (
            fact["value"].get("fatigue") is True
            or fact["value"].get("energy") == "low"
            or fact["value"].get("symptom") == "fatigue"
        )
    ]
    for fact, hours in sleep_facts:
        if hours < 7:
            findings.append({
                "id": f"risk-sleep-duration-{fact.get('id', 'confirmed-fact')}",
                "topic": "sleep",
                "level": "high" if hours < 6 and fatigue_facts else "medium",
                "label": "睡眠时长关注",
                "summary": f"已确认记录的平均睡眠约 {hours:g} 小时；建议结合白天状态继续观察。",
                "ruleId": "sleep-hours-lt-6" if hours < 6 else "sleep-hours-lt-7",
                "evidenceFactIds": [fact["id"]] if fact.get("id") else [],
                "sourceReferences": [],
                "disclaimer": "这是健康管理提示，不是疾病诊断。",
            })
    if fatigue_facts:
        findings.append({
            "id": "risk-energy-low", "topic": "energy", "level": "medium",
            "label": "白天精力关注",
            "summary": "已确认信息中出现疲劳或精力偏低描述；建议结合睡眠、活动和情绪记录观察。",
            "ruleId": "fatigue-present",
            "evidenceFactIds": [fact["id"] for fact in fatigue_facts if fact.get("id")],
            "sourceReferences": [],
            "disclaimer": "这是健康管理提示，不是疾病诊断。",
        })

    if bank is not None and answers is not None:
        for signal in bank.triggered_signals(answers):
            level = signal.get("level")
            if level == "low":
                normalized_level = "low"
            elif level == "moderate":
                normalized_level = "medium"
            elif level in {"high", "urgent"}:
                normalized_level = "high"
            else:
                continue
            try:
                question = bank.question(signal["questionId"])
            except KeyError:
                continue
            topic = _DOMAIN_ALIASES.get(question["domain"], question["domain"])
            findings.append({
                "id": f"question-bank:{signal['code']}",
                "topic": topic,
                "level": normalized_level,
                "label": question.get("text", signal["code"]),
                "summary": signal["action"],
                "ruleId": f"question-bank:{signal['code']}",
                "evidenceFactIds": [],
                "sourceReferences": [question.get("sourceReference", signal["code"])],
                "disclaimer": "这是健康管理提示，不是疾病诊断。",
            })
    return findings


def assess_risk_dimensions(
    facts: list[dict[str, Any]],
    bank: QuestionBank | None = None,
    answers: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return the complete report dimension set with evidence coverage."""
    confirmed = _confirmed(facts)
    findings = assess_risks(confirmed, bank, answers)
    by_topic: dict[str, list[dict[str, Any]]] = {topic: [] for topic, _ in DIMENSIONS}
    evidence: dict[str, list[str]] = {topic: [] for topic, _ in DIMENSIONS}
    source_refs: dict[str, list[str]] = {topic: [] for topic, _ in DIMENSIONS}
    for fact in confirmed:
        for topic in _fact_dimensions(fact, bank):
            if topic in evidence and fact.get("id") and fact["id"] not in evidence[topic]:
                evidence[topic].append(fact["id"])
    if bank is not None and answers:
        for question_id in answers:
            try:
                question = bank.question(question_id)
            except KeyError:
                continue
            topic = _DOMAIN_ALIASES.get(question["domain"], question["domain"])
            if topic in evidence:
                reference = question.get("sourceReference")
                if reference and reference not in source_refs[topic]:
                    source_refs[topic].append(reference)
    for finding in findings:
        topic = finding.get("topic")
        if topic in by_topic:
            by_topic[topic].append(finding)

    result = []
    for topic, label in DIMENSIONS:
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
