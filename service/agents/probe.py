from __future__ import annotations

from pydantic import BaseModel
from agentscope.message import UserMsg

from ..data_loader import persona_template
from .model import create_chat_model


class TopicProbe(BaseModel):
    """围绕当前话题的追问决策：还需要问什么；信息足够则收尾。"""
    followUpQuestion: str | None = None
    topicComplete: bool = False


async def probe_topic(
    stage: str,
    topic_summary: str,
    history: list[str],
) -> TopicProbe:
    """判定当前话题的信息是否收集完毕；未完则生成下一个追问。
    追问边界：非诊断事实、一次一件事；由 orchestrator 控制轮数上限。"""
    model = create_chat_model()
    result = await model.generate_structured_output(
        [UserMsg(name="topic-probe", content=persona_template(
            "topicProbePrompt",
            stage=stage,
            topic=topic_summary,
            history="\n".join(history) or "（无）",
        ))],
        structured_model=TopicProbe,
    )
    return TopicProbe.model_validate(result.content)
