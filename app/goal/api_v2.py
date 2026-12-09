"""목표 변경 흐름 v2의 API (/goal2, front/goal_v2.html): 이슈 자유 입력 · 위임카드. 기존 /goal (api.py)과 상태를 나누지 않고 따로 둔다.

원래 설명: 목표 변경 흐름의 API. 한 팀·한 PM의 데모 상태를 메모리에 둔다 (서버를 다시 켜면 처음으로)."""
import json
import queue
import threading
from copy import deepcopy

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import cards as cards_mod, issue as issue_mod, planner, proxies

router = APIRouter(prefix='/goal2', tags=['goal-v2'])
_lock = threading.Lock()
MAX_TRIES = 6
_state = dict(phase='issue', talk=None, choices={}, event=None, lang='ko', attempts=[], cur=None, issue=None)   # issue → talk → decide → done → event → done
# issue: None = 아직 안 정함 · 'preset' = 시나리오의 예시 이슈 · dict = PM이 쓴 이슈를 해석한 것 (issue.py)


def _cards():
    if _state.get('cards') is None:                       # 처음 값: 시나리오의 cards:
        _state['cards'] = cards_mod.defaults(planner.load())
    return _state['cards']


def _sc():
    sc = planner.load(lang=_state['lang'])
    sc = issue_mod.apply(sc, _state['issue']) if isinstance(_state['issue'], dict) else sc
    sc['cards'] = deepcopy(_cards())
    if sc['lang'] != 'ko':                                  # 기본 메모는 그 언어로 (직접 쓴 메모는 그대로)
        ko, here = cards_mod.defaults(planner.load()), cards_mod.defaults(planner.load(lang=sc['lang']))
        for p, c in sc['cards'].items():
            if c['note'] == ko[p]['note']:
                c['note'] = here[p]['note']
    return sc


class Issue(BaseModel):
    text: str | None = None
    preset: bool = False
    force: bool = False          # 되물은 뒤 PM이 '그래도 새 일로 넣기'를 누름


class Start(BaseModel):
    invited: list[str] | None = None
    settings: dict | None = None


class Tune(BaseModel):
    text: str
    invited: list[str] | None = None
    settings: dict | None = None


class Card(BaseModel):
    take_new: bool | None = None
    use_wait: bool | None = None
    defer_optional: bool | None = None
    max_slots: int | None = None
    blocked: list[str] | None = None
    note: str | None = None


class Decide(BaseModel):
    group: str
    option: str


def _chosen(sc, talk, choices):
    out = {}
    for d in (talk or {}).get('decisions', []):
        out[d['group']] = next((o for o in d['options'] if o['id'] == choices.get(d['group'])), None)
    return out


def _event_sc(sc):
    """사건 뒤의 보드: 그 사람의 그 칸이 원래 업무의 대응으로 꽉 찬다."""
    ev, sc2 = sc['event'], deepcopy(sc)
    lane = sc2['lanes'][ev['who']]
    lane[planner._idx(sc, ev['slot'])] = (ev['task'], 'work')
    return sc2


def _key(sc, o):
    return [planner._idx(sc, x) for a in o['assign'] for x in a['slots']]


def _event_decision(sc, rank, invited, order, settings=None):
    """사건이 고른 답과 겹치면 다시 짠 답을 낸다. 겹치지 않으면 None."""
    ev = sc['event']
    if not any(a['who'] == ev['who'] and ev['slot'] in a['slots'] for a in rank['assign']):
        return None
    sc2 = _event_sc(sc)
    st = dict(planner.settings_of(settings), must=[], reduce=False)
    opts, info = planner.build_options(sc2, invited, None, order, st)
    if info['level'] == 'full' and sc['issue']['task'].get('reduce'):   # 범위를 줄이고 지금 사람들로만 하는 답도 같이 보여 준다
        red = [r for r in planner._enumerate(sc2, invited, None, order, True, st['wait']) if r['cost'] == (0, 0)]
        if red:
            r = min(red, key=lambda r: _key(sc2, r))
            r.update(id='opt_r', drops=list(sc['issue']['task']['reduce']['drops']))
            opts.append(r)
    opts = [o for o in opts if not planner.check_option(sc2, o)]
    b = rank.get('backup')
    plan = lambda o: [(a['todo'], a['who'], tuple(a['slots'])) for a in o['assign']]
    rec = next((o['id'] for o in opts if b and any(a['who'] == b['who'] and a['todo'] == b['todo'] and a['slots'] == b['slots'] for a in o['assign'])), None)
    out = [dict(proxies.describe_option(sc2, o), recommended=o['id'] == rec) for o in opts]
    out.sort(key=lambda o: not o['recommended'])
    hit = next(r for r in rank['rows'] if ev['slot'] in r['slots'])
    return dict(group='event', question=proxies.K(sc, f"{proxies.josa(hit['todo'], '을를')} {sc['slot_labels'][ev['slot']]}에 못 해요. 어떻게 할까요?", f"The {hit['todo']} can't happen on {sc['slot_labels'][ev['slot']]}. What now?"), options=out, level=info['level'],
                blockers=[dict(b, owner=sc['people'][b['who']]['name']) for b in info.get('blockers', [])])


