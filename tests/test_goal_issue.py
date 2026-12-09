"""목표 변경 v2 (/goal2, front/goal_v2.html): PM이 이슈를 자유롭게 쓰고, 고정 시나리오의 이슈는 예시 하나로 남는다."""
from fastapi.testclient import TestClient
from app.goal import issue, planner, proxies


def client():
    from app.api import app
    c = TestClient(app)
    c.post('/goal2/reset')
    c.post('/goal2/cards/reset')
    return c


class Fixed(proxies.MockAsk):
    """이슈 해석만 정해진 답을 내는 모델."""
    def __init__(self, raw):
        self.raw = raw

    def ask(self, system, facts, kind):
        return self.raw if kind == 'issue' else super().ask(system, facts, kind)


def test_starts_without_an_issue_and_offers_the_preset():
    s = client().get('/goal2/state').json()
    assert s['issue_state']['set'] is False and s['issue_state']['preset']['name'] == '랭킹'


def test_preset_keeps_the_original_scenario():
    c = client()
    s = c.post('/goal2/issue', json={'preset': True}).json()
    assert s['issue_state']['source'] == 'preset' and s['scenario']['issue']['task'] == 'rank'
    t = c.post('/goal2/talk', json={}).json()
    assert [o['kind'] for o in t['talk']['decisions'][0]['options']] == ['solo+wait', 'split+optional']


def test_talk_without_choosing_uses_the_preset():
    c = client()
    t = c.post('/goal2/talk', json={}).json()
    assert t['issue_state']['source'] == 'preset' and t['talk']['decisions'][0]['options']


def test_model_reading_is_checked_against_the_board():
    sc = planner.load()
    raw = dict(name='보상 팝업', summary='데일리 보상', ordered=True,
               todos=[dict(name='보상 서버', slots=9, can_do=['sam', 'ghost']), dict(name='팝업 화면', slots=1, can_do=['ben'])],
               links=[dict(who='leo', task='build', relation='정오 전에 끝나야 한다'), dict(who='mia', task='build', relation='남의 업무'), dict(who='sam', task='deploy', relation='할 사람')],
               reduce=dict(todo=0, slots=2, drops=['애니메이션'], demo_effect='보상만 준다'))
    spec = issue.interpret(sc, '보상 팝업 넣어 주세요', Fixed(raw))
    assert spec['by'] == 'model' and spec['todos'][0] == dict(name='보상 서버', slots=3, can_do=['sam'])     # 칸은 3까지, 없는 사람은 뺌
    assert [l['who'] for l in spec['links']] == ['leo']          # 담당이 아닌 업무, 할 사람 본인의 링크는 버림
    sc2 = issue.apply(sc, spec)
    t = sc2['issue']['task']
    assert t['todos'][1]['finishes_after'] == 'i1' and t['reduce']['todo'] == 'i1' and sc2['request']['from_pm']
    opts, info = planner.build_options(sc2, list(sc2['people']))
    assert opts and all(not planner.check_option(sc2, o) for o in opts)


def test_written_issue_runs_the_whole_flow_in_mock():
    c = client()
    s = c.post('/goal2/issue', json={'text': '퍼블리셔가 데일리 보상 팝업을 금요일 데모에 꼭 넣어 달래요. 서버에서 보상 주고 화면에 팝업 띄워야 해요.'}).json()
    assert s['issue_state']['source'] == 'custom' and s['scenario']['issue']['name'] == '데일리 보상 팝업'
    assert s['scenario']['request']['from_pm'] and all(td['can_do'] for td in s['scenario']['issue']['todos'])
    t = c.post('/goal2/talk', json={}).json()
    d = t['talk']['decisions'][0]
    assert d['options'] and '랭킹' not in str(t['talk'])
    s = c.post('/goal2/decide', json={'group': 'rank', 'option': d['options'][0]['id']}).json()
    assert s['phase'] == 'done'
    assert c.post('/goal2/event').status_code == 409          # 직접 쓴 이슈에는 목 오전 사건 단계가 없다
    assert c.post('/goal2/issue', json={'preset': True}).status_code == 409      # 토론 뒤에는 이슈를 못 바꾼다
    assert c.get('/goal2/state?lang=en').status_code == 409


