from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .risk import assess_risk_dimensions
from ..data_loader import persona_data
from ..kb.retrieval import KnowledgeRetriever


LEVELS = {"low", "medium", "high"}


class NutritionScoreSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int = Field(ge=0)
    scaleMax: int = Field(gt=0)
    levelLabel: str = ""
    status: Literal["scored"]
    reason: str = Field(min_length=1)
    matchedRuleIds: list[str]
    reviewStatus: str


class KnowledgeCitationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kb: Literal["nutrition", "medical", "drug", "particle"]
    sourceId: str
    title: str
    reviewStatus: str


class RetrievedEvidenceSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: KnowledgeCitationSchema
    text: str


class DimensionRiskSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    status: Literal["assessed", "insufficient_evidence", "not_assessed"]
    level: Literal["low", "medium", "high"] | None
    riskIds: list[str]
    evidenceFactIds: list[str]
    sourceReferences: list[str]
    knowledgeSources: list[KnowledgeCitationSchema]
    knowledgeStatus: Literal["approved", "placeholder_only", "no_reliable_basis"]
    retrievedEvidence: list[RetrievedEvidenceSchema]
    riskReason: str = Field(min_length=1)
    lifestyleAdvice: str = Field(min_length=1)
    supplementAdvice: str = Field(min_length=1)
    reviewStatus: str


class RiskFindingSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    topic: str
    level: Literal["low", "medium", "high"]
    label: str
    summary: str
    ruleId: str
    evidenceFactIds: list[str]
    sourceReferences: list[str]
    disclaimer: str


class RiskClaimSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    level: Literal["low", "medium", "high"]


class AgentMetricsSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latencyMs: float = Field(ge=0)
    inputTokens: int | None = Field(default=None, ge=0)
    outputTokens: int | None = Field(default=None, ge=0)
    usageAvailable: bool


class ReportSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["formal_report", "preliminary_summary"]
    stageCoverage: dict[str, bool]
    missingStages: list[str]
    nutritionScore: NutritionScoreSchema
    dimensionRiskMap: list[DimensionRiskSchema]
    risks: list[RiskFindingSchema]
    riskClaims: list[RiskClaimSchema]
    particleClaims: list[dict[str, Any]]
    recommendations: list[dict[str, Any]] = []
    excludedCandidates: list[dict[str, Any]] = []
    diagnosis: bool
    prescription: bool
    efficacyPromise: bool
    basis: str
    uncertainty: str
    explanation: str | None = None
    recommendationNote: str | None = None
    agentMetrics: AgentMetricsSchema | None = None
    bankVersion: str | None = None
    scoringRuleVersion: str | None = None
    profileSnapshot: dict[str, Any] | None = None
    profileSource: dict[str, Any] | None = None
    questionnaireResults: list[dict[str, Any]] = []
    dimensionStatus: list[dict[str, Any]] = []
    finalReport: dict[str, Any] | None = None
    personalizedInsights: list[dict[str, Any]] = []
def _copy(key: str) -> str:
    return persona_data()["templates"][key]


