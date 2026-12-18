import pytest

from service.agents.v3_understanding import V3Answer
from service.engines.formal_profile import FormalQuestionBank
from service.engines.formal_scoring import score_v4_question
from service.engines.formal_v3 import validate
from service.settings import formal_question_bank_path
from tests_py.test_api import advance, app_client, create_to_first_question, default_value


@pytest.fixture(autouse=True)
def stub_model(monkeypatch):
    async def interpret(question, message, submitted_value=None, **kwargs):
        if submitted_value is not None:
            assert kwargs['image_path'] is None
            return V3Answer(value=submitted_value, complete=True)
        if message == '正在吃二甲双胍' and question['id'] != 'FQ-006':
            return V3Answer(correction_question_id='FQ-006', correction_value={'medications': '二甲双胍'},
                            evidence=['二甲双胍'])
        if message == '正在吃二甲双胍':
            return V3Answer(value={'medications': '二甲双胍'}, complete=True)
        if message == '眼睛容易干涩':
            return V3Answer(needs={'eyes': 'yes'})
        if message == '想了解体型、记忆和眼睛，情绪不用':
            return V3Answer(needs={'weight': 'yes', 'memory': 'yes', 'eyes': 'yes', 'stress': 'no'})
        if message == '也想了解皮肤、围绝经期和睡眠':
            return V3Answer(value=['skin', 'menopause', 'sleep'], complete=False,
                            follow_up='是否还有其他诉求？')
        return V3Answer()

    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', interpret)


def test_v4_bank_and_eye_options():
    bank = FormalQuestionBank.load(formal_question_bank_path())
    assert bank.version == 'nutrition-profile-v4'
    numbers = [q['sourceNumber'] for q in bank.questions]
    assert len(numbers) == 33
    assert set(numbers) == set(range(1, 40)) - {19, 28, 31, 37, 38, 39}
    assert numbers.index(9) < numbers.index(8)
    assert bank.question('FQ-005')['stage'] == 'health_concerns'
    assert bank.question('FQ-006')['stage'] == 'medical_history'
    assert bank.question('FQ-024')['required']
    assert not bank.question('FQ-026')['required']
    assert bank.question('FQ-026')['answerType'] == 'single_choice'
    q10 = bank.question('FQ-010')
    assert [o['label'] for o in q10['options']] == [
        '长时间看电子屏幕，或近距离用眼', '畏光', '干涩', '异物感', '眼痛眼酸', '视力不佳', '以上情况均无',
    ]
    for invalid in ('阅读', '看屏幕', '开车或其他驾驶方式', 'environment'):
        with pytest.raises(ValueError):
            validate(bank, {}, q10, [invalid])
    assert [o['label'] for o in bank.question('FQ-030')['options']] == [
        '腰腹部为主', '臀部及大腿为主', '背部及上半身为主', '全身比较均匀', '手臂、背部等局部为主', '不确定',
    ]
    assert not any('tobacco' in o['value'] for o in bank.question('FQ-008')['options'])


async def to_medications(client, *, age=30, sex='male'):
    session_id, current, headers = await create_to_first_question(client)
    values = [(2, age), (3, sex), (4, {'reproductive': 'none', 'special': 'no', 'acute': 'no'}),
              (7, None), (9, {'height': 175, 'weight': 70}), (5, ['none'])]
    for number, answer in values:
        assert current['question']['sourceNumber'] == number
        assert not current['stageSkip']
        current = await advance(client, session_id, current, headers,
                                default_value(current['question']) if answer is None else answer)
    assert current['question']['sourceNumber'] == 6 and not current['stageSkip']
    return session_id, current, headers