def view(sc=None):
    sc = sc or _sc()
    k = lambda ko, en: proxies.K(sc, ko, en)
    talk, choices = _state['talk'], _state['choices']
    chosen = _chosen(sc, talk, choices)
    T, L, issue = deepcopy(sc['tasks']), sc['slot_labels'], sc['issue']['task']
    rank = chosen.get('rank')
    ev, E = sc.get('event'), _state['event']
    before = rank
    if E and E.get('choice'):
        rank = next(o for o in E['decision']['options'] if o['id'] == E['choice'])
        sc = _event_sc(sc)                      # 이후로는 사건 뒤의 보드가 기준이다
    lanes = planner.apply(sc, rank) if rank else {p: [dict(task=t, state=s, changed=False) for t, s in lane] for p, lane in sc['lanes'].items()}
    if E:
        cell = lanes[ev['who']][planner._idx(sc, ev['slot'])]
        if E.get('decision') and not E.get('choice'):
            cell.update(conflict=True, label=f"{cell.get('label')} ✕ {ev['label']}")
        else:
            cell.update(task=ev['task'], state='work', event=True, label=ev['label'], changed=False)
    docs = {tid: dict(id=tid, name=t['name'], owner=t['owner'], kind=t['kind'], note=t['note'], result=t['result'],
                      code=t.get('code'), files=list(sc.get('files', {}).get(tid, [])), todos=[dict(name=n, slots=n_slots, tag=None) for n, n_slots in t['todos'].items()]) for tid, t in T.items()}
    if rank:
        for d in rank['deferred']:
            for td in docs[d['task']]['todos']:
                if td['name'] == d['todo']:
                    td.update(tag=k('다음 스프린트로', 'Next sprint'), tone='bad')
        docs[issue['id']] = dict(id=issue['id'], name=issue['name'], owner=issue['owner'], kind='must', note=k('금 정오 빌드에 들어간다', 'Goes into the Fri noon build'), result=issue['result'], code=issue.get('code'), files=list(sc.get('files', {}).get(issue['id'], [])), drops=list(rank.get('drops', [])),
                                 todos=[dict(name=r['todo'], slots=len(r['slots']), tag=f"{r['name']} · {r['when']}") for r in rank['rows']]
                                 + [dict(name=x, slots=0, tag=k('이번 데모에서 뺌', 'Cut from this demo'), tone='bad') for x in rank.get('drops', [])])
        for w in rank['uses_wait']:
            docs[w['task']]['todos'].append(dict(name=k('문제가 나오면 대응', 'Respond if it breaks'), slots=0, tag=k(f"{L[w['slot']]} · {proxies.josa(issue['name'], '와과')} 겹침", f"{L[w['slot']]} · overlaps the {issue['name'].lower()}"), tone='bad'))
    test = chosen.get('test')
    if test:
        link = sc['links'][test['who']]
        if test['my_slots'] == 0:
            docs[link['task']]['todos'].append(dict(name=issue['name'], slots=0, tag=k('추가됨', 'Added')))
        else:
            i = planner._idx(sc, sc['deadline'])
            cell = lanes[test['who']][i]
            cell.update(changed=True, label=k(f"{issue['name']} 확인", f"{issue['name']} check"), prev=cell['task'])
    for lane in lanes.values():
        for i, c in enumerate(lane):
            c.update(slot=sc['slots'][i], name=c.get('label') or (T[c['task']]['name'] if c['task'] in T else (issue['name'] if c['task'] else None)))
    pending = [d['group'] for d in (talk or {}).get('decisions', []) if d['options'] and d['group'] not in choices]
    if E and E.get('decision') and not E.get('choice'):
        pending.append('event')
    effects = _effects(sc, dict(chosen, rank=rank), lanes) if rank else None
    event = None
    if E:
        base = {p: [dict(task=t, state=st, changed=False, slot=sc['slots'][i], name=T[t]['name'] if t in T else None) for i, (t, st) in enumerate(lane)] for p, lane in _event_sc(_sc()).get('lanes').items()} if E.get('decision') else None
        if base:
            base[ev['who']][planner._idx(sc, ev['slot'])].update(event=True, name=ev['label'])
        outcome = (k(f"{issue['name']} 계획 유지 · {ev['label']}과 충돌 없음", f"{issue['name']} plan holds · no clash with the {ev['label'].lower()}") if not E.get('decision') else
                   None if not E.get('choice') else
                   k('예비 합의안으로 진행', 'Going with the agreed backup') if next(o for o in E['decision']['options'] if o['id'] == E['choice']).get('recommended') else
                   k('재조정안으로 진행', 'Going with the replanned answer'))
        event = dict(text=ev['text'], files=list(ev.get('files', [])), talk=E.get('talk'), who=ev['who'], slot=ev['slot'], decision=E.get('decision'), choice=E.get('choice'), outcome=outcome, base=base,
                     before=[f"{r['name']} · {r['todo']} · {r['when']}" for r in before['rows']] if before and E.get('choice') else None)
        if effects:
            effects['event'] = dict(text=ev['text'], outcome=outcome)
            note = dict(kind='note', text=f"{ev['label']} · {sc['slot_labels'][ev['slot']]}")
            row = next((p for p in effects['people'] if p['who'] == ev['who']), None)
            if row:
                row['items'].insert(0, note)
            else:
                effects['people'].insert(0, dict(who=ev['who'], name=sc['people'][ev['who']]['name'], items=[note]))
    spec = _state['issue']
    preset = planner.load(lang=sc['lang'])
    issue_state = dict(set=spec is not None, source=None if spec is None else 'preset' if spec == 'preset' else 'custom',
                       spec={x: spec.get(x) for x in ('name', 'summary', 'text', 'by', 'understood', 'question')} if isinstance(spec, dict) else None,
                       preset=dict(name=preset['issue']['task']['name'], text=preset['request']['text'], sender=preset['request']['sender']))
    card_defaults = cards_mod.defaults(planner.load(lang=sc['lang']))       # sc['cards'] 도 같은 언어의 메모다
    cards_view = {p: dict(c, summary=cards_mod.summary(sc, p), is_default={k: v for k, v in c.items()} == {k: v for k, v in card_defaults[p].items()},
                          note_default=card_defaults[p]['note']) for p, c in sc['cards'].items()}
    return dict(phase=_state['phase'], issue_state=issue_state, cards=cards_view, scenario=dict(id=sc['id'], title=sc['title'], slots=[dict(id=s, label=L[s]) for s in sc['slots']], deadline=sc['deadline'],
                                                     people=sc['people'], issue=dict(text=sc['issue']['text'], task=issue['id'], name=issue['name'], code=issue.get('code'), todos=[dict(id=x['id'], name=x['name'], code=x.get('code'), slots=x['slots'], can_do=list(x['can_do']), finishes_after=x.get('finishes_after')) for x in issue['todos']], files=list(sc.get('files', {}).get(issue['id'], []))), request=sc.get('request'), event=dict(who=sc['event']['who'], slot=sc['event']['slot'], label=sc['event']['label']) if sc.get('event') else None),
                lanes=lanes, docs=docs, talk=talk, choices=choices, pending=pending, effects=effects, event=event, lang=sc['lang'], hive=_hive(sc, talk),
                has_event=not isinstance(_state['issue'], dict), today=(ev['slot'] if E else sc['sprint']['today']), sprint=dict(sc['sprint'], must=sum(1 for t in T.values() if t['kind'] == 'must'), optional=[t['name'] for t in T.values() if t['kind'] == 'optional']),
                recommend=_recommend(sc), deps=_deps(sc), cur=_state['cur'],
                attempts=[dict(i=i, invited=a['invited'], settings=a['settings'], thread=a['thread'], agreed=a.get('agreed', []), gap=a.get('gap', []),
                               answers=[o['title'] for d in a['decisions'] if d['group'] == 'rank' for o in d['options']], level=a['decisions'][0].get('level') if a['decisions'] else None) for i, a in enumerate(_state['attempts'])], impacted=sorted({c['task'] for p in sc['people'] for c in planner.candidates(sc, p) if c.get('task')} | {l['task'] for l in sc.get('links', {}).values()}))


