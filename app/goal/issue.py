"""PM이 자유롭게 쓴 이슈를 목표 변경 흐름의 이슈(새로 필수가 된 일)로 옮긴다.

모델은 말을 구조로 옮기기만 한다: 일 이름, 할 일(칸 수, 할 수 있는 사람), 순서, 이어진 업무, 범위 줄이기.
코드가 그 구조를 보드에 맞춰 검사하고 고친다 (없는 사람·업무는 버리고, 칸 수는 1~3으로 자른다).
모델이 없거나 답이 틀리면 낱말로 만든 기본 해석을 쓴다 (by='code').
고정 시나리오의 이슈(퍼블리셔 랭킹 요청)는 그대로 예시 하나로 남는다.
"""
import re

MAX_TODOS, MAX_SLOTS, MAX_TOTAL = 3, 3, 6

SYS = """너는 Plan Bee의 이슈 정리 도우미다. PM이 게임 팀 채널에 쓴 이슈를 "이번 마감 빌드에 새로 넣어야 하는 일" 하나로 정리한다.
facts.people 은 팀원(id, 이름, 역할), facts.tasks 는 지금 보드의 업무(id, 이름, 담당, 필수/선택, 메모), facts.slots 는 반나절 칸 이름, facts.deadline 은 마감 칸이다.
- name: 새 일의 짧은 이름 (2~12자, 명사). summary: 무엇이 왜 바뀌었는지 한 문장.
- todos: 그 일을 만드는 할 일 1~2개(많아야 3개). 각 할 일은 name, slots(반나절 칸 수, 1~3), can_do(할 수 있는 사람 id, 역할에 맞게 1~3명).
  보드에 칸이 많지 않다. 할 일 칸 수 합은 2~3칸 정도로 잡는다. 역할상 둘 이상이 할 수 있으면 can_do 에 모두 넣는다 (예: 화면은 UI 담당과 서버 담당 모두 가능할 수 있다).
  할 일 이름은 facts.tasks 의 업무 이름과 겹치지 않게 새 일에 맞춰 짓는다 (예: "보상 서버", "팝업 화면").
  QA·테스트·빌드에 넣기 같은 확인 작업은 todos 에 넣지 않는다. 그것은 links 로 쓴다 (예: QA 담당의 통합 테스트, 게임플레이 담당의 데모 빌드).
- ordered: 두 번째 할 일의 마지막 칸이 첫 할 일이 끝난 뒤여야 하면 true (예: 서버 → 화면 연결).
- links: 새 일을 직접 하지 않지만 자기 업무가 새 일과 이어지는 사람. who(사람 id), task(그 사람이 담당인 facts.tasks 의 id), relation(어떤 조건인지 한 문장). 0~2개.
- reduce: 칸이 모자랄 때 범위를 줄이는 방법. 칸이 2 이상인 할 일이 있으면 되도록 하나 쓴다. todo(줄일 할 일의 순서 번호, 0부터), slots(줄인 뒤 칸 수, 원래보다 작게), drops(빠지는 기능 1~3개), demo_effect(빌드에 어떻게 보이는지 한 문장). 줄일 수 없으면 null.
- 기존 업무의 일이 늘어난 경우(예: "LV-1이 이틀 더 걸려요", "컷신 작업량이 늘었어요")도 새로 넣어야 하는 일이다. 늘어난 만큼을 todos 로 쓰고 (반나절 = 약 4시간), can_do 에는 그 업무 담당자를 넣는다. name 은 "<업무 이름> 추가분".
- understood: 이슈가 "새로 해야 할 일(기능 추가, 필수로 바뀐 항목, 새 요청, 기존 업무의 늘어난 일)"로 읽히면 true.
  누가 빠짐·아픔·휴가, 단순 질문처럼 해야 할 일이 늘지 않은 것은 false 다. 그때 todos 는 빈 배열로 두고, question 에 "이 페이지는 새로 들어온 일을 배치해요. 무엇을 새로 해야 하나요?"처럼 PM에게 되물을 한 문장을 쓴다.
facts.tasks 에 없는 업무 id, facts.people 에 없는 사람 id 는 쓰지 않는다. 주어지지 않은 사실은 지어내지 않는다. {lang_rule}
JSON 객체 하나만 출력한다. 출력 형식: {{"name": "", "summary": "", "todos": [{{"name": "", "slots": 1, "can_do": []}}], "ordered": false, "links": [{{"who": "", "task": "", "relation": ""}}], "reduce": null, "understood": true, "question": null}}"""

