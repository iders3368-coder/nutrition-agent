"""Deterministic scoring rules for versioned formal question banks.

Scores are scoped to a questionnaire and its source-bank revision. They are
not a clinical diagnosis and must not be added into an invented composite.
"""

from __future__ import annotations

from typing import Any


def _selected(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        return {str(item) for item in value}
    return {str(value)}


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def _result(
    question: int,
    score: float | int | str,
    level: str,
    *,
    unit: str = "分",
    meaning: str = "关注度",
    matched_rules: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "questionNumber": question,
        "status": "scored",
        "rawScore": score,
        "unit": unit,
        "level": level,
        "levelMeaning": meaning,
        "matchedRules": matched_rules or [],
        "ruleVersion": "nutrition-profile-v3",
    }


def _confirmed(value: Any) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


def score_v3_question(question: int, answer: Any) -> dict[str, Any]:
    """Score one completed V3 questionnaire answer.

    ``answer`` is the normalized, explicitly confirmed response. Missing or
    malformed answers return ``not_scored``; omitted multi-choice items are
    counted as zero only after the questionnaire itself is confirmed complete.
    """
    if not _confirmed(answer):
        return {"questionNumber": question, "status": "not_scored", "reason": "answer_missing"}

    if question == 10:  # Eyes: only symptoms and life impact count.
        selected = _selected(answer)
        symptoms = {"畏光", "干涩", "异物感", "眼痛眼酸", "视力不佳"}
        impacts = {"阅读", "看屏幕", "开车或其他驾驶方式"}
        score = len(selected & (symptoms | impacts))
        matched = ["eye_driving_impact_high"] if "开车或其他驾驶方式" in selected else []
        level = "high" if matched or score >= 4 else "medium" if score == 3 else "low"
        return _result(question, score, level, matched_rules=matched)

    if question == 12:  # Separate hair and nail scores.
        selected = _selected(answer)
        hair = {"脱发增多", "头发细软", "发丝脆弱/易断"}
        nail = {"指甲脆弱、易断", "横向凹陷", "勺状甲（反甲）", "白色横纹"}
        return {
            "questionNumber": question,
            "status": "scored",
            "dimensions": {
                "hair": _result(question, len(selected & hair), _band(len(selected & hair), 0, 1, 3)),
                "nail": _result(question, len(selected & nail), _band(len(selected & nail), 0, 1, 3)),
            },
            "ruleVersion": "nutrition-profile-v3",
        }

    if question == 13:  # Perceived stress.
        selected = _selected(answer)
        items = {"失去控制", "很多困难却未能克服", "超出自己的应对能力", "经常感到紧张或压力很大", "事事不顺"}
        score = len(selected & items)
        matched = ["stress_tension_direct_high"] if "经常感到紧张或压力很大" in selected else []
        level = "high" if matched or score >= 3 else "medium" if score else "low"
        return _result(question, score, level, matched_rules=matched)

    if question == 15:  # Premenstrual symptoms plus distinct life-impact item.
        selected = _selected(answer)
        symptoms = {str(index) for index in range(1, 9)}
        count = len(selected & symptoms)
        impact = "9" in selected or "影响生活" in selected
        high = impact and (("1" in selected and count >= 4) or count >= 5)
        level = "high" if high else "medium" if count >= 3 or impact else "low"
        matched = ["pms_life_impact_high"] if high else []
        return _result(question, count, level, unit="症状项", matched_rules=matched)

    if question == 16:
        score = len(_selected(answer) & {str(index) for index in range(1, 9)})
        return _result(question, score, "low" if score <= 1 else "medium" if score <= 3 else "high")

    if question == 17:  # AUDIT-C; use the user's selected J-column rule.
        if not isinstance(answer, dict):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_invalid"}
        frequency = answer.get("frequency")
        if frequency in {"从不", "never", 0}:
            return _result(question, 0, "low", matched_rules=["audit_c_never_drinks_zero"])
        frequency_points = {
            "每月一次或以下": 1, "monthly_or_less": 1,
            "每月二至四次": 2, "2_to_4_times_month": 2,
            "每周两至三次": 3, "2_to_3_times_week": 3,
            "每周四次或更多": 4, "4_or_more_times_week": 4,
        }
        quantity_points = {
            "0–2": 0, "0-2": 0, "3–4": 1, "3-4": 1,
            "5–6": 2, "5-6": 2, "7–9": 3, "7-9": 3,
            "10单位或以上": 4, "10+": 4,
        }
        binge_points = {
            "从不": 0, "never": 0,
            "每月少于一次": 1, "less_than_monthly": 1,
            "每月一次": 2, "monthly": 2,
            "每周一次": 3, "weekly": 3,
            "几乎每天或每天": 4, "daily_or_almost_daily": 4,
        }
        values = (frequency_points.get(frequency), quantity_points.get(answer.get("quantity")),
                  binge_points.get(answer.get("binge")))
        if any(value is None for value in values):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_incomplete"}
        score = sum(values)
        matched = []
        if values[1] >= 3:
            matched.append("audit_c_quantity_7_plus_high")
        if values[2] >= 3:
            matched.append("audit_c_binge_weekly_high")
        level = "high" if score >= 6 or matched else "medium" if score >= 3 else "low"
        return _result(question, score, level, matched_rules=matched)

    if question == 18:  # Pack-years take priority over remote cessation.
        if not isinstance(answer, dict):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_invalid"}
        state = answer.get("state")
        secondhand_high = state == '不吸烟，但与二手烟生活超过20年' or (_number(answer.get('secondhandYears')) or 0) > 20
        if secondhand_high and state == '不吸烟，但与二手烟生活超过20年':
            level, pack_years = 'high', 0
        elif state in {"从不吸烟", "never"}:
            level, pack_years = "low", 0
        else:
            years, cigarettes = _number(answer.get("years")), _number(answer.get("cigarettesPerDay"))
            if years is None or cigarettes is None:
                return {"questionNumber": question, "status": "not_scored", "reason": "answer_incomplete"}
            pack_years = (cigarettes / 20) * years
            secondhand_years = _number(answer.get("secondhandYears")) or 0
            if pack_years >= 20 or secondhand_years > 20:
                level = "high"
            elif state in {"已戒烟≥15年", "戒烟≥15年", "quit_15_plus_years"}:
                level = "low"
            else:
                level = "medium"
        matched = []
        if pack_years >= 20:
            matched.append("smoking_pack_years_20_plus_high")
        if secondhand_high:
            matched.append("secondhand_exposure_20_plus_high")
            level = 'high'
        return _result(question, pack_years, level, unit="包年", matched_rules=matched)

    if question == 19:  # Activity volume, not a health-risk direction.
        if not isinstance(answer, dict):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_invalid"}
        high_days, high_minutes = _number(answer.get("highIntensityDays")), _number(answer.get("highIntensityMinutes"))
        moderate_days, moderate_minutes = _number(answer.get("moderateIntensityDays")), _number(answer.get("moderateIntensityMinutes"))
        if any(value is None for value in (high_days, high_minutes, moderate_days, moderate_minutes)):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_incomplete"}
        score = high_days * high_minutes * 8 + moderate_days * moderate_minutes * 4
        level = "low" if score < 600 else "medium" if score <= 1200 else "high"
        return _result(question, score, level, unit="MET-min/week", meaning="活动量")

    if question == 20:
        selected = _selected(answer)
        concerns = {"入睡困难", "夜间容易醒", "早醒无法入睡", "对睡眠质量不满意", "睡眠问题已经对生活造成影响"}
        score = len(selected & concerns)
        matched = ["sleep_life_impact_high"] if "睡眠问题已经对生活造成影响" in selected else []
        level = "high" if matched or score >= 3 else "medium" if score else "low"
        return _result(question, score, level, matched_rules=matched)

    if question == 22:
        if not isinstance(answer, dict):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_incomplete"}
        if answer.get('types') == ['几乎不运动/没有计划性运动']:
            return _result(question, 0, 'low', unit='频率档', meaning='活动量')
        days = {"几乎不运动/没有计划性运动": 0, "每周1–2天": 1, "每周1-2天": 1,
                "每周3–4天": 3, "每周3-4天": 3, "每周5天及以上": 5}.get(answer["frequency"])
        if days is None:
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_invalid"}
        level = "low" if days <= 1 else "medium" if days <= 4 else "high"
        return _result(question, answer['frequency'], level, unit="频率档", meaning="活动量")

    if question == 32:  # Item-level reverse score. Unselected reverse item adds one.
        if not isinstance(answer, dict) or not answer.get("complete"):
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_incomplete"}
        selected = _selected(answer.get("selected"))
        negative = {"1", "2", "4", "5", "6"} & selected
        reverse_not_selected = "3" not in selected
        score = len(negative) + int(reverse_not_selected)
        level = "low" if score <= 1 else "medium" if score <= 3 else "high"
        return _result(question, score, level)

    if question == 33:
        score = len(_selected(answer) & {str(index) for index in range(1, 8)})
        level = "low" if score <= 1 else "medium" if score <= 3 else "high"
        return _result(question, score, level)

    if question == 34:
        score = _number(answer)
        if score is None or score > 10:
            return {"questionNumber": question, "status": "not_scored", "reason": "answer_invalid"}
        level = "high" if score <= 3 else "medium" if score <= 6 else "low"
        return _result(question, score, level, meaning="恢复关注度")

    if question == 35:
        selected = _selected(answer)
        items = {str(index) for index in range(1, 12)}
        score = len(selected & items)
        difficulties = {"4", "5", "6", "7", "8", "9", "10", "11"} & selected
        high_key_difficulty = bool(difficulties & {"4", "5", "6", "7", "11"})
        if score >= 6 or len(difficulties) >= 3 or (score >= 3 and high_key_difficulty):
            level = "high"
        elif score >= 3 or (score >= 1 and difficulties):
            level = "medium"
        else:
            level = "low"
        matched = ["joint_function_high"] if level == "high" else []
        return _result(question, score, level, matched_rules=matched)

    if question == 36:
        selected = _selected(answer)
        score = int(bool(selected & {'1', '容易忘记刚发生的事、约定或待办'})) + int(bool(selected & {'2', '难以集中注意，容易走神'}))
        return _result(question, score, "low" if score == 0 else "medium" if score == 1 else "high")

    return {"questionNumber": question, "status": "not_scored", "reason": "rule_not_configured"}


def _band(score: int, low_max: int, medium_min: int, high_min: int) -> str:
    return "low" if score <= low_max else "medium" if score < high_min else "high"


def score_v4_question(question: int, answer: Any) -> dict[str, Any]:
    """Apply V4 workbook rules and preserve explicit unassessed states."""
    result = _score_v4(question, answer)
    result['ruleVersion'] = 'nutrition-profile-v4'
    for dimension in result.get('dimensions', {}).values():
        dimension['ruleVersion'] = result['ruleVersion']
    return result


def _score_v4(question, answer):
    if answer is None or answer == {}:
        return {'questionNumber': question, 'status': 'not_scored', 'reason': 'question_incomplete'}
    if question == 10:
        scored = {'畏光', '干涩', '异物感', '眼痛眼酸', '视力不佳'}
        score = len(_selected(answer) & scored)
        return _result(question, score, _band(score, 2, 3, 4))
    if question == 11:
        selected = _selected(answer)
        score = len(selected & set('123456'))
        return _result(question, score, 'high' if selected & {'5', '6'} else _band(score, 1, 2, 4))
    if question == 12:
        selected = _selected(answer)
        hair = len(selected & {'脱发增多', '头发细软', '发丝脆弱/易断', '白发增多'})
        nail = len(selected & {'指甲脆弱、易断', '横向凹陷', '勺状甲（反甲）', '白色横纹'})
        dimensions = {key: _result(question, score, _band(score, 0, 1, 3))
                      for key, score in (('hair', hair), ('nail', nail))}
        return {'questionNumber': question, 'status': 'scored', 'dimensions': dimensions}
    if question == 17:
        frequency = ['从不', '每月一次或以下', '每月二至四次', '每周两至三次', '每周四次或更多']
        quantity = ['0–2', '3–4', '5–6', '7–9', '10单位或以上']
        binge = ['从不', '每月少于一次', '每月一次', '每周一次', '几乎每天或每天']
        try:
            f = frequency.index(answer['frequency'])
            if f == 0:
                if answer.get('quantity') not in (None, '0–2') or answer.get('binge') not in (None, '从不'):
                    return {'questionNumber': question, 'status': 'pending_confirmation', 'reason': 'alcohol_exposure_conflict'}
                return _result(question, 0, 'low')
            q, b = quantity.index(answer['quantity']), binge.index(answer['binge'])
        except (KeyError, ValueError, TypeError):
            return {'questionNumber': question, 'status': 'pending_confirmation', 'reason': 'alcohol_exposure_incomplete'}
        total = f + q + b
        if total >= 6 or q >= 3 or b >= 3:
            return _result(question, total, 'high')
        if total >= 3:
            return _result(question, total, 'medium')
        if q == 2:
            return {'questionNumber': question, 'rawScore': total, 'status': 'pending_confirmation', 'reason': 'alcohol_quantity_requires_confirmation'}
        return _result(question, total, 'low')
    if question == 18:
        state = answer.get('state')
        passive = _number(answer.get('passiveYears'))
        if state == '目前吸烟':
            years, daily = _number(answer.get('years')), _number(answer.get('cigarettesPerDay'))
            if years is not None and daily is not None:
                pack_years = daily * years / 20
                return _result(question, pack_years, 'high' if pack_years >= 20 or (passive or 0) > 20 else 'medium', unit='包年')
        elif state == '仅二手烟' and passive is not None and passive > 20:
            return _result(question, 0, 'high', unit='包年')
        elif state == '从不吸烟' and passive in (None, 0):
            return _result(question, 0, 'low', unit='包年')
        return {'questionNumber': question, 'status': 'pending_confirmation', 'reason': 'passive_exposure_band_unspecified'}
    if question == 32:
        selected = _selected(answer)
        if 'none' in selected:
            return _result(question, 0, 'low')
        if '3' in selected and len(selected) > 1:
            return {'questionNumber': question, 'status': 'not_scored', 'reason': 'answer_invalid'}
        return score_v3_question(question, {'selected': answer, 'complete': True})
    if question == 34 and answer == 'not_applicable':
        return {'questionNumber': question, 'status': 'not_assessed', 'reason': 'no_recovery_experience'}
    if question in (13, 15, 16, 20, 22, 33, 34, 35, 36):
        return score_v3_question(question, answer)
    return {'questionNumber': question, 'status': 'not_scored', 'reason': 'rule_not_configured'}
