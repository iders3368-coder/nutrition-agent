"""Version-specific V3 routing; all decisions and arithmetic stay deterministic."""
from __future__ import annotations

from copy import deepcopy
import re

from ..data_loader import persona_error, persona_template
from .formal_scoring import score_v3_question
from .profile_library import question_values, record_profile_values

SUPPLEMENT_KEYS = ['eyes', 'skin', 'hair_nails', 'stress', 'sleep', 'pms', 'menopause', 'tobacco_alcohol', 'activity']
SCORED = [10, 12, 13, 15, 16, 17, 18, 19, 20, 22, 32, 33, 34, 35, 36]


def is_v3(bank):
    return bank.data.get('runtimePolicy') == 'v3'


def applicable_needs(bank, session):
    profile = session.get('profile', {})
    female = profile.get('sex') == 'female'
    age = profile.get('age', 0)
    return [item for item in bank.data['needs']
            if (item['key'] != 'pms' or female and age <= 55)
            and (item['key'] != 'menopause' or female and 35 <= age <= 55)]


def need(session, key):
    return session.get('profile', {}).get(f'need_{key}', 'unknown')


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def has_exercise_evidence(profile):
    """是否至少记录到一点主动运动。

    #19 的分钟数全为 0、或 #22 只有“几乎不运动/没有计划性运动”，都视为没有
    可参照的运动恢复场景；#34 的“运动后恢复”在这种情况下无从谈起。
    """
    weekly_minutes = (
        _number(profile.get('v3_q19_highIntensityDays')) * _number(profile.get('v3_q19_highIntensityMinutes'))
        + _number(profile.get('v3_q19_moderateIntensityDays')) * _number(profile.get('v3_q19_moderateIntensityMinutes'))
    )
    if weekly_minutes > 0:
        return True
    types = profile.get('v3_q22_types') or []
    types = types if isinstance(types, list) else [types]
    return any(isinstance(item, str) and item.strip() and item != '几乎不运动/没有计划性运动' for item in types)


def value(bank, session, number):
    return question_values(bank.question(f'FQ-{number:03d}'), session)


def complete(bank, session, q):
    if q.get('needsActivityDecision'):
        return need(session, 'activity') in ('yes', 'no')
    if not q.get('enabled', True):
        return False
    if session.get('questionStates', {}).get(q['id']) == 'skipped' and not q['required']:
        return True
    if q['id'] in session.get('reopenedQuestions', {}):
        return False
    if q['sourceNumber'] == 8 and session.get('needMode') == 'narrative':
        return session.get('questionStates', {}).get(q['id']) == 'answered'
    if q.get('requiresAllInputs'):
        answer = session.get('answers', {}).get(q['id'])
        if not isinstance(answer, dict):
            return False
        required_keys = {field['key'] for field in materialize(bank, q, session).get('inputs', [])}
        return required_keys.issubset(answer) and all(answer[key] in ('yes', 'no') for key in required_keys)
    if q['sourceNumber'] == 21 or q.get('allowEmptySelection'):
        return session.get('questionStates', {}).get(q['id']) == 'answered'
    answer = value(bank, session, q['sourceNumber'])
    try:
        validate(bank, session, q, answer)
        return True
    except (ValueError, TypeError, KeyError):
        return False


