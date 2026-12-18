from __future__ import annotations

import json
import re
import math
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..data_loader import load_data_file, persona_template
from .recommendation import recommend_particles
from .report import build_report_shell
from .risk import assess_risk_dimensions, assess_risks
from .profile_library import profile_library, question_values, record_profile_values


FORMAL_SCHEMA_VERSION = "2.0.0"
FORMAL_STAGES = ("basic_info", "medical_history", "health_concerns", "lifestyle", "optional_diet")
REQUIRED_STAGES = FORMAL_STAGES[:4]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class FormalQuestionBank:
    """The deterministic runner for the reviewed Sheet2 question bank.

    The workbook compiler owns the content.  This class only evaluates the
    compiled conditions, validates submitted values, and writes the Sheet1
    profile projection kept in a session.
    """

    is_formal = True

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self._questions = sorted(data["questions"], key=lambda item: item["sequence"])
        self._by_id = {item["id"]: item for item in self._questions}
        if len(self._by_id) != len(self._questions):
            raise ValueError("Formal question bank contains duplicate IDs")

    @classmethod
    def load(cls, path: Path) -> "FormalQuestionBank":
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schemaVersion") != FORMAL_SCHEMA_VERSION:
            raise ValueError("Unsupported formal question bank schema")
        if not data.get("bankVersion") or not isinstance(data.get("questions"), list):
            raise ValueError("Formal question bank is missing required metadata")
        bank = cls(data)
        numbers = [item.get("sourceNumber") for item in bank.questions]
        sequences = [item.get("sequence") for item in bank.questions]
        if (not numbers or any(type(n) is not int or n < 1 for n in numbers)
                or len(set(numbers)) != len(numbers) or 1 not in numbers
                or any(type(n) is not int or n < 1 for n in sequences)
                or len(set(sequences)) != len(sequences)
                or any(not q.get('stage') or not q.get('text') or not q.get('answerType')
                       or type(q.get('required')) is not bool for q in bank.questions)):
            raise ValueError("Formal question bank contains invalid question metadata")
        return bank

    @property
    def version(self) -> str:
        return self.data["bankVersion"]

    @property
    def questions(self) -> list[dict[str, Any]]:
        return self._questions

    def question(self, question_id: str) -> dict[str, Any]:
        return self._by_id[question_id]

    def profile_library(self, session: dict[str, Any]) -> dict[str, Any]:
        library = profile_library(self, session)
        session['profileLibrary'] = library
        return library

    def public_question(self, question: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
        materialized = self._materialize_question(question, session)
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            candidate = (session.get('v3CandidateAnswers') or {}).get(question['id'])
            follow_up = (session.get('v3FollowUps') or {}).get(question['id'])
            if candidate:
                materialized['candidateAnswer'] = deepcopy(candidate)
                materialized['candidateStatus'] = 'awaiting_confirmation'
            if follow_up and not (self.data.get('runtimePolicy') == 'v4' and question['sourceNumber'] == 21):
                materialized['text'] = follow_up
            return self._strip_internal_fields(materialized)
        partial = (session.get("partialQuestions") or {}).get(question["id"])
        if partial:
            # 已经记下一部分：把已记的复述出来，只问缺的那一段
            materialized["text"] = persona_template(
                "formalPartialAsk",
                known="、".join(partial.get("known") or []) or "部分内容",
                missing="、".join(partial.get("missing") or []) or "剩余内容",
            )
        if materialized['answerType'] == 'compound':
            known = materialized.get('prefilledAnswer', {})
            if not (self.data.get('runtimePolicy') in ('v3', 'v4') and materialized['id'] in session.get('reopenedQuestions', {})):
                materialized['inputs'] = [field for field in materialized['inputs'] if field['key'] not in known]
            if materialized['id'] == 'FQ-033' and 'concerns' in known:
                materialized['text'] = '睡眠困扰已记录。您通常每晚睡多长时间？'
        for key in ("sourceReference", "safety", "profileFields", "reportFields", "reuseRules", "sourceMetadata"):
            materialized.pop(key, None)
        return materialized

    @staticmethod
    def _strip_internal_fields(materialized):
        for key in ("sourceReference", "safety", "profileFields", "reportFields", "reuseRules", "sourceMetadata"):
            materialized.pop(key, None)
        return materialized

    def _materialize_question(self, question: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            from .formal_v3 import materialize
            return materialize(self, question, session)
        materialized = deepcopy(question)
        variants = materialized.pop("answerVariants", [])
        for variant in variants:
            if self._conditions_match(variant.get("when", []), session):
                materialized.update({key: value for key, value in variant.items() if key != "when"})
                break
        if materialized['answerType'] == 'compound':
            profile = session.get('profile', {})
            materialized['prefilledAnswer'] = {
                field['key']: deepcopy(profile[field['profileField']])
                for field in materialized.get('inputs', [])
                if field.get('profileField') in profile and profile[field['profileField']] not in (None, '', [])
            }
        return materialized

    def next_question(self, session: dict[str, Any]) -> dict[str, Any] | None:
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            from .formal_v3 import next_question
            return next_question(self, session)
        self.profile_library(session)
        if session.get("status") != "collecting":
            return None
        for question in self.questions:
            if question["sourceNumber"] == 1:
                continue
            if question["stage"] == "optional_diet" and not session.get("optionalDietEnabled"):
                continue
            if not self.prerequisites_complete(question, session):
                continue
            if not self.applies(question, session):
                self._mark_not_applicable(session, question)
                continue
            if self.is_complete(question, session):
                self._mark_answered_by_profile(session, question)
                continue
            if question.get("required", False) or question["stage"] == "optional_diet":
                self.profile_library(session)
                return self.public_question(question, session)
        self.profile_library(session)
        return None

    def required_complete(self, session: dict[str, Any]) -> bool:
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            from .formal_v3 import required_complete
            return required_complete(self, session)
        for question in self.questions:
            if question["sourceNumber"] == 1 or not question.get("required", False):
                continue
            if not self.prerequisites_complete(question, session):
                return False
            if not self.applies(question, session):
                self._mark_not_applicable(session, question)
                continue
            if not self.is_complete(question, session):
                return False
        return True

    def prerequisites_complete(self, question: dict[str, Any], session: dict[str, Any]) -> bool:
        return all(self.is_complete(self.question(qid), session) for qid in question.get('dependsOn', []))

    def applies(self, question: dict[str, Any], session: dict[str, Any]) -> bool:
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            from .formal_v3 import active_numbers
            legacy_optional = [27, 28, 29] if self.data.get('runtimePolicy') == 'v3' else []
            return question['sourceNumber'] in [1, *active_numbers(self, session), *legacy_optional]
        if not self._conditions_match(question.get("showIf", []), session):
            return False
        variants = question.get("answerVariants", [])
        return not variants or any(self._conditions_match(variant.get("when", []), session) for variant in variants)

    def optional_complete(self, session: dict[str, Any]) -> bool:
        if self.data.get('runtimePolicy') == 'v4':
            return self.required_complete(session)
        if self.data.get('runtimePolicy') == 'v3':
            return all(self.is_complete(self.question(f'FQ-{n:03d}'), session) for n in (27, 28, 29))
        optional = [question for question in self.questions if question["stage"] == "optional_diet"]
        return all(self.is_complete(question, session) for question in optional)

    def is_complete(self, question: dict[str, Any], session: dict[str, Any]) -> bool:
        if self.data.get('runtimePolicy') in ('v3', 'v4'):
            from .formal_v3 import complete
            return complete(self, session, question)
        state = (session.get("questionStates") or {}).get(question["id"])
        if state in {"not_applicable", "skipped", "answered_by_profile"}:
            return True
        if question["id"] in (session.get("partialQuestions") or {}):
            # 只记到一半：字段有值，但这题还得再问缺的那段
            return False
        if question["id"] in (session.get("reopenedQuestions") or {}):
            # 用户按了「返回上一题」：这题重新待答，重新作答会覆盖档案
            return False
        fields = question.get("profileFields") or []
        profile = session.get("profile") or {}
        materialized = self._materialize_question(question, session)
        if materialized['answerType'] == 'compound':
            known = materialized.get('prefilledAnswer', {})
            return bool(known) and all(
                field['key'] in known or not field.get('required', True)
                or field.get('requiredWhen') and known.get(field['requiredWhen']['field']) not in field['requiredWhen']['values']
                for field in materialized.get('inputs', [])
            )
        fields = materialized.get('profileFields') or []
        return bool(fields) and all(profile.get(field) not in (None, "") for field in fields)

    def _mark_answered_by_profile(self, session: dict[str, Any], question: dict[str, Any]) -> None:
        """档案里已经有这题的答案（模型顺带抽取/对话预填）时留一条证据，说明为什么没再问。"""
        states = session.setdefault("questionStates", {})
        if states.get(question["id"]):
            return
        fields = question.get("profileFields") or []
        profile = session.get("profile") or {}
        evidence = session.get("profileEvidence") or {}
        if not fields or not all(profile.get(field) not in (None, "", []) for field in fields):
            return
        if not any((evidence.get(field) or {}).get("method") == "model_extraction" for field in fields):
            return
        states[question["id"]] = "answered_by_profile"
        session.setdefault("events", []).append({
            "id": str(uuid4()), "type": "FORMAL_QUESTION_COVERED_BY_PROFILE",
            "payload": {"questionId": question["id"]}, "createdAt": now_iso(),
        })

    def _mark_not_applicable(self, session: dict[str, Any], question: dict[str, Any]) -> None:
        states = session.setdefault("questionStates", {})
        if question["id"] not in states:
            states[question["id"]] = "not_applicable"
            session.setdefault("events", []).append({
                "id": str(uuid4()), "type": "FORMAL_QUESTION_NOT_APPLICABLE",
                "payload": {"questionId": question["id"]}, "createdAt": now_iso(),
            })

    @staticmethod
    def _conditions_match(conditions: list[dict[str, Any]], session: dict[str, Any]) -> bool:
        profile = session.get("profile") or {}
        answers = session.get("answers") or {}
        for condition in conditions:
            if "anyOf" in condition:
                if not any(
                    FormalQuestionBank._conditions_match(group, session)
                    for group in condition["anyOf"]
                ):
                    return False
                continue
            source = profile if condition.get("source", "profile") == "profile" else answers
            actual = source.get(condition["field"])
            operator = condition.get("operator", "equals")
            expected = condition.get("value")
            if operator == "equals" and actual != expected:
                return False
            if operator == "not_equals" and actual == expected:
                return False
            if operator == "in" and actual not in expected:
                return False
            if operator == "contains" and (not isinstance(actual, (list, tuple, set)) or expected not in actual):
                return False
            if operator == "not_contains" and isinstance(actual, (list, tuple, set)) and expected in actual:
                return False
            if operator == "gte" and (not isinstance(actual, (int, float)) or actual < expected):
                return False
            if operator == "lte" and (not isinstance(actual, (int, float)) or actual > expected):
                return False
            if operator == "lt" and (not isinstance(actual, (int, float)) or actual >= expected):
                return False
        return True


def create_formal_session(bank_version: str, session_id: str | None = None) -> dict[str, Any]:
    return {
        "id": session_id or str(uuid4()), "bankVersion": bank_version,
        "workflow": "formal_profile_collection", "status": "subject_pending", "stage": "subject",
        "answers": {}, "questionStates": {}, "profile": {}, "facts": [], "events": [], "reports": [],
        "assessedPerson": None, "optionalDietEnabled": False, "optionalDietDecision": None,
        "createdAt": now_iso(),
    }


def set_subject(session: dict[str, Any], kind: str, name: str | None = None) -> dict[str, Any]:
    if session.get("status") != "subject_pending":
        raise ValueError("评测对象已确定，不能重复修改。")
    if kind not in {"self", "other"}:
        raise ValueError("评测对象必须选择自己或他人。")
    display = "我" if kind == "self" else (name or "").strip()
    if kind == "other" and not display:
        raise ValueError("为他人评测时请填写显示名称。")
    session["assessedPerson"] = {"kind": kind, "displayName": display}
    session["status"] = "consent_pending"
    session["stage"] = "basic_info"
    _event(session, "FORMAL_SUBJECT_SET", {"kind": kind, "displayName": display})
    return session


def grant_formal_consent(session: dict[str, Any], granted: bool) -> dict[str, Any]:
    if session.get("status") != "consent_pending":
        raise ValueError("当前不能记录知情同意。")
    record_profile_values(session, {'id': 'FQ-001', 'sourceReference': 'AI营养师问题库!H5'},
                          {'service_consent': 'agreed' if granted else 'declined'}, 'consent')
    session["answers"]["FQ-001"] = "agreed" if granted else "declined"
    session["questionStates"]["FQ-001"] = "answered"
    session["status"] = "collecting" if granted else "consent_declined"
    session["stage"] = "basic_info"
    if not granted:
        session["stopReason"] = {
            "questionId": "FQ-001", "code": "consent_declined",
            "message": "未同意知情同意，不能继续本次评测。",
        }
    _event(session, "FORMAL_CONSENT", {"granted": granted})
    return session


def answer_formal_question(session: dict[str, Any], bank: FormalQuestionBank, question_id: str, value: Any, skipped: bool = False, method: str = "answer", enforce_current: bool = True, allow_other: bool = False) -> dict[str, Any]:
    if bank.data.get('runtimePolicy') in ('v3', 'v4'):
        from .formal_v3 import answer_question
        return answer_question(bank, session, question_id, value, skipped, method, enforce_current)
    if session.get("status") != "collecting":
        raise ValueError("当前评测不可继续作答。")
    if enforce_current:
        expected = bank.next_question(session)
        if expected is None or expected["id"] != question_id:
            raise ValueError("请按当前显示的题目作答。")
    else:
        # 允许回答「这次说的其实是另一道题」：只校验这题本身适不适用，不要求它有轮到自己
        target = bank.question(question_id)
        if not bank.prerequisites_complete(target, session) or not bank.applies(target, session):
            raise ValueError("请按当前显示的题目作答。")
    source_question = bank.question(question_id)
    question = bank._materialize_question(source_question, session)
    if skipped:
        if question.get("required"):
            raise ValueError("这是必填题，不能跳过。")
        session["answers"][question_id] = {"skipped": True}
        session["questionStates"][question_id] = "skipped"
        _event(session, "FORMAL_ANSWER_SKIPPED", {"questionId": question_id})
        return session
    if question['answerType'] == 'compound' and isinstance(value, dict):
        value = {**question.get('prefilledAnswer', {}), **value}
    normalized = _validate_and_normalize(question, value, allow_other=allow_other)
    session["answers"][question_id] = normalized
    session["questionStates"][question_id] = "answered"
    session.setdefault("partialQuestions", {}).pop(question_id, None)
    session.setdefault("reopenedQuestions", {}).pop(question_id, None)
    order = session.setdefault("answerOrder", [])
    if question_id in order:
        order.remove(question_id)
    order.append(question_id)
    # 自由文本答案如果本来就是「餐次：…」的写法，顺手把结构化派生字段也补上，
    # 不依赖模型是否愿意再报一遍
    if isinstance(normalized, str):
        for key, definition in derived_fields().items():
            # 这是本题的答案文本，重新作答应以这次为准，覆盖旧的派生结构
            if definition.get("composeTo") in (question.get("profileFields") or []):
                sync_derived_from_text(session, key, definition, normalized)
    _write_profile(session, question, normalized, method)
    _upsert_fact(session, question, normalized, method)
    _reuse_explicit_answers(session, bank, question, normalized)
    _event(session, "FORMAL_ANSWER_SAVED", {"questionId": question_id})
    _apply_safety_stop(session, question, normalized)
    if session["status"] == "collecting":
        next_item = bank.next_question(session)
        if next_item is not None:
            session["stage"] = next_item["stage"]
    return session


def _reuse_explicit_answers(session: dict[str, Any], bank: FormalQuestionBank, question: dict[str, Any], value: Any) -> None:
    for rule in question.get('reuseRules', []):
        if not isinstance(value, list) or rule['whenContains'] not in value:
            continue
        field = rule['field']
        profile = session.setdefault('profile', {})
        if field in profile:
            continue
        record_profile_values(session, question, {field: rule['value']}, 'explicit_answer_reuse')
        session.setdefault('profileEvidence', {})[field] = {
            'questionId': question['id'], 'sourceReference': question.get('sourceReference'),
            'answer': deepcopy(value), 'method': 'explicit_answer_reuse',
            'recordedAt': now_iso(),
        }
        target = bank._materialize_question(bank.question(rule['targetQuestionId']), session)
        if target['answerType'] != 'compound':
            session['answers'][target['id']] = deepcopy(rule['value'])
            session['questionStates'][target['id']] = 'answered'
            _upsert_fact(session, target, rule['value'])
        _event(session, 'FORMAL_PROFILE_REUSED', {'field': field, 'questionId': question['id'], 'targetQuestionId': target['id']})


def prefill_explicit_profile(session: dict[str, Any], bank: FormalQuestionBank, values: dict[str, Any]) -> dict[str, Any]:
    """Save only explicitly named, unambiguous core profile fields."""
    if session.get("status") != "collecting":
        return session
    profile = session.setdefault("profile", {})
    for key, value in values.items():
        if key in profile and profile[key] != value:
            raise ValueError(f"你提供的{key}与已记录信息不一致，请先回答当前题。")

    fields = {
        "age": ("FQ-002", values.get("age")),
        "sex": ("FQ-003", values.get("sex")),
    }
    for field, (question_id, value) in fields.items():
        if value is None or field in profile:
            continue
        question = bank._materialize_question(bank.question(question_id), session)
        normalized = _validate_and_normalize(question, value)
        record_profile_values(session, question, {field: normalized}, 'explicit_prefill')
        session.setdefault("answers", {})[question_id] = normalized
        session.setdefault("questionStates", {})[question_id] = "answered"
        _upsert_fact(session, question, normalized)
        _event(session, "FORMAL_PROFILE_PREFILLED", {"questionId": question_id})
        _apply_safety_stop(session, question, normalized)
        if session.get("status") != "collecting":
            return session

    if any(key in values for key in ('height_cm', 'weight_kg')):
        question_id = "FQ-012"
        question = bank._materialize_question(bank.question(question_id), session)
        for field in question['inputs']:
            key = field['profileField']
            if key in values:
                record_profile_values(session, question, {key: _validate_and_normalize({**field, 'answerType': field['type']}, values[key])}, 'explicit_prefill')
        if all(key in profile for key in ('height_cm', 'weight_kg')):
            normalized = _validate_and_normalize(question, {'height': profile['height_cm'], 'weight': profile['weight_kg']})
            session.setdefault("answers", {})[question_id] = normalized
            session.setdefault("questionStates", {})[question_id] = "answered"
            _upsert_fact(session, question, normalized)
        _event(session, "FORMAL_PROFILE_PREFILLED", {"questionId": question_id})
    next_question = bank.next_question(session)
    if next_question:
        session["stage"] = next_question["stage"]
    return session


def decide_optional_diet(session: dict[str, Any], bank: FormalQuestionBank, enabled: bool) -> dict[str, Any]:
    if session.get("status") != "collecting" or session.get("pendingAnswerConflict") or not bank.required_complete(session):
        raise ValueError("必填信息尚未完成，暂不能决定是否补充饮食信息。")
    session["optionalDietDecision"] = "enabled" if enabled else "skipped"
    session["optionalDietEnabled"] = enabled
    session["stage"] = "optional_diet" if enabled else "report"
    _event(session, "FORMAL_OPTIONAL_DIET_DECISION", {"enabled": enabled})
    return session


def finalize_formal_report(session: dict[str, Any], bank: FormalQuestionBank) -> dict[str, Any] | None:
    if session.get("status") != "collecting" or session.get("pendingAnswerConflict") or not bank.required_complete(session):
        return None
    if bank.data.get('runtimePolicy') != 'v4' and session.get("optionalDietDecision") is None:
        return None
    if session.get("optionalDietEnabled") and not bank.optional_complete(session):
        return None
    snapshot = deepcopy(bank.profile_library(session))
    if bank.data.get('runtimePolicy') in ('v3', 'v4') and session.get('confirmedProfileRevision') != snapshot['revision']:
        return None
    report_session = deepcopy(session)
    report_session['facts'] = []
    for row in snapshot['rows']:
        if row['status'] not in {'filled', 'partial'}:
            continue
        question = bank._materialize_question(bank.question(row['questionId']), session)
        _upsert_fact(report_session, question, question_values(question, session))
    meals = (session.get('profile') or {}).get('diet_meals')
    if isinstance(meals, dict) and meals:
        # 餐次结构来自模型对自由文本的归一，单独成一条事实，报告与评分可直接消费
        report_session['facts'].append({
            'id': 'formal:diet_meals', 'type': 'diet', 'stage': 'lifestyle', 'status': 'confirmed',
            'topic': 'nutrition', 'value': {'meals': deepcopy(meals)},
            'source': {'questionId': 'FQ-023', 'method': 'model_extraction'},
            'evidence': {'questionId': 'FQ-023'}, 'createdAt': now_iso(), 'confirmedAt': now_iso(),
        })
    facts = report_session['facts']
    risks = assess_risks(facts)
    dimensions = assess_risk_dimensions(facts)
    recommendation = None
    if bank.data.get('runtimePolicy') in ('v3', 'v4'):
        recommendation = recommend_particles(session.get('profile') or {}, snapshot['dimensionScores'])
    report = build_report_shell(report_session, risks, dimensions, recommendation_result=recommendation)
    report['profileSnapshot'] = snapshot
    report['profileSource'] = {'sessionId': session['id'], 'revision': snapshot['revision'], 'source': 'user_profile_library'}
    if bank.data.get('runtimePolicy') in ('v3', 'v4'):
        from .formal_v3 import report_results
        from .v3_report import (build_dimension_status, build_final_report,
                                composite_score, enrich_questionnaire_results)
        results = report_results(bank, session)
        if bank.data.get('runtimePolicy') == 'v3':
            results = enrich_questionnaire_results(results)
        report['questionnaireResults'] = results
        if bank.data.get('runtimePolicy') == 'v4':
            colors = {'high': '#b42318', 'medium': '#945400', 'low': '#16734e'}
            report['riskTable'] = [{**row, 'color': colors[row['level']]}
                                   for row in snapshot['dimensionScores'] if row.get('level') in colors]
        else:
            report['dimensionStatus'] = build_dimension_status(bank, session, results)
            report['finalReport'] = build_final_report(bank, session, snapshot, results, report['dimensionStatus'])
        report['bankVersion'] = bank.version
        report['scoringRuleVersion'] = bank.version
        # V3 用问卷结果表达维度，不再输出旧风险引擎的 16 条空维度。
        report['dimensionRiskMap'] = []
        if bank.data.get('runtimePolicy') == 'v3':
            report['nutritionScore'] = composite_score(results) or {
                "value": 0, "scaleMax": 100, "levelLabel": "信息不足",
                "status": "not_scored", "reason": "本次没有可计分的问卷，暂不计算综合关注分。",
                "matchedRuleIds": [], "reviewStatus": "insufficient_evidence",
            }
        else:
            report.pop('nutritionScore', None)
        if recommendation and recommendation.get('note'):
            report['recommendationNote'] = recommendation['note']
    if bank.data.get('runtimePolicy') not in ('v3', 'v4'):
        report["nutritionScore"] = {
            "value": None, "scaleMax": None, "levelLabel": "",
            "status": "not_scored", "reason": "本题库未配置经审核的营养评分公式，本次不计算综合分。",
            "matchedRuleIds": [], "reviewStatus": "no_approved_scoring_formula",
        }
    session.setdefault("reports", []).append(report)
    session["status"] = "report_ready"
    session["stage"] = "report"
    session["completedAt"] = now_iso()
    _event(session, "FORMAL_REPORT_READY", {"reportId": report["id"]})
    return report


def _validate_and_normalize(question: dict[str, Any], value: Any, allow_other: bool = False) -> Any:
    """allow_other：选项之外的自然语言回答也接受（只用于非基本信息题）。

    用户可以用自己的话回答，模型负责把内容整理成简短文字；基本信息与安全题
    仍然要求落在选项里，避免自由文本绕过安全分支。
    """
    kind = question["answerType"]
    options = {item["value"] for item in question.get("options", [])}
    if kind == "single_choice":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请从该题给出的选项中选择。")
        if value not in options and not allow_other:
            raise ValueError("请从该题给出的选项中选择。")
        return value.strip()
    if kind == "multi_choice":
        if (not isinstance(value, list) or not value and not question.get("allowEmptySelection")
                or any(not isinstance(item, str) or not item.strip() for item in value)):
            raise ValueError("请从该题给出的选项中选择。")
        if any(item not in options for item in value) and not allow_other:
            raise ValueError("请从该题给出的选项中选择。")
        value = [item.strip() for item in value]
        exclusive = {item["value"] for item in question.get("options", []) if item.get("exclusive")}
        chosen_exclusive = [item for item in question.get("options", []) if item.get("exclusive") and item["value"] in value]
        if chosen_exclusive and len(value) != 1:
            label = chosen_exclusive[0].get("label") or "该选项"
            raise ValueError(f"“{label}”不能与其他选项同时选择。")
        groups: dict[str, set[str]] = {}
        for item in question.get("options", []):
            if item.get("group"):
                groups.setdefault(item["group"], set()).add(item["value"])
        for members in groups.values():
            chosen = [entry for entry in value if entry in members]
            if len(chosen) > 1:
                raise ValueError(f"{'、'.join(f'「{entry}」' for entry in chosen)}只能选一个，请确认更接近哪个。")
        maximum = question.get("maxSelections")
        if maximum is not None and len(value) > maximum:
            raise ValueError(f"本题最多选择 {maximum} 项。")
        return value
    if kind == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("请输入数字。")
        if not math.isfinite(value) or value < question.get("min", float("-inf")) or value > question.get("max", float("inf")):
            raise ValueError("输入数值不在题目允许范围内。")
        return int(value) if isinstance(value, float) and value.is_integer() else value
    if kind == "short_text":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请补全当前题所需的信息。")
        return value.strip()
    if kind == "compound":
        if not isinstance(value, dict):
            raise ValueError("请完成当前题中的所有必填项。")
        result: dict[str, Any] = {}
        for field in question.get("inputs", []):
            key = field["key"]
            current = value.get(key)
            required = field.get("required", True)
            hidden_when = field.get("hiddenWhen")
            if hidden_when:
                dependency = value.get(hidden_when["field"])
                dependency_values = dependency if isinstance(dependency, list) else [dependency]
                if any(item in hidden_when["values"] for item in dependency_values):
                    continue
            required_when = field.get("requiredWhen")
            if required_when:
                if value.get(required_when['field']) not in required_when['values']:
                    continue
                required = True
            if required and current in (None, "", []):
                raise ValueError(f"请补全：{field['label']}。")
            if current in (None, "", []):
                continue
            result[key] = _validate_and_normalize({**field, "answerType": field["type"]}, current)
        return result
    raise ValueError("题库存在不支持的回答类型。")


def validate_answer(question: dict[str, Any], value: Any, allow_other: bool = False) -> Any:
    """题库校验的公开入口：模型解析结果必须过这一关才允许落档。

    模型常把选项的 label 当 value 返回，这里先做一次 label→value 归一，
    归不动的原样交给题库，由题库决定拒绝。
    """
    options = question.get("options") or []
    by_value = {item["value"] for item in options}
    by_label = {str(item.get("label", "")).strip(): item["value"] for item in options}
    if isinstance(value, str):
        text = value.strip()
        value = by_label.get(text, text)
    elif isinstance(value, list):
        value = [by_label.get(str(item).strip(), item) if str(item).strip() not in by_value else item
                 for item in value]
    return _validate_and_normalize(question, value, allow_other=allow_other)


def derived_fields() -> dict[str, dict[str, Any]]:
    return load_data_file("formal_fields.json").get("derivedFields") or {}


def _field_owner(bank: FormalQuestionBank, field: str) -> dict[str, Any] | None:
    for question in bank.questions:
        if field in (question.get("profileFields") or []):
            return question
        for item in question.get("inputs") or []:
            if item.get("profileField") == field:
                return question
    return None


def _normalize_derived(key: str, definition: dict[str, Any], value: Any) -> dict[str, list[str]] | None:
    if not isinstance(value, dict):
        return None
    allowed = definition.get("keys") or []
    cleaned: dict[str, list[str]] = {}
    for name, items in value.items():
        if name not in allowed:
            continue
        if isinstance(items, str):
            items = [items]
        if not isinstance(items, list):
            continue
        values = [str(item).strip() for item in items if str(item or "").strip()]
        if values:
            cleaned[name] = values
    return cleaned or None


def _compose_derived_text(cleaned: dict[str, list[str]], keys: list[str]) -> str:
    """把结构化派生字段合成题库要的那段文本：早餐：a、b；午餐：c；…"""
    order = keys or list(cleaned)
    parts = [f"{key}：{'、'.join(cleaned[key])}" for key in order if cleaned.get(key)]
    return "；".join(parts)


def display_value(value: Any) -> str:
    if isinstance(value, list):
        return "、".join(str(item) for item in value)
    if isinstance(value, dict):
        return "；".join(f"{key}：{'、'.join(map(str, items))}" for key, items in value.items() if items)
    return str(value)


def _same_value(left: Any, right: Any) -> bool:
    return json.dumps(left, ensure_ascii=False, sort_keys=True) == json.dumps(right, ensure_ascii=False, sort_keys=True)


def reopen_previous_question(session: dict[str, Any], bank: FormalQuestionBank) -> str:
    """返回上一题：把这题重新置为待答，档案值先留着，重新作答会覆盖。"""
    if session.get("status") != "collecting":
        raise ValueError("当前状态不能返回上一题。")
    states = session.get("questionStates") or {}
    order = [qid for qid in (session.get("answerOrder") or []) if states.get(qid) == "answered"]
    if not order:
        raise ValueError("没有可以返回的上一题。")
    question_id = order[-1]
    session["answerOrder"] = order[:-1]
    session.setdefault("reopenedQuestions", {})[question_id] = True
    states.pop(question_id, None)
    session.setdefault("answers", {}).pop(question_id, None)
    session.setdefault("partialQuestions", {}).pop(question_id, None)
    session.pop("pendingFollowUp", None)
    session.pop("pendingCorrection", None)
    session["stage"] = bank.question(question_id)["stage"]
    _event(session, "FORMAL_QUESTION_REOPENED", {"questionId": question_id})
    return question_id


def restore_profile_value(
    session: dict[str, Any], bank: FormalQuestionBank, field: str, value: Any,
    method: str = "model_correction",
) -> None:
    """把档案里的某个字段改回指定值（用于「不改了，还是原来的」）。"""
    owner = _field_owner(bank, field)
    if owner is None:
        return
    question = bank._materialize_question(owner, session)
    if field not in (question.get("profileFields") or []):
        return
    try:
        normalized = _validate_and_normalize(question, value)
    except (TypeError, ValueError):
        return
    record_profile_values(session, question, {field: normalized}, method)
    session.setdefault("profileEvidence", {}).setdefault(field, {}).update({"method": method})
    _event(session, "FORMAL_PROFILE_RESTORED", {"field": field})


def apply_extracted_facts(
    session: dict[str, Any], bank: FormalQuestionBank, facts: list[Any], source_message: str = "",
    current_question_id: str = "",
) -> dict[str, list[dict[str, Any]]]:
    """把模型顺带抽到的字段写进档案；只认闭集、只写合法值、冲突留痕。

    返回 {"written": [...], "conflicts": [...]}：conflicts 里 updated=True 表示
    已经按新信息改掉，False 表示保留了原值、等用户再说一次。
    """
    profile = session.setdefault("profile", {})
    derived = derived_fields()
    labels = {row["questionId"]: row.get("label", "") for row in bank.data.get("profileTemplate", [])}
    written: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    def settle(field: str, label: str, previous: Any, proposed: Any) -> bool:
        """已有值时：直接覆盖（以用户这次说的为准），同时记一条待确认的更正。"""
        if previous in (None, "", []):
            return True
        if _same_value(previous, proposed):
            return False
        conflicts.append({
            "field": field, "label": label, "previous": previous,
            "proposed": proposed, "updated": True,
        })
        session.setdefault("pendingCorrection", {
            "field": field, "label": label, "previous": previous, "proposed": proposed,
        })
        return True

    for item in facts or []:
        field = str(getattr(item, "field", "") or "").strip()
        if not field:
            continue
        evidence_text = str(getattr(item, "evidence", "") or "")
        if field in derived:
            cleaned = _normalize_derived(field, derived[field], getattr(item, "value", None))
            if cleaned is None:
                continue
            label = derived[field].get("label", field)
            # 当前正在回答这道题：字段就是这次答案派生的，以这次为准直接更新，
            # 不能当成「顺手提到其它字段」去和旧值比对、弹覆盖确认。
            own_answer = derived[field].get("sourceQuestionId") == current_question_id
            if not own_answer and not settle(field, label, profile.get(field), cleaned):
                continue
            profile[field] = cleaned
            session.setdefault("profileEvidence", {})[field] = {
                "questionId": derived[field].get("sourceQuestionId"), "sourceReference": None,
                "answer": deepcopy(cleaned), "method": "model_extraction",
                "evidence": evidence_text, "sourceMessage": source_message, "recordedAt": now_iso(),
            }
            _event(session, "FORMAL_PROFILE_EXTRACTED", {"field": field, "questionId": derived[field].get("sourceQuestionId")})
            # 派生字段要同时满足题库里那道题的文本字段，否则档案看不到、同一题还会再问一次
            target = derived[field].get("composeTo")
            owner = _field_owner(bank, target) if target else None
            if target:
                target_method = ((session.get("profileEvidence") or {}).get(target) or {}).get("method")
                if not profile.get(target) or target_method in {"model_extraction", "model_follow_up"}:
                    text = _compose_derived_text(cleaned, derived[field].get("keys") or [])
                    if text and owner is not None:
                        question = bank._materialize_question(owner, session)
                        try:
                            normalized = _validate_and_normalize(question, text)
                        except (TypeError, ValueError):
                            normalized = None
                        if normalized:
                            record_profile_values(session, question, {target: normalized}, "model_extraction")
                            session.setdefault("profileEvidence", {}).setdefault(target, {}).update({
                                "method": "model_extraction", "evidence": evidence_text,
                                "sourceMessage": source_message,
                            })
                            _event(session, "FORMAL_PROFILE_EXTRACTED", {"field": target, "questionId": owner["id"]})
                            written.append({
                                "field": target,
                                "label": derived[field].get("composeLabel") or labels.get(owner["id"], target),
                                "value": normalized,
                            })
                # 只记到一部分：把这题标成「部分完成」，到它的时候复述已记内容、只问缺的
                if owner is not None and session.get("status") == "collecting" and owner["id"] != current_question_id:
                    keys = derived[field].get("keys") or []
                    required_keys = derived[field].get("requiredKeys") or keys
                    missing = [key for key in required_keys if key not in cleaned or cleaned[key] == ["未提及"]]
                    if missing:
                        known = [f"{key}：{'、'.join(cleaned[key])}" for key in keys
                                 if key in cleaned and cleaned[key] != ["未提及"]]
                        session.setdefault("partialQuestions", {})[owner["id"]] = {
                            "field": target, "sourceField": field, "known": known, "missing": missing,
                            "label": derived[field].get("composeLabel") or labels.get(owner["id"], target),
                        }
                        _event(session, "FORMAL_QUESTION_PARTIAL", {"questionId": owner["id"], "missing": missing})
                        known = [f"{key}：{'、'.join(cleaned[key])}" for key in keys
                                 if key in cleaned and cleaned[key] != ["未提及"]]
                        session.setdefault("partialQuestions", {})[owner["id"]] = {
                            "field": target, "sourceField": field, "known": known, "missing": missing,
                            "label": derived[field].get("composeLabel") or labels.get(owner["id"], target),
                        }
                        _event(session, "FORMAL_QUESTION_PARTIAL", {"questionId": owner["id"], "missing": missing})
            written.append({"field": field, "label": label, "value": cleaned})
            continue
        owner = _field_owner(bank, field)
        if owner is None:
            continue
        question = bank._materialize_question(owner, session)
        label = labels.get(owner["id"], field)
        if question["answerType"] == "compound":
            # 复合题允许先落单个字段（比如只说了身高），剩下的等这题轮到再问
            definition = next((item for item in question.get("inputs") or []
                               if item.get("profileField") == field), None)
            if definition is None:
                continue
            label = definition.get("label") or label
            try:
                normalized = _validate_and_normalize(
                    {**definition, "answerType": definition["type"]}, getattr(item, "value", None),
                    allow_other=question.get("stage") != "basic_info",
                )
            except (TypeError, ValueError):
                continue
            if not settle(field, label, profile.get(field), normalized):
                continue
            record_profile_values(session, question, {field: normalized}, "model_extraction")
            session.setdefault("profileEvidence", {}).setdefault(field, {}).update({
                "method": "model_extraction", "evidence": evidence_text, "sourceMessage": source_message,
            })
            _event(session, "FORMAL_PROFILE_EXTRACTED", {"field": field, "questionId": owner["id"]})
            written.append({"field": field, "label": label, "value": normalized})
            continue
        try:
            normalized = _validate_and_normalize(
                question, getattr(item, "value", None), allow_other=question.get("stage") != "basic_info",
            )
        except (TypeError, ValueError):
            continue
        if not settle(field, label, profile.get(field), normalized):
            continue
        record_profile_values(session, question, {field: normalized}, "model_extraction")
        session.setdefault("profileEvidence", {}).setdefault(field, {}).update({
            "method": "model_extraction", "evidence": evidence_text, "sourceMessage": source_message,
        })
        _event(session, "FORMAL_PROFILE_EXTRACTED", {"field": field, "questionId": owner["id"]})
        written.append({"field": field, "label": label, "value": normalized})
    return {"written": written, "conflicts": conflicts}


def sync_derived_from_text(
    session: dict[str, Any], key: str, definition: dict[str, Any], text: str,
) -> None:
    """把「早餐：a、b；午餐：c」这类文本反解回结构化派生字段，保持两份数据一致。"""
    keys = definition.get("keys") or []
    parsed: dict[str, list[str]] = {}
    for part in re.split(r"[；;]", text):
        if "：" not in part and ":" not in part:
            continue
        name, rest = re.split(r"[：:]", part, maxsplit=1)
        name = name.strip()
        if name not in keys:
            continue
        items = [item.strip() for item in re.split(r"[、,，]", rest) if item.strip()]
        if items:
            parsed[name] = items
    if parsed:
        session.setdefault("profile", {})[key] = parsed


def write_follow_up_value(
    session: dict[str, Any], bank: FormalQuestionBank, question_id: str, field: str, value: str,
    source_message: str = "",
) -> None:
    """追问合并后的值写回同一字段，来源单独标记，便于档案里区分。"""
    owner = _field_owner(bank, field) or bank.question(question_id)
    question = bank._materialize_question(owner, session)
    record_profile_values(session, question, {field: value}, "model_follow_up")
    session.setdefault("profileEvidence", {}).setdefault(field, {}).update({
        "method": "model_follow_up", "evidence": source_message, "sourceMessage": source_message,
    })
    _event(session, "FORMAL_PROFILE_FOLLOWED_UP", {"field": field, "questionId": question["id"]})


def _write_profile(session: dict[str, Any], question: dict[str, Any], value: Any, method: str = "answer") -> None:
    if question["answerType"] == "compound":
        record_profile_values(session, question, {field['profileField']: value[field['key']]
                              for field in question.get('inputs', []) if field['key'] in value and field.get('profileField')}, method)
        return
    fields = question.get("profileFields") or []
    if len(fields) == 1:
        record_profile_values(session, question, {fields[0]: value}, method)


def _upsert_fact(session: dict[str, Any], question: dict[str, Any], value: Any, method: str = "answer") -> None:
    fact_id = f"formal:{question['id']}"
    fields = question.get("profileFields") or []
    profile_value = {}
    if question["answerType"] == "compound":
        for field in question.get("inputs", []):
            if field["key"] in value and field.get("profileField"):
                profile_value[field["profileField"]] = value[field["key"]]
    elif len(fields) == 1:
        profile_value[fields[0]] = value
    fact_type = question.get("factType", "profile")
    fact_value: Any = profile_value if fact_type == "profile" else {"value": value}
    fact = {
        "id": fact_id, "type": fact_type, "stage": question["stage"], "status": "confirmed",
        "topic": question.get("domain"), "value": fact_value,
        "source": {"questionId": question["id"], "sourceReference": question.get("sourceReference"), "method": method},
        "evidence": {"questionId": question["id"]}, "createdAt": now_iso(), "confirmedAt": now_iso(),
    }
    session["facts"] = [item for item in session.get("facts", []) if item.get("id") != fact_id] + [fact]


def _apply_safety_stop(session: dict[str, Any], question: dict[str, Any], value: Any) -> None:
    action = question.get("safety") or {}
    stop = False
    if action.get("kind") == "minor" and isinstance(value, (int, float)) and value < 18:
        stop = True
    elif action.get("kind") == "values" and value in set(action.get("values", [])):
        stop = True
    elif action.get("kind") == "contains_any" and isinstance(value, list) and set(value) & set(action.get("values", [])):
        stop = True
    if not stop:
        return
    status = action.get("status", "blocked_for_safety_review")
    session["status"] = status
    session["stage"] = "stopped"
    session["stopReason"] = {
        "questionId": question["id"], "code": action.get("code"), "message": action.get("message"),
    }
    _event(session, "FORMAL_SAFETY_STOP", session["stopReason"])


def _event(session: dict[str, Any], event_type: str, payload: dict[str, Any]) -> None:
    session.setdefault("events", []).append({
        "id": str(uuid4()), "type": event_type, "payload": payload, "createdAt": now_iso(),
    })
