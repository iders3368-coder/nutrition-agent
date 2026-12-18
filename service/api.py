from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .engines.formal_v4 import stage_skip
from .engines.formal_profile import (
    FormalQuestionBank,
    answer_formal_question,
    apply_extracted_facts,
    create_formal_session,
    decide_optional_diet,
    derived_fields,
    display_value,
    finalize_formal_report,
    grant_formal_consent,
    prefill_explicit_profile,
    reopen_previous_question,
    restore_profile_value,
    set_subject,
    sync_derived_from_text,
    validate_answer,
    write_follow_up_value,
)
from .agents.formal_understanding import (
    clean_transcript, follow_up_rule, interpret_formal_answer, merge_follow_up, resolve_correction,
)
from .settings import profile_debug_enabled
from .data_loader import bundle_data, dimension_data, persona_error, persona_template
from .v3_text_answers import save_v3_structured, save_v3_text as save_v3_text_answer


logger = logging.getLogger(__name__)
CJK = re.compile(r"[\u4e00-\u9fff]")
LEGACY_RETIRED = "旧版评测已下线，请新建会话。"


def _meaningful(value: Any) -> Any:
    """更正比较时忽略「未提及」这类占位，避免把同一份餐次当成两个值。"""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(item, list):
                kept = [str(entry).strip() for entry in item if str(entry).strip() not in ("", "未提及")]
                if kept:
                    cleaned[key] = kept
            elif item not in (None, "", "未提及"):
                cleaned[key] = item
        return cleaned
    if isinstance(value, list):
        return [str(entry).strip() for entry in value if str(entry).strip() not in ("", "未提及")]
    return value


def user_facing_error(exc: Exception) -> str:
    """模型/引擎的技术断言（多为英文）不得原样透给用户。

    中文文案（persona_error）原样返回；英文只记日志，对外给一条统一中文提示。
    """
    text = str(exc)
    if CJK.search(text):
        return text
    logger.warning("non-localized error surfaced to user: %s", text)
    return persona_error("modelOutputInvalid")


class ConsentRequest(BaseModel):
    granted: bool


class SubjectRequest(BaseModel):
    kind: Literal["self", "other"]
    displayName: str | None = Field(default=None, max_length=80)


class OptionalDietRequest(BaseModel):
    enabled: bool


class StageSkipRequest(BaseModel):
    stage: str


class AnswerRequest(BaseModel):
    questionId: str
    value: Any = None
    skipped: bool = False


class ReviewRequest(BaseModel):
    revision: str


class ReopenRequest(BaseModel):
    questionId: str


class AgentMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    draftQuestionId: str | None = None
    draftValue: Any = None


class TranscriptRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ExternalInputRequest(BaseModel):
    modality: str
    reference: str = Field(min_length=1)
    transcript: str | None = None
    details: dict[str, Any] | None = None


