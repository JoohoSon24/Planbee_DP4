from fastapi.testclient import TestClient
from app.goal import planner, proxies, api as goal_api

ALL = ['mia', 'leo', 'sam', 'ben', 'zoe']


def client():
    from app.api import app
    c = TestClient(app)
    c.post('/goal/reset')
    c.post('/goal/cards/reset')      # 위임카드는 [처음부터]로 지워지지 않으므로 테스트마다 처음 값으로
    return c


def test_discuss_mock_two_answers_backup_and_test_question():
    sc = planner.load()
    out = proxies.discuss(sc, ALL, proxies.MockAsk())
    rank, test = out['decisions']
    assert [o['kind'] for o in rank['options']] == ['solo+wait', 'split+optional'] and rank['question'] == '랭킹 화면을 누가 할까요?'
    solo, split = rank['options']
    assert solo['title'] == 'Sam이 서버 배포 대기 시간부터 혼자 하기' and proxies.haeyo(solo['risk'])
    assert split['rows'][1]['slots'] == ['thu_pm', 'fri_am'] and solo['backup']['who'] == 'ben' and solo['backup']['slots'] == ['thu_pm', 'fri_am']       # 대기 칸(목 오전)보다 뒤만
    assert split['title'] == 'Ben에게 랭킹 화면 나누기' and split['backup'] is None and '데모에서 빠져요' in split['demo_effect']
    assert test['group'] == 'test' and [o['id'] for o in test['options']] == ['test_auto', 'test_manual']
    assert {m['who'] for m in out['thread'] if m['round'] == 1} == set(ALL) and [m['role'] for m in out['thread'] if m['round'] == 2] == ['backup', 'ack']
    assert [m['role'] for m in out['thread']] == ['doer', 'doer', 'backup', 'ack', 'cond', 'ask', 'none']      # 제안 → 서로 답 → 조건 → PM 질문 → 관련 없음
    assert next(m for m in out['thread'] if m['who'] == 'mia')['by'] == 'code'


def test_model_failure_keeps_the_answers():
    class Dead:
        model = 'dead'
        def ask(self, *a):
            return None
    out = proxies.discuss(planner.load(), ALL, Dead())
    assert len(out['decisions'][0]['options']) == 2 and all(m['by'] == 'code' for m in out['thread'])


def test_backup_before_the_wait_slot_is_rejected():
    class Early(proxies.MockAsk):
        def ask(self, system, facts, kind):
            out = super().ask(system, facts, kind)
            if kind == 'backup':
                out['backup'] = ['ben:thu_am', 'leo:fri_am']
            return out
    out = proxies.discuss(planner.load(), ALL, Early())
    assert out['decisions'][0]['options'][0]['backup'] is None
    ben = next(m for m in out['thread'] if m['who'] == 'ben' and m['round'] == 2)
    assert ben['by'] == 'code' and '어려워요' in ben['say']


def test_no_slot_gives_blockers_and_no_test_question():
    sc = planner.load()
    sc['lanes']['sam'] = [('save', 'work')] + [('deploy', 'work')] * 5 + [(None, 'free')]
    out = proxies.discuss(sc, ['sam', 'leo', 'zoe'], proxies.MockAsk())
    assert len(out['decisions']) == 1 and out['decisions'][0]['level'] == 'none' and out['decisions'][0]['blockers']


def test_api_flow_issue_talk_decide_done():
    c = client()
    s = c.get('/goal/state').json()
    assert s['phase'] == 'issue' and s['talk'] is None and 'menu' in s['impacted'] and s['lanes']['sam'][3]['state'] == 'wait'
    s = c.post('/goal/talk', json={}).json()
    assert s['phase'] == 'decide' and s['pending'] == ['rank', 'test']
    assert c.post('/goal/decide', json=dict(group='rank', option='nope')).status_code == 409
    s = c.post('/goal/decide', json=dict(group='rank', option='opt_2')).json()
    assert s['phase'] == 'decide' and s['pending'] == ['test']
    assert [x['name'] for x in s['lanes']['ben'] if x['changed']] == ['랭킹 화면', '랭킹 화면']
    assert [t['name'] for t in s['docs']['menu']['todos'] if t['tag']] == ['시작 메뉴', '일시정지 메뉴'] and s['docs']['rank']['todos'][0]['tag'].startswith('Sam')
    s = c.post('/goal/decide', json=dict(group='test', option='test_manual')).json()
    assert s['phase'] == 'done' and s['lanes']['zoe'][5]['name'] == '랭킹 확인'
    assert c.post('/goal/reset').json()['phase'] == 'issue'


