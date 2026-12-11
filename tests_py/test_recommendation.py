from service.engines.recommendation import load_particles, load_rules, recommend_particles

RULES = load_rules()
PARTICLES = load_particles()


def scores(**levels):
    return [{"dimensionId": key, "status": "scored", "level": level} for key, level in levels.items()]


def ids(result):
    return [item["particleId"] for item in result["recommendations"]]


def test_medium_eye_score_recommends_lutein_first():
    result = recommend_particles({}, scores(**{"FQ-010": "high"}), rules=RULES, particles=PARTICLES)
    assert result["status"] == "ok"
    assert ids(result)[0] == "P-010"
    assert result["totalDailyUnits"] <= 8
    assert all(item["ruleId"] and item["reason"] for item in result["recommendations"])


def test_recommendation_explains_mechanism_and_cites_reference():
    result = recommend_particles({}, scores(**{"FQ-010": "high"}), rules=RULES, particles=PARTICLES)
    benefit = result["recommendations"][0]["benefit"]
    assert benefit["dimension"] == "eyes"
    assert "黄斑色素" in benefit["mechanism"]
    reference = benefit["references"][0]
    assert reference["id"] == "REF-010"
    assert reference["synthetic"] is True
    assert reference["title"]


def test_low_level_and_unscored_dimension_do_not_recommend():
    assert recommend_particles({}, scores(**{"FQ-010": "low"}), rules=RULES, particles=PARTICLES)["status"] == "empty"
    unscored = [{"dimensionId": "FQ-010", "status": "not_scored", "level": "high"}]
    assert recommend_particles({}, unscored, rules=RULES, particles=PARTICLES)["status"] == "empty"


def test_pregnancy_gate_excludes_flagged_particle():
    result = recommend_particles({"v3_reproductive_status": "pregnant"},
                                 scores(**{"FQ-020": "high"}), rules=RULES, particles=PARTICLES)
    assert result["status"] == "empty"
    excluded = {item["particleId"]: item["exclusionReasons"] for item in result["excludedCandidates"]}
    assert "P-003" in excluded
    assert excluded["P-003"][0].startswith("contraindication:")


def test_anticoagulant_gate_keeps_safe_candidate():
    profile = {"current_medications": "华法林"}
    result = recommend_particles(profile, scores(**{"FQ-010": "high"}), rules=RULES, particles=PARTICLES)
    assert ids(result) == ["P-010"]
    excluded = {item["particleId"]: item["exclusionReasons"] for item in result["excludedCandidates"]}
    assert "P-004" in excluded
    assert excluded["P-004"][0].startswith("drug_interaction:")


def test_allergy_gate_excludes_by_allergen_class():
    profile = {"food_allergies": ["乳制品"]}
    result = recommend_particles(profile, scores(**{"FQ-033": "high"}), rules=RULES, particles=PARTICLES)
    assert ids(result) == ["P-016"]
    excluded = {item["particleId"]: item["exclusionReasons"] for item in result["excludedCandidates"]}
    assert "P-013" in excluded and "P-012" in excluded
    assert excluded["P-013"][0].startswith("allergen:")


def test_kidney_disease_blocks_every_recommendation():
    result = recommend_particles({"known_conditions": ["慢性肾病"]},
                                 scores(**{"FQ-010": "high"}), rules=RULES, particles=PARTICLES)
    assert result["status"] == "blocked"
    assert result["recommendations"] == []
    assert result["note"] == RULES["outputRules"]["stopAllMessage"]


def test_plan_is_capped_at_four_particles_and_eight_units():
    particles = [{"particleId": f"X-{index}", "title": f"X{index}", "dailyUnits": 2,
                  "dimensions": [], "riskTags": [], "allergens": [], "reviewStatus": "test_only_unreviewed"}
                 for index in range(1, 6)]
    rules = {
        "version": "t", "reviewStatus": "t",
        "limits": {"maxParticlesPerPlan": 4, "maxDailyUnits": 8},
        "dimensionMap": {"k": {"dimensionIds": ["FQ-999"], "fallbackNeedKeys": []}},
        "rules": [{"id": f"R{index}", "needKey": "k", "minLevel": "medium",
                   "candidates": [f"X-{index}"], "reason": "r", "priority": index} for index in range(1, 6)],
        "safetyGates": [], "overlapGroups": [], "timingRules": [], "conflictPairs": [],
        "outputRules": {"disclaimer": "d"},
    }
    result = recommend_particles({}, scores(**{"FQ-999": "high"}), rules=rules, particles=particles)
    assert len(result["recommendations"]) == 4
    assert result["totalDailyUnits"] == 8
    excluded = {item["particleId"]: item["exclusionReasons"] for item in result["excludedCandidates"]}
    assert excluded["X-5"][0].startswith("exceeds_total_daily_limit_8:")


def test_overlap_group_keeps_one_multivitamin():
    profile = {"need_nutrition": "yes"}
    result = recommend_particles(profile, scores(**{"FQ-032": "high", "FQ-013": "high"}),
                                 rules=RULES, particles=PARTICLES)
    chosen = set(ids(result))
    assert not {"P-006", "P-018"} <= chosen
    assert result["totalDailyUnits"] <= 8


def test_conflict_pair_is_never_recommended_together():
    result = recommend_particles({}, scores(**{"FQ-020": "high", "FQ-017": "high"}),
                                 rules=RULES, particles=PARTICLES)
    chosen = set(ids(result))
    assert "P-003" in chosen and "P-011" not in chosen
    excluded = {item["particleId"]: item["exclusionReasons"] for item in result["excludedCandidates"]}
    assert excluded["P-011"][0].startswith("combination_conflict:")


def test_report_embeds_safety_gated_recommendations():
    from service.engines.formal_profile import finalize_formal_report
    from tests_py.test_v3 import prepared, walk

    bank, session = prepared()
    needs = {field["key"]: "no" for field in bank.question("FQ-008")["inputs"]}
    needs.update({"eyes": "yes", "sleep": "yes"})
    walk(bank, session, {
        8: needs,
        10: ["畏光", "干涩", "异物感", "眼痛眼酸"],
        20: ["睡眠问题已经对生活造成影响"],
    })
    session["optionalDietDecision"] = "skipped"
    session["confirmedProfileRevision"] = bank.profile_library(session)["revision"]
    report = finalize_formal_report(session, bank)
    recommendations = report["recommendations"]
    assert 1 <= len(recommendations) <= 4
    assert sum(item["dailyUnits"] for item in recommendations) <= 8
    assert report["particleClaims"] == [
        {"particleId": item["particleId"], "dailyUnits": item["dailyUnits"]} for item in recommendations
    ]