def materialize(bank, question, session):
    q = deepcopy(question)
    number = q['sourceNumber']
    v4 = bank.data.get('runtimePolicy') == 'v4'
    if number == 4:
        profile = session.get('profile', {})
        female = profile.get('sex') == 'female' and 18 <= profile.get('age', 0) <= 50
        male = profile.get('sex') == 'male' and 18 <= profile.get('age', 0) <= 60
        if not (female or male):
            q['inputs'] = [f for f in q['inputs'] if f['key'] != 'reproductive']
        else:
            field = next(f for f in q['inputs'] if f['key'] == 'reproductive')
            allowed = {'none', 'partner_trying'} if male else {'none', 'trying', 'pregnant', 'lactating'}
            field['options'] = [o for o in field['options'] if o['value'] in allowed]
        # One workbook selection surface, with one global none option. The
        # normalized group fields remain explicit for safety/history storage.
        headings = {'reproductive': 'A. 生育状态',
                    'special': 'B. 特殊健康状况或近3个月内重大手术', 'acute': 'C. 近期急性症状'}
        q['selectionOptions'] = [
            {'value': f'{f["key"]}:{o["value"]}', 'label': o['label'],
             **({'section': headings[f['key']]} if not v4 else {}),
             **({'group': 'reproductive'} if f['key'] == 'reproductive' else {})}
            for f in q['inputs'] for o in f['options'] if o['value'] not in ('none', 'no')
        ] + [{'value': 'none', 'label': '以上均无', 'exclusive': True}]
        if not v4:
            q['selectionGroups'] = [{'key': field['key'], 'label': headings[field['key']]} for field in q['inputs']]
    if number == 8 and v4:
        keys = {item['key'] for item in applicable_needs(bank, session)}
        q['options'] = [o for o in q['options'] if o['value'] in keys]
    if number == 8 and not v4:
        keys = {n['key'] for n in applicable_needs(bank, session)}
        q['inputs'] = [f for f in q['inputs'] if f['key'] in keys]
    if number == 30 and not v4:
        sex = session.get('profile', {}).get('sex')
        q['options'] = [option for option in q.get('options', [])
                        if option['value'].startswith(f'{sex}_')]
    if number == 21:
        if v4:
            from .formal_v4 import supplement_options
            q['options'] = supplement_options(bank, session, q)
        else:
            completed_female = any(complete(bank, session, bank.question(f'FQ-{n:03d}')) for n in (15, 16))
            q['options'] = [{'value': n['key'], 'label': n['label']} for n in applicable_needs(bank, session)
                            if n['key'] in SUPPLEMENT_KEYS and need(session, n['key']) == 'unknown'
                            and not (completed_female and n['key'] in ('pms', 'menopause'))]
            q['options'].append({'value': 'none', 'label': persona_template('v3NoAdditionalNeeds'), 'exclusive': True})
    if number == 22 and not v4 and need(session, 'activity') == 'unknown':
        q.update(answerType='single_choice', profileFields=['need_activity'], inputs=[],
                 text=persona_template('v3ActivityNeedAsk'), options=[{'value': 'yes', 'label': '有需求'}, {'value': 'no', 'label': '无需求'}],
                 needsActivityDecision=True)
    if number == 34 and not v4:
        q['options'] = [{'value': 'not_applicable', 'label': persona_template('v3NoRecoveryExperience')}]
    if q['answerType'] == 'compound':
        q['prefilledAnswer'] = {f['key']: deepcopy(session.get('profile', {})[f['profileField']])
                                for f in q['inputs'] if f['profileField'] in session.get('profile', {})}
    return q


V4_REQUIRED_MEALS = ('早餐', '午餐', '晚餐')
_V4_MEAL_LABELS = {
    '早餐': '早餐', '早饭': '早餐', '午餐': '午餐', '午饭': '午餐', '晚餐': '晚餐', '晚饭': '晚餐',
    '下午加餐': '下午茶', '下午茶': '下午茶', '夜宵': '夜宵', '宵夜': '夜宵',
    '饮品': '饮品', '饮料': '饮品', '喝的': '饮品', '加餐': '加餐',
}
_V4_MEAL_MARKER = re.compile(r'(?P<negative>没有吃|没有喝|没吃|未吃|不吃|没喝|没有)?\s*(?P<label>' + '|'.join(_V4_MEAL_LABELS) + r')')


def v4_diet_meals(value):
    """Normalize structured candidates and existing labeled diet descriptions."""
    if isinstance(value, dict):
        parts = value.items()
    elif isinstance(value, str):
        matches = list(_V4_MEAL_MARKER.finditer(value))
        parts = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(value)
            description = '无' if match['negative'] else value[match.end():end]
            parts.append((match['label'], description))
    else:
        return {}
    meals = {}
    for label, description in parts:
        if label not in _V4_MEAL_LABELS or not isinstance(description, str):
            continue
        description = description.strip(' ：:，,、；;。.!！\n')
        if description and not re.match(r'(?:未提及|未说明|未提供|待补充|未知|(?:我)?不确定|(?:我)?不知道|(?:我)?不清楚|(?:我)?记不清|(?:我)?忘了)', description):
            meals[_V4_MEAL_LABELS[label]] = description
    return meals