def _recommend(sc):
    """누구를 부르면 좋은지: 이슈 일을 할 수 있거나, 맡은 업무가 이슈와 이어진 사람."""
    k = lambda ko, en: proxies.K(sc, ko, en)
    T, issue = sc['tasks'], sc['issue']['task']
    out = []
    for p in sc['people']:
        can = [t['name'] for t in issue['todos'] if p in t['can_do']]
        link = sc.get('links', {}).get(p)
        if can and not cards_mod.of(sc, p)['take_new']:
            out.append(dict(who=p, on=False, kind='none', why=k('위임카드에서 새 일을 받지 않기로 했어요', 'Their card says no new work')))
        elif can:
            c = planner.candidates(sc, p)
            n = {x: [y for y in c if y['type'] == x] for x in ('free', 'wait', 'optional')}
            bits = ([k(f"빈 칸 {len(n['free'])}", f"{len(n['free'])} free")] if n['free'] else []) + ([k(f"대기 칸 {len(n['wait'])}", f"{len(n['wait'])} unattended")] if n['wait'] else []) + \
                   ([k(f"{T[n['optional'][0]['task']]['name']} 미루기 가능", f"can defer {T[n['optional'][0]['task']]['name']}")] if n['optional'] else [])
            out.append(dict(who=p, on=True, kind='doer', why=k(f"{proxies.josa(', '.join(can), '을를')} 할 수 있어요", f"Can do the {', '.join(can).lower()}") + (' · ' + ' · '.join(bits) if bits else '')))
        elif link:
            out.append(dict(who=p, on=True, kind='link', why=k(f"{proxies.josa(T[link['task']]['name'], '이가')} {proxies.josa(issue['name'], '와과')} 이어져요", f"{T[link['task']]['name']} depends on the {issue['name'].lower()}")))
        else:
            out.append(dict(who=p, on=False, kind='none', why=k(f"{proxies.josa(issue['name'], '와과')} 이어진 업무가 없어요", f"No task touches the {issue['name'].lower()}")))
    return out


