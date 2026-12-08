"""Dated teammate reports for a scenario (seed/<demo>/timeline.yaml).

Each report becomes available on its day and is posted in the team channel.
Opening a report applies its stated change to the board in code (no model call),
then the usual pipeline runs: impact -> plans -> proxy discussion -> PM choice."""
import yaml
from sqlalchemy import select
from . import hive
from .models import Run


def catalog(demo=None):
    from . import store
    path=store.SEED/(demo or store.DEMO)/'timeline.yaml'
    if not path.is_file():return None
    return yaml.safe_load(path.read_text(encoding='utf-8'))['issues']


def _opened(runs):
    """Reports already opened: a run started from them and was not reverted."""
    return {r.ctx.get('timeline_event') for r in runs if r.ctx.get('timeline_event') and r.ctx.get('termination')!='reverted'}


def describe(db,b):
    from . import store
    issues=catalog(store.meta(db,'demo') or store.DEMO)
    if not issues:return None
    runs=list(db.scalars(select(Run).where(Run.kind=='candidate').order_by(Run.id)))
    applied={r.ctx.get('timeline_event') for r in runs if r.ctx.get('termination')=='applied'}
    opened=_opened(runs)
    events=[]
    for raw in issues:
        event=dict(raw);task=b.tasks.get(event['task'])
        complete=not task or task.cut or task.kind=='done' or task.d<=hive.EPS
        reason=('이미 처리한 이슈입니다.' if event['id'] in applied else
                '이미 연 보고입니다.' if event['id'] in opened and (event.get('change') or event.get('post')) else
                '완료되었거나 현재 보드에서 실행할 수 없는 업무입니다.' if complete else
                '아직 해당 날짜가 아닙니다.' if b.now<event['day_from']-hive.EPS else
                '보고 가능 시각이 지났습니다.' if b.now>event.get('day_until',b.week_end)+hive.EPS else
                '앞선 기한 회복 이슈를 먼저 해결하세요.' if event.get('requires_valid_board') and not hive.gate(b)['ok'] else '')
        if not reason and 'requested_start' in event:
            trial=b.clone();trial.tasks[event['task']].s0=event['requested_start'];hive.schedule(trial)
            if not hive.gate(trial)['ok']:reason='현재 합의된 다른 업무와 충돌합니다. 다른 이슈를 선택하거나 추가 조정을 요청하세요.'
        event.update(available=not bool(reason),reason=reason,opened=event['id'] in opened,
                     reporter_name=b.people[event['owner']].name if event.get('owner') in b.people else None)
        events.append(event)
    events.sort(key=lambda x:(not x['available'],-x.get('priority',0),x['day_from']))
    return {'events':events,'posts':bool(issues and any(e.get('change') or e.get('post') for e in issues)),
        'runs':[{'id':r.id,'status':r.status,'termination':r.ctx.get('termination'),
        'issue':r.ctx.get('issue',''),'day':r.ctx.get('board_snapshot',{}).get('now'),'event':r.ctx.get('timeline_event')} for r in runs]}


def apply_report(db,event_id,issue):
    from . import store
    b=store.board(db);hive.schedule(b)
    data=describe(db,b)
    event=next((e for e in (data or {}).get('events',[]) if e['id']==event_id),None)
    if not event or not event['available']:raise ValueError((event or {}).get('reason') or '현재 시나리오의 날짜별 이슈가 아닙니다.')
    base=issue.split('\n\n참조:')[0].split('\n\nReferences:')[0].strip()
    if base!=event['text']:raise ValueError('날짜별 예시 내용이 변경됐습니다. 일반 이슈로 보내 주세요.')
    if 'requested_start' in event:
        t=b.tasks[event['task']]
        if t.s<b.now-hive.EPS:raise ValueError('이미 착수한 업무는 시작 이동 예시로 바꿀 수 없습니다.')
        t.context={**(t.context or {}),'requested_start':event['requested_start'],'single_actor':True,'requested_start_only':True}
    change=event.get('change')
    if change:event['applied']=apply_change(db,b,event,change)
    return event


def apply_change(db,b,event,change):
    """The teammate's report, stated in the timeline file, applied to the board in code."""
    from . import store
    from .candidates.engine import slot_label
    t=b.tasks[event['task']];applied=[];windows=[]
    who=change.get('person')
    for a,z in change.get('unavailable',[]):
        a,z=max(b.now,float(a)),min(b.week_end,float(z))
        if z>a:windows.append(dict(start=a,end=z,reason='보고된 부재'))
    if who in b.people and windows:
        card=store.card(db,who)
        card.policy={**(card.policy or {}),'approved':True,'unavailable':list((card.policy or {}).get('unavailable',[]))+windows}
        applied.append(b.people[who].name+' '+', '.join(slot_label(w['start'])+'–'+slot_label(w['end']) for w in windows)+' 부재')
    extra=change.get('extra_days')
    new_days=None
    if extra:
        new_days=max(0.5,round((t.d+float(extra))*2)/2)
        if abs(new_days-t.d)>hive.EPS:t.d=new_days;applied.append(f'{t.title} {new_days:g}일')
    db.flush()
    return dict(task=t.id,windows=windows,new_days=new_days,summary='; '.join(applied))

