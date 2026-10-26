from __future__ import annotations

from service.engines.questionnaire import QuestionBank
from service.engines.risk import assess_risks
from service.engines.sessions import apply_interpretation, answer_question, create_session, grant_consent


def test_question_bank_preserves_screening_and_urgent_semantics():
    bank = QuestionBank.load()
    session = grant_consent(create_session(bank_version=bank.version), True)
    first = bank.next_screening_question(session["answers"])
    assert first["question"]["id"] == "MR-001"
    assert bank.next_screening_question({"MR-001": "female"})["question"]["id"] == "MR-003"
    assert bank.next_screening_question({"DG-003": "bloody"})["type"] == "urgent"
    completed_main = {
        "MR-001": "male", "MR-006": [], "MR-007": [], "MR-008": [],
        "MR-009": ["digestion"], "MR-010": ["none"],
    }
    assert bank.next_screening_question(completed_main)["question"]["id"] == "DG-001"


def test_answer_rejects_unapproved_question_in_screening():
    bank = QuestionBank.load()
    session = grant_consent(create_session(bank_version=bank.version), True)
    try:
        answer_question(session, bank, "DG-003", "bloody")
    except ValueError as exc:
        assert "outside the approved" in str(exc)
    else:
        raise AssertionError("deep question was accepted during screening")


def test_report_facts_require_confirmation_for_sensitive_inputs():
    bank = QuestionBank.load()
    session = grant_consent(create_session(bank_version=bank.version), True)
    session = {**session, "stage": "medical_history"}
    session, result = apply_interpretation(
        session,
        {"id": "report-1", "modality": "report_extract", "capturedAt": "2026-10-26T00:00:00Z", "reference": "encrypted://report-1"},
        {"candidates": [{"id": "ldl-1", "type": "lab_indicator", "value": {"name": "LDL-C", "number": 3.2, "unit": "mmol/L", "observedAt": "2026-10-01"}, "evidence": {"page": 2, "location": "血脂表"}}], "analysisEvents": [{"kind": "finding", "message": "发现待确认指标"}]},
    )
    assert session["facts"][0]["status"] == "candidate"
    assert result["factCards"][0]["actions"] == ["confirm", "edit", "reject"]


def test_risk_engine_only_uses_confirmed_facts():
    assert assess_risks([{"id": "a", "status": "candidate", "value": {"sleepHours": 5}}]) == []
    risks = assess_risks([{"id": "a", "status": "confirmed", "value": {"sleepHours": 5}}])
    assert risks[0]["ruleId"] == "sleep-hours-lt-6"
