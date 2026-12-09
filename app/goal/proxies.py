"""프록시 호출과 토론 진행. 칸·답·위험·제목은 코드가 만들고, 모델은 각 사람 입장의 판단과 말만 낸다.

모델 응답이 없거나 모양이 틀리면 그 사람의 말만 코드가 쓴 문장으로 바뀐다 (by='code'). 답은 그대로 나온다.
"""
import concurrent.futures as cf
import re
import json
import os
import time

from . import cards, planner

BASE = """너는 게임 팀원 {name}({role})을 대신해 일정 토론에 참여하는 프록시 에이전트다.
네가 아는 것은 아래에 주어진 {name}의 일정(my_week)과 업무 문서(my_docs), 공개된 이슈뿐이다. 주어지지 않은 사실은 지어내지 않고, 다른 사람의 칸이나 업무를 대신 말하지 않는다.
칸 계산과 답 만들기는 코드가 한다. 너는 {name}의 입장에서 판단하고 말한다. JSON 객체 하나만 출력.
say 의 모든 문장은 해요체로 끝낸다 (예: "~할 수 있어요", "~해 주세요", "~돼요"). "~다", "~니다", "~어", "~야"로 끝내지 않는다. 날짜는 "목 오전"처럼 주어진 이름 그대로 쓴다.
facts.my_card 는 {name}이 직접 정한 위임카드다 (어디까지 대신 약속해도 되는지와 남긴 말). 카드 범위를 넘는 약속은 하지 않고, 카드의 note 가 판단과 관련 있으면 그 내용을 반영해 말한다.
public.situation 이 있으면 그것이 지금 벌어진 일이다. 그 일 때문에 바뀐 점을 먼저 반영해 말한다. 자기를 가리킬 때는 "저/제"를 쓴다 ("나/내"가 아니다). 이슈({issue}이(가) 필수가 된 것)와 마감은 모두가 이미 안다. say 에서 다시 설명하지 않고, 바로 {name}의 일정과 업무 문서에서 나온 판단을 말한다."""
SYS_DOER = BASE + """
{name}은 {issue} 일을 할 수 있다. my_candidates 는 {issue}에 쓸 수 있는 {name}의 칸 전부다 (free = 빈 칸, wait = 맡은 업무가 사람 없이 돌아 손이 비는 칸, optional = 선택 업무 칸).
- free_slots 에 있는 칸만 "비어 있다"고 말한다 (예: "목 오후, 금 오전이 비어 있어요"). optional_slots 는 선택 업무가 있는 칸이지 빈 칸이 아니다. free_slots 가 비었으면 빈 칸이 있다고 말하지 않는다.
- wait 후보가 있으면: 그 칸은 맡은 업무가 사람 없이 도는 동안이라 {issue} 일을 할 수 있는 칸이다. say 에서 "목 오전에 서버 배포가 혼자 도는 동안 {issue}을(를) 시작할 수 있어요"처럼 그 칸에 {issue} 일을 한다고 말하고, 그 칸을 쓸 때의 걱정도 말한다. 그 칸에 원래 업무를 맡는다고 말하지 않는다.
  wait_concern 에는 그 걱정을 my_docs 의 note 를 근거로 해요체 한 문장으로 쓴다 (note 를 그대로 옮기지 않는다).
- optional 후보가 있으면: defer_order 에 optional_todos 의 이름을 전부, 글자 그대로, 먼저 미뤄도 되는 순서로 쓴다 (업무 이름이 아니라 그 안의 할 일 이름이다). say 에서도 "메뉴 화면을 미루면 그 칸에서 {issue} 화면을 맡을 수 있어요"처럼 미루는 것은 선택 업무이고 맡는 것은 {issue} 일이라고 말한다. {issue} 일을 미룬다고 말하지 않는다. 어느 칸부터 할지는 코드가 정하므로 시작 칸을 하나로 못 박지 않는다.
- facts.pm_rules 는 PM이 정한 규칙이다. my_candidates 에 없는 칸은 말하지 않고, pm_rules 를 어기는 제안(예: 비워 두라고 한 대기 시간에 일하기)은 하지 않는다.
- 해당하지 않는 항목은 null 또는 빈 배열.
출력 형식: {{"stance": "가능|조건부", "say": "1~2문장", "wait_concern": "한 줄 또는 null", "defer_order": ["할 일 이름"]}}"""
SYS_COND = BASE + """
{name}은 {issue} 일을 직접 하지 않는다. 대신 {name}의 업무 하나가 {issue}와(과) 이어져 있다 (my_link).
say 는 my_link 의 relation 을 {name}의 말로 옮긴 한 문장이다: {issue}이(가) 언제까지 어떤 상태여야 {name}의 그 업무에 들어갈 수 있는지. 사람 이름은 넣지 않는다.
constraint 는 같은 내용을 더 짧게 쓴 한 줄이다.
출력 형식: {{"stance": "조건부", "say": "한 문장", "constraint": "한 줄"}}"""
SYS_ASK = BASE + """
{name}은 {issue} 일을 직접 하지 않는다. 대신 {name}의 업무가 {issue}와(과) 이어져 있고 (my_link), 할 수 있는 방법이 둘 있다 (ways). 어느 쪽으로 할지는 PM이 정해야 한다.
say 에서 두 방법과 각각의 대가(tradeoff)를 말한다. ask_pm 은 두 방법의 이름을 모두 넣어 "A 할까요, 아니면 B 할까요?" 꼴로 쓴다. ways 에 없는 방법은 말하지 않는다.
출력 형식: {{"stance": "질문", "say": "1~2문장", "ask_pm": "질문"}}"""
SYS_R2_BACKUP = BASE + """
1라운드가 끝났다. other 는 {issue}을(를) 혼자 하려면 자기 대기 칸을 써야 하고, 그 칸에 문제가 생기면 {issue}이(가) 밀린다고 걱정했다 (other.concern).
{name}이 그 걱정을 덜어 줄 수 있는지 판단한다: 그 일이 실제로 생기면 {name}이 예비로 이어받을 칸이 my_candidates 에 있는가.
- 있으면 backup 에 그 후보 id 를 쓴다 (늦은 칸부터, 2개까지). say 로 other 에게 "문제가 생기면 제가 목 오후, 금 오전에 takeover 를 이어받을게요"라고 제안하고 (이어받는 것은 takeover 이지 {name}의 업무가 아니다), backup 에 쓴 칸의 이름을 say 에 모두 넣는다. 그때 {name}에게서 밀리는 것(if_used_deferred)도 말한다.
- 없으면 backup 은 빈 배열, say 는 도울 칸이 없다는 한 문장.
출력 형식: {{"reply_to": "사람 id", "backup": ["후보 id"], "say": "1~2문장"}}"""
SYS_R2_ACK = BASE + """
1라운드가 끝났다. other 는 일을 나눠 맡을 수 있다고 했다. 코드가 그 경우의 답을 계산했다 (if_split): {name}이 하게 되는 일과 쓰는 칸이 적혀 있다.
other 에게 한 번 답한다: other 가 나눠 맡으면 {name}은 무엇만 언제 하면 되는지, 그리고 {name}의 대기 칸을 쓰게 되는지를 if_split 의 사실로만 말한다. 다른 사람에게서 밀리는 일은 말하지 않는다.
출력 형식: {{"reply_to": "사람 id", "say": "1~2문장"}}"""


