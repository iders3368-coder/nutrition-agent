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


def render_history(history: list[dict]) -> str:
    """把会话记忆渲染成模型可读的对话记录（用户/助手交替）。"""
    if not history:
        return "（本轮为第一条消息）"
    marks = {"user": "用户", "assistant": "兮兮"}
    return "\n".join(
        f"{marks.get(item.get('role'), item.get('role'))}：{item.get('text')}"
        for item in history[-16:] if item.get("text")
    )


class ConsultantTurn(BaseModel):
    """模型自述的判断思路（展示给用户，DeepSeek 式思考链）与面向用户的回复。
    reply 为必填，避免模型只交思考不交回复；thinking 缺失时允许为空。"""
    thinking: str | None = None
    reply: str


async def generate_consultant_reply(turn: dict[str, Any]) -> dict[str, Any] | None:
    """生成兮兮本轮的 {thinking, reply}。
    模型只做表达与思路陈述，不做风险判定；失败返回 None 由调用方回退模板。"""
    try:
        model = create_chat_model()
        prompt = persona_template(
            "consultantReplyPrompt",
            message=turn.get("message", ""),
            analysis=turn.get("analysis") or "（本轮无分析结果）",
            pending=turn.get("pending") or "（无待补充项）",
            stage=turn.get("stageLabel") or turn.get("stage", ""),
            parsed=turn.get("parsed") or "（无）",
            history=render_history(turn.get("history") or []),
            known=turn.get("known") or "（无）",
        )
        result = await model.generate_structured_output(
            [UserMsg(name="consultant-reply", content=prompt)],
            structured_model=ConsultantTurn,
        )
        parsed = ConsultantTurn.model_validate(result.content)
        if not (parsed.reply or "").strip():
            return None
        return {"thinking": (parsed.thinking or "").strip() or None,
                "reply": parsed.reply.strip()}
    except Exception:
        return None


def describe_candidates(candidates: list[dict[str, Any]]) -> str:
    parts = []
    for candidate in candidates:
        value = candidate.get("value") or {}
        parts.append(json.dumps(value, ensure_ascii=False))
    return "；".join(parts) if parts else "（无）"
