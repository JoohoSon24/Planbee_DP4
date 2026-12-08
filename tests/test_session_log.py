"""DPM5 session log: one folder per participant, survives /reset, records each report's timing, JSON and CSV."""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from app import api, store, session_log


@pytest.fixture
def client(monkeypatch, tmp_path):
    old = store.DEMO; store.use_demo('m4_g1_qa_absence')     # Mock script reaches plans in this scenario
    monkeypatch.setenv('PLANBEE_SESSION_DIR', str(tmp_path / 'sessions'))
    monkeypatch.setitem(session_log._mem, 'session', None)
    monkeypatch.setitem(session_log._mem, 'seen', {})
    eng = store.make_engine('sqlite://'); factory = store.make_session_factory(eng)
    monkeypatch.setattr(api, 'SessionLocal', factory)
    with TestClient(api.app) as c:
        c.dir = tmp_path / 'sessions'
        yield c
    store.use_demo(old); eng.dispose()


ISSUE = 'Zoe가 목요일 오후 Q2 통합 QA 스모크를 진행할 수 없대요. 스모크는 다른 적격자에게 넘겨도 되고, 금요일 오전 최종 회귀와 서명은 Zoe가 맡는대요.'


def report(client, issue=ISSUE):
    # g1 takes free text since DPM5 (questions); naming the task keeps the scripted report path.
    r = client.post('/candidate-runs', json=dict(issue=issue, task_id='Q2', language='ko'))
    assert r.status_code == 200, r.text
    r = r.json()
    for _ in range(80):
        if r['status'] != 'running':
            return r
        r = client.post(f"/runs/{r['id']}/advance", json={}).json()
    pytest.fail('run did not stop')


def choose(client, r):
    c = next(c for c in r['candidates'] if c['id'] in r['final_candidates'])
    x = client.post(f"/runs/{r['id']}/pm-selection", json=dict(action='select', candidate_id=c['id'], plan_hash=c['plan_hash'])).json()
    for _ in range(40):
        if x['status'] != 'running':
            return x
        x = client.post(f"/runs/{r['id']}/advance", json={}).json()


def test_one_participant_survives_reset_and_ends_in_its_folder(client):
    s = client.post('/session/start', json=dict(participant='P1', note='pilot', reset=True)).json()
    assert s['participant'] == 'P1' and s['id'].startswith('P1_')
    late = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()   # a screen event that happened earlier
    client.post('/session/events', json=dict(events=[dict(type='template', at=late, data=dict(name='부재')),
                                                    dict(type='step', source='tutorial', data=dict(i=1))]))
    r = report(client)
    assert r['status'] == 'awaiting_pm_selection'
    assert choose(client, r)['termination'] == 'applied'
    assert client.post('/reset', json={}).status_code == 200
    report(client)

    data = client.get('/session/export').json()
    assert set(data['runs']) == {'1:1', '2:1'}                     # the board-1 run survived the reset
    first = data['reports'][0]
    assert first['issue'] == ISSUE and first['applied'] and first['seconds_to_options'] is not None
    ts = [e['t'] for e in data['events']]
    assert ts == sorted(ts) and data['events'][0]['type'] == 'template'   # ordered by when it happened
    assert data['summary']['reports'] == 2 and data['summary']['http_errors'] == 0

    ended = client.post('/session/end', json=dict(reset=True)).json()
    d = client.dir / s['id']
    assert ended['summary']['participant'] == 'P1'
    assert {f.name for f in d.iterdir()} >= {'session.json', 'events.jsonl', 'runs.json', 'P1_session.json', 'P1_session.csv'}
    assert json.loads((d / 'session.json').read_text())['ended_at']
    assert sorted(f.name for f in (d / 'transcripts').iterdir()) == ['b1_run1.md', 'b2_run1.md']
    rows = list(csv.reader(io.StringIO((d / 'P1_session.csv').read_text().lstrip('﻿'))))
    assert rows[0][:4] == ['session', s['id'], 'participant', 'P1'] and ['# events'] in rows


