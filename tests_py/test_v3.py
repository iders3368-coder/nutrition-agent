from copy import deepcopy
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from service.engines.formal_profile import (FormalQuestionBank, answer_formal_question, create_formal_session,
                                          set_subject, grant_formal_consent, finalize_formal_report)
from service.engines.formal_scoring import score_v3_question
from service.engines.formal_v3 import applicable_needs, accept_narrative_needs, report_results
from service.engines.profile_library import profile_library
from service.settings import ROOT, formal_question_bank_path
from tests_py.memory_repository import MemoryRepository



@pytest.fixture(autouse=True)
def structured_answer_model_stub(monkeypatch):
    from service.agents.v3_understanding import V3Answer
    async def interpret(question, message, history=None, candidates=None, *, submitted_value=None, **kwargs):
        return V3Answer(value=submitted_value, complete=True)
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', interpret)


def prepared():
    bank = FormalQuestionBank.load(ROOT / 'question-bank/active/questions.nutrition-profile-v3.json')
    session = create_formal_session(bank.version)
    set_subject(session, 'self')
    grant_formal_consent(session, True)
    return bank, session


def test_model_shape_normalization_does_not_invent_options():
    from service.agents.v3_understanding import normalize_answer_shape
    bank,_=prepared();q=bank.question('FQ-032')
    for value in ('none',{'selected':['none']},{'v3_q32':['none']}):
        assert normalize_answer_shape(q,value)==['none']
    assert normalize_answer_shape(q,{'unknown':['none']})=={'unknown':['none']}
    assert normalize_answer_shape(q,'unknown')=='unknown'


def test_model_exact_labels_normalize_to_canonical_values():
    from service.agents.v3_understanding import normalize_answer_labels
    bank,s=prepared();s['profile'].update(age=30,sex='female')
    q4=bank._materialize_question(bank.question('FQ-004'),s)
    assert normalize_answer_labels(q4,{'reproductive':'怀孕'})['reproductive']=='pregnant'
    assert normalize_answer_labels(q4,{'reproductive':'疑似怀孕'})['reproductive']=='疑似怀孕'
    q22=bank._materialize_question(bank.question('FQ-022'),s)
    value={'types':['日常步行或散步'],'frequency':'每周1–2天'}
    assert normalize_answer_labels(q22,value)=={'types':['日常步行或散步'],'frequency':'每周1–2天'}


def default(q):
    if q['sourceNumber'] == 2: return 30
    if q['sourceNumber'] == 3: return 'male'
    if q['sourceNumber'] == 19: return {'highIntensityDays': 2, 'highIntensityMinutes': 30,
                                       'moderateIntensityDays': 3, 'moderateIntensityMinutes': 30,
                                       'sittingHours': 6}
    if q['answerType'] == 'short_text': return '没有'
    if q['answerType'] == 'number': return 5
    if q['answerType'] == 'compound':
        result = {}
        for f in q['inputs']:
            if f.get('requiredWhen') and result.get(f['requiredWhen']['field']) not in f['requiredWhen']['values']: continue
            if not f.get('required', True): continue
            if q['sourceNumber'] == 4: result[f['key']] = f['options'][-1]['value']
            elif f['type'] == 'number': result[f['key']] = 170 if f['key']=='height' else 65 if f['key']=='weight' else 0
            elif f['type'] == 'short_text': result[f['key']] = '没有'
            elif f['type'] == 'multi_choice': result[f['key']] = [f['options'][0]['value']]
            else: result[f['key']] = 'no' if f['key'].startswith(('weight','energy','immunity','eyes','skin','hair','muscle','joints','stress','sleep','pms','menopause','tobacco','activity','nutrition','aging','memory')) and any(o['value']=='no' for o in f['options']) else f['options'][0]['value']
        return result
    none = next((o['value'] for o in q['options'] if o.get('exclusive')), q['options'][0]['value'])
    return [none] if q['answerType']=='multi_choice' else none


