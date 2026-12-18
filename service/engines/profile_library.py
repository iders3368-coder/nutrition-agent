"""A Sheet1-shaped, auditable view of the assessment's canonical profile."""

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json

from .formal_scoring import score_v3_question


SCORED_V3_QUESTIONS = (10, 12, 13, 15, 16, 17, 18, 19, 20, 22, 32, 33, 34, 35, 36)


def _dimension_score_rows(bank, session):
    """Project deterministic questionnaire scores into the durable profile."""
    if bank.data.get('runtimePolicy') not in ('v3', 'v4'):
        return []

    # Local import avoids the formal_v3 -> profile_library import cycle.
    from .formal_v3 import active_numbers, complete, value

    active = set(active_numbers(bank, session))
    rows = []
    from .formal_v4 import SCORED as V4_SCORED, score_v4_question
    v4 = bank.data.get('runtimePolicy') == 'v4'
    for number in V4_SCORED if v4 else SCORED_V3_QUESTIONS:
        if number not in active:
            continue
        question = bank.question(f'FQ-{number:03d}')
        answer = value(bank, session, number)
        if number == 32 and not v4:
            answer = {'selected': answer, 'complete': complete(bank, session, question)}
        if v4 and session.get('questionStates', {}).get(question['id']) == 'skipped':
            continue
        if not complete(bank, session, question):
            result = {'questionNumber': number, 'status': 'not_scored', 'reason': 'question_incomplete'}
        else:
            result = (score_v4_question if v4 else score_v3_question)(number, answer)
        if number == 34 and answer == 'not_applicable':
            result = {'questionNumber': number, 'status': 'not_assessed', 'reason': 'no_recovery_experience'}

        base = {
            'questionId': question['id'],
            'questionNumber': number,
            'label': question.get('sourceMetadata', {}).get('信息模块') or question['id'],
            'status': result.get('status'),
            'score': result.get('rawScore'),
            'unit': result.get('unit'),
            'level': result.get('level'),
            'levelMeaning': result.get('levelMeaning'),
            'matchedRules': list(result.get('matchedRules') or []),
            'ruleVersion': result.get('ruleVersion', bank.version),
            'reason': result.get('reason'),
            'sourceReferences': list(question.get('scoringSource') or []),
        }
        nested = result.get('dimensions')
        if nested:
            nested_labels = {'hair': '头发', 'nail': '指甲'}
            for key, detail in nested.items():
                rows.append({
                    **base,
                    'dimensionId': f'{question["id"]}:{key}',
                    'label': nested_labels.get(key, key),
                    'score': detail.get('rawScore'),
                    'unit': detail.get('unit'),
                    'level': detail.get('level'),
                    'levelMeaning': detail.get('levelMeaning'),
                    'matchedRules': list(detail.get('matchedRules') or []),
                    'ruleVersion': detail.get('ruleVersion', bank.version),
                    'reason': detail.get('reason'),
                })
        else:
            rows.append({**base, 'dimensionId': question['id']})
    return rows


def record_profile_values(session, question, values, method='answer'):
    evidence = session.setdefault('profileEvidence', {})
    now = datetime.now(timezone.utc).isoformat()
    for field, value in values.items():
        if session.get('profile', {}).get(field) == value and field in evidence:
            continue
        session['personalizedInsights'] = [
            item for item in session.get('personalizedInsights', [])
            if field not in item.get('evidenceFields', {})
            and question.get('id') not in item.get('sourceQuestionIds', [])
        ]
        if field in ('sex', 'height_cm', 'weight_kg', 'body_shape', 'v3_q31'):
            session['personalizedInsights'] = [item for item in session['personalizedInsights']
                if item.get('kind') != 'body_shape_goal_alignment']
        session.setdefault('profile', {})[field] = deepcopy(value)
        evidence[field] = {
            'questionId': question['id'], 'sourceReference': question.get('sourceReference'),
            'answer': deepcopy(value), 'method': method, 'recordedAt': now,
        }


def question_values(question, session):
    profile = session.get('profile', {})
    if question['answerType'] == 'compound':
        return {f['key']: deepcopy(profile[f['profileField']]) for f in question.get('inputs', [])
                if f.get('profileField') in profile and profile[f['profileField']] not in (None, '', [])}
    fields = question.get('profileFields') or []
    return deepcopy(profile.get(fields[0])) if len(fields) == 1 else None


