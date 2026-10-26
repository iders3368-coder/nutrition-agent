from __future__ import annotations

from typing import Any


def validate_report(report: dict[str, Any], risks: list[dict[str, Any]], recommendations: list[dict[str, Any]] | None = None) -> None:
    expected_risks = {item["id"]: item["level"] for item in risks}
    for claim in report.get("riskClaims", []):
        if expected_risks.get(claim.get("id")) != claim.get("level"):
            raise ValueError("Report risk claim does not match deterministic engine output")
    expected_products = {item["particleId"] for item in (recommendations or [])}
    for item in report.get("particleClaims", []):
        if item.get("particleId") not in expected_products:
            raise ValueError("Report contains a particle not returned by the recommendation engine")
    if report.get("diagnosis") or report.get("prescription") or report.get("efficacyPromise"):
        raise ValueError("Report cannot diagnose, prescribe, or promise efficacy")
    if not report.get("basis") or not report.get("uncertainty"):
        raise ValueError("Report must disclose its basis and uncertainty")


def build_report_shell(session: dict[str, Any], risks: list[dict[str, Any]]) -> dict[str, Any]:
    stage_coverage = {stage: any(fact["stage"] == stage and fact["status"] == "confirmed" for fact in session["facts"]) for stage in ("basic_info", "health_concerns", "lifestyle", "medical_history")}
    formal = all(stage_coverage.values())
    return {
        "id": f"report-{len(session['reports']) + 1}",
        "kind": "formal_report" if formal else "preliminary_summary",
        "stageCoverage": stage_coverage,
        "missingStages": [stage for stage, covered in stage_coverage.items() if not covered],
        "risks": risks,
        "riskClaims": [{"id": item["id"], "level": item["level"]} for item in risks],
        "particleClaims": [], "diagnosis": False, "prescription": False,
        "efficacyPromise": False,
        "basis": "仅使用本次评测中已确认的结构化事实和版本化规则。",
        "uncertainty": "信息不完整或缺少可靠知识依据时，不构成诊断或治疗建议。",
    }
