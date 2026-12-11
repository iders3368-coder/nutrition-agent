"""确定性粒子推荐引擎：规则匹配 + 安全门 + 剂量上限，不调用模型。

输入是当前档案（profile）与维度评分（dimensionScores），输出可直接写入报告
的 ``recommendations`` / ``excludedCandidates``。所有判断均为纯代码，规则来自
``service/data/recommendation-rules.json``，粒子来自 ``service/kb/corpus/particle.json``。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "service" / "data" / "recommendation-rules.json"
PARTICLES_PATH = ROOT / "service" / "kb" / "corpus" / "particle.json"
REFERENCES_PATH = ROOT / "service" / "kb" / "corpus" / "reference.json"

LEVEL_RANK = {"low": 0, "medium": 1, "high": 2}
LEVEL_LABEL = {"low": "低", "medium": "中", "high": "高"}

# 档案里的过敏写法不统一（“牛奶/乳制品/奶”），先归一到粒子库使用的类别。
ALLERGEN_ALIASES = {
    "乳": ("乳", "奶"),
    "蛋类": ("蛋",),
    "鱼": ("鱼",),
    "虾蟹类": ("虾", "蟹", "海鲜", "甲壳"),
    "大豆": ("大豆", "黄豆", "豆类", "豆浆"),
    "酵母": ("酵母",),
    "菊科植物": ("菊科", "花粉", "豚草", "洋蓟", "水飞蓟"),
    "藻类": ("藻",),
}
SEAFOOD_CLASSES = {"鱼", "虾蟹类", "藻类"}


def load_rules(path: Path | str | None = None) -> dict[str, Any]:
    return json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))


def load_particles(path: Path | str | None = None) -> list[dict[str, Any]]:
    payload = json.loads(Path(path or PARTICLES_PATH).read_text(encoding="utf-8"))
    return payload["entries"]


def load_references(path: Path | str | None = None) -> list[dict[str, Any]]:
    try:
        payload = json.loads(Path(path or REFERENCES_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return payload.get("entries", [])


def _cite_reference(reference: dict[str, Any] | None, fallback_id: str) -> dict[str, Any]:
    if not reference:
        return {"id": fallback_id, "title": fallback_id, "synthetic": True}
    return {
        "id": reference.get("id", fallback_id),
        "title": reference.get("title", ""),
        "authors": reference.get("authors", ""),
        "year": reference.get("year"),
        "journal": reference.get("journal", ""),
        "doi": reference.get("doi", ""),
        "synthetic": bool(reference.get("synthetic")),
        "reviewStatus": reference.get("reviewStatus", ""),
    }


def _benefit(particle: dict[str, Any], need_key: str | None,
             references: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """取该粒子对当前诉求维度的作用说明与文献；无匹配维度时退回第一条。"""
    items = particle.get("benefits") or []
    if not items:
        return None
    chosen = next((item for item in items if item.get("dimension") == need_key), items[0])
    return {
        "dimension": chosen.get("dimension"),
        "mechanism": chosen.get("mechanism", ""),
        "references": [_cite_reference(references.get(rid), rid)
                       for rid in chosen.get("referenceIds") or []],
    }


def _as_texts(value: Any) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple, set)) else [value]
    texts: list[str] = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        texts.extend(part.strip() for part in re.split(r"[、，,;；/\s]+", text) if part.strip())
    return texts


def _contains_any(values: list[str], needles: list[str]) -> str | None:
    for value in values:
        for needle in needles:
            if needle and needle in value:
                return needle
    return None


def _user_allergen_classes(profile: dict[str, Any]) -> dict[str, str]:
    """返回 {类别: 用户原文}，便于在排除原因里展示具体过敏原。"""
    found: dict[str, str] = {}
    for text in _as_texts(profile.get("food_allergies")):
        if "海鲜" in text:
            for cls in SEAFOOD_CLASSES:
                found.setdefault(cls, text)
        for cls, aliases in ALLERGEN_ALIASES.items():
            if any(alias in text for alias in aliases):
                found.setdefault(cls, text)
    return found


def _particle_allergen_classes(particle: dict[str, Any]) -> set[str]:
    classes: set[str] = set()
    for label in particle.get("allergens") or []:
        base = re.split(r"[（(]", str(label))[0].strip()
        if base in ALLERGEN_ALIASES:
            classes.add(base)
            continue
        for cls, aliases in ALLERGEN_ALIASES.items():
            if any(alias in base for alias in aliases):
                classes.add(cls)
    return classes


def _gate_triggered(profile: dict[str, Any], gate: dict[str, Any]) -> str | None:
    field = gate.get("field")
    op = gate.get("op")
    if op == "allergenMatch":
        return "有过敏记录" if _user_allergen_classes(profile) else None
    values = _as_texts(profile.get(field))
    if not values:
        return None
    if op == "in":
        hit = next((value for value in values if value in gate.get("values", [])), None)
        return hit
    if op == "containsAny":
        return _contains_any(values, list(gate.get("values", [])))
    return None


def _gate_reason_code(gate: dict[str, Any]) -> str:
    if gate.get("op") == "allergenMatch" or gate.get("field") == "food_allergies":
        return "allergen"
    if gate.get("field") == "current_medications":
        return "drug_interaction"
    return "contraindication"


def _run_gates(
    profile: dict[str, Any],
    particles: list[dict[str, Any]],
    gates: list[dict[str, Any]],
) -> dict[str, Any]:
    excluded: dict[str, list[str]] = {}
    timing_notes: dict[str, list[str]] = {}
    messages: list[str] = []
    stop_all = False
    require_review = False
    user_allergens = _user_allergen_classes(profile)
    for gate in gates:
        trigger = _gate_triggered(profile, gate)
        if not trigger:
            continue
        action = gate.get("action")
        if action == "stopAll":
            stop_all = True
            messages.append(gate.get("message", ""))
            continue
        if action == "requireReview":
            require_review = True
            messages.append(gate.get("message", ""))
            continue
        if action == "excludeRiskTags":
            tags = set(gate.get("riskTags") or [])
            code = _gate_reason_code(gate)
            for particle in particles:
                if tags & set(particle.get("riskTags") or []):
                    excluded.setdefault(particle["particleId"], []).append(f"{code}:{trigger}")
            continue
        if action == "excludeAllergens":
            for particle in particles:
                hit = _particle_allergen_classes(particle) & set(user_allergens)
                if hit:
                    label = "、".join(user_allergens[cls] for cls in sorted(hit))
                    excluded.setdefault(particle["particleId"], []).append(f"allergen:{label}")
            continue
        if action == "addTimingNote":
            tags = set(gate.get("riskTags") or [])
            for particle in particles:
                if tags & set(particle.get("riskTags") or []):
                    timing_notes.setdefault(particle["particleId"], []).append(gate.get("message", ""))
    return {
        "excluded": excluded,
        "timingNotes": timing_notes,
        "messages": [message for message in messages if message],
        "stopAll": stop_all,
        "requireReview": require_review,
    }


def _level_index(dimension_scores: list[dict[str, Any]] | None) -> dict[str, str]:
    levels: dict[str, str] = {}
    for row in dimension_scores or []:
        if row.get("status") != "scored":
            continue
        level = row.get("level")
        if level not in LEVEL_RANK:
            continue
        dimension_id = row.get("dimensionId")
        if not dimension_id:
            continue
        if LEVEL_RANK[level] > LEVEL_RANK.get(levels.get(dimension_id), -1):
            levels[dimension_id] = level
    return levels


def _rule_level(rule: dict[str, Any], rules: dict[str, Any], levels: dict[str, str],
                profile: dict[str, Any]) -> str | None:
    mapping = (rules.get("dimensionMap") or {}).get(rule.get("needKey")) or {}
    scored = [levels[item] for item in mapping.get("dimensionIds") or [] if item in levels]
    minimum = rule.get("minLevel", "medium")
    if scored:
        level = max(scored, key=lambda item: LEVEL_RANK[item])
        return level if LEVEL_RANK[level] >= LEVEL_RANK.get(minimum, 1) else None
    for key in mapping.get("fallbackNeedKeys") or []:
        if profile.get(f"need_{key}") == "yes":
            return minimum
    return None


def _overlap_members(particle_id: str, rules: dict[str, Any]) -> list[str]:
    for group in rules.get("overlapGroups") or []:
        if particle_id in group.get("members", []):
            return list(group["members"])
    return []


def _conflicts(particle_id: str, chosen: set[str], rules: dict[str, Any]) -> str | None:
    for item in rules.get("conflictPairs") or []:
        pair = list(item.get("pair") or [])
        if particle_id in pair:
            other = next((member for member in pair if member != particle_id), None)
            if other in chosen:
                return other
    return None


def _timing_notes(particle_id: str, chosen: set[str], rules: dict[str, Any]) -> list[str]:
    notes = []
    for item in rules.get("timingRules") or []:
        members = set(item.get("members") or [])
        if particle_id in members and (members - {particle_id}) & chosen:
            notes.append(item.get("note", ""))
    return [note for note in notes if note]


def _empty(status: str, note: str, rules: dict[str, Any], excluded: list[dict[str, Any]],
           messages: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "recommendations": [],
        "excludedCandidates": excluded,
        "totalDailyUnits": 0,
        "messages": messages or [],
        "note": note,
        "disclaimer": (rules.get("outputRules") or {}).get("disclaimer", ""),
        "ruleVersion": rules.get("version"),
        "reviewStatus": rules.get("reviewStatus"),
    }


def recommend_particles(
    profile: dict[str, Any] | None,
    dimension_scores: list[dict[str, Any]] | None,
    *,
    rules: dict[str, Any] | None = None,
    particles: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按档案与维度分数生成安全门后的粒子方案。

    返回的 ``recommendations`` 每项含 particleId / dailyUnits / name / reason 等字段，
    可直接进入报告；``excludedCandidates`` 用前端既有的 exclusionReasons code。
    """
    profile = profile or {}
    rules = rules or load_rules()
    particles = particles if particles is not None else load_particles()
    references = references if references is not None else load_references()
    reference_index = {item.get("id"): item for item in references if item.get("id")}
    by_id = {item["particleId"]: item for item in particles}
    output_rules = rules.get("outputRules") or {}
    limits = rules.get("limits") or {}
    max_particles = int(limits.get("maxParticlesPerPlan", 4))
    max_units = int(limits.get("maxDailyUnits", 8))

    gate_state = _run_gates(profile, particles, rules.get("safetyGates") or [])
    excluded = {pid: list(reasons) for pid, reasons in gate_state["excluded"].items()}

    def excluded_rows() -> list[dict[str, Any]]:
        rows = []
        for pid, reasons in excluded.items():
            rows.append({
                "particleId": pid,
                "name": (by_id.get(pid) or {}).get("title", pid),
                "reason": reasons[0] if reasons else None,
                "exclusionReasons": list(dict.fromkeys(reasons)),
            })
        return rows

    if gate_state["stopAll"]:
        return _empty("blocked", output_rules.get("stopAllMessage", ""), rules, excluded_rows(),
                      gate_state["messages"])
    if gate_state["requireReview"]:
        return _empty("needs_review",
                      "根据当前健康状况，粒子方案需医生确认后再提供。", rules, excluded_rows(),
                      gate_state["messages"])

    levels = _level_index(dimension_scores)
    selected: list[dict[str, Any]] = []
    chosen: set[str] = set()
    total_units = 0

    for rule in sorted(rules.get("rules") or [], key=lambda item: (item.get("priority", 9), item["id"])):
        level = _rule_level(rule, rules, levels, profile)
        if level is None:
            continue
        for pid in rule.get("candidates") or []:
            particle = by_id.get(pid)
            if particle is None:
                excluded.setdefault(pid, []).append("unknown_particle_id")
                continue
            if pid in chosen or pid in excluded:
                continue
            overlap = set(_overlap_members(pid, rules))
            if overlap & chosen:
                excluded.setdefault(pid, []).append("combination_conflict:与本方案已有粒子重复")
                continue
            conflict = _conflicts(pid, chosen, rules)
            if conflict:
                excluded.setdefault(pid, []).append(f"combination_conflict:{conflict}")
                continue
            units = int(particle.get("dailyUnits") or 1)
            if total_units + units > max_units:
                excluded.setdefault(pid, []).append(f"exceeds_total_daily_limit_8:{total_units + units}/{max_units}")
                continue
            if len(selected) >= max_particles:
                excluded.setdefault(pid, []).append("exceeds_particle_max_daily_units:方案粒子数已达上限")
                continue
            timing = list(gate_state["timingNotes"].get(pid, [])) + _timing_notes(pid, chosen, rules)
            usage = particle.get("serving") or ""
            if timing:
                usage = f"{usage} · {'；'.join(dict.fromkeys(timing))}"
            selected.append({
                "particleId": pid,
                "name": particle.get("title", pid),
                "dailyUnits": units,
                "dimensions": list(particle.get("dimensions") or []),
                "badges": [label for status, label in (("test_only_unreviewed", "测试稿"),)
                           if particle.get("reviewStatus") == status],
                "usageTiming": usage,
                "reason": f"{rule.get('reason', '')}（{LEVEL_LABEL.get(level, level)}关注）",
                "benefit": _benefit(particle, rule.get("needKey"), reference_index),
                "ruleId": rule.get("id"),
                "matchedLevel": level,
                "cautions": [item.get("note") for item in particle.get("cautions") or [] if item.get("note")],
                "reviewStatus": particle.get("reviewStatus"),
                "sourceReferences": [{"sourceId": particle.get("id"), "title": particle.get("title")}],
            })
            chosen.add(pid)
            total_units += units
            break  # 每条规则只落一个候选，避免同维度堆叠

    if not selected:
        return _empty("empty", output_rules.get("emptyResultMessage", ""), rules, excluded_rows(),
                      gate_state["messages"])

    note = ""
    if gate_state["messages"]:
        note = "；".join(gate_state["messages"])
    return {
        "status": "ok",
        "recommendations": selected,
        "excludedCandidates": excluded_rows(),
        "totalDailyUnits": total_units,
        "messages": gate_state["messages"],
        "note": note,
        "disclaimer": output_rules.get("disclaimer", ""),
        "ruleVersion": rules.get("version"),
        "reviewStatus": rules.get("reviewStatus"),
    }