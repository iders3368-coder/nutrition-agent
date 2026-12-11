"""正式评测的「自然语言 → 题目答案」解释器。

与 agents/semantic.py 同一条原则：模型只负责判断「这句话在说什么、对应哪个
术语或哪道题」，能不能落档、落成什么结构，仍由题库的确定性校验决定。所以
这里的产物一律要被 _validate_and_normalize 再过一遍，模型给错就是错，不写档案。
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any

from agentscope.message import UserMsg
from pydantic import BaseModel

from ..data_loader import load_data_file, persona_template
from ..engines.formal_profile import FormalQuestionBank, display_value
from .model import create_chat_model

LOGGER = logging.getLogger(__name__)
_CJK = re.compile(r"[\u4e00-\u9fff]")


class ExtractedField(BaseModel):
    # 不设默认值：带默认值的字段会被结构化输出省略，模型就再也不吐 extraFacts 了
    field: str
    value: str | list[str] | float | dict[str, list[str]] | None
    evidence: str


class FormalAnswer(BaseModel):
    thinking: list[str]
    answeredQuestionId: str | None
    offTopic: bool
    reason: str
    value: str | list[str] | float | dict[str, list[str]] | None
    extraFacts: list[ExtractedField]
    confidence: str
    followUp: str | None
    followUpField: str | None
    reply: str


class FollowUpMerge(BaseModel):
    thinking: list[str]
    updatedValue: str
    nothingMore: bool


class CorrectionDecision(BaseModel):
    thinking: list[str]
    keep: str
    value: str | None
    reason: str


class Transcript(BaseModel):
    text: str


def _display(value: Any) -> str:
    return display_value(value)


def derived_fields() -> dict[str, dict[str, Any]]:
    return load_data_file("formal_fields.json").get("derivedFields") or {}


def follow_up_rule(question_id: str) -> dict[str, Any] | None:
    return (load_data_file("formal_fields.json").get("followUps") or {}).get(question_id)


def _options(question: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"value": item["value"], "label": item["label"], **({"group": item["group"]} if item.get("group") else {})}
        for item in question.get("options", [])
    ]


def pending_fields(bank: FormalQuestionBank, session: dict[str, Any]) -> list[dict[str, Any]]:
    """列出模型可以写的档案字段；已填的带上 current，用户说了不同内容才写。

    不只要未填字段：只列空字段时，模型看不见档案里已有的值，
    用户后面纠正「其实我在吃二甲双胍」就永远落不了地。
    """
    labels = {row["questionId"]: row.get("label", "") for row in bank.data.get("profileTemplate", [])}
    profile = session.get("profile") or {}
    derived = derived_fields()
    pending: list[dict[str, Any]] = []
    for question in bank.questions:
        if question["sourceNumber"] == 1:
            continue
        if question["stage"] == "optional_diet" and not session.get("optionalDietEnabled"):
            continue
        if not bank.applies(question, session):
            continue
        materialized = bank._materialize_question(question, session)
        if materialized["answerType"] == "compound":
            for field in materialized.get("inputs", []):
                key = field.get("profileField")
                if not key:
                    continue
                entry = {
                    "questionId": question["id"], "field": key,
                    "label": field.get("label") or labels.get(question["id"], key),
                    "type": field["type"],
                }
                if profile.get(key) not in (None, "", []):
                    entry["current"] = display_value(profile[key])
                pending.append(entry)
            continue
        for key in materialized.get("profileFields", []):
            entry = {
                "questionId": question["id"], "field": key,
                "label": labels.get(question["id"], key),
                "type": materialized["answerType"],
            }
            if materialized["answerType"] == "short_text":
                # 自由文本题只给字段名容易认错（“手术史”和“重大手术筛查”都像），补一句题干
                entry["hint"] = str(materialized.get("text", ""))[:60]
            if profile.get(key) not in (None, "", []):
                entry["current"] = display_value(profile[key])
            pending.append(entry)
    for key, definition in derived.items():
        entry = {
            "questionId": definition.get("sourceQuestionId", ""), "field": key,
            "label": definition.get("label", key), "type": definition.get("type", "object"),
            "keys": definition.get("keys") or [],
        }
        if profile.get(key) not in (None, "", []):
            entry["current"] = display_value(profile[key])
        pending.append(entry)
    return pending


def _options_policy(question: dict[str, Any]) -> str:
    """基本信息与安全相关题仍然只能选项；其余题目允许用户用自己的话说。"""
    if question.get("stage") == "basic_info":
        policy = "必须从给定的选项里选。这是基本信息或安全相关题，不接受选项外的回答。"
    else:
        policy = (
            "可选可自由输入。选项只是快捷项：先尽量把用户的话归到最接近的选项；"
            "如果用户说的是选项里没有的具体情况，value 直接写用户原话规范化后的短句，"
            "不要硬套选项，也不要因此判成跑题。"
        )
    groups: dict[str, list[str]] = {}
    for item in question.get("options", []):
        if item.get("group"):
            groups.setdefault(item["group"], []).append(str(item["value"]))
    if groups:
        conflicts = "；".join("、".join(members) for members in groups.values())
        policy += f"同一 group 的选项互斥（{conflicts}），即使多选也只能留一个，取用户更明确的那个。"
    return policy


def _answer_prompt(
    bank: FormalQuestionBank, session: dict[str, Any], question: dict[str, Any], message: str,
) -> tuple[dict[str, Any], str]:
    materialized = bank._materialize_question(question, session)
    rule = follow_up_rule(materialized["id"])
    already_asked = materialized["id"] in (session.get("followUpAsked") or [])
    prompt = persona_template(
        "formalAnswerPrompt",
        questionId=materialized["id"],
        questionText=materialized.get("text", ""),
        answerType=materialized["answerType"],
        options=json.dumps(_options(materialized), ensure_ascii=False),
        optionsPolicy=_options_policy(materialized),
        followUpTopic="无" if not rule or already_asked else rule.get("topic", "无"),
        pendingFields=json.dumps(pending_fields(bank, session), ensure_ascii=False),
        message=message,
    )
    return materialized, prompt


async def interpret_formal_answer(
    bank: FormalQuestionBank, session: dict[str, Any], question: dict[str, Any], message: str,
) -> FormalAnswer:
    _, prompt = _answer_prompt(bank, session, question, message)
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="formal-answer-interpreter", content=prompt)],
        structured_model=FormalAnswer,
    )
    data = dict(result.content)
    data["thinking"] = _clean_steps(data.get("thinking"))
    return FormalAnswer.model_validate(data)


def _clean_steps(value: Any) -> list[str]:
    """思考链只留中文短句，最多 5 步；英文步骤直接丢掉，不让它上界面。"""
    steps = value if isinstance(value, list) else []
    result = []
    for item in steps:
        text = str(item or "").strip()
        if text and _CJK.search(text):
            result.append(text[:80])
    return result[:5]


async def merge_follow_up(
    field: str, current_value: str, topic: str, message: str,
    merge_hint: str = "按「名称（剂量或频率）」并进已有内容，用「；」分隔",
) -> FollowUpMerge:
    """把追问的回答并回同一个字段；只做合并，不新增字段。"""
    prompt = persona_template(
        "formalFollowUpPrompt", field=field, currentValue=current_value,
        topic=topic, message=message, mergeHint=merge_hint,
    )
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="formal-follow-up-merger", content=prompt)],
        structured_model=FollowUpMerge,
    )
    data = dict(result.content)
    data["thinking"] = _clean_steps(data.get("thinking"))
    return FollowUpMerge.model_validate(data)


async def resolve_correction(
    label: str, previous: Any, proposed: Any, message: str,
) -> CorrectionDecision:
    """覆盖了档案之后，确认用户要保留新值还是改回原值。"""
    prompt = persona_template(
        "formalCorrectionPrompt", label=label, previous=display_value(previous),
        proposed=display_value(proposed), message=message,
    )
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="formal-correction-resolver", content=prompt)],
        structured_model=CorrectionDecision,
    )
    data = dict(result.content)
    data["thinking"] = _clean_steps(data.get("thinking"))
    return CorrectionDecision.model_validate(data)


_CN_NUMBERS = {
    "一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5",
    "六": "6", "七": "7", "八": "8", "九": "9", "十": "10", "半": "0.5",
}
_DOSE = re.compile(
    r"(?P<number>\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)\s*"
    r"(?P<unit>粒|片|颗|袋|包|瓶|支|勺|杯|丸|滴|喷|次|单位|毫克|毫升|克|斤|公斤|kg|mg|ml|iu|g)",
    re.IGNORECASE,
)


def _dose_key(match: re.Match) -> str:
    number = re.sub(r"\s+", "", match.group("number"))
    if len(number) == 1 and number in _CN_NUMBERS:
        number = _CN_NUMBERS[number]
    return f"{number}{match.group('unit').lower()}"


def _dose_counter(text: str) -> Counter:
    """按「数字 + 单位」统计剂量条目。

    识别结果会把同一句反复吐出来（口吃、边说边补），所以先去掉重复的分句，
    再丢掉被别的分句完整包含的残句，否则「早上一粒」会被算成两条。
    """
    clauses: list[str] = []
    for clause in re.split(r"[，,。.；;、！!？?\n]+", text or ""):
        condensed = re.sub(r"\s+", "", clause)
        if condensed and condensed not in clauses:
            clauses.append(condensed)
    clauses = [
        clause for clause in clauses
        if not any(clause != other and clause in other for other in clauses)
    ]
    counter: Counter = Counter()
    for clause in clauses:
        for match in _DOSE.finditer(clause):
            counter[_dose_key(match)] += 1
    return counter


def _dropped_dose(raw: str, cleaned: str) -> bool:
    """整理后的剂量条目比原文少，说明模型把几条并成了一条，不能当用户说的用。"""
    before, after = _dose_counter(raw), _dose_counter(cleaned)
    return any(after[key] < count for key, count in before.items())


async def clean_transcript(text: str) -> str:
    """语音转写先整理一遍再提交：去语气词、补标点，不改事实。"""
    prompt = persona_template("voiceCleanupPrompt", text=text)
    result = await create_chat_model().generate_structured_output(
        [UserMsg(name="voice-transcript-cleaner", content=prompt)],
        structured_model=Transcript,
    )
    cleaned = Transcript.model_validate(result.content).text.strip()
    if cleaned and _dropped_dose(text, cleaned):
        # 模型把「早上一粒鱼油、晚上一粒维生素B」并成「早晚一粒维生素B」这类丢条目的情况，
        # 宁可用原文，也不能把少了一条的内容当成用户说的。
        LOGGER.warning("voice cleanup lost a dose entry, falling back to raw transcript")
        return text.strip()
    return cleaned
