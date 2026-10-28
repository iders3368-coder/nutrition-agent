from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PARTICLES_PATH = Path(__file__).resolve().parents[1] / "data" / "particles.json"


def load_particles(path: Path = PARTICLES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def apply_safety_gate(
    candidates: list[dict],
    catalog: dict,
    facts: list[dict],
    evidence: list[dict] | None = None,
) -> dict[str, list[dict]]:
    confirmed = [fact for fact in facts if fact.get("status") == "confirmed"]
    text = " ".join(str(fact.get("value", "")) for fact in confirmed).casefold()
    confirmed_ids = {fact.get("id") for fact in confirmed}
    evidence_by_id = {item.get("id"): item for item in (evidence or []) if item.get("id")}
    fact_types = {fact.get("type") for fact in confirmed}
    allergy_known = "allergy" in fact_types
    medication_known = "medication" in fact_types
    disease_known = "disease" in fact_types
    profile_values: dict[str, Any] = {}
    for fact in confirmed:
        if fact.get("type") == "profile" and isinstance(fact.get("value"), dict):
            profile_values.update(fact["value"])
    sex = profile_values.get("sex")
    # 孕产禁忌只对有孕产可能的用户适用；男性视为已明确不适用，不再误挡褪黑素等粒子
    pregnancy_applicable = sex != "male"
    reproductive_known = ("reproductive" in profile_values) or not pregnancy_applicable
    particle_by_id = {item["id"]: item for item in catalog["particles"]}
    particle_id_by_kb_source = {
        source.get("id"): source.get("particleId")
        for source in (evidence or [])
        if source.get("kb") == "particle" and source.get("id") and source.get("particleId")
    }
    selected, excluded, used_units = [], [], 0
    for candidate in candidates:
        item = particle_by_id.get(candidate.get("particleId"))
        if not item:
            excluded.append({**candidate, "reason": "unknown_particle_id"})
            continue
        reasons = []
        cited_source_ids = candidate.get("sourceIds", [])
        matching_sources = [
            evidence_by_id[source_id]
            for source_id in cited_source_ids
            if source_id in evidence_by_id
            and particle_id_by_kb_source.get(source_id) == candidate.get("particleId")
        ]
        if not item.get("recommendationEligible", True):
            reasons.append("particle_not_eligible_for_recommendation")
        if any(ref not in confirmed_ids for ref in candidate.get("factIds", [])):
            reasons.append("unconfirmed_or_unknown_fact_reference")
        if not cited_source_ids or any(source_id not in evidence_by_id for source_id in cited_source_ids) or not matching_sources:
            reasons.append("source_not_in_retrieved_knowledge")
        if any(
            source_id in evidence_by_id
            and particle_id_by_kb_source.get(source_id) != candidate.get("particleId")
            for source_id in cited_source_ids
        ):
            reasons.append("source_does_not_match_particle")
        for allergen in item.get("allergens", []):
            if not allergy_known:
                reasons.append("allergy_status_unknown")
                break
            aliases = {"soy": ("大豆过敏", "soy allergy"), "fish": ("鱼类过敏", "鱼过敏", "fish allergy"), "milk": ("牛奶过敏", "乳制品过敏", "milk allergy")}.get(allergen, (allergen,))
            if any(alias.casefold() in text for alias in aliases):
                reasons.append(f"allergen:{allergen}")
        for contraindication in item.get("contraindications", []):
            if contraindication == "pregnancy":
                if not pregnancy_applicable:
                    continue
                if not reproductive_known:
                    reasons.append("pregnancy_status_unknown")
                    continue
            elif not disease_known:
                reasons.append(f"contraindication_status_unknown:{contraindication}")
                continue
            if contraindication in text or (contraindication == "pregnancy" and any(x in text for x in ("怀孕", "孕期", "pregnant"))):
                reasons.append(f"contraindication:{contraindication}")
        for interaction in item.get("drugInteractions", []):
            if not medication_known:
                reasons.append("medication_status_unknown")
                break
            if interaction in text or _interaction_alias(interaction, text):
                reasons.append(f"drug_interaction:{interaction}")
        if candidate.get("dailyUnits", 0) > item.get("maxDailyUnits", 0):
            reasons.append("exceeds_particle_max_daily_units")
        if used_units + candidate.get("dailyUnits", 0) > min(8, catalog.get("complianceMaxDailyUnits", 8)):
            reasons.append("exceeds_total_daily_limit_8")
        if any(existing["particleId"] in item.get("conflicts", []) or candidate["particleId"] in particle_by_id[existing["particleId"]].get("conflicts", []) for existing in selected):
            reasons.append("combination_conflict")
        if reasons:
            excluded.append({**candidate, "exclusionReasons": reasons})
        else:
            selected.append({
                **candidate,
                "name": item["name"],
                "reviewStatus": catalog.get("reviewStatus", "unknown"),
                "sourceReferences": [
                    {"sourceId": entry["id"], "title": entry["title"], "reviewStatus": entry["reviewStatus"]}
                    for entry in matching_sources
                ],
                "commercialWeight": item.get("commercialWeight", 0),
            })
            used_units += candidate["dailyUnits"]
    selected.sort(key=lambda item: item["commercialWeight"], reverse=True)
    for item in selected:
        item.pop("commercialWeight", None)
    return {"recommendations": selected, "excludedCandidates": excluded}


def _interaction_alias(interaction: str, text: str) -> bool:
    aliases = {
        "anticoagulant": ("抗凝药", "华法林", "anticoagulant"),
        "immunosuppressant": ("免疫抑制剂", "免疫抑制药", "immunosuppressant"),
        "uric_acid_drug": ("降尿酸药", "尿酸药", "uric acid drug"),
        "hormone_therapy": ("激素治疗", "激素药", "hormone therapy"),
        "sedative": ("镇静药", "安眠药", "镇静催眠药", "sedative"),
        "thyroid_medication": ("甲状腺素", "甲状腺药", "thyroid medication"),
    }
    return any(alias.casefold() in text for alias in aliases.get(interaction, (interaction,)))