def _deps(sc):
    issue = sc['issue']['task']
    return [dict(src=issue['id'], dst=l['task'], who=p, text=l['relation']) for p, l in sc.get('links', {}).items()]


def _hive(sc, talk):
    """코드가 모든 답에 거는 규칙. 답은 전부 이 규칙을 통과한 것만 나온다."""
    k = lambda ko, en: proxies.K(sc, ko, en)
    L, issue = sc['slot_labels'], sc['issue']['task']
    dep = next((t for t in issue['todos'] if t.get('finishes_after')), None)
    names = {t['id']: t['name'] for t in issue['todos']}
    rules = [dict(id='deadline', name=k('마감', 'Deadline'), text=k(f"{L[sc['deadline']]}까지 끝난 것만 빌드에 들어가요", f"Only work done by {L[sc['deadline']]} makes the build")),
             dict(id='must', name=k('필수 보호', 'Must-haves'), text=k('필수 업무 칸은 건드리지 않아요', 'Slots of must-have tasks are never touched')),
             dict(id='role', name=k('역할', 'Role'), text=k('할 수 있는 사람에게만 맡겨요', 'Work only goes to people who can do it')),
             dict(id='overlap', name=k('겹침', 'Overlap'), text=k('한 사람이 한 칸에 한 가지 일만 해요', 'One person, one thing per slot'))]
    if dep:
        rules.insert(1, dict(id='order', name=k('순서', 'Order'), text=k(f"{proxies.josa(names[dep['id']], '은는')} {names[dep['finishes_after']]}가 끝난 뒤에 마무리해요", f"The {names[dep['id']]} wraps up after the {names[dep['finishes_after']]}")))
    info = (talk or {}).get('info') or {}
    return dict(rules=rules, found=info.get('all'), kept=info.get('kept'), level=info.get('level'))