def build_report_shell(
    session: dict[str, Any],
    risks: list[dict[str, Any]],
    dimensions: list[dict[str, Any]] | None = None,
    retriever: KnowledgeRetriever | None = None,
    score: dict[str, Any] | None = None,
    recommendation_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stage_coverage = {
        stage: any(
            fact.get("stage") == stage and fact.get("status") == "confirmed"
            for fact in session["facts"]
        )
        for stage in ("basic_info", "health_concerns", "lifestyle", "medical_history")
    }
    formal = all(stage_coverage.values())
    dimensions = dimensions or []
    dimension_rows = []
    risk_by_topic: dict[str, list[dict[str, Any]]] = {}
    for risk in risks:
        risk_by_topic.setdefault(risk["topic"], []).append(risk)
    for item in dimensions:
        related = risk_by_topic.get(item["id"], [])
        if related:
            reason = " ".join(dict.fromkeys(risk["summary"] for risk in related))
        elif item["status"] == "assessed":
            reason = _copy("reportAssessedNoRisk")
        else:
            reason = _copy("reportNoReliableRisk")
        knowledge = retriever.evidence_for_dimension(item["id"], item["label"], reason) if retriever else []
        eligible = [entry for entry in knowledge if entry.get("reviewStatus") == "approved"]
        placeholder_advice = next((
            entry for entry in knowledge
            if entry["kb"] == "nutrition" and entry.get("lifestyleAdvice")
        ), None)
        advice_entry = next((
            entry for entry in eligible
            if entry["kb"] == "nutrition" and entry.get("lifestyleAdvice")
        ), None)
        supplement_entry = next((
            entry for entry in eligible
            if entry["kb"] == "particle" and entry.get("recommendationEligible") is True
        ), None)
        citations = [retriever.to_citation(entry) for entry in knowledge] if retriever else []
        reliable_citations = [retriever.to_citation(entry) for entry in eligible] if retriever else []
        rendered_advice = (
            advice_entry["lifestyleAdvice"] if advice_entry
            else placeholder_advice["lifestyleAdvice"] if placeholder_advice
            else _copy("reportNoLifestyleBasis")
        )
        dimension_rows.append({
            **item,
            "riskReason": reason,
            "lifestyleAdvice": rendered_advice,
            "supplementAdvice": supplement_entry.get("recommendation", supplement_entry.get("text", _copy("noEvidence"))) if supplement_entry else _copy("noEvidence"),
            "reviewStatus": "simple_draft_for_test" if any(
                citation.get("reviewStatus") == "simple_draft_for_test" for citation in citations
            ) else "approved" if reliable_citations else "no_source",
            "knowledgeSources": citations,
            "knowledgeStatus": "approved" if reliable_citations else "placeholder_only" if knowledge else "no_reliable_basis",
            "retrievedEvidence": [{
                "source": retriever.to_citation(entry),
                "text": entry.get("text", ""),
            } for entry in knowledge] if retriever else [],
            "sourceReferences": list(dict.fromkeys([
                *item.get("sourceReferences", []),
                *(citation["sourceId"] for citation in citations),
            ])),
        })

    return {
        "id": f"report-{len(session.get('reports', [])) + 1}",
        "kind": "formal_report" if formal else "preliminary_summary",
        "stageCoverage": stage_coverage,
        "missingStages": [stage for stage, covered in stage_coverage.items() if not covered],
        "nutritionScore": {
            **({key: value for key, value in (score or {"value": 0, "scaleMax": 100, "status": "scored", "matchedRuleIds": [], "reviewStatus": "missing_rules"}).items() if key != "dimensionLevels"}),
            "reason": _copy("reportScoreReason"),
        },
        "dimensionRiskMap": dimension_rows,
        "risks": risks,
        "riskClaims": [{"id": item["id"], "level": item["level"]} for item in risks],
        "particleClaims": [{"particleId": item["particleId"], "dailyUnits": item["dailyUnits"]} for item in (recommendation_result or {}).get("recommendations", [])],
        "recommendations": (recommendation_result or {}).get("recommendations", []),
        "excludedCandidates": (recommendation_result or {}).get("excludedCandidates", []),
        "diagnosis": False,
        "prescription": False,
        "efficacyPromise": False,
        "basis": _copy("reportBasis"),
        "uncertainty": _copy("reportUncertainty"),
    }


def validate_report(
    report: dict[str, Any],
    risks: list[dict[str, Any]],
    recommendations: list[dict[str, Any]] | None = None,
    dimensions: list[dict[str, Any]] | None = None,
    expected_score: dict[str, Any] | None = None,
) -> None:
    ReportSchema.model_validate(report)
    expected_risks = {item["id"]: item["level"] for item in risks}
    claims = report.get("riskClaims")
    if not isinstance(claims, list):
        raise ValueError("Report riskClaims must be an array")
    actual_risks = {item.get("id"): item.get("level") for item in claims if isinstance(item, dict)}
    if actual_risks != expected_risks or len(actual_risks) != len(claims):
        raise ValueError("Report risk claims do not exactly match deterministic engine output")

    expected_dimensions = dimensions or assess_risk_dimensions([])
    expected_by_id = {item["id"]: item for item in expected_dimensions}
    rows = report.get("dimensionRiskMap")
    if not isinstance(rows, list) or len(rows) != len(expected_by_id):
        raise ValueError("Report must contain exactly one row for every risk dimension")
    actual_by_id = {item.get("id"): item for item in rows if isinstance(item, dict)}
    if set(actual_by_id) != set(expected_by_id) or len(actual_by_id) != len(rows):
        raise ValueError("Report risk dimension IDs do not match the approved dimension catalog")
    for dimension_id, expected in expected_by_id.items():
        row = actual_by_id[dimension_id]
        if row.get("level") != expected.get("level") or row.get("status") != expected.get("status"):
            raise ValueError(f"Report risk level for {dimension_id} does not match deterministic engine output")
        for field in ("riskReason", "lifestyleAdvice", "supplementAdvice"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"Report dimension {dimension_id} is missing {field}")

    score = report.get("nutritionScore")
    if not isinstance(score, dict) or score.get("status") != "scored" or not isinstance(score.get("value"), int):
        raise ValueError("Nutrition score must be computed from the scoring rules")
    if not score.get("reason") or score["value"] > score["scaleMax"]:
        raise ValueError("Nutrition score is invalid")
    if expected_score is not None:
        for field in ("value", "scaleMax", "status", "matchedRuleIds", "reviewStatus"):
            if score.get(field) != expected_score.get(field):
                raise ValueError(f"Report nutrition score {field} does not match scoring rules")

    expected_products = {item["particleId"] for item in (recommendations or [])}
    if {item.get("particleId") for item in report.get("recommendations", [])} != expected_products:
        raise ValueError("Report recommendations do not match the safety-gated output")
    if report.get("particleClaims") != [
        {"particleId": item["particleId"], "dailyUnits": item["dailyUnits"]}
        for item in (recommendations or [])
    ]:
        raise ValueError("Report particle claims do not match the safety-gated output")
    for item in report.get("particleClaims", []):
        if item.get("particleId") not in expected_products:
            raise ValueError("Report contains a particle not returned by the recommendation engine")
    if report.get("diagnosis") or report.get("prescription") or report.get("efficacyPromise"):
        raise ValueError("Report cannot diagnose, prescribe, or promise efficacy")
    if not report.get("basis") or not report.get("uncertainty"):
        raise ValueError("Report must disclose its basis and uncertainty")
