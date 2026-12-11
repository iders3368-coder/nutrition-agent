"""V3 报告的逐题解读、生活建议与综合关注分。

纯代码实现：文案与折算标准来自 ``service/data/v3-report-copy.json``，
知识依据标题从 ``service/kb/corpus/nutrition.json`` 读取。不调用模型。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
COPY_PATH = ROOT / "service" / "data" / "v3-report-copy.json"
NUTRITION_PATH = ROOT / "service" / "kb" / "corpus" / "nutrition.json"

LEVELS = ("low", "medium", "high")
LEVEL_RANK = {"low": 0, "medium": 1, "high": 2}

# 只有“关注度”语义的题参与维度打标；#19/#22 表示活动量，#30/#31 等不计分题不参与。
RISK_SCORED_QUESTIONS = {10, 12, 13, 15, 16, 17, 18, 20, 32, 33, 34, 35, 36}


def _read(path: Path | str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_copy(path: Path | str | None = None) -> dict[str, Any]:
    return _read(path or COPY_PATH)


def _knowledge_titles(path: Path | str | None = None) -> dict[str, str]:
    try:
        payload = _read(path or NUTRITION_PATH)
    except (OSError, ValueError):
        return {}
    return {item["id"]: item.get("title", "") for item in payload.get("entries", [])}


def _cite(ids: list[str], titles: dict[str, str]) -> list[dict[str, str]]:
    return [{"sourceId": item, "title": titles.get(item, item)} for item in ids if item]


def _build(section: dict[str, Any], level: str, titles: dict[str, str],
           dimension: str | None = None) -> dict[str, Any]:
    detail = (section.get("levels") or {}).get(level) or {}
    return {
        "level": level,
        "label": section.get("label", ""),
        "dimension": dimension or section.get("dimension"),
        "reading": detail.get("reading", ""),
        "advice": list(detail.get("advice") or []),
        "knowledge": _cite(section.get("knowledge") or [], titles),
    }


def enrich_questionnaire_results(results: list[dict[str, Any]] | None,
                                 copy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """给每条问卷结果挂 ``interpretation``（解读、建议、知识依据）。

    #12 头发与指甲在同一题内分两个维度，按 ``parts`` 分别挂到各自子结果上。
    """
    copy = copy or load_copy()
    questions = copy.get("questions") or {}
    titles = _knowledge_titles()
    for result in results or []:
        section = questions.get(str(result.get("questionNumber")))
        if not section:
            continue
        if section.get("parts"):
            dimensions = result.get("dimensions") or {}
            for key, part in section["parts"].items():
                child = dimensions.get(key)
                if isinstance(child, dict) and child.get("status") == "scored" and child.get("level") in LEVELS:
                    child["interpretation"] = _build(part, child["level"], titles, section.get("dimension"))
            continue
        if result.get("status") != "scored" or result.get("level") not in LEVELS:
            continue
        result["interpretation"] = _build(section, result["level"], titles)
    return results or []


def build_dimension_status(bank: Any, session: dict[str, Any],
                           results: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """按 #8 勾选的诉求，输出人体维度图要打标的等级。

    只要用户勾选了诉求就返回一行：有量表分数的标 ``scored``，没有量表题的
    （皮肤、抗衰、体重、饮食等）标 ``need_only``，图上显示为“已记录诉求”，
    不把“没有分数”伪装成低关注。
    """
    labels = {item["key"]: item["label"] for item in (bank.data.get("needs") or [])}
    profile = session.get("profile") or {}
    selected = [key for key in labels if profile.get(f"need_{key}") == "yes"]
    questions = {item["sourceNumber"]: item for item in bank.questions}
    levels: dict[str, str] = {}
    for result in results or []:
        number = result.get("questionNumber")
        if number not in RISK_SCORED_QUESTIONS or result.get("status") != "scored":
            continue
        key = (questions.get(number) or {}).get("needKey")
        if not key:
            continue
        dimensions = result.get("dimensions") or {}
        values = ([child.get("level") for child in dimensions.values()
                   if child.get("status") == "scored"] if dimensions else [result.get("level")])
        values = [value for value in values if value in LEVEL_RANK]
        if not values:
            continue
        best = max(values, key=lambda item: LEVEL_RANK[item])
        if LEVEL_RANK[best] > LEVEL_RANK.get(levels.get(key), -1):
            levels[key] = best
    rows = []
    for key in selected:
        if key in levels:
            rows.append({"key": key, "label": labels[key], "level": levels[key], "status": "scored"})
        else:
            rows.append({"key": key, "label": labels[key], "level": None, "status": "need_only"})
    return rows


# ---------------------------------------------------------------- 最终报告
#
# 最终报告全部由确定性代码生成：用户回答来自档案快照，营养解读引用
# service/kb/corpus/nutrition.json 的条目原文，建议来自已审核的逐题文案。
# 不调用模型，也不在这里臆造分数。

NEED_KB_DIMENSIONS = {
    "eyes": ["eye"],
    "skin": ["appearance"],
    "hair_nails": ["hair_nails"],
    "stress": ["mood"],
    "sleep": ["sleep", "mood"],
    "energy": ["energy"],
    "immunity": ["immune_aging"],
    "muscle": ["energy"],
    "joints": ["bone_joint"],
    "memory": ["energy", "mood"],
    "pms": ["female_health"],
    "menopause": ["female_health"],
    "tobacco_alcohol": ["liver", "cardiometabolic"],
    "activity": ["energy", "weight_management"],
    "nutrition": ["baseline", "weight_management"],
    "weight": ["weight_management"],
    "aging": ["appearance"],
}

NEED_REPORT_QUESTIONS = {
    "weight": [9, 30, 31],
    "energy": [32],
    "immunity": [33],
    "eyes": [10],
    "skin": [11],
    "hair_nails": [12],
    "muscle": [34],
    "joints": [35],
    "stress": [13],
    "sleep": [20],
    "pms": [15],
    "menopause": [16],
    "tobacco_alcohol": [17, 18],
    "activity": [19, 22],
    "nutrition": [23, 24, 25, 26],
    "aging": [],
    "memory": [36],
}

QUESTION_REPORT_LABELS = {
    9: "身高体重", 10: "眼部不适表现", 11: "皮肤变化", 12: "头发与指甲变化",
    13: "压力感受", 14: "月经状态", 15: "经前症状", 16: "围绝经期症状",
    17: "饮酒情况", 18: "吸烟情况", 19: "运动量", 20: "睡眠困扰",
    22: "运动类型与频率", 23: "昨日饮食", 24: "食物摄入频率", 25: "饮食习惯",
    26: "最常喝的饮品", 30: "体型示意", 31: "体重目标", 32: "疲劳表现",
    33: "免疫相关表现", 34: "运动后恢复", 35: "关节疼痛与活动困难", 36: "脑力与记忆",
}

LEVEL_TEXT = {"high": "高关注", "medium": "中关注", "low": "低关注"}


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _fmt(value: Any) -> str:
    number = _num(value)
    if number is None:
        return ""
    return f"{number:g}"


def _clip(text: str, limit: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _kb_entries(path: Path | str | None = None) -> list[dict[str, Any]]:
    try:
        payload = _read(path or NUTRITION_PATH)
    except (OSError, ValueError):
        return []
    return payload.get("entries") or []


def _knowledge_for(key: str, entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    dimensions = set(NEED_KB_DIMENSIONS.get(key) or [])
    if not dimensions:
        return []
    matched = [item for item in entries if dimensions & set(item.get("dimensions") or [])]
    matched.sort(key=lambda item: (
        0 if set(item.get("dimensions") or []) <= dimensions else 1,
        item.get("id", ""),
    ))
    return [{"id": item.get("id", ""), "title": item.get("title", ""), "text": item.get("text", "")}
            for item in matched[:3]]


def _interpretation_for(key: str, results: list[dict[str, Any]] | None,
                        bank: Any) -> tuple[list[str], list[str]]:
    numbers = {item["sourceNumber"] for item in bank.questions if item.get("needKey") == key}
    collected: list[dict[str, Any]] = []
    for result in results or []:
        if result.get("questionNumber") not in numbers:
            continue
        dimensions = result.get("dimensions") or {}
        if dimensions:
            for child in dimensions.values():
                if child.get("status") == "scored" and child.get("interpretation"):
                    collected.append(child["interpretation"])
        elif result.get("status") == "scored" and result.get("interpretation"):
            collected.append(result["interpretation"])
    readings: list[str] = []
    advice: list[str] = []
    for item in collected:
        reading = str(item.get("reading") or "").strip()
        if reading:
            label = str(item.get("label") or "").strip()
            readings.append(f"{label}：{reading}" if len(collected) > 1 and label else reading)
        for line in item.get("advice") or []:
            if line not in advice:
                advice.append(line)
    return readings, advice[:4]


def _sections(bank: Any, snapshot: dict[str, Any], results: list[dict[str, Any]] | None,
              dimension_status: list[dict[str, Any]] | None,
              entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    questions = {item["sourceNumber"]: item for item in bank.questions}
    rows = {row.get("questionId"): row for row in (snapshot or {}).get("rows") or []}
    sections = []
    for dimension in dimension_status or []:
        key = dimension["key"]
        answers = []
        for number in NEED_REPORT_QUESTIONS.get(key, []):
            question = questions.get(number) or {}
            row = rows.get(question.get("id"))
            if not row or row.get("status") not in ("filled", "partial"):
                continue
            text = str(row.get("displayValue") or "").strip()
            if not text:
                continue
            answers.append({
                "label": QUESTION_REPORT_LABELS.get(number, row.get("label") or f"第 {number} 题"),
                "text": text,
            })
        readings, advice = _interpretation_for(key, results, bank)
        scored = dimension.get("status") == "scored" and dimension.get("level") in LEVEL_TEXT
        section = {
            "key": key,
            "label": dimension.get("label", key),
            "status": dimension.get("status"),
            "level": dimension.get("level") if scored else None,
            "levelLabel": LEVEL_TEXT.get(dimension.get("level"), "") if scored else "已记录诉求",
            "answers": answers,
            "reading": "\n".join(readings),
            "advice": advice,
            "knowledge": _knowledge_for(key, entries),
        }
        if not scored:
            section["note"] = "本次没有完成这个维度的量表评估，因此不做程度评分；以下是与这个方向相关的营养知识，供参考。"
        sections.append(section)
    return sections


def _basic_line(profile: dict[str, Any]) -> str:
    sex = {"male": "男", "female": "女"}.get(profile.get("sex"), "")
    age = _fmt(profile.get("age"))
    parts = [f"{sex}{age} 岁" if sex and age else (sex or (f"{age} 岁" if age else ""))]
    height, weight = _num(profile.get("height_cm")), _num(profile.get("weight_kg"))
    if height and weight:
        bmi = weight / (height / 100) ** 2
        band = "偏低" if bmi < 18.5 else "正常范围" if bmi < 24 else "超重" if bmi < 28 else "肥胖"
        parts.append(f"身高 {height:g} 厘米、体重 {weight:g} 公斤，BMI {bmi:.1f}（{band}）")
    goal = str(profile.get("v3_q31") or "").strip()
    if goal:
        parts.append(f"体重目标：{goal}")
    return "；".join(item for item in parts if item)


def _activity_lines(profile: dict[str, Any]) -> list[str]:
    lines = []
    high_days, high_minutes = _num(profile.get("v3_q19_highIntensityDays")), _num(profile.get("v3_q19_highIntensityMinutes"))
    moderate_days, moderate_minutes = _num(profile.get("v3_q19_moderateIntensityDays")), _num(profile.get("v3_q19_moderateIntensityMinutes"))
    sitting = _num(profile.get("v3_q19_sittingHours"))
    if None not in (high_days, high_minutes, moderate_days, moderate_minutes):
        volume = high_days * high_minutes * 8 + moderate_days * moderate_minutes * 4
        line = (f"每周高强度 {high_days:g} 天 × {high_minutes:g} 分钟、"
                f"中等强度 {moderate_days:g} 天 × {moderate_minutes:g} 分钟")
        if sitting is not None:
            line += f"，每天久坐 {sitting:g} 小时"
        line += f"；估算活动量约 {volume:.0f} MET-min/周"
        if volume < 600:
            line += "，低于 600，属于活动不足"
        lines.append(line)
    types = profile.get("v3_q22_types") or []
    types = types if isinstance(types, list) else [types]
    types = [str(item) for item in types if str(item or "").strip()]
    if types:
        line = "运动类型：" + "、".join(types)
        frequency = str(profile.get("v3_q22_frequency") or "").strip()
        if frequency:
            line += f"；有规律活动时每周 {frequency}"
        lines.append(line)
    return lines


def _summary(bank: Any, snapshot: dict[str, Any], profile: dict[str, Any],
             sections: list[dict[str, Any]]) -> list[str]:
    rows = {row.get("questionId"): row for row in (snapshot or {}).get("rows") or []}
    questions = {item["sourceNumber"]: item for item in bank.questions}
    items: list[str] = []
    basic = _basic_line(profile)
    if basic:
        items.append(basic)
    sleep_row = rows.get((questions.get(20) or {}).get("id"))
    if sleep_row and sleep_row.get("status") in ("filled", "partial"):
        items.append("睡眠：" + _clip(sleep_row.get("displayValue") or "", 60))
    items.extend(_activity_lines(profile))
    diet_row = rows.get((questions.get(23) or {}).get("id"))
    drink_row = rows.get((questions.get(26) or {}).get("id"))
    diet_parts = []
    if drink_row and drink_row.get("status") in ("filled", "partial"):
        diet_parts.append("最常喝的饮品：" + _clip(drink_row.get("displayValue") or "", 30))
    if diet_row and diet_row.get("status") in ("filled", "partial"):
        diet_parts.append("昨日饮食：" + _clip(diet_row.get("displayValue") or "", 60))
    if diet_parts:
        items.append("；".join(diet_parts))
    if sections:
        scored = [item for item in sections if item["status"] == "scored"]
        recorded = [item for item in sections if item["status"] != "scored"]
        line = f"本次共记录 {len(sections)} 项健康诉求，其中 {len(scored)} 项完成量表评估"
        if recorded:
            line += "，" + "、".join(item["label"] for item in recorded) + " 只记录了诉求、未评分"
        items.append(line + "。")
    return items


def _headline(sections: list[dict[str, Any]]) -> str:
    if not sections:
        return "本次没有勾选具体的健康诉求，报告只汇总基础信息与饮食记录。"
    high = [item["label"] for item in sections if item["status"] == "scored" and item["level"] == "high"]
    medium = [item["label"] for item in sections if item["status"] == "scored" and item["level"] == "medium"]
    parts = []
    if high:
        parts.append("、".join(high) + "的关注度偏高")
    if medium:
        parts.append("、".join(medium) + ("处于中等关注" if high else "的关注度中等"))
    if parts:
        head = "本次评估中，" + "；".join(parts) + "。"
        head += "建议先按下面各维度的饮食与作息建议调整，再参考营养方案中的补充建议。" if high else "可以从下面各维度的饮食与作息建议开始调整。"
    else:
        head = "本次已评估的维度关注度都较低，保持现有的饮食与作息习惯即可。"
    if any(item["status"] == "scored" for item in sections):
        return head
    return "本次主要记录了你关注的健康方向，这些维度没有对应的量表题，因此不做程度评分。"


def _diet_section(bank: Any, snapshot: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    questions = {item["sourceNumber"]: item for item in bank.questions}
    rows = {row.get("questionId"): row for row in (snapshot or {}).get("rows") or []}
    answers = []
    for number in (23, 24, 25, 26):
        row = rows.get((questions.get(number) or {}).get("id"))
        if not row or row.get("status") not in ("filled", "partial"):
            continue
        text = str(row.get("displayValue") or "").strip()
        if text:
            answers.append({"label": QUESTION_REPORT_LABELS.get(number, f"第 {number} 题"), "text": text})
    if not answers:
        return None
    return {"answers": answers, "knowledge": _knowledge_for("nutrition", entries)}


def build_final_report(bank: Any, session: dict[str, Any], snapshot: dict[str, Any],
                       results: list[dict[str, Any]] | None,
                       dimension_status: list[dict[str, Any]] | None) -> dict[str, Any]:
    """把“诉求 + 回答 + 知识库”组织成一份可读的最终报告。"""
    copy = load_copy()
    entries = _kb_entries()
    profile = session.get("profile") or {}
    sections = _sections(bank, snapshot, results, dimension_status, entries)
    return {
        "headline": _headline(sections),
        "summary": _summary(bank, snapshot, profile, sections),
        "sections": sections,
        "diet": _diet_section(bank, snapshot, entries),
        "disclaimer": copy.get("reportDisclaimer", ""),
        "reviewStatus": copy.get("reviewStatus", ""),
        "knowledgeStatus": "test_only_unreviewed",
    }


def composite_score(results: list[dict[str, Any]] | None,
                    copy: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """按等级折算综合关注分；没有可计分题时返回 None，由调用方保留未计分说明。"""
    copy = copy or load_copy()
    config = copy.get("composite") or {}
    points = config.get("levelPoints") or {}
    excluded = set(config.get("excludeQuestions") or [])
    weights = config.get("weights") or {}
    total = 0.0
    weight_sum = 0.0
    used = 0
    skipped = 0
    for result in results or []:
        number = result.get("questionNumber")
        if number in excluded or result.get("status") != "scored":
            skipped += 1
            continue
        dimensions = result.get("dimensions") or {}
        if dimensions:
            levels = [child.get("level") for child in dimensions.values()
                      if child.get("status") == "scored" and child.get("level") in points]
        elif result.get("level") in points:
            levels = [result["level"]]
        else:
            levels = []
        if not levels:
            skipped += 1
            continue
        weight = float(weights.get(str(number), 1))
        for level in levels:
            total += float(points[level]) * weight
            weight_sum += weight
        used += 1
    if not weight_sum:
        return None
    value = int(round(total / weight_sum))
    band = next((item for item in config.get("bands") or [] if value >= item.get("min", 0)),
                {"label": "", "level": ""})
    reason = (config.get("reasonTemplate") or "").format(used=used, skipped=skipped).strip()
    disclaimer = (config.get("disclaimer") or "").strip()
    return {
        "value": value,
        "scaleMax": 100,
        "levelLabel": band.get("label", ""),
        "status": "scored",
        "reason": " ".join(part for part in (reason, disclaimer) if part),
        "matchedRuleIds": [config.get("ruleId", "composite_v1")],
        "reviewStatus": copy.get("reviewStatus", ""),
    }