@pytest.mark.asyncio
async def test_v4_stages_skip_report_and_deterministic_validation():
    bank, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        base = f'/api/health/sessions/{session_id}'
        forbidden = await client.post(base + '/skip-stage-optionals', headers=headers)
        assert forbidden.status_code == 409
        current = await advance(client, session_id, current, headers, 'none')
        assert current['question']['sourceNumber'] == 8
        current = await advance(client, session_id, current, headers, ['eyes', 'skin', 'activity'])
        snapshot = await repository.get('owner', session_id)
        assert snapshot['profile']['current_medications'] == snapshot['profile']['current_supplements'] == '无'
        assert snapshot['profile']['need_activity'] == 'yes' and snapshot['profile']['need_sleep'] == 'no'
        # 点选 #8 后不再插入“还有没有其他诉求”的 FQ-021，直接进入本轮选填题。
        assert current['question']['sourceNumber'] == 10
        assert current['stageSkip']['questionIds'] == ['FQ-010', 'FQ-011']
        current = (await client.post(base + '/skip-stage-optionals', headers=headers)).json()['next']
        assert current['question']['sourceNumber'] == 22
        current = await advance(client, session_id, current, headers, {'types': ['几乎不运动/没有计划性运动']})
        current = await advance(client, session_id, current, headers, '早餐燕麦，午餐米饭和鱼，晚餐面条')
        assert current['question']['sourceNumber'] == 24
        fields = current['question']['inputs']
        diet = {f['key']: f['options'][0]['value'] for f in fields}
        invalid = dict(diet, dairy_frequency=[f['options'][0]['value'] for f in fields])
        response = await client.post(base + '/answers', headers=headers, json={'questionId': 'FQ-024', 'value': invalid})
        assert response.status_code == 422
        current = await advance(client, session_id, current, headers, diet)
        conflict = [o['value'] for o in current['question']['options'] if o.get('group') == 'stress_eating']
        response = await client.post(base + '/answers', headers=headers, json={'questionId': 'FQ-025', 'value': conflict})
        assert response.status_code == 422
        current = await advance(client, session_id, current, headers, [])
        assert current['stageSkip']['questionIds'] == ['FQ-017', 'FQ-018', 'FQ-026', 'FQ-027', 'FQ-029']
        response = await client.post(base + '/skip-stage-optionals', headers=headers)
        assert response.status_code == 200, response.text
        report = response.json()['next']['report']
        assert 'nutritionScore' not in report
        assert {row['questionNumber'] for row in report['riskTable']} == {22}
        assert report['riskTable'][0]['level'] == 'low' and report['riskTable'][0]['color']
        assert 'dimensionStatus' not in report and '已记录诉求' not in str(report)


@pytest.mark.asyncio
@pytest.mark.parametrize('age,answer,end_status', [
    (65, {'special': 'no', 'acute': 'no'}, 'collecting'),
    (30, {'reproductive': 'none', 'special': 'yes', 'acute': 'no'}, 'blocked_for_safety_review'),
    (65, {'special': 'no', 'acute': 'yes'}, 'blocked_for_urgent_care'),
])
async def test_v4_admission_flat_options_preserve_safety(age, answer, end_status):
    _, _, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await create_to_first_question(client)
        current = await advance(client, session_id, current, headers, age)
        current = await advance(client, session_id, current, headers, 'male')
        q = current['question']
        assert q['sourceNumber'] == 4 and 'selectionGroups' not in q
        assert [option['value'] for option in q['selectionOptions']] == (
            ['reproductive:partner_trying'] * (age <= 60) + ['special:yes', 'acute:yes', 'none']
        )
        assert all('section' not in option for option in q['selectionOptions'])
        reply = await client.post(f'/api/health/sessions/{session_id}/answers', headers=headers,
                                  json={'questionId': q['id'], 'value': answer})
        assert reply.status_code == 200, reply.text
        result = reply.json()
        assert result['session']['answers'][q['id']] == answer
        assert result['session']['status'] == end_status
        if end_status == 'collecting':
            assert result['next']['question']['sourceNumber'] == 7
            assert result['session']['rawMessages'][-1]['text'] == '以上均无'


