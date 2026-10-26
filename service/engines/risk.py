from __future__ import annotations

from typing import Any


def assess_risks(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    confirmed = [fact for fact in facts if fact["status"] == "confirmed"]
    sleep = next((fact["value"].get("sleepHours") for fact in confirmed
                  if isinstance(fact.get("value"), dict)
                  and isinstance(fact["value"].get("sleepHours"), (int, float))), None)
    fatigue_facts = [fact for fact in confirmed if isinstance(fact.get("value"), dict) and (
        fact["value"].get("fatigue") is True
        or fact["value"].get("energy") == "low"
        or fact["value"].get("symptom") == "fatigue"
    )]
    results = []
    if sleep is not None and sleep < 7:
        results.append({
            "id": "risk-sleep-duration",
            "topic": "sleep",
            "level": "high_attention" if sleep < 6 and fatigue_facts else "attention",
            "label": "睡眠时长关注",
            "summary": f"记录的平均睡眠约 {sleep:g} 小时，建议继续观察规律性和白天状态。",
            "ruleId": "sleep-hours-lt-6" if sleep < 6 else "sleep-hours-lt-7",
            "evidenceFactIds": [fact["id"] for fact in confirmed
                                if fact.get("value", {}).get("sleepHours") == sleep],
            "disclaimer": "这是健康管理提示，不是疾病诊断。",
        })
    if fatigue_facts:
        results.append({
            "id": "risk-energy-low", "topic": "energy", "level": "attention",
            "label": "白天精力关注",
            "summary": "记录中出现白天精力偏低或疲劳描述，建议结合睡眠、活动和情绪记录继续观察。",
            "ruleId": "fatigue-present",
            "evidenceFactIds": [fact["id"] for fact in fatigue_facts],
            "disclaimer": "这是健康管理提示，不是疾病诊断。",
        })
    return results