def _effects(sc, chosen, lanes):
    """정한 것의 효과: 사람별로 바뀐 것, 코드가 확인한 것, 지켜볼 것."""
    P, T, L, issue = sc['people'], sc['tasks'], sc['slot_labels'], sc['issue']['task']
    rank, test = chosen.get('rank'), chosen.get('test')
    k = lambda ko, en: proxies.K(sc, ko, en)
    people = {}
    add = lambda who, kind, text: people.setdefault(who, []).append(dict(kind=kind, text=text))
    for r in rank['rows']:
        add(r['who'], 'new', f"{r['todo']} · {r['when']}" + (k(' (대기 시간에)', ' (in the wait slot)') if r['over_wait'] else ''))
    for d in rank['deferred']:
        add(d['who'], 'defer', k(f"{d['task_name']}의 {d['todo']} → 다음 스프린트", f"{d['task_name']}: {d['todo']} → next sprint"))
    if test:
        add(test['who'], 'new' if test['my_slots'] else 'note', test['way'] if test['my_slots'] else k(f"{test['way']} (손 안 듦)", f"{test['way']} (no hands needed)"))
        if test['my_slots']:
            add(test['who'], 'defer', test['demo_effect'])
    if rank.get('backup'):
        bn = [t['name'] for t in issue['todos'] if t['id'] == rank['backup']['todo']][0]
        bs = ', '.join(L[s] for s in rank['backup']['slots'])
        add(rank['backup']['who'], 'note', k(f"예비: {bs}에 {bn} 이어받기", f"Backup: take over the {bn} on {bs}"))
    dl = planner._idx(sc, sc['deadline'])
    end = max(planner._idx(sc, s) for r in rank['rows'] for s in r['slots'])
    moved_must = [d for d in rank['deferred'] if T[d['task']]['kind'] == 'must']
    problems = planner.check_option(sc, rank)
    checks = [dict(ok=end <= dl, text=k(f"{proxies.josa(issue['name'], '이가')} {L[sc['slots'][end]]}에 끝나요 · 마감 {L[sc['deadline']]}", f"The {issue['name'].lower()} finishes {L[sc['slots'][end]]} · deadline {L[sc['deadline']]}")),
              dict(ok=not moved_must, text=k('필수 업무는 밀리지 않아요', 'No must-have task slips') if not moved_must else k('필수 업무가 밀려요', 'A must-have task slips')),
              dict(ok=not problems, text=k('순서 · 역할 · 겹침 규칙을 모두 지켜요', 'Order, role and overlap rules all hold') if not problems else problems[0])]
    watch = [x for x in [rank.get('risk'), test and test.get('risk') and f"{T[sc['links'][test['who']]['task']]['name']}: {test['risk']}"] if x]
    demo = [rank['demo_effect']] + ([test['demo_effect']] if test and test['my_slots'] else [])
    return dict(people=[dict(who=p, name=P[p]['name'], items=people[p]) for p in P if p in people], checks=checks, watch=watch, demo=demo)


@router.get('/state')
def state(lang: str | None = None):
    with _lock:
        if lang in ('ko', 'en') and lang != _state['lang']:
            if _state['talk'] or isinstance(_state['issue'], dict):
                raise HTTPException(409, '토론을 시작하거나 이슈를 쓴 뒤에는 언어를 바꿀 수 없음')
            _state['lang'] = lang
        return view()


