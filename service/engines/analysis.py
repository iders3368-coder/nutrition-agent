from __future__ import annotations

from typing import Any

from ..data_loader import dimension_data


def compute_bmi(height_cm: float, weight_kg: float) -> dict[str, Any] | None:
    """确定性计算 BMI 与参考区间标签；阈值来自 dimensions.json 的 bmiReference。
    仅作健康教育参考（与设计稿一致：'BMI 23.5，处于正常范围'），不构成诊断。"""
    if not height_cm or height_cm <= 0 or not weight_kg or weight_kg <= 0:
        return None
    bmi = round(weight_kg / (height_cm / 100) ** 2, 1)
    levels = dimension_data().get("bmiReference", {}).get("levels", [])
    label = next(
        (item["label"] for item in levels if item.get("max") is None or bmi < item["max"]),
        "",
    )
    return {"bmi": bmi, "label": label}