def test_api_solo_marks_the_wait_task_doc():
    c = client()
    c.post('/goal/talk', json=dict(invited=ALL))
    s = c.post('/goal/decide', json=dict(group='rank', option='opt_1')).json()
    assert s['lanes']['sam'][3]['over_wait'] and s['docs']['deploy']['todos'][-1]['name'] == '문제가 나오면 대응'
    s = c.post('/goal/decide', json=dict(group='test', option='test_auto')).json()
    assert s['docs']['autotest']['todos'][-1] == dict(name='랭킹', slots=0, tag='추가됨')


def test_haeyo_check():
    assert proxies.haeyo('목 오후에 할 수 있어요. 대기 칸은 안 써도 돼요.')
    assert not proxies.haeyo('목요일 오후에 할 수 있어. 대기 칸은 사용하지 않을 거야.')
    assert not proxies.haeyo('데모 빌드에 들어갈 수 있다.')
    assert not proxies.haeyo('반나절 줄어듭니다.')
    assert proxies.haeyo('A 할까요, 아니면 B 할까요?')


def test_wrong_register_is_retried_once():
    class Rude(proxies.MockAsk):
        n = 0
        def ask(self, system, facts, kind):
            out = super().ask(system, facts, kind)
            if kind == 'cond' and '직전 답' not in system:
                Rude.n += 1
                out['say'] = '정오 전에 끝나야 한다.'
            return out
    out = proxies.discuss(planner.load(), ALL, Rude())
    leo = next(m for m in out['thread'] if m['who'] == 'leo')
    assert Rude.n == 1 and proxies.haeyo(leo['say'])


def test_backup_only_sees_slots_after_the_wait_slot():
    seen = {}
    class Spy(proxies.MockAsk):
        def ask(self, system, facts, kind):
            if kind == 'backup':
                seen['slots'] = [c['slot'] for c in facts['my_candidates']]
            return super().ask(system, facts, kind)
    proxies.discuss(planner.load(), ALL, Spy())
    assert seen['slots'] == ['thu_pm', 'fri_am']


def test_raw_note_concern_and_vague_backup_are_replaced_by_code():
    class Lazy(proxies.MockAsk):
        def ask(self, system, facts, kind):
            out = super().ask(system, facts, kind)
            if kind == 'doer' and out.get('wait_concern'):
                out['wait_concern'] = '문제가 나오면 그 칸에 대응해야 한다'
            if kind == 'backup':
                out['say'] = '문제가 생기면 제가 이어받을게요.'
            return out
    out = proxies.discuss(planner.load(), ALL, Lazy())
    solo = out['decisions'][0]['options'][0]
    assert proxies.haeyo(solo['risk']) and '랭킹' in solo['risk']
    ben = next(m for m in out['thread'] if m['who'] == 'ben' and m['round'] == 2)
    assert ben['by'] == 'code' and '목 오후' in ben['say'] and '금 오전' in ben['say'] and solo['backup']


def test_backup_that_takes_over_the_wrong_thing_is_replaced():
    class Wrong(proxies.MockAsk):
        def ask(self, system, facts, kind):
            out = super().ask(system, facts, kind)
            if kind == 'backup':
                out['say'] = '문제가 생기면 제가 목 오후 메뉴 화면과 금 오전 메뉴 화면을 이어받을게요.'
            return out
    out = proxies.discuss(planner.load(), ALL, Wrong())
    ben = next(m for m in out['thread'] if m['who'] == 'ben' and m['round'] == 2)
    assert ben['by'] == 'code' and '랭킹 화면' in ben['say']
    assert out['decisions'][0]['options'][0]['risk'] == '목 오전에 서버 배포가 혼자 도는 동안 문제가 나오면 Sam이 대응해야 해서 랭킹이 밀릴 수 있어요'


def test_effects_after_decisions():
    c = client()
    c.post('/goal/talk', json={})
    s = c.post('/goal/decide', json=dict(group='rank', option='opt_1')).json()
    e = s['effects']
    assert [p['who'] for p in e['people']] == ['sam', 'ben'] and all(x['ok'] for x in e['checks'])
    assert e['people'][1]['items'][0]['text'].startswith('예비: 목 오후, 금 오전')
    assert e['watch'] and '랭킹' in e['watch'][0]
    s = c.post('/goal/decide', json=dict(group='test', option='test_manual')).json()
    zoe = next(p for p in s['effects']['people'] if p['who'] == 'zoe')
    assert [x['kind'] for x in zoe['items']] == ['new', 'defer'] and '통합 테스트의 반나절이 줄어요' in s['effects']['demo']


