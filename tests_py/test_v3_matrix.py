from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from service.api import create_assessment_router
from service.engines.formal_profile import (
    FormalQuestionBank,
    answer_formal_question,
    create_formal_session,
    decide_optional_diet,
    finalize_formal_report,
    grant_formal_consent,
    set_subject,
)
from service.engines.formal_v3 import active_numbers, applicable_needs
from service.settings import ROOT
from tests_py.memory_repository import MemoryRepository


@pytest.fixture(autouse=True)
def structured_answer_model_stub(monkeypatch):
    from service.agents.v3_understanding import V3Answer

    async def interpret(question, message, history=None, candidates=None, *, submitted_value=None, **kwargs):
        await asyncio.sleep(0.01)
        return V3Answer(value=submitted_value, complete=True)

    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', interpret)


def prepared():
    bank = FormalQuestionBank.load(ROOT / 'question-bank/active/questions.nutrition-profile-v3.json')
    session = create_formal_session(bank.version)
    set_subject(session, 'self')
    grant_formal_consent(session, True)
    session['profile'].update(age=30, sex='male')
    return bank, session


def default(question):
    if question['sourceNumber'] == 2:
        return 30
    if question['sourceNumber'] == 3:
        return 'male'
    if question['sourceNumber'] == 19:
        return {'highIntensityDays': 2, 'highIntensityMinutes': 30,
                'moderateIntensityDays': 3, 'moderateIntensityMinutes': 30, 'sittingHours': 6}
    if question['answerType'] == 'short_text':
        return '没有'
    if question['answerType'] == 'number':
        return 5
    if question['answerType'] == 'compound':
        result = {}
        for field in question['inputs']:
            if field.get('requiredWhen') and result.get(field['requiredWhen']['field']) not in field['requiredWhen']['values']:
                continue
            if not field.get('required', True):
                continue
            if question['sourceNumber'] == 4:
                result[field['key']] = field['options'][-1]['value']
            elif field['type'] == 'number':
                result[field['key']] = 170 if field['key'] == 'height' else 65 if field['key'] == 'weight' else 0
            elif field['type'] == 'short_text':
                result[field['key']] = '没有'
            elif field['type'] == 'multi_choice':
                result[field['key']] = [field['options'][0]['value']]
            else:
                result[field['key']] = 'no' if any(option['value'] == 'no' for option in field['options']) else field['options'][0]['value']
        return result
    exclusive = next((option['value'] for option in question.get('options', []) if option.get('exclusive')), None)
    value = exclusive or question['options'][0]['value']
    return [value] if question['answerType'] == 'multi_choice' else value


def answer_to_q26(bank, session):
    needs = {need['key']: 'no' for need in applicable_needs(bank, session)}
    for _ in range(100):
        question = bank.next_question(session)
        if question is None:
            pytest.fail('Required questions finished before FQ-026')
        if question['sourceNumber'] == 26:
            return
        answer_formal_question(session, bank, question['id'],
                               needs if question['sourceNumber'] == 8 else default(question))
    pytest.fail('V3 did not reach FQ-026')


@pytest.mark.asyncio
async def test_duplicate_submission_of_final_question_is_serialized():
    bank, session = prepared()
    answer_to_q26(bank, session)
    session['optionalDietDecision'] = 'skipped'
    repository = MemoryRepository()
    await repository.create('owner', session)
    app = FastAPI()
    app.include_router(create_assessment_router(repository, formal_bank=bank))
    path = f'/api/health/sessions/{session["id"]}/answers'
    payload = {'questionId': 'FQ-026', 'value': '纯水/纯茶'}
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        responses = await asyncio.gather(
            client.post(path, headers={'X-User-ID': 'owner'}, json=payload),
            client.post(path, headers={'X-User-ID': 'owner'}, json=payload),
        )
    saved = await repository.get('owner', session['id'])
    assert sorted(response.status_code for response in responses) == [200, 422]
    assert saved['answerOrder'].count('FQ-026') == 1
    assert len(saved['reports']) == 1


def no_needs(bank, age, sex):
    session = create_formal_session(bank.version)
    set_subject(session, 'self')
    grant_formal_consent(session, True)
    session['profile'].update(age=age, sex=sex)
    return {item['key']: 'no' for item in applicable_needs(bank, session)}


def walk(bank, session, overrides=None, needs=None):
    asked = []
    overrides = overrides or {}
    for _ in range(100):
        question = bank.next_question(session)
        if question is None:
            return asked
        number = question['sourceNumber']
        asked.append(number)
        value = needs if number == 8 and needs is not None else overrides.get(number, default(question))
        answer_formal_question(session, bank, question['id'], value)
    pytest.fail('V3 did not terminate')


@pytest.mark.parametrize(
    'age, sex, expected',
    [
        (17, 'female', []),
        (18, 'female', ['trying', 'pregnant', 'lactating']),
        (50, 'female', ['trying', 'pregnant', 'lactating']),
        (51, 'female', []),
        (17, 'male', []),
        (18, 'male', ['partner_trying']),
        (60, 'male', ['partner_trying']),
        (61, 'male', []),
    ],
)
def test_reproductive_field_age_and_sex_boundaries(age, sex, expected):
    bank, session = prepared()
    session['profile'].update(age=age, sex=sex)
    question = bank._materialize_question(bank.question('FQ-004'), session)
    fields = {field['key']: field for field in question['inputs']}
    if not expected:
        assert 'reproductive' not in fields
    else:
        actual = [option['value'] for option in fields['reproductive']['options']
                  if option['value'] != 'none']
        assert actual == expected