def walk(bank, session, overrides=None):
    asked = []
    for _ in range(100):
        q = bank.next_question(session)
        if q is None: break
        asked.append(q['sourceNumber'])
        answer_formal_question(session, bank, q['id'], (overrides or {}).get(q['sourceNumber'], default(q)))
    else: pytest.fail('V3 did not terminate')
    return asked


@pytest.mark.parametrize('selected,score', [(['none'],1), (['3'],0), (['1'],2), (['1','2','3'],2), (['1','2','4','5','6'],6)])
def test_fatigue_item_level_reverse(selected,score):
    result=score_v3_question(32,{'selected':selected,'complete':True})
    assert result['rawScore']==score
    assert score_v3_question(32,{'selected':selected,'complete':False})['status']=='not_scored'


@pytest.mark.parametrize('answer,score,level', [
    ({'frequency':'从不'},0,'low'),
    ({'frequency':'每月二至四次','quantity':'0–2','binge':'从不'},2,'low'),
    ({'frequency':'每周两至三次','quantity':'3–4','binge':'从不'},4,'medium'),
    ({'frequency':'每月一次或以下','quantity':'7–9','binge':'从不'},4,'high'),
    ({'frequency':'每月一次或以下','quantity':'0–2','binge':'每周一次'},4,'high')])
def test_alcohol_j_column(answer,score,level):
    result=score_v3_question(17,answer)
    assert (result['rawScore'],result['level'])==(score,level)


@pytest.mark.parametrize('days,minutes,level', [(5,29.95,'low'),(5,30,'medium'),(5,60,'medium'),(5,60.1,'high')])
def test_met_boundaries(days,minutes,level):
    r=score_v3_question(19,dict(highIntensityDays=0,highIntensityMinutes=0,moderateIntensityDays=days,moderateIntensityMinutes=minutes))
    assert r['level']==level and r['levelMeaning']=='活动量'


def test_smoking_cumulative_priority_and_secondhand():
    assert score_v3_question(18,dict(state='已戒烟≥15年',years=20,cigarettesPerDay=20))['level']=='high'
    assert score_v3_question(18,dict(state='已戒烟≥15年',years=19,cigarettesPerDay=20))['level']=='low'
    assert score_v3_question(18,dict(state='已戒烟≥15年',years=19.999,cigarettesPerDay=20))['level']=='low'
    assert score_v3_question(18,dict(state='不吸烟，但与二手烟生活超过20年'))['level']=='high'


@pytest.mark.parametrize('number,answer,score,level', [
    (10,['开车或其他驾驶方式'],1,'high'), (10,['screen','environment'],0,'low'),
    (13,['经常感到紧张或压力很大'],1,'high'),
    (15,['1','2','3','4','9'],4,'high'), (15,['1','2','3','4'],4,'medium'),
    (15,['9'],0,'medium'), (16,['1','2','3','4'],4,'high'),
    (20,['睡眠问题已经对生活造成影响'],1,'high'), (20,['平均每日睡眠少于7小时'],0,'low'),
    (33,['1','2','3'],3,'medium'),(34,3,3,'high'),(34,4,4,'medium'),(34,7,7,'low'),
    (35,['4'],1,'medium'),(35,['1','2','4'],3,'high'),(35,['8','9','10'],3,'high'),
    (36,['1','2'],2,'high')])
def test_questionnaire_override_and_direction(number,answer,score,level):
    result=score_v3_question(number,answer)
    assert (result['rawScore'],result['level'])==(score,level)


def test_default_v3_and_no_demand_fixed_diet_flow():
    assert formal_question_bank_path().name=='questions.nutrition-profile-v3.json'
    bank,session=prepared()
    asked=walk(bank,session)
    assert asked==[2,3,4,5,6,7,8,9,22,23,24,25,26]
    assert bank.required_complete(session)
    assert finalize_formal_report(session,bank) is None
    assert len(bank.question('FQ-030')['options'])==8
    assert session['questionStates']['FQ-030']=='not_applicable'