def _decided(c, rank):
    c.post('/goal/talk', json={})
    c.post('/goal/decide', json=dict(group='rank', option=rank))
    return c.post('/goal/decide', json=dict(group='test', option='test_auto')).json()


def test_event_after_solo_uses_the_backup():
    c = client()
    assert c.post('/goal/event').status_code == 409                    # 결정 전에는 없음
    _decided(c, 'opt_1')
    s = c.post('/goal/event').json()
    assert s['phase'] == 'event' and s['pending'] == ['event']
    d = s['event']['decision']
    first = d['options'][0]
    assert first['recommended'] and first['kind'].startswith('split')
    assert [(r['who'], r['slots']) for r in first['rows']] == [('sam', ['thu_pm']), ('ben', ['thu_pm', 'fri_am'])]
    assert any(o['reduced'] and o['drops'] for o in d['options'][1:])          # 줄여서 Sam 혼자 하는 답도 있다
    assert s['lanes']['sam'][3]['conflict'] and '✕ 배포 대응' in s['lanes']['sam'][3]['name']
    assert s['event']['base']['sam'][3]['event'] and not any(c['task'] == 'rank' for c in s['event']['base']['ben'])
    s = c.post('/goal/decide', json=dict(group='event', option=first['id'])).json()
    assert s['phase'] == 'done' and s['pending'] == []
    assert s['lanes']['sam'][3]['event'] and s['lanes']['sam'][3]['name'] == '배포 대응'
    assert [c['name'] for c in s['lanes']['ben'] if c['changed']] == ['랭킹 화면', '랭킹 화면']
    e = s['effects']
    assert e['event']['outcome'] == '예비 합의안으로 진행' and all(x['ok'] for x in e['checks'])
    assert e['people'][0]['who'] == 'sam' and e['people'][0]['items'][0]['text'] == '배포 대응 · 목 오전'
    assert [t['name'] for t in s['docs']['menu']['todos'] if t['tag']] == ['시작 메뉴', '일시정지 메뉴']
    assert c.post('/goal/event').status_code == 409                    # 한 번만


def test_event_after_split_changes_nothing():
    c = client()
    _decided(c, 'opt_2')
    s = c.post('/goal/event').json()
    assert s['phase'] == 'done' and s['event']['decision'] is None and s['pending'] == []
    assert s['lanes']['sam'][3]['event'] and s['lanes']['sam'][4]['name'] == '랭킹 서버'
    assert s['effects']['event']['outcome'].startswith('랭킹 계획 유지')


def test_reduced_event_answer_keeps_ben_menu():
    c = client()
    _decided(c, 'opt_1')
    s = c.post('/goal/event').json()
    r = next(o for o in s['event']['decision']['options'] if o['reduced'])
    s = c.post('/goal/decide', json=dict(group='event', option=r['id'])).json()
    assert not any(c['changed'] for c in s['lanes']['ben'])
    assert [t['tag'] for t in s['docs']['rank']['todos'] if t['tag'] == '이번 데모에서 뺌'] == ['이번 데모에서 뺌'] * 2
    assert s['effects']['event']['outcome'] == '재조정안으로 진행' and all(x['ok'] for x in s['effects']['checks'])


def test_english_run_has_no_korean_and_language_locks_after_talk():
    import json, re
    c = client()
    s = c.get('/goal/state?lang=en').json()
    assert s['lang'] == 'en' and s['scenario']['slots'][0]['label'] == 'Tue PM' and len(s['hive']['rules']) == 5
    c.post('/goal/talk', json={})
    assert c.get('/goal/state?lang=ko').status_code == 409
    c.post('/goal/decide', json=dict(group='rank', option='opt_1'))
    c.post('/goal/decide', json=dict(group='test', option='test_manual'))
    s = c.post('/goal/event').json()
    s = c.post('/goal/decide', json=dict(group='event', option=s['event']['decision']['options'][0]['id'])).json()
    assert not re.findall(r'[가-힣]+', json.dumps(s, ensure_ascii=False))
    assert s['today'] == 'thu_am' and s['effects']['event']['outcome'].startswith('Going with the agreed backup')
    c.post('/goal/reset')
    assert c.get('/goal/state?lang=ko').json()['lang'] == 'ko'


