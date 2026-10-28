from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from pydantic import BaseModel
from agentscope.message import UserMsg

from ..data_loader import persona_data, persona_template
from .model import create_chat_model


class BasicProfileOutput(BaseModel):
    sex: str | None = None
    age: float | None = None
    height: float | None = None
    weight: float | None = None


def profile_candidates(parsed: BasicProfileOutput, stage: str) -> list[dict[str, Any]]:
    """自由文本中的基本信息 → 候选事实（经确认卡确认，红线 3）。"""
    candidates = []
    for field, label, value in [
        ("sex", "性别", parsed.sex),
        ("age", "年龄", parsed.age),
        ("height", "身高(cm)", parsed.height),
        ("weight", "体重(kg)", parsed.weight),
    ]:
        if value is None:
            continue
        candidates.append({
            "id": f"fact-{uuid4().hex}",
            "type": "profile",
            "stage": stage,
            "value": {field: value},
            "evidence": {"field": field, "label": label},
        })
    return candidates


async def parse_basic_profile(message: str) -> BasicProfileOutput:
    model = create_chat_model()
    prompt = persona_template("basicProfileParserPrompt", message=message)
    result = await model.generate_structured_output(
        [UserMsg(name="basic-profile-parser", content=prompt)],
        structured_model=BasicProfileOutput,
    )
    parsed = BasicProfileOutput.model_validate(result.content)
    if parsed.sex is not None and parsed.sex not in {"male", "female"}:
        parsed.sex = None
    for name in ("age", "height", "weight"):
        value = getattr(parsed, name)
        if value is not None and not isinstance(value, (int, float)):
            setattr(parsed, name, None)
    return parsed


async def generate_consultant_reply(turn: dict[str, Any]) -> str | None:
    """生成兮兮的本轮对话回复：接住用户的话 + 告知分析 + 引导下一步。
    模型只做表达，不做判定；失败返回 None，由调用方回退模板文案。"""
    try:
        model = create_chat_model()
        prompt = persona_template(
            "consultantReplyPrompt",
            message=turn.get("message", ""),
            analysis=turn.get("analysis") or "（本轮无分析结果）",
            pending=turn.get("pending") or "（无待补充项）",
            stage=turn.get("stageLabel") or turn.get("stage", ""),
            parsed=turn.get("parsed") or "（无）",
        )
        full_text = ""
        async for chunk in await model([UserMsg(name="consultant-reply", content=prompt)]):
            if getattr(chunk, "is_last", False):
                full_text = getattr(chunk, "content", "") or ""
        if isinstance(full_text, list):
            text = "".join(getattr(block, "text", "") for block in full_text).strip()
        else:
            text = str(full_text or "").strip()
        return text or None
    except Exception:
        return None


def describe_candidates(candidates: list[dict[str, Any]]) -> str:
    parts = []
    for candidate in candidates:
        value = candidate.get("value") or {}
        parts.append(json.dumps(value, ensure_ascii=False))
    return "；".join(parts) if parts else "（无）"
