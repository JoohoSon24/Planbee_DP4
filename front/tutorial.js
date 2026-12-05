/* Plan Bee guided tutorial (docs/튜토리얼.pdf).
   On entry (after the language gate) the user chooses whether to take the tutorial. The bee guide then walks
   through the board, the conversation, the composer, an Absence template filled blank by blank, Send, the
   result, and the remaining templates. The explained area is spotlighted; the rest of the screen is dimmed.
   Replay: the "Tutorial" button in the top bar, or open the page with ?tutorial=1. */
(function(){
  'use strict';
  var BEE='/front/planbee-logo.png';
  var BLANK=/\[[^\]\n]{1,24}\]/;
  function lang(){return document.documentElement.lang==='en'?'en':'ko';}
  function t(ko,en){return lang()==='en'?en:ko;}
  function $(s){return document.querySelector(s);}
  function $$(s){return Array.prototype.slice.call(document.querySelectorAll(s));}
  function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  function input(){return document.getElementById('change-input');}
  function templates(){return $$('#sugg .tpl');}
  function absenceButton(){var list=templates();return list.find(function(b){return /부재|Absence/i.test(b.textContent);})||list[0]||null;}
  function members(){return $$('#lanes .who').map(function(b){var n=b.querySelector('b');return ((n||b).textContent||'').trim();}).filter(Boolean);}

  /* ---------- geometry ---------- */
  function rectOf(sel){
    var els=typeof sel==='function'?[].concat(sel()||[]):$$(sel);
    var rs=els.filter(Boolean).map(function(e){return e.getBoundingClientRect();}).filter(function(r){return r.width>0||r.height>0;});
    if(!rs.length)return null;
    var r={left:Math.min.apply(null,rs.map(function(x){return x.left;})),top:Math.min.apply(null,rs.map(function(x){return x.top;})),
           right:Math.max.apply(null,rs.map(function(x){return x.right;})),bottom:Math.max.apply(null,rs.map(function(x){return x.bottom;}))};
    return r;
  }
  function pad(r,p){return r&&{left:r.left-p,top:r.top-p,right:r.right+p,bottom:r.bottom+p};}
  function clampToView(r){var W=innerWidth,H=innerHeight;return r&&{left:Math.max(4,r.left),top:Math.max(4,r.top),right:Math.min(W-4,r.right),bottom:Math.min(H-4,r.bottom)};}

  /* ---------- steps ---------- */
  // action: the step waits for the user to do something inside the spotlight; `done()` reports it.
  var REC={person:/^Ben$/i,task:/(^|\s)B2(\s|·|$)/,first:/^(수 오후|Wed PM)$/,second:/^(목 오후|Thu PM)$/};
  var STEPS=[
    {title:function(){return t('안녕하세요, 안내를 맡은 Bee예요!','Hi, I’m Bee, your guide!');},
     body:function(){var m=members();return t('당신은 '+(m.length?m.join(', ')+' '+m.length+'명으로 이루어진 ':'이 ')+'팀의 PM입니다. 팀원의 일정 변동을 확인하고, 이를 반영한 새 마일스톤을 만들어야 해요. 화면을 하나씩 같이 볼게요.',
       'You are the PM of a team'+(m.length?' of '+m.length+': '+m.join(', '):'')+'. Check your teammates’ schedule changes and build a new milestone plan that reflects them. Let’s go through the screen together.');}},
    {target:'section.board',title:function(){return t('현재 팀의 마일스톤','The team’s current milestones');},
     body:function(){return t('오른쪽 보드는 이번 스프린트의 업무 배치예요. 왼쪽 열은 팀원, 세로선은 현재 시각, 오른쪽 굵은 선은 마감이에요.','The board shows this sprint’s tasks. The left column lists teammates, the thin vertical line is now, and the bold line on the right is the deadline.');},
     marks:[{sel:'#lanes .who',label:function(){return t('팀원','Teammates');},pad:4},
            {sel:'.days .today, #nowl',label:function(){return t('현재','Now');},pad:4},
            {sel:'#demo',label:function(){return t('마감','Deadline');},pad:6}]},
    {target:'#feed',title:function(){return t('에이전트들의 대화 내역','The agents’ conversation');},
     body:function(){return t('이슈를 보내면 여기에서 에이전트들이 협의해요. 보고 → Hive 확인 → Proxy 토론 → PM 선택 순서로 진행되고, 마지막에 PM인 당신이 계획을 골라요.','When you send an issue, the agents negotiate here: Report → Hive check → Proxy discussion → PM choice. At the end you, the PM, choose a plan.');}},
    {target:'.composer',title:function(){return t('입력창','The composer');},
     body:function(){return t('무엇이 바뀌었는지 여기에 적어요. 줄글로 자유롭게 써도 되고, 위쪽 문장 틀을 써도 돼요.','Describe what changed here, in your own words or with the templates above the box.');}},
    {target:function(){return absenceButton();},action:'absence',padding:4,
     title:function(){return t('‘부재’ 문장 틀 고르기','Pick the Absence template');},
     body:function(){return t('‘부재’는 팀원이 맡은 업무를 정해진 시간에 못 하게 된 상황이에요.','Absence is when a teammate can’t do an assigned task at the planned time.');},
     todo:function(){return t('‘부재’ 버튼을 눌러 보세요.','Click the Absence button.');}},
    {target:'.composer',action:'blanks',
     title:function(){return t('빈칸을 하나씩 채우기','Fill the blanks one by one');},
     body:function(){return t('[빈칸]을 누르면 아래에 선택지가 나와요. 하나씩 골라 문장을 완성하세요. ★는 새 마일스톤을 만들어 볼 수 있는 추천 값이에요.','Click a [blank] to see its choices, then pick one at a time. ★ marks suggested values that should produce a new milestone.');},
     rec:function(){return lang()==='en'?['Ben','B2 · Menu screen','Wed PM','Thu PM']:['Ben','수 오후','B2 · 메뉴 화면','목 오후'];},
     todo:function(){return t('모든 [빈칸]을 채우세요.','Fill every [blank].');}},
    {target:'#form .btn.go',action:'send',padding:6,
     title:function(){return t('보내서 협상 시작','Send to start the negotiation');},
     body:function(){return t('문장이 완성됐어요. 보내기를 누르면 에이전트들이 협상을 시작해요.','The sentence is ready. Press Send and the agents start negotiating.');},
     todo:function(){return t('‘보내기’를 누르세요.','Press Send.');}},
    {target:'#chat-panel',action:'pick',padding:4,scrollTo:'#feed fieldset.opts',
     title:function(){return t('후보 중 하나 고르기','Pick one of the plans');},
     body:function(){return t('관련 팀원의 Proxy들이 협의한 뒤 PM이 고를 계획 1~3개가 이 영역에 올라와요. 스크롤해서 후보를 살펴보고, 하나를 눌러 고르세요.','The proxies of the teammates involved negotiate, then 1–3 plans appear here. Scroll through them and click one to select it.');},
     wait:{sel:'#feed fieldset.opts',pending:function(){return t('에이전트들이 협의하고 있어요… 후보가 올라오면 알려 드릴게요. 실제 모델은 몇 분 걸릴 수 있어요.','The agents are negotiating… I’ll tell you when the plans arrive. The live model can take a few minutes.');}},
     todo:function(){return t('후보가 올라왔어요! 후보 하나를 눌러 고르세요.','Plans are ready! Click one to select it.');},
     marks:[{sel:'#feed fieldset.opts',label:function(){return t('여기서 하나 고르기','Pick one here');},pad:4}]},
    {target:'section.board',
     title:function(){return t('보드에서 변경 확인','See the change on the board');},
     body:function(){return t('고른 후보를 미리 보여 주는 화면이에요. 표시된 업무가 바뀌는 부분이고, 점선은 바뀌기 전 위치예요. 아래 ‘후보 미리보기 · 미적용’은 아직 확정 전이라는 뜻이고, 다음 단계에서 결정하면 반영돼요. 다른 후보와 비교하려면 ‘이전’으로 돌아가 다시 고르세요.','This previews the selected plan. Marked tasks are the changes and dashed outlines show where they were. “Preview · not applied” below means it isn’t final yet; it’s applied when you choose it in the next step. To compare, go Back and pick another plan.');},
     wait:{sel:'.tile.chg, .tile.new',pending:function(){return t('이 후보는 보드에서 바뀌는 업무가 없어요.','This plan doesn’t move any task on the board.');},ready:function(){return t('하이라이트된 업무가 바뀌는 부분이에요.','The highlighted tasks are what change.');}},
     marks:[{sel:'.tile.chg, .tile.new',each:true,label:function(){return t('변경','Changed');},pad:3},{sel:'#status',label:function(){return t('아직 미리보기','Preview only');},pad:4}]},
    {target:'#feed .cacts [data-select]',action:'decide',padding:6,scrollTo:'#feed .cacts',
     title:function(){return t('이 안으로 결정하기','Choose this plan');},
     body:function(){return t('마음에 들면 ‘이 안으로 결정’을 누르세요. Hive가 최종 검증한 뒤 보드에 반영해요.','If you’re happy with it, press “Choose this plan”. Hive runs a final check and applies it to the board.');},
     todo:function(){return t('‘이 안으로 결정’을 누르세요.','Press “Choose this plan”.');}},
    {target:'main.app',scrollTo:'#feed .card.okc',place:'#chat-panel',
     title:function(){return t('새 마일스톤이 반영됐어요','The new milestone is applied');},
     body:function(){return t('PM의 결정이 보드에 반영됐어요. 왼쪽에 결과 요약이, 오른쪽 보드에 바뀐 일정이 보여요. 이렇게 팀원의 일정 변동을 반영한 새 마일스톤을 만들었어요!','Your decision is now on the board: the summary is on the left and the updated schedule on the right. You’ve built a new milestone plan from a teammate’s schedule change!');},
     wait:{sel:'#feed .card.okc',pending:function(){return t('Hive가 최종 검증하고 보드에 반영하는 중이에요…','Hive is running the final check and applying the plan…');},ready:function(){return t('보드에 반영 완료!','Applied to the board!');}},
     marks:[{sel:'#feed .card.okc',label:function(){return t('반영 결과','Result');},pad:4},{sel:'#lanes',label:function(){return t('새 마일스톤','New milestones');},pad:2},{sel:'#status',label:function(){return t('반영됨','Applied');},pad:4}]},
    {target:function(){return templates().filter(function(b){return b!==absenceButton();});},padding:5,
     title:function(){return t('다른 문장 틀도 써 보세요','Try the other templates');},
     body:function(){return t('작업량은 일이 더 걸릴 때(일 연장), 휴가는 하루 쉴 때(데이오프), 질문은 일정에 대한 단순 질문이에요. 문장 틀을 하나씩 살펴보며 테스트해 보세요!','Workload: a task takes longer. Day off: someone is out for a day. Question: a simple schedule question. Try each template!');}}
  ];

  /* ---------- tour ---------- */
  var tour=null;
  function start(){
    if(tour)return;
    tour={i:0,done:{},nodes:{},raf:0,scrolled:{},key:''};
    var n=tour.nodes;
    ['top','left','right','bottom','hole'].forEach(function(k){n[k]=document.createElement('div');n[k].className='tut-block'+(k==='hole'?' cover':'');document.body.append(n[k]);});
    n.ring=document.createElement('div');n.ring.className='tut-ring';document.body.append(n.ring);
    n.bubble=document.createElement('div');n.bubble.className='tut-bubble';n.bubble.setAttribute('role','dialog');n.bubble.setAttribute('aria-live','polite');n.bubble.setAttribute('data-no-translate','');document.body.append(n.bubble);
    n.marks=[];
    n.bubble.addEventListener('click',function(e){var b=e.target.closest('[data-tut]');if(!b)return;var a=b.dataset.tut;if(a==='next')go(tour.i+1);else if(a==='prev')go(tour.i-1);else end();});
    document.addEventListener('keydown',onKey,true);
    document.addEventListener('click',onAction,true);
    document.addEventListener('submit',onSubmit,true);document.addEventListener('change',onChange,true);
    pickObserver.observe(document.getElementById('blank-pick')||document.body,{childList:true,subtree:true});
    go(0);loop();
  }
  function end(){
    if(!tour)return;cancelAnimationFrame(tour.raf);
    var n=tour.nodes;['top','left','right','bottom','hole','ring','bubble'].forEach(function(k){n[k].remove();});n.marks.forEach(function(m){m.remove();});(n.each||[]).forEach(function(l){l.forEach(function(m){m.remove();});});
    document.removeEventListener('keydown',onKey,true);document.removeEventListener('click',onAction,true);document.removeEventListener('submit',onSubmit,true);document.removeEventListener('change',onChange,true);
    pickObserver.disconnect();$$('.tut-recommend').forEach(function(b){b.classList.remove('tut-recommend');});
    tour=null;
  }
  function onKey(e){if(e.key==='Escape'){e.preventDefault();end();}}
  function step(){return STEPS[tour.i];}
  function complete(kind){if(!tour||step().action!==kind||tour.done[tour.i])return;tour.done[tour.i]=true;paintBubble();var at=tour.i;setTimeout(function(){if(tour&&tour.i===at)go(at+1);},kind==='blanks'?700:450);}
  function onAction(e){if(!tour)return;var s=step();if(s.action==='absence'&&e.target.closest('#sugg .tpl')===absenceButton())complete('absence');
    var sel=e.target.closest('#feed [data-select]');if(s.action==='decide'&&sel&&sel.dataset.select&&!sel.disabled)complete('decide');
    if(s.action==='send'&&e.target.closest('#form .btn.go')&&input()&&!BLANK.test(input().value)&&input().value.trim())setTimeout(function(){complete('send');},0);}
  function onSubmit(e){if(tour&&e.target&&e.target.id==='form')complete('send');}
  function onChange(e){if(tour&&e.target&&e.target.type==='radio'&&e.target.closest('#feed fieldset.opts'))complete('pick');}

  function go(i){
    if(!tour)return;if(i>=STEPS.length){end();return;}tour.i=Math.max(0,i);
    var s=step(),n=tour.nodes;
    n.marks.forEach(function(m){m.remove();});(n.each||[]).forEach(function(l){l.forEach(function(m){m.remove();});});
    n.marks=(s.marks||[]).map(function(){var m=document.createElement('div');m.className='tut-mark';m.innerHTML='<b></b>';document.body.append(m);return m;});
    n.each=(s.marks||[]).map(function(){return [];});tour.scrolled[tour.i]=false;tour.key=stateKey();
    if(s.action==='blanks'){var el=input();if(el&&BLANK.test(el.value)){el.focus();}}
    paintBubble();layout(true);
  }
  function paintBubble(){
    var s=step(),n=tour.nodes,done=!!tour.done[tour.i],last=tour.i===STEPS.length-1;
    var html='<img class="tut-bee" src="'+BEE+'" alt=""><span class="tut-step">'+esc(t('튜토리얼','Tutorial'))+' · '+(tour.i+1)+' / '+STEPS.length+'</span><h4>'+esc(s.title())+'</h4><p>'+esc(s.body())+'</p>';
    var ready=!s.wait||!!$(s.wait.sel);
    if(s.wait&&!ready&&!done)html+='<div class="tut-todo wait">'+esc(s.wait.pending())+'</div>';
    else if(s.todo){html+='<div class="tut-todo'+(done?' done':'')+'">'+esc(done?t('잘했어요!','Nice!'):s.todo());
      if(s.rec&&!done)html+='<div class="tut-rec">'+s.rec().map(function(x){return '<span>'+esc(x)+'</span>';}).join('')+'</div>';
      html+='</div>';}
    else if(s.wait&&s.wait.ready)html+='<div class="tut-todo done">'+esc(s.wait.ready())+'</div>';
    html+='<div class="tut-nav"><button type="button" class="tut-skip" data-tut="end">'+esc(last?t('닫기','Close'):t('튜토리얼 종료','End tutorial'))+'</button><span class="tut-dots">'+STEPS.map(function(_,k){return '<i'+(k===tour.i?' class="on"':'')+'></i>';}).join('')+'</span>'+
      (tour.i>0?'<button type="button" class="btn sm" data-tut="prev">'+esc(t('이전','Back'))+'</button>':'')+
      '<button type="button" class="btn sm go" data-tut="next">'+esc(last?t('시작하기','Start'):s.action&&!done?t('이 단계 건너뛰기','Skip step'):t('다음','Next'))+'</button></div>';
    n.bubble.innerHTML=html;
    var next=n.bubble.querySelector('[data-tut="next"]');if(next&&(!s.action||done))next.focus({preventScroll:true});
  }
  function layout(){
    if(!tour)return;var s=step(),n=tour.nodes,W=innerWidth,H=innerHeight;
    var r=s.target?clampToView(pad(rectOf(s.target),s.padding==null?8:s.padding)):null;
    // dim everything except the target; read-only steps also cover the hole so the page can't be clicked
    if(!r){set(n.top,0,0,W,H);set(n.left,0,0,0,0);set(n.right,0,0,0,0);set(n.bottom,0,0,0,0);set(n.hole,0,0,0,0);n.ring.style.opacity='0';}
    else{set(n.top,0,0,W,r.top);set(n.bottom,0,r.bottom,W,H-r.bottom);set(n.left,0,r.top,r.left,r.bottom-r.top);set(n.right,r.right,r.top,W-r.right,r.bottom-r.top);
      if(s.action)set(n.hole,0,0,0,0);else set(n.hole,r.left,r.top,r.right-r.left,r.bottom-r.top);
      set(n.ring,r.left,r.top,r.right-r.left,r.bottom-r.top);n.ring.style.opacity='1';n.ring.classList.toggle('act',!!s.action&&!tour.done[tour.i]);}
    (s.marks||[]).forEach(function(mk,k){
      if(mk.each){var els=$$(mk.sel).filter(function(e){var q=e.getBoundingClientRect();return q.width>0&&q.bottom>0&&q.top<H;}),pool=n.each[k];n.marks[k].style.display='none';
        while(pool.length<els.length){var x=document.createElement('div');x.className='tut-mark';x.innerHTML='<b></b>';document.body.append(x);pool.push(x);}
        pool.forEach(function(x,j){var el=els[j];if(!el){x.style.display='none';return;}var q=clampToView(pad(el.getBoundingClientRect(),mk.pad||3));x.style.display='';set(x,q.left,q.top,q.right-q.left,q.bottom-q.top);x.firstChild.textContent=j===0?mk.label():'';x.firstChild.style.display=j===0?'':'none';});
        return;}
      var m=n.marks[k];if(!m)return;var mr=clampToView(pad(rectOf(mk.sel),mk.pad||4));if(!mr){m.style.display='none';return;}
      m.style.display='';set(m,mr.left,mr.top,Math.max(4,mr.right-mr.left),mr.bottom-mr.top);var b=m.firstChild;m.classList.toggle('edge',mr.right>innerWidth-90);if(b.textContent!==mk.label())b.textContent=mk.label();});
    placeBubble(r);
  }
  function set(el,x,y,w,h){el.style.left=x+'px';el.style.top=y+'px';el.style.width=Math.max(0,w)+'px';el.style.height=Math.max(0,h)+'px';}
  function placeBubble(r){
    var b=tour.nodes.bubble,W=innerWidth,H=innerHeight,bw=b.offsetWidth,bh=b.offsetHeight,g=14,x,y;
    var anchor=step().place&&rectOf(step().place);
    if(anchor){x=anchor.left+(anchor.right-anchor.left-bw)/2;y=anchor.bottom-bh-16;}
    else if(!r){x=(W-bw)/2;y=(H-bh)/2;}
    else{
      var opts=[{x:r.right+g,y:r.top,ok:W-r.right-g>=bw},{x:r.left-g-bw,y:r.top,ok:r.left-g>=bw},{x:r.left,y:r.bottom+g,ok:H-r.bottom-g>=bh},{x:r.left,y:r.top-g-bh,ok:r.top-g>=bh}];
      var o=opts.find(function(o){return o.ok;})||{x:W-bw-12,y:H-bh-12};x=o.x;y=o.y;
    }
    x=Math.max(12,Math.min(W-bw-12,x));y=Math.max(12,Math.min(H-bh-12,y));b.style.left=x+'px';b.style.top=y+'px';
  }
  function stateKey(){var s=step();return (s.wait&&$(s.wait.sel)?'1':'0')+(tour.done[tour.i]?'d':'');}
  var lastCheck=0;
  function loop(){
    if(!tour)return;layout();
    var now=performance.now();if(now-lastCheck>250){lastCheck=now;var s=step();
      var key=stateKey();if(key!==tour.key){tour.key=key;paintBubble();}
      if(s.scrollTo&&!tour.scrolled[tour.i]){var st=$(s.scrollTo);if(st){tour.scrolled[tour.i]=true;st.scrollIntoView({block:'center',behavior:'smooth'});}}
      if(s.action==='blanks'){recommend();var el=input();if(el&&el.value.trim()&&!BLANK.test(el.value))complete('blanks');}}
    tour.raf=requestAnimationFrame(loop);
  }

  /* ---------- recommended choices in the [blank] picker ---------- */
  var pickObserver=new MutationObserver(recommend);
  function recommend(){
    if(!tour||step().action!=='blanks')return;var pick=document.getElementById('blank-pick');if(!pick||pick.hidden)return;
    var label=(pick.querySelector('.sl')||{}).textContent||'',el=input(),remainingDay=el?(el.value.match(/\[(요일 오전\/오후|day AM\/PM)\]/gi)||[]).length:0;
    var re=/사람|person/i.test(label)?REC.person:/업무|task/i.test(label)?REC.task:/오전\/오후|AM\/PM/i.test(label)?(remainingDay>=2?REC.first:REC.second):null;
    pick.querySelectorAll('button[data-choice]').forEach(function(b){var on=!!re&&re.test(b.textContent.trim());if(on!==b.classList.contains('tut-recommend')){b.classList.toggle('tut-recommend',on);b.setAttribute('data-tut-label',t('추천','Pick'));}});
 }

  /* ---------- entry choice ---------- */
  function ask(){
    var d=document.createElement('dialog');d.className='lang-gate tut-choice';d.setAttribute('data-no-translate','');d.setAttribute('aria-labelledby','tut-t');
    d.innerHTML='<div class="lg-in"><img class="tut-bee" src="'+BEE+'" alt=""><h2 id="tut-t">'+esc(t('튜토리얼을 진행할까요?','Take the tutorial?'))+'</h2><p>'+esc(t('Bee가 화면 구성과 첫 이슈 보내기를 3분 안에 안내해 드려요. 튜토리얼은 처음 상태의 보드에서 진행돼서, 이전 대화가 있으면 초기화돼요.','Bee walks you through the screen and your first issue in about three minutes. The tutorial starts from the initial board, so any earlier conversation is reset.'))+'</p>'+
      '<div class="lg-opts"><button type="button" class="tut-primary" data-choice="yes"><b>'+esc(t('튜토리얼 시작','Start tutorial'))+'</b><span>'+esc(t('처음이라면 추천해요','Recommended for first-time users'))+'</span></button>'+
      '<button type="button" data-choice="no"><b>'+esc(t('건너뛰기','Skip'))+'</b><span>'+esc(t('바로 사용하기 · 상단 ‘튜토리얼’로 언제든 다시 볼 수 있어요','Go straight in · replay anytime from “Tutorial” at the top'))+'</span></button></div></div>';
    document.body.append(d);d.addEventListener('cancel',function(e){e.preventDefault();});
    d.addEventListener('click',function(e){var b=e.target.closest('[data-choice]');if(!b)return;try{sessionStorage.setItem('pb-tutorial-asked','1');}catch(err){}d.close();d.remove();if(b.dataset.choice==='yes')freshStart(false);});
    d.showModal();d.querySelector('[data-choice="yes"]').focus();
  }
  /* The tutorial always starts from the seed board: earlier runs would otherwise stay in the conversation. */
  function freshStart(ask){
    whenReady(function(){
      var app=window.PlanBeeApp||{};
      if(!app.hasHistory||!app.hasHistory()){start();return;}
      if(ask&&!window.confirm(t('튜토리얼은 처음 상태의 보드에서 진행돼요. 지금 대화와 보드를 초기화하고 시작할까요?','The tutorial starts from the initial board. Reset the current conversation and board, then start?')))return;
      app.reset().then(function(){whenReady(start);});
    });
  }
  function whenReady(fn){var t0=Date.now();(function wait(){if(templates().length&&$('#lanes .who')||Date.now()-t0>30000)fn();else setTimeout(wait,200);})();}
  function afterLanguageGate(fn){
    if(!document.getElementById('lang-gate')){fn();return;}
    var mo=new MutationObserver(function(){if(!document.getElementById('lang-gate')){mo.disconnect();fn();}});mo.observe(document.body,{childList:true});
  }
  function replayButton(){
    var help=document.getElementById('help-open');if(!help||document.getElementById('tutorial-open'))return;
    var b=document.createElement('button');b.className='btn sm';b.type='button';b.id='tutorial-open';b.innerHTML='<span class="i-ko">튜토리얼</span><span class="i-en">Tutorial</span>';
    help.before(b);b.addEventListener('click',function(){freshStart(true);});
  }

  replayButton();
  var forced=new URLSearchParams(location.search).get('tutorial')==='1',asked=false;
  try{asked=sessionStorage.getItem('pb-tutorial-asked')==='1';}catch(err){}
  // Ask after the entry flow (members.js: project + role). The tutorial is the PM's free-input walkthrough,
  // so it is offered only to the PM in a project with sentence templates.
  document.addEventListener('pb-entry-done',function(e){var d=e.detail||{};if((forced||!asked)&&d.role==='pm'&&d.templates&&!document.querySelector('.tut-choice')){asked=true;ask();}});
  window.PlanBeeTutorial={start:function(){freshStart(true);},end:end};
})();
