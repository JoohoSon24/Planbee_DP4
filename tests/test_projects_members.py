"""Entering a project (one scenario = one milestone) and members setting their own delegation cards."""
import pytest
import yaml
from fastapi.testclient import TestClient
from app import api, store


@pytest.fixture
def client(monkeypatch):
    old = store.DEMO
    store.use_demo('m4_g4_free')
    eng = store.make_engine('sqlite://')
    monkeypatch.setattr(api, 'SessionLocal', store.make_session_factory(eng))
    with TestClient(api.app) as c:
        yield c
    store.use_demo(old)
    eng.dispose()


def test_projects_follow_the_catalog_groups(client):
    data = client.get('/projects').json()
    catalog = yaml.safe_load((store.SEED / 'catalog.yaml').read_text(encoding='utf-8'))
    ids = [p['id'] for p in data['projects']]
    assert ids == catalog['scenarios'] + catalog.get('test_set', []) + catalog.get('archived', [])
    assert data['current'] == 'm4_g4_free' and data['active_run'] is None
    first = data['projects'][0]
    assert first['group'] == 'current' and first['current'] and first['templates'] and first['free_input']
    assert first['deadline'] and [p['name'] for p in first['people']] == ['Mia', 'Leo', 'Sam', 'Ben', 'Zoe']
    assert {p['group'] for p in data['projects']} == {'current', 'test', 'archived'}


def test_every_listed_project_can_be_entered(client):
    for project in client.get('/projects').json()['projects']:
        r = client.post('/demo/select', json={'demo': project['id'], 'force': True})
        assert r.status_code == 200, (project['id'], r.text)
        assert client.get('/state').json()['demo']['id'] == project['id']


def test_only_the_owner_edits_a_delegation_card(client):
    url = '/people/mia/card'
    assert client.put(url, json={'auto_days': 2}, headers={'X-Planbee-Role': 'person:leo'}).status_code == 403
    assert client.put(url, json={'auto_days': 2}, headers={'X-Planbee-Role': 'pm'}).status_code == 403
    r = client.put(url, json={'auto_days': 1.5, 'refuse_tags': ['G1'], 'gives_help': False},
                   headers={'X-Planbee-Role': 'person:mia'})
    assert r.status_code == 200
    card = next(c for c in r.json()['cards'] if c['who'] == 'mia')
    assert card['auto_days'] == 1.5 and card['refuse_tags'] == ['G1'] and card['gives_help'] is False
    assert client.post('/people/mia/card/interpret', json={'note': '목요일 오후 병원'},
                       headers={'X-Planbee-Role': 'person:zoe'}).status_code == 403


def test_a_changed_note_waits_for_the_owner_to_approve_its_reading(client):
    me = {'X-Planbee-Role': 'person:zoe'}
    note = '목요일 오후에는 병원 때문에 못 해요.'
    card = next(c for c in client.put('/people/zoe/card', json={'note': note}, headers=me).json()['cards'] if c['who'] == 'zoe')
    assert card['policy']['needs_review'] is True
    policy = dict(week_start='2026-11-16', source_note=note, busy=False,
                  unavailable=[dict(start=3.5, end=4, reason='병원')], questions=[], approved=True)
    card = next(c for c in client.put('/people/zoe/card', json={'note': note, 'policy': policy}, headers=me).json()['cards'] if c['who'] == 'zoe')
    assert card['policy']['approved'] is True and not card['policy'].get('needs_review')