def validate(bank, session, question, answer):
    from .formal_profile import _validate_and_normalize
    q = materialize(bank, question, session)
    if q['sourceNumber'] == 34 and answer == 'not_applicable':
        return answer
    v4 = bank.data.get('runtimePolicy') == 'v4'
    if v4 and isinstance(answer, str):
        if q.get('shortcut') and answer == q['shortcut']['value']:
            answer = deepcopy(q['shortcutAnswer'])
        else:
            for shortcut in q.get('additionalShortcuts', []):
                if answer == shortcut['value']:
                    answer = deepcopy(shortcut['answer'])
                    break
    if v4 and q['sourceNumber'] == 6 and isinstance(answer, dict) and answer and set(answer) <= {'medications', 'supplements'}:
        answer = {'medications': '无', 'supplements': '无', **answer}
    if v4 and q['sourceNumber'] == 17 and isinstance(answer, dict) and answer.get('frequency') == '从不':
        if answer.get('quantity') not in (None, '0–2') or answer.get('binge') not in (None, '从不'):
            raise ValueError('饮酒频率与饮酒量不一致，请确认。')
    if v4 and q['sourceNumber'] == 23:
        meals = v4_diet_meals(answer)
        missing = [meal for meal in V4_REQUIRED_MEALS if meal not in meals]
        if missing:
            raise ValueError(persona_template('v3MissingAsk', fields='、'.join(missing)))
        answer = '；'.join(f'{meal}：{description}' for meal, description in meals.items())
    descriptions = {}
    if q['answerType'] == 'multi_choice' and isinstance(answer, list):
        options = {o['value']: o for o in q.get('options', [])}
        cleaned = []
        for item in answer:
            if not isinstance(item, str):
                raise ValueError(persona_error('v3InformationUnclear'))
            base, separator, description = item.partition('：')
            if separator and base in options and any(word in options[base]['label'] for word in ('请描述', '请说明')):
                if not description.strip():
                    raise ValueError(persona_error('v3InformationUnclear'))
                descriptions[base] = item
                cleaned.append(base)
            else:
                if v4 and options.get(item, {}).get('requiresDetail'):
                    raise ValueError('请补充所选项目的具体情况。')
                cleaned.append(item)
        answer = cleaned
    grouped_descriptions = {}
    if v4 and q['answerType'] == 'compound' and isinstance(answer, dict):
        answer = dict(answer)
        for field in q['inputs']:
            key = field['key']
            if field['type'] != 'multi_choice' or not isinstance(answer.get(key), list):
                continue
            required_details = {option['value'] for option in field['options'] if option.get('requiresDetail')}
            for index, item in enumerate(answer[key]):
                if not isinstance(item, str):
                    continue
                base, _, detail = item.partition('：')
                if base in required_details:
                    if not detail.strip():
                        raise ValueError('请补充所选项目的具体情况。')
                    grouped_descriptions.setdefault(key, {})[base] = item
                    answer[key] = [*answer[key][:index], base, *answer[key][index + 1:]]
    normalized = _validate_and_normalize(q, answer, allow_other=False)
    for key, details in grouped_descriptions.items():
        if key in normalized:
            normalized[key] = [details.get(item, item) for item in normalized[key]]
    if descriptions:
        normalized = [descriptions.get(item, item) for item in normalized]
    if q.get('integer') and isinstance(normalized, float) and not normalized.is_integer():
        raise ValueError(persona_error('v3WholeNumber'))
    if q['answerType'] == 'compound':
        for item in q['inputs']:
            n = normalized.get(item['key'])
            if item.get('integer') and n is not None and int(n) != n:
                raise ValueError(persona_error('v3WholeNumber'))
    if q.get('requiresAllInputs') and not session.get('needMode') == 'narrative':
        required_keys = {field['key'] for field in q.get('inputs', [])}
        if not required_keys.issubset(normalized) or any(normalized[key] not in ('yes', 'no') for key in required_keys):
            raise ValueError(persona_error('v3InformationUnclear'))
    number = q['sourceNumber']
    if number == 32 and isinstance(normalized, list) and not normalized:
        raise ValueError(persona_error('v3InformationUnclear'))
    if number == 22 and not q.get('needsActivityDecision'):
        types = normalized.get('types', [])
        if types != ['几乎不运动/没有计划性运动'] and not normalized.get('frequency'):
            raise ValueError(persona_error('v3ActivityFrequencyRequired'))
        if types == ['几乎不运动/没有计划性运动']:
            normalized.pop('frequency', None)
    if v4 and number == 17 and normalized.get('frequency') == '从不':
        normalized = {'frequency': '从不'}
    if v4 and number == 18 and normalized.get('state') == '从不吸烟' and normalized.get('passiveYears'):
        raise ValueError('请确认是否接触二手烟。')
    if v4 and number == 18 and normalized.get('state') != '目前吸烟' and any(normalized.get(k) for k in ('years', 'cigarettesPerDay')):
        raise ValueError('吸烟状态与吸烟量不一致，请确认。')
    if number == 18 and normalized.get('state') == '从不吸烟':
        normalized.pop('years', None)
        normalized.pop('cigarettesPerDay', None)
    if number in (6, 23):
        texts = normalized.values() if isinstance(normalized, dict) else [normalized]
        if any(str(text).strip() in ('不知道', '不清楚', '拒答', '不想说', '不确定') for text in texts):
            raise ValueError(persona_error('v3InformationUnclear'))
    if v4 and q['answerType'] == 'compound' and isinstance(answer, dict) and set(answer) - {f['key'] for f in q['inputs']}:
        raise ValueError('答案包含本题未定义的字段。')
    return normalized


