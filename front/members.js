/* Projects and personal views.
   Entry: language → pick a project (one scenario = one milestone) → choose who you are (PM or a teammate).
   A teammate sees the same board and conversation, cannot make the PM's final decision, and gets a
   "My delegation card" tab to set the rules their proxy negotiates by (PUT /people/{id}/card, owner only).
   Re-open with the Project / Role buttons in the top bar. Loaded after planbee-app.js, before tutorial.js. */
(function(){
  'use strict';
  var app=window.PlanBeeApp||{};
  function lang(){return document.documentElement.lang==='en'?'en':'ko';}
  function t(ko,en){return lang()==='en'?en:ko;}
  function $(s,r){return (r||document).querySelector(s);}
  function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  function role(){return app.getRole?app.getRole():'pm';}
  function me(){var r=role();return r.indexOf('person:')===0?r.slice(7):null;}
  function st(){return app.getState?app.getState():null;}
  function person(id){var s=st();return s&&s.people.find(function(p){return p.id===id;});}
  function num(x){return Number(Number(x||0).toFixed(1));}
  function days(x){x=num(x);return lang()==='en'?x+(x===1?' day':' days'):x+'일';}
  function sget(k){try{return sessionStorage.getItem(k);}catch(e){return null;}}
  function sset(k,v){try{sessionStorage.setItem(k,v);}catch(e){}}

  async function call(path,body,method){
    var res=await fetch(path,{method:method||(body===undefined?'GET':'POST'),cache:'no-store',headers:{'Content-Type':'application/json','X-Planbee-Role':role()},body:body===undefined?undefined:JSON.stringify(body)});
    if(!res.ok){var msg=res.statusText;try{var j=await res.json();msg=typeof j.detail==='string'?j.detail:(j.detail&&j.detail.message)||JSON.stringify(j.detail);}catch(e){}throw new Error(msg);}
    return res.json();
  }
  function whenState(fn){var t0=Date.now();(function wait(){if(st()||Date.now()-t0>60000)fn();else setTimeout(wait,150);})();}
  function afterLanguageGate(fn){
    if(!document.getElementById('lang-gate')){fn();return;}
    var mo=new MutationObserver(function(){if(!document.getElementById('lang-gate')){mo.disconnect();fn();}});mo.observe(document.body,{childList:true});
  }

  /* ---------- project + role picker ---------- */
  var GROUPS=[['current',function(){return t('진행 중인 프로젝트','Active project');}],['test',function(){return t('테스트 시나리오','Test scenarios');}],['archived',function(){return t('이전 버전 시나리오','Earlier scenarios');}]];
  var gate=null,list=null,picked=null;
  function openGate(step,firstEntry){
    if(gate){gate.close();gate.remove();}
    gate=document.createElement('dialog');gate.className='pj-gate';gate.setAttribute('data-no-translate','');gate.setAttribute('aria-labelledby','pj-t');
    gate.innerHTML='<div class="pj-in"><div class="pj-body"><p class="pj-loading">'+esc(t('프로젝트를 불러오는 중…','Loading projects…'))+'</p></div></div>';
    document.body.append(gate);gate._first=!!firstEntry;
    gate.addEventListener('cancel',function(e){if(gate._first)e.preventDefault();});
    gate.addEventListener('click',onGateClick);
    gate.showModal();
    call('/projects').then(function(data){list=data;picked=picked||data.current;if(step==='role')paintRoles();else paintProjects();})
      .catch(function(err){$('.pj-body',gate).innerHTML='<p class="pj-error">'+esc(t('프로젝트 목록을 불러오지 못했어요: ','Could not load projects: ')+err.message)+'</p>';});
  }
  function head(title,sub,back){
    return '<header class="pj-head">'+(back?'<button type="button" class="pj-back" data-pj="back" aria-label="'+esc(t('뒤로','Back'))+'">←</button>':'<img src="/front/planbee-logo.png" alt="" width="40" height="40">')+
      '<div><h2 id="pj-t">'+esc(title)+'</h2><p>'+esc(sub)+'</p></div>'+(gate._first?'':'<button type="button" class="pj-close" data-pj="close" aria-label="'+esc(t('닫기','Close'))+'">×</button>')+'</header>';
  }
  function paintProjects(){
    var html=head(t('어느 프로젝트로 들어갈까요?','Which project?'),t('프로젝트마다 마일스톤 하나를 팀이 함께 맞춰 가요.','Each project is one milestone the team delivers together.'));
    GROUPS.forEach(function(g){
      var items=list.projects.filter(function(p){return p.group===g[0];});if(!items.length)return;
      html+='<section class="pj-group"><h3>'+esc(g[1]())+'</h3><div class="pj-grid">'+items.map(projectCard).join('')+'</div></section>';
    });
    $('.pj-body',gate).innerHTML=html;
    var cur=gate.querySelector('.pj-card.is-current')||gate.querySelector('.pj-card');if(cur)cur.focus();
  }
  function projectCard(p){
    var badges=[];
    if(p.id===list.current)badges.push('<i class="b-cur">'+esc(t('현재','Current'))+'</i>');
    if(p.free_input)badges.push('<i class="b-live">'+esc(t('실제 LLM','Live model'))+'</i>');
    if(!p.english&&lang()==='en')badges.push('<i>'+esc('Korean only')+'</i>');
    return '<button type="button" class="pj-card'+(p.id===list.current?' is-current':'')+'" data-project="'+esc(p.id)+'">'+
      '<span class="pj-badges">'+badges.join('')+'</span><b>'+esc(p.title)+'</b><span class="pj-sum">'+esc(p.summary)+'</span>'+
      '<span class="pj-meta"><span><em>'+esc(t('마일스톤','Milestone'))+'</em>'+esc(p.deadline||'—')+'</span><span><em>'+esc(t('팀','Team'))+'</em>'+esc(p.people.map(function(x){return x.name;}).join(', '))+'</span><span><em>'+esc(t('업무','Tasks'))+'</em>'+p.tasks+'</span></span></button>';
  }
  function paintRoles(){
    var p=list.projects.find(function(x){return x.id===picked;})||list.projects[0];picked=p.id;
    var cur=role();
    var html=head(t('누구로 들어갈까요?','Who are you?'),p.title+' · '+t('마일스톤 ','milestone ')+(p.deadline||'—'),true);
    html+='<div class="role-grid"><button type="button" class="role-card is-pm'+(cur==='pm'?' is-current':'')+'" data-role="pm"><span class="role-av pm">PM</span><b>PM</b><span>'+esc(t('이슈를 보내고, 팀이 올린 계획 중 최종 결정을 해요.','Send issues and make the final choice among the team’s plans.'))+'</span></button>'+
      p.people.map(function(x){var r='person:'+x.id;return '<button type="button" class="role-card'+(cur===r&&p.id===list.current?' is-current':'')+'" data-role="'+esc(r)+'"><span class="role-av">'+esc(x.name.slice(0,1))+'</span><b>'+esc(x.name)+'</b><span>'+esc(x.role)+' · '+esc(t('내 위임카드를 정하고, 내 일정 변동을 알려요.','Set my delegation card and report my own changes.'))+'</span></button>';}).join('')+'</div>';
    if(list.active_run&&p.id!==list.current)html+='<p class="pj-warn">'+esc(t('지금 프로젝트에 진행 중인 협상이 있어요. 다른 프로젝트로 들어가면 그 협상은 끝나고 적용되지 않은 계획은 사라져요.','The current project has a negotiation in progress. Entering another project ends it and drops plans not yet applied.'))+'</p>';
    else if(p.id!==list.current)html+='<p class="pj-note">'+esc(t('프로젝트를 바꾸면 그 프로젝트의 처음 보드에서 시작해요.','Switching projects starts from that project’s initial board.'))+'</p>';
    $('.pj-body',gate).innerHTML=html;
    var f=gate.querySelector('.role-card.is-current')||gate.querySelector('.role-card');if(f)f.focus();
  }
  function onGateClick(e){
    var b=e.target.closest('button');if(!b||b.disabled)return;
    if(b.dataset.pj==='close'){gate.close();gate.remove();gate=null;return;}
    if(b.dataset.pj==='back'){paintProjects();return;}
    if(b.dataset.project){picked=b.dataset.project;paintRoles();return;}
    if(b.dataset.role)enter(picked,b.dataset.role,b);
  }
  async function enter(id,r,button){
    var switching=id!==list.current;
    if(switching&&list.active_run&&!window.confirm(t('진행 중인 협상을 끝내고 다른 프로젝트로 들어갈까요?','End the negotiation in progress and enter the other project?')))return;
    gate.querySelectorAll('button').forEach(function(x){x.disabled=true;});button.classList.add('loading');
    try{if(switching)await app.selectProject(id,!!list.active_run);}
    catch(err){gate.querySelectorAll('button').forEach(function(x){x.disabled=false;});button.classList.remove('loading');window.alert(err.message);return;}
    app.setRole(r);sset('pb-entry','1');
    var first=gate._first,proj=list.projects.find(function(x){return x.id===id;})||{};
    gate.close();gate.remove();gate=null;
    sync();
    if(first||switching)document.dispatchEvent(new CustomEvent('pb-entry-done',{detail:{role:r,project:id,templates:!!proj.templates}}));
    if(r!=='pm')showCardTab(true);
  }

  /* ---------- top bar: project + role ---------- */
  function topBar(){
    var tools=$('.backend-tools');if(!tools||$('#project-open'))return;
    var wrap=document.createElement('div');wrap.className='pj-bar';
    wrap.innerHTML='<button type="button" class="btn sm pj-chip" id="project-open"></button><button type="button" class="btn sm role-chip" id="role-open"></button>';
    tools.prepend(wrap);
    $('#project-open').addEventListener('click',function(){openGate('projects',false);});
    $('#role-open').addEventListener('click',function(){picked=null;openGate('role',false);});
  }
  function sync(){
    topBar();var s=st();if(!s)return;
    var r=role(),p=me()&&person(me());
    document.body.dataset.role=r==='pm'?'pm':'member';
    var pc=$('#project-open'),rc=$('#role-open');
    if(pc)pc.innerHTML='<span class="k">'+esc(t('프로젝트','Project'))+'</span>'+esc(s.demo.title);
    if(rc)rc.innerHTML='<span class="k">'+esc(t('나','Me'))+'</span>'+esc(p?p.name+' · '+p.role:'PM');
    memberChrome();
  }

  /* ---------- member view: tabs + delegation card ---------- */
  var tab='card',dirty=false,draft=null,form=null;
  function memberChrome(){
    var panel=$('#chat-panel');if(!panel)return;var head=$('.pane-h',panel),tabs=$('#member-tabs');
    if(!me()){if(tabs)tabs.remove();var cp=$('#card-panel');if(cp)cp.remove();panel.classList.remove('show-card');form=null;return;}
    if(!tabs){tabs=document.createElement('div');tabs.id='member-tabs';tabs.className='member-tabs';tabs.setAttribute('role','tablist');head.insertBefore(tabs,head.querySelector('button'));
      tabs.addEventListener('click',function(e){var b=e.target.closest('[data-tab]');if(b)showCardTab(b.dataset.tab==='card');});}
    tabs.innerHTML='<button type="button" role="tab" data-tab="talk" aria-selected="'+(tab!=='card')+'">'+esc(t('팀 협의','Team talk'))+'</button><button type="button" role="tab" data-tab="card" aria-selected="'+(tab==='card')+'">'+esc(t('내 위임카드','My card'))+'</button>';
    var cp=$('#card-panel');if(!cp){cp=document.createElement('div');cp.id='card-panel';cp.className='card-panel';head.after(cp);cp.addEventListener('click',onCardClick);cp.addEventListener('input',onCardInput);cp.addEventListener('change',onCardInput);}
    panel.classList.toggle('show-card',tab==='card');
    if(!dirty||!form||form.who!==me())paintCard();else paintStatus();
  }
  function showCardTab(on){tab=on?'card':'talk';memberChrome();}
  function cardOf(id){var s=st();return s&&(s.cards||[]).find(function(c){return c.who===id;});}
  function freshForm(){var c=cardOf(me())||{};return {who:me(),auto_days:num(c.auto_days),wait_days:num(c.wait_days),gives_help:c.gives_help!==false,refuse_tags:(c.refuse_tags||[]).slice(),note:c.note||''};}
  function tagChoices(){
    var s=st(),own=me(),seen={},out=[];
    Object.values(s.tasks).forEach(function(x){if(x.cut||x.kind==='milestone'||x.kind==='done'||!x.tag||x.who===own||seen[x.tag])return;seen[x.tag]=1;out.push({tag:x.tag,label:x.title,who:(person(x.who)||{}).name||x.who});});
    (form.refuse_tags||[]).forEach(function(tg){if(!seen[tg]){seen[tg]=1;out.push({tag:tg,label:tg,who:''});}});
    return out;
  }
  function policyState(c){var p=(c&&c.policy)||{};if(p.needs_review)return 'review';if(p.approved&&p.source_note===c.note)return 'approved';return 'plain';}
  function paintCard(){
    var cp=$('#card-panel');if(!cp)return;var p=person(me()),c=cardOf(me());if(!p||!c){cp.innerHTML='';return;}
    form=freshForm();dirty=false;draft=null;
    var html='<div class="cp-head"><span class="role-av">'+esc(p.name.slice(0,1))+'</span><div><h3>'+esc(t(p.name+'의 위임카드',p.name+'’s delegation card'))+'</h3><p>'+esc(t('내 프록시가 협상할 때 따르는 기준이에요. PM이나 다른 팀원은 바꿀 수 없어요.','The rules my proxy negotiates by. The PM and other teammates can’t change them.'))+'</p></div></div>'+
      '<div class="cp-status" id="cp-status"></div>'+
      field(t('자동 수락 한도','Auto-accept limit'),t('추가로 받는 일이 이만큼까지면 내 확인 없이 프록시가 수락해요.','My proxy accepts extra work up to this amount without asking me.'),stepper('auto_days'))+
      field(t('지연 허용','Delay tolerance'),t('내가 받기로 한 결과물이 이만큼 늦어져도 프록시가 수락해요.','My proxy accepts a hand-off arriving this late without asking me.'),stepper('wait_days'))+
      field(t('도움 주기','Helping others'),t('끄면 다른 팀원 일을 나눠 맡자는 요청을 프록시가 거절해요.','Off: my proxy declines requests to take part of a teammate’s work.'),'<label class="cp-toggle"><input type="checkbox" data-f="gives_help"'+(form.gives_help?' checked':'')+'><span>'+esc(t('다른 팀원의 일을 도울 수 있어요','I can help teammates'))+'</span></label>')+
      field(t('받지 않을 업무','Never take'),t('선택한 업무는 프록시가 항상 거절해요.','My proxy always declines the selected tasks.'),'<div class="cp-tags">'+tagChoices().map(function(x){var on=form.refuse_tags.indexOf(x.tag)>=0;return '<button type="button" class="cp-tag'+(on?' on':'')+'" data-tag="'+esc(x.tag)+'" aria-pressed="'+on+'">'+esc(x.label)+(x.who?'<small>'+esc(x.who)+'</small>':'')+'</button>';}).join('')+'</div>')+
      field(t('메모','Note'),t('자유롭게 적는 사정이나 선호예요. 바꾸면 해석을 승인하기 전까지 프록시가 관련 요청마다 내 확인을 받아요.','Free-form situation or preferences. After a change, my proxy asks me on related requests until I approve its reading.'),'<textarea data-f="note" rows="4">'+esc(form.note)+'</textarea><div class="cp-row"><button type="button" class="btn sm" data-act="interpret">'+esc(t('메모 해석 받기','Interpret note'))+'</button><span class="cp-hint" id="cp-interp-hint"></span></div><div id="cp-draft"></div>')+
      profile(p)+
      '<div class="cp-foot"><span id="cp-save-state"></span><button type="button" class="btn sm" data-act="revert">'+esc(t('되돌리기','Revert'))+'</button><button type="button" class="btn go sm" data-act="save">'+esc(t('저장','Save'))+'</button></div>';
    cp.innerHTML=html;paintStatus();
  }
  function field(label,hint,control){return '<section class="cp-field"><h4>'+esc(label)+'</h4><p>'+esc(hint)+'</p>'+control+'</section>';}
  function stepper(k){return '<div class="cp-stepper"><button type="button" data-step="'+k+'" data-d="-0.5" aria-label="−0.5">−</button><output data-out="'+k+'">'+esc(days(form[k]))+'</output><button type="button" data-step="'+k+'" data-d="0.5" aria-label="+0.5">+</button></div>';}
  function profile(p){
    var skills=Object.keys(p.skills||{}).map(function(k){return k+' '+p.skills[k];}).join(' · '),wants=(p.wants||[]).join(' · ');
    return '<section class="cp-field cp-profile"><h4>'+esc(t('내 정보','About me'))+'</h4><dl><dt>'+esc(t('역할','Role'))+'</dt><dd>'+esc(p.role)+'</dd>'+(skills?'<dt>'+esc(t('스킬','Skills'))+'</dt><dd>'+esc(skills)+'</dd>':'')+(wants?'<dt>'+esc(t('원하는 것','Wants'))+'</dt><dd>'+esc(wants)+'</dd>':'')+'<dt>'+esc(t('이번 주','This week'))+'</dt><dd>'+esc(t('맡은 일 ','Load ')+days(p.load)+' / '+days(p.cap))+'</dd></dl></section>';
  }
  function paintStatus(){
    var el=$('#cp-status');if(!el)return;var c=cardOf(me()),ps=policyState(c);
    el.className='cp-status '+(dirty?'is-dirty':ps==='review'?'is-review':'is-ok');
    el.textContent=dirty?t('저장하지 않은 변경이 있어요.','You have unsaved changes.'):ps==='review'?t('메모가 바뀌었어요. 해석을 승인하기 전까지 프록시가 관련 요청마다 내 확인을 받아요.','Your note changed. Until you approve its reading, your proxy asks you on related requests.'):t('프록시가 이 카드대로 협상하고 있어요.','Your proxy negotiates by this card.');
    var ss=$('#cp-save-state');if(ss&&dirty)ss.textContent='';
  }
  function markDirty(){var c=freshForm();dirty=JSON.stringify(c)!==JSON.stringify(form);paintStatus();}
  function onCardInput(e){var f=e.target.dataset&&e.target.dataset.f;if(!f)return;form[f]=e.target.type==='checkbox'?e.target.checked:e.target.value;if(f==='note'){draft=null;$('#cp-draft').innerHTML='';}markDirty();}
  function onCardClick(e){
    var b=e.target.closest('button');if(!b||b.disabled)return;
    if(b.dataset.step){var k=b.dataset.step;form[k]=Math.max(0,Math.min(5,num(form[k]+Number(b.dataset.d))));$('[data-out="'+k+'"]').textContent=days(form[k]);markDirty();return;}
    if(b.dataset.tag){var i=form.refuse_tags.indexOf(b.dataset.tag);if(i>=0)form.refuse_tags.splice(i,1);else form.refuse_tags.push(b.dataset.tag);b.classList.toggle('on',i<0);b.setAttribute('aria-pressed',String(i<0));markDirty();return;}
    if(b.dataset.act==='revert'){paintCard();return;}
    if(b.dataset.act==='save'){save(b);return;}
    if(b.dataset.act==='interpret'){interpret(b);return;}
    if(b.dataset.act==='approve'){approve(b);}
  }
  async function save(b,extra){
    var c=cardOf(me())||{},body={};
    ['auto_days','wait_days','gives_help','note'].forEach(function(k){if(JSON.stringify(form[k])!==JSON.stringify(k==='gives_help'?c[k]!==false:k==='note'?c[k]||'':num(c[k])))body[k]=form[k];});
    if(JSON.stringify(form.refuse_tags.slice().sort())!==JSON.stringify((c.refuse_tags||[]).slice().sort()))body.refuse_tags=form.refuse_tags;
    if(extra)Object.assign(body,extra);
    if(!Object.keys(body).length){$('#cp-save-state').textContent=t('바뀐 내용이 없어요.','Nothing changed.');return;}
    b.classList.add('loading');b.disabled=true;
    try{await call('/people/'+encodeURIComponent(me())+'/card',body,'PUT');dirty=false;await app.refreshState();paintCard();var s=$('#cp-save-state');if(s)s.textContent=t('저장했어요.','Saved.');}
    catch(err){var s2=$('#cp-save-state');if(s2)s2.textContent=t('저장하지 못했어요: ','Not saved: ')+err.message;}
    finally{b.classList.remove('loading');b.disabled=false;}
  }
  var DK=['월','화','수','목','금'],DE=['Mon','Tue','Wed','Thu','Fri'];
  function dayLabel(x){var w=Math.floor(x/5),d=Math.floor(x%5),half=x%1>=.5;return (lang()==='en'?DE[d]+(half?' PM':' AM'):DK[d]+(half?' 오후':' 오전'))+(w?t(' (+'+w+'주)',' (+'+w+'w)'):'');}
  async function interpret(b){
    var hint=$('#cp-interp-hint'),box=$('#cp-draft');if(!form.note.trim()){hint.textContent=t('먼저 메모를 적어 주세요.','Write a note first.');return;}
    b.classList.add('loading');b.disabled=true;hint.textContent=t('해석하는 중…','Interpreting…');
    try{
      var r=await call('/people/'+encodeURIComponent(me())+'/card/interpret',{note:form.note});draft=r.draft;hint.textContent='';
      var rows=[];
      rows.push('<li>'+esc(t('바쁨: ','Busy: ')+(draft.busy?t('예 · 요청마다 내 확인','yes · ask me each time'):t('아니요','no')))+'</li>');
      if(draft.weekly_limit!=null)rows.push('<li>'+esc(t('주간 한도: ','Weekly limit: ')+days(draft.weekly_limit))+'</li>');
      (draft.unavailable||[]).forEach(function(u){rows.push('<li>'+esc(t('못 하는 시간: ','Unavailable: ')+dayLabel(u.start)+' – '+dayLabel(u.end)+(u.reason?' · '+u.reason:''))+'</li>');});
      var q=draft.questions||[];
      box.innerHTML='<div class="cp-draft"><h5>'+esc(t('프록시가 이해한 내용','How your proxy reads it'))+'</h5><ul>'+rows.join('')+'</ul>'+
        (q.length?'<div class="cp-q"><b>'+esc(t('확인이 필요해요','Needs clarification'))+'</b><ul>'+q.map(function(x){return '<li>'+esc(x)+'</li>';}).join('')+'</ul><p>'+esc(t('메모를 더 분명하게 고친 뒤 다시 해석받아 주세요. 지금은 승인할 수 없어요.','Make the note clearer and interpret again. It can’t be approved yet.'))+'</p></div>':
        '<button type="button" class="btn go sm" data-act="approve">'+esc(t('이 해석으로 승인하고 저장','Approve this reading and save'))+'</button>')+'</div>';
    }catch(err){hint.textContent=t('해석하지 못했어요: ','Could not interpret: ')+err.message;}
    finally{b.classList.remove('loading');b.disabled=false;}
  }
  function approve(b){if(!draft)return;var policy=Object.assign({},draft,{approved:true,source_note:form.note});save(b,{note:form.note,policy:policy});}

  /* ---------- boot ---------- */
  document.addEventListener('pb-drawn',sync);
  document.addEventListener('pb-language',function(){if(st()){dirty=false;sync();}});
  var forced=new URLSearchParams(location.search).get('entry')==='1';
  afterLanguageGate(function(){
    whenState(function(){
      sync();
      if(forced||sget('pb-entry')!=='1')openGate('projects',true);
      else document.dispatchEvent(new CustomEvent('pb-entry-done',{detail:{role:role(),project:(st()||{demo:{}}).demo.id,templates:!!((st()||{demo:{}}).demo.templates||[]).length,resumed:true}}));
    });
  });
  window.PlanBeeProjects={open:function(){openGate('projects',false);},roles:function(){openGate('role',false);}};
})();
