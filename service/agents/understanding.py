from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from agentscope.message import UserMsg

from .model import create_chat_model


class HealthConcernItem(BaseModel):
    dimension: Literal[
        "baseline", "eye", "digestion", "energy", "hair_nails", "sleep", "mood",
        "bone_joint", "cardiometabolic", "female_health", "male_health", "immune_aging",
        "appearance", "weight_management", "liver",
    ]
    concern: str
    duration: str | None = None
    evidence: str = Field(min_length=1)


class HealthConcernOutput(BaseModel):
    items: list[HealthConcernItem] = Field(default_factory=list)
    priorityDimensions: list[str] = Field(default_factory=list)


class LifestyleItem(BaseModel):
    frequency: str | None = None
    project: str | None = None
    duration: str | None = None
    evidence: str = Field(min_length=1)


class LifestyleOutput(BaseModel):
    items: list[LifestyleItem] = Field(default_factory=list)


class MedicalHistoryItem(BaseModel):
    factType: Literal["disease", "medication", "allergy"]
    value: str
    evidence: str = Field(min_length=1)


class MedicalHistoryOutput(BaseModel):
    items: list[MedicalHistoryItem] = Field(default_factory=list)


async def parse_health_concerns(message: str) -> HealthConcernOutput:
    model = create_chat_model()
    prompt = (
        "从用户健康诉求中抽取结构化条目。只输出 JSON；dimension 只能使用 baseline, eye, digestion, "
        "energy, hair_nails, sleep, mood, bone_joint, cardiometabolic, female_health, male_health, "
        "immune_aging, appearance, weight_management, liver。evidence 必须是原文连续摘录，不要诊断。"
        f"\n用户原话：{message}"
    )
    result = await model.generate_structured_output(
        [UserMsg(name="health-concern-parser", content=prompt)],
        structured_model=HealthConcernOutput,
    )
    parsed = HealthConcernOutput.model_validate(result.content)
    if any(item.evidence not in message for item in parsed.items):
        raise ValueError("Health concern parser evidence must be copied from the user's message")
    known_dimensions = {item.dimension for item in parsed.items}
    parsed.priorityDimensions = list(dict.fromkeys(
        item for item in parsed.priorityDimensions if item in known_dimensions
    )) or list(dict.fromkeys(item.dimension for item in parsed.items))
    return parsed


async def parse_lifestyle(message: str) -> LifestyleOutput:
    model = create_chat_model()
    prompt = (
        "从用户生活习惯或运动描述中抽取条目。每条必须尽量填写 frequency/project/duration，缺失字段保持 null，"
        "绝不臆填。project 是食物或运动项目；evidence 必须是原文连续摘录。只输出 JSON。"
        f"\n用户原话：{message}"
    )
    result = await model.generate_structured_output(
        [UserMsg(name="lifestyle-parser", content=prompt)],
        structured_model=LifestyleOutput,
    )
    parsed = LifestyleOutput.model_validate(result.content)
    if any(item.evidence not in message for item in parsed.items):
        raise ValueError("Lifestyle parser evidence must be copied from the user's message")
    return parsed


async def parse_medical_history(message: str) -> MedicalHistoryOutput:
    model = create_chat_model()
    prompt = (
        "从用户原话抽取确诊疾病、当前在用药物、过敏史。每一项明确无也要输出 value=无；不确定或未提及不要臆造。"
        "factType 只能为 disease、medication、allergy；evidence 必须是原文连续摘录。只输出 JSON。"
        f"\n用户原话：{message}"
    )
    result = await model.generate_structured_output(
        [UserMsg(name="medical-history-parser", content=prompt)],
        structured_model=MedicalHistoryOutput,
    )
    parsed = MedicalHistoryOutput.model_validate(result.content)
    if any(item.evidence not in message for item in parsed.items):
        raise ValueError("Medical-history parser evidence must be copied from the user's message")
    return parsed


def concern_candidate(item: HealthConcernItem, stage: str) -> dict[str, Any]:
    return {
        "id": f"fact-{uuid4().hex}",
        "type": "symptom",
        "stage": stage,
        "topic": item.dimension,
        "value": {
            "dimension": item.dimension,
            "concern": item.concern,
            "duration": item.duration,
        },
        "evidence": {"excerpt": item.evidence},
        "audit": {"userAnswer": item.evidence},
    }


def lifestyle_candidate(item: LifestyleItem, stage: str) -> dict[str, Any]:
    return {
        "id": f"fact-{uuid4().hex}",
        "type": "lifestyle_habit",
        "stage": stage,
        "value": {
            "frequency": item.frequency,
            "project": item.project,
            "duration": item.duration,
        },
        "evidence": {"excerpt": item.evidence},
    }
