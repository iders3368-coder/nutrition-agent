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
from .kb.retrieval import KnowledgeRetriever

_KB_RETRIEVER: KnowledgeRetriever | None = None


def _knowledge_retriever() -> KnowledgeRetriever:
    global _KB_RETRIEVER
    if _KB_RETRIEVER is None:
        _KB_RETRIEVER = KnowledgeRetriever()
    return _KB_RETRIEVER


def _retrieve_v4_knowledge(question: dict[str, Any], raw_text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    query = " ".join(filter(None, [
        question.get("text", ""), question.get("domain", ""),
        question.get("needKey", ""), raw_text,
    ]))
    try:
        entries = _knowledge_retriever().search(query, top_k=4, require_keyword=True)
    except Exception:
        return [], {"status": "failed"}
    references = [{
        "kb": entry["kb"],
        "sourceId": entry["id"],
        "title": entry["title"],
        "reviewStatus": entry.get("reviewStatus", "unknown"),
        "evidenceLevel": entry.get("evidenceLevel"),
        "keywords": entry.get("keywords", []),
        **({"excerpt": str(entry.get("text", ""))[:180]}
           if entry.get("reviewStatus") == "reviewed" else {}),
    } for entry in entries if not entry.get("synthetic")]
    return references, {"status": "matched" if references else "no_match"}


def _processing_steps(interpretation=None, *, status: str = 'recorded') -> list[dict[str, str]]:
    if interpretation is not None:
        thinking = [item.strip()[:50] for item in interpretation.thinking if item.strip()][:3]
        reason = interpretation.reason.strip()[:80]
        steps = [{"label": "判断依据", "text": item} for item in thinking]
        if reason and reason not in thinking:
            steps.append({"label": "判断依据", "text": reason})
        if steps:
            return steps
    return [{"label": "处理结果", "text": persona_template(f'v4AnswerResult_{status}')}]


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

    if question.get('selectionLayout') == 'admission_screening' and isinstance(value, dict):
        selected = {f'{key}:{entry}' for key, entry in value.items()}
        options = question['selectionOptions']
        labels = [option['label'] for option in options if option['value'] in selected]
        return '、'.join(labels) or next(option['label'] for option in options if option['value'] == 'none')

    if question.get('answerType') == 'compound' and isinstance(value, dict):
        fields = {field['key']: field for field in question.get('inputs', [])}
        return '；'.join(
            f"{fields.get(key, {}).get('label', key)}：{show(fields[key].get('options'), item) if key in fields else item}"
            for key, item in value.items()
        )
    shortcuts = [question['shortcut'], *question.get('additionalShortcuts', [])] if question.get('shortcut') else []
    return show(shortcuts or question.get('options'), value)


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
    draft_question_id: str | None = None, draft_value: Any = None,
) -> dict[str, Any]:
    from .agents.v3_understanding import interpret_v3
    from .engines.formal_v3 import V4_REQUIRED_MEALS, accept_narrative_needs, store_partial, v4_diet_meals, validate

    current = formal_bank.next_question(session)
    if current is None:
        raise ValueError(persona_error('v3AnswerCurrent'))
    v4 = formal_bank.data.get('runtimePolicy') == 'v4'
    if v4 and session.get('pendingAnswerConflict'):
        raise ValueError('请先确认待处理的答案变更。')
    if v4:
        current['protocol'] = 'v4'
        current['previousAnswers'] = {key: value for key, value in session.get('answers', {}).items()
                                      if session.get('questionStates', {}).get(key) == 'answered' or key in session.get('reopenedQuestions', {})}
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
    checked = None
    if input_mode == 'structured':
        checked = validate(formal_bank, session, current, submitted_value)
        structured_valid = True
        if current['sourceNumber'] in (2, 4):
            explicit_stop = (checked < 18 if current['sourceNumber'] == 2 else
                checked.get('reproductive') in ('pregnant', 'lactating') or
                checked.get('special') == 'yes' or checked.get('acute') == 'yes')

    async def confirm_structured_change():
        old_answer = session.get('answers', {}).get(current['id'])
        if v4 and structured_valid and old_answer is not None and current['id'] in session.get('reopenedQuestions', {}):
            if old_answer != checked and not (isinstance(old_answer, list) and isinstance(checked, list)
                                               and sorted(old_answer) == sorted(checked)):
                session['pendingAnswerConflict'] = {'questionId': current['id'], 'text': definition['text'],
                                                    'previous': old_answer, 'proposed': checked, 'draft': False}
                await repository.save(user_id, session)
                return {'session': session, 'next': await formal_response(user_id, session), 'recorded': False}

        return None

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

    supplement_text = v4 and current['sourceNumber'] == 21 and input_mode == 'text'
    no_supplement = supplement_text and re.fullmatch(
        r'(?:没有(?:了|其他(?:诉求|需求)|要补充的)?|无|不补充|不用了|暂时没有|以上均无)[。！.!]*',
        raw_text.strip(),
    )

    figure = None
    image_path = None
    if not v4:
        figure = _figure_value(session, current['sourceNumber'], submitted_value)
        if current['sourceNumber'] == 30 and input_mode == 'text':
            number = re.fullmatch(r'(?:体型示意图|体型|图|第)?\s*([1357])\s*(?:号|张)?[。.!！]?', raw_text.strip())
            if number:
                figure = _figure_value(session, 30, f"{session.get('profile', {}).get('sex')}_{number.group(1)}")
        image_path = _figure_path(figure) if current['sourceNumber'] in (30, 31) else None
        if figure and current['sourceNumber'] == 31:
            model_message += f'\n已确认的体型示意选项：{figure}。请看随消息附带的该示意图，不要把插画当作用户照片。'
        if image_path is None and current['sourceNumber'] in (30, 31):
            model_message += '\n体型插画当前无法读取；不要给出基于图像的目标匹配结论。'

    context = dict(session.get('profile') or {})
    knowledge_references, knowledge_status = _retrieve_v4_knowledge(current, raw_text) if v4 else ([], {"status": "not_requested"})

    model_timeout = (30 if v4 else 12) if input_mode == 'structured' else 60
    try:
        interpretation = await asyncio.wait_for(interpret_v3(
            current, model_message, history=history, candidates=prior_candidates,
            answer_mode=input_mode, profile_context=context, image_path=image_path,
            submitted_value=submitted_value if input_mode == 'structured' else None,
            conversation=session.get('rawMessages', [])[-24:],
            knowledge_references=knowledge_references,
        ), timeout=model_timeout)
    except Exception as exc:
        session.setdefault('rawMessages', []).append({
            'questionId': current['id'], 'text': raw_text,
            'status': 'model_interpretation_failed', 'inputMode': input_mode,
        })
        if explicit_stop or structured_valid or no_supplement:
            pending = await confirm_structured_change()
            if pending:
                return pending
            answer_formal_question(session, formal_bank, current['id'], [] if no_supplement else submitted_value)
            status = 'timeout' if isinstance(exc, TimeoutError) else 'unavailable'
            session.setdefault('modelAnswerAudit', []).append({
                'questionId': current['id'], 'inputMode': input_mode,
                'status': f'model_{status}' if v4 else 'model_unavailable_or_timed_out',
                'deterministicSafetyStop': explicit_stop,
            })
            await repository.save(user_id, session)
            return {
                'session': session, 'next': await formal_response(user_id, session), 'recorded': True,
                'notice': persona_template(f'v4AnswerResult_{status}') if v4 else '已按你确认的选项继续，明确选择已保存。',
                'processingSteps': _processing_steps(status=status),
                'knowledgeReferences': knowledge_references,
                'knowledgeRetrieval': knowledge_status,
            }
        await repository.save(user_id, session)
        raise ValueError(persona_error('formalAnswerUnclear')) from exc

    pending = await confirm_structured_change()
    if pending:
        return pending

    cited_ids = set(interpretation.knowledge_source_ids)
    knowledge_references = [
        {**reference, 'cited': reference['sourceId'] in cited_ids}
        for reference in knowledge_references
    ]

    if v4 and current['sourceNumber'] == 23 and input_mode == 'text':
        meals = {**v4_diet_meals(prior_candidates), **v4_diet_meals(raw_text), **v4_diet_meals(interpretation.value)}
        interpretation.value = meals
        interpretation.missing = [meal for meal in V4_REQUIRED_MEALS if meal not in meals]
        interpretation.complete = not interpretation.missing
        interpretation.follow_up = ''

    if explicit_stop:
        answer_formal_question(session, formal_bank, current['id'], submitted_value)
        session.setdefault('modelAnswerAudit', []).append({
            'questionId': current['id'], 'interpretation': interpretation.model_dump(),
            'inputMode': input_mode, 'deterministicSafetyStop': True,
        })
        await repository.save(user_id, session)
        return {
            'session': session, 'next': await formal_response(user_id, session), 'recorded': True,
            'narration': None if v4 else interpretation.thought,
            'processingSteps': _processing_steps(interpretation),
            'knowledgeReferences': knowledge_references,
            'knowledgeRetrieval': knowledge_status,
        }

    if no_supplement:
        interpretation.value = []
        interpretation.complete = True
        interpretation.correction_question_id = ''
        interpretation.correction_value = None
    if supplement_text and isinstance(interpretation.value, list) and (
        interpretation.value or interpretation.complete
    ):
        # Adding any named dimension finishes this round, not an invitation to
        # ask about the other choices. The value still goes through bank validation.
        interpretation.complete = True
        interpretation.missing = []
        interpretation.follow_up = ''

    if v4 and input_mode == 'text':
        target = interpretation.correction_question_id
        prior = session.get('answers', {}).get(target)
        proposed = interpretation.correction_value
        if not target or prior is None or not any(e and e in raw_text for e in interpretation.evidence):
            target = current['id']
            prior = session.get('answers', {}).get(target)
            proposed = interpretation.value
        draft = prior is None and target == current['id'] == draft_question_id
        if draft:
            prior = draft_value
        if prior is not None and proposed is not None:
            try:
                target_definition = formal_bank.question(target)
                proposed = validate(formal_bank, session, target_definition, proposed)
                prior = validate(formal_bank, session, target_definition, prior)
            except (ValueError, KeyError, TypeError):
                if target != current['id']:
                    raise ValueError('请明确要更正的内容及新答案。')
            else:
                if proposed != prior:
                    session['pendingAnswerConflict'] = {'questionId': target, 'text': target_definition['text'],
                                                        'previous': prior, 'proposed': proposed, 'draft': draft}
                    await repository.save(user_id, session)
                    return {'session': session, 'next': await formal_response(user_id, session), 'recorded': False}
                if target != current['id']:
                    return {'session': session, 'next': await formal_response(user_id, session), 'recorded': False}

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
        if supplement_text:
            # Keep the existing card open on unclear input; don't send a new
            # supplement prompt (or treat an unclear reply as 'none').
            raise ValueError(persona_error('v4SupplementUnclear'))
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
            'narration': None if v4 else interpretation.thought,
            'processingSteps': _processing_steps(interpretation, status='candidate' if stored else 'clarify'),
            'knowledgeReferences': knowledge_references,
            'knowledgeRetrieval': knowledge_status,
        }

    answer_recorded = session.get('questionStates', {}).get(current['id']) == 'answered'
    model_source = {
        'model': os.getenv('SIRIO_MODEL'), 'at': datetime.now(timezone.utc).isoformat(),
        **({'imageSha256': sha256(image_path.read_bytes()).hexdigest()} if image_path else {}),
    }
    session.setdefault('modelAnswerAudit', []).append({
        'questionId': current['id'], 'inputMode': input_mode,
        'interpretation': interpretation.model_dump(), **model_source,
    })
    # Routine acknowledgement is represented by the completed processing card.
    # Only substantive image feedback remains a separate notice payload.
    notice = None
    for item in interpretation.insights[:3]:
        if not v4 and current['sourceNumber'] in (30, 31):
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
    if not v4 and current['sourceNumber'] == 30 and interpretation.body_shape_observation:
        session['bodyShapeObservation'] = {
            'figure': submitted_value if input_mode == 'structured' else session['answers'].get('FQ-030'),
            'observation': interpretation.body_shape_observation,
            'source': 'model_vision_of_selected_illustration',
        }
        notice = persona_template('v3BodyShapeNotice', observation=interpretation.body_shape_observation)
    if not v4 and current['sourceNumber'] == 31:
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
        'questionId': current['id'], 'text': raw_text, 'status': 'confirmed' if answer_recorded else 'candidate_saved',
        'inputMode': input_mode,
    })
    await repository.save(user_id, session)
    return {
        'session': session, 'next': await formal_response(user_id, session),
        'recorded': answer_recorded, 'notice': notice,
        'narration': None if v4 else interpretation.thought,
        'processingSteps': _processing_steps(interpretation, status='recorded' if answer_recorded else 'candidate'),
        'knowledgeReferences': knowledge_references,
        'knowledgeRetrieval': knowledge_status,
    }


async def save_v3_text(user_id, session, message, *, formal_bank, repository, formal_response, draft_question_id=None, draft_value=None):
    return await _save_v3_input(
        user_id, session, formal_bank=formal_bank, repository=repository,
        formal_response=formal_response, input_mode='text', message=message,
        draft_question_id=draft_question_id, draft_value=draft_value,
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
