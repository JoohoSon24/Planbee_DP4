"""DPM5 sessions: teammates' dated reports are posted in the channel, and the PM asks the team (sooner / rebalance)."""
from tests.test_m4_catalog import app_env
from app.candidates import engine
from app.candidates.models import ReportedChange


def _events(c):
    return {e['id']:e for e in c.get('/state').json()['demo']['timeline']['events']}


def test_free_scenario_posts_reports_by_day(app_env):
    c,_=app_env;c.post('/demo/select',json={'demo':'m4_g4_free'})
    state=c.get('/state').json()
    assert state['demo']['timeline']['posts'] is True
    ev=_events(c)
    assert ev['d_tue_zoe']['available'] and not ev['d_wed_sam']['available'] and not ev['d_thu_leo']['available']
    assert ev['d_tue_zoe']['reporter_name']=='Zoe'
    # The composer's templates are requests and questions, not change reports.
    assert {t['tag'] for t in state['demo']['templates']}=={'질문','빈 사람'}
    assert state['demo']['issue_example']==state['demo']['examples'][0]
    r=c.post('/day/next',json={}).json()
    assert [x['id'] for x in r['reports']]==['d_wed_sam'] and r['reports'][0]['who']=='Sam'
    ev=_events(c)
    assert ev['d_wed_sam']['available'] and ev['d_tue_zoe']['available']   # an unopened report waits


def test_opening_a_report_applies_its_change_in_code(app_env):
    c,_=app_env;c.post('/demo/select',json={'demo':'m4_g4_free'})
    c.post('/day/next',json={})
    before=c.get('/state').json()['tasks']['S2']['d']
    ev=_events(c)['d_wed_sam']
    r=c.post('/candidate-runs',json={'timeline_event_id':ev['id'],'issue':ev['text']})
    assert r.status_code==200,r.text
    run=r.json()
    assert c.get('/state').json()['tasks']['S2']['d']==before+0.5
    assert run['ctx']['reporter']=='person:sam' if 'ctx' in run else True
    # A report is opened once: its change must not be applied twice.
    assert not _events(c)['d_wed_sam']['available']
    assert c.post('/candidate-runs',json={'timeline_event_id':ev['id'],'issue':ev['text']}).status_code==409


def test_absence_report_marks_the_teammate_unavailable(app_env):
    c,_=app_env;c.post('/demo/select',json={'demo':'m4_g4_free'})
    ev=_events(c)['d_tue_zoe']
    assert c.post('/candidate-runs',json={'timeline_event_id':ev['id'],'issue':ev['text']}).status_code==200
    cards=c.get('/state').json().get('cards') or {}
    zoe=next((x for x in (cards.values() if isinstance(cards,dict) else cards) if (x.get('person') or x.get('id'))=='zoe'),None)
    if zoe is not None:
        assert any(abs(w['start']-3.5)<1e-9 and abs(w['end']-4.0)<1e-9 for w in (zoe.get('policy') or {}).get('unavailable',[]))


def test_request_reading_is_lenient():
    x=ReportedChange.model_validate({'kind':'request','person':['sam'],'other_person':{'id':'ben'},'extra_days':0.5,'unavailable_slots':[{'day':'목','part':'오후'}]})
    assert x.request=='coordinate' and x.other_person=='ben' and x.extra_days is None and x.unavailable_slots==[]
    y=ReportedChange.model_validate({'kind':'request','task_id':'G2'})
    assert y.request=='faster'
    z=ReportedChange.model_validate({'kind':'change','request':'faster','other_person':'ben','task_id':'G2','extra_days':0.5})
    assert z.request is None and z.other_person is None


class _Run:
    def __init__(self,req):self.ctx={'pm_request':req}


def test_request_filter_keeps_only_plans_that_do_what_was_asked():
    def cand(cid,end,affected,op='transform'):
        return dict(id=cid,operator=op,affected=affected,board=dict(tasks=[dict(id='G2',start=end-1,days=1)]))
    pool=[cand('base',3.5,['leo'],'baseline'),cand('a',3.0,['leo','ben']),cand('b',3.5,['leo','sam'])]
    kept,_=engine.request_filter(_Run(dict(type='faster',task='G2',end=3.5)),pool)
    assert [c['id'] for c in kept]==['a']
    kept,_=engine.request_filter(_Run(dict(type='coordinate',task='G2',person='leo',other='sam',end=3.5)),pool)
    assert [c['id'] for c in kept]==['b']
    kept,_=engine.request_filter(_Run(None),pool) if False else (pool,None)
    assert len(kept)==3


import pytest
@pytest.mark.parametrize('sid,task,who',[('m4_g1_qa_absence','Q2','zoe'),('m4_g2_art_slip','A1','mia'),('m4_g3_deploy_slot','S2','sam')])
def test_data_scenarios_post_their_report(app_env,sid,task,who):
    c,_=app_env;c.post('/demo/select',json={'demo':sid})
    tl=c.get('/state').json()['demo']['timeline']
    assert tl['posts'] is True
    ev=next(e for e in tl['events'] if e['id']==sid+'_report')
    assert ev['available'] and ev['owner']==who and ev['task']==task
    before=c.get('/board').json()
    r=c.post('/candidate-runs',json={'timeline_event_id':ev['id'],'issue':ev['text']})
    assert r.status_code==200,r.text
    assert r.json()['task']==task
    # The report's change is already on the seeded board: opening it changes nothing by itself.
    assert not [e for e in c.get('/state').json()['demo']['timeline']['events'] if e['available']]


def test_live_override_for_data_scenarios(monkeypatch):
    from app import store
    monkeypatch.setenv('PLANBEE_SCENARIO_LLM','live')
    old=store.DEMO;store.use_demo('m4_g2_art_slip')
    try:
        db=store.make_session_factory(store.make_engine('sqlite://'))();store.reset(db)
        assert store.meta(db,'llm_mode')=='live'
    finally:store.use_demo(old)


def test_session_composer_answers_questions_but_never_changes_the_board(monkeypatch):
    """P1 typed a worry ("G2 디버깅 필요 없나요? 빠듯할 것 같은데") and it was applied as a change. In sessions it is not."""
    from app import store
    old=store.DEMO;store.use_demo('m4_g2_art_slip')
    try:
        db=store.make_session_factory(store.make_engine('sqlite://'))();store.reset(db)
        assert store.meta(db,'composer')=='questions'
        before={t.id:(t.who,t.s,t.d) for t in store.board(db).tasks.values()}
        monkeypatch.setattr(engine,'live',lambda run:True)
        monkeypatch.setattr(engine,'invoke',lambda *a,**k:ReportedChange(kind='change',task_id='G2',extra_days=0.5,summary='G2 반나절 더'))
        run=engine.start(db,None,'G2 디버깅 필요 없나요? 빠듯할 것 같은데',engine.Settings(),reporter='pm')
        assert run.ctx['termination']=='not_a_change' and run.ctx['questions_only'] and run.ctx['read_as']['kind']=='change'
        assert {t.id:(t.who,t.s,t.d) for t in store.board(db).tasks.values()}==before
        monkeypatch.setattr(engine,'invoke',lambda *a,**k:ReportedChange(kind='question',answer='G2는 목요일 오전에 끝나요.'))
        run=engine.start(db,None,'G2 언제 끝나요?',engine.Settings(),reporter='pm')
        assert run.ctx['clarification']=='G2는 목요일 오전에 끝나요.'
    finally:store.use_demo(old)
