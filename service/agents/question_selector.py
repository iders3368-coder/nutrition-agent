from __future__ import annotations

from typing import Literal

from pydantic import BaseModel
from agentscope.message import UserMsg

from .model import create_chat_model


class QuestionDecision(BaseModel):
    action: Literal["question", "open_topic", "stop"]
    questionId: str | None = None
    topic: str | None = None


class ModelQuestionSelector:
    """Model ranks code-filtered questions; code remains the final authority."""

    def __init__(self, strict: bool = False):
        self.strict = strict

    async def choose(self, candidates: list[dict], topics: list[str]) -> dict:
        if not candidates:
            return {"action": "stop", "source": "deterministic"}
        fallback = candidates[0]
        try:
            model = create_chat_model()
            prompt = (
                "你是审核题库的选题排序器。只能从候选题中选择 questionId，或从候选专题中选择 topic，"
                "也可以请求 stop。不得生成候选集以外的 ID、专题、题目或选项。必答筛查题不可略过；"
                "有候选题时 stop 会被服务端忽略并按候选顺序兜底。优先选择与已确认结构化答案相关且"
                "信息增益高的问题。返回符合 schema 的 JSON。\n"
                f"候选题：{candidates}\n候选专题：{topics}"
            )
            result = await model.generate_structured_output(
                [UserMsg(name="question-router", content=prompt)],
                structured_model=QuestionDecision,
            )
            decision = QuestionDecision.model_validate(result.content)
        except Exception:
            if self.strict:
                raise
            return {"action": "question", "question": fallback, "source": "priority_fallback"}

        if decision.action == "question":
            selected = next((item for item in candidates if item["id"] == decision.questionId), None)
            if selected is not None:
                return {"action": "question", "question": selected, "source": "model"}
        elif decision.action == "open_topic" and decision.topic in topics:
            return {"action": "open_topic", "topic": decision.topic, "source": "model"}
        elif decision.action == "stop" and not candidates:
            return {"action": "stop", "source": "model"}

        return {"action": "question", "question": fallback, "source": "priority_fallback"}