def test_participants_never_share_a_folder(client):
    a = client.post('/session/start', json=dict(participant='P1', reset=True)).json()
    client.post('/session/events', json=dict(events=[dict(type='send', data=dict(text='p1 text'))]))
    report(client)
    b = client.post('/session/start', json=dict(participant='P2', reset=True)).json()
    assert b['previous'] == a['id']
    assert (client.dir / a['id'] / 'P1_session.json').exists()           # P1 was ended and saved on the way
    client.post('/session/events', json=dict(events=[dict(type='send', data=dict(text='p2 text'))]))
    p2 = client.get('/session/export').json()
    assert p2['runs'] == {} and [e['data'].get('text') for e in p2['events'] if e['type'] == 'send'] == ['p2 text']
    p1 = client.get('/session/export', params=dict(id=a['id'])).json()
    assert len(p1['runs']) == 1 and [e['data'].get('text') for e in p1['events'] if e['type'] == 'send'] == ['p1 text']
    listed = {x['participant'] for x in client.get('/session').json()['sessions']}
    assert {'P1', 'P2'} <= listed
    assert client.get('/session/export', params=dict(id='../etc')).status_code == 404


def test_events_without_a_participant_go_to_their_own_folder(client):
    client.post('/session/events', json=dict(events=[dict(type='page_load')]))
    s = client.get('/session').json()['session']
    assert s['auto'] and s['id'].startswith('_no_participant_')
    p1 = client.post('/session/start', json=dict(participant='P1')).json()
    assert p1['previous'] is None
    assert not any(e['type'] == 'page_load' for e in client.get('/session/export').json()['events'])


def test_bad_events_are_refused(client):
    assert client.post('/session/events', json=dict(events=[])).status_code == 422
    assert client.post('/session/events', json=dict(events=[dict(type='x', source='server')])).status_code == 422


def test_list_and_manage_sessions(client):
    import zipfile
    a = client.post('/session/start', json=dict(participant='P1', reset=True)).json()
    report(client)
    b = client.post('/session/start', json=dict(participant='pilot', reset=True)).json()   # P1 ended on the way
    report(client)
    rows = {x['participant']: x for x in client.get('/session/list').json()}
    assert rows['P1']['ended_at'] and rows['P1']['reports'] == 1 and not rows['P1']['current']
    assert rows['pilot']['current'] and not rows['pilot']['ended_at']

    # fix a typo, leave the pilot out of the totals
    assert client.post(f"/session/{a['id']}/edit", json=dict(participant='P01', note='M3 재참가')).json()['participant'] == 'P01'
    client.post(f"/session/{b['id']}/edit", json=dict(excluded=True))
    table = client.get('/session/all-reports.csv').text.lstrip('﻿').splitlines()
    assert table[0].startswith('participant,session') and len(table) == 2 and table[1].startswith('P01,')

    # the open session can't be trashed; a closed one can, and comes back
    assert client.post(f"/session/{b['id']}/trash").status_code == 409
    assert client.post(f"/session/{a['id']}/trash").json()['ok']
    assert [x['id'] for x in client.get('/session/list?trash=1').json()] == [a['id']]
    assert a['id'] not in [x['id'] for x in client.get('/session/list').json()]
    client.post(f"/session/{a['id']}/restore")
    assert a['id'] in [x['id'] for x in client.get('/session/list').json()]

    z = zipfile.ZipFile(io.BytesIO(client.get('/session/all.zip').content))
    names = z.namelist()
    assert 'all_reports.csv' in names and f"{a['id']}/P1_session.json" in names and f"{b['id']}/events.jsonl" in names
    assert client.post('/session/nope/edit', json=dict(note='x')).status_code == 404


def test_finish_a_session_left_open(client):
    a = client.post('/session/start', json=dict(participant='P1')).json()
    report(client)
    session_log._mem['session'] = None            # the server restarted without the session being ended
    (client.dir / 'current.json').unlink()
    client.post('/session/events', json=dict(events=[dict(type='page_load')]))
    row = next(x for x in client.get('/session/list').json() if x['id'] == a['id'])
    assert not row['ended_at'] and not row['current'] and not row['saved'] and row['reports'] == 1   # the report was kept as it ran
    client.post(f"/session/{a['id']}/finish")
    row = next(x for x in client.get('/session/list').json() if x['id'] == a['id'])
    assert row['ended_at'] and row['saved']


def test_screen_error_event_with_a_source_field_is_kept(tmp_path, monkeypatch):
    """P1 12/4: a ui_error carried 'source' and /session/events answered 500, so the error was lost."""
    from fastapi.testclient import TestClient
    from app import api, session_log
    monkeypatch.setenv('PLANBEE_SESSION_DIR', str(tmp_path))
    with TestClient(api.app) as c:
        r = c.post('/session/events', json={'events': [{'type': 'ui_error', 'source': 'ui', 'data': {'message': 'x', 'source': 'planbee-app.js', 'line': 3}}]})
        assert r.status_code == 200, r.text
