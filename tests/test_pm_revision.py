"""DPM5: 'request revision' reads the PM's conditions and filters every valid plan (DPM4 grading: it used to return the same plans)."""
from tests.test_m4_catalog import app_env
from app.candidates.engine import plan_touch


def _open_report(c,demo='m4_g1_qa_absence'):
    c.post('/demo/select',json={'demo':demo})
    ev=[e for e in c.get('/state').json()['demo']['timeline']['events'] if e['available']][0]
    run=c.post('/candidate-runs',json={'timeline_event_id':ev['id'],'issue':ev['text']}).json()
    return _drive(c,run['id'])


def _drive(c,rid):
    run=c.get(f'/runs/{rid}').json()
    for _ in range(60):
        if run['status']!='running':break
        run=c.post(f'/runs/{rid}/advance',json={}).json()
    return run


def _finals(run):
    by={x['id']:x for x in run['candidates']}
    return [by[i] for i in run['final_candidates']]


def _revise(c,run,reason):
    r=c.post(f"/runs/{run['id']}/pm-selection",json={'action':'revise','reason':reason})
    assert r.status_code==200,r.text
    return _drive(c,run['id'])


def _events(c,rid):
    return c.get(f'/runs/{rid}').json()['events'] if 'events' in c.get(f'/runs/{rid}').json() else []


def _only_first_on_screen(factory,run):
    from app.models import Run
    from app.candidates import engine
    with factory() as db:
        raw=db.get(Run,run['id']);engine.patch(raw,final_candidates=raw.ctx['final_candidates'][:1]);db.commit()


def test_revision_brings_plans_that_meet_the_condition(app_env):
    c,factory=app_env
    run=_open_report(c)
    assert run['status']=='awaiting_pm_selection'
    a=_finals(run)[0];assert plan_touch(a,'zoe')[0]=={'ben'}
    _only_first_on_screen(factory,run)
    run=_revise(c,run,'Ben한테는 주지 말아 주세요')
    assert run['status']=='awaiting_pm_selection',run.get('termination')
    finals=_finals(run)
    assert finals and a['id'] not in run['final_candidates']
    assert all('ben' not in plan_touch(x,'zoe')[0] for x in finals)
    assert all(x['letter']!='A' for x in finals)          # a new plan never takes a letter already on screen
    x=finals[0]
    r=c.post(f"/runs/{run['id']}/pm-selection",json={'action':'select','candidate_id':x['id'],'plan_hash':x['plan_hash']})
    assert r.status_code==200 and r.json()['termination']=='applied',r.text


def test_condition_already_met_on_screen_keeps_the_plans(app_env):
    """In the data scenarios the plans on screen are usually every real alternative; Hive says so."""
    c,_=app_env
    run=_open_report(c)
    before=run['final_candidates']
    for reason in ('Sam 말고 다른 사람에게 맡겨 주세요','S3는 미루거나 옮기지 말아 주세요'):
        run=_revise(c,run,reason)
        assert run['status']=='awaiting_pm_selection' and run['final_candidates']==before


def test_impossible_or_unclear_request_keeps_the_plans_on_screen(app_env):
    c,_=app_env
    run=_open_report(c)
    before=run['final_candidates']
    run=_revise(c,run,'Sam 말고 Ben 말고 Leo 말고 Mia 말고 해 주세요')
    assert run['status']=='awaiting_pm_selection' and run['final_candidates']==before
    run=_revise(c,run,'좀 더 좋은 안으로 부탁해요')
    assert run['status']=='awaiting_pm_selection' and run['final_candidates']==before
    # The shown plans still apply.
    x=_finals(run)[0]
    r=c.post(f"/runs/{run['id']}/pm-selection",json={'action':'select','candidate_id':x['id'],'plan_hash':x['plan_hash']})
    assert r.status_code==200 and r.json()['termination']=='applied',r.text


def _fake_llm(monkeypatch,reply,seen):
    from app.candidates import engine
    from app.llm import LiveLLM
    class Fake(LiveLLM):
        def __init__(self):self.last_error=None
        def _ask(self,schema,instruction,facts,model=None):
            seen.update(facts);return reply
    monkeypatch.setattr(engine,'get_llm',lambda:Fake())


def test_question_is_not_an_issue(app_env,monkeypatch):
    """DPM5: 'Why Sam? Can Leo take it?' while plans wait. No run, no thread, nothing moves; the answer uses the plans' public facts."""
    from app.candidates.models import ReportedChange
    c,_=app_env
    run=_open_report(c)
    board=c.get('/board').json();seen={}
    _fake_llm(monkeypatch,ReportedChange(kind='question',answer='검증을 통과한 계획 중 Leo가 일을 받는 계획은 없어요.'),seen)
    r=c.post('/ask',json={'question':'Leo는 안 돼요?'})
    assert r.status_code==200,r.text
    item=r.json();assert item['answer'].startswith('검증을 통과한') and item['after_run']==run['id']
    after=c.get(f"/runs/{run['id']}").json()
    assert after['status']=='awaiting_pm_selection' and after['final_candidates']==run['final_candidates']
    assert c.get('/board').json()==board and len(c.get('/candidate-runs').json())==1
    assert c.get('/state').json()['demo']['qa'][-1]['question']=='Leo는 안 돼요?'
    cp=seen['current_plans']
    assert cp['valid_plans']==len(run['candidates']) and cp['new_work_in_valid_plans']['Leo']==0 and cp['new_work_in_valid_plans']['Ben']>0
    assert [p['letter'] for p in cp['plans_on_screen']]==['A','B','C']
    assert 'policy' not in str(cp)   # delegation cards stay private
    # A request to change the plans is pointed to 'request revision'.
    _fake_llm(monkeypatch,ReportedChange(kind='request',request='coordinate',summary='x'),seen)
    item=c.post('/ask',json={'question':'Sam 말고 Ben한테 줘'}).json()
    assert '수정 요청' in item['answer'] and c.get('/board').json()==board


def test_question_before_any_report(app_env,monkeypatch):
    from app.candidates.models import ReportedChange
    c,_=app_env;c.post('/demo/select',json={'demo':'m4_g2_art_slip'});seen={}
    _fake_llm(monkeypatch,ReportedChange(kind='question',answer='G2는 목요일 오전에 끝나요.'),seen)
    item=c.post('/ask',json={'question':'G2 언제 끝나요?'}).json()
    assert item['after_run'] is None and seen['current_plans'] is None and c.get('/candidate-runs').json()==[]
    c.post('/demo/select',json={'demo':'m4_g3_deploy_slot'})
    assert c.get('/state').json()['demo']['qa']==[]   # each scenario starts clean


def test_follow_up_question_gets_the_previous_exchange(app_env,monkeypatch):
    from app.candidates.models import ReportedChange
    c,_=app_env;c.post('/demo/select',json={'demo':'m4_g1_qa_absence'});seen={}
    _fake_llm(monkeypatch,ReportedChange(kind='question',answer='목요일 오후에는 Leo와 Ben이 비어 있어요.'),seen)
    c.post('/ask',json={'question':'목요일 오후에 비어 있는 사람이 누구예요?'})
    _fake_llm(monkeypatch,ReportedChange(kind='question',answer='Zoe는 목요일 오후 부재예요.'),seen)
    c.post('/ask',json={'question':'zoe는?'})
    assert seen['previous_qa']==[{'question':'목요일 오후에 비어 있는 사람이 누구예요?','answer':'목요일 오후에는 Leo와 Ben이 비어 있어요.'}]
    assert any(w.get('reason') for w in seen['unavailable']['zoe'])