@pytest.mark.parametrize(
    'age, expected',
    [(34, {'pms'}), (35, {'pms', 'menopause'}), (55, {'pms', 'menopause'}), (56, set())],
)
def test_applicable_female_needs_boundaries(age, expected):
    bank, session = prepared()
    session['profile'].update(age=age, sex='female')
    actual = {item['key'] for item in applicable_needs(bank, session)}
    assert actual & {'pms', 'menopause'} == expected


@pytest.mark.parametrize(
    'age, menstrual_status, expected_question, unexpected',
    [
        (39, 'regular', 15, 16),
        (40, 'regular', 15, 16),
        (45, 'irregular', 16, 15),
        (55, 'postmenopause', 16, 15),
        (56, 'regular', 15, 16),
        (56, 'irregular', 16, 15),
        (56, 'postmenopause', 16, 15),
    ],
)
def test_q14_routes_menstrual_branches(age, menstrual_status, expected_question, unexpected):
    bank, session = prepared()
    session['profile'].update(age=age, sex='female')
    asked = walk(
        bank,
        session,
        overrides={14: menstrual_status},
        needs=no_needs(bank, age, 'female'),
    )

    if age >= 40 and age <= 55:
        assert 14 in asked
        assert expected_question in asked
        assert unexpected not in asked
        assert asked.index(14) < asked.index(expected_question)
    else:
        assert 14 not in asked
        assert 15 not in asked
        assert 16 not in asked


@pytest.mark.parametrize('age, expected', [(30, {15}), (55, {15, 16}), (56, set())])
def test_stale_female_need_flags_do_not_reopen_age_inapplicable_questions(age, expected):
    bank, session = prepared()
    session['profile'].update(age=age, sex='female', need_pms='yes', need_menopause='yes')
    asked = set(active_numbers(bank, session))
    assert asked & {14, 15, 16} == expected


def test_q8_unknown_is_not_inferred_as_no_and_does_not_activate_sleep():
    bank, session = prepared()
    session['profile'].update(
        **{f'need_{item["key"]}': 'unknown' for item in applicable_needs(bank, session)}
    )
    assert 'FQ-020' not in {
        f'FQ-{number:03d}' for number in active_numbers(bank, session)
    }


def test_q8_explicit_sleep_yes_activates_q20_after_q8():
    bank, session = prepared()
    needs = no_needs(bank, 30, 'male')
    needs['sleep'] = 'yes'
    asked = walk(bank, session, needs=needs)
    assert 8 in asked
    assert 20 in asked
    assert asked.index(8) < asked.index(20)


def test_q34_is_absent_without_exercise_evidence():
    bank, session = prepared()
    needs = no_needs(bank, 30, 'male')
    needs['muscle'] = 'yes'
    asked = walk(
        bank,
        session,
        needs=needs,
        overrides={22: {'types': ['几乎不运动/没有计划性运动']}},
    )
    assert 22 in asked
    assert 34 not in asked


def test_q34_follows_q22_when_exercise_evidence_exists():
    bank, session = prepared()
    needs = no_needs(bank, 30, 'male')
    needs['muscle'] = 'yes'
    asked = walk(
        bank,
        session,
        needs=needs,
        overrides={22: {'types': ['日常步行或散步'], 'frequency': '每周1–2天'}},
    )
    assert 22 in asked
    assert 34 in asked
    assert asked.index(22) < asked.index(34)


@pytest.mark.parametrize('optional_enabled, expected_optional', [(False, []), (True, [27, 28, 29])])
def test_optional_diet_paths_reach_report(optional_enabled, expected_optional):
    bank, session = prepared()
    asked = walk(bank, session, needs=no_needs(bank, 30, 'male'))
    assert bank.next_question(session) is None
    session = decide_optional_diet(session, bank, optional_enabled)
    optional_asked = walk(bank, session)
    assert optional_asked == expected_optional
    session['confirmedProfileRevision'] = bank.profile_library(session)['revision']
    report = finalize_formal_report(session, bank)
    assert report is not None
    assert session['status'] == 'report_ready'


@pytest.mark.parametrize(
    'admission, expected_status',
    [
        ({'special': 'no', 'acute': 'no', 'reproductive': 'pregnant'}, 'blocked_for_safety_review'),
        ({'special': 'no', 'acute': 'no', 'reproductive': 'lactating'}, 'blocked_for_safety_review'),
        ({'special': 'yes', 'acute': 'no', 'reproductive': 'none'}, 'blocked_for_safety_review'),
        ({'special': 'no', 'acute': 'yes', 'reproductive': 'none'}, 'blocked_for_urgent_care'),
    ],
)
def test_q4_admission_safety_stops_without_report(admission, expected_status):
    bank, session = prepared()
    session['profile'].update(age=30, sex='female')
    walk(bank, session, overrides={4: admission})
    assert session['status'] == expected_status
    assert bank.next_question(session) is None
    assert session['reports'] == []


def test_underage_admission_stops_without_report():
    bank, session = prepared()
    answer_formal_question(session, bank, 'FQ-002', 17, enforce_current=False)
    assert session['status'] == 'blocked_for_safety_review'
    assert bank.next_question(session) is None
    assert session['reports'] == []


@pytest.mark.asyncio
async def test_catalog_does_not_require_user_header():
    bank, _ = prepared()
    repository = MemoryRepository()
    app = FastAPI()
    app.include_router(create_assessment_router(repository, formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/api/health/sessions/catalog')
    assert response.status_code == 200