def test_hive_and_sprint_in_state():
    c = client()
    s = c.get('/goal/state').json()
    assert s['today'] == 'tue_pm' and s['sprint']['optional'] == ['이펙트 다듬기', '메뉴 화면'] and s['docs']['menu']['code'] == 'UI-1' and [x['code'] for x in s['scenario']['issue']['todos']] == ['SV-3', 'UI-2']
    assert [r['id'] for r in s['hive']['rules']] == ['deadline', 'order', 'must', 'role', 'overlap'] and s['hive']['found'] is None
    s = c.post('/goal/talk', json={}).json()
    assert s['hive']['found'] >= s['hive']['kept'] == 2


def test_settings_change_the_answers():
    sc = planner.load()
    kinds = lambda st: [o['kind'] for o in proxies.discuss(sc, ALL, proxies.MockAsk(), st)['decisions'][0]['options']]
    assert kinds(None) == ['solo+wait', 'split+optional']
    assert kinds(dict(wait=False)) == ['split+optional']                        # 대기 시간을 안 쓰면 Sam 혼자는 안 된다
    assert kinds(dict(must=['ben'])) == ['split+optional']                      # Ben 꼭 참여
    assert kinds(dict(prefer='even'))[0] == 'split+optional'                    # 부담 고르게면 나누는 답이 먼저
    out = proxies.discuss(sc, ALL, proxies.MockAsk(), dict(wait=False, reduce=True))
    opts = out['decisions'][0]['options']
    assert [o['reduced'] for o in opts] == [False, True] and opts[1]['drops'] and not opts[1]['deferred']
    assert out['settings']['wait'] is False


def test_agreed_and_gap():
    sc = planner.load()
    out = proxies.discuss(sc, ['sam', 'ben', 'zoe'], proxies.MockAsk())
    assert any('Leo' in g for g in out['gap']) and not any('Zoe' in g for g in out['gap'])
    out = proxies.discuss(sc, ALL, proxies.MockAsk())
    assert [a['who'] for a in out['agreed']] == ['leo', 'ben']


def test_tune_by_words():
    sc = planner.load()
    r = proxies.tune(sc, '대기 시간은 쓰지 말고, Ben은 꼭 넣어 줘. 부담은 고르게', ALL, None, proxies.MockAsk())
    assert r['settings']['wait'] is False and r['settings']['must'] == ['ben'] and r['settings']['prefer'] == 'even' and r['changes']
    r = proxies.tune(sc, 'Mia는 빼고 범위 줄인 답도 보여 줘', ALL, r['settings'], proxies.MockAsk())
    assert 'mia' not in r['invited'] and r['settings']['reduce'] is True and r['settings']['must'] == ['ben']
    r = proxies.tune(sc, '안녕', ALL, None, proxies.MockAsk())
    assert r['changes'] == [] and '찾지 못했어요' in r['reply']
    en = planner.load(lang='en')
    r = proxies.tune(en, "don't use unattended time, and make sure Ben is included", ALL, None, proxies.MockAsk())
    assert r['settings']['wait'] is False and r['settings']['must'] == ['ben']


def test_tune_and_talk_api():
    c = client()
    r = c.post('/goal/tune', json=dict(text='대기 시간은 쓰지 마', invited=ALL)).json()
    s = c.post('/goal/talk', json=dict(invited=r['invited'], settings=r['settings'])).json()
    assert [o['kind'] for o in s['talk']['decisions'][0]['options']] == ['split+optional']


def test_tune_korean_names_and_phrasing():
    sc = planner.load()
    r = proxies.tune(sc, '렌더나 자동 확인 같은 빈 시간은 건드리지 말고, 일은 여러 명이 나눠 했으면 좋겠어. 미아는 이번엔 안 불러도 돼', ALL, None, proxies.MockAsk())
    assert r['settings']['wait'] is False and r['settings']['prefer'] == 'even' and 'mia' not in r['invited']
    r = proxies.tune(sc, '벤은 반드시 들어가야 해. 그리고 기능을 좀 빼더라도 괜찮은 안도 보여줘', ALL, None, proxies.MockAsk())
    assert r['settings']['must'] == ['ben'] and r['settings']['reduce'] is True and 'ben' in r['invited']
    r = proxies.tune(sc, '대기 시간은 쓰지 말고 벤은 꼭 넣어 줘', ALL, None, proxies.MockAsk())
    assert r['settings']['wait'] is False and r['settings']['must'] == ['ben'] and 'ben' in r['invited']
    r = proxies.tune(sc, 'Keep wait time free and Ben must join', ALL, None, proxies.MockAsk())
    assert r['settings']['wait'] is False and r['settings']['must'] == ['ben']