def test_profile_library_keeps_incomplete_scores_unscored():
    bank, session = prepared()
    library = profile_library(bank, session)

    scores = {item['questionId']: item for item in library['dimensionScores']}
    assert scores['FQ-022']['status'] == 'not_scored'
    assert scores['FQ-022']['score'] is None
    assert scores['FQ-022']['level'] is None
    assert session['profile']['dimensionScores'] == library['dimensionScores']


def test_profile_library_persists_each_dimension_score_and_level():
    bank, session = prepared()
    needs = {item['key']: 'yes' for item in bank.data['needs']}
    walk(bank, session, {
        2: 30, 3: 'female', 4: {'reproductive': 'none', 'special': 'no', 'acute': 'no'},
        8: needs, 12: ['脱发增多', '指甲脆弱、易断'],
        15: ['1', '2', '3', '4'], 16: ['1', '2', '3', '4'],
    })
    library = profile_library(bank, session)

    by_id = {item['dimensionId']: item for item in library['dimensionScores']}
    assert by_id['FQ-010']['score'] is not None
    assert by_id['FQ-010']['level'] in {'low', 'medium', 'high'}
    assert by_id['FQ-012:hair']['score'] == 1
    assert by_id['FQ-012:hair']['level'] == 'medium'
    assert by_id['FQ-012:nail']['score'] == 1
    assert by_id['FQ-012:nail']['level'] == 'medium'
    row = next(item for item in library['rows'] if item['questionId'] == 'FQ-012')
    assert {item['dimensionId'] for item in row['scores']} == {'FQ-012:hair', 'FQ-012:nail'}


def test_imported_prompts_do_not_contain_lettered_or_numbered_choice_rows():
    import re
    bank,_=prepared()
    for n in range(1,40):
        try:
            text=bank.question(f'FQ-{n:03d}')['text']
        except KeyError:
            continue  # #37–#39 已按用户决定移出题库
        assert not re.search(r'(?m)^\s*(?:[a-f]\s*[.、．)]|\d+\s*[.、．)])\s+',text,re.I), (n,text)
    assert bank.question('FQ-013')['text']=='最近一个月，您是否经常出现以下压力感受？可多选。'


def test_need_selector_rejects_partial_structured_submission():
    from service.engines.formal_v3 import validate
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    with pytest.raises(ValueError):
        validate(bank,s,q,{'weight':'yes','energy':'yes'})
    assert bank.question('FQ-008').get('requiresAllInputs') is True


@pytest.mark.asyncio
async def test_structured_selection_falls_back_after_model_timeout_without_stranded_state(monkeypatch):
    from service.api import create_assessment_router
    async def timeout(*args,**kwargs): raise TimeoutError('model timeout')
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3',timeout)
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    needs={item['key']:'no' for item in applicable_needs(bank,s)};needs['stress']='yes'
    answer_formal_question(s,bank,'FQ-008',needs)
    while (q:=bank.next_question(s))['sourceNumber']!=13:
        answer_formal_question(s,bank,q['id'],default(q))
    repo=MemoryRepository();await repo.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repo,formal_bank=bank))
    selection=[bank.question('FQ-013')['options'][0]['value']]
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/answers',headers={'X-User-ID':'test'},
            json={'questionId':'FQ-013','value':selection})
    saved=await repo.get('test',s['id'])
    assert r.status_code==200
    assert saved['answers']['FQ-013']==selection
    assert r.json()['next']['question']['id']!='FQ-013'
    assert '超时' in r.json()['notice']
    assert saved['modelAnswerAudit'][-1]['status']=='model_unavailable_or_timed_out'