def active_numbers(bank, session):
    if bank.data.get('runtimePolicy') == 'v4':
        from .formal_v4 import active_numbers as active_v4
        return active_v4(bank, session)
    profile = session.get('profile', {})
    female, age = profile.get('sex') == 'female', profile.get('age', 0)
    ids = [2, 3, 4, 5, 6, 7, 8, 9]
    exercise = has_exercise_evidence(profile)
    for q in bank.questions:
        n, key = q['sourceNumber'], q.get('needKey')
        if n in (15, 16, 19) or n < 10 or not key:
            continue
        if q.get('enabled') and need(session, key) == 'yes':
            if n == 34 and not exercise:
                # 没有运动量就不问“运动后恢复得怎么样”
                continue
            ids.append(n)
    if female:
        pms, menopause = need(session, 'pms') == 'yes', need(session, 'menopause') == 'yes'
        if 40 <= age <= 55 and not pms and not menopause:
            ids.append(14)
            status = value(bank, session, 14)
            pms = status == 'regular'
            menopause = status in ('irregular', 'postmenopause')
        if pms and age <= 55:
            ids.append(15)
        if menopause and 35 <= age <= 55:
            ids.append(16)
    if need(session, 'activity') == 'yes':
        ids.append(19)
    # Finish health branches before the narrative supplement and fixed diet segment.
    ids = ids[:8] + sorted(set(ids[8:]))
    if session.get('needMode') == 'narrative':
        ids.append(21)
    if need(session, 'activity') != 'yes':
        # 运动情况（#22）要排在“运动后恢复”（#34）之前，恢复题才有依据判断是否适用；
        # 没有恢复题时保持原来的顺序（放在固定饮食段之前）。
        if 34 in ids:
            ids.insert(ids.index(34), 22)
        else:
            ids.append(22)
    ids.extend([23, 24, 25, 26])
    if 34 not in ids:
        session.get('profile', {}).pop('v3_q34', None)
    return ids


