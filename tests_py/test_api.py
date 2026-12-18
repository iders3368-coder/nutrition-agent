from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import sqlite3

from service.api import create_assessment_router
from service.engines.formal_profile import FormalQuestionBank
from service.settings import ROOT
from service.profile_store import ProfileStore, REPORTS_QUERY
from tests_py.memory_repository import MemoryRepository


@pytest.fixture(autouse=True)
def structured_answer_model_stub(monkeypatch):
    from service.agents.v3_understanding import V3Answer

    async def interpret(question, message, history=None, candidates=None, *, submitted_value=None, **kwargs):
        return V3Answer(value=submitted_value, complete=True)

    monkeypatch.setattr('service.agents.v3_understanding.interpret_v3', interpret)


async def app_client(bank_path=None):
    path = bank_path or ROOT / "question-bank/active/questions.nutrition-profile-v3.json"
    bank = FormalQuestionBank.load(path)
    repository = MemoryRepository()
    app = FastAPI()
    app.include_router(create_assessment_router(repository, formal_bank=bank))
    client = AsyncClient(transport=ASGITransport(app=app), base_url='http://test')
    return bank, repository, client


async def create_to_first_question(client, owner='owner'):
    headers = {'X-User-ID': owner}
    response = await client.post('/api/health/sessions', headers=headers)
    assert response.status_code == 200
    session_id = response.json()['id']
    selected = await client.post(f'/api/health/sessions/{session_id}/subject', headers=headers,
                                 json={'kind': 'self'})
    assert selected.status_code == 200
    consent = await client.post(f'/api/health/sessions/{session_id}/consent', headers=headers,
                                json={'granted': True})
    assert consent.status_code == 200
    current = (await client.get(f'/api/health/sessions/{session_id}/next-question', headers=headers)).json()
    return session_id, current, headers


async def advance(client, session_id, current, headers, value):
    response = await client.post(f'/api/health/sessions/{session_id}/answers', headers=headers,
                                 json={'questionId': current['question']['id'], 'value': value})
    assert response.status_code == 200, response.text
    return response.json()['next']


async def complete_safety(client, session_id, current, headers):
    current = await advance(client, session_id, current, headers, 30)
    current = await advance(client, session_id, current, headers, 'male')
    current = await advance(client, session_id, current, headers,
                            {'reproductive': 'none', 'special': 'no', 'acute': 'no'})
    current = await advance(client, session_id, current, headers, default_value(current['question']))
    current = await advance(client, session_id, current, headers,
                            {'medications': '没有', 'supplements': '没有'})
    current = await advance(client, session_id, current, headers, default_value(current['question']))
    return current


def default_value(question):
    exclusive = [option['value'] for option in question.get('options', []) if option.get('exclusive')]
    if exclusive:
        return exclusive if question['answerType'] == 'multi_choice' else exclusive[0]
    first = question['options'][0]['value']
    return [first] if question['answerType'] == 'multi_choice' else first


@pytest.mark.asyncio
async def test_v3_create_owner_scope_and_required_report_review():
    bank, repository, client = await app_client()
    try:
        session_id, current, headers = await create_to_first_question(client)
        assert bank.version == 'nutrition-profile-v3'
        assert current['question']['id'] == 'FQ-002'
        assert (await client.get(f'/api/health/sessions/{session_id}', headers={'X-User-ID': 'other'})).status_code == 404
        current = await complete_safety(client, session_id, current, headers)
        assert current['question']['id'] == 'FQ-008'
        body = await client.get(f'/api/health/sessions/{session_id}', headers=headers)
        assert body.json()['bankVersion'] == bank.version
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_v3_consent_decline_blocks_and_review_does_not_auto_generate():
    bank, repository, client = await app_client()
    try:
        headers = {'X-User-ID': 'owner'}
        created = await client.post('/api/health/sessions', headers=headers)
        session_id = created.json()['id']
        await client.post(f'/api/health/sessions/{session_id}/subject', headers=headers, json={'kind': 'self'})
        await client.post(f'/api/health/sessions/{session_id}/consent', headers=headers, json={'granted': False})
        blocked = await client.get(f'/api/health/sessions/{session_id}/next-question', headers=headers)
        assert blocked.json()['type'] == 'blocked'
        assert not repository.data[(headers['X-User-ID'], session_id)].get('reports')
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_v3_history_is_owner_scoped():
    bank, repository, client = await app_client()
    try:
        session = {'id': 'report-1', 'workflow': 'formal_profile_collection', 'bankVersion': bank.version,
                   'status': 'report_ready', 'assessedPerson': {'kind': 'other', 'displayName': '妈妈'},
                   'completedAt': '2026-12-02T00:00:00+00:00', 'reports': [{'id': 'frozen-report', 'kind': 'formal_report'}]}
        repository.data[('owner', session['id'])] = session
        repository.data[('owner', 'report-index')] = {session['id']}
        own = await client.get('/api/health/sessions/history', headers={'X-User-ID': 'owner'})
        assert own.json()['groups'][0]['displayName'] == '妈妈'
        hidden = await client.get(f'/api/health/sessions/history/{session["id"]}', headers={'X-User-ID': 'other'})
        assert hidden.status_code == 404
        detail = await client.get(f'/api/health/sessions/history/{session["id"]}', headers={'X-User-ID': 'owner'})
        assert detail.json()['report']['id'] == 'frozen-report'
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_history_storage_failure_leaves_session_creation_available(monkeypatch):
    _, repository, client = await app_client()

    async def unavailable(*args):
        raise sqlite3.OperationalError('unable to open database file')

    monkeypatch.setattr(repository, 'list_reports', unavailable)
    monkeypatch.setattr(repository, 'get_report_session', unavailable)
    async with client:
        headers = {'X-User-ID': 'owner'}
        for path in ('/history', '/history/sample'):
            response = await client.get('/api/health/sessions' + path, headers=headers)
            assert response.status_code == 503
            assert response.json()['detail'] == '暂时无法读取历史报告，请稍后重试。'
        response = await client.post('/api/health/sessions', headers=headers)
        assert response.status_code == 200


def test_history_index_is_added_to_existing_database(tmp_path):
    from contextlib import closing

    path = tmp_path / 'profiles.sqlite3'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE assessment_profiles (
            owner_id TEXT NOT NULL, session_id TEXT NOT NULL, payload TEXT NOT NULL,
            completed_at TEXT, PRIMARY KEY(owner_id, session_id))""")
        plan = db.execute('EXPLAIN QUERY PLAN ' + REPORTS_QUERY, ('owner',)).fetchall()
        assert any('TEMP B-TREE' in row[3] for row in plan)
    store = ProfileStore(path)
    for i in range(24):
        timestamp = f'2026-12-01T00:00:{i:02d}+00:00'
        store.save('owner', {'id': f'report-{i}', 'completedAt': timestamp, 'reports': [{'text': 'x' * 120_000}]})
    store.save('other', {'id': 'hidden', 'completedAt': timestamp, 'reports': [{'id': 'private'}]})
    store.save('owner', {'id': 'open', 'reports': [{'id': 'incomplete'}]})
    with closing(store.connect()) as db:
        plan = db.execute('EXPLAIN QUERY PLAN ' + REPORTS_QUERY, ('owner',)).fetchall()
        assert any('assessment_profiles_completed_by_owner' in row[3] for row in plan)
        assert all('TEMP B-TREE' not in row[3] for row in plan)
    assert [report['id'] for report in store.reports('owner')] == [f'report-{i}' for i in reversed(range(24))]
