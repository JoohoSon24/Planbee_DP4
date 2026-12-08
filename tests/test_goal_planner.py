from copy import deepcopy
from app.goal import planner

ALL = ['sam', 'ben', 'leo', 'zoe', 'mia']


def sc():
    return planner.load()


def test_candidates_are_free_wait_and_optional_before_deadline():
    s = sc()
    assert [(c['slot'], c['type']) for c in planner.candidates(s, 'sam')] == [('thu_am', 'wait'), ('thu_pm', 'free'), ('fri_am', 'free')]
    assert [(c['slot'], c['type']) for c in planner.candidates(s, 'ben')] == [('thu_am', 'optional'), ('thu_pm', 'optional'), ('fri_am', 'optional')]
    assert planner.candidates(s, 'leo') == []                       # 필수 업무로 꽉 참
    assert [c['type'] for c in planner.candidates(s, 'mia')] == ['wait', 'wait', 'optional']   # 렌더 대기, 이펙트


def test_two_kinds_of_answer_and_each_passes_the_independent_check():
    s = sc()
    opts, info = planner.build_options(s, ALL, concerns={'sam': '문제가 나오면 대응'}, defer_order={'ben': ['시작 메뉴', '일시정지 메뉴', '설정 메뉴']})
    assert info['level'] == 'full' and sorted(o['kind'] for o in opts) == ['solo+wait', 'split+optional']
    assert all(planner.check_option(s, o) == [] for o in opts)
    solo = next(o for o in opts if o['kind'] == 'solo+wait')
    assert solo['assign'] == [dict(todo='rank_server', who='sam', slots=['thu_am']), dict(todo='rank_ui', who='sam', slots=['thu_pm', 'fri_am'])]
    assert solo['uses_wait'][0]['concern'] == '문제가 나오면 대응' and solo['deferred'] == []
    split = next(o for o in opts if o['kind'] == 'split+optional')
    assert split['assign'][0] == dict(todo='rank_server', who='sam', slots=['thu_pm'])
    assert [d['todo'] for d in split['deferred']] == ['시작 메뉴', '일시정지 메뉴']


def test_screen_must_finish_after_server():
    s = sc()
    opts, _ = planner.build_options(s, ALL)
    for o in opts:
        end = {a['todo']: max(s['slots'].index(x) for x in a['slots']) for a in o['assign']}
        assert end['rank_ui'] > end['rank_server']
    bad = dict(assign=[dict(todo='rank_server', who='sam', slots=['fri_am']), dict(todo='rank_ui', who='ben', slots=['thu_am', 'thu_pm'])], uses_wait=[], deferred=[dict(task='menu')])
    assert any('늦지 않음' in p for p in planner.check_option(s, bad))


def test_every_enumerated_answer_is_valid():
    s = sc()
    found = planner._enumerate(s, ALL, None, None, False)
    assert len(found) >= 2 and all(planner.check_option(s, o) == [] for o in found)


def test_defer_order_changes_what_slips():
    s = sc()
    opts, _ = planner.build_options(s, ALL, defer_order={'ben': ['설정 메뉴']})
    split = next(o for o in opts if o['kind'].startswith('split'))
    assert [d['todo'] for d in split['deferred']] == ['설정 메뉴']        # 2칸짜리 하나로 충분


def test_without_ben_only_the_solo_answer():
    s = sc()
    opts, info = planner.build_options(s, ['sam', 'leo', 'zoe'])
    assert [o['kind'] for o in opts] == ['solo+wait'] and info['level'] == 'full'


def test_no_answer_at_full_scope_falls_back_to_reduced_scope():
    s = sc()
    s['lanes']['sam'][3] = ('deploy', 'work')                      # 대기 칸이 없다
    opts, info = planner.build_options(s, ['sam', 'leo', 'zoe'])   # Ben도 없다
    assert info['level'] == 'reduced' and opts and all(o['reduced'] and o['drops'] == ['내 순위 강조', '친구 비교'] for o in opts)
    assert all(planner.check_option(s, o) == [] for o in opts)


def test_no_answer_even_reduced_names_the_blocking_must_tasks():
    s = sc()
    s['lanes']['sam'] = [('save', 'work')] + [('deploy', 'work')] * 5 + [(None, 'free')]
    opts, info = planner.build_options(s, ['sam', 'leo', 'zoe'])
    assert opts == [] and info['level'] == 'none'
    assert {b['task'] for b in info['blockers']} == {'save', 'deploy'}


def test_check_rejects_must_task_slot_and_deadline():
    s = sc()
    late = dict(assign=[dict(todo='rank_server', who='sam', slots=['thu_pm']), dict(todo='rank_ui', who='sam', slots=['fri_am', 'fri_pm'])], uses_wait=[], deferred=[])
    assert any('마감 뒤' in p for p in planner.check_option(s, late))
    must = dict(assign=[dict(todo='rank_server', who='sam', slots=['wed_am']), dict(todo='rank_ui', who='sam', slots=['thu_pm', 'fri_am'])], uses_wait=[], deferred=[])
    assert any('필수 업무' in p for p in planner.check_option(s, must))
    silent_wait = dict(assign=[dict(todo='rank_server', who='sam', slots=['thu_am']), dict(todo='rank_ui', who='sam', slots=['thu_pm', 'fri_am'])], uses_wait=[], deferred=[])
    assert any('대기 칸' in p for p in planner.check_option(s, silent_wait))


def test_apply_marks_changed_cells():
    s = sc()
    opts, _ = planner.build_options(s, ALL)
    solo = next(o for o in opts if o['kind'] == 'solo+wait')
    lanes = planner.apply(s, solo)
    assert [c['changed'] for c in lanes['sam']] == [False, False, False, True, True, True, False]
    assert lanes['sam'][3]['over_wait'] and lanes['sam'][3]['label'] == '랭킹 서버'
    assert not any(c['changed'] for c in lanes['ben'])