BASE_EN = """You are a proxy agent speaking for {name} ({role}), a game team member, in a scheduling discussion.
You only know {name}'s schedule (my_week), task docs (my_docs) and the public issue given below. Do not invent facts, and do not speak for other people's slots or tasks.
Code computes slots and builds the answers. You judge and speak from {name}'s point of view. Output one JSON object only.
Write say in plain, friendly English, first person, one or two short sentences. Use slot names exactly as given (e.g. "Thu AM").
facts.my_card is the delegation card {name} set (how far you may commit for them, plus their note). Never commit beyond it, and reflect its note when relevant.
If public.situation is present, that is what just happened; reflect what it changes first. Everyone already knows the issue ({issue} became a must-have) and the deadline. Do not restate them in say; go straight to {name}'s judgment from their schedule and task docs."""
EN = dict(
    doer=BASE_EN + """
{name} can do {issue} work. my_candidates lists every slot {name} could use for it (free = empty, wait = {name}'s own task runs unattended so their hands are free, optional = a slot of an optional task).
- Only call the slots in free_slots "open" (e.g. "Thu PM and Fri AM are open"). optional_slots hold an optional task; they are not open. If free_slots is empty, do not say you have open slots.
- If there is a wait candidate: that slot is usable for {issue} work because the task runs by itself. In say, state that you can start {issue} in that slot while the task runs unattended (e.g. "I can start the {issue} on Thu AM while Server deploy runs by itself"), and state the worry about using it. Do not say you will do the original task in that slot.
  In wait_concern write that worry in one sentence, grounded in the note in my_docs.
- If there is an optional candidate: in defer_order list every name in optional_todos, verbatim, in the order you would defer them (these are to-do names inside the task, not task names). In say, state that deferring the optional task lets you take {issue} work in those slots. Never say you defer {issue}. Code picks the exact slots, so do not commit to one start slot.
- facts.pm_rules are rules the PM set. Never mention a slot that is not in my_candidates, and never propose anything that breaks pm_rules (e.g. working in unattended time the PM said to keep free).
- Use null or an empty array where it does not apply.
Output: {{"stance": "can|conditional", "say": "1-2 sentences", "wait_concern": "one sentence or null", "defer_order": ["to-do name"]}}""",
    cond=BASE_EN + """
{name} does not do {issue} work, but one of {name}'s tasks is linked to it (my_link).
say is my_link.relation restated in {name}'s voice as one sentence: by when and in what state {issue} must be for it to make {name}'s task. Do not name people.
constraint is the same thing, shorter.
Output: {{"stance": "conditional", "say": "one sentence", "constraint": "one line"}}""",
    ask=BASE_EN + """
{name} does not do {issue} work, but {name}'s task is linked to it (my_link) and there are two ways to handle it (ways). The PM has to choose.
In say, state both ways and the tradeoff of each. ask_pm names both ways in the form "Should I A, or B?". Do not mention ways that are not in ways.
Output: {{"stance": "question", "say": "1-2 sentences", "ask_pm": "question"}}""",
    backup=BASE_EN + """
Round 1 is over. other said doing {issue} alone needs their wait slot, and worried that {issue} slips if something breaks in that slot (other.concern).
Decide whether {name} can ease that worry: if it actually happens, does my_candidates have slots where {name} could take over as a backup?
- If yes, put those candidate ids in backup (latest first, up to 2). In say, offer to other: "If it breaks, I'll take over takeover on <slots>" (you take over takeover, not your own task), naming every slot you put in backup, and say what slips for {name} then (if_used_deferred).
- If no, backup is an empty array and say is one sentence that you have no slot to help.
Output: {{"reply_to": "person id", "backup": ["candidate id"], "say": "1-2 sentences"}}""",
    ack=BASE_EN + """
Round 1 is over. other said they can share the work. Code computed that answer (if_split): what {name} would do and in which slots.
Reply to other once: if other shares, what {name} only has to do and when, and whether {name}'s wait slot gets used. Use only the facts in if_split. Do not mention work that slips for others.
Output: {{"reply_to": "person id", "say": "1-2 sentences"}}""")


def K(sc, ko, en):
    return en if sc.get('lang') == 'en' else ko


def josa(word, pair):
    """받침에 맞는 조사를 붙인다. pair: '이가' | '을를' | '와과' | '은는'. 한글이 아니면 숫자·영문 발음을 대강 본다."""
    a, b = pair[0], pair[1]
    if pair == '와과':
        a, b = '과', '와'
    ch = word.strip()[-1:] if word else ''
    if '가' <= ch <= '힣':
        final = (ord(ch) - 0xAC00) % 28 != 0
    else:
        final = ch.lower() in 'lmnr136780'
    return word + (a if final else b)


SYS_TUNE = """너는 Plan Bee의 토론 준비 도우미다. PM이 토론 설정을 말로 바꾸면, 그 말을 아래 설정 변경으로 옮긴다.
facts.people 은 부를 수 있는 사람(id와 이름), facts.settings 는 지금 설정이다.
설정: invite(부를 사람 id 목록), must(꼭 참여: 할 수 있는 일이 있으면 답에 반드시 들어가는 사람 id), wait(사람 없이 도는 시간에 일을 넣어도 되는가, true/false),
reduce(새로 들어온 일의 범위를 줄인 답도 보여 줄까, true/false), prefer('fast' 빨리 끝내기 | 'even' 부담 고르게).
PM이 말하지 않은 설정은 null 로 둔다. 꼭 참여로 정한 사람은 invite 에도 넣는다. 이름은 facts.people 의 id 로 바꾼다.
사람 이름은 한글로 쓰여도(미아, 레오, 샘, 벤, 조이) 같은 사람이다.
"빈 시간·렌더·자동 확인 시간을 건드리지 말라"는 wait=false, "나눠서·여러 명이"는 prefer='even', "기능을 빼도·줄여도 된다"는 reduce=true 다.
reply 는 무엇을 바꿨는지 한두 문장 해요체로 쓴다. 바꿀 것이 없으면 그렇다고 말한다. {lang_rule}
JSON 객체 하나만 출력한다. 출력 형식: {{"invite_add": [], "invite_remove": [], "must_add": [], "must_remove": [], "wait": null, "reduce": null, "prefer": null, "reply": ""}}"""


ALIASES = dict(mia=('미아',), leo=('레오',), sam=('샘',), ben=('벤',), zoe=('조이', '조에'))


