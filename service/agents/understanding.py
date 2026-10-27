from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from agentscope.message import UserMsg

from ..data_loader import dimension_data, persona_template
from .model import create_chat_model


class HealthConcernItem(BaseModel):
    dimension: str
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
    dimensions = dimension_data()["dimensions"]
    known_dimensions = ", ".join(item["id"] for item in dimensions if item.get("inQuestionBank"))
    prompt = persona_template("healthConcernParserPrompt", dimensions=known_dimensions, message=message)
    result = await model.generate_structured_output(
        [UserMsg(name="health-concern-parser", content=prompt)],
        structured_model=HealthConcernOutput,
    )
    parsed = HealthConcernOutput.model_validate(result.content)
    allowed_dimensions = {item["id"] for item in dimensions if item.get("inQuestionBank")}
    for item in parsed.items:
        if item.dimension not in allowed_dimensions:
            raise ValueError("Model returned an unknown health dimension")
        if item.evidence not in message:
            item.evidence = message
    known_dimensions = {item.dimension for item in parsed.items}
    parsed.priorityDimensions = list(dict.fromkeys(
        item for item in parsed.priorityDimensions if item in known_dimensions
    )) or list(dict.fromkeys(item.dimension for item in parsed.items))
    return parsed


async def parse_lifestyle(message: str) -> LifestyleOutput:
    model = create_chat_model()
    prompt = persona_template("lifestyleParserPrompt", message=message)
    result = await model.generate_structured_output(
        [UserMsg(name="lifestyle-parser", content=prompt)],
        structured_model=LifestyleOutput,
    )
    parsed = LifestyleOutput.model_validate(result.content)
    for item in parsed.items:
        if item.evidence not in message:
            item.evidence = message
    return parsed


async def parse_medical_history(message: str) -> MedicalHistoryOutput:
    model = create_chat_model()
    prompt = persona_template("medicalParserPrompt", message=message)
    result = await model.generate_structured_output(
        [UserMsg(name="medical-history-parser", content=prompt)],
        structured_model=MedicalHistoryOutput,
    )
    parsed = MedicalHistoryOutput.model_validate(result.content)
    for item in parsed.items:
        if item.evidence not in message:
            item.evidence = message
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
