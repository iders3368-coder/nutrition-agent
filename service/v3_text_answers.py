"""Shared model-in-the-loop answer handling for every V3 question type."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
import json
import re
import os
import asyncio
from hashlib import sha256
from datetime import datetime, timezone

from .data_loader import persona_error, persona_template
from .engines.formal_profile import answer_formal_question
from .settings import ROOT


def _figure_value(session: dict[str, Any], source_number: int, submitted: Any) -> str | None:
    if source_number == 30:
        value = submitted
    else:
        value = (session.get('answers') or {}).get('FQ-030')
    return value if isinstance(value, str) and re.fullmatch(r'(female|male)_(1|3|5|7)', value) else None


def _figure_path(value: str | None) -> Path | None:
    if not value:
        return None
    sex, number = value.rsplit('_', 1)
    path = ROOT / 'testbench' / 'assets' / 'body-shape' / f'{sex}-{number}.png'
    return path if path.is_file() else None


def _structured_answer_text(question: dict[str, Any], value: Any) -> str:
    def show(options, item):
        values = item if isinstance(item, list) else [item]
        labels = {option['value']: option.get('label', option['value']) for option in options or []}
        return '、'.join(str(labels.get(entry, entry) if isinstance(entry, str) else entry)
                        for entry in values if entry is not None)

    if question.get('answerType') == 'compound' and isinstance(value, dict):
        fields = {field['key']: field for field in question.get('inputs', [])}
        return '；'.join(
            f"{fields.get(key, {}).get('label', key)}：{show(fields[key].get('options'), item) if key in fields else item}"
            for key, item in value.items()
        )
    return show(question.get('options'), value)


async def _save_v3_input(
    user_id: str,
    session: dict[str, Any],
    *,
    formal_bank,
    repository,
    formal_response: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
    input_mode: str,
    message: str | None = None,
    submitted_value: Any = None,
    skipped: bool = False,
) -> dict[str, Any]:
    from .agents.v3_understanding import interpret_v3
    from .engines.formal_v3 import accept_narrative_needs, store_partial

    current = formal_bank.next_question(session)
    if current is None:
        raise ValueError(persona_error('v3AnswerCurrent'))
    definition = formal_bank._materialize_question(formal_bank.question(current['id']), session)
    current['answerFieldMap'] = ({field['key']: field['profileField'] for field in definition.get('inputs', [])}
        if current['answerType'] == 'compound' else definition.get('profileFields', []))
    current['candidateAnswer'] = session.get('v3CandidateAnswers', {}).get(current['id'])
    history = [item.get('text', '') for item in session.get('rawMessages', [])
               if item.get('questionId') == current['id']]
    prior_candidates = session.get('v3CandidateAnswers', {}).get(current['id'], {})

    if skipped:
        answer_formal_question(session, formal_bank, current['id'], None, skipped=True)
        await repository.save(user_id, session)
        return {'session': session, 'next': await formal_response(user_id, session), 'recorded': True}

    explicit_stop = False
    structured_valid = False
    if input_mode == 'structured':
        from .engines.formal_v3 import validate
        checked = validate(formal_bank, session, current, submitted_value)
        structured_valid = True
        if current['sourceNumber'] in (2, 4):
            explicit_stop = (checked < 18 if current['sourceNumber'] == 2 else
                checked.get('reproductive') in ('pregnant', 'lactating') or
                checked.get('special') == 'yes' or checked.get('acute') == 'yes')

    if input_mode == 'structured':
        raw_text = _structured_answer_text(current, submitted_value)
        model_message = (
            '用户通过题目选项控件明确选择并提交了以下答案。请核对这些选择与当前题目是否一致，'
            '保留准确选项值；用户已核对整题并按确认提交，多选题未选项在本题语境表示不符合，'
            '不得再逐项追问。这里与自由文本只提取明确提及项的规则不同。'
            '\n用户提交的结构化答案：' + json.dumps(submitted_value, ensure_ascii=False)
            + '\n选项文字：' + raw_text
        )
    else:
        raw_text = message or ''
        model_message = raw_text

    figure = _figure_value(session, current['sourceNumber'], submitted_value)
    if current['sourceNumber'] == 30 and input_mode == 'text':
        number = re.fullmatch(r'(?:体型示意图|体型|图|第)?\s*([1357])\s*(?:号|张)?[。.!！]?', raw_text.strip())
        if number:
            figure = _figure_value(session, 30, f"{session.get('profile', {}).get('sex')}_{number.group(1)}")
    image_path = _figure_path(figure) if current['sourceNumber'] in (30, 31) else None
    if figure and current['sourceNumber'] == 31:
        model_message += f'\n已确认的体型示意选项：{figure}。请看随消息附带的该示意图，不要把插画当作用户照片。'
    context = dict(session.get('profile') or {})
    if image_path is None and current['sourceNumber'] in (30, 31):
        model_message += '\n体型插画当前无法读取；不要给出基于图像的目标匹配结论。'

    try:
        interpretation = await asyncio.wait_for(interpret_v3(
            current, model_message, history=history, candidates=prior_candidates,
            answer_mode=input_mode, profile_context=context, image_path=image_path,
            submitted_value=submitted_value if input_mode == 'structured' else None,
            conversation=session.get('rawMessages', [])[-24:],
        ), timeout=12 if input_mode == 'structured' else 60)
    except Exception as exc:
        session.setdefault('rawMessages', []).append({
            'questionId': current['id'], 'text': raw_text,
            'status': 'model_interpretation_failed', 'inputMode': input_mode,
        })
        if explicit_stop or structured_valid:
            answer_formal_question(session, formal_bank, current['id'], submitted_value)
            session.setdefault('modelAnswerAudit', []).append({
                'questionId': current['id'], 'inputMode': input_mode,
                'status': 'model_unavailable_or_timed_out', 'deterministicSafetyStop': explicit_stop,
            })
            await repository.save(user_id, session)
            return {
                'session': session, 'next': await formal_response(user_id, session), 'recorded': True,
                'notice': '模型本轮响应超时；已保存你明确确认的选项，并按题库规则继续。',
                'processingSteps': [
                    {'label': '模型', 'text': '模型响应超时，本轮未使用模型补充结论。'},
                    {'label': '校验', 'text': '你确认的结构化答案已通过题库校验。'},
                    {'label': '下一步', 'text': '已保存答案并继续；后续可在复核页修改。'},
                ],
            }
        await repository.save(user_id, session)
        raise ValueError(persona_error('formalAnswerUnclear')) from exc

    if explicit_stop:
        answer_formal_question(session, formal_bank, current['id'], submitted_value)
        session.setdefault('modelAnswerAudit', []).append({
            'questionId': current['id'], 'interpretation': interpretation.model_dump(),
            'inputMode': input_mode, 'deterministicSafetyStop': True,
        })
        await repository.save(user_id, session)
        return {'session': session, 'next': await formal_response(user_id, session), 'recorded': True,
                'narration': interpretation.thought}

    if current['sourceNumber'] == 8 and input_mode == 'text':
        accept_narrative_needs(formal_bank, session, interpretation, raw_text)
    elif interpretation.complete or structured_valid:
        # Structured controls are explicit user intent. A model may clarify but
        # cannot silently change a selected safety answer or other value.
        value = submitted_value if input_mode == 'structured' else interpretation.value
        if current['answerType'] == 'compound' and isinstance(value, dict):
            value = {**(prior_candidates or {}), **value}
        try:
            answer_formal_question(session, formal_bank, current['id'], value, method='model_' + input_mode)
        except (ValueError, TypeError, KeyError):
            session.setdefault('rawMessages', []).append({
                'questionId': current['id'], 'text': raw_text,
                'status': 'validation_failed', 'inputMode': input_mode,
            })
            await repository.save(user_id, session)
            raise ValueError(persona_error('modelOutputInvalid'))
    else:
        stored = store_partial(formal_bank, session, current, interpretation.value, raw_text)
        session.setdefault('v3FollowUps', {})[current['id']] = (
            interpretation.follow_up or persona_template(
                'v3MissingAsk', fields='、'.join(interpretation.missing) or '当前题所需信息',
            )
        )
        session.setdefault('rawMessages', []).append({
            'questionId': current['id'], 'text': raw_text,
            'status': 'candidate_saved' if stored else 'clarification_needed',
            'inputMode': input_mode,
        })
        await repository.save(user_id, session)
        return {
            'session': session, 'next': await formal_response(user_id, session),
            'recorded': False, 'notice': None,
            'narration': interpretation.thought,
            'processingSteps': [
                {'label': '理解', 'text': '模型正在结合本题和前文确认你表达的内容。'},
                {'label': '缺项', 'text': '答案尚不完整，因此没有写入正式档案。'},
                {'label': '追问', 'text': '正在根据题库缺项生成一个明确的补充问题。'},
            ],
        }

    model_source = {
        'model': os.getenv('SIRIO_MODEL'), 'at': datetime.now(timezone.utc).isoformat(),
        'imageSha256': sha256(image_path.read_bytes()).hexdigest() if image_path else None,
    }
    session.setdefault('modelAnswerAudit', []).append({
        'questionId': current['id'], 'inputMode': input_mode,
        'interpretation': interpretation.model_dump(), **model_source,
    })
    # Routine acknowledgement is represented by the completed processing card.
    # Only substantive image feedback remains a separate notice payload.
    notice = None
    for item in interpretation.insights[:3]:
        if current['sourceNumber'] in (30, 31):
            continue  # Vision-specific observation below replaces duplicate notes.
        profile = session.get('profile', {})
        evidence = item.evidence_fields
        if not evidence or any(key not in profile or profile[key] != val for key, val in evidence.items()):
            continue
        source_ids = list(dict.fromkeys(
            session.get('profileEvidence', {}).get(key, {}).get('questionId') for key in evidence
        ))
        source_ids = [qid for qid in source_ids if qid]
        session.setdefault('personalizedInsights', []).append({
            'kind': 'contextual_observation', 'title': item.title, 'text': item.text,
            'evidenceFields': evidence, 'sourceQuestionIds': source_ids,
            'status': 'awaiting_user_review', **model_source,
        })
    if current['sourceNumber'] == 30 and interpretation.body_shape_observation:
        session['bodyShapeObservation'] = {
            'figure': submitted_value if input_mode == 'structured' else session['answers'].get('FQ-030'),
            'observation': interpretation.body_shape_observation,
            'source': 'model_vision_of_selected_illustration',
        }
        notice = persona_template('v3BodyShapeNotice', observation=interpretation.body_shape_observation)
    if current['sourceNumber'] == 31:
        note = interpretation.personalized_note.strip()
        compatibility = interpretation.goal_compatibility
        if note:
            insight = {
                'kind': 'body_shape_goal_alignment', 'status': 'awaiting_user_review',
                'goalCompatibility': compatibility,
                'bodyShapeObservation': interpretation.body_shape_observation
                    or (session.get('bodyShapeObservation') or {}).get('observation', ''),
                'text': note,
                'sourceQuestionIds': ['FQ-009', 'FQ-030', 'FQ-031'],
                'evidenceFields': {key: session['profile'][key] for key in
                    ('body_shape', 'v3_q31', 'height_cm', 'weight_kg') if key in session['profile']},
                **model_source,
                'imageOption': figure,
            }
            session['personalizedInsights'] = [
                item for item in session.get('personalizedInsights', [])
                if item.get('kind') != 'body_shape_goal_alignment'
            ] + [insight]
            notice = note
        else:
            session.setdefault('personalizedInsights', []).append({
                'kind': 'body_shape_goal_alignment', 'status': 'uncertain',
                'goalCompatibility': compatibility,
                'text': persona_template('v3GoalUncertain'),
                'sourceQuestionIds': ['FQ-030', 'FQ-031'], 'imageOption': figure,
            })
            notice = session['personalizedInsights'][-1]['text']

    session.setdefault('rawMessages', []).append({
        'questionId': current['id'], 'text': raw_text, 'status': 'confirmed',
        'inputMode': input_mode,
    })
    await repository.save(user_id, session)
    return {
        'session': session, 'next': await formal_response(user_id, session),
        'recorded': True, 'notice': notice,
        'narration': interpretation.thought,
        'processingSteps': [
            {'label': '理解', 'text': '模型已结合当前题目与前文理解这次回答。'},
            {'label': '核验', 'text': '已按题库字段、选项和必填规则校验。'},
            {'label': '保存', 'text': '答案已写入当前评测并推进到下一步。'},
        ],
    }


async def save_v3_text(user_id, session, message, *, formal_bank, repository, formal_response):
    return await _save_v3_input(
        user_id, session, formal_bank=formal_bank, repository=repository,
        formal_response=formal_response, input_mode='text', message=message,
    )


async def save_v3_structured(user_id, session, question_id, value, skipped, *, formal_bank, repository, formal_response):
    current = formal_bank.next_question(session)
    if current is None or current['id'] != question_id:
        raise ValueError(persona_error('v3AnswerCurrent'))
    return await _save_v3_input(
        user_id, session, formal_bank=formal_bank, repository=repository,
        formal_response=formal_response, input_mode='structured',
        submitted_value=value, skipped=skipped,
    )