@pytest.mark.asyncio
@pytest.mark.parametrize('narrative', [False, True])
async def test_v4_supplement_after_initial_required_and_before_all_optionals(narrative):
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client, age=38, sex='female')
        base = f'/api/health/sessions/{session_id}'
        current = await advance(client, session_id, current, headers, 'none')
        if narrative:
            reply = await client.post(base + '/messages', headers=headers, json={'message': '想了解体型、记忆和眼睛，情绪不用'})
            assert reply.status_code == 200, reply.text
            current = reply.json()['next']
        else:
            current = await advance(client, session_id, current, headers, ['weight', 'memory', 'eyes'])
        early = await client.post(base + '/reopen', headers=headers, json={'questionId': 'FQ-021'})
        assert early.status_code == 422
        for number in (30, 36):
            q = current['question']
            assert q['sourceNumber'] == number and not current['stageSkip']
            current = await advance(client, session_id, current, headers, default_value(q))
        if narrative:
            assert current['question']['sourceNumber'] == 21 and not current['stageSkip']
            offered = {option['value'] for option in current['question']['options']}
            assert 'eyes' not in offered and {'skin', 'menopause', 'sleep'} <= offered
            assert 'stress' not in offered
            assert (await client.post(base + '/skip-stage-optionals', headers=headers)).status_code == 409
            reply = await client.post(base + '/messages', headers=headers, json={'message': '也想了解皮肤、围绝经期和睡眠'})
            assert reply.status_code == 200, reply.text
            assert reply.json()['recorded']
            current = reply.json()['next']
        else:
            assert current['question']['sourceNumber'] == 10 and current['stageSkip']['questionIds'] == ['FQ-010']
            current = (await client.post(base + '/skip-stage-optionals', headers=headers)).json()['next']
            assert current['question']['sourceNumber'] == 22
            return
        assert current['question']['sourceNumber'] == 16 and not current['stageSkip']
        assert (await client.post(base + '/skip-stage-optionals', headers=headers)).status_code == 409
        current = await advance(client, session_id, current, headers, default_value(current['question']))
        assert current['question']['sourceNumber'] == 10
        assert current['stageSkip']['questionIds'] == ['FQ-010', 'FQ-011']
        assert current['skip']['allowed']
        skipped = (await client.post(base + '/skip-stage-optionals', headers=headers)).json()
        assert skipped['next']['question']['sourceNumber'] == 22
        saved = await repository.get('owner', session_id)
        assert [qid for qid in saved['answerOrder'] if qid in ('FQ-030', 'FQ-036', 'FQ-021', 'FQ-016')] == [
            'FQ-030', 'FQ-036', 'FQ-021', 'FQ-016',
        ]
        assert saved['answers']['FQ-021'] == ['skin', 'menopause', 'sleep']
        assert all(saved['questionStates'][qid] == 'skipped' for qid in ('FQ-010', 'FQ-011'))
        assert 'FQ-021' not in saved.get('v3FollowUps', {})
        assert saved['profile']['need_eyes'] == saved['profile']['need_skin'] == saved['profile']['need_sleep'] == 'yes'


@pytest.mark.asyncio
async def test_v4_supplement_can_end_with_no_additional_needs():
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        base = f'/api/health/sessions/{session_id}'
        await advance(client, session_id, current, headers, 'none')
        first = await client.post(base + '/messages', headers=headers, json={'message': '眼睛容易干涩'})
        assert first.json()['next']['question']['sourceNumber'] == 21
        unclear = await client.post(base + '/messages', headers=headers, json={'message': '不确定'})
        assert unclear.status_code == 422
        reply = await client.post(base + '/messages', headers=headers, json={'message': '没有了'})
        assert reply.status_code == 200, reply.text
        assert reply.json()['next']['stageSkip']['questionIds'] == ['FQ-010']
        saved = await repository.get('owner', session_id)
        assert saved['answers']['FQ-021'] == [] and saved['profile']['need_eyes'] == 'yes'
        assert 'need_sleep' not in saved['profile']
        assert 'FQ-021' not in saved.get('v3FollowUps', {})

@pytest.mark.asyncio
async def test_medication_text_and_conflict_confirm_before_update():
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        base = f'/api/health/sessions/{session_id}'
        message = {'message': '正在吃二甲双胍', 'draftQuestionId': 'FQ-006', 'draftValue': 'none'}
        reply = await client.post(base + '/messages', headers=headers, json=message)
        assert reply.status_code == 200, reply.text
        assert reply.json()['next']['type'] == 'answer_conflict'
        assert 'current_medications' not in (await repository.get('owner', session_id))['profile']
        await client.post(base + '/resolve-answer-conflict', headers=headers, json={'granted': False})
        assert (await repository.get('owner', session_id))['profile']['current_medications'] == '无'
        reply = await client.post(base + '/messages', headers=headers, json={'message': message['message']})
        assert reply.json()['next']['type'] == 'answer_conflict'
        assert (await repository.get('owner', session_id))['profile']['current_medications'] == '无'
        resolved = await client.post(base + '/resolve-answer-conflict', headers=headers, json={'granted': True})
        assert resolved.status_code == 200, resolved.text
        profile = (await repository.get('owner', session_id))['profile']
        assert profile['current_medications'] == '二甲双胍' and profile['current_supplements'] == '无'


@pytest.mark.asyncio
async def test_v4_narrative_needs_only_record_mentioned_dimensions():
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        base = f'/api/health/sessions/{session_id}'
        await advance(client, session_id, current, headers, 'none')
        reply = await client.post(base + '/messages', headers=headers, json={'message': '眼睛容易干涩'})
        current = reply.json()['next']
        assert current['question']['sourceNumber'] == 21
        assert 'eyes' not in {opt['value'] for opt in current['question']['options']}
        assert not current['stageSkip']
        await advance(client, session_id, current, headers, ['skin'])
        profile = (await repository.get('owner', session_id))['profile']
        assert profile['need_eyes'] == profile['need_skin'] == 'yes'
        assert 'need_sleep' not in profile


