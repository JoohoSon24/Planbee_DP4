"""칸 계산과 답 만들기. 모델을 쓰지 않는다.

- candidates(): 한 사람이 새 업무에 쓸 수 있는 칸 (빈 칸, 대기 칸, 선택 업무 칸). 마감 전만.
- build_options(): 후보로 되는 답을 전부 만들고, 비용이 겹치는 것을 추려 종류별 하나만 남긴다.
  되는 답이 없으면 범위를 줄여 다시 찾고, 그래도 없으면 막는 필수 업무를 알려 준다.
- check_option(): 답 하나를 보드에 대어 다시 검증한다 (build_options 와 따로 짠 검사).
"""
from itertools import combinations, product
from pathlib import Path

from ..store import load_yaml
from . import cards as cards_mod

SEED = Path(__file__).resolve().parents[2] / 'seed'


def load(name='goal_rank', lang='ko'):
    sc = load_yaml(SEED / name / 'scenario.yaml')
    en = sc.pop('en', {})
    if lang == 'en':                              # 표시 문자열만 통째로 바꾼다. id는 영문이라 그대로 남는다.
        def tx(x):
            if isinstance(x, str):
                return en.get(x, x)
            if isinstance(x, list):
                return [tx(v) for v in x]
            if isinstance(x, dict):
                return {tx(k) if isinstance(k, str) else k: tx(v) for k, v in x.items()}
            return x
        sc = tx(sc)
    sc['lang'] = 'en' if lang == 'en' else 'ko'
    sc['card_defaults'] = sc.pop('cards', {})      # 위임카드 처음 값. 적용은 v2가 sc['cards']를 넣을 때만 (기존 /goal 은 카드 없음)
    sc['lanes'] = {p: [tuple(x) for x in lane] for p, lane in sc['lanes'].items()}
    return sc


def _idx(sc, slot):
    return sc['slots'].index(slot)


def candidates(sc, pid, allow_wait=True):
    out = []
    card = cards_mod.of(sc, pid)                                            # 그 사람의 위임카드가 허락한 칸만
    if not card['take_new'] or card['max_slots'] <= 0:
        return out
    start = _idx(sc, sc.get('sprint', {}).get('today', sc['slots'][0]))      # 지난 칸은 쓸 수 없다
    for i, (tid, state) in enumerate(sc['lanes'][pid][:_idx(sc, sc['deadline']) + 1]):
        if i < start:
            continue
        slot = sc['slots'][i]
        if slot in card['blocked']:
            continue
        if state == 'free':
            out.append(dict(id=f'{pid}:{slot}', slot=slot, type='free'))
        elif state == 'wait':
            if allow_wait and card['use_wait']:
                out.append(dict(id=f'{pid}:{slot}', slot=slot, type='wait', task=tid, note=sc['tasks'][tid]['note']))
        elif sc['tasks'][tid]['kind'] == 'optional' and card['defer_optional']:
            out.append(dict(id=f'{pid}:{slot}', slot=slot, type='optional', task=tid))
    return out


def deferred_todos(sc, tid, n_slots, order=None):
    """선택 업무에서 n_slots 칸을 비우려면 어떤 할 일이 밀리는가 (미룰 순서대로)."""
    sizes = sc['tasks'][tid]['todos']
    order = [d for d in (order or []) if d in sizes] + [d for d in sizes if d not in (order or [])]
    out, got = [], 0
    for d in order:
        if got >= n_slots:
            break
        if sizes[d] > 0:
            out.append(d)
            got += sizes[d]
    return out


def _todos(sc, reduced):
    todos = [dict(t) for t in sc['issue']['task']['todos']]
    red = sc['issue']['task'].get('reduce')
    if reduced and red:
        for t in todos:
            if t['id'] == red['todo']:
                t['slots'] = red['slots']
    return todos