def test_pm_rules_reach_the_doer():
    seen = {}
    class Spy(proxies.MockAsk):
        def ask(self, system, facts, kind):
            if kind == 'doer':
                seen[facts['me']] = (facts['pm_rules'], [c['type'] for c in facts['my_candidates']])
            return super().ask(system, facts, kind)
    proxies.discuss(planner.load(), ALL, Spy(), dict(wait=False))
    assert seen['sam'][0] and 'wait' not in seen['sam'][1]


def test_tries_stay_and_can_be_switched():
    c = client()
    c.post('/goal/talk', json=dict(invited=['leo', 'sam', 'ben', 'zoe'], settings={}))
    s = c.post('/goal/talk', json=dict(invited=['leo', 'sam', 'zoe'], settings=dict(wait=False))).json()
    assert s['cur'] == 1 and len(s['attempts']) == 2 and s['attempts'][1]['answers'] == ['Sam이 혼자 하기 · 범위 줄여서']
    s = c.post('/goal/use', json=dict(i=0)).json()
    assert s['cur'] == 0 and s['phase'] == 'decide' and len(s['talk']['decisions'][0]['options']) == 2 and s['choices'] == {}
    assert c.post('/goal/use', json=dict(i=5)).status_code == 404
    assert c.post('/goal/reset').json()['attempts'] == []


def test_tune_free_phrases():
    sc = planner.load()
    cases = [('Ben 빼고 해 봐', lambda r: 'ben' not in r['invited']),
             ('미아도 불러 줘', lambda r: 'mia' in r['invited']),
             ('대기 시간은 비워 둬', lambda r: r['settings']['wait'] is False),
             ('범위 줄여도 돼', lambda r: r['settings']['reduce'] is True),
             ('부담은 고르게 나눠', lambda r: r['settings']['prefer'] == 'even'),
             ('샘은 꼭 들어가야 해', lambda r: r['settings']['must'] == ['sam']),
             ('Try it without Ben and keep wait time free', lambda r: 'ben' not in r['invited'] and r['settings']['wait'] is False)]
    for text, ok in cases:
        r = proxies.tune(sc, text, ['leo', 'sam', 'ben', 'zoe'], None, proxies.MockAsk())
        assert ok(r), (text, r)


def test_tune_ignores_changes_the_pm_did_not_say():
    class Over(proxies.MockAsk):          # 모델이 말하지 않은 것까지 바꾸려 할 때
        def ask(self, system, facts, kind):
            return dict(invite_add=['mia'], invite_remove=['ben'], must_add=[], must_remove=[], wait=False, reduce=True, prefer='even', reply='했어')
    sc = planner.load()
    r = proxies.tune(sc, 'Ben 빼고 해 봐', ['leo', 'sam', 'ben', 'zoe'], None, Over())
    assert r['invited'] == ['leo', 'sam', 'zoe'] and r['settings'] == dict(wait=True, reduce=False, must=[], prefer='fast') and r['reply'] == '바꿨어요: Ben 뺌.'
    r = proxies.tune(sc, '부담은 고르게 나눠', ['leo', 'sam', 'ben', 'zoe'], None, Over())
    assert r['invited'] == ['leo', 'sam', 'ben', 'zoe'] and r['settings']['prefer'] == 'even' and r['settings']['wait'] is True and r['settings']['reduce'] is False


def test_event_opens_a_talk_with_the_doers():
    c = client()
    s = c.post('/goal/talk', json=dict(invited=['leo', 'sam', 'ben', 'zoe'], settings={})).json()
    c.post('/goal/decide', json=dict(group='rank', option=s['talk']['decisions'][0]['options'][0]['id']))      # Sam 혼자 (대기 칸)
    c.post('/goal/decide', json=dict(group='test', option='test_auto'))
    s = c.post('/goal/event').json()
    assert s['phase'] == 'event' and s['event']['talk'] is None
    s = c.post('/goal/event/talk').json()
    t = s['event']['talk']
    assert t['invited'] == ['sam', 'ben'] and t['gap'] == [] and [d['group'] for d in t['decisions']] == ['rank']
    opts = s['event']['decision']['options']
    assert opts[0]['recommended'] and opts[0]['title'] == 'Ben에게 랭킹 화면 나누기'
    assert all('thu_am' not in r['slots'] for o in opts for r in o['rows'])          # 사건 칸과 지난 칸은 쓰지 않는다


