/* DPM5 user sessions: what the participant does on screen goes to the session log (/session/events),
   next to the server's own record of each report. Nothing here changes how the app works.
   Facilitator panel (start a participant, download JSON / CSV): open the page once with ?facilitator=1
   (remembered on this browser, ?facilitator=0 forgets it), or press Ctrl+Shift+L. */
(function(){
  'use strict';
  var BLANK=/\[[^\]\n]{1,24}\]/;
  var params=new URLSearchParams(location.search);
  try{if(params.get('facilitator')==='1')localStorage.setItem('pb-facilitator','1');if(params.get('facilitator')==='0')localStorage.removeItem('pb-facilitator');}catch(err){}
  function facilitator(){try{return localStorage.getItem('pb-facilitator')==='1';}catch(err){return false;}}
  var client=Math.random().toString(36).slice(2,8);
  function lang(){return document.documentElement.lang==='en'?'en':'ko';}
  function t(ko,en){return lang()==='en'?en:ko;}
  function text(el,n){return ((el&&(el.innerText||el.textContent))||'').replace(/\s+/g,' ').trim().slice(0,n||160);}
  function input(){return document.getElementById('change-input');}

  /* ---------- queue ---------- */
  var queue=[],timer=0;
  function push(type,data,source){
    var d=Object.assign({},data||{});d.client=client;if(facilitator())d.facilitator=true;
    queue.push({type:type,source:source||'ui',at:new Date().toISOString(),data:d});
    if(queue.length>=40)flush();else if(!timer)timer=setTimeout(flush,2000);}
  function flush(leaving){
    clearTimeout(timer);timer=0;if(!queue.length)return Promise.resolve();
    var batch=queue.splice(0,200);
    return fetch('/session/events',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({events:batch}),keepalive:!!leaving,cache:'no-store'})
      .then(function(r){if(!r.ok)throw new Error(String(r.status));})
      .catch(function(){if(!leaving)queue=batch.concat(queue).slice(-400);});}
  window.PlanBeeSession={log:push,flush:flush};

  /* ---------- how the sentence was made ---------- */
  var draft={ways:{},template:null,example:null};
  function mark(way){draft.ways[way]=true;}
  document.addEventListener('click',function(e){
    var el=e.target;
    var tpl=el.closest('#sugg .tpl');if(tpl){draft.template=text(tpl,40);mark('template');push('template',{name:draft.template});return;}
    var choice=el.closest('#blank-pick button[data-choice]');if(choice){mark('blank_pick');push('blank_pick',{blank:text(document.querySelector('#blank-pick .sl'),30),choice:text(choice,60)});return;}
    var sel=el.closest('#feed [data-select]');if(sel){if(sel.dataset.select)push('plan_decide',{candidate:sel.dataset.select,label:text(sel,60)});return;}
    if(el.closest('[data-stop-run]')){push('stop');return;}
    if(el.closest('#revert')){push('revert_click');return;}
    if(el.closest('#reset')){push('reset_click');return;}
    if(el.closest('.chat-toggle')||el.closest('.chat-reopen')){push('chat_toggle');return;}
    if(el.closest('#help-open')){push('help_open');return;}
    if(el.closest('#next-day')||el.closest('#previous-day')){push('day_change',{dir:el.closest('#next-day')?'next':'previous'});return;}
    var pm=el.closest('#feed [data-pm-action]');if(pm){push('pm_action',{action:pm.dataset.pmAction});return;}
    var tile=el.closest('#lanes .tile');if(tile){push('task_open',{task:tile.dataset.id||tile.dataset.task||text(tile,40)});return;}
    var who=el.closest('#lanes .who');if(who){push('person_open',{person:text(who,30)});return;}
    // rounds, evidence and other folded parts: only what the person opens or closes (re-renders don't count)
    var sum=el.closest('#feed summary');if(sum){var det=sum.parentElement;setTimeout(function(){push(det.open?'details_open':'details_close',{summary:text(sum,80)});},0);return;}
    var b=el.closest('#feed button');if(b&&!b.closest('fieldset.opts'))push('feed_click',{label:text(b,60)});
  },true);
  document.addEventListener('keydown',function(e){
    if(e.key!=='Tab'||e.target!==input())return;var before=input().value;
    setTimeout(function(){var v=input().value;if(v!==before&&!BLANK.test(before)&&!BLANK.test(v)){draft.example=v;mark('example');push('example',{text:v.slice(0,300)});}},0);
  },true);
  document.addEventListener('input',function(e){
    if(e.target!==input())return;if(!draft.ways.typed&&e.inputType&&/^insert(Text|CompositionText|FromPaste)$/.test(e.inputType)){mark('typed');push('typing_start');}
  },true);
  document.addEventListener('submit',function(e){
    if(!e.target||e.target.id!=='form'||!input())return;var v=input().value;
    push('send',{text:v.slice(0,1000),ways:Object.keys(draft.ways),template:draft.template,example_used:!!draft.example&&v===draft.example,blanks_left:BLANK.test(v)});
    if(v.trim()&&!BLANK.test(v))draft={ways:{},template:null,example:null};
  },true);
  document.addEventListener('change',function(e){
    var r=e.target;if(r&&r.type==='radio'&&r.closest('#feed fieldset.opts'))push('plan_preview',{value:r.value,label:text(r.closest('label')||r.parentElement,80)});
  },true);

  /* ---------- page ---------- */
  push('page_load',{lang:lang(),path:location.pathname+location.search,w:innerWidth,h:innerHeight,ua:navigator.userAgent.slice(0,160)});
  new MutationObserver(function(){push('language',{lang:lang()});}).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
  window.addEventListener('planbee:tutorial',function(e){var d=Object.assign({},e.detail||{}),type=d.type;delete d.type;push(type,d,'tutorial');});
  window.addEventListener('error',function(e){push('ui_error',{message:String(e.message||'').slice(0,200),file:String(e.filename||'').split('/').pop(),line:e.lineno,stack:String(e.error&&e.error.stack||'').slice(0,600)});});
  window.addEventListener('unhandledrejection',function(e){push('ui_error',{message:String((e.reason&&e.reason.message)||e.reason||'').slice(0,200)});});
  document.addEventListener('visibilitychange',function(){push(document.hidden?'page_hidden':'page_visible');if(document.hidden)flush(true);});
  window.addEventListener('pagehide',function(){flush(true);});

  /* ---------- facilitator panel ---------- */
  var css=document.createElement('style');
  css.textContent='#session-panel{max-width:460px;width:calc(100vw - 40px);border:1px solid var(--line);border-radius:14px;background:var(--panel);color:var(--ink);padding:18px 18px 14px}'+
    '#session-panel::backdrop{background:rgba(0,0,0,.45)}#session-panel h3{margin:0 0 4px;font-size:16px}#session-panel .sp-now{font-size:12px;color:var(--muted);margin:0 0 12px;line-height:1.6}'+
    '#session-panel .sp-row{display:flex;gap:8px;align-items:center;margin:8px 0;flex-wrap:wrap}#session-panel input[type=text]{flex:1;min-width:120px;padding:7px 9px;border-radius:8px;border:1px solid var(--line);background:var(--tile);color:var(--ink);font:inherit}'+
    '#session-panel label{font-size:12px;color:var(--muted);display:flex;gap:6px;align-items:center}#session-panel .sp-past{font-size:12px;max-height:120px;overflow:auto;margin:10px 0 0;padding:8px 0 0;border-top:1px solid var(--line)}'+
    '#session-panel .sp-past a{color:var(--ink)}#session-panel .sp-foot{display:flex;justify-content:flex-end;margin-top:12px}#session-panel .sp-msg{font-size:12px;min-height:16px;color:var(--muted)}';
  document.head.append(css);
  function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  var dlg=null;
  function getJSON(path,body){return fetch(path,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store'})
    .then(function(r){if(!r.ok)throw new Error(String(r.status));return r.json();});}
  function freshScreen(){try{sessionStorage.removeItem('pb-tutorial-asked');sessionStorage.removeItem('pb-lang-chosen');Object.keys(localStorage).forEach(function(k){if(/^pb-example-/.test(k))localStorage.removeItem(k);});}catch(err){}}
  async function openPanel(gate){
    await flush();
    var info=await getJSON('/session').catch(function(){return null;});
    if(!dlg){dlg=document.createElement('dialog');dlg.id='session-panel';dlg.setAttribute('data-no-translate','');document.body.append(dlg);
      dlg.addEventListener('cancel',function(e){if(dlg.dataset.gate==='1')e.preventDefault();});}
    var s=(info&&info.session)||{},named=!!(s.id&&!s.auto);dlg.dataset.gate=gate?'1':'';
    var past=((info&&info.sessions)||[]).filter(function(x){return x.id!==s.id;}).reverse().map(function(x){
      return '<div>'+esc(x.participant||t('(참가자 없음)','(no participant)'))+' · '+esc((x.started_at||'').slice(5,16).replace('T',' '))+(x.ended_at?'':' · '+esc(t('끝내지 않음','not ended')))+
        ' · <a href="/session/export?format=json&id='+encodeURIComponent(x.id)+'">JSON</a> · <a href="/session/export?format=csv&id='+encodeURIComponent(x.id)+'">CSV</a></div>';}).join('');
    dlg.innerHTML='<h3>'+esc(gate?t('참가자 세션','Participant session'):named?t('세션 기록 (진행자용)','Session log (facilitator)'):t('참가자 세션 시작','Start a participant session'))+'</h3>'+
      (gate&&named?'<div class="sp-row"><button type="button" class="btn sm" data-sp-continue>'+esc(t(s.participant+' 세션 이어서 하기','Continue '+s.participant+'\'s session'))+'</button></div>':'')+
      (named?'<p class="sp-now">'+esc(t('지금 참가자','Participant'))+': <b>'+esc(s.participant)+'</b> · '+esc((s.started_at||'').slice(11,16))+' '+esc(t('시작','started'))+' · '+esc(t('이벤트','events'))+' '+(info?info.events:'?')+'<br>'+esc(t('폴더','Folder'))+': <code>runs/sessions/'+esc(s.id)+'/</code></p>'+
        '<div class="sp-row"><button type="button" class="btn sm go" data-sp-end>'+esc(t('세션 끝내기 · 저장','End session · save'))+'</button><a class="btn sm" href="/session/export?format=json" data-sp-dl>JSON</a><a class="btn sm" href="/session/export?format=csv" data-sp-dl>CSV</a></div>'
       :'<p class="sp-now">'+esc(t('참가자 번호를 넣어야 기록이 그 참가자 폴더에 따로 쌓여요. 지금은 어느 참가자에게도 속하지 않은 기록이에요.','Enter the participant id so the log goes to their own folder. Right now nothing is assigned to a participant.'))+'</p>')+
      '<div class="sp-row"><input type="text" id="sp-participant" placeholder="'+esc(named?t('다음 참가자 번호 (예: P3)','Next participant (e.g. P3)'):t('참가자 번호 (예: P1)','Participant id (e.g. P1)'))+'" maxlength="40"><input type="text" id="sp-note" placeholder="'+esc(t('메모 (선택)','Note (optional)'))+'" maxlength="400"></div>'+
      '<div class="sp-row"><label><input type="checkbox" id="sp-reset" checked>'+esc(t('보드를 처음 상태로','Reset the board'))+'</label><label><input type="checkbox" id="sp-fresh" checked>'+esc(t('언어·튜토리얼 안내부터','Language and tutorial prompts again'))+'</label></div>'+
      '<div class="sp-row"><button type="button" class="btn sm'+(named&&!gate?'':' go')+'" data-sp-start>'+esc(named?t('이 세션 끝내고 다음 참가자 시작','End this one and start the next'):t('세션 시작','Start session'))+'</button><span class="sp-msg"></span></div>'+
      '<div class="sp-past">'+(past||esc(t('지난 세션 없음','No earlier sessions')))+'</div>'+
      '<div class="sp-row"><a class="btn sm" href="/front/sessions.html" target="_blank" rel="noopener">'+esc(t('전체 목록 · 관리 열기','Open the full list'))+'</a></div>'+
      (dlg.dataset.gate?'':'<div class="sp-foot"><button type="button" class="btn sm" data-sp-close>'+esc(t('닫기','Close'))+'</button></div>');
    var msg=dlg.querySelector('.sp-msg');
    var close=dlg.querySelector('[data-sp-close]');if(close)close.onclick=function(){dlg.close();};
    var cont=dlg.querySelector('[data-sp-continue]');if(cont)cont.onclick=function(){push('session_continue',{participant:s.participant});dlg.dataset.gate='';dlg.close();};
    dlg.querySelectorAll('[data-sp-dl]').forEach(function(a){a.addEventListener('click',function(){push('log_download',{format:/csv/.test(a.href)?'csv':'json'});flush();});});
    var endBtn=dlg.querySelector('[data-sp-end]');
    if(endBtn)endBtn.onclick=async function(){
      if(!window.confirm(t(s.participant+' 세션을 끝내고 폴더에 JSON·CSV를 저장할까요? 보드도 처음 상태로 돌아가요.','End '+s.participant+'\'s session and save JSON and CSV to its folder? The board is reset too.')))return;
      await flush();endBtn.disabled=true;
      try{var r=await getJSON('/session/end',{reset:true});freshScreen();
        window.alert(t('저장했어요: ','Saved: ')+r.folder+'\n'+t('보고 ','reports ')+r.summary.reports+' · '+t('실패 ','failed ')+r.summary.failed);
        location.href=location.pathname;}
      catch(err){msg.textContent=t('끝내지 못했어요: ','Could not end: ')+err.message;endBtn.disabled=false;}};
    dlg.querySelector('[data-sp-start]').onclick=async function(){
      var who=dlg.querySelector('#sp-participant').value.trim();
      if(!who){msg.textContent=t('참가자 번호를 적어 주세요.','Enter a participant id.');dlg.querySelector('#sp-participant').focus();return;}
      if(named&&!window.confirm(t(s.participant+' 세션을 끝내고(폴더에 저장) '+who+' 세션을 시작할까요?','End '+s.participant+'\'s session (saved to its folder) and start '+who+'?')))return;
      await flush();
      try{await getJSON('/session/start',{participant:who,note:dlg.querySelector('#sp-note').value.trim(),reset:dlg.querySelector('#sp-reset').checked});}
      catch(err){msg.textContent=t('시작하지 못했어요: ','Could not start: ')+err.message;return;}
      if(dlg.querySelector('#sp-fresh').checked)freshScreen();
      try{sessionStorage.setItem('pb-session-started','1');}catch(err){}
      location.href=location.pathname;};
    if(!dlg.open)dlg.showModal();
    setTimeout(function(){var f=dlg.querySelector('#sp-participant');if(f&&!named)f.focus();},50);}
  function addButton(){
    if(!facilitator()||document.getElementById('session-open'))return;var help=document.getElementById('help-open');if(!help)return;
    var b=document.createElement('button');b.className='btn sm';b.type='button';b.id='session-open';b.innerHTML='<span class="i-ko">세션 기록</span><span class="i-en">Session log</span>';
    help.before(b);b.addEventListener('click',function(){openPanel(false);});}
  addButton();
  // On the facilitator's browser the participant box opens every time the page opens (except right after starting a session):
  // type the next participant, or continue the current one after an accidental reload.
  if(facilitator()){var just=false;try{just=sessionStorage.getItem('pb-session-started')==='1';sessionStorage.removeItem('pb-session-started');}catch(err){}
    if(!just)setTimeout(function(){openPanel(true);},600);}
  document.addEventListener('keydown',function(e){if(e.ctrlKey&&e.shiftKey&&(e.key==='L'||e.key==='l')){e.preventDefault();openPanel(false);}});
  window.PlanBeeSession.panel=openPanel;
})();