@pytest.mark.asyncio
async def test_v4_retrieval_and_reasoning(monkeypatch):
    _, _, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        async def interpret(_, message, knowledge_references, **kwargs):
            assert message == '正在吃二甲双胍'
            assert any(ref['sourceId'] == 'DRG-004' for ref in knowledge_references)
            return V3Answer(value={'medications': '二甲双胍'}, complete=True,
                            reason='二甲双胍对应药物项。', knowledge_source_ids=['DRG-004', 'REF-001'])
        monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', interpret)
        response = await client.post(f'/api/health/sessions/{session_id}/messages', headers=headers,
                                     json={'message': '正在吃二甲双胍'})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload['processingSteps'] == [{'label': '判断依据', 'text': '二甲双胍对应药物项。'}]
        assert payload['knowledgeRetrieval']['status'] == 'matched'
        assert [ref['sourceId'] for ref in payload['knowledgeReferences'] if ref['cited']] == ['DRG-004']
        assert payload['knowledgeReferences'][0]['reviewStatus'] == 'test_only_unreviewed'


@pytest.mark.asyncio
@pytest.mark.parametrize('error,status', [(TimeoutError, 'model_timeout'), (RuntimeError, 'model_unavailable')])
async def test_v4_model_failure_preserves_confirmed_choice(monkeypatch, error, status):
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        async def fail(*args, **kwargs):
            raise error()
        monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', fail)
        response = await client.post(f'/api/health/sessions/{session_id}/answers', headers=headers,
                                     json={'questionId': current['question']['id'], 'value': 'none'})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload['recorded'] and payload['next']['question']['sourceNumber'] == 8
        assert all(not ref.get('cited') for ref in payload['knowledgeReferences'])
        saved = await repository.get('owner', session_id)
        assert saved['modelAnswerAudit'][-1]['status'] == status
        assert saved['profile']['current_medications'] == saved['profile']['current_supplements'] == '无'


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_v4_diet_requires_three_meals_only(partial):
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        current = await advance(client, session_id, current, headers, 'none')
        assert current['question']['sourceNumber'] == 8
        current = await advance(client, session_id, current, headers, ['activity'])
        assert current['question']['sourceNumber'] == 22
        if current.get('stageSkip'):
            current = (await client.post(
                f'/api/health/sessions/{session_id}/skip-stage-optionals', headers=headers,
            )).json()['next']
        assert current['question']['sourceNumber'] == 22
        current = await advance(client, session_id, current, headers, {'types': [current['question']['inputs'][0]['options'][0]['value']]})
        assert current['question']['sourceNumber'] == 23
        if partial:
            response = await client.post(f'/api/health/sessions/{session_id}/messages', headers=headers,
                                         json={'message': '没吃早餐，午餐米饭和鱼，下午茶一块蛋糕，夜宵没吃，饮品无糖茶'})
            assert response.status_code == 200, response.text
            data = response.json()
            assert not data['recorded'] and data['next']['question']['sourceNumber'] == 23
            saved = await repository.get('owner', session_id)
            follow_up = saved['v3FollowUps']['FQ-023']
            assert '晚餐' in follow_up and all(key not in follow_up for key in ('早餐', '午餐', '下午茶', '夜宵', '饮品'))
        response = await client.post(f'/api/health/sessions/{session_id}/messages', headers=headers,
                                     json={'message': '晚餐面条' if partial else '早餐燕麦，午餐米饭和鱼，晚餐面条'})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload['next']['question']['sourceNumber'] == 24
        profile = (await repository.get('owner', session_id))['profile']
        assert profile['diet_meals']['晚餐'] == ['面条']
        assert profile['diet_meals']['早餐'] == ['无' if partial else '燕麦']
        assert profile['diet_meals']['午餐'] == ['米饭和鱼']
        extras = {'下午茶': ['一块蛋糕'], '夜宵': ['没吃'], '饮品': ['无糖茶']}
        assert {key: profile['diet_meals'][key] for key in extras if key in profile['diet_meals']} == (extras if partial else {})