# 역할 낱말 → 사람 (모델이 없을 때와 can_do 가 비었을 때)
ROLE_WORDS = dict(
    sam=('서버', '백엔드', 'api', 'db', '데이터베이스', '저장', '로그인', '계정', '결제', '랭킹', '배포', 'server', 'backend', 'login', 'account', 'payment', 'leaderboard'),
    ben=('ui', '화면', '메뉴', '레벨', '스테이지', '버튼', '팝업', 'hud', '튜토리얼', 'screen', 'menu', 'level', 'stage', 'popup', 'tutorial'),
    mia=('아트', '그림', '이펙트', '컷신', '애니', '캐릭터', '스킨', '아이콘', '일러스트', 'art', 'fx', 'effect', 'cutscene', 'animation', 'skin', 'icon'),
    leo=('게임플레이', '보스', '전투', '조작', '무기', '스킬', '밸런스', 'gameplay', 'boss', 'combat', 'weapon', 'skill', 'balance', 'controls'),
    zoe=('qa', '테스트', '버그', '검수', '확인', 'test', 'bug', 'check'),
)
TODO_NAME = dict(sam=('서버', 'server'), ben=('화면', 'screen'), mia=('아트', 'art'), leo=('게임플레이', 'gameplay'), zoe=('확인', 'check'))


def K(sc, ko, en):
    return en if sc.get('lang') == 'en' else ko


def _who_by_words(text, people):
    t = text.lower()
    return [p for p in people if p in ROLE_WORDS and any(w in t for w in ROLE_WORDS[p])]


def _short_name(sc, text):
    """목적어(…을/를) 앞의 낱말 2~3개. 없으면 첫 문장의 앞부분."""
    first = re.split(r'[.!?\n]', text.strip(), maxsplit=1)[0]
    m = re.search(r'((?:\S+\s+){0,2}\S+?)(?:을|를)(?:\s|$)', first)
    if m:
        words = [w for w in m.group(1).split() if not re.search(r'(?:가|이|은|는|에서|에게|께서|요청으로)$', w)]
        if words:
            return ' '.join(words)[:16]
    if sc.get('lang') == 'en':
        m = re.search(r'\b(?:add|ship|include|need|build)\s+(?:a|an|the)?\s*([\w\- ]{3,24}?)(?:\s+(?:to|in|into|for|by)\b|[.,]|$)', first, re.I)
        if m:
            return m.group(1).strip()
    words = first.split()
    while len(words) > 1 and re.search(r'(?:요|다|죠|해|줘)$', words[-1]):          # 끝의 서술어는 뺀다
        words.pop()
    if words:
        words[-1] = re.sub(r'(?<=[가-힣])(?:이|가|은|는|을|를|도)$', '', words[-1])
    return ' '.join(words)[:16].rstrip() or K(sc, '새 요청', 'New request')


def mock(sc, text, check_new=True):
    """모델 없이: 역할 낱말로 할 일과 사람을 정한다. 이름은 문장 앞부분을 쓴다."""
    P = sc['people']
    if check_new and any(w in text.lower() for w in NOT_NEW):
        return not_new(sc)
    who = [p for p in _who_by_words(text, P) if p != 'zoe'] or ['sam', 'ben']
    name = _short_name(sc, text)
    if len(who) == 1:
        todos = [dict(name=K(sc, f"{name} 작업", f"{name} work"), slots=2, can_do=who)]
    else:
        todos = [dict(name=K(sc, f"{name} {TODO_NAME[p][0]}", f"{name} {TODO_NAME[p][1]}"), slots=1, can_do=[p]) for p in who[:2]]
    links = []
    if not any('leo' in t['can_do'] for t in todos):
        links.append(dict(who='leo', task='build', relation=K(sc, f"{name}이(가) 정오 작업 마감 전에 끝나야 데모 빌드에 들어간다", f"{name} must be done before the noon freeze to make the demo build")))
    if not any('zoe' in t['can_do'] for t in todos):
        links.append(dict(who='zoe', task='integ', relation=K(sc, f"통합 테스트에서 {name}도 확인해야 한다", f"The integration test has to cover {name} too")))
    return dict(name=name, summary=text.strip()[:120], todos=todos, ordered=len(todos) > 1, links=links, reduce=None, understood=True, question=None)