def _stream(work):
    """에이전트 말을 모델 답이 오는 대로 한 줄씩(NDJSON) 보낸다. 마지막 줄은 바뀐 화면 상태."""
    q = queue.Queue()
    def emit(kind, data):
        q.put(json.dumps(dict(data, type=kind), ensure_ascii=False))
    def run():
        try:
            emit('done', dict(state=work(emit)))
        except HTTPException as e:
            emit('error', dict(message=str(e.detail)))
        except Exception as e:                       # noqa: BLE001 — 화면에 알리고 끝낸다
            emit('error', dict(message=f'{type(e).__name__}: {e}'))
        finally:
            q.put(None)
    threading.Thread(target=run, daemon=True).start()
    def gen():
        while (x := q.get()) is not None:
            yield x + '\n'
    return StreamingResponse(gen(), media_type='application/x-ndjson', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.post('/talk/stream')
def talk_stream(body: Start):
    return _stream(lambda emit: _talk(body, emit))


@router.post('/talk')
def talk(body: Start):
    return _talk(body)


@router.put('/cards/{pid}')
def put_card(pid: str, body: Card):
    """한 사람의 위임카드를 바꾼다. 다음 토론부터 적용된다 (지금 보이는 제안은 그대로)."""
    with _lock:
        if U_LIVE.get('on'):
            raise HTTPException(409, '토론 중에는 카드를 바꿀 수 없음')
        sc = _sc()
        if pid not in sc['people']:
            raise HTTPException(404, '없는 팀원')
        _cards()[pid] = cards_mod.clean(sc, body.model_dump(exclude_none=True), base=_cards()[pid])
        return view()


@router.post('/cards/{pid}/reset')
def reset_card(pid: str):
    with _lock:
        d = cards_mod.defaults(planner.load())
        if pid not in d:
            raise HTTPException(404, '없는 팀원')
        _cards()[pid] = d[pid]
        return view()


@router.post('/cards/reset')
def reset_cards():
    with _lock:
        _state['cards'] = cards_mod.defaults(planner.load())
        return view()


U_LIVE = dict(on=False)      # 토론 스트림이 도는 동안 카드 변경을 막는다


@router.post('/issue')
def set_issue(body: Issue):
    """토론 전에 이슈를 정한다: 예시 이슈(preset) 또는 PM이 쓴 문장. 문장은 모델이 구조로 옮기고 코드가 검사한다."""
    text = (body.text or '').strip()[:600]
    if not body.preset and not text:
        raise HTTPException(422, '이슈 문장이 비어 있음')
    with _lock:
        if _state['talk'] or _state['attempts']:
            raise HTTPException(409, '토론을 시작한 뒤에는 이슈를 바꿀 수 없음. 처음부터 다시 시작하세요')
        base = planner.load(lang=_state['lang'])
    spec = 'preset' if body.preset else issue_mod.interpret(base, text, proxies.get_asker(), force=body.force)       # 모델 호출 동안 잠그지 않는다
    print(f"[goal] issue: {'예시' if body.preset else repr(text[:80])} → " + ('preset' if spec == 'preset' else f"{spec.get('name')} · 새 일 {spec.get('understood')} · {spec.get('by')}"), flush=True)
    with _lock:
        if _state['talk'] or _state['attempts']:
            raise HTTPException(409, '토론이 이미 시작됨')
        if isinstance(spec, dict) and spec.get('understood') is False:      # 새 일이 아니면 정하지 않고 되묻는다
            return dict(view(), issue_reply=dict(text=text, question=spec.get('question'), by=spec.get('by')))
        _state.update(issue=spec, phase='issue', choices={}, event=None)
        return view()


def _talk(body, emit=None):
    with _lock:
        if _state['issue'] is None:
            _state['issue'] = 'preset'          # 이슈를 고르지 않고 토론을 열면 예시 이슈로 한다
    sc = _sc()
    invited = [p for p in (body.invited or list(sc['people'])) if p in sc['people']]
    if not invited:
        raise HTTPException(422, '토론에 부를 사람이 없음')
    U_LIVE['on'] = True
    try:
        result = proxies.discuss(sc, invited, settings=body.settings, emit=emit, asker=proxies.get_asker(live_feel=bool(emit)))       # 호출하는 동안 잠그지 않는다
    finally:
        U_LIVE['on'] = False
    with _lock:
        _state['attempts'] = (_state['attempts'] + [result])[-MAX_TRIES:]
        _state.update(phase='decide' if any(d['options'] for d in result['decisions']) else 'talk', talk=result, cur=len(_state['attempts']) - 1, choices={}, event=None)
        return view(sc)


class Use(BaseModel):
    i: int


@router.post('/use')
def use(body: Use):
    """앞서 해 본 토론 중 하나로 돌아가 그 답으로 정한다. 정해 둔 것은 지운다."""
    with _lock:
        if _state['event']:
            raise HTTPException(409, '사건 뒤에는 시도를 바꿀 수 없음')
        if not 0 <= body.i < len(_state['attempts']):
            raise HTTPException(404, '없는 시도')
        t = _state['attempts'][body.i]
        _state.update(phase='decide' if any(d['options'] for d in t['decisions']) else 'talk', talk=t, cur=body.i, choices={})
        return view()


@router.post('/event')
def event():
    with _lock:
        if _state['phase'] != 'done' or _state['event']:
            raise HTTPException(409, '결정이 끝난 뒤에 한 번만 일어남')
        if isinstance(_state['issue'], dict):
            raise HTTPException(409, '직접 쓴 이슈에는 목 오전 사건 단계가 없음')
        sc = _sc()
        rank = _chosen(sc, _state['talk'], _state['choices'])['rank']
        d = _event_decision(sc, rank, _state['talk']['invited'], _state['talk'].get('order'), _state['talk'].get('settings'))
        _state['event'] = dict(decision=d, choice=None)
        _state['phase'] = 'event' if d else 'done'
        return view()


@router.post('/event/talk/stream')
def event_talk_stream():
    return _stream(lambda emit: event_talk(emit))


@router.post('/event/talk')
def event_talk(emit=None):
    """사건 뒤에 같은 사람들로 다시 이야기한다. 지금(사건 칸)부터의 칸만 쓴다. 미리 정한 예비와 같은 답은 표시한다."""
    with _lock:
        E = _state['event']
        if not (E and E.get('decision')) or E.get('choice'):
            raise HTTPException(409, '다시 이야기할 사건이 없음')
        sc, talk = _sc(), _state['talk']
    ev = sc['event']
    sc2 = _event_sc(sc)
    sc2['sprint'] = dict(sc2['sprint'], today=ev['slot'])
    rank = _chosen(sc, talk, _state['choices'])['rank']
    st = dict(planner.settings_of(talk.get('settings')), must=[], reduce=True)
    doers = [p for p in talk['invited'] if any(p in t['can_do'] for t in sc['issue']['task']['todos'])]      # 일을 맡을 수 있는 사람만 다시 부른다
    b = rank.get('backup')
    before = proxies.K(sc, f"정해 둔 답: {rank['title']}", f"Chosen plan: {rank['title']}") + (proxies.K(sc, f" · 미리 정한 예비: {b['text']}", f" · agreed backup: {b['text']}") if b else '')
    result = proxies.discuss(sc2, doers or talk['invited'], settings=st, situation=f"{ev['text']} {before}", emit=emit, asker=proxies.get_asker(live_feel=bool(emit)))
    d = next((x for x in result['decisions'] if x['group'] == 'rank'), None)
    with _lock:
        if d and d['options']:
            for o in d['options']:
                o['recommended'] = bool(b and any(r['who'] == b['who'] and r['slots'] == b['slots'] for r in o['rows']))
            d['options'].sort(key=lambda o: not o['recommended'])
            hit = next(r for r in rank['rows'] if ev['slot'] in r['slots'])
            E['decision'] = dict(d, group='event', question=proxies.K(sc, f"{proxies.josa(hit['todo'], '을를')} {sc['slot_labels'][ev['slot']]}에 못 해요. 어떻게 할까요?", f"The {hit['todo']} can't happen on {sc['slot_labels'][ev['slot']]}. What now?"))
        E['talk'] = dict(result, gap=[], decisions=[x for x in result['decisions'] if x['group'] == 'rank'])
        return view()


@router.post('/tune')
def tune(body: Tune):
    text = (body.text or '').strip()[:400]
    if not text:
        raise HTTPException(422, '빈 말')
    with _lock:
        sc = _sc()
    invited = [p for p in (body.invited or list(sc['people'])) if p in sc['people']]
    return proxies.tune(sc, text, invited, body.settings)


@router.post('/decide')
def decide(body: Decide):
    with _lock:
        if body.group == 'event':
            E = _state['event']
            if not (E and E.get('decision')) or body.option not in {o['id'] for o in E['decision']['options']}:
                raise HTTPException(409, '고를 수 있는 답이 아님')
            E['choice'] = body.option
            _state['phase'] = 'done'
            return view()
        d = next((d for d in (_state['talk'] or {}).get('decisions', []) if d['group'] == body.group), None)
        if not d or body.option not in {o['id'] for o in d['options']}:
            raise HTTPException(409, '고를 수 있는 답이 아님')
        _state['choices'][body.group] = body.option
        out = view()
        if not out['pending']:
            _state['phase'] = out['phase'] = 'done'
        return out


@router.post('/reset')
def reset():
    with _lock:
        _state.update(phase='issue', talk=None, choices={}, event=None, attempts=[], cur=None, issue=None)
        return view()