@pytest.mark.parametrize('number,value,score,level', [
    (10, ['screen'], 0, 'low'), (10, ['畏光', '干涩'], 2, 'low'),
    (10, ['畏光', '干涩', '异物感'], 3, 'medium'), (10, ['畏光', '干涩', '异物感', '视力不佳'], 4, 'high'),
    (11, ['1'], 1, 'low'), (11, ['1', '2'], 2, 'medium'), (11, ['5'], 1, 'high'), (11, ['1','2','3','4'], 4, 'high'),
    (17, {'frequency': '从不'}, 0, 'low'),
    (17, {'frequency': '每月一次或以下', 'quantity': '5–6', 'binge': '从不'}, 3, 'medium'),
    (17, {'frequency': '每月一次或以下', 'quantity': '7–9', 'binge': '从不'}, 4, 'high'),
    (18, {'state': '目前吸烟', 'years': 19, 'cigarettesPerDay': 20}, 19, 'medium'),
    (18, {'state': '目前吸烟', 'years': 20, 'cigarettesPerDay': 20}, 20, 'high'),
    (18, {'state': '仅二手烟', 'passiveYears': 21}, 0, 'high'),
    (32, ['none'], 0, 'low'), (32, ['1','2','4','5','6'], 6, 'high'),
    (33, ['1','2','3','4','5','6','7'], 7, 'high'),
    (34, 0, 0, 'high'), (34, 3, 3, 'high'), (34, 4, 4, 'medium'),
    (34, 6, 6, 'medium'), (34, 7, 7, 'low'), (34, 10, 10, 'low'),
    (35, ['1','2'], 2, 'low'), (35, ['8'], 1, 'medium'), (35, ['1','2','4'], 3, 'high'),
    (35, ['8','9','10'], 3, 'high'), (36, ['none'], 0, 'low'), (36, ['1'], 1, 'medium'), (36, ['1','2'], 2, 'high'),
])
def test_v4_scoring_boundaries(number, value, score, level):
    result = score_v4_question(number, value)
    assert (result['rawScore'], result['level']) == (score, level)


def test_v4_split_scores_and_unassessed():
    result = score_v4_question(12, ['脱发增多', '头发细软', '发丝脆弱/易断', '白发增多',
                                    '指甲脆弱、易断', '横向凹陷', '勺状甲（反甲）', '白色横纹'])
    assert result['dimensions']['hair']['rawScore'] == result['dimensions']['nail']['rawScore'] == 4
    assert score_v4_question(18, {'state': '仅二手烟', 'passiveYears': 20})['status'] == 'pending_confirmation'
    assert score_v4_question(34, 'not_applicable')['status'] == 'not_assessed'
    assert score_v4_question(32, ['3', '1'])['status'] == 'not_scored'
    for deleted in (19, 28, 31, 37, 38, 39):
        assert score_v4_question(deleted, ['1'])['status'] == 'not_scored'


@pytest.mark.asyncio
@pytest.mark.parametrize('smoking,expected,risk', [
    ('none', '从不吸烟', 'low'), ('passive', '仅二手烟', None),
])
async def test_v4_drinking_and_smoking_shortcuts_advance(smoking, expected, risk):
    _, repository, client = await app_client(formal_question_bank_path())
    async with client:
        session_id, current, headers = await to_medications(client)
        current = await advance(client, session_id, current, headers, 'none')
        current = await advance(client, session_id, current, headers, ['activity'])
        assert current['question']['sourceNumber'] == 22
        if current.get('stageSkip'):
            current = (await client.post(f'/api/health/sessions/{session_id}/skip-stage-optionals',
                                         headers=headers)).json()['next']
        current = await advance(client, session_id, current, headers, {'types': ['几乎不运动/没有计划性运动']})
        current = await advance(client, session_id, current, headers, '早餐燕麦，午餐米饭，晚餐面条')
        fields = current['question']['inputs']
        current = await advance(client, session_id, current, headers,
                                {field['key']: field['options'][0]['value'] for field in fields})
        current = await advance(client, session_id, current, headers, [])
        assert current['question']['sourceNumber'] == 17
        assert current['question']['autoSubmitShortcut']
        current = await advance(client, session_id, current, headers, 'none')
        assert current['question']['sourceNumber'] == 18
        assert current['question']['autoSubmitShortcut']
        assert current['question']['additionalShortcuts'][0]['value'] == 'passive'
        current = await advance(client, session_id, current, headers, smoking)
        assert (current.get('question') or {}).get('sourceNumber') != 18
        saved = await repository.get('owner', session_id)
        assert saved['answers']['FQ-017'] == {'frequency': '从不'}
        answer = saved['answers']['FQ-018']
        assert answer == {'state': expected}
        result = score_v4_question(18, answer)
        assert result.get('level') == risk
        if risk is None:
            assert result['status'] == 'pending_confirmation'