def next_question(bank, session, *, public=True):
    if session.get('status') != 'collecting':
        return None
    ids = active_numbers(bank, session)
    active = {f'FQ-{n:03d}' for n in ids}
    states = session.setdefault('questionStates', {})
    for q in bank.questions:
        if q['sourceNumber'] == 1:
            continue
        if not q.get('enabled'):
            states[q['id']] = 'pending_configuration'
        elif q['id'] not in active and q['stage'] != 'optional_diet':
            states[q['id']] = 'not_applicable'
        elif states.get(q['id']) == 'not_applicable':
            states.pop(q['id'])
    if bank.data.get('runtimePolicy') == 'v3' and session.get('optionalDietEnabled'):
        ids.extend([27, 28, 29])
    reopened = [qid for qid in session.get('reopenedQuestions', {}) if qid in {f'FQ-{n:03d}' for n in ids}]
    if reopened:
        q = materialize(bank, bank.question(reopened[-1]), session)
        session['stage'] = q['stage']
        return bank.public_question(q, session) if public else q
    for n in ids:
        q = materialize(bank, bank.question(f'FQ-{n:03d}'), session)
        if not complete(bank, session, q):
            session['stage'] = q['stage']
            return bank.public_question(q, session) if public else q
    return None


def required_complete(bank, session):
    return all(complete(bank, session, materialize(bank, bank.question(f'FQ-{n:03d}'), session))
               for n in active_numbers(bank, session))


def answer_question(bank, session, question_id, answer, skipped=False, method='answer', enforce_current=True):
    from .formal_profile import _apply_safety_stop, _event, _upsert_fact, now_iso
    if session.get('status') != 'collecting':
        raise ValueError(persona_error('v3SessionNotCollecting'))
    current = next_question(bank, session, public=False)
    if current is None or enforce_current and current['id'] != question_id:
        raise ValueError(persona_error('v3AnswerCurrent'))
    q = materialize(bank, bank.question(question_id), session)
    if not q.get('enabled') or q['sourceNumber'] not in active_numbers(bank, session) + ([27, 28, 29] if bank.data.get('runtimePolicy') == 'v3' and session.get('optionalDietEnabled') else []):
        raise ValueError(persona_error('v3AnswerCurrent'))
    if skipped:
        if q['required']:
            raise ValueError(persona_error('v3Required'))
        if bank.data.get('runtimePolicy') == 'v4':
            fields = q['profileFields'] + [f['profileField'] for f in q['inputs']]
            for field in fields:
                session['profile'].pop(field, None)
                session.get('profileEvidence', {}).pop(field, None)
        session['questionStates'][question_id] = 'skipped'
        session['answers'][question_id] = {'skipped': True}
    else:
        if q['answerType'] == 'compound' and isinstance(answer, dict):
            answer = {**q.get('prefilledAnswer', {}), **answer}
        normalized = validate(bank, session, q, answer)
        if bank.data.get('runtimePolicy') == 'v3' and q['sourceNumber'] in (30, 31):
            session['personalizedInsights'] = [
                insight for insight in session.get('personalizedInsights', [])
                if insight.get('kind') != 'body_shape_goal_alignment'
            ]
            if q['sourceNumber'] == 30:
                session.pop('bodyShapeObservation', None)
        session['answers'][question_id] = normalized
        session['questionStates'][question_id] = 'answered'
        if bank.data.get('runtimePolicy') == 'v4' and q['sourceNumber'] == 8:
            values = {f'need_{item["key"]}': 'yes' if item['key'] in normalized else 'no'
                      for item in applicable_needs(bank, session)}
        elif q.get('needsActivityDecision'):
            values = {'need_activity': normalized}
        elif q['sourceNumber'] == 21:
            values = {f'need_{key}': 'yes' for key in normalized if key != 'none'}
            if bank.data.get('runtimePolicy') == 'v4':
                first = session['answers'].get('FQ-008')
                for key in set(session['profile'].get('v3_q21') or []) - set(normalized):
                    field = f'need_{key}'
                    if isinstance(first, list):
                        values[field] = 'yes' if key in first else 'no'
                    elif isinstance(first, dict) and key in first:
                        values[field] = first[key]
                    else:
                        session['profile'].pop(field, None)
                        session.get('profileEvidence', {}).pop(field, None)
            values['v3_q21'] = normalized
        elif q['answerType'] == 'compound':
            values = {f['profileField']: normalized[f['key']] for f in q['inputs'] if f['key'] in normalized}
            for f in q['inputs']:
                if f['key'] not in normalized:
                    session['profile'].pop(f['profileField'], None)
        else:
            values = {q['profileFields'][0]: normalized}
        if bank.data.get('runtimePolicy') == 'v4' and q['sourceNumber'] == 23:
            values['diet_meals'] = {meal: [description] for meal, description in v4_diet_meals(normalized).items()}
        record_profile_values(session, q, values, method)
        if q['sourceNumber'] == 8:
            session['needMode'] = 'choices'
            session['questionStates'].pop('FQ-021', None)
            if bank.data.get('runtimePolicy') == 'v4':
                _reset_v4_supplement(session)
        _upsert_fact(session, q, normalized, method)
        if q['sourceNumber'] == 4:
            values_by_key = normalized
            reproductive_stop = values_by_key.get('reproductive') in ('pregnant', 'lactating')
            if reproductive_stop or values_by_key.get('special') == 'yes' or values_by_key.get('acute') == 'yes':
                session['status'] = 'blocked_for_urgent_care' if values_by_key.get('acute') == 'yes' else 'blocked_for_safety_review'
                session['stage'] = 'stopped'
                session['stopReason'] = {'questionId': q['id'], 'code': 'admission_safety',
                                         'message': q['safety']['message']}
                _event(session, 'FORMAL_SAFETY_STOP', session['stopReason'])
        else:
            _apply_safety_stop(session, q, normalized)
        _event(session, 'FORMAL_ANSWER_SAVED', {'questionId': question_id, 'method': method})
        session.setdefault('inputAudit', []).append({'questionId': question_id, 'answer': deepcopy(answer),
                                                   'normalized': normalized, 'method': method, 'at': now_iso()})
    session.setdefault('reopenedQuestions', {}).pop(question_id, None)
    session.setdefault('partialQuestions', {}).pop(question_id, None)
    session.setdefault('v3CandidateAnswers', {}).pop(question_id, None)
    session.setdefault('pendingAnswers', {}).pop(question_id, None)
    session.setdefault('v3FollowUps', {}).pop(question_id, None)
    order = session.setdefault('answerOrder', [])
    if question_id in order: order.remove(question_id)
    order.append(question_id)
    if bank.data.get('runtimePolicy') == 'v3' and q['sourceNumber'] in (3, 9, 30) and 'FQ-031' in session.get('answers', {}):
        session.setdefault('reopenedQuestions', {})['FQ-031'] = True
    session.pop('confirmedProfileRevision', None)
    return session


