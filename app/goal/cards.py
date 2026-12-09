"""팀원 각자의 위임카드: 자기 에이전트가 새 일을 두고 어디까지 대신 약속해도 되는가.

카드는 코드가 지킨다 (planner.candidates / _enumerate / check_option). 에이전트는 카드를 보고 말만 한다.
처음 값은 시나리오의 cards: 에 있다 (seed/goal_rank/scenario.yaml). 서버 메모리에 한 벌 둔다.
"""
from copy import deepcopy

FIELDS = dict(
    take_new=bool,          # 새로 들어온 일을 맡을 수 있다
    use_wait=bool,          # 내 업무가 사람 없이 도는 시간(대기 칸)에 새 일을 넣어도 된다
    defer_optional=bool,    # 내 선택 업무를 미루고 그 칸을 내줘도 된다
    max_slots=int,          # 새 일에 쓸 수 있는 반나절 칸 수 (0~4)
    blocked=list,           # 새 일에 쓰면 안 되는 내 칸 (slot id)
    note=str,               # 내 에이전트에게 남기는 말
)
BASE = dict(take_new=True, use_wait=True, defer_optional=True, max_slots=3, blocked=[], note='')


def defaults(sc):
    out = {}
    for p in sc['people']:
        c = dict(deepcopy(BASE), **deepcopy((sc.get('card_defaults') or {}).get(p, {})))
        out[p] = clean(sc, c)
    return out


def clean(sc, c, base=None):
    """받은 값을 카드 모양에 맞춘다. 모르는 칸·키는 버린다."""
    out = dict(deepcopy(base or BASE))
    for k, ty in FIELDS.items():
        if k not in c or c[k] is None:
            continue
        v = c[k]
        if ty is bool:
            out[k] = bool(v)
        elif ty is int:
            try:
                out[k] = max(0, min(4, int(v)))
            except (TypeError, ValueError):
                pass
        elif ty is list:
            out[k] = [s for s in dict.fromkeys(v if isinstance(v, list) else []) if s in sc['slots']]
        elif ty is str:
            out[k] = str(v).strip()[:200]
    return out


OPEN = dict(take_new=True, use_wait=True, defer_optional=True, max_slots=99, blocked=[], note='')    # 카드가 없는 흐름(기존 /goal): 제한 없음


def of(sc, p):
    if 'cards' not in sc:
        return OPEN
    return sc['cards'].get(p) or BASE


def summary(sc, p):
    """에이전트와 화면에 보여 줄 한 줄 요약."""
    c, L = of(sc, p), sc['slot_labels']
    K = (lambda ko, en: en) if sc.get('lang') == 'en' else (lambda ko, en: ko)
    if not c['take_new']:
        bits = [K('새 일은 맡지 않음', 'takes no new work')]
    else:
        bits = [K(f"새 일에 반나절 {c['max_slots']}칸까지", f"up to {c['max_slots']} half-days of new work"),
                K('자동 진행 시간 사용 가능', 'unattended time OK') if c['use_wait'] else K('자동 진행 시간은 비워 둠', 'keeps unattended time free'),
                K('선택 업무 미뤄도 됨', 'optional work may slip') if c['defer_optional'] else K('선택 업무는 지킴', 'keeps optional work')]
        if c['blocked']:
            bits.append(K(f"{', '.join(L[s] for s in c['blocked'])} 안 됨", f"not {', '.join(L[s] for s in c['blocked'])}"))
    return ' · '.join(bits)