def _enumerate(sc, invited, concerns, defer_order, reduced, allow_wait=True):
    todos = _todos(sc, reduced)
    cand = {p: {c['slot']: c for c in candidates(sc, p, allow_wait)} for p in invited}
    per_todo = []
    for t in todos:
        choices = []
        for who in t['can_do']:
            if who not in cand:
                continue
            for slots in combinations(sorted(cand[who], key=lambda s: _idx(sc, s)), t['slots']):
                choices.append((t, who, slots))
        per_todo.append(choices)
    found = []
    for combo in product(*per_todo):
        used = [(who, s) for _, who, slots in combo for s in slots]
        if len(set(used)) != len(used):
            continue                                   # 같은 사람의 같은 칸을 두 번 쓸 수 없다
        if any(sum(1 for w, _ in used if w == p) > cards_mod.of(sc, p)['max_slots'] for p in {w for w, _ in used}):
            continue                                   # 위임카드: 새 일에 쓸 수 있는 칸 수
        end = {t['id']: max(_idx(sc, s) for s in slots) for t, _, slots in combo}
        if any(t.get('finishes_after') and end[t['id']] <= end[t['finishes_after']] for t, _, _ in combo):
            continue                                   # 연결: 마지막 칸은 선행 할 일이 끝난 뒤
        waits = [dict(who=p, slot=s, task=cand[p][s]['task'], concern=(concerns or {}).get(p)) for p, s in used if cand[p][s]['type'] == 'wait']
        opt = {}
        for p, s in used:
            if cand[p][s]['type'] == 'optional':
                opt[(p, cand[p][s]['task'])] = opt.get((p, cand[p][s]['task']), 0) + 1
        deferred = [dict(who=p, task=tid, todo=d) for (p, tid), n in sorted(opt.items()) for d in deferred_todos(sc, tid, n, (defer_order or {}).get(p))]
        doers = sorted({who for _, who, _ in combo})
        kind = ('solo' if len(doers) == 1 else 'split') + ('+wait' if waits else '') + ('+optional' if opt else '')
        found.append(dict(assign=[dict(todo=t['id'], who=who, slots=list(slots)) for t, who, slots in combo], uses_wait=waits,
                          deferred=deferred, cost=(len(waits), sum(opt.values())), kind=kind, reduced=bool(reduced)))
    return found


DEFAULTS = dict(wait=True, reduce=False, must=[], prefer='fast')


def settings_of(settings):
    st = dict(DEFAULTS, **{k: v for k, v in (settings or {}).items() if k in DEFAULTS and v is not None})
    st['must'] = list(dict.fromkeys(st['must']))
    st['prefer'] = st['prefer'] if st['prefer'] in ('fast', 'even') else 'fast'
    return st


def _key(sc, r, reduced):
    start = {a['todo']: min(_idx(sc, s) for s in a['slots']) for a in r['assign']}
    early = sum(1 for t in _todos(sc, reduced) if t.get('finishes_after') for a in r['assign'] if a['todo'] == t['id']
                for s in a['slots'] if _idx(sc, s) < start[t['finishes_after']])     # 선행 할 일보다 먼저 시작하는 칸은 적을수록 좋다
    return [early] + [_idx(sc, s) for a in r['assign'] for s in a['slots']]


def _pick(sc, found, reduced):
    keep = [r for r in found if not any(o['cost'][0] <= r['cost'][0] and o['cost'][1] <= r['cost'][1] and o['cost'] != r['cost'] for o in found)]
    best = {}
    for r in keep:                                     # 같은 종류는 가장 이른 칸 하나만
        k = _key(sc, r, reduced)
        if r['kind'] not in best or k < best[r['kind']][0]:
            best[r['kind']] = (k, r)
    return [v[1] for v in best.values()]


def _order(sc, opts, prefer):
    end = lambda r: max(_idx(sc, s) for a in r['assign'] for s in a['slots'])
    load = lambda r: max(sum(len(a['slots']) for a in r['assign'] if a['who'] == w) for w in {a['who'] for a in r['assign']})
    if prefer == 'even':
        return sorted(opts, key=lambda r: (r['reduced'], load(r), end(r), r['cost']))
    return sorted(opts, key=lambda r: (r['reduced'], end(r), len({x['who'] for x in r['assign']}), r['cost']))


def build_options(sc, invited, concerns=None, defer_order=None, settings=None):
    """returns (options, info). info['level']: 'full' | 'reduced' | 'none'.

    settings (PM이 토론 준비에서 정함):
      wait   - 사람 없이 도는 시간(대기 칸)에 일을 넣어도 되는가
      reduce - 범위를 줄인 답도 같이 보여 줄까 (기본은 되는 답이 없을 때만 줄인다)
      must   - 꼭 참여: 할 수 있는 일이 있으면 답에 반드시 들어간다
      prefer - 'fast' 빨리 끝내기 | 'even' 부담 고르게: 답의 순서와 첫 답을 정한다
    """
    st = settings_of(settings)
    def must_ok(r, reduced):
        need = [m for m in st['must'] if m in invited and any(m in t['can_do'] for t in _todos(sc, reduced))]
        return all(any(a['who'] == m for a in r['assign']) for m in need)
    for level, reduced in (('full', False), ('reduced', True)):
        if reduced and not sc['issue']['task'].get('reduce'):
            break
        found = [r for r in _enumerate(sc, invited, concerns, defer_order, reduced, st['wait']) if must_ok(r, reduced)]
        if not found:
            continue
        out = _pick(sc, found, reduced)
        if not reduced and st['reduce'] and sc['issue']['task'].get('reduce'):
            red = [r for r in _enumerate(sc, invited, concerns, defer_order, True, st['wait']) if must_ok(r, True)]
            red = [r for r in _pick(sc, red, True) if all(r['cost'][0] < o['cost'][0] or r['cost'][1] < o['cost'][1] for o in out)]
            out += red[:1]                              # 덜 건드리는 대신 범위를 줄이는 답 하나
        out = _order(sc, out, st['prefer'])
        for i, r in enumerate(out, 1):
            r['id'] = f'opt_{i}'
            if r['reduced']:
                r['drops'] = list(sc['issue']['task']['reduce']['drops'])
        return out, dict(level=level, all=len(found), kept=len(out), settings=st)
    return [], dict(level='none', all=0, kept=0, settings=st, blockers=blockers(sc, invited))