def review_response(bank, session):
    snapshot = bank.profile_library(session)
    session['stage'] = 'review'
    return {'type': 'review_required', 'stage': 'review', 'revision': snapshot['revision'],
            'text': persona_template('v3ReviewAsk'), 'profile': snapshot,
            'personalizedInsights': deepcopy(session.get('personalizedInsights', [])),
            'confirmLabel': persona_template('v3ReviewConfirm')}


def report_results(bank, session):
    active = active_numbers(bank, session)
    results = []
    v4 = bank.data.get('runtimePolicy') == 'v4'
    from .formal_v4 import SCORED as V4_SCORED, score_v4_question
    for n in V4_SCORED if v4 else SCORED:
        q = bank.question(f'FQ-{n:03d}')
        if n not in active:
            continue
        answer = value(bank, session, n)
        if n == 32 and not v4:
            answer = {'selected': answer, 'complete': complete(bank, session, q)}
        if v4 and session.get('questionStates', {}).get(q['id']) == 'skipped':
            continue
        result = (score_v4_question if v4 else score_v3_question)(n, answer)
        if n == 34 and answer == 'not_applicable':
            result = {'questionNumber': n, 'status': 'not_assessed', 'reason': 'no_recovery_experience'}
        result.update(questionId=q['id'], label=q['sourceMetadata']['信息模块'],
                      sourceReferences=q['scoringSource'], answerRevision=bank.profile_library(session)['revision'])
        results.append(result)
    return results


def _reset_v4_supplement(session):
    for field in ('answers', 'questionStates', 'reopenedQuestions', 'v3CandidateAnswers', 'v3FollowUps'):
        session.get(field, {}).pop('FQ-021', None)
    session['profile'].pop('v3_q21', None)
    session.get('profileEvidence', {}).pop('v3_q21', None)