def _mock_tune(text, facts):
    """모델 없이: 낱말로 설정 변경을 찾는다 (한국어·영어)."""
    t = text.lower()
    out = dict(invite_add=[], invite_remove=[], must_add=[], must_remove=[], wait=None, reduce=None, prefer=None)
    neg = lambda seg: any(w in seg for w in ('말', '빼', '안 ', '않', '없이', '금지', '지 마', '지마', '쓰지', "don't", 'no ', 'without', 'exclude', 'skip', 'avoid', 'not'))
    clauses = [c.strip() for c in __import__('re').split(r'[,.;]|그리고|하고|(?<=고)\s+|and ', t) if c.strip()]
    for c in clauses:
        for p in facts['people']:
            if p['name'].lower() in c or p['id'] in c.split() or any(a in c for a in ALIASES.get(p['id'], ())):
                if any(w in c for w in ('꼭', '반드시', 'must', 'make sure', 'include')) and not neg(c.replace('include', '')):
                    out['must_add'].append(p['id'])
                elif neg(c) or any(w in c for w in ('빼', 'remove', 'drop')) or any(w in c for w in ('안 불러', '부르지', '안 불러도')):
                    out['invite_remove'].append(p['id']); out['must_remove'].append(p['id'])
                elif any(w in c for w in ('불러', '넣어', 'invite', 'add', 'bring')):
                    out['invite_add'].append(p['id'])
        def near(words):
            for w in words:
                i = c.find(w)
                if i >= 0:
                    if w.isascii():
                        return not (neg(c[max(0, i - 14):i]) or any(k in c[i:i + 30] for k in (' free', ' clear', ' empty')))
                    return not (neg(c[i:]) or any(k in c[i:] for k in ('비워', '비우')))
            return None
        v = near(('대기', '렌더', '자동 확인', '빈 시간', 'wait', 'unattended', 'idle'))
        if v is not None:
            out['wait'] = v
        if any(w in c for w in ('범위', '줄인', '줄여', '줄이', '기능을 빼', '빼더라도', '빼도', 'scope', 'reduce', 'cut down', 'smaller', 'drop features')):
            out['reduce'] = not any(w in c for w in ('줄이지 마', '줄이지 말', '빼지 마', '빼지 말', '그대로', "don't cut", "don't reduce", 'no cut', 'keep full', 'full scope'))
        if any(w in c for w in ('고르게', '나눠', '부담', 'even', 'spread', 'share', 'balance')):
            out['prefer'] = 'even'
        elif any(w in c for w in ('빨리', '빠르게', '일찍', 'fast', 'quick', 'early', 'asap')):
            out['prefer'] = 'fast'
    return out


class MockAsk:
    """모델 없이 도는 대본. 입력 사실에서만 문장을 만든다."""
    model = 'mock'

    def ask(self, system, facts, kind):
        if kind == 'tune':
            return dict(_mock_tune(facts['text'], facts), reply=None)
        if facts.get('lang') == 'en':
            return self.ask_en(facts, kind)
        me = facts.get('me_name', '')
        if kind == 'doer':
            c = facts['my_candidates']
            wait = next((x for x in c if x['type'] == 'wait'), None)
            opt = next((x for x in c if x['type'] == 'optional'), None)
            free = [x['label'] for x in c if x['type'] == 'free']
            say = [f"{', '.join(free)}이 비어 있어요."] if free else []
            if wait:
                say.append(f"{wait['label']}에는 {josa(wait['task_name'], '이가')} 혼자 돌아서 그때 시작할 수 있어요. 다만 문제가 나오면 그 칸에 대응해야 해요.")
            if opt:
                say.append(f"{josa(opt['task_name'], '을를')} 미루면 그 칸에서 {facts['public'].get('issue_name', '이')} 일을 맡을 수 있어요.")
            return dict(stance='조건부' if wait or opt else '가능', say=' '.join(say) or '빈 칸에 할 수 있어요.',
                        wait_concern='문제가 나오면 그 칸에 대응해야 해서 밀릴 수 있어요' if wait else None, defer_order=list(facts.get('optional_todos') or []))
        if kind == 'cond':
            return dict(stance='조건부', say=f"{facts['my_link']['relation']}는 점만 지켜 주세요.", constraint=facts['my_link']['relation'])
        if kind == 'ask':
            a, b = facts['ways'][:2]
            return dict(stance='질문', say=f"자동 테스트에 넣으면 {a['tradeoff']}. 직접 확인하면 {b['tradeoff']}.".replace('다.', '요.').replace('나온요', '나와요').replace('줄어든요', '줄어들어요'), ask_pm=f"{a['way']}할까요, 아니면 {b['way']}할까요?")
        if kind == 'ack':
            return dict(reply_to=facts['other']['who'], say=f"그러면 저는 {', '.join(facts['if_split']['i_do'])}만 하면 돼요." + ('' if facts['if_split']['my_wait_slot_used'] else ' 대기 칸은 안 써도 돼요.'))
        if kind == 'backup':
            c = facts['my_candidates'][-2:]
            return dict(reply_to=facts['other']['who'], backup=[x['id'] for x in c][::-1], say=f"문제가 생기면 제가 {', '.join(x['label'] for x in c)}에 {facts['takeover']}을 이어받을게요. 그때는 제 선택 업무가 밀려요.")
        return {}


    def ask_en(self, facts, kind):
        if kind == 'doer':
            c = facts['my_candidates']
            wait = next((x for x in c if x['type'] == 'wait'), None)
            opt = next((x for x in c if x['type'] == 'optional'), None)
            free = [x['label'] for x in c if x['type'] == 'free']
            say = [f"{' and '.join(free)} {'are' if len(free) > 1 else 'is'} open."] if free else []
            if wait:
                say.append(f"I can start on {wait['label']} while {wait['task_name']} runs by itself. If it breaks, though, I have to deal with it in that slot.")
            if opt:
                say.append(f"If I defer {opt['task_name']}, I can take this on in those slots.")
            return dict(stance='conditional' if wait or opt else 'can', say=' '.join(say) or 'I can do it in my free slots.',
                        wait_concern='If it breaks I have to respond in that slot, so this could slip.' if wait else None, defer_order=list(facts.get('optional_todos') or []))
        if kind == 'cond':
            return dict(stance='conditional', say=f"Just keep this in mind: {facts['my_link']['relation'][0].lower() + facts['my_link']['relation'][1:]}.", constraint=facts['my_link']['relation'])
        if kind == 'ask':
            a, b = facts['ways'][:2]
            return dict(stance='question', say=f"Auto tests: {a['tradeoff'][0].lower() + a['tradeoff'][1:]}. By hand: {b['tradeoff'][0].lower() + b['tradeoff'][1:]}.", ask_pm=f"Should I {a['way'][0].lower() + a['way'][1:]}, or check by hand on Fri AM?")
        if kind == 'ack':
            return dict(reply_to=facts['other']['who'], say=f"Then I only need to do {', '.join(facts['if_split']['i_do'])}." + ('' if facts['if_split']['my_wait_slot_used'] else " I won't need my wait slot."))
        if kind == 'backup':
            c = facts['my_candidates'][-2:]
            return dict(reply_to=facts['other']['who'], backup=[x['id'] for x in c][::-1], say=f"If it breaks, I'll take over the {facts['takeover']} on {', '.join(x['label'] for x in c)}. My optional work slips then.")
        return {}