def profile_library(bank, session):
    rows = []
    profile = session.get('profile', {})
    dimension_scores = _dimension_score_rows(bank, session)
    profile['dimensionScores'] = deepcopy(dimension_scores)
    scores_by_question = {}
    for score in dimension_scores:
        scores_by_question.setdefault(score['questionId'], []).append(deepcopy(score))
    templates = bank.data.get('profileTemplate') or [
        {'questionId': q['id'], 'sourceNumber': q['sourceNumber'],
         'label': q.get('sourceMetadata', {}).get('module', q['id']), 'guidance': '', 'required': q['required']}
        for q in sorted(bank.questions, key=lambda q: q['sourceNumber'])
    ]
    for template in templates:
        q = bank._materialize_question(bank.question(template['questionId']), session)
        definitions = q.get('inputs', []) if q['answerType'] == 'compound' else [
            {'profileField': field, 'key': field, 'label': template['label'],
             'type': q['answerType'], 'options': q.get('options', [])}
            for field in q.get('profileFields', [])
        ]
        if bank.data.get('runtimePolicy') == 'v4' and q['sourceNumber'] == 8:
            definitions = [{'key': o['value'], 'profileField': 'need_' + o['value'],
                            'label': o['label'], 'required': False,
                            'options': [{'value': 'yes', 'label': '有需求'}, {'value': 'no', 'label': '无需求'}]}
                           for o in q['options']]
        answer = question_values(q, session)
        def _hidden_by_dependency(item):
            condition = item.get('hiddenWhen')
            if not condition:
                return False
            raw = (answer or {}).get(condition['field'])
            values = raw if isinstance(raw, list) else [raw]
            return any(value in condition['values'] for value in values)

        applicable = [f for f in definitions if not _hidden_by_dependency(f) and (not f.get('requiredWhen')
                      or f['requiredWhen']['values'] and (answer or {}).get(f['requiredWhen']['field']) in f['requiredWhen']['values'])]
        values = {f['profileField']: deepcopy(profile[f['profileField']]) for f in applicable
                  if f.get('profileField') in profile and profile[f['profileField']] not in (None, '', [])}
        missing = [f['profileField'] for f in applicable if f.get('required', True) and f.get('profileField') not in values]
        state = session.get('questionStates', {}).get(q['id'])
        status = ('filled' if values and not missing else 'partial' if values else
                  'not_applicable' if state == 'not_applicable' else
                  'skipped' if state == 'skipped' or not q['required'] and session.get('optionalDietDecision') == 'skipped' else 'unfilled')
        partial = (session.get('partialQuestions') or {}).get(q['id'])
        if partial:
            status = 'partial'
        if bank.data.get('runtimePolicy') in ('v3', 'v4'):
            if not q.get('enabled', True):
                status = 'pending_configuration'
            elif state == 'not_applicable':
                status = 'not_applicable'
        displayed = []
        for f in applicable:
            if f.get('profileField') not in values:
                continue
            value = values[f['profileField']]
            labels = {o['value']: o['label'] for o in f.get('options', [])}
            text = '、'.join(labels.get(v, str(v)) for v in value) if isinstance(value, list) else labels.get(value, str(value))
            grouped = q['answerType'] == 'compound' or q['sourceNumber'] == 8 and bank.data.get('runtimePolicy') == 'v4'
            displayed.append(f"{f['label']}：{text}" if grouped else text)
        evidence = {}
        for field in values:
            evidence[field] = deepcopy(session.get('profileEvidence', {}).get(field) or {
                'questionId': q['id'], 'sourceReference': q.get('sourceReference'), 'method': 'existing_profile',
            })
        rows.append({**deepcopy(template), 'values': values,
                     'displayValue': '；'.join(displayed) + (
                         f"（待补充：{'、'.join(partial['missing'])}）" if partial and partial.get('missing') else ''
                     ),
                     'status': status, 'missingFields': missing, 'evidence': evidence,
                     'scores': scores_by_question.get(q['id'], [])})
    revision_data = json.dumps({'profile': profile, 'states': session.get('questionStates', {}),
                                'personalizedInsights': session.get('personalizedInsights', []),
                                'optionalDietDecision': session.get('optionalDietDecision')}, ensure_ascii=False, sort_keys=True)
    return {'sessionId': session['id'], 'bankVersion': session['bankVersion'],
            'assessedPerson': deepcopy(session.get('assessedPerson')),
            'revision': sha256(revision_data.encode()).hexdigest()[:16],
            'dimensionScores': deepcopy(dimension_scores),
            'rows': rows, 'summary': {status: sum(row['status'] == status for row in rows)
                                    for status in ('filled', 'partial', 'unfilled', 'not_applicable', 'skipped', 'pending_configuration')}}