def accept_narrative_needs(bank, session, interpretation, raw):
    from .formal_profile import _event, now_iso
    q = bank.question('FQ-008')
    allowed = {n['key'] for n in applicable_needs(bank, session)}
    needs = {}
    for key, item in interpretation.needs.items():
        canonical = key[5:] if key.startswith('need_') else key
        if canonical in allowed and item in ('yes', 'no'):
            needs[canonical] = item
    if not needs:
        raise ValueError(persona_error('v3InformationUnclear'))
    for item in bank.data['needs']:
        session.setdefault('profile', {}).pop(f'need_{item["key"]}', None)
        session.setdefault('profileEvidence', {}).pop(f'need_{item["key"]}', None)
    session.setdefault('reopenedQuestions', {}).pop(q['id'], None)
    session.setdefault('questionStates', {}).pop('FQ-021', None)
    if bank.data.get('runtimePolicy') == 'v4':
        _reset_v4_supplement(session)
    record_profile_values(session, q, {f'need_{key}': item for key, item in needs.items()}, 'narrative')
    session['needMode'] = 'narrative'
    session['answers'][q['id']] = needs
    session['questionStates'][q['id']] = 'answered'
    session.setdefault('inputAudit', []).append({'questionId': q['id'], 'raw': raw, 'normalized': needs, 'method': 'narrative', 'at': now_iso()})
    if q['id'] not in session.setdefault('answerOrder', []): session['answerOrder'].append(q['id'])
    session.pop('confirmedProfileRevision', None)
    _event(session, 'FORMAL_NEEDS_NARRATIVE', {'needs': needs})


def store_partial(bank, session, q, values, raw):
    from .formal_profile import _validate_and_normalize, now_iso
    if bank.data.get('runtimePolicy') == 'v4' and q['sourceNumber'] == 23:
        meals = v4_diet_meals(values)
        if not meals:
            return False
        session.setdefault('v3CandidateAnswers', {})[q['id']] = meals
        session.setdefault('inputAudit', []).append({
            'questionId': q['id'], 'raw': raw, 'candidate': meals, 'at': now_iso(),
        })
        return True
    if q['answerType'] == 'single_choice' and isinstance(values, str) and values:
        normalized = validate(bank, session, q, values)
        session.setdefault('v3CandidateAnswers', {})[q['id']] = normalized
        session.setdefault('pendingAnswers', {})[q['id']] = {
            'status': 'awaiting_confirmation', 'candidate': normalized,
        }
        session.setdefault('inputAudit', []).append({
            'questionId': q['id'], 'raw': raw, 'candidate': normalized, 'at': now_iso(),
        })
        return True
    if q['answerType'] == 'multi_choice' and isinstance(values, list) and values:
        normalized = validate(bank, session, q, values)
        session.setdefault('v3CandidateAnswers', {})[q['id']] = list(dict.fromkeys(normalized))
        session.setdefault('inputAudit', []).append({'questionId': q['id'], 'raw': raw, 'candidate': normalized, 'at': now_iso()})
        session.pop('confirmedProfileRevision', None)
        session.setdefault('pendingAnswers', {})[q['id']] = {'status':'awaiting_confirmation','candidate':normalized}
        return True
    if q['answerType'] != 'compound' or not isinstance(values, dict):
        return False
    written = dict(session.get('v3CandidateAnswers', {}).get(q['id'], {}))
    for f in q['inputs']:
        if f['key'] not in values:
            continue
        normalized = _validate_and_normalize({**f, 'answerType': f['type']}, values[f['key']])
        written[f['key']] = normalized
    if written:
        session.setdefault('v3CandidateAnswers', {})[q['id']] = written
        session.setdefault('pendingAnswers', {})[q['id']] = {'status':'awaiting_confirmation','candidate':written}
        session.setdefault('inputAudit', []).append({'questionId': q['id'], 'raw': raw, 'candidate': written, 'at': now_iso()})
        session.pop('confirmedProfileRevision', None)
    return bool(written)
