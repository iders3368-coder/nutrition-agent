import json
from pathlib import Path

from service.kb.retrieval import KB_FILES, DIMENSION_TERMS, KnowledgeRetriever

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "service/data/recommendation-rules.json"


def _corpus(name):
    return json.loads((ROOT / "service/kb/corpus" / KB_FILES[name]).read_text(encoding="utf-8"))


def test_test_corpus_loads_with_expected_coverage():
    kb = KnowledgeRetriever()
    assert len(kb.entries["particle"]) >= 20
    assert len(kb.entries["nutrition"]) >= 40
    assert len(kb.entries["medical"]) >= 20
    assert len(kb.entries["drug"]) >= 20
    for name, entries in kb.entries.items():
        ids = [item["id"] for item in entries]
        assert len(ids) == len(set(ids)), f"duplicate id in {name}"


def test_particle_dimensions_and_ids_are_consistent():
    entries = _corpus("particle")["entries"]
    valid = set(DIMENSION_TERMS)
    particle_ids = [item["particleId"] for item in entries]
    assert len(particle_ids) == len(set(particle_ids))
    for item in entries:
        assert item["dimensions"], item["id"]
        assert set(item["dimensions"]) <= valid, (item["id"], item["dimensions"])
        assert item["dailyUnits"] >= 1
        assert item["reviewStatus"] == "test_only_unreviewed"


def test_recommendation_rules_reference_existing_particles():
    rules = json.loads(RULES.read_text(encoding="utf-8"))
    particle_ids = {item["particleId"] for item in _corpus("particle")["entries"]}
    referenced = set()
    for rule in rules["rules"]:
        assert rule["needKey"] in rules["dimensionMap"], rule["id"]
        referenced.update(rule["candidates"])
    for group in rules["overlapGroups"]:
        referenced.update(group["members"])
    for timing in rules["timingRules"]:
        referenced.update(timing["members"])
    for conflict in rules["conflictPairs"]:
        referenced.update(conflict["pair"])
    assert referenced <= particle_ids, sorted(referenced - particle_ids)
    assert particle_ids <= referenced, sorted(particle_ids - referenced)
    assert rules["limits"]["maxDailyUnits"] <= 8


def test_retrieval_prefers_matching_particle_over_modality():
    kb = KnowledgeRetriever()
    hits = kb.search("叶黄素 屏幕 眼睛干涩", top_k=3)
    assert hits
    assert hits[0]["id"] == "PART-010"
    assert kb.evidence_for_dimension("eye", "眼部", "长时间用眼")