def test_weight_goal_is_single_choice_and_body_images_are_filtered_by_sex():
    bank,s=prepared()
    assert bank.question('FQ-031')['answerType']=='single_choice'
    assert bank.question('FQ-031')['text'].endswith('请选择一项。')
    q4=bank.question('FQ-004')
    from service.engines.formal_v3 import materialize
    q4=materialize(bank,q4,s)
    assert len([o for o in q4['selectionOptions'] if o['value']=='none'])==1
    assert q4['selectionOptions'][-1]['label']=='以上均无'
    assert [g['label'] for g in q4['selectionGroups']]==['B. 特殊健康状况或近3个月内重大手术','C. 近期急性症状']
    s['profile'].update(age=30,sex='male')
    q4=materialize(bank,bank.question('FQ-004'),s)
    assert [g['label'] for g in q4['selectionGroups']]==['A. 生育状态','B. 特殊健康状况或近3个月内重大手术','C. 近期急性症状']
    assert [o['label'] for o in q4['selectionOptions'] if o.get('section')]==['与伴侣备孕', '近3个月内重大手术，或正在接受肿瘤治疗/透析，或存在肝功能异常（脂肪肝除外）、进食障碍、营养不良、心衰、器官移植等情况', '近期有胸痛、呕血、黑便/便血、持续或剧烈腹痛、持续呕吐、明显呼吸困难等任一情况']  # options carry only the label; the A/B/C prefix belongs to the section heading
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    needs={item['key']:'no' for item in applicable_needs(bank,s)}
    needs['weight']='yes'
    answer_formal_question(s,bank,q['id'],needs)
    answer_formal_question(s,bank,'FQ-009',{'height':170,'weight':70})
    assert bank.next_question(s)['sourceNumber']==30
    assert [o['value'] for o in bank.next_question(s)['options']]==['male_1','male_3','male_5','male_7']


@pytest.mark.asyncio
async def test_complete_admission_selection_is_not_reasked_if_model_marks_it_incomplete(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    async def incomplete(*args,**kwargs):
        return V3Answer(complete=False,missing=['未选中的类别'],follow_up='还有其他情况吗？')
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3',incomplete)
    bank,s=prepared()
    answer_formal_question(s,bank,'FQ-002',30);answer_formal_question(s,bank,'FQ-003','female')
    repo=MemoryRepository();await repo.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repo,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/answers',headers={'X-User-ID':'test'},
            json={'questionId':'FQ-004','value':{'reproductive':'none','special':'no','acute':'no'}})
    saved=await repo.get('test',s['id'])
    assert r.status_code==200
    assert saved['answers']['FQ-004']=={'reproductive':'none','special':'no','acute':'no'}
    assert r.json()['next']['question']['id']=='FQ-005'
    assert not saved.get('partialQuestions',{}).get('FQ-004')



@pytest.mark.asyncio
async def test_api_rejects_incomplete_need_choices_without_mutating_profile(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    async def interpret(*args,**kwargs):
        return V3Answer(value={'need_weight':'yes'},complete=True)
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3',interpret)
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    repo=MemoryRepository();await repo.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repo,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/answers',headers={'X-User-ID':'test'},json={'questionId':'FQ-008','value':{'weight':'yes'}})
    assert r.status_code==422
    assert 'need_weight' not in s['profile']
    assert bank.next_question(s)['sourceNumber']==8


@pytest.mark.parametrize('n,value', [(2,17),(4,{'reproductive':'pregnant','special':'no','acute':'no'}),
                                     (4,{'reproductive':'none','special':'no','acute':'yes'}),
                                     (4,{'reproductive':'none','special':'yes','acute':'no'})])
def test_admission_stop(n,value):
    bank,s=prepared()
    for k in [2,3,4]:
        if s['status']!='collecting': break
        q=bank.next_question(s)
        answer_formal_question(s,bank,q['id'], value if k==n else 30 if k==2 else 'female' if k==3 else
                               {'reproductive':'none','special':'no','acute':'no'})
    assert s['status'].startswith('blocked')
    assert not s['reports']


def test_group_missing_and_invalid_score_options_rejected():
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=6:
        answer_formal_question(s,bank,q['id'],default(q))
    with pytest.raises(ValueError): answer_formal_question(s,bank,q['id'],{'medications':'没有'})
    assert 'current_supplements' not in s['profile']


def test_high_and_low_blood_pressure_are_mutually_exclusive():
    bank,s=prepared()
    pressure={option['value']:option for option in bank.question('FQ-005')['options']
              if option['value'] in ('高血压','低血压')}
    assert pressure['高血压']['group']==pressure['低血压']['group']=='blood_pressure'
    while (q:=bank.next_question(s))['sourceNumber']!=5:
        answer_formal_question(s,bank,q['id'],default(q))
    with pytest.raises(ValueError): answer_formal_question(s,bank,'FQ-005',['高血压','低血压'])
    assert 'known_conditions' not in s['profile']


def test_partial_rating_is_candidate_and_other_description_is_retained():
    from service.engines.formal_v3 import store_partial, validate
    bank,s=prepared()
    q=bank.question('FQ-032')
    assert store_partial(bank,s,q,['1'],'我很快感到疲倦')
    assert s['v3CandidateAnswers'][q['id']]==['1']
    assert not bank.is_complete(q,s)
    assert 'v3_q32' not in s['profile']
    assert validate(bank,s,bank.question('FQ-005'),['other：医生告知偏头痛'])==['other：医生告知偏头痛']


@pytest.mark.asyncio
async def test_model_failure_keeps_answer_unwritten(monkeypatch):
    from service.api import create_assessment_router
    import service.agents.v3_understanding as interpreter
    async def unavailable(*args,**kwargs):
        raise RuntimeError('gateway unavailable')
    monkeypatch.setattr(interpreter,'interpret_v3',unavailable)
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    repository=MemoryRepository();await repository.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repository,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/messages',headers={'X-User-ID':'test'},json={'message':'我睡眠不好'})
        assert r.status_code==422
        assert 'need_sleep' not in s['profile']
        assert bank.next_question(s)['sourceNumber']==8


@pytest.mark.asyncio
async def test_ambiguous_v3_answer_is_saved_as_raw_and_targeted_clarification(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    import service.agents.v3_understanding as interpreter
    calls=[]
    async def interpret(question,message,history=None,candidates=None,**kwargs):
        calls.append((message,history,candidates))
        return V3Answer(complete=False,missing=['医生告知的具体疾病'],follow_up='您具体确诊了哪些疾病？')
    monkeypatch.setattr(interpreter,'interpret_v3',interpret)
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=5:
        answer_formal_question(s,bank,q['id'],default(q))
    repository=MemoryRepository();await repository.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repository,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/messages',headers={'X-User-ID':'test'},json={'message':'最近身体不太舒服'})
    saved=await repository.get('test',s['id'])
    assert r.status_code==200
    assert not saved.get('partialQuestions',{}).get('FQ-005')
    assert not saved.get('v3CandidateAnswers',{}).get('FQ-005')
    assert 'known_conditions' not in saved['profile']
    assert saved['rawMessages'][-1]['status']=='clarification_needed'
    assert r.json()['next']['question']['text']=='您具体确诊了哪些疾病？'
    assert calls[0][1]==[]


@pytest.mark.asyncio
async def test_v3_followup_receives_prior_turn_and_compound_candidate_is_merged(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    import service.agents.v3_understanding as interpreter
    calls=[]
    async def interpret(question,message,history=None,candidates=None,**kwargs):
        calls.append((message,history,candidates))
        if len(calls)==1:
            return V3Answer(value={'reproductive':'trying'},complete=False,missing=['special','acute'],follow_up='是否有特殊健康状况或近期急性症状？')
        return V3Answer(value={'special':'no','acute':'no'},complete=True)
    monkeypatch.setattr(interpreter,'interpret_v3',interpret)
    bank,s=prepared()
    # Advance to admission screening with an applicable reproductive input.
    for qid,value in [('FQ-002',30),('FQ-003','female')]:
        answer_formal_question(s,bank,qid,value)
    repository=MemoryRepository();await repository.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repository,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        url=f'/api/health/sessions/{s["id"]}/messages';headers={'X-User-ID':'test'}
        first=await client.post(url,headers=headers,json={'message':'我在备孕'})
        second=await client.post(url,headers=headers,json={'message':'没有特殊情况，也没有急性症状'})
    assert first.status_code==second.status_code==200
    saved=await repository.get('test',s['id'])
    assert calls[1][1]==['我在备孕']
    assert calls[1][2]=={'reproductive':'trying'}
    assert saved['answers']['FQ-004']=={'reproductive':'trying','special':'no','acute':'no'}
    assert 'FQ-004' not in saved.get('v3CandidateAnswers',{})


@pytest.mark.asyncio
async def test_every_structured_answer_is_sent_to_model_and_body_shape_image_reaches_vision(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    import service.agents.v3_understanding as interpreter
    calls=[]
    async def interpret(question,message,history=None,candidates=None,*,submitted_value=None,image_path=None,**kwargs):
        calls.append((question['sourceNumber'],submitted_value,image_path))
        if question['sourceNumber']==30:
            return V3Answer(value=submitted_value,complete=True,body_shape_observation='整体偏瘦')
        return V3Answer(value=submitted_value,complete=True,goal_compatibility='potential_conflict',
                        body_shape_observation='整体偏瘦',personalized_note='根据您选择的体型示意，整体偏瘦，减重减脂目标可能不适合；建议先核对实际健康情况。')
    monkeypatch.setattr(interpreter,'interpret_v3',interpret)
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],'female' if q['sourceNumber']==3 else default(q))
    needs={item['key']:'no' for item in applicable_needs(bank,s)};needs['weight']='yes'
    answer_formal_question(s,bank,'FQ-008',needs)
    answer_formal_question(s,bank,'FQ-009',{'height':165,'weight':48})
    assert bank.next_question(s)['sourceNumber']==30
    repository=MemoryRepository();await repository.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repository,formal_bank=bank))
    headers={'X-User-ID':'test'};base=f'/api/health/sessions/{s["id"]}'
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        first=await client.post(base+'/answers',headers=headers,json={'questionId':'FQ-030','value':'female_1'})
        assert first.status_code==200,first.text
        assert first.json()['next']['question']['id']=='FQ-031'
        second=await client.post(base+'/answers',headers=headers,json={'questionId':'FQ-031','value':'减重/减脂'})
    saved=await repository.get('test',s['id'])
    assert second.status_code==200,second.text
    assert [call[0] for call in calls]==[30,31]
    assert calls[0][2].name=='female-1.png' and calls[1][2].name=='female-1.png'
    assert second.json()['notice'].startswith('根据您选择的体型示意')
    assert saved['personalizedInsights'][0]['status']=='awaiting_user_review'
    from service.engines.formal_v3 import review_response
    assert review_response(bank,saved)['personalizedInsights'][0]['text']==saved['personalizedInsights'][0]['text']
    walk(bank,saved)
    saved['optionalDietDecision']='skipped'
    saved['confirmedProfileRevision']=bank.profile_library(saved)['revision']
    report=finalize_formal_report(saved,bank)
    assert 'personalizedInsights' not in report
    assert report['finalReport']['sections']
    assert saved['personalizedInsights'][0]['status']=='awaiting_user_review'


@pytest.mark.asyncio
async def test_all_active_question_types_call_model_and_context_notes_have_verified_evidence(monkeypatch):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer, PersonalizedInsight
    calls=[]
    async def interpret(question,message,*,submitted_value=None,**kwargs):
        calls.append((question['sourceNumber'],kwargs.get('answer_mode'),kwargs.get('profile_context')))
        insights=[]
        if question['sourceNumber']==23:
            insights=[PersonalizedInsight(title='饮食反馈',text='这是有来源的待核对提示。',evidence_fields={'diet_description':submitted_value}),
                      PersonalizedInsight(title='幻觉',text='不应写入',evidence_fields={'unknown_field':'yes'})]
        return V3Answer(value=submitted_value,complete=True,insights=insights)
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3',interpret)
    bank,s=prepared();repo=MemoryRepository();await repo.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repo,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        for _ in range(60):
            saved=await repo.get('test',s['id'])
            q=bank.next_question(saved)
            if not q: break
            value=default(q)
            if q['sourceNumber']==8: value={item['key']:'yes' for item in applicable_needs(bank,saved)}
            r=await client.post(f'/api/health/sessions/{s["id"]}/answers',headers={'X-User-ID':'test'},
                json={'questionId':q['id'],'value':value})
            assert r.status_code==200,r.text
        else: pytest.fail('Did not finish assessment')
    saved=await repo.get('test',s['id'])
    assert {2,3,4,5,6,7,8,9,10,17,18,19,23,24,30,31,32,34}<=set(item[0] for item in calls)
    assert all(mode=='structured' for _,mode,_ in calls)
    notes=[x for x in saved['personalizedInsights'] if x['kind']=='contextual_observation']
    assert len(notes)==1 and notes[0]['title']=='饮食反馈'
    before=bank.profile_library(saved)['revision']
    from service.engines.profile_library import record_profile_values
    record_profile_values(saved,bank.question('FQ-023'),{'diet_description':'新饮食记录'})
    assert not any(x['kind']=='contextual_observation' for x in saved['personalizedInsights'])
    assert bank.profile_library(saved)['revision']!=before


@pytest.mark.asyncio
@pytest.mark.parametrize('model_state',['complete','incomplete','unavailable'])
async def test_model_cannot_change_explicit_safety_selection(monkeypatch,model_state):
    from service.api import create_assessment_router
    from service.agents.v3_understanding import V3Answer
    async def interpret(*args,**kwargs):
        if model_state=='unavailable': raise RuntimeError('gateway unavailable')
        return V3Answer(value={'reproductive':'none','special':'no','acute':'no'},complete=model_state=='complete')
    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3',interpret)
    bank,s=prepared()
    for qid,val in [('FQ-002',30),('FQ-003','female')]: answer_formal_question(s,bank,qid,val)
    repo=MemoryRepository();await repo.create('test',s)
    app=FastAPI();app.include_router(create_assessment_router(repo,formal_bank=bank))
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        r=await client.post(f'/api/health/sessions/{s["id"]}/answers',headers={'X-User-ID':'test'},
            json={'questionId':'FQ-004','value':{'reproductive':'pregnant','special':'no','acute':'no'}})
    saved=await repo.get('test',s['id'])
    assert r.status_code==200 and saved['status']=='blocked_for_safety_review'


def test_all_available_branches_produce_scores_without_body_image_block():
    bank,s=prepared()
    needs={n['key']:'yes' for n in applicable_needs(bank,{'profile':{'sex':'female','age':45}})}
    asked=walk(bank,s,{2:45,3:'female',8:needs,30:'female_3',34:8,22:{'types':['日常步行或散步'],'frequency':'每周3–4天'}})
    assert 30 in asked and 31 in asked and 19 in asked and 22 not in asked
    assert {10,11,12,13,15,16,17,18,19,20,31,32,33,34,35,36}<=set(asked)
    results=report_results(bank,s)
    assert len(results)==14 and all(r['status']=='scored' for r in results)


def test_recovery_question_is_skipped_without_exercise():
    bank,s=prepared()
    needs={n['key']:'no' for n in applicable_needs(bank,{'profile':{'sex':'male','age':30}})}
    needs['muscle']='yes'
    asked=walk(bank,s,{8:needs})
    assert 22 in asked and 34 not in asked
    assert not any(r['questionNumber']==34 for r in report_results(bank,s))


def test_recovery_question_follows_reported_exercise():
    bank,s=prepared()
    needs={n['key']:'no' for n in applicable_needs(bank,{'profile':{'sex':'male','age':30}})}
    needs['muscle']='yes'
    asked=walk(bank,s,{8:needs,22:{'types':['日常步行或散步'],'frequency':'每周3–4天'},34:7})
    assert asked.index(22)<asked.index(34)
    assert next(r for r in report_results(bank,s) if r['questionNumber']==34)['status']=='scored'