def create_assessment_router(repository, formal_bank: FormalQuestionBank | None = None) -> APIRouter:
    if formal_bank is None:
        from .settings import formal_question_bank_path
        formal_bank = FormalQuestionBank.load(formal_question_bank_path())
    # This serializes one session inside one Python process. Cross-worker and
    # multi-instance consistency still requires a database transaction/CAS or
    # a distributed lock in the persistence layer.
    session_locks: WeakValueDictionary[tuple[str, str], asyncio.Lock] = WeakValueDictionary()

    def session_lock(user_id: str, session_id: str) -> asyncio.Lock:
        key = (user_id, session_id)
        lock = session_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            session_locks[key] = lock
        return lock

    async def serialize_session(
        request: Request,
        user_id: str | None = Header(default=None, alias="X-User-ID"),
    ):
        session_id = request.path_params.get("session_id")
        if not session_id or not user_id:
            yield
            return
        async with session_lock(user_id, session_id):
            yield

    router = APIRouter(
        prefix="/api/health/sessions", tags=["assessment"],
        dependencies=[Depends(serialize_session)],
    )

    def is_formal(session: dict[str, Any]) -> bool:
        return session.get("workflow") == "formal_profile_collection"

    def follow_up_response(session: dict[str, Any]) -> dict[str, Any] | None:
        """有待答追问时，先把它当成本轮唯一交互返回，不推进题库。"""
        follow_up = session.get("pendingFollowUp")
        if not follow_up or session.get("status") != "collecting":
            return None
        # 追问规则已经下线（药/病/补充剂这类用户明确知道自己情况的题）：不再补问
        # 但「这句太笼统」的澄清追问不属于枚举追问，要保留
        if follow_up.get("ruleBased", True) and follow_up_rule(follow_up.get("questionId", "")) is None:
            session.pop("pendingFollowUp", None)
            return None
        return {
            "type": "follow_up", "stage": session.get("stage"),
            "question": {
                "id": f"followup-{follow_up['questionId']}", "text": follow_up["question"],
                "answerType": "short_text", "required": False,
            },
            "skip": {"allowed": True},
        }

    async def formal_response(user_id: str, session: dict[str, Any]) -> dict[str, Any]:
        """Advance only deterministic formal states. No agent/SOP is involved here."""
        formal_bank.profile_library(session)
        if session.get('status') == 'report_ready' and session.get('reports'):
            return {'type': 'report_ready', 'stage': 'report', 'report': session['reports'][-1]}
        if session.get("status") == "subject_pending":
            return {"type": "subject_required", "stage": "subject"}
        if session.get("status") == "consent_pending":
            return {
                "type": "consent_required", "stage": "basic_info",
                "question": formal_bank.public_question(formal_bank.question("FQ-001"), session),
            }
        if session.get("status") != "collecting":
            return {"type": "blocked", "stage": "stopped", "stopReason": session.get("stopReason")}
        conflict = session.get('pendingAnswerConflict')
        if conflict:
            return {'type': 'answer_conflict', 'stage': session.get('stage'), 'conflict': conflict}
        correction = session.get("pendingCorrection")
        if correction and _meaningful(correction.get("previous")) == _meaningful(correction.get("proposed")):
            # 只差「未提及」这类占位，不构成需要用户确认的更正
            session.pop("pendingCorrection", None)
            correction = None
        if correction:
            return {
                "type": "follow_up", "stage": session.get("stage"),
                "question": {
                    "id": f"correction-{correction['field']}",
                    "text": persona_template(
                        "formalCorrectionAsk", label=correction["label"],
                        previous=display_value(correction["previous"]),
                        proposed=display_value(correction["proposed"]),
                    ),
                    "answerType": "short_text", "required": False,
                },
                "skip": {"allowed": False},
            }
        follow_up = follow_up_response(session)
        if follow_up is not None:
            return follow_up
        question = formal_bank.next_question(session)
        if formal_bank.data.get('runtimePolicy') != 'v4' and question is None and formal_bank.required_complete(session) and session.get('optionalDietDecision') is None:
            decide_optional_diet(session, formal_bank, True)
            question = formal_bank.next_question(session)
        if question:
            await repository.save(user_id, session)
            return {"type": "question", "stage": question["stage"], "question": question,
                    "skip": {"allowed": not question["required"]},
                    **({"stageSkip": stage_skip(formal_bank, session, question)}
                       if formal_bank.data.get('runtimePolicy') == 'v4' else {})}
        if formal_bank.data.get('runtimePolicy') in ('v3', 'v4') and formal_bank.required_complete(session):
            # 题库答完直接出报告：不再让用户额外确认一遍档案，也不再展示待复核提示。
            snapshot = formal_bank.profile_library(session)
            session['confirmedProfileRevision'] = snapshot['revision']
            report = finalize_formal_report(session, formal_bank)
            if report:
                await repository.save(user_id, session)
                await repository.index_report(user_id, session)
                return {"type": "report_ready", "stage": "report", "report": report}
        report = finalize_formal_report(session, formal_bank)
        if report:
            await repository.save(user_id, session)
            await repository.index_report(user_id, session)
            return {"type": "report_ready", "stage": "report", "report": report}
        if session.get("status") == "report_ready" and session.get("reports"):
            return {"type": "report_ready", "stage": "report", "report": session["reports"][-1]}
        raise HTTPException(409, persona_error("requiredQuestionsPending"))

    def parse_formal_text(session: dict[str, Any], message: str) -> tuple[str, Any]:
        question = formal_bank.next_question(session)
        if question is None:
            raise ValueError("当前没有可通过文本填写的问题。")
        raw = message.strip()
        kind = question["answerType"]
        if kind == "short_text":
            return question["id"], raw
        if kind == "number":
            matched = re.search(r"\d+(?:\.\d+)?", raw)
            if not matched:
                raise ValueError("请直接说出当前题目的数字答案。")
            value = float(matched.group(0))
            return question["id"], int(value) if value.is_integer() else value
        if kind in {"single_choice", "multi_choice"}:
            options = question.get("options", [])
            normalized = raw.lower().replace(" ", "")
            if kind == "single_choice":
                matches = [item["value"] for item in options if normalized in {
                    str(item["value"]).lower().replace(" ", ""),
                    str(item.get("label", "")).lower().replace(" ", ""),
                }]
                if len(matches) == 1:
                    return question["id"], matches[0]
            else:
                parts = [part.strip().lower().replace(" ", "") for part in re.split(r"[，,、/；;]", raw) if part.strip()]
                values = []
                for part in parts:
                    matched = [item["value"] for item in options if part in {
                        str(item["value"]).lower().replace(" ", ""),
                        str(item.get("label", "")).lower().replace(" ", ""),
                    }]
                    if len(matched) != 1:
                        values = []
                        break
                    values.append(matched[0])
                if values and len(values) == len(set(values)):
                    return question["id"], values
            raise ValueError("语音或文本内容无法唯一对应当前选项，请使用题目选项填写。")
        if kind == "compound" and question["id"] == ("FQ-009" if formal_bank.data.get('runtimePolicy') in ('v3', 'v4') else "FQ-012"):
            height = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:cm|厘米)", raw, re.IGNORECASE)
            weight = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:kg|公斤|千克)", raw, re.IGNORECASE)
            if height and weight:
                return question["id"], {"height": float(height.group(1)), "weight": float(weight.group(1))}
            weight_jin = re.search(r"(\d{2,3}(?:\.\d+)?)\s*斤", raw)
            if height and weight_jin:
                return question['id'], {'height': float(height.group(1)), 'weight': float(weight_jin.group(1)) / 2}
            # 不带单位也可以：按身高在前、体重在后理解，并用合理区间挡掉明显不是身高体重的数字
            numbers = [float(item) for item in re.findall(r"\d{2,3}(?:\.\d+)?", raw)]
            plausible = [(item) for item in numbers]
            for index in range(len(plausible) - 1):
                height_cm, weight_kg = plausible[index], plausible[index + 1]
                if 120 <= height_cm <= 220 and 30 <= weight_kg <= 200:
                    return question["id"], {"height": height_cm, "weight": weight_kg}
        raise ValueError("当前题包含多个字段，请使用表单补全后提交。")

    def detail_lines(written: list[dict[str, Any]], conflicts: list[dict[str, Any]]) -> list[str]:
        """把「这一句到底记了什么」摊开给用户看，而不是只报字段名。"""
        lines: list[str] = []
        if written:
            lines.append(persona_template(
                "formalRecordedNotice",
                fields="；".join(f"{item['label']}「{display_value(item['value'])}」" for item in written),
            ))
        for item in conflicts:
            key = "formalConflictUpdatedNotice" if item.get("updated") else "formalConflictNotice"
            lines.append(persona_template(
                key, previous=display_value(item["previous"]), proposed=display_value(item["proposed"]),
            ))
        return lines

    async def interpret_and_answer(
        session: dict[str, Any], current: dict[str, Any], message: str,
        trace: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """自由文本/口语化回答：模型只做翻译，落不落档由题库校验决定。

        返回给用户看的提示（None 表示按正常流程记下或已由模型补进档案）。
        """
        allow_other = current.get("stage") != "basic_info"
        try:
            interpretation = await asyncio.wait_for(interpret_formal_answer(formal_bank, session, current, message), timeout=20)
        except Exception as exc:  # 模型不可用时绝不静默写档案
            logger.warning("formal answer interpretation failed: %s", exc)
            raise ValueError(persona_error("formalAnswerUnclear")) from exc
        if trace is not None:
            trace.update({
                "steps": interpretation.thinking,
                "reason": interpretation.reason, "answeredQuestionId": interpretation.answeredQuestionId,
                "offTopic": interpretation.offTopic, "value": interpretation.value,
            })
        session.setdefault("inputs", []).append({
            "id": f"formal-input-{uuid4().hex}", "stage": session.get("stage"), "modality": "text_message",
            "capturedAt": datetime.now(timezone.utc).isoformat(), "transcript": message,
            "interpretation": {
                "answeredQuestionId": interpretation.answeredQuestionId,
                "offTopic": interpretation.offTopic,
                "confidence": interpretation.confidence,
                "reason": interpretation.reason,
            },
        })
        answered = (
            not interpretation.offTopic
            and interpretation.answeredQuestionId == current["id"]
            and interpretation.value is not None
        )
        normalized = None
        if answered:
            question = formal_bank._materialize_question(formal_bank.question(current["id"]), session)
            try:
                normalized = validate_answer(question, interpretation.value, allow_other=allow_other)
            except (TypeError, ValueError):
                answered = False
        if answered:
            # 先落当前题，再写顺带抽取：当前题字段此时已有值，
            # 派生字段合成（三餐 → 饮食描述）也不会回头把这道题变成「被提前填满」
            answer_formal_question(
                session, formal_bank, current["id"], normalized, method="model_answer",
                allow_other=allow_other,
            )
            # 当前题自己的字段已经由答案落档，模型再重复报一次不算冲突
            source = formal_bank.question(current["id"])
            own = set(source.get("profileFields") or [])
            own.update(item.get("profileField") for item in source.get("inputs") or [] if item.get("profileField"))
            extras = [item for item in interpretation.extraFacts if item.field not in own]
            result = apply_extracted_facts(session, formal_bank, extras, message, current["id"])
            rule = follow_up_rule(current["id"])
            own_fields = [field for field in (source.get("profileFields") or []) if field]
            own_field = rule["field"] if rule else (own_fields[0] if len(own_fields) == 1 else None)
            already_asked = current["id"] in (session.get("followUpAsked") or [])
            # 配置了追问方向：按方向补问；没配置：只接受「这句太笼统」的澄清追问
            if interpretation.followUp and own_field and not already_asked \
                    and interpretation.followUpField in (None, own_field) \
                    and not session.get("pendingCorrection"):
                labels = {row["questionId"]: row.get("label", "") for row in formal_bank.data.get("profileTemplate", [])}
                session["pendingFollowUp"] = {
                    "questionId": current["id"], "field": own_field,
                    "label": labels.get(current["id"], own_field),
                    "topic": rule.get("topic", "") if rule else "这句话没说明白，需要补充的关键信息",
                    "question": interpretation.followUp.strip()[:80],
                    "ruleBased": bool(rule),
                    "mergeHint": None if rule else (
                        "把用户补充的关键信息并进已有内容，改写成完整、具体的一句；保留已有的时间和细节"
                    ),
                    "askedAt": datetime.now(timezone.utc).isoformat(),
                }
                session.setdefault("followUpAsked", []).append(current["id"])
            return "\n".join(filter(None, [
                (interpretation.reply or "").strip(),
                *detail_lines(result["written"], result["conflicts"]),
            ])) or None
        # 用户这次说的其实是另一道题：能对上就直接把那道题答了，别丢
        if (not interpretation.offTopic and interpretation.answeredQuestionId
                and interpretation.answeredQuestionId != current["id"]
                and interpretation.value is not None):
            try:
                other = formal_bank.question(interpretation.answeredQuestionId)
                other_question = formal_bank._materialize_question(other, session)
                other_open = other.get("stage") != "basic_info"
                other_value = validate_answer(other_question, interpretation.value, allow_other=other_open)
                answer_formal_question(
                    session, formal_bank, other["id"], other_value, method="model_answer", enforce_current=False,
                    allow_other=other_open,
                )
            except (KeyError, TypeError, ValueError):
                pass
            else:
                own = set(other.get("profileFields") or [])
                own.update(item.get("profileField") for item in other.get("inputs") or [] if item.get("profileField"))
                extras = [item for item in interpretation.extraFacts if item.field not in own]
                result = apply_extracted_facts(session, formal_bank, extras, message, current["id"])
                labels = {row["questionId"]: row.get("label", "") for row in formal_bank.data.get("profileTemplate", [])}
                return "\n".join(filter(None, [
                    persona_template("formalOtherQuestionRecorded", label=labels.get(other["id"], other["id"])),
                    *detail_lines(result["written"], result["conflicts"]),
                ]))
        result = apply_extracted_facts(
                session, formal_bank, interpretation.extraFacts, message, current["id"],
            )
        reason = (interpretation.reason or "").strip().rstrip("。．.!！?？ ")
        if not reason or not CJK.search(reason):
            reason = "它没有对应到本题要问的内容"
        if result["written"]:
            base = persona_template(
                "formalAnswerOffTopicNotice", field=result["written"][0]["label"],
                reason=reason, question=current["text"],
            )
        else:
            base = persona_template("formalAnswerUnrelatedNotice", reason=reason, question=current["text"])
        lines = [base, *detail_lines(result["written"], result["conflicts"])]
        other_option = next(
            (item for item in (current.get("options") or [])
             if re.search(r"请(描述|说明|补充)", str(item.get("label", "")))),
            None,
        )
        if not result["written"] and other_option:
            lines.append(persona_template("formalOtherOptionHint", label=other_option["label"]))
        return "\n".join(lines)

    async def answer_partial_question(
        user_id: str, session: dict[str, Any], current: dict[str, Any],
        partial: dict[str, Any], message: str, trace: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """这题先前只记到一部分：把这次说的并进同一字段，不再整题重问。"""
        session.setdefault("partialQuestions", {}).pop(current["id"], None)
        field = partial.get("field") or ""
        existing = str((session.get("profile") or {}).get(field) or "")
        definition = derived_fields().get(partial.get("sourceField") or "", {})
        notice = None
        try:
            merged = await merge_follow_up(
                field, existing, "、".join(partial.get("missing") or []), message,
                definition.get("mergeHint") or "按「名称（剂量或频率）」并进已有内容，用「；」分隔",
            )
        except Exception as exc:  # 合并失败也不能卡住流程
            logger.warning("formal partial merge failed: %s", exc)
        else:
            if trace is not None:
                trace["steps"] = merged.thinking
            updated = merged.updatedValue.strip()
            if not merged.nothingMore and updated and updated != existing:
                write_follow_up_value(session, formal_bank, current["id"], field, updated, message)
                if definition:
                    sync_derived_from_text(session, partial.get("sourceField") or "", definition, updated)
                notice = persona_template(
                    "formalFollowUpRecordedNotice", label=partial.get("label") or field, value=updated,
                )
        report = finalize_formal_report(session, formal_bank)
        await repository.save(user_id, session)
        if report:
            await repository.index_report(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session), "notice": notice,
                "recorded": True, **({"thinking": trace} if trace else {})}

    async def answer_correction(
        user_id: str, session: dict[str, Any], correction: dict[str, Any], message: str,
        trace: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """覆盖后确认：保留新值，还是改回原值。"""
        decision = None
        try:
            decision = await resolve_correction(
                correction["label"], correction["previous"], correction["proposed"], message,
            )
        except Exception as exc:  # 判不出来就按新值保留，不阻塞
            logger.warning("formal correction resolve failed: %s", exc)
        if decision is not None and trace is not None:
            trace["steps"] = decision.thinking
        notice = None
        if decision is not None and decision.keep == "previous":
            restore_profile_value(session, formal_bank, correction["field"], correction["previous"])
            notice = persona_template("formalCorrectionRestored", previous=display_value(correction["previous"]))
        else:
            chosen = correction["proposed"]
            if decision is not None and decision.value and str(decision.value).strip() != str(correction["proposed"]).strip():
                restore_profile_value(session, formal_bank, correction["field"], decision.value, "model_correction")
                chosen = decision.value
            notice = persona_template("formalCorrectionKept", proposed=display_value(chosen))
        report = finalize_formal_report(session, formal_bank)
        await repository.save(user_id, session)
        if report:
            await repository.index_report(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session),
                "notice": notice, "recorded": True, **({"thinking": trace} if trace else {})}

    async def save_formal_text(
        user_id: str, session: dict[str, Any], message: str,
        trace: dict[str, Any] | None = None,
        draft_question_id: str | None = None, draft_value: Any = None,
    ) -> dict[str, Any]:
        trace = {} if trace is None else trace
        if formal_bank.data.get('runtimePolicy') in ('v3', 'v4'):
            return await save_v3_text_answer(
                user_id, session, message,
                formal_bank=formal_bank, repository=repository,
                formal_response=formal_response, draft_question_id=draft_question_id, draft_value=draft_value,
            )
        correction = session.pop("pendingCorrection", None)
        if correction and session.get("status") == "collecting":
            return await answer_correction(user_id, session, correction, message, trace)
        follow_up = session.pop("pendingFollowUp", None)
        follow_up_notice = None
        handled_follow_up = bool(follow_up and session.get("status") == "collecting")
        follow_up_ok = handled_follow_up
        if handled_follow_up:
            existing = str((session.get("profile") or {}).get(follow_up["field"]) or "")
            try:
                merged = await merge_follow_up(
                    follow_up["field"], existing, follow_up.get("topic", ""), message,
                    follow_up.get("mergeHint") or "按「名称（剂量或频率）」并进已有内容，用「；」分隔",
                )
            except Exception as exc:  # 追问只是增强，合并失败不能卡住主流程
                logger.warning("formal follow-up merge failed: %s", exc)
                follow_up_ok = False
                follow_up_notice = persona_error("formalFollowUpFailed")
            else:
                if trace is not None:
                    trace["steps"] = merged.thinking
                updated = merged.updatedValue.strip()
                if not merged.nothingMore and updated and updated != existing:
                    write_follow_up_value(
                        session, formal_bank, follow_up["questionId"], follow_up["field"], updated, message,
                    )
                    follow_up_notice = persona_template(
                        "formalFollowUpRecordedNotice",
                        label=follow_up.get("label") or follow_up["field"], value=updated,
                    )
        if handled_follow_up:
            # 这句话已经作为追问的回答处理过了，不能再拿去解释成下一题的答案
            report = finalize_formal_report(session, formal_bank)
            await repository.save(user_id, session)
            if report:
                await repository.index_report(user_id, session)
            return {"session": session, "next": await formal_response(user_id, session),
                    "notice": follow_up_notice, "recorded": follow_up_ok,
                    **({"thinking": trace} if trace else {})}
        original = formal_bank.next_question(session)
        if original is None:
            raise ValueError('当前没有可回答的问题。')
        partial = (session.get("partialQuestions") or {}).get(original["id"])
        if partial and session.get("status") == "collecting":
            return await answer_partial_question(user_id, session, original, partial, message, trace)
        extracted: dict[str, Any] = {}
        age = re.search(r"(?:我(?:今年)?|本人|今年|年龄(?:是)?)\s*(\d{1,3})\s*岁", message)
        sex_matches = re.findall(r"(?:我是|性别是|本人是)\s*(男性|男|女性|女)(?:\b|\s|，|。|$)", message)
        height = re.search(r"(?:身高\s*)?(\d{2,3}(?:\.\d+)?)\s*(?:cm|厘米)", message, re.IGNORECASE)
        weight = re.search(r"(?:体重\s*)?(\d{2,3}(?:\.\d+)?)\s*(kg|公斤|千克|斤)", message, re.IGNORECASE)
        if age:
            extracted["age"] = int(age.group(1))
        if len(sex_matches) == 1:
            extracted["sex"] = "male" if sex_matches[0] in {"男", "男性"} else "female"
        if height:
            extracted["height_cm"] = float(height.group(1))
        if weight:
            extracted["weight_kg"] = float(weight.group(1)) / (2 if weight.group(2) == '斤' else 1)
        if extracted:
            session = prefill_explicit_profile(session, formal_bank, extracted)
        notice = None
        answered_now = False
        if session.get("status") == "collecting":
            current = formal_bank.next_question(session)
            if current is not None and current['id'] == original['id']:
                answered = False
                # 选项/数字题先走确定性匹配；自由文本一律交给模型翻译成闭集答案
                if current["answerType"] != "short_text":
                    try:
                        question_id, value = parse_formal_text(session, message)
                    except ValueError:
                        question_id = None
                    else:
                        if question_id == current["id"]:
                            answer_formal_question(session, formal_bank, question_id, value, method="answer")
                            answered = True
                if not answered:
                    notice = await interpret_and_answer(session, current, message, trace=trace)
                answered_now = bool(session.get("answers", {}).get(original["id"])) or answered
        if notice is None:
            notice = follow_up_notice
        report = finalize_formal_report(session, formal_bank)
        await repository.save(user_id, session)
        if report:
            await repository.index_report(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session), "notice": notice,
                "recorded": answered_now, **({"thinking": trace} if trace else {})}

    async def load(user_id: str, session_id: str) -> dict[str, Any]:
        session = await repository.get(user_id, session_id)
        if session is None:
            raise HTTPException(404, persona_error("sessionNotFound"))
        if not is_formal(session):
            raise HTTPException(409, LEGACY_RETIRED)
        if session.get("bankVersion") != formal_bank.version:
            raise HTTPException(409, persona_error("sessionVersionMismatch"))
        return session

    @router.post("")
    async def create(user_id: str = Header(alias="X-User-ID")):
        session = create_formal_session(bank_version=formal_bank.version)
        formal_bank.profile_library(session)
        if not await repository.create(user_id, session):
            raise HTTPException(409, persona_error("sessionIdCollision"))
        return session

    @router.get("/history")
    async def history(user_id: str = Header(alias="X-User-ID")):
        try:
            sessions = await repository.list_reports(user_id)
        except sqlite3.Error:
            logger.exception("Unable to read history from profile storage")
            raise HTTPException(503, persona_error("reportHistoryUnavailable")) from None
        groups: dict[str, list[dict[str, Any]]] = {}
        for session in sessions:
            person = (session.get("assessedPerson") or {}).get("displayName") or "我"
            report = (session.get("reports") or [{}])[-1]
            groups.setdefault(person, []).append({
                "sessionId": session["id"], "displayName": person,
                "completedAt": session.get("completedAt"),
                "bankVersion": session.get("bankVersion"),
                "reportId": report.get("id"), "title": "营养评估报告",
            })
        return {"groups": [{"displayName": key, "reports": value} for key, value in groups.items()]}

    @router.get("/history/{session_id}")
    async def history_detail(session_id: str, user_id: str = Header(alias="X-User-ID")):
        try:
            session = await repository.get_report_session(user_id, session_id)
        except sqlite3.Error:
            logger.exception("Unable to read history from profile storage")
            raise HTTPException(503, persona_error("reportHistoryUnavailable")) from None
        if session is None:
            raise HTTPException(404, persona_error("sessionNotFound"))
        return {"sessionId": session_id, "assessedPerson": session.get("assessedPerson"), "report": session["reports"][-1]}

    @router.get("/catalog")
    async def catalog():
        return {
            "dimensions": dimension_data(), "bundles": bundle_data(), "bankVersion": formal_bank.version,
            "stages": (["basic_info", "medical_history", "health_concerns", "lifestyle"]
                       if formal_bank.data.get("runtimePolicy") == "v4" else
                       ["basic_info", "medical_history", "health_concerns", "lifestyle", "optional_diet"]),
            "features": {"profileDebug": profile_debug_enabled()},
        }

    @router.get('/{session_id}/profile')
    async def get_profile_library(session_id: str, user_id: str = Header(alias='X-User-ID')):
        if not profile_debug_enabled():
            raise HTTPException(404, '当前未开放档案调试视图。')
        session = await load(user_id, session_id)
        return formal_bank.profile_library(session)

    @router.get("/{session_id}")
    async def get_session(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        formal_bank.profile_library(session)
        return session

    @router.post("/{session_id}/consent")
    async def consent(session_id: str, request: ConsentRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session = grant_formal_consent(session, request.granted)
            formal_bank.profile_library(session)
        except ValueError as exc:
            raise HTTPException(409, user_facing_error(exc)) from exc
        await repository.save(user_id, session)
        return session

    @router.get("/{session_id}/next-question")
    async def next_question(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        return await formal_response(user_id, session)

    @router.get("/{session_id}/stage-options")
    async def stage_options(session_id: str, user_id: str = Header(alias="X-User-ID")):
        """「请提供一些选项」按钮：只读地返回当前未答的题，不推进题库。"""
        session = await load(user_id, session_id)
        question = formal_bank.next_question(session)
        return {"stage": session.get("stage"), "questions": [question] if question else []}

    @router.post("/{session_id}/skip-stage-optionals")
    async def skip_stage_optionals(session_id: str, request: StageSkipRequest | None = None,
                                   user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        current = formal_bank.next_question(session)
        offer = stage_skip(formal_bank, session, current) if formal_bank.data.get('runtimePolicy') == 'v4' else None
        if not offer or request and request.stage != offer["stage"]:
            raise HTTPException(409, "当前阶段还有必答题，或没有可跳过的选填题。")
        for question_id in offer['questionIds']:
            answer_formal_question(session, formal_bank, question_id, None, skipped=True)
        await repository.save(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session)}

    @router.post("/{session_id}/resolve-answer-conflict")
    async def resolve_answer_conflict(session_id: str, request: ConsentRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        conflict = session.pop('pendingAnswerConflict', None)
        if not conflict or session.get('status') != 'collecting':
            raise HTTPException(409, '没有待确认的答案变更。')
        question_id = conflict['questionId']
        if request.granted or conflict.get('draft'):
            selected = conflict['proposed'] if request.granted else conflict['previous']
            try:
                answer_formal_question(session, formal_bank, question_id, selected,
                                       method='user_confirmed_correction', enforce_current=False)
            except ValueError as exc:
                raise HTTPException(422, user_facing_error(exc)) from exc
        else:
            session.get('reopenedQuestions', {}).pop(question_id, None)
            session['questionStates'][question_id] = 'answered'
            session.get('v3CandidateAnswers', {}).pop(question_id, None)
            if question_id not in session['answerOrder']:
                session['answerOrder'].append(question_id)
        await repository.save(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session)}

    @router.post("/{session_id}/answers")
    async def save_answer(session_id: str, request: AnswerRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            if formal_bank.data.get('runtimePolicy') in ('v3', 'v4'):
                return await save_v3_structured(
                    user_id, session, request.questionId, request.value, request.skipped,
                    formal_bank=formal_bank, repository=repository,
                    formal_response=formal_response,
                )
            # 非基本信息题允许选项外的自然语言（如「其他：手总是出汗」），与自由文本解释保持一致
            allow_other = formal_bank.question(request.questionId).get("stage") != "basic_info"
            session = answer_formal_question(
                session, formal_bank, request.questionId, request.value, request.skipped,
                allow_other=allow_other,
            )
            report = finalize_formal_report(session, formal_bank)
            await repository.save(user_id, session)
            if report:
                await repository.index_report(user_id, session)
                return {"session": session, "next": {"type": "report_ready", "report": report}}
            return {"session": session, "next": await formal_response(user_id, session)}
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc

    @router.post('/{session_id}/review')
    async def confirm_review(session_id: str, request: ReviewRequest, user_id: str = Header(alias='X-User-ID')):
        session = await load(user_id, session_id)
        if formal_bank.data.get('runtimePolicy') not in ('v3', 'v4') or session.get('status') != 'collecting':
            raise HTTPException(409, persona_error('v3ReviewNotReady'))
        if not formal_bank.required_complete(session) or session.get('optionalDietDecision') is None or (session.get('optionalDietEnabled') and not formal_bank.optional_complete(session)):
            raise HTTPException(409, persona_error('v3ReviewNotReady'))
        snapshot = formal_bank.profile_library(session)
        if request.revision != snapshot['revision']:
            raise HTTPException(409, persona_error('v3ReviewChanged'))
        session['confirmedProfileRevision'] = snapshot['revision']
        report = finalize_formal_report(session, formal_bank)
        await repository.save(user_id, session)
        if not report:
            raise HTTPException(409, persona_error('v3ReviewNotReady'))
        await repository.index_report(user_id, session)
        return {'session': session, 'next': {'type': 'report_ready', 'stage': 'report', 'report': report}}

    @router.post('/{session_id}/reopen')
    async def reopen_selected(session_id: str, request: ReopenRequest, user_id: str = Header(alias='X-User-ID')):
        session = await load(user_id, session_id)
        from .engines.formal_v3 import active_numbers
        if formal_bank.data.get('runtimePolicy') not in ('v3', 'v4') or session.get('status') != 'collecting':
            raise HTTPException(409, persona_error('v3SessionNotCollecting'))
        if session.get('pendingAnswerConflict'):
            raise HTTPException(409, '请先确认待处理的答案变更。')
        legacy_optional = [27, 28, 29] if formal_bank.data.get('runtimePolicy') == 'v3' else []
        allowed = active_numbers(formal_bank, session) + legacy_optional
        q = formal_bank._by_id.get(request.questionId)
        if not q or q['sourceNumber'] not in allowed:
            raise HTTPException(422, persona_error('v3AnswerCurrent'))
        session.setdefault('reopenedQuestions', {})[request.questionId] = True
        session['personalizedInsights'] = [
            item for item in session.get('personalizedInsights', [])
            if request.questionId not in item.get('sourceQuestionIds', [])
        ]
        session['questionStates'].pop(request.questionId, None)
        session.pop('confirmedProfileRevision', None)
        await repository.save(user_id, session)
        return {'session': session, 'next': await formal_response(user_id, session)}

    @router.post("/{session_id}/inputs")
    async def external_input(session_id: str, request: ExternalInputRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if request.modality != "voice_input" or not request.transcript:
            raise HTTPException(409, "正式评测仅支持将语音转写后回答当前题目。")
        try:
            return await save_formal_text(user_id, session, request.transcript)
        except ValueError as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc

    @router.post("/{session_id}/back")
    async def back_to_previous(session_id: str, user_id: str = Header(alias="X-User-ID")):
        """返回上一题：把那道题重新打开，重新作答会覆盖原来的记录。"""
        session = await load(user_id, session_id)
        if session.get('pendingAnswerConflict'):
            raise HTTPException(409, '请先确认待处理的答案变更。')
        try:
            question_id = reopen_previous_question(session, formal_bank)
        except ValueError as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc
        await repository.save(user_id, session)
        return {
            "session": session, "reopened": question_id,
            "next": await formal_response(user_id, session),
            "notice": persona_template("formalReopenedNotice"),
        }

    @router.post("/{session_id}/transcripts")
    async def cleanup_transcript(session_id: str, request: TranscriptRequest, user_id: str = Header(alias="X-User-ID")):
        """语音转写先整理再提交；模型不可用时原样返回，不挡用户。"""
        await load(user_id, session_id)
        try:
            cleaned = await clean_transcript(request.text)
        except Exception as exc:
            logger.warning("voice cleanup failed: %s", exc)
            return {"text": request.text}
        return {"text": cleaned or request.text}

    @router.post("/{session_id}/messages")
    async def message_agent(session_id: str, request: AgentMessageRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            return await save_formal_text(user_id, session, request.message, draft_question_id=request.draftQuestionId, draft_value=request.draftValue)
        except ValueError as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc

    @router.post("/{session_id}/reports")
    async def generate_report(session_id: str, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if session["status"] != "report_ready" or not session["reports"]:
            raise HTTPException(409, persona_error("reportNotReady"))
        return {"session": session, "report": session["reports"][-1]}

    @router.post("/{session_id}/subject")
    async def subject(session_id: str, request: SubjectRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        try:
            session = set_subject(session, request.kind, request.displayName)
        except ValueError as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc
        await repository.save(user_id, session)
        return {"session": session, "next": await formal_response(user_id, session)}

    @router.post("/{session_id}/optional-diet")
    async def optional_diet(session_id: str, request: OptionalDietRequest, user_id: str = Header(alias="X-User-ID")):
        session = await load(user_id, session_id)
        if formal_bank.data.get('runtimePolicy') == 'v4':
            raise HTTPException(409, '请使用当前阶段的选填跳过操作。')
        try:
            session = decide_optional_diet(session, formal_bank, request.enabled)
            report = finalize_formal_report(session, formal_bank)
        except ValueError as exc:
            raise HTTPException(422, user_facing_error(exc)) from exc
        await repository.save(user_id, session)
        if report:
            await repository.index_report(user_id, session)
            return {"session": session, "next": {"type": "report_ready", "report": report}}
        return {"session": session, "next": await formal_response(user_id, session)}

    return router