class LiveAsk:
    """OpenRouter. 시험(probe8)에서 통과한 호출 모양 그대로: JSON 응답, temperature 0."""

    def __init__(self, client=None):
        import httpx
        self.key = os.environ.get('OPENROUTER_API_KEY', '')
        self.model = os.environ.get('PLANBEE_GOAL_MODEL') or os.environ.get('PLANBEE_MODEL', 'openai/gpt-4o-mini')
        self.client = client or httpx.Client(timeout=40)

    def ask(self, system, facts, kind):
        from .. import usage
        for attempt in range(3):
            try:
                r = self.client.post('https://openrouter.ai/api/v1/chat/completions', headers={'Authorization': 'Bearer ' + self.key, 'X-Title': 'Plan Bee'},
                    json={'model': self.model, 'temperature': 0, 'max_tokens': 1200, 'response_format': {'type': 'json_object'}, 'usage': {'include': True},
                          'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(facts, ensure_ascii=False)}]})
                if r.status_code in (429, 502, 503, 504):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                data = r.json()
                usage.record(self.model, data.get('usage'), 'Goal_' + kind)
                out = json.loads(data['choices'][0]['message']['content'])
                return out if isinstance(out, dict) else None
            except json.JSONDecodeError:
                continue
            except Exception as e:
                print(f'[goal] live 호출 실패 ({kind}): {type(e).__name__}')
                return None
        return None


def describe_option(sc, o):
    P, T, L, issue = sc['people'], sc['tasks'], sc['slot_labels'], sc['issue']['task']
    todo_name = {t['id']: t['name'] for t in issue['todos']}
    if True:
        who = {a['todo']: a['who'] for a in o['assign']}
        if o['kind'].startswith('solo'):
            p = o['assign'][0]['who']
            title = K(sc, f"{josa(P[p]['name'], '이가')} " + (f"{T[o['uses_wait'][0]['task']]['name']} 대기 시간부터 " if o['uses_wait'] else '') + '혼자 하기',
                      f"{P[p]['name']} does it alone" + (f", starting while {T[o['uses_wait'][0]['task']]['name']} runs unattended" if o['uses_wait'] else ''))
        else:
            t = issue['todos'][-1]
            title = K(sc, f"{P[who[t['id']]]['name']}에게 {t['name']} 나누기", f"Hand the {t['name']} to {P[who[t['id']]]['name']}")
        deferred = [d['todo'] for d in o['deferred']]
        risk = [K(sc, f"{L[w['slot']]}에 {josa(T[w['task']]['name'], '이가')} 혼자 도는 동안 문제가 나오면 {josa(P[w['who']]['name'], '이가')} 대응해야 해서 {josa(issue['name'], '이가')} 밀릴 수 있어요",
                  f"If {T[w['task']]['name']} breaks while it runs unattended on {L[w['slot']]}, {P[w['who']]['name']} has to respond and the {issue['name'].lower()} may slip") for w in o['uses_wait']]
        b = o.get('backup')
        if o['reduced']:
            title += K(sc, ' · 범위 줄여서', ' · cut-down scope')
        return dict(id=o['id'], kind=o['kind'], title=title, reduced=o['reduced'], drops=o.get('drops', []),
                    rows=[dict(who=a['who'], name=P[a['who']]['name'], todo=todo_name[a['todo']], slots=a['slots'], when=', '.join(L[s] for s in a['slots']),
                               over_wait=[s for s in a['slots'] if any((w['who'], w['slot']) == (a['who'], s) for w in o['uses_wait'])]) for a in o['assign']],
                    deferred=[dict(d, task_name=T[d['task']]['name'], name=P[d['who']]['name']) for d in o['deferred']],
                    risk=' / '.join(risk) or None,
                    demo_effect=(sc['issue']['task']['reduce']['demo_effect'] + '. ' if o['reduced'] else '') + (K(sc, josa(', '.join(deferred), '이가') + ' 데모에서 빠져요', ', '.join(deferred) + ' drop out of the demo') if deferred else K(sc, '데모의 다른 부분은 그대로예요', 'The rest of the demo is unchanged')),
                    backup=(dict(b, text=K(sc, f"문제가 생기면 {josa(P[b['who']]['name'], '이가')} {', '.join(L[s] for s in b['slots'])}에 {josa(todo_name[b['todo']], '을를')} 이어받아요" + (f" (그때 {josa(', '.join(b['deferred']), '이가')} 밀려요)" if b['deferred'] else ''),
                                           f"If it breaks, {P[b['who']]['name']} takes over the {todo_name[b['todo']]} on {', '.join(L[s] for s in b['slots'])}" + (f" ({', '.join(b['deferred'])} slip then)" if b['deferred'] else ''))) if b else None),
                    assign=o['assign'], uses_wait=o['uses_wait'])


class SlowMock(MockAsk):
    """모델 없이 실시간 흐름을 보여 줄 때: 사람마다 생각하는 시간을 조금씩 다르게 둔다."""
    def ask(self, system, facts, kind):
        import random
        time.sleep(random.uniform(0.6, 1.6))
        return super().ask(system, facts, kind)


def get_asker(live_feel=False):
    a = _get_asker()
    return SlowMock() if live_feel and isinstance(a, MockAsk) else a


def _get_asker():
    from .. import llm
    return LiveAsk() if llm.runtime_mode() == 'live' and os.environ.get('OPENROUTER_API_KEY') else MockAsk()


def haeyo(text):
    """모든 문장이 '요'로 끝나는가 (문장 부호와 닫는 괄호·따옴표는 건너뛴다)."""
    import re
    parts = [x.strip().rstrip(')"\'”’ ') for x in re.split(r'(?<=[.!?])\s+', (text or '').strip()) if x.strip()]
    return bool(parts) and all(re.sub(r'[.!?…~]+$', '', x).endswith('요') for x in parts)


def ask_polite(asker, system, facts, kind):
    """해요체가 아니면 한 번만 다시 묻는다. 그래도 아니면 받은 그대로 쓴다."""
    out = asker.ask(system, facts, kind)
    if facts.get('lang') == 'en':
        return out
    if out and _str(out.get('say')) and not haeyo(out['say']):
        again = asker.ask(system + '\n직전 답의 say 가 해요체가 아니었다. 같은 내용을 모든 문장이 "~요"로 끝나게 다시 써라.', facts, kind)
        if again and _str(again.get('say')) and haeyo(again['say']):
            return dict(again, retried=True)
        return dict(out, register_ok=False)
    return out


def _clean_say(sc, say, allowed, free):
    """에이전트 말 중 사실과 어긋나는 문장을 뺀다: 후보가 아닌 칸을 말하거나, 빈 칸이 아닌 칸을 비었다고 하는 문장."""
    labels = list(sc['slot_labels'].values())
    parts = re.split(r'(?<=[.!?])\s+', say.strip())
    keep = []
    for x in parts:
        named = [l for l in labels if l in x]
        if any(l not in allowed for l in named):
            continue
        if any(w in x.lower() for w in ('비어', ' open', 'free')) and any(l not in free for l in named):
            continue
        keep.append(x)
    return ' '.join(keep)


_LEAD = re.compile(r'^(하지만|그리고|또한|다만|그래서|그런데|But|However|Also|And|So),?\s*', re.I)
_DOER_RESTATE = ('넣어야 해', '넣어야 하', '완료해야', '끝나야', '마감', 'have to finish', 'must finish', 'needs to be in', 'deadline')
_RESTATE = ('필수로 바뀌', '필수가 됐', '필수가 되', '필수로 변경', 'became a must', 'is now a must', 'now required')


def _fix_doer(sc, p, say, cands, situation=False):
    """할 수 있는 사람의 말을 사실에 맞춘다. 모델이 이슈를 다시 설명하거나, 남의 업무·없는 대기 칸을 말하거나,
    빈 칸을 빠뜨리면 코드가 고친다. 사건 뒤에는 막힌 칸을 먼저 말한다."""
    L, T = sc['slot_labels'], sc['tasks']
    labels = list(L.values())
    free = [c['label'] for c in cands if c['type'] == 'free']
    has_wait = any(c['type'] == 'wait' for c in cands)
    opt = next((c for c in cands if c['type'] == 'optional'), None)
    others = [t['name'] for tid, t in T.items() if t['owner'] != p]
    todos = sc['issue']['task']['todos']
    not_mine = [t['name'] for t in todos if p not in t['can_do']]
    keep = []
    for x in re.split(r'(?<=[.!?])\s+', say.strip()):
        low = x.lower()
        if any(w in low for w in _RESTATE + _DOER_RESTATE) or ('까지' in x and '해야' in x) or (' by ' in low and ('have to' in low or 'must' in low)):
            continue
        if any(n in x for n in not_mine) or any(w in low for w in ('할 수 없', '할 수는 없', "can't", 'cannot')):
            continue
        if any(n in x for n in others):
            continue
        if not has_wait and any(w in x for w in ('혼자 도', '대기', '걱정', 'by itself', 'unattended', 'wait slot', 'worr')):
            continue
        named = [l for l in labels if l in x]
        if any(l not in {c['label'] for c in cands} for l in named):
            continue
        if any(w in low for w in ('비어', ' open', 'free')) and any(l not in free for l in named):
            continue
        if any(w in x for w in ('미루', 'defer')):
            for l in labels:
                x = re.sub(re.escape(l) + r'(?:에서도|에도|부터|에서|에)?\s*', '', x)
        keep.append(_LEAD.sub('', x).strip())
    keep = list(dict.fromkeys(k for k in keep if k))           # 같은 문장이 두 번 남지 않게
    keep = [k for i, k in enumerate(keep) if not any(j[:14] == k[:14] for j in keep[:i])]     # 앞부분이 같은 거의 같은 문장도 하나만
    head = []
    if situation and sc.get('event', {}).get('who') == p:
        ev = sc['event']
        head.append(K(sc, f"{L[ev['slot']]}은 {ev['label']}으로 막혔어요.", f"{L[ev['slot']]} is taken by the {ev['label'].lower()}."))
    if free and not any(f in ' '.join(keep) for f in free):
        head.append(K(sc, f"{', '.join(free)}이 비어 있어요.", f"{' and '.join(free)} {'are' if len(free) > 1 else 'is'} open."))
    tail = []
    if opt and not any(w in ' '.join(keep) for w in ('미루', 'defer')):
        tail.append(K(sc, f"{josa(T[opt['task']]['name'], '을를')} 미루면 그 칸에서 {sc['issue']['task']['name']} 일을 맡을 수 있어요.", f"If I defer {T[opt['task']]['name']}, I can take {sc['issue']['task']['name'].lower()} work in those slots."))
    return ' '.join(head + keep + tail)


def _fix_ask(sc, say, ways):
    """PM에게 묻는 말은 두 방법을 모두 말해야 한다. 이슈를 다시 설명하는 문장은 뺀다."""
    keep = [x for x in re.split(r'(?<=[.!?])\s+', say.strip()) if not any(w in x.lower() for w in _RESTATE)]
    out = ' '.join(_LEAD.sub('', x) for x in keep).strip()
    words = [w['way'].split('(')[0].split()[0] for w in ways]
    return out if all(w in out for w in words) else None


def _str(x):
    return x.strip() if isinstance(x, str) and x.strip() else None


def discuss(sc, invited, asker=None, settings=None, situation=None, emit=None):
    """한 번의 토론. returns dict(thread, options, decisions, info, model)."""
    asker = asker or get_asker()
    st = planner.settings_of(settings)
    P, T, L = sc['people'], sc['tasks'], sc['slot_labels']
    issue = sc['issue']['task']
    todo_name = {t['id']: t['name'] for t in issue['todos']}
    can = {p: any(p in t['can_do'] for t in issue['todos']) and cards.of(sc, p)['take_new'] for p in invited}     # 카드에서 새 일을 안 받으면 할 사람이 아니다
    en = sc.get('lang') == 'en'
    PROMPT = EN if en else dict(doer=SYS_DOER, cond=SYS_COND, ask=SYS_ASK, backup=SYS_R2_BACKUP, ack=SYS_R2_ACK)
    fmt = lambda kind, p: PROMPT[kind].format(name=P[p]['name'], role=P[p]['role'], issue=issue['name'])
    cands = {p: [dict(c, label=L[c['slot']], **({'task_name': T[c['task']]['name']} if c.get('task') else {})) for c in planner.candidates(sc, p, st['wait'])] for p in invited}
    rules_text = ([] if st['wait'] else [K(sc, '사람 없이 도는 시간(대기 칸)은 비워 둔다. 그 시간에 일을 넣지 않는다.', 'Keep unattended time free. Do not put work in it.')]) + \
        ([K(sc, f"{P[m]['name']}은 꼭 참여한다.", f"{P[m]['name']} must take part.") for m in st['must'] if m in P])
    public = dict(issue=sc['issue']['text'], issue_name=issue['name'], **({'situation': situation} if situation else {}), deadline=K(sc, f"{L[sc['deadline']]} 칸까지", f"through the {L[sc['deadline']]} slot"), todos=[dict(name=t['name'], slots=t['slots']) for t in issue['todos']])

    def base(p):
        week = [dict(slot=L[s], task=T[tid]['name'] if tid else None, state=state) for s, (tid, state) in zip(sc['slots'], sc['lanes'][p])]
        docs = [dict(name=t['name'], kind=t['kind'], note=t['note'], todos=list(t['todos'])) for t in T.values() if t['owner'] == p]
        out = dict(me=p, me_name=P[p]['name'], lang=sc.get('lang', 'ko'), public=public, my_week=week, my_docs=docs)
        if 'cards' in sc:                                   # 위임카드는 v2 흐름에만 있다
            out['my_card'] = dict(rules=cards.summary(sc, p), note=cards.of(sc, p)['note'] or None)
        return out

    def r1(p):
        link = sc.get('links', {}).get(p)
        if can[p]:
            opt_tasks = sorted({c['task'] for c in cands[p] if c['type'] == 'optional'})
            by_t = lambda ty: [c['label'] for c in cands[p] if c['type'] == ty]
            facts = dict(base(p), pm_rules=rules_text, my_candidates=cands[p], free_slots=by_t('free'), wait_slots=by_t('wait'), optional_slots=by_t('optional'),
                         optional_todos=[d for tid in opt_tasks for d, n in T[tid]['todos'].items() if n > 0])
            kind = 'doer'
        elif link:
            kind = 'ask' if link.get('ways') else 'cond'
            facts = dict(base(p), my_link=dict(task=T[link['task']]['name'], relation=link['relation']))
            if link.get('ways'):
                facts['ways'] = [dict(way=w['way'], my_slots=w['my_slots'], tradeoff=w['tradeoff']) for w in link['ways']]
        elif any(p in t['can_do'] for t in issue['todos']):            # 할 수는 있지만 카드에서 새 일을 받지 않기로 함
            return p, dict(role='none', say=K(sc, '제 위임카드에서 이번에는 새 일을 받지 않기로 했어요.', "My delegation card says I'm not taking new work this time."), by='code')
        else:
            return p, dict(role='none', say=K(sc, f"맡은 일 중에 {josa(issue['name'], '와과')} 이어진 게 없어요.", f"None of my tasks touch the {issue['name'].lower()}."), by='code')
        out = ask_polite(asker, fmt(kind, p), facts, kind)
        if out and _str(out.get('say')) and kind == 'doer':
            out = dict(out, say=_fix_doer(sc, p, out['say'], cands[p], bool(situation)))
        if out and _str(out.get('say')) and kind == 'ask':
            fixed = _fix_ask(sc, out['say'], facts['ways'])
            out = dict(out, say=fixed) if fixed else None
        if out and _str(out.get('say')) and kind == 'cond':
            out = dict(out, say=' '.join(x for x in re.split(r'(?<=[.!?])\s+', out['say']) if not any(w in x.lower() for w in _RESTATE)))
        if not out or not _str(out.get('say')):
            out = dict(MockAsk().ask('', facts, kind), by='code')
        return p, dict(out, role=kind)

    def chips(p, r):
        out = []
        if r['role'] == 'doer':
            out = [dict(label=f"{T[c['task']]['name']} · {K(sc, '대기', 'unattended') if c['type'] == 'wait' else K(sc, '선택 업무', 'optional')}", task=c['task']) for c in cands[p] if c.get('task')]
            out = list({c['task']: c for c in out}.values())
        elif r['role'] in ('cond', 'ask'):
            tid = sc['links'][p]['task']
            out = [dict(label=T[tid]['name'], task=tid)]
        return out

    # 근거: 각 말이 어느 업무 문서와 어느 프로필(일정)을 보고 나왔는지
    ti, di = planner._idx(sc, sc['sprint']['today']), planner._idx(sc, sc['deadline'])
    def profile(p):
        win = list(zip(sc['slots'], sc['lanes'][p]))[ti:di + 1]
        hands = sum(1 for _, (t, st) in win if t and st == 'work')
        free = [L[sl] for sl, (t, st) in win if st == 'free']
        wait = [L[sl] for sl, (t, st) in win if st == 'wait']
        q = K(sc, f"마감까지 {len(win)}칸 중 손 쓰는 칸 {hands}", f"{hands} of {len(win)} slots hands-on until the deadline") + \
            (K(sc, f" · 빈 칸 {', '.join(free)}", f" · open {', '.join(free)}") if free else K(sc, ' · 빈 칸 없음', ' · no open slot')) + \
            (K(sc, f" · 사람 없이 도는 칸 {', '.join(wait)}", f" · unattended {', '.join(wait)}") if wait else '')
        cells = [dict(slot=sl, label=L[sl], state=st) for sl, (t, st) in win]
        return dict(kind='profile', id=f'p:{p}', who=p, owner=p, label=K(sc, f"{P[p]['name']} 프로필 · 일정", f"{P[p]['name']} profile · schedule"), quote=q,
                    cells=cells, free=free, wait=wait)
    def doc(tid, part, quote, key):
        return dict(kind='doc', id=f'd:{tid}:{key}', task=tid, owner=T[tid]['owner'], code=T[tid].get('code', ''), name=T[tid]['name'], part=part, sort=key,
                    label=f"{T[tid].get('code', '')} {T[tid]['name']} · {part}", quote=quote)
    def cites(p, role):
        out = [profile(p)]
        if role in ('doer', 'backup'):
            for c in {c['task']: c for c in cands[p] if c.get('task')}.values():
                if c['type'] == 'wait':
                    out.append(doc(c['task'], K(sc, '메모', 'note'), T[c['task']]['note'], 'note'))
                elif c['type'] == 'optional':
                    td = ', '.join(f"{d} {n}" for d, n in T[c['task']]['todos'].items() if n > 0)
                    out.append(doc(c['task'], K(sc, '할 일', 'to-dos'), f"{T[c['task']]['note']} · {td}" if T[c['task']]['note'] else td, 'todos'))
        elif role in ('cond', 'ask'):
            lk = sc['links'][p]
            out.append(doc(lk['task'], K(sc, '이어진 조건', 'link'), lk['relation'], 'link'))
            if role == 'ask':
                out.append(dict(doc(lk['task'], K(sc, '방법', 'ways'), ' / '.join(f"{w['way']}: {w['tradeoff']}" for w in lk['ways']), 'ways'), ways=[dict(title=w['title'], tradeoff=w['tradeoff']) for w in lk['ways']]))
            out = out[1:]
        elif role == 'none':
            mine = [T[t]['name'] for t in T if T[t]['owner'] == p]
            out[0] = dict(out[0], quote=K(sc, f"맡은 업무 {', '.join(mine)} · {josa(issue['name'], '와과')} 이어진 업무 없음", f"tasks: {', '.join(mine)} · none linked to the {issue['name'].lower()}"))
        return out[:3]

    # 화면에 붙는 짧은 꼬리표: 입장(stance)과 요약(sum)은 모델 말이 아니라 데이터로 만든다
    def tag(p, r):
        role, n = r['role'], lambda xs: K(sc, '·'.join(xs), ', '.join(xs))
        if role == 'doer':
            free = [c['label'] for c in cands[p] if c['type'] == 'free']
            opt = sorted({c['task_name'] for c in cands[p] if c['type'] == 'optional'})
            wait = [c['label'] for c in cands[p] if c['type'] == 'wait']
            st = K(sc, '조건부', 'conditional') if _str(r.get('stance')) in ('조건부', 'conditional') else K(sc, '가능', 'can')
            sm = K(sc, f"{n(free)} 비어 있음", f"{n(free)} open") if free else K(sc, f"{n(opt)} 미루면", f"if {n(opt)} waits") if opt else K(sc, f"{n(wait)} 대기 시간에", f"in the {n(wait)} wait") if wait else ''
            return st, sm
        if role == 'cond':
            return K(sc, '조건', 'condition'), f"{T[sc['links'][p]['task']].get('code', '')} {T[sc['links'][p]['task']]['name']}"
        if role == 'ask':
            return K(sc, '질문', 'question'), K(sc, f"방법 {len(sc['links'][p]['ways'])}가지", f"{len(sc['links'][p]['ways'])} ways")
        if role == 'backup':
            b = solo.get('backup') if solo else None
            ok = [L[x] for x in b['slots']] if b and b['who'] == p else []
            return K(sc, '백업', 'backup'), (K(sc, f"{n(ok)} 이어서", f"takes over {n(ok)}") if ok else '')
        if role == 'ack':
            return K(sc, '확인', 'agreed'), ''
        return K(sc, '관련 없음', 'not involved'), ''
    def card(m, r):
        st, sm = tag(m['who'], r)
        return dict(m, stance=st, sum=sm)
    one = lambda p: card(dict(round=1, who=p, name=P[p]['name'], role=R1[p]['role'], say=R1[p]['say'], by=R1[p].get('by', 'model'), chips=chips(p, R1[p]), cites=cites(p, R1[p]['role'])), R1[p])
    two = lambda p, r: card(dict(round=2, who=p, name=P[p]['name'], role=r['role'], say=r['say'], by=r.get('by', 'model'), reply_to=r.get('reply_to') if r.get('reply_to') in P else None, chips=[], cites=cites(p, r['role'])), r)

    streamed = []                       # 실시간: 모델 답이 오는 대로 내보낸 말 (그 순서가 곧 스레드 순서)
    def push(m):
        streamed.append(m)
        emit('msg', m)
    R1 = {}
    if emit:
        for p in invited:
            emit('thinking', dict(who=p))
    with cf.ThreadPoolExecutor(5) as ex:
        for f in cf.as_completed([ex.submit(r1, p) for p in invited]):
            p, r = f.result()
            R1[p] = r
            if emit:
                push(one(p))
    def concern(p):
        c = _str(R1[p].get('wait_concern'))
        if c and (en or haeyo(c)):
            return c
        w = next((x for x in cands.get(p, []) if x['type'] == 'wait'), None)
        return K(sc, f"{w['label']}에 {josa(w['task_name'], '이가')} 혼자 도는 동안 문제가 나오면 대응해야 해서 {josa(issue['name'], '이가')} 밀릴 수 있어요",
                 f"If {w['task_name']} breaks while it runs by itself on {w['label']}, I have to respond and the {issue['name'].lower()} could slip") if w and can.get(p) else None
    concerns = {p: concern(p) for p in invited}
    order = {p: [d for d in (R1[p].get('defer_order') or []) if isinstance(d, str)] for p in invited}
    opts, info = planner.build_options(sc, invited, concerns, order, st)
    opts = [o for o in opts if not planner.check_option(sc, o)]          # 검증을 통과한 답만 내보낸다

    solo = next((o for o in opts if o['kind'].startswith('solo') and o['uses_wait']), None)
    split = next((o for o in opts if o['kind'].startswith('split')), None)
    doers = [p for p in invited if can[p]]
    waiter = solo['uses_wait'][0]['who'] if solo else None

    def r2(p):
        other = next((q for q in doers if q != p), None)
        if not (other and solo and split):
            return p, None
        if p == waiter:
            mine = [a for a in split['assign'] if a['who'] == p]
            mywait = any((w['who'], w['slot']) == (p, s) for w in split['uses_wait'] for a in mine for s in a['slots'])
            facts = dict(base(p), other=dict(who=other, say=R1[other].get('say')), if_split=dict(i_do=[f"{todo_name[a['todo']]} · {', '.join(L[s] for s in a['slots'])}" for a in mine] or [K(sc, '하는 일 없음', 'nothing')], my_wait_slot_used=mywait))
            kind = 'ack'
        else:
            wait_i = planner._idx(sc, solo['uses_wait'][0]['slot'])
            later = [c for c in cands[p] if planner._idx(sc, c['slot']) > wait_i]      # 대기 칸 뒤의 칸만 이어받을 수 있다
            if not later:
                return p, dict(role='backup', reply_to=waiter, backup=[], say=K(sc, '제 칸으로는 이어받을 시간이 없어요.', "I don't have a slot left to take it over."), by='code')
            facts = dict(base(p), other=dict(who=waiter, say=R1[waiter].get('say'), concern=concerns.get(waiter), wait_slot=L[solo['uses_wait'][0]['slot']]), takeover=issue['todos'][-1]['name'], my_candidates=later,
                         if_used_deferred=K(sc, '쓰는 칸만큼 선택 업무의 할 일이 밀린다 (미룰 순서: ', 'Each slot used defers optional to-dos (defer order: ') + ', '.join(order.get(p) or []) + ')')
            kind = 'backup'
        out = ask_polite(asker, fmt(kind, p), facts, kind)
        if not out or not _str(out.get('say')):
            out = dict(MockAsk().ask('', facts, kind), by='code')
        return p, dict(out, role=kind)

    # 예비 제안 검증: 본인 후보이고, 대기 칸보다 뒤이며, 넘겨받을 할 일의 크기만큼 있어야 한다.
    def validate(p, r):
        if not solo or r['role'] != 'backup':
            return
        wait_i = planner._idx(sc, solo['uses_wait'][0]['slot'])
        last = max(issue['todos'], key=lambda t: max(planner._idx(sc, s) for a in solo['assign'] if a['todo'] == t['id'] for s in a['slots']))
        if p not in last['can_do']:
            return
        mine = {c['id']: c for c in cands[p]}
        ok = sorted({c for c in (r.get('backup') or []) if c in mine and planner._idx(sc, mine[c]['slot']) > wait_i}, key=lambda c: planner._idx(sc, mine[c]['slot']))
        r['backup_valid'] = ok
        if len(ok) < last['slots'] and r.get('backup'):
            r.update(say=K(sc, f"{', '.join(L[mine[c]['slot']] for c in ok) or '제 칸'}만으로는 {josa(last['name'], '을를')} 이어받기 어려워요.", f"{', '.join(L[mine[c]['slot']] for c in ok) or 'My slots'} alone won't be enough to take over the {last['name']}."), by='code')
        if len(ok) >= last['slots']:
            use = ok[-last['slots']:]
            n_opt = {}
            for c in use:
                if mine[c]['type'] == 'optional':
                    n_opt[mine[c]['task']] = n_opt.get(mine[c]['task'], 0) + 1
            if any(L[mine[c]['slot']] not in r['say'] for c in use) or last['name'] not in r['say']:
                r.update(say=K(sc, f"{josa(P[waiter]['name'], '이가')} 대기 칸에서 막히면 제가 {', '.join(L[mine[c]['slot']] for c in use)}에 {josa(last['name'], '을를')} 이어받을게요.", f"If {P[waiter]['name']} gets stuck in the wait slot, I'll take over the {last['name']} on {', '.join(L[mine[c]['slot']] for c in use)}."), by='code')
            solo['backup'] = dict(who=p, todo=last['id'], slots=[mine[c]['slot'] for c in use],
                                  deferred=[d for tid, n in n_opt.items() for d in planner.deferred_todos(sc, tid, n, order.get(p))])


    R2 = {}
    if emit and solo and split:
        for p in doers:
            emit('thinking', dict(who=p))
    with cf.ThreadPoolExecutor(5) as ex:
        for f in cf.as_completed([ex.submit(r2, p) for p in doers]):
            p, v = f.result()
            if not v:
                continue
            validate(p, v)
            R2[p] = v
            if emit:
                push(two(p, v))

    describe = lambda o: describe_option(sc, o)

    decisions = []
    if opts:
        q = K(sc, f"{josa(issue['todos'][-1]['name'], '을를')} 누가 할까요?", f"Who builds the {issue['todos'][-1]['name']}?") if len(opts) > 1 else K(sc, '이 답으로 진행할까요?', 'Go with this answer?')
        if info['level'] == 'reduced':
            q = K(sc, f"{issue['name']} 범위를 줄여서 넣을까요?", f"Ship a reduced {issue['name'].lower()}?")
        decisions.append(dict(group='rank', question=q, level=info['level'], options=[describe(o) for o in opts]))
    else:
        decisions.append(dict(group='rank', level='none', question=K(sc, f"{josa(issue['name'], '을를')} 마감 전에 넣을 칸이 없어요. 어떤 필수 업무를 줄일까요?", f"There is no slot for the {issue['name'].lower()} before the deadline. Which must-have gets cut?"), options=[],
                              blockers=[dict(b, owner=P[b['who']]['name']) for b in info.get('blockers', [])]))
    for p in invited:
        link = sc.get('links', {}).get(p)
        if opts and link and link.get('ways'):
            decisions.append(dict(group='test', asked_by=p, question=_str(R1[p].get('ask_pm')) or K(sc, f"{josa(issue['name'], '을를')} 어떻게 확인할까요?", f"How should we verify the {issue['name'].lower()}?"),
                                  options=[dict(id=w['id'], title=w.get('title') or w['way'], way=w['way'], risk=w.get('concern'), who=p, my_slots=w['my_slots'],
                                                demo_effect=K(sc, josa(', '.join(w['deferred']), '이가') + ' 줄어요', 'Cuts ' + ', '.join(w['deferred'])) if w['deferred'] else K(sc, '데모는 그대로예요', 'The demo is unchanged')) for w in link['ways']]))

    # 말의 순서: 할 수 있는 사람이 먼저 제안하고 서로 답한 뒤, 이어진 업무의 조건과 PM에게 묻는 말, 관련 없는 사람 순서
    rank_of = {'doer': 0, 'cond': 2, 'ask': 3, 'none': 4}
    if emit:
        thread = streamed
    else:
        thread = [one(p) for p in invited if R1[p]['role'] == 'doer']
        thread += [two(p, r) for p, r in sorted(R2.items(), key=lambda x: x[1]['role'] == 'ack')]
        thread += [one(p) for p in sorted(invited, key=lambda q: rank_of.get(R1[q]['role'], 5)) if R1[p]['role'] != 'doer']
    agreed = []
    for p in invited:
        if R1[p]['role'] == 'cond':
            lk = sc['links'][p]
            agreed.append(dict(who=p, text=K(sc, f"{L[sc['deadline']]} 칸까지 끝난 {issue['name']}만 {T[lk['task']]['name']}에 넣어요", f"Only {issue['name'].lower()} work finished by {L[sc['deadline']]} goes into the {T[lk['task']]['name'].lower()}")))
    if solo and solo.get('backup'):
        b = solo['backup']
        agreed.append(dict(who=b['who'], text=K(sc, f"{josa(P[waiter]['name'], '이가')} 혼자 하다 막히면 {josa(P[b['who']]['name'], '이가')} {', '.join(L[x] for x in b['slots'])}에 {josa(todo_name[b['todo']], '을를')} 이어받아요",
                                                 f"If {P[waiter]['name']} gets stuck, {P[b['who']]['name']} takes over the {todo_name[b['todo']]} on {', '.join(L[x] for x in b['slots'])}")))
    gap = []
    for p in P:
        if p in invited:
            continue
        link = sc.get('links', {}).get(p)
        if any(p in t['can_do'] for t in issue['todos']):
            gap.append(K(sc, f"{P[p]['name']}이 없어서 {P[p]['name']}에게 맡기는 답은 찾지 않았어요", f"{P[p]['name']} wasn't there, so no answer hands work to {P[p]['name']}"))
        elif link:
            gap.append(K(sc, f"{P[p]['name']} 없이 {T[link['task']]['name']} 쪽은 확인하지 못했어요", f"Without {P[p]['name']}, the {T[link['task']]['name'].lower()} side wasn't checked"))
    return dict(thread=thread, decisions=decisions, info=info, model=asker.model, invited=list(invited), settings=st, order=order, agreed=agreed, gap=gap)


def tune(sc, text, invited, settings, asker=None):
    """PM의 말로 토론 설정을 바꾼다. 모델은 말을 설정 변경으로 옮기기만 하고, 적용과 검증은 코드가 한다."""
    asker = asker or get_asker()
    P, en = sc['people'], sc.get('lang') == 'en'
    st = planner.settings_of(settings)
    facts = dict(text=text, lang=sc.get('lang', 'ko'), people=[dict(id=p, name=P[p]['name'], role=P[p]['role']) for p in P], invite=list(invited), settings=st)
    system = SYS_TUNE.format(lang_rule='reply 는 영어로 쓴다.' if en else 'reply 는 한국어로 쓴다.')
    out = asker.ask(system, facts, 'tune') or {}
    by = 'model' if out and not isinstance(asker, MockAsk) else 'code'
    if not isinstance(out, dict) or not any(k in out for k in ('invite_add', 'must_add', 'wait', 'reduce', 'prefer', 'invite_remove', 'must_remove')):
        print(f'[goal] tune: 모델 답을 쓰지 못해 낱말로 해석해요 ({type(out).__name__})')
        out, by = dict(_mock_tune(text, facts), reply=None), 'code'
    # 말에 근거가 있는 변경만 받는다: 사람은 이름이 나와야, 설정은 그 설정을 가리키는 낱말이 있어야 한다
    low = text.lower()
    named = lambda p: P[p]['name'].lower() in low or any(a in text for a in ALIASES.get(p, ()))
    said = lambda words: any(w in low for w in words)
    ids = lambda k: [p for p in (out.get(k) or []) if p in P and named(p)]
    if not said(('대기', '렌더', '자동 확인', '빈 시간', '사람 없이', '혼자 도', 'wait', 'unattended', 'idle', 'render')):
        out['wait'] = None
    if not said(('범위', '줄여', '줄인', '줄이', '기능', '빼도', '빼더라도', 'scope', 'reduce', 'cut', 'smaller', 'feature')):
        out['reduce'] = None
    if not said(('고르게', '나눠', '나누', '부담', '여러 명', '빨리', '빠르게', '일찍', '먼저 끝', 'even', 'spread', 'share', 'balance', 'split', 'fast', 'quick', 'early', 'asap')):
        out['prefer'] = None
    inv = [p for p in P if (p in invited or p in ids('invite_add') or p in ids('must_add')) and p not in ids('invite_remove')]
    must = [p for p in P if (p in st['must'] or p in ids('must_add')) and p not in ids('must_remove') and p in inv]
    new = dict(st, must=must)
    for k in ('wait', 'reduce'):
        if isinstance(out.get(k), bool):
            new[k] = out[k]
    if out.get('prefer') in ('fast', 'even'):
        new['prefer'] = out['prefer']
    changes = []
    nm = lambda ps: ', '.join(P[p]['name'] for p in ps)
    if set(inv) != set(invited):
        add, rem = [p for p in inv if p not in invited], [p for p in invited if p not in inv]
        if add: changes.append(K(sc, f"{nm(add)} 부름", f"invited {nm(add)}"))
        if rem: changes.append(K(sc, f"{nm(rem)} 뺌", f"left out {nm(rem)}"))
    if set(must) != set(st['must']):
        add = [p for p in must if p not in st['must']]
        if add: changes.append(K(sc, f"{nm(add)} 꼭 참여", f"{nm(add)} must take part"))
        rem = [p for p in st['must'] if p not in must]
        if rem: changes.append(K(sc, f"{nm(rem)} 꼭 참여 해제", f"{nm(rem)} no longer required"))
    if new['wait'] != st['wait']:
        changes.append(K(sc, '대기 시간 ' + ('씀' if new['wait'] else '안 씀'), 'unattended time ' + ('allowed' if new['wait'] else 'off')))
    if new['reduce'] != st['reduce']:
        changes.append(K(sc, '범위 줄인 답 ' + ('보기' if new['reduce'] else '안 보기'), 'reduced answers ' + ('on' if new['reduce'] else 'off')))
    if new['prefer'] != st['prefer']:
        changes.append(K(sc, '우선: ' + ('부담 고르게' if new['prefer'] == 'even' else '빨리 끝내기'), 'priority: ' + ('spread the load' if new['prefer'] == 'even' else 'finish early')))
    reply = K(sc, ('바꿨어요: ' + ', '.join(changes) + '.') if changes else '바꿀 설정을 찾지 못했어요. 부를 사람, 대기 시간, 범위, 우선할 것을 말해 주세요.',
              ('Changed: ' + ', '.join(changes) + '.') if changes else "I couldn't find a setting to change. Mention who to invite, unattended time, scope, or priority.")
    return dict(invited=inv, settings=new, reply=reply, changes=changes, by=by)