def test_narrative_supplement_reactivates_branch_and_unknown_not_no():
    from service.agents.v3_understanding import V3Answer
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    accept_narrative_needs(bank,s,V3Answer(needs={'skin':'yes'}),'皮肤干燥')
    answer_formal_question(s,bank,'FQ-009',{'height':170,'weight':65})
    assert bank.next_question(s)['sourceNumber']==11
    answer_formal_question(s,bank,'FQ-011',['皮肤干燥'])
    assert bank.next_question(s)['sourceNumber']==21
    answer_formal_question(s,bank,'FQ-021',['eyes'])
    assert s['profile'].get('need_activity') is None
    assert bank.next_question(s)['sourceNumber']==10
    answer_formal_question(s,bank,'FQ-010',['干涩'])
    assert bank.next_question(s).get('needsActivityDecision')
    answer_formal_question(s,bank,'FQ-022','yes')
    assert bank.next_question(s)['sourceNumber']==19


def test_narrative_need_profile_field_aliases_are_normalized_to_allowed_question_keys():
    from service.agents.v3_understanding import V3Answer
    bank,s=prepared()
    while (q:=bank.next_question(s))['sourceNumber']!=8:
        answer_formal_question(s,bank,q['id'],default(q))
    accept_narrative_needs(bank,s,V3Answer(needs={'need_sleep':'yes','need_skin':'yes','need_unknown':'yes'}),'睡眠不好，皮肤干燥')
    assert s['answers']['FQ-008']=={'sleep':'yes','skin':'yes'}


@pytest.mark.parametrize('age,keys', [(34,('pms',)),(35,('pms','menopause')),(55,('pms','menopause')),(56,())])
def test_female_visibility(age,keys):
    bank,s=prepared();s['profile'].update(age=age,sex='female')
    actual={n['key'] for n in applicable_needs(bank,s)}
    assert actual & {'pms','menopause'}==set(keys)


@pytest.mark.asyncio
async def test_api_reports_directly_without_review_step_and_owner_isolation():
    from service.api import create_assessment_router
    from tests_py.test_api import MemoryRepository
    bank,s=prepared();walk(bank,s)
    repository=MemoryRepository();await repository.create('owner',s)
    app=FastAPI();app.include_router(create_assessment_router(repository,formal_bank=bank))
    headers={'X-User-ID':'owner'};base=f'/api/health/sessions/{s["id"]}'
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        current=(await client.get(base+'/next-question',headers=headers)).json()
        for _ in range(3):
            assert current['type']=='question'
            r=await client.post(base+'/answers',headers=headers,json={'questionId':current['question']['id'],'skipped':True})
            assert r.status_code==200,r.text
            current=r.json()['next']
        saved=await repository.get('owner',s['id'])
        # 答完即出报告：不再返回 review_required
        assert current['type']=='report_ready' and saved['reports']
        assert current['report']['bankVersion']==bank.version
        assert 'finalReport' in current['report']
        assert (await client.get(base,headers={'X-User-ID':'other'})).status_code==404
        # 已出报告后不再回到答题状态
        reopened=await client.post(base+'/reopen',headers=headers,json={'questionId':'FQ-009'})
        assert reopened.status_code==409
        assert (await client.get('/api/health/sessions/history/'+s['id'],headers=headers)).status_code==200


def test_activity_frequency_skipped_when_no_planned_exercise():
    from service.engines.formal_profile import validate_answer
    bank,_=prepared();q=bank.question('FQ-022')
    idle='几乎不运动/没有计划性运动'
    assert validate_answer(q,{'types':[idle]})=={'types':[idle]}
    assert validate_answer(q,{'types':[idle],'frequency':'每周1–2天'})=={'types':[idle]}
    active='日常步行或散步'
    assert validate_answer(q,{'types':[active],'frequency':'每周1–2天'})=={'types':[active],'frequency':'每周1–2天'}
    with pytest.raises(ValueError,match='几乎不运动'):
        validate_answer(q,{'types':[idle,active]})
    assert validate_answer(q,{'types':[active,'有氧运动（例如跑步、骑行、游泳、操课）']})=={
        'types':[active,'有氧运动（例如跑步、骑行、游泳、操课）']}