def _int(x, lo, hi, default):
    try:
        return max(lo, min(hi, int(x)))
    except (TypeError, ValueError):
        return default


NOT_NEW = ('못 나와', '못 와', '못 해', '아파', '아프', '휴가', '병원', '빠져', '빠지', '늦어', '늦게', '밀려', '밀렸', '지연', '부재',
           "can't come", 'cannot come', 'sick', 'off on', 'out on', 'vacation', 'late', 'delayed', 'slipped', 'absent')


NEW_WORDS = ('추가', '넣', '새로', '새 ', '기능', '만들', '필수', '요청', '바뀌', '바꿔', '필요', '해야', '구현', '개발', '붙여', 'need', 'implement', 'add', 'new', 'feature', 'build', 'must', 'include', 'request')


def not_new(sc, question=None):
    return dict(understood=False, todos=[], question=question or K(sc, '이 페이지는 새로 들어온 일을 팀에 배치해요. 무엇을 새로 해야 하나요? (부재·지연은 메인 화면에서 보고해 주세요)',
                                                                       'This page places new work on the team. What new work came in? (Report absences or delays on the main screen.)'))


def clean(sc, text, raw):
    """모델 답을 보드에 맞게 고친다. 쓸 수 없으면 None. 새 일이 아니라고 읽었으면 understood=False."""
    if not isinstance(raw, dict):
        return None
    if raw.get('understood') is False:
        return not_new(sc, raw.get('question') if isinstance(raw.get('question'), str) and raw['question'].strip() else None)
    P, T = sc['people'], sc['tasks']
    s = lambda x, n: (x.strip()[:n] if isinstance(x, str) else '')
    name = s(raw.get('name'), 20)
    if not name:
        return None
    todos = []
    for t in (raw.get('todos') or [])[:MAX_TODOS]:
        if not isinstance(t, dict) or not s(t.get('name'), 30):
            continue
        can = [p for p in dict.fromkeys(t.get('can_do') or []) if p in P]
        can = can or _who_by_words(t['name'] + ' ' + text, P) or ['sam', 'ben']
        todos.append(dict(name=s(t['name'], 30), slots=_int(t.get('slots'), 1, MAX_SLOTS, 1), can_do=can[:3]))
    if not todos:
        return None
    while sum(t['slots'] for t in todos) > MAX_TOTAL:                  # 칸이 너무 많으면 큰 것부터 줄인다
        max(todos, key=lambda t: t['slots'])['slots'] -= 1
    taken = {v['name'] for v in T.values()}
    for t in todos:                                                    # 기존 업무 이름과 겹치면 새 일 이름을 앞에 붙인다
        if t['name'] in taken:
            t['name'] = f"{name} {t['name']}"[:30]
    names = [t['name'] for t in todos]
    if len(set(names)) != len(names):
        for i, t in enumerate(todos):
            t['name'] = f"{t['name']} {i + 1}"
    doers = {p for t in todos for p in t['can_do']}
    links = []
    for l in (raw.get('links') or [])[:3]:
        if isinstance(l, dict) and l.get('task') in T and T[l['task']]['owner'] == l.get('who') and l['who'] not in doers \
                and l['who'] not in {x['who'] for x in links} and s(l.get('relation'), 120):
            links.append(dict(who=l['who'], task=l['task'], relation=s(l['relation'], 120)))
    red = raw.get('reduce')
    reduce = None
    if isinstance(red, dict):
        i = _int(red.get('todo'), 0, len(todos) - 1, -1)
        n = _int(red.get('slots'), 1, MAX_SLOTS, 0)
        drops = [s(d, 30) for d in (red.get('drops') or []) if s(d, 30)][:3]
        if i >= 0 and 1 <= n < todos[i]['slots'] and drops:
            reduce = dict(todo=i, slots=n, drops=drops, demo_effect=s(red.get('demo_effect'), 120) or K(sc, f"{name}은(는) 줄인 범위로 들어가요", f"{name} ships with a reduced scope"))
    return dict(name=name, summary=s(raw.get('summary'), 160) or text.strip()[:160], todos=todos, ordered=bool(raw.get('ordered')) and len(todos) > 1,
                links=links, reduce=reduce, understood=raw.get('understood') is not False, question=s(raw.get('question'), 160) or None)