def test_agent_sentences_are_fixed_against_the_facts():
    sc = planner.load()
    c = {p: [dict(x, label=sc['slot_labels'][x['slot']]) for x in planner.candidates(sc, p)] for p in ['sam', 'ben']}
    assert proxies._fix_doer(sc, 'ben', '금요일 정오 빌드에 랭킹이 필수로 바뀌었어요. 목 오전에 메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.', c['ben']) == '메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.'
    assert proxies._fix_doer(sc, 'sam', '목 오전에 랭킹 서버를 시작할 수 있어요.', c['sam']).startswith('목 오후, 금 오전이 비어 있어요.')
    sc2 = goal_api._event_sc(sc)
    sc2['sprint'] = dict(sc2['sprint'], today='thu_am')
    c2 = {p: [dict(x, label=sc['slot_labels'][x['slot']]) for x in planner.candidates(sc2, p)] for p in ['sam', 'ben']}
    assert proxies._fix_doer(sc2, 'sam', '하지만 서버 배포에서 문제가 생기면 대응해야 하니 그 점이 걱정이에요.', c2['sam'], True) == '목 오전은 배포 대응으로 막혔어요. 목 오후, 금 오전이 비어 있어요.'
    assert proxies._fix_doer(sc2, 'ben', '목 오후에 서버 배포가 혼자 도는 동안 랭킹을 시작할 수 있어요. 하지만 메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.', c2['ben'], True) == '메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.'
    assert proxies._fix_ask(sc, '퍼블리셔 요청으로 랭킹이 필수로 바뀌었어요. 방법을 선택해야 해요.', sc['links']['zoe']['ways']) is None


def test_doer_cannot_claim_todos_it_cannot_do():
    sc = planner.load()
    c = [dict(x, label=sc['slot_labels'][x['slot']]) for x in planner.candidates(sc, 'ben')]
    out = proxies._fix_doer(sc, 'ben', '금요일 정오 빌드에 랭킹을 넣어야 해서, 메뉴 화면을 미루면 그 칸에서 랭킹 서버를 맡을 수 있어요. 목 오후와 금 오전도 선택 업무가 있지만, 그 칸에서 랭킹 일을 할 수는 없어요.', c)
    assert out == '메뉴 화면을 미루면 그 칸에서 랭킹 일을 맡을 수 있어요.'
    assert proxies._fix_doer(sc, 'ben', '금 오전까지 랭킹 일을 완료해야 해요. 메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.', c) == '메뉴 화면을 미루면 그 칸에서 랭킹 화면을 맡을 수 있어요.'


def test_messages_carry_stance_sum_and_structured_cites():
    c = client()
    s = c.post('/goal/talk', json=dict(invited=['mia', 'leo', 'sam', 'ben', 'zoe'])).json()
    th = {(m['who'], m['round']): m for m in s['talk']['thread']}
    sam = th[('sam', 1)]
    assert sam['stance'] in ('가능', '조건부') and sam['sum'] == '목 오후·금 오전 비어 있음'
    prof = next(c_ for c_ in sam['cites'] if c_['kind'] == 'profile')
    assert prof['id'] == 'p:sam' and prof['owner'] == 'sam' and [x['state'] for x in prof['cells']][:1] and prof['free'] == ['목 오후', '금 오전']
    doc = next(c_ for c_ in sam['cites'] if c_['kind'] == 'doc')
    assert doc['id'] == 'd:deploy:note' and doc['owner'] == 'sam' and doc['code'] == 'SV-2'
    assert th[('mia', 1)]['stance'] == '관련 없음' and th[('leo', 1)]['stance'] == '조건' and th[('zoe', 1)]['stance'] == '질문'
    ways = next(c_ for c_ in th[('zoe', 1)]['cites'] if c_['id'].endswith(':ways'))
    assert len(ways['ways']) == 2
    if ('ben', 2) in th:
        assert th[('ben', 2)]['stance'] == '백업' and th[('ben', 2)]['reply_to'] == 'sam' and th[('ben', 2)]['sum'].endswith('이어서')