def test_absence_is_not_new_work():
    c = client()
    s = c.post('/goal2/issue', json={'text': 'Zoe가 목요일에 아파서 못 나와요'}).json()
    assert s['issue_reply']['question'] and s['issue_state']['set'] is False
    raw = dict(understood=False, todos=[], question='무엇을 새로 해야 하나요?')
    assert issue.interpret(planner.load(), '이번 주 일정 어때요?', Fixed(raw))['understood'] is False


def test_bad_model_answer_falls_back_to_keywords():
    spec = issue.interpret(planner.load(), '유저 신고 버튼을 넣어야 해요', Fixed(dict(name='', todos='x')))
    assert spec['by'] == 'code' and spec['name'] == '유저 신고 버튼' and spec['todos']


def test_pm_can_force_a_rejected_text_in_as_new_work():
    c = client()
    text = 'Sam 서버 배포가 늦어져서 배포 점검 화면이 필요해요'
    s = c.post('/goal2/issue', json={'text': text, 'force': True}).json()
    assert s['issue_state']['source'] == 'custom' and s['scenario']['issue']['todos']


def test_a_grown_task_becomes_extra_work_for_its_owner():
    c = client()
    s = c.post('/goal2/issue', json={'text': 'LV-1 12시간으로 늘어났어'}).json()
    iss = s['scenario']['issue']
    assert s['issue_state']['source'] == 'custom' and iss['name'] == '스테이지3 배치 추가분'
    assert [(x['slots'], x['can_do']) for x in iss['todos']] == [(3, ['ben'])]
    t = c.post('/goal2/talk', json={}).json()
    opt = t['talk']['decisions'][0]['options']
    assert opt and all(r['who'] == 'ben' for r in opt[0]['rows']) and '랭킹' not in str(t['talk'])
    spec = issue.interpret(planner.load(), '스테이지3 배치가 반나절 늘었어요', proxies.MockAsk())
    assert [x['slots'] for x in spec['todos']] == [1]


def test_cards_start_from_the_scenario_defaults_and_keep_the_preset_answers():
    c = client()
    cards = c.get('/goal2/state').json()['cards']
    assert all(v['is_default'] for v in cards.values()) and cards['zoe']['max_slots'] == 1 and not cards['leo']['use_wait']
    c.post('/goal2/issue', json={'preset': True})
    assert [o['kind'] for o in c.post('/goal2/talk', json={}).json()['talk']['decisions'][0]['options']] == ['solo+wait', 'split+optional']


def test_cards_are_enforced_by_code():
    c = client()
    c.post('/goal2/issue', json={'preset': True})
    s = c.put('/goal2/cards/sam', json={'use_wait': False, 'blocked': ['fri_am', 'nope'], 'max_slots': 9}).json()
    assert s['cards']['sam']['blocked'] == ['fri_am'] and s['cards']['sam']['max_slots'] == 4 and not s['cards']['sam']['is_default']
    sc = planner.load(); sc['cards'] = {p: dict(v) for p, v in c.get('/goal2/state').json()['cards'].items()}
    assert {x['slot'] for x in planner.candidates(sc, 'sam')} == {'thu_pm'}
    c.put('/goal2/cards/ben', json={'take_new': False})
    t = c.post('/goal2/talk', json={}).json()
    ben = next(m for m in t['talk']['thread'] if m['who'] == 'ben')
    assert '위임카드' in ben['say'] and all(r['who'] != 'ben' for o in t['talk']['decisions'][0]['options'] for r in o['rows'])
    assert c.post('/goal2/cards/ben/reset').json()['cards']['ben']['is_default']
    assert c.put('/goal2/cards/ghost', json={'take_new': False}).status_code == 404


def test_check_option_rejects_an_answer_outside_a_card():
    sc = planner.load()
    from app.goal import cards
    sc['cards'] = cards.defaults(sc)
    opts, _ = planner.build_options(sc, list(sc['people']))
    solo = next(o for o in opts if o['kind'] == 'solo+wait')
    sc['cards']['sam'] = dict(sc['cards']['sam'], use_wait=False)
    assert any('위임카드' in x for x in planner.check_option(sc, solo))