GROW = ('늘어', '늘었', '늘려', '늘리', '더 걸', '더 필요', '더 들', '추가로', '길어', '연장', '커졌', '많아',
        'longer', 'more time', 'grew', 'extra', 'extended', 'bigger', 'takes more')
HOURS_PER_SLOT = 4


def _task_in(sc, text):
    """문장에 나온 기존 업무 (코드 LV-1 또는 업무 이름)."""
    low = text.lower().replace(' ', '')
    for tid, t in sc['tasks'].items():
        if t.get('code') and t['code'].lower().replace('-', '') in low.replace('-', ''):
            return tid
    for tid, t in sorted(sc['tasks'].items(), key=lambda x: -len(x[1]['name'])):
        if t['name'].replace(' ', '').lower() in low:
            return tid
    return None


def grown(sc, text):
    """기존 업무가 늘어났다는 보고면, 늘어난 만큼을 새로 넣을 일로 만든다 (모델 없이, 숫자는 코드가 센다)."""
    t = text.lower()
    tid = _task_in(sc, text)
    if not tid or not any(w in t for w in GROW):
        return None
    T = sc['tasks'][tid]
    now = sum(1 for lane in sc['lanes'].values() for x, st in lane if x == tid and st == 'work')   # 사람이 붙는 칸 (반나절)
    h = re.search(r'(\d+(?:\.\d+)?)\s*(시간|hours?|h\b)', t)
    d = re.search(r'(\d+(?:\.\d+)?)\s*(일|days?)', t) or re.search(r'(하루|이틀|사흘)', t)
    half = re.search(r'반나절|half', t)
    total = '으로' in t or ' to ' in t
    if h:
        need = -(-float(h.group(1)) // HOURS_PER_SLOT)
    elif d:
        need = {'하루': 2, '이틀': 4, '사흘': 6}.get(d.group(1)) or float(d.group(1)) * 2
    elif half:
        need = 1
    else:
        need = 1
    need = int(need)
    if total and need > now:
        extra, how = need - now, K(sc, f"지금 반나절 {now}칸 → {need}칸이 돼서 {need - now}칸이 더 필요해요", f"now {now} half-days → {need}, so {need - now} more")
    elif total:
        extra, how = need, K(sc, f"지금도 반나절 {now}칸(약 {now * HOURS_PER_SLOT}시간)이라, 말한 만큼(반나절 {need}칸)이 더 필요한 것으로 봤어요", f"it is already {now} half-days, so I read it as {need} more")
    else:
        extra, how = need, K(sc, f"반나절 {need}칸이 더 필요해요", f"{need} more half-days")
    extra = max(1, min(extra, MAX_TOTAL))
    owner = T['owner']
    peers = [p for p, v in sc['people'].items() if p != owner and v['role'] == sc['people'][owner]['role']]
    name = K(sc, f"{T['name']} 추가분", f"{T['name']} extra")
    todos, left, k = [], extra, 1
    while left > 0:
        n = min(MAX_SLOTS, left)
        todos.append(dict(name=K(sc, f"{T['name']} 추가 작업" + (f" {k}" if extra > MAX_SLOTS else ''), f"{T['name']} extra work" + (f" {k}" if extra > MAX_SLOTS else '')), slots=n, can_do=[owner] + peers))
        left -= n; k += 1
    # 이 업무를 이어받는 다른 사람의 업무 (할 일 이름에 이 업무 이름의 첫 낱말이 나오면)
    words = T['name'].split()
    keys = [w for w in words if len(w) >= 3] or words[-1:]          # '스테이지3' / '보스 컷신' → '컷신'
    links = []
    for oid, o in sc['tasks'].items():
        if oid != tid and o['owner'] != owner and o['owner'] not in {l['who'] for l in links} and any(k in d.replace(' ', '') for k in keys for d in o['todos']):
            links.append(dict(who=o['owner'], task=oid, relation=K(sc, f"{T['name']}이(가) 늦게 끝나면 {o['name']}도 밀린다", f"If {T['name']} finishes late, {o['name']} slips too")))
    return dict(name=name, summary=K(sc, f"{T.get('code', '')} {T['name']}의 일이 늘었어요. {how}.", f"{T.get('code', '')} {T['name']} grew: {how}."),
                todos=todos, ordered=False, links=links[:2], reduce=None, understood=True, question=None, grown_task=tid)


def interpret(sc, text, asker, force=False):
    """returns spec (dict, by='model'|'code'). force: PM이 '새 일로 넣기'를 눌렀으면 되묻지 않는다."""
    facts = dict(text=text, lang=sc.get('lang', 'ko'),
                 people=[dict(id=p, name=v['name'], role=v['role']) for p, v in sc['people'].items()],
                 tasks=[dict(id=k, name=v['name'], owner=v['owner'], kind=v['kind'], note=v['note']) for k, v in sc['tasks'].items()],
                 slots=[sc['slot_labels'][x] for x in sc['slots']], deadline=sc['slot_labels'][sc['deadline']])
    system = SYS.format(lang_rule='name, summary, relation, drops, demo_effect, question 은 영어로 쓴다.' if sc.get('lang') == 'en' else '모든 문장은 한국어로 쓴다. relation 과 demo_effect 는 "~한다" 꼴로 쓴다.')
    t = text.lower()
    g = grown(sc, text)
    if g:                                                         # 기존 업무가 늘어남: 숫자가 중요해서 코드가 센다
        return dict(clean(sc, text, g), text=text, by='code', grown_task=g['grown_task'])
    if not force and any(w in t for w in NOT_NEW) and not any(w in t for w in NEW_WORDS):     # 부재·지연 보고는 이 페이지의 일이 아니다 (모델이 자주 새 일로 잘못 읽는다)
        return dict(not_new(sc), text=text, by='code')
    raw = None
    try:
        raw = asker.ask(system, facts, 'issue')
    except Exception as e:                                       # noqa: BLE001 — 낱말 해석으로 넘어간다
        print(f'[goal] issue: 모델 호출 실패 ({type(e).__name__}: {e})')
    spec = clean(sc, text, raw)
    if spec and force and spec.get('understood') is False:
        spec = None                                              # 모델이 새 일이 아니라고 해도 PM이 넣으라 했으면 낱말로 만든다
    if spec:
        return dict(spec, text=text, by='model')
    if raw:
        print(f'[goal] issue: 모델 답을 쓰지 못해 낱말로 해석해요 ({str(raw)[:120]})')
    m = mock(sc, text, check_new=not force)
    return dict(m if m.get('understood') is False else clean(sc, text, m), text=text, by='code')


def apply(sc, spec):
    """시나리오의 이슈·이어진 업무·요청을 PM이 쓴 이슈로 바꾼다 (보드와 사건은 그대로)."""
    todos = [dict(id=f'i{k}', code=f'NEW-{k}', name=t['name'], slots=t['slots'], can_do=list(t['can_do'])) for k, t in enumerate(spec['todos'], 1)]
    if spec.get('ordered') and len(todos) > 1:
        todos[-1]['finishes_after'] = todos[-2]['id']
    task = dict(id='issue', code='NEW', name=spec['name'], owner=todos[0]['can_do'][0], result='doc', todos=todos)
    r = spec.get('reduce')
    if r:
        task['reduce'] = dict(todo=todos[r['todo']]['id'], slots=r['slots'], drops=list(r['drops']), demo_effect=r['demo_effect'])
    sc = dict(sc)
    sc['issue'] = dict(text=spec['text'], task=task)
    sc['links'] = {l['who']: dict(task=l['task'], relation=l['relation']) for l in spec.get('links', [])}
    req = sc.get('request') or {}
    sc['request'] = dict(from_pm=True, issue=(req.get('issue') or 142) + 1, subject=spec['name'], sender='PM', text=spec['text'], files=[])
    sc['files'] = {k: v for k, v in sc.get('files', {}).items() if k != 'issue'}
    return sc