def blockers(sc, invited):
    """답이 없을 때: 할 수 있는 사람의 마감 전 칸을 막고 있는 필수 업무."""
    doers = {w for t in sc['issue']['task']['todos'] for w in t['can_do'] if w in invited}
    out = {}
    for p in sorted(doers):
        for tid, state in sc['lanes'][p][:_idx(sc, sc['deadline']) + 1]:
            if tid and state == 'work' and sc['tasks'][tid]['kind'] == 'must':
                out.setdefault(tid, dict(task=tid, name=sc['tasks'][tid]['name'], who=p, slots=0))['slots'] += 1
    return list(out.values())


def check_option(sc, opt):
    """독립 검증. 문제가 없으면 빈 목록."""
    problems, used, end = [], set(), {}
    need = {t['id']: t for t in _todos(sc, opt.get('reduced'))}
    waits = {(w['who'], w['slot']) for w in opt.get('uses_wait', [])}
    deferred_tasks = {d['task'] for d in opt.get('deferred', [])}
    seen = set()
    for a in opt['assign']:
        t = need.get(a['todo'])
        if not t:
            problems.append(f"모르는 할 일 {a['todo']}")
            continue
        seen.add(a['todo'])
        if a['who'] not in t['can_do']:
            problems.append(f"{a['who']}는 {a['todo']}를 할 수 없음")
        if len(a['slots']) != t['slots']:
            problems.append(f"{a['todo']} {len(a['slots'])}/{t['slots']}칸")
        for s in a['slots']:
            i = _idx(sc, s)
            if i > _idx(sc, sc['deadline']):
                problems.append(f"{a['todo']}가 마감 뒤 ({s})")
            if (a['who'], s) in used:
                problems.append(f"{a['who']}의 {s}를 두 번 씀")
            used.add((a['who'], s))
            tid, state = sc['lanes'][a['who']][i]
            if state == 'wait':
                if (a['who'], s) not in waits:
                    problems.append(f"{a['who']}의 {s}는 대기 칸인데 표시가 없음")
            elif state == 'work':
                if sc['tasks'][tid]['kind'] != 'optional':
                    problems.append(f"{a['who']}의 {s}는 필수 업무({tid}) 칸")
                elif tid not in deferred_tasks:
                    problems.append(f"{a['who']}의 {s}는 선택 업무({tid}) 칸인데 밀리는 할 일이 없음")
            end[a['todo']] = max(end.get(a['todo'], -1), i)
    for who in {a['who'] for a in opt['assign']}:      # 위임카드
        c, n = cards_mod.of(sc, who), sum(len(a['slots']) for a in opt['assign'] if a['who'] == who)
        if not c['take_new']:
            problems.append(f"{who}의 위임카드: 새 일을 맡지 않음")
        if n > c['max_slots']:
            problems.append(f"{who}의 위임카드: 새 일 {n}칸 > {c['max_slots']}칸")
        for a in opt['assign']:
            if a['who'] == who:
                for s in a['slots']:
                    tid0, st0 = sc['lanes'][who][_idx(sc, s)]
                    if s in c['blocked']:
                        problems.append(f"{who}의 위임카드: {s} 안 됨")
                    if st0 == 'wait' and not c['use_wait']:
                        problems.append(f"{who}의 위임카드: 대기 칸 {s} 안 씀")
                    if st0 == 'work' and tid0 and sc['tasks'][tid0]['kind'] == 'optional' and not c['defer_optional']:
                        problems.append(f"{who}의 위임카드: 선택 업무 칸 {s} 안 내줌")
    for tid, t in need.items():
        if tid not in seen:
            problems.append(f'{tid} 배정 없음')
        if t.get('finishes_after') and tid in end and t['finishes_after'] in end and end[tid] <= end[t['finishes_after']]:
            problems.append(f"{tid}의 마지막 칸이 {t['finishes_after']}보다 늦지 않음")
    return problems


def apply(sc, opt):
    """답을 적용한 일정 (화면용). 바뀐 칸에 changed=True."""
    lanes = {p: [dict(task=tid, state=state, changed=False) for tid, state in lane] for p, lane in sc['lanes'].items()}
    names = {t['id']: t['name'] for t in sc['issue']['task']['todos']}
    for a in opt['assign']:
        for s in a['slots']:
            cell = lanes[a['who']][_idx(sc, s)]
            cell.update(task=sc['issue']['task']['id'], todo=a['todo'], label=names[a['todo']], state='work', changed=True, over_wait=cell['state'] == 'wait')
    return lanes
