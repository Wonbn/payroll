/* Static SPA — professor-only local build (PIN unlock, no accounts/roles). All payroll calculations are server authoritative. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money = n => n === null || n === undefined ? '—' : Number(n).toLocaleString('ko-KR') + '원';
  const won = n => n === null || n === undefined ? '—' : Number(n).toLocaleString('ko-KR');
  const pct = n => n == null ? '—' : `${Number(n).toFixed(1)}%`;
  const kw = (s,n) => `<span class="pill ${s}">${esc(n)}</span>`;
  const irimFlag = v => v == null || String(v).trim()==='' ? kw('pending','미확인') :
    (['Y','YES','TRUE','1','예','네','대상','해당'].includes(String(v).trim().toUpperCase()) ? kw('danger','예') :
    ['N','NO','FALSE','0','아니오','아니요','비대상','미해당'].includes(String(v).trim().toUpperCase()) ? kw('neutral','아니오') : kw('pending',v));
  const options = (xs, v, label, empty='선택') => `<option value="">${esc(empty)}</option>` + xs.map(o=>`<option value="${esc(o[v])}">${esc(o[label])}</option>`).join('');
  const deptLabel = d => d === 'EE' ? '전자전기공학과' : '지능형에너지산업융합학과';
  const programLabel = t => ({MASTER:'석사',DOCTOR:'박사',INTEGRATED:'석박통합'})[t]||t;
  const trackLabel = t => ({MASTER:'석사',LINKED_MASTER:'박사연계 석사',DOCTOR:'박사',DOCTOR_NRF:'박사 (연구재단 연구장려금 선정)',INTERN:'인턴',TALENT:'이공 우수인재'})[t] || t;
  const kindLabel = k => ({NATIONAL:'국가과제',COMPANY:'기업과제',OTHER:'기타',INSTITUTION:'기관계정 균등지급',BK:'BK 장학금',STIPEND:'스타이펜드'})[k] || k;
  const stateLabel = s => ({DRAFT:'작성 중',SUBMITTED:'과거 제출 기록',APPROVED:'확정 기록',REJECTED:'종료된 과거 요청',SUPERSEDED:'이전 기록',APPLIED:'적용됨',CLOSED:'기준본 저장',OPEN:'미처리',DONE:'처리 완료',
    PLANNED:'계획',ACTIVE:'진행 중',ENDED:'완료',COMPLETED:'완료',DISPUTED:'이의신청',IN_PROGRESS:'처리 중',REVIEW:'환수 검토',PARTIAL:'부분 반납',PENDING:'검토 대기'})[s] || s;
  const pill = s => kw(['APPROVED','COMPLETED','ACTIVE'].includes(s) ? '' : ['REJECTED','DISPUTED'].includes(s) ? 'danger' : ['DRAFT','PLANNED'].includes(s)?'neutral':'pending', stateLabel(s));
  const projectStatusPill = status => `<span class="pill project-status status-${esc(status==='ENDED'?'COMPLETED':status).toLowerCase()}">${esc(stateLabel(status))}</span>`;
  const ROLE_LABELS={LEAD:'실무책임',PARTICIPANT:'실무참여',INTERN:'인턴'};
  const ROLE_STYLES={LEAD:'lead',PARTICIPANT:'participant',INTERN:'intern'};
  const assignmentRoleInMonth=(entry,month)=>entry?.participant_from_month&&month>=entry.participant_from_month
    ? 'PARTICIPANT' : entry?.role;
  function assignmentPeriodRole(entry){
    const from=entry.participant_from_month;
    if(!from)return ROLE_LABELS[entry.role];
    return entry.start_month>=from?'실무참여':`인턴 → 실무참여 (${from}부터)`;
  }
  const projectPeriod = p => p.start_date ? `${p.start_date} ~ ${p.end_date}` : '기간 미정';
  const PROJECT_KINDS = ['NATIONAL','COMPANY','OTHER'];
  const PROJECT_STATUSES = ['ACTIVE','PLANNED','COMPLETED'];
  const projectDateFormat = new Intl.DateTimeFormat('en-CA', {
    timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'
  });
  const START_MONTH = '2027-01';
  const isoMonth = (()=>{const n=new Date(), m=`${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,'0')}`;return m<START_MONTH?START_MONTH:m;})();
  const canEdit = () => S.user && ['ADMIN','APPROVER'].includes(S.user.role);
  const S = {semester:'2027-1',semesterPreview:null,projectIrimMode:'view',uploadIrimMode:'view',payrollAdjustOpen:false,csrf:'',user:null,tab:'dashboard',accessView:'accounts',accessNewOpen:false,rateFormOpen:false,month:isoMonth,selectedProject:null,projectFilter:'ALL',projectType:'ALL',projectAgency:'ALL',selectedResearcher:null,selectedTrackEvent:null,irimProject:null,irimResearcherId:null,irimPreviewInfo:null,irimYear:2027,researcherSort:'doctor_admission',researcherDegree:'ALL',showDeletedResearchers:false,researcherView:'ACTIVE',allocationMode:'person',allocationCompareIssuesOnly:false,allocationProjectId:null,allocationIrimMode:'view',allocationShowGraduates:false,payrollHideGraduated:true,showDeletedProjects:false,showInactiveAccounts:false,showDeletedAccounts:false,editAssignment:null,researcherRegisterOpen:false,researcherRowMode:null,projectRegisterOpen:false,projectRowMode:null,annualYear:Number(isoMonth.slice(0,4)),allocationYear:Number(isoMonth.slice(0,4)),payrollView:'annual',refundView:'overview',refundYear:null,allocationResearcher:null,allocationSource:null,rangeStart:null,rangeEnd:null,rangeAnchor:null,assignmentAddOpen:false,assignmentEditKey:null,assignmentResearcher:null,assignmentRole:null,assignmentSelected:[],projectDisplay:"list",personalYear:Number(isoMonth.slice(0,4)),uploadProjectId:null,uploadPreview:null,academicPreviewYear:Number(isoMonth.slice(0,4))};
  // All sidebar icons are local monochrome stroke vectors. No colored emoji/font glyphs.
  const NAV=[['dashboard','대시보드'],['researchers','연구원'],['projects','과제'],['payroll','결정인건비'],['allocation','인건비 설정'],
    ['audit','인건비 변경 로그'],['settings','관리 · 설정']];
  const NAV_ICON_PATH={
    dashboard:'<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
    researchers:'<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
    projects:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 10h18M9 10v11M15 10v11M7 7h2M15 7h2"/>',
    payroll:'<circle cx="8.5" cy="7.5" r="3"/><path d="M2.5 20v-1.5a6 6 0 0 1 8.5-5.5"/><rect x="13" y="12" width="9" height="8" rx="1.5"/><circle cx="17.5" cy="16" r="1.6"/>',
    allocation:'<rect x="2" y="6" width="20" height="13" rx="2"/><path d="M2 10h20"/><circle cx="17" cy="14.5" r="1.5"/>',
    audit:'<rect x="5" y="5" width="14" height="16" rx="2"/><path d="M9 3h6v4H9zM9 12h6M9 16h6"/>',
    settings:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2m10-10h-2M4 12H2m17.1-7.1-1.4 1.4M6.3 17.7l-1.4 1.4m14.2 0-1.4-1.4M6.3 6.3 4.9 4.9"/>',
    access:'<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3M18.5 4.5l3 3"/>',
    my:'<circle cx="9" cy="8" r="4"/><path d="M2 21v-2a7 7 0 0 1 10-6.4m3 4.4 2 2 4-4"/>',
    upload:'<path d="M12 16V4m-4 4 4-4 4 4M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>'
  };
  const navIcon=id=>`<svg class="nav-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${NAV_ICON_PATH[id]||NAV_ICON_PATH.dashboard}</svg>`;
  function notify(text,bad=false) { const n=$('toast');n.textContent=String(text);n.style.background=bad?'#7e343f':'#15334a';n.classList.remove('hidden');clearTimeout(window.__toast);window.__toast=setTimeout(()=>n.classList.add('hidden'),5500); }
  function explainError(e) {let obj=e.message; try{obj=JSON.parse(e.message)}catch{};return typeof obj==='object'?JSON.stringify(obj,null,2):String(obj);}
  async function api(url,body=undefined,method=undefined) {
    const opts={method:method || (body===undefined?'GET':'POST'),credentials:'same-origin',headers:{'Accept':'application/json'}};
    if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
    if(!['GET','HEAD'].includes(opts.method)){opts.headers['X-CSRF-Token']=S.csrf;opts.headers['X-Data-Rev']=S.rev??0;}
    const response=await fetch(url,opts);
    if(response.status===401){
      const detail=await response.json().catch(()=>({detail:'인증번호를 입력해 주세요.'}));
      if(url.startsWith('/api/auth/'))throw new Error(detail.detail||'인증번호가 올바르지 않습니다.');
      S.user=null;S.csrf='';showLock(true);throw new Error('잠금 상태입니다. 인증번호를 다시 입력해 주세요.');
    }
    if(!response.ok){let err;try{err=await response.json()}catch{err={detail:response.statusText}}
      throw new Error(typeof err.detail==='string'?err.detail:JSON.stringify(err.detail||err));}
    return await response.json();
  }
  // On GitHub Pages (web.js) there is no server to navigate to.
  const openFile=url=>window.payrollWeb?window.payrollWeb.download(url):(window.location.href=url);
  async function upload(url,file,extras={}){const fd=new FormData();fd.append('file',file);Object.entries(extras).forEach(([k,v])=>fd.append(k,v));const response=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':S.csrf,'X-Data-Rev':S.rev??0},body:fd});
    if(!response.ok){const e=await response.json().catch(()=>({detail:response.statusText}));throw new Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail));}return response.json();}
  function formData(form){const fd=new FormData(form), out={};for(const [k,v] of fd.entries())out[k]=v;return out;}
  function fixedAcademicMonth(label,name,allowed,value='',required=false){
    const iso=String(value||'').slice(0,7);
    const parsed=/^\d{4}-(0[1-9]|1[0-2])$/.test(iso);
    const year=parsed?iso.slice(0,4):'';
    const month=parsed?iso.slice(5):'';
    const options=allowed.map(m=>`<option value="${m}" ${month===m?'selected':''}>${Number(m)}월</option>`).join('');
    const legacy=parsed&&!allowed.includes(month);
    return `<div class="fixed-academic-month" data-fixed-academic-month data-field="${name}" data-date-value="${name==='admission_date'?'true':'false'}">
      <span class="field-title">${esc(label)}</span><div class="fixed-academic-row">
      <input type="number" class="fixed-academic-year" min="1900" max="2100" step="1" placeholder="연도 (YYYY)" aria-label="${esc(label)} 연도" value="${esc(year)}" ${required?'required':''}/>
      <select class="fixed-academic-choice" aria-label="${esc(label)} 월">${options}</select></div>
      <input type="hidden" name="${name}" value="${esc(value||'')}"/>
      ${legacy?`<span class="fixed-academic-legacy">기존 자료: ${esc(iso)} · 수정 시 ${allowed.map(m=>Number(m)+'월').join(' 또는 ')}만 선택할 수 있습니다.</span>`:''}
      </div>`;
  }
  function bindFixedAcademicMonths(scope){
    if(!scope)return;
    scope.querySelectorAll('[data-fixed-academic-month]').forEach(group=>{
      const year=group.querySelector('.fixed-academic-year');
      const month=group.querySelector('.fixed-academic-choice');
      const output=group.querySelector('input[type="hidden"]');
      const dateValue=group.dataset.dateValue==='true';
      const update=()=>{
        const y=String(year.value||'').trim();
        const valid=/^\d{4}$/.test(y)&&Number(y)>=1900&&Number(y)<=2100;
        output.value=valid?`${y}-${month.value}${dateValue?'-01':''}`:'';
        output.dispatchEvent(new Event('change',{bubbles:true}));
      };
      year.addEventListener('input',update);
      month.addEventListener('change',update);
    });
  }
  function bindForm(id,fn){const form=$(id);if(!form)return;form.addEventListener('submit',async e=>{e.preventDefault();const b=form.querySelector('[type=submit]');if(b)b.disabled=true;try{const result=await fn(formData(form),form);notify(typeof result==='string'?result:'저장했습니다.');await render();}catch(err){notify(explainError(err),true);}finally{if(b)b.disabled=false;}});}
  // Someone else's save: refresh an untouched screen, otherwise only tell the user.
  let screenTouched=false;
  ['pointerdown','input','change'].forEach(type=>$('main').addEventListener(type,()=>{screenTouched=true;}));
  $('sync-refresh').onclick=()=>render();
  function syncBanner(text,refresh){$('sync-text').textContent=text||'';$('sync-refresh').classList.toggle('hidden',!refresh);$('sync-banner').classList.toggle('hidden',!text);}
  setInterval(async()=>{
    if(!S.user||S.rev===undefined||document.hidden)return;
    const token=lastRenderToken;let r;
    try{r=await api(`/api/changes?seen=${S.rev}`);}
    catch(err){if(S.user&&err instanceof TypeError)syncBanner('서버에 연결할 수 없습니다. 서버 PC가 켜져 있는지 확인해 주세요.',false);return;}
    if(token!==lastRenderToken||!S.user)return;
    if(!r.changed_by)syncBanner('');
    else if(screenTouched)syncBanner(`${r.changed_by}님이 변경사항을 저장했습니다. 새로고침하면 이 화면에 입력 중인 내용은 사라집니다.`,true);
    else{await render();notify(`${r.changed_by}님이 저장한 내용을 반영했습니다.`);}
  },5000);
  // pinSet=false shows the first-run setup form (server PC only).
  function showLock(pinSet){
    syncBanner('');
    fetch('/api/auth/status',{credentials:'same-origin'}).then(r=>r.json()).then(st=>{
      const users=st.users||[];$('login-user').innerHTML=users.map(u=>`<option value="${u.id}">${esc(u.name)}</option>`).join('');
      $('login-user-wrap').classList.toggle('hidden',users.length<2);
      const last=localStorage.getItem('labpay_user');if(users.some(u=>String(u.id)===last))$('login-user').value=last;
    }).catch(()=>{});
    $('shell').classList.add('hidden');$('lock').classList.remove('hidden');
    $('pin-setup-form').classList.toggle('hidden',pinSet);$('pin-unlock-form').classList.toggle('hidden',!pinSet);
    $('lock-subtitle').textContent=pinSet?'인증번호를 입력하면 바로 시작합니다.':'처음 사용하시는군요. 앞으로 사용할 인증번호(숫자 4~12자리)를 정해 주세요.';
    const box=$('lock-error');box.textContent='';box.classList.add('hidden');
    setTimeout(()=>(pinSet?$('pin-unlock-form'):$('pin-setup-form')).querySelector('input')?.focus(),30);
  }
  const isServerPC=['127.0.0.1','localhost'].includes(location.hostname);
  function showShell(){$('lock').classList.add('hidden');$('shell').classList.remove('hidden');$('now').textContent=new Date().toLocaleDateString('ko-KR');
    $('account').innerHTML=`<b>${esc(S.user.display_name)}</b><small>${window.payrollWeb?'웹에서 접속':isServerPC?'서버 PC에서 접속':'다른 PC에서 접속'}</small>`;$('access-pill').textContent=window.payrollWeb?'웹':isServerPC?'서버 PC':'원격 접속';}
  const ALL_TABS=['dashboard','researchers','projects','payroll','allocation','audit','settings'];
  const TABS={APPROVER:ALL_TABS};
  function nav(){
    const permitted=TABS[S.user.role]||[];
    $('nav').innerHTML=NAV.filter(([id])=>permitted.includes(id)).map(([id,t])=>
      `<button type="button" data-tab="${id}" class="${id===S.tab?'active':''}" ${id===S.tab?'aria-current="page"':''}>${navIcon(id)}<span class="nav-label">${esc(t)}</span></button>`).join('');
    $('nav').querySelectorAll('button').forEach(b=>b.onclick=()=>openTab(b.dataset.tab));
  }
  function openTab(tab){
    if(!(TABS[S.user.role]||[]).includes(tab))return;
    if(tab==='payroll')S.payrollView='annual';
    S.tab=tab;S.selectedProject=null;render();
  }

  // Prevent a re-render after an edit from jumping the user back to the top.
  // Preserve document position and horizontal scroll of tables independently.
  let completedTab=null;
  let lastRenderToken=0;
  function captureScroll(){
    const scrolling=document.scrollingElement||document.documentElement;
    const panes=[...$('main').querySelectorAll('.table-wrap,.allocation-month-grid')];
    return {y:scrolling.scrollTop,x:scrolling.scrollLeft,
      panes:panes.map((el,i)=>({i,left:el.scrollLeft,top:el.scrollTop,
         key:el.id||null}))};
  }
  function restoreScroll(snap){
    if(!snap)return;
    const panes=[...$('main').querySelectorAll('.table-wrap,.allocation-month-grid')];
    for(const item of snap.panes){
      const el=(item.key&&$(item.key))||panes[item.i];
      if(el){el.scrollLeft=item.left;el.scrollTop=item.top;}
    }
    const scrolling=document.scrollingElement||document.documentElement;
    scrolling.scrollTop=snap.y;
    scrolling.scrollLeft=snap.x;
  }
  async function render({allocationTransition=false}={}){
    if(!S.user)return;
    if(!(TABS[S.user.role]||[]).includes(S.tab)) S.tab='dashboard';
    const token=++lastRenderToken;
    const tab=S.tab,same=completedTab===tab;
    const smooth=allocationTransition && same && tab==='allocation';
    const snap=same?captureScroll():null;
    const dialogFocus=tab==='projects'&&document.activeElement?.closest('#project-management')
      ? document.activeElement.id : '';
    const dialogScroll=tab==='projects'?$('project-management')?.scrollTop:undefined;
    const container=$('main');
    if(container.contains($('toast')))document.body.append($('toast'));
    if(snap)container.style.minHeight=`${Math.max(container.offsetHeight,window.innerHeight)}px`;
    container.classList.remove('allocation-entering');
    if(smooth)container.classList.add('allocation-switching');
    // Read the revision before the data, so a save in between is reported rather than missed.
    try{S.rev=(await api('/api/changes')).rev;}catch{if(!S.user)return;}
    if(token!==lastRenderToken)return;
    screenTouched=false;syncBanner('');
    showShell();nav();$('page-title').textContent=(NAV.find(x=>x[0]===tab)||NAV[0])[1];
    // Switching the two allocation indexes must not show a blank/loading panel.
    // Keep the old panel visible until the new response is ready, then swap once.
    if(!smooth)container.innerHTML='<div class="empty">데이터를 불러오는 중입니다.</div>';
    try {switch(tab){case 'dashboard':await dashboard(token);break;case 'researchers':await researchers();break;case 'projects':await projects();break;
      case 'payroll':await payroll();break;case 'allocation':await allocationPage();break;
      case 'audit':await payrollAuditPanel();break;case 'settings':await settings();break;}}
    catch(err){if(token!==lastRenderToken)return;const mismatch=err.code==='SERVER_VERSION_MISMATCH';container.innerHTML=`<div class="banner errorbox"><b>${mismatch?'서버 버전 불일치':'화면 불러오기 실패'}</b><p>${esc(explainError(err))}</p></div>`;}
    if(token!==lastRenderToken)return;
    upgradeMonthInputs();
    wireEditDirty();
    const management=$('project-management');
    if(management&&dialogScroll!==undefined)management.scrollTop=dialogScroll;
    if(dialogFocus)$(dialogFocus)?.focus({preventScroll:true});
    container.classList.remove('allocation-switching');
    container.style.minHeight='';
    completedTab=tab;
    if(smooth){
      container.classList.add('allocation-entering');
      const focus=$(`allocation-mode-${S.allocationMode}`);
      if(focus)focus.focus({preventScroll:true});
    }
    if(snap){restoreScroll(snap);requestAnimationFrame(()=>{if(token===lastRenderToken)restoreScroll(snap);});}
    else{const scrolling=document.scrollingElement||document.documentElement;scrolling.scrollTop=0;}
  }
  // Modification forms start disabled until the actual values differ.
  // Registration, deletion, and explicit action buttons remain separate operations.
  function wireEditDirty(){
    const ids=['researcher-edit','edit-project','edit-assignment','correct-track-record','track-request','pay-plan','pay-adjust','carry-2026-form','opening-2026-form'];
    const forms=ids.map($).filter(Boolean).concat([...document.querySelectorAll('form[data-assignment-edit]')]);
    forms.forEach(form=>{
      const btn=form.querySelector('[type="submit"]');if(!btn)return;
      const snapshot=()=>[...new FormData(form).entries()].map(x=>`${x[0]}=${x[1]}`).sort().join('&');
      const original=snapshot();
      const refresh=()=>{btn.disabled=snapshot()===original||!form.checkValidity();};
      form.addEventListener('input',refresh);form.addEventListener('change',refresh);refresh();
    });
  }
  // Replace the browser-native YYYY-MM calendar popup with accessible,
  // compact year/month dropdowns. Hidden original retains its name/id and
  // dispatches change to the existing page handlers.
  function upgradeMonthInputs(){
    $('main').querySelectorAll('input[type="month"]').forEach(input=>{
      const min=input.min|| (input.closest('#add-researcher,#researcher-edit')?'1900-01':START_MONTH);
      const max=input.max;
      const current=input.value||'';
      const required=input.required;
      const seed=current|| (min==='1900-01'?START_MONTH:min);
      const [sy,sm]=seed.split('-').map(Number);
      const low=max?Number(min.slice(0,4)):Math.min(2026,Number(min.slice(0,4)),sy);
      const high=max?Number(max.slice(0,4)):Math.max(2045,new Date().getFullYear()+20,sy+5);
      const wrap=document.createElement('div');wrap.className='year-month-picker';
      const year=document.createElement('select');year.className='year-month-year';year.setAttribute('aria-label','연도 선택');
      const mo=document.createElement('select');mo.className='year-month-month';mo.setAttribute('aria-label','월 선택');
      for(let y=low;y<=high;y++)year.add(new Option(`${y}년`,String(y).padStart(4,'0')));
      if(!required && input.id!=='monthselect')mo.add(new Option('미정',''));
      for(let m=1;m<=12;m++)mo.add(new Option(`${m}월`,String(m).padStart(2,'0')));
      year.value=String(Math.max(low,Math.min(high,sy))).padStart(4,'0');
      mo.value=current?String(sm).padStart(2,'0'):((required||input.id==='monthselect')?String(sm).padStart(2,'0'):'');
      function syncMonths(){
        const choice=mo.value;
        [...mo.options].forEach(option=>{
          if(!option.value)return;
          const month=`${year.value}-${option.value}`;
          option.disabled=month<min||Boolean(max&&month>max);
        });
        if(choice&&mo.selectedOptions[0]?.disabled){
          const first=[...mo.options].find(o=>o.value&&!o.disabled);
          mo.value=first?.value||'';
        }
      }
      function sync(){
        syncMonths();
        const updated=mo.value?`${year.value}-${mo.value}`:'';
        if(input.value!==updated){
          input.value=updated;
          input.dispatchEvent(new Event('change',{bubbles:true}));
        }
      }
      input.type='hidden';input.required=false;
      input.parentNode.insertBefore(wrap,input);
      wrap.append(year,mo,input);
      year.onchange=sync;mo.onchange=sync;
      // Profile rules may update the hidden month programmatically. Reflect the
      // new value in the visible dropdowns, never show stale payroll periods.
      input.addEventListener('change',()=>{
        const m=/^(\d{4})-(0[1-9]|1[0-2])$/.exec(input.value);
        if(!m){if(!required && input.id!=='monthselect')mo.value='';return;}
        if(![...year.options].some(o=>o.value===m[1]))year.add(new Option(`${m[1]}년`,m[1]));
        year.value=m[1];mo.value=m[2];syncMonths();
      });
      mo.required=required||input.id==='monthselect';
      syncMonths();
    });
  }
  const banner = text => `<div class="banner">${text}</div>`;
  const grid = (headers, items, builder, opts={}) => `<div class="table-wrap${opts.scrollClass?' '+esc(opts.scrollClass):''}"><table${opts.tableClass?` class="${esc(opts.tableClass)}"`:''}>${opts.widths?`<colgroup>${opts.widths.map(w=>`<col style="width:${Number(w)}%">`).join('')}</colgroup>`:''}<thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${items.length?items.map(builder).join(''):`<tr><td colspan="${headers.length}" style="padding:25px;text-align:center;color:#899ba7">등록된 자료가 없습니다.</td></tr>`}</tbody></table></div>`;
  const monthInput = () => `<label>지급월<input type="month" id="monthselect" value="${S.month}" min="${START_MONTH}"/></label>`;
  function wireMonth(){const e=$('monthselect');if(e)e.onchange=()=>{S.month=e.value<START_MONTH?START_MONTH:e.value;render();};}
  function renderMoney(n){return `<span class="${n<0?'numneg':n>0?'numpos':''}">${money(n)}</span>`;}

  async function dashboard(token){
    const year=S.annualYear;
    const [researchers,projects,salary]=await Promise.all([
      api('/api/researchers?graduation_view=ACTIVE'),api('/api/projects'),api(`/api/annual-salary?year=${year}`)
    ]);
    if(token!==lastRenderToken)return;

    const tracks=researcherTrackCounts(researchers);
    const today=projectDate();
    const statuses={ACTIVE:0,PLANNED:0,COMPLETED:0};
    for(const project of projects)statuses[projectDisplayStatus(project,today)]++;
    const payroll=annualSalaryOverview(salary);
    const cards=[
      {tab:'researchers',label:'연구원',metric:'활동 인원',value:`${won(researchers.length)}명`,
        details:RESEARCHER_TRACKS.map(track=>[trackLabel(track),`${tracks[track]}명`])},
      {tab:'projects',label:'과제',metric:'진행 중인 과제',value:`${won(statuses.ACTIVE)}건`,
        details:[['계획',`${statuses.PLANNED}건`],['완료',`${statuses.COMPLETED}건`]]},
      {tab:'payroll',label:'결정인건비',metric:`${year}년 연간 합계`,value:money(payroll.total),
        details:[['조회 인원',`${payroll.rows.length}명`]]}
    ];

    $('main').innerHTML=`<section class="dashboard-cards" aria-label="업무 현황">
      ${cards.map(card=>`<button type="button" class="dashboard-card dashboard-card-${card.tab}"
        data-dashboard-tab="${card.tab}" aria-labelledby="dashboard-title-${card.tab}">
        <span class="dashboard-card-heading"><span class="dashboard-card-icon">${navIcon(card.tab)}</span>
          <span id="dashboard-title-${card.tab}">${card.label}</span><span class="dashboard-card-arrow" aria-hidden="true">→</span></span>
        <span class="dashboard-card-metric">${card.metric}</span><strong class="dashboard-card-value">${card.value}</strong>
        <span class="dashboard-card-details">${card.details.map(([label,value])=>
          `<span><span>${label}</span><b>${value}</b></span>`).join('')}</span>
      </button>`).join('')}
    </section>`;
    if(window.payrollWeb){
      $('main').insertAdjacentHTML('beforeend',`<section class="panel" style="margin-top:18px"><div class="list-header"><h3>다른 데이터 파일 가져오기</h3><button id="dashboard-import" class="primary">파일 선택 및 비교</button></div><p class="explain" id="previous-status">백업 ZIP 또는 SQLite 파일을 선택하면 차이를 확인하고 원하는 항목만 반영할 수 있습니다.</p></section>`);
      $('dashboard-import').onclick=async()=>{
        S.tab='settings';await render();
        $('merge-file')?.scrollIntoView({block:'center'});$('merge-file')?.click();
      };
      const web=window.payrollWeb;
      if(web.checkPrevious){
        const status=$('previous-status');
        status.textContent='이전 버전에서 저장한 파일과 기본 데이터를 비교하고 있습니다…';
        try{
          const incoming=await web.defaultFile();
          const {rows}=await upload('/api/merge/preview',incoming);
          if(!status.isConnected)return;
          web.checkPrevious=false;
          if(rows.length){
            status.textContent='기존 파일을 보존했습니다. 기본 데이터와 다른 '+rows.length+'건을 확인하세요.';
            const review=document.createElement('button');
            review.textContent='차이 확인 및 선택 병합';
            review.onclick=async()=>{S.tab='settings';await render();$('sync-default')?.click();$('merge-file')?.scrollIntoView({block:'center'});};
            status.after(review);
            web.checkPrevious=true;
          }else{web.checked();status.textContent='기본 데이터와 비교한 결과 차이가 없습니다.';}
        }catch{status.textContent='기존 파일을 열었습니다. 기본 데이터 비교는 새로고침 시 다시 시도합니다.';}
      }
    }

    $('main').querySelectorAll('[data-dashboard-tab]').forEach(button=>
      button.onclick=()=>openTab(button.dataset.dashboardTab));
  }

  // v0.2.0: list-first workflow. Forms appear on demand, directly beneath the chosen row.
  function registerResearcherHTML(){
    return `<div id="researcher-registration-panel" class="editor-drawer registration-drawer" role="region" aria-label="연구원 등록">
      <div class="drawer-heading"><div><h4>새 연구원 등록</h4><p class="muted small">필요한 정보를 입력한 후 등록하세요. 등록 후 모든 기본정보를 수정할 수 있습니다.</p></div>
      <button type="button" class="ghost drawer-close" id="researcher-add-close" aria-label="등록창 닫기">✕ 닫기</button></div>
      <form id="add-researcher" class="stack"><div class="formgrid three-responsive">
      <label>이름<input name="name" required maxlength="100" placeholder="연구원 이름"/></label>
      <label>소속 학과<select name="department"><option value="EE">전자전기공학과</option><option value="IE">지능형에너지산업융합학과</option></select></label>
      <label>공식 학위과정<select name="official_program" id="researcher-program-new"><option value="MASTER">석사</option><option value="DOCTOR">박사</option><option value="INTEGRATED">석박통합</option></select></label>
      <label>현재 학위·과정 단계 (자동)<select id="researcher-degree-auto" disabled><option value="BACHELOR">학사</option><option value="NOT_ENROLLED">입학 전</option><option value="MASTER">석사</option><option value="INTEGRATED_MASTER">석박통합(석사)</option><option value="INTEGRATED_DOCTOR">석박통합(박사)</option><option value="DOCTOR">박사</option></select></label>
      <label>생년월일 (선택)<input name="birth_date" type="date"/></label>
      ${fixedAcademicMonth('입학년월 (학적 시작)','admission_date',['03','09'],'',true)}
      <label id="researcher-track-master-wrap">석사 단계 연구실 트랙<select id="researcher-track-master" name="track"><option value="MASTER">석사</option><option value="LINKED_MASTER">박사연계 석사</option></select></label>
      <label id="researcher-track-doctor-wrap" class="hidden">연구실 트랙 (자동)<input type="text" value="박사" disabled/></label>
      <div class="mini" id="researcher-stage-new" aria-live="polite"></div>
      <label>인건비 지급 시작월<input name="payroll_start" type="month" value="${START_MONTH}" required/></label>
      ${fixedAcademicMonth('졸업예정년월 (선택)','graduation_month',['02','08'])}
      <label>인건비 종료월 (선택)<input name="payroll_end" type="month"/></label>
      </div><div class="actionbar"><button class="primary" type="submit">연구원 등록 완료</button><button type="button" id="researcher-add-cancel">취소</button></div></form></div>`;
  }
  function researcherBasicFormHTML(person){
    if(!canEdit()||person.deleted_at){
      return `<div class="profile-info-inline"><div>이름: ${esc(person.name)}</div><div>소속: ${esc(deptLabel(person.department))}</div>
      <div>현재 학위·과정 단계: ${esc(person.current_academic_label||programLabel(person.degree))}</div><div>입학년월: ${esc(person.admission_date?.slice(0,7)||'—')}</div>
      <div>졸업예정월: ${esc(person.graduation_month||'—')}</div><div>인건비 기간: ${esc(person.payroll_start)} ~ ${esc(person.payroll_end||'미정')}</div></div>`;
    }
    const pending=person.admission_profile_pending;
    return `<form id="researcher-edit" class="stack profile-form"><div class="formgrid three-responsive">
      <label>이름<input name="name" value="${esc(person.name)}" maxlength="100" required/></label>
      <label>소속 학과<select name="department" required>${pending?'<option value="" selected>미정 · 선택</option>':''}<option value="EE" ${!pending&&person.department==='EE'?'selected':''}>전자전기공학과</option><option value="IE" ${!pending&&person.department==='IE'?'selected':''}>지능형에너지산업융합학과</option></select></label>
      <label>공식 학위과정<select name="official_program" required>${pending?'<option value="" selected>미정 · 선택</option>':''}<option value="MASTER" ${!pending&&person.official_program==='MASTER'?'selected':''}>석사</option><option value="DOCTOR" ${!pending&&person.official_program==='DOCTOR'?'selected':''}>박사</option><option value="INTEGRATED" ${!pending&&person.official_program==='INTEGRATED'?'selected':''}>석박통합</option></select></label>
      <label>현재 학위·과정 단계 (자동)<input value="${esc(person.current_academic_label||programLabel(person.degree))}" disabled/></label>
      <label>입학 후 지정 연구실 트랙<input value="${esc(trackLabel(person.planned_internal_track)||'미등록')}" disabled/></label>
      <label>현재 적용 연구실 트랙<input value="${esc(trackLabel(person.current_internal_track)||'입학 전·미적용')}" disabled/></label>
      <label>생년월일 (선택)<input type="date" name="birth_date" value="${esc(person.birth_date||'')}"/></label>
      ${fixedAcademicMonth('입학년월 (학위과정 시작)','admission_date',['03','09'],person.admission_date||'')}
      <label>인턴 시작월 (선택)<input type="month" name="internship_start" value="${esc(person.internship_start||'')}"/></label>
      <label>인건비 지급 시작월 (별도)<input type="month" name="payroll_start" value="${esc(person.payroll_start)}" required/></label>
      <label>인건비 종료월 (미정 가능)<input type="month" name="payroll_end" value="${esc(person.payroll_end||'')}"/></label>
      ${fixedAcademicMonth('졸업예정년월 (미정 가능)','graduation_month',['02','08'],person.graduation_month||person.expected_graduation?.slice(0,7)||'')}
      <label>사용 상태<select name="archived"><option value="false" ${!person.archived?'selected':''}>활성</option><option value="true" ${person.archived?'selected':''}>보관 (계산대상 제외)</option></select></label>
      </div>${pending?'<p class="explain">입학 후 인건비를 산정하려면 소속 학과와 공식 학위과정을 선택해 저장하세요.</p>':''}<div class="callout">입학 전 2개월 월 50만원 지원은 2027년 2월까지만 적용됩니다. 이공 우수인재·지원 제외 대상은 [기본급 설정]에서 지정하세요. 입학월부터 등록된 학위과정과 연구실 트랙을 적용합니다. 과제 참여기간이 이어지면 인턴 배정은 실무참여로 산정됩니다. 졸업 직전월·졸업월은 기본 결정인건비 0원이며, 졸업월 이후에는 기본급 0원·신규 지급대상 제외입니다.</div>
      <div class="actionbar"><button class="primary" type="submit">변경사항 저장</button><button type="button" class="drawer-cancel">닫기</button></div></form>`;
  }
  function researcherAcademicHTML(person,periods,preview){
    return `<div class="stack"><div class="callout"><b>동일인 학위과정 관리</b><p class="small">석사에서 박사로 진학해도 새로운 연구원을 등록하지 않습니다. 기존 연구원 ID와 과거 인건비 기록은 유지됩니다.</p></div>
      ${grid(['과정','학위단계','시작월','종료월','졸업예정월'],periods,x=>`<tr><td>${esc(programLabel(x.program_type))}</td><td>${esc(programLabel(x.stage))}</td><td>${esc(x.start_month)}</td><td>${esc(x.end_month||'진행 중')}</td><td>${esc(x.graduation_month||'—')}</td></tr>`)}
      <div class="space-between"><h4>월별 학위단계 · 기본급 미리보기</h4>
        <label>조회 연도<select id="academic-preview-year">${Array.from({length:10},(_,i)=>2027+i).map(y=>`<option value="${y}" ${S.academicPreviewYear===y?'selected':''}>${y}년</option>`).join('')}</select></label></div>
      ${grid(['월','학위·과정 단계','연구실 트랙','기본급','과제 인센티브','결정인건비'],preview?.months||[],m=>`<tr><td>${esc(m.month)}</td>
        <td>${m.academic_stage==='NOT_ENROLLED'?'입학 전·대상 외':m.academic_stage==='GRADUATED'?kw('neutral','졸업·기본급 0원'):esc(m.academic_label)}</td>
        <td>${esc(trackLabel(m.internal_track)||'—')}</td><td class="right">${money(m.base_krw)}${m.base_label?`<div class="mini">${esc(m.base_label)}</div>`:''}</td>
        <td class="right">${money(m.incentive_krw)}</td><td class="right"><b>${money(m.salary_krw)}</b></td></tr>`)}
      ${person.official_program==='INTEGRATED'?`<p class="muted small">석박통합은 입학월로부터 24개월 석사 단계 + 36개월 박사 단계로 분리됩니다. 정확한 입학일이 필수입니다.</p>${!periods.length?'<div class="banner warning">입학일 미확인: 기본정보에서 정확한 입학일을 등록해야 단계가 계산됩니다.</div>':''}`:
      `<form id="advance-doctorate" class="stack"><h4>석사 졸업 후 박사 진학 (같은 연구원)</h4>
        <div class="formgrid three-responsive"><label>박사 시작월<input type="month" name="start_month" min="${START_MONTH}" value="${START_MONTH}" required/></label>
        ${fixedAcademicMonth('박사 입학년월','admission_date',['03','09'],'',true)}
        ${fixedAcademicMonth('박사 졸업예정년월 (선택)','graduation_month',['02','08'])}</div>
        <div class="actionbar"><button type="submit" class="primary">기존 연구원에 박사 단계 추가</button></div></form>`}
      </div>`;
  }
  function researcherTrackFormHTML(person,tr){
    const applied=tr.filter(x=>x.action==='SET'&&x.status==='APPLIED');
    return `<div class="track-drawer-content">
      ${canEdit()&&!person.deleted_at&&person.current_academic_stage!=='DOCTOR'?`<form id="track-request" class="stack"><div class="formgrid four">
        <label>변경 시작월<input type="month" name="from_month" value="${S.month}" min="${START_MONTH}" required/></label>
        <label>변경 유형<select name="action"><option value="SET">일반 트랙 변경</option><option value="WITHDRAW">박사연계 석사 포기 (소급 차액 검토)</option></select></label>
        <label>변경 트랙<select name="to_track"><option value="MASTER">석사</option><option value="LINKED_MASTER">박사연계 석사</option></select></label>
        <label>변경 사유<input name="reason" placeholder="실제 트랙 변경 사유" maxlength="600" required/></label>
      </div><div class="actionbar"><button class="primary" type="submit">트랙 변경 적용</button>
      <button type="button" id="retro-preview">소급 차액 미리보기</button><button type="button" class="drawer-cancel">닫기</button></div></form>`:''}
      ${person.current_academic_stage==='DOCTOR'?'<div class="callout">박사 단계에서는 연구실 트랙이 자동으로 박사로 설정됩니다. 별도로 변경할 필요가 없습니다.</div>':''}
      <div id="retro-result"></div><div class="divider"></div><h4>월별 트랙 변경 이력</h4>
      ${grid(['적용월','변경 트랙','유형','처리 상태'],tr,t=>`<tr><td>${esc(t.from_month)}</td><td>${esc(trackLabel(t.to_track))}</td><td>${t.action==='WITHDRAW'?'연계 포기':'변경'}</td><td>${pill(t.status)}</td></tr>`)}
      ${canEdit()&&!person.deleted_at&&applied.length?`<div class="inline-edit"><h4>트랙 오등록 정정</h4>
        <p class="explain">실제 트랙 변경이 아니라 최초 입력 실수였을 때만 사용하세요.</p>
        <label>정정할 기존 기록<select id="track-correction-select">${applied.map(t=>`<option value="${t.id}" ${t.id=== (S.selectedTrackEvent||applied[0].id)?'selected':''}>${esc(t.from_month)} · ${esc(trackLabel(t.to_track))}</option>`).join('')}</select></label>
        ${(()=>{const t=applied.find(x=>x.id===Number(S.selectedTrackEvent))||applied[0];return `<form id="correct-track-record" class="stack"><div class="formgrid two">
          <label>적용 시작월<input type="month" name="from_month" min="${esc(person.payroll_start)}" value="${esc(t.from_month)}" required/></label>
          <label>적용 트랙<select name="to_track"><option value="MASTER" ${t.to_track==='MASTER'?'selected':''}>석사</option><option value="LINKED_MASTER" ${t.to_track==='LINKED_MASTER'?'selected':''}>박사연계 석사</option><option value="DOCTOR" ${t.to_track==='DOCTOR'?'selected':''}>박사</option></select></label>
        </div><div class="actionbar"><button type="submit">오등록 내역 정정</button></div></form>`;})()}</div>`:''}
    </div>`;
  }
  const BASE_SETTING_LABELS={NRF:'연구재단 연구장려금 선정 (박사)',TALENT:'이공 우수인재 성장경로 지원 (입학 전)',EXCLUDE:'입학 전 월 50만원 지원 제외 (PE 등)',MANUAL:'기본급 직접 입력'};
  function researcherBaseSettingsHTML(person,items){
    const editable=canEdit()&&!person.deleted_at;
    const kind=person.current_academic_stage==='DOCTOR'?'NRF':['INTERN','NOT_ENROLLED'].includes(person.current_academic_stage)?'TALENT':'MANUAL';
    return `<div class="stack">
      ${grid(['구분','시작월','종료월','월 금액','메모','관리'],items,x=>`<tr><td>${esc(BASE_SETTING_LABELS[x.kind])}</td><td>${esc(x.start_month)}</td><td>${esc(x.end_month||'계속')}</td>
        <td class="right">${x.kind==='EXCLUDE'?'지원 없음':x.amount_krw==null?'기본급 체계 금액':money(x.amount_krw)}</td><td>${esc(x.note||'—')}</td>
        <td>${editable?`<button type="button" class="danger" data-delete-base-setting="${x.id}">삭제</button>`:'—'}</td></tr>`)}
      ${editable?`<form id="base-setting" class="stack"><div class="formgrid three-responsive">
        <label>구분<select name="kind">${Object.entries(BASE_SETTING_LABELS).map(([k,t])=>`<option value="${k}" ${k===kind?'selected':''}>${t}</option>`).join('')}</select></label>
        <label>시작월<input type="month" name="start_month" min="2026-09" value="${kind==='TALENT'?'2026-09':S.month}" required/></label>
        <label>종료월 (선택)<input type="month" name="end_month" min="2026-09"/></label>
        <label id="base-setting-amount">월 금액 (원)<input type="number" name="amount_krw" min="0" step="1" value="${kind==='TALENT'?1000000:''}"/></label>
        <label>메모 (선택)<input name="note" maxlength="500"/></label></div>
        <p class="explain" id="base-setting-help"></p>
        <div class="actionbar"><button class="primary" type="submit">기본급 설정 저장</button><button type="button" class="drawer-cancel">닫기</button></div></form>`:''}</div>`;
  }
  async function researchers(){
    const qs=new URLSearchParams({sort:S.researcherSort,degree:S.researcherDegree});
    S.showDeletedResearchers=S.researcherView==='DELETED';
    if(S.showDeletedResearchers)qs.set('include_deleted','true');
    else qs.set('graduation_view',S.researcherView);
    const all=await api('/api/researchers?'+qs.toString());
    const rs=all.filter(r=>Boolean(r.deleted_at)===S.showDeletedResearchers);
    const expanded=rs.find(r=>r.id===S.selectedResearcher);
    const selected=expanded?.id||null;
    const tr=(expanded&&S.researcherRowMode==='track')?await api(`/api/researchers/${selected}/track`):[];
    const periods=(expanded&&S.researcherRowMode==='academic')?await api(`/api/researchers/${selected}/academic-history`):[];
    const baseSettings=(expanded&&S.researcherRowMode==='base')?await api(`/api/researchers/${selected}/base-settings`):[];
    const monthPreview=(expanded&&S.researcherRowMode==='academic')?await api(`/api/researchers/${selected}/monthly-status?year=${S.academicPreviewYear}`):null;
    $('main').innerHTML=`<section class="panel list-first-panel">
      <div class="list-header"><div><h3>연구원 목록</h3></div>
      ${canEdit()&&!S.showDeletedResearchers?`<button type="button" id="researcher-add-toggle" class="primary" aria-expanded="${S.researcherRegisterOpen}" aria-controls="researcher-registration-panel">${S.researcherRegisterOpen?'− 등록창 닫기':'+ 연구원 등록'}</button>`:''}</div>
      <div class="formgrid researcher-list-controls">
        <label>정렬<select id="researcher-sort">${[['doctor_admission','기본 정렬'],['registered','등록순 (오래된 순)'],['recent','등록순 (최근 순)'],['masters','석사 먼저'],['doctors','박사 먼저'],['name','이름순']].map(([v,t])=>`<option value="${v}" ${S.researcherSort===v?'selected':''}>${t}</option>`).join('')}</select></label>
        <label>학위 구분<select id="researcher-degree">${[['ALL','전체'],['MASTER','석사'],['DOCTOR','박사']].map(([v,t])=>`<option value="${v}" ${S.researcherDegree===v?'selected':''}>${t}</option>`).join('')}</select></label>
        <label>표시 대상<select id="researcher-view">${[['ACTIVE','재학생'],['GRADUATED','졸업 인원'],['ALL','전체 연구원'],...(canEdit()?[['DELETED','삭제된 연구원 (복구)']]:[])].map(([v,t])=>`<option value="${v}" ${S.researcherView===v?'selected':''}>${t}</option>`).join('')}</select></label>
      </div>
      ${canEdit()&&!S.showDeletedResearchers&&S.researcherRegisterOpen?registerResearcherHTML():''}
      ${grid(['연구원','학위','입학년월','졸업예정','학위과정','소속 학과','연구실 트랙','상태','관리'],rs,r=>{
        const active=r.id===selected&&S.researcherRowMode;
        const title=S.researcherRowMode==='track'?'트랙 변경 및 이력':S.researcherRowMode==='academic'?'학위과정 이력':S.researcherRowMode==='base'?'기본급 설정':'기본정보 수정';
        const actions=r.deleted_at?`<button type="button" data-toggle-researcher="${r.id}" data-mode="info">정보 보기</button>${canEdit()?`<button type="button" class="primary" data-restore-researcher="${r.id}">복구</button>${S.user.role==='APPROVER'?`<button type="button" class="danger" data-purge-researcher="${r.id}">영구 삭제</button>`:''}`:''}`:
          `<button type="button" data-toggle-researcher="${r.id}" data-mode="info" aria-expanded="${active==='info'}">${canEdit()?'기본정보 수정':'기본정보'}</button>
          <button type="button" data-toggle-researcher="${r.id}" data-mode="track" aria-expanded="${active==='track'}">${canEdit()?'트랙 변경':'트랙 이력'}</button>
          <button type="button" data-toggle-researcher="${r.id}" data-mode="academic" aria-expanded="${active==='academic'}">학위과정</button>
          <button type="button" data-toggle-researcher="${r.id}" data-mode="base" aria-expanded="${active==='base'}">기본급 설정</button>
          ${canEdit()?`${!r.is_graduated?`<button type="button" data-graduate-researcher="${r.id}">졸업</button>`:r.manual_graduated?`<button type="button" data-ungraduate-researcher="${r.id}">졸업 처리 취소</button>`:''}<button type="button" class="danger" data-delete-researcher="${r.id}">삭제</button>`:''}`;
        const row=`<tr data-scroll-anchor="researcher-${r.id}" class="${active?'selected-master-row':''}"><td><b>${esc(r.name)}</b></td><td>${esc(r.current_academic_label)}</td><td>${esc(r.admission_date?.slice(0,7)||'—')}</td><td>${esc(r.graduation_month||'—')}</td><td>${esc(r.admission_profile_pending?'미정':programLabel(r.official_program||r.degree))}</td><td>${esc(r.admission_profile_pending?'미정':deptLabel(r.department))}</td><td>${esc(trackLabel(r.current_internal_track)||'—')}</td><td>${r.deleted_at?'삭제됨':r.is_graduated?(r.graduation_method==='MANUAL'?'졸업 (직접)':'졸업 (자동)'):r.archived?'보관':r.current_internal_track==='TALENT'?'입학 예정':r.current_academic_stage==='INTERN'?'인턴':r.admission_profile_pending||r.current_academic_stage==='NOT_ENROLLED'?'입학 예정':'재학생'}</td><td class="row-actions">${actions}</td></tr>`;
        if(!active)return row;
        return row+`<tr class="expand-row"><td colspan="9"><div class="editor-drawer row-drawer" role="region" aria-label="${esc(r.name)} ${title}">
          <div class="drawer-heading"><div><h4>${esc(r.name)} · ${title}</h4><p class="muted small">${S.researcherRowMode==='track'?'월별 트랙 변경만 이력을 유지합니다.':S.researcherRowMode==='base'?'같은 구분·시작월로 저장하면 기존 설정을 덮어씁니다.':'일반 기본정보는 승인 없이 바로 수정할 수 있습니다.'}</p></div>
          <button type="button" class="drawer-cancel ghost">✕ 닫기</button></div>
          ${S.researcherRowMode==='track'?researcherTrackFormHTML(r,tr):S.researcherRowMode==='academic'?researcherAcademicHTML(r,periods,monthPreview):S.researcherRowMode==='base'?researcherBaseSettingsHTML(r,baseSettings):researcherBasicFormHTML(r)}
          </div></td></tr>`;
      })}</section>`;
    bindFixedAcademicMonths($('add-researcher'));
    bindFixedAcademicMonths($('researcher-edit'));
    bindFixedAcademicMonths($('advance-doctorate'));
    const closeDrawer=()=>{S.researcherRowMode=null;S.selectedTrackEvent=null;render();};
    if($('researcher-add-toggle'))$('researcher-add-toggle').onclick=()=>{S.researcherRegisterOpen=!S.researcherRegisterOpen;S.researcherRowMode=null;render();};
    ['researcher-add-close','researcher-add-cancel'].forEach(id=>{if($(id))$(id).onclick=()=>{S.researcherRegisterOpen=false;render();};});
    document.querySelectorAll('[data-toggle-researcher]').forEach(b=>b.onclick=()=>{
      const id=Number(b.dataset.toggleResearcher),mode=b.dataset.mode;
      const already=S.selectedResearcher===id&&S.researcherRowMode===mode;
      S.selectedResearcher=id;S.researcherRowMode=already?null:mode;S.selectedTrackEvent=null;S.researcherRegisterOpen=false;render();
    });
    document.querySelectorAll('.drawer-cancel').forEach(b=>b.onclick=closeDrawer);
    if($('researcher-view'))$('researcher-view').onchange=e=>{S.researcherView=e.target.value;S.researcherRegisterOpen=false;S.researcherRowMode=null;render();};
    if($('researcher-sort'))$('researcher-sort').onchange=e=>{S.researcherSort=e.target.value;S.researcherRowMode=null;render();};
    if($('researcher-degree'))$('researcher-degree').onchange=e=>{S.researcherDegree=e.target.value;S.researcherRowMode=null;render();};
    document.querySelectorAll('[data-graduate-researcher]').forEach(b=>b.onclick=async()=>{
      const rid=Number(b.dataset.graduateResearcher),r=rs.find(x=>x.id===rid);
      if(!confirm(`${r?.name||rid} 연구원을 졸업 인원으로 이동할까요? 급여·지급 원장은 변경하지 않습니다. 인건비 종료월도 필요하면 기본정보에서 확인하세요.`))return;
      try{await api(`/api/researchers/${rid}/graduate`,{graduated:true},'PATCH');notify('졸업 인원으로 이동했습니다.');S.selectedResearcher=null;S.researcherRowMode=null;await render();}catch(err){notify(explainError(err),true);}
    });
    document.querySelectorAll('[data-ungraduate-researcher]').forEach(b=>b.onclick=async()=>{
      const rid=Number(b.dataset.ungraduateResearcher);
      if(!confirm('수동 졸업 처리를 취소하고 재학생 목록으로 이동할까요?'))return;
      try{await api(`/api/researchers/${rid}/graduate`,{graduated:false},'PATCH');notify('재학생 목록으로 이동했습니다.');S.selectedResearcher=null;S.researcherRowMode=null;await render();}catch(err){notify(explainError(err),true);}
    });
    const registerForm=$('add-researcher');
    if(registerForm){
      const admissionInput=registerForm.querySelector('[name=admission_date]');
      const payInput=registerForm.querySelector('[name=payroll_start]');
      const programInput=registerForm.querySelector('[name=official_program]');
      admissionInput?.addEventListener('change',()=>{
        if(!admissionInput.value)return;
        const [y,m]=admissionInput.value.slice(0,7).split('-').map(Number);
        const idx=y*12+m-1-2,from=`${Math.floor(idx/12)}-${String(idx%12+1).padStart(2,'0')}`;
        payInput.value=from<START_MONTH?START_MONTH:from;
        payInput.dispatchEvent(new Event('change',{bubbles:true}));
      });
      // The doctorate stage is derived from the academic timeline; the
      // master-track selector is simply hidden while it cannot apply.
    }
    // Select the internal track only during an actual master's academic stage.
    // Before admission, show the current internship track and the selected enrollment track separately.
    const newReg=$('add-researcher');
    if(newReg){
      const syncNewAcademic=()=>{
        const program=newReg.querySelector('[name="official_program"]')?.value||'MASTER';
        const adm=newReg.querySelector('[name="admission_date"]')?.value||'';
        const pay=newReg.querySelector('[name="payroll_start"]')?.value||'';
        const koreanParts=new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit'}).formatToParts(new Date());
        const part=type=>koreanParts.find(x=>x.type===type)?.value||'';
        const nowKorean=`${part('year')}-${part('month')}`;
        const monthIndex=m=>{if(!m||!/^\d{4}-\d{2}$/.test(m))return null;const [yy,mm]=m.split('-').map(Number);return yy*12+mm;};
        const age=adm?monthIndex(nowKorean)-monthIndex(adm.slice(0,7)):null;
        const stage=program==='DOCTOR'?'DOCTOR':program==='INTEGRATED'&&age!==null&&age>=24?'DOCTOR':'MASTER';
        const beforeAdmission=age!==null&&age<0;
        const derivedDegree=beforeAdmission?(program==='DOCTOR'?'NOT_ENROLLED':'BACHELOR'):
          (program==='INTEGRATED'?(stage==='DOCTOR'?'INTEGRATED_DOCTOR':'INTEGRATED_MASTER'):program);
        const stageSelect=$('researcher-degree-auto');
        if(stageSelect)stageSelect.value=derivedDegree;
        const masterWrap=$('researcher-track-master-wrap'), doctorWrap=$('researcher-track-doctor-wrap');
        if(masterWrap)masterWrap.classList.toggle('hidden',stage==='DOCTOR');
        if(doctorWrap)doctorWrap.classList.toggle('hidden',stage!=='DOCTOR');
        const selection=$('researcher-track-master');
        if(selection)selection.disabled=stage==='DOCTOR';
        const stageNote=$('researcher-stage-new');
        if(stageNote){
          const prevTwo=adm&&age!==null&&age<0&&age>=-2;
          const intern=prevTwo&&nowKorean>=START_MONTH&&(!pay||pay<=nowKorean);
          const track=stage==='DOCTOR'?'박사 (자동)':trackLabel(selection?.value||'MASTER');
          stageNote.textContent=beforeAdmission
            ? `현재 연구실 트랙: ${intern?'인턴':'입학 전'} · 입학 후 연구실 트랙: ${track}`
            : `연구실 트랙: ${track}`;
        }
      };
      ['official_program','admission_date','payroll_start'].forEach(n=>{
        const el=newReg.querySelector(`[name="${n}"]`);
        el?.addEventListener('change',syncNewAcademic);
        el?.addEventListener('input',syncNewAcademic);
      });
      $('researcher-track-master')?.addEventListener('change',syncNewAcademic);
      syncNewAcademic();
    }
    bindForm('add-researcher',async d=>{const result=await api('/api/researchers',{...d,graduation_month:d.graduation_month||null,payroll_end:d.payroll_end||null,admission_date:d.admission_date||null,
        birth_date:d.birth_date||null,
        track:d.official_program==='DOCTOR'?'DOCTOR':(d.track||'MASTER')});S.researcherRegisterOpen=false;S.selectedResearcher=result.id;S.researcherRowMode=null;return '연구원을 등록했습니다.';});
    bindForm('researcher-edit',async d=>{
      const result=await api(`/api/researchers/${selected}`,{
        name:d.name,department:d.department,official_program:d.official_program,
        birth_date:d.birth_date||null,admission_date:d.admission_date||null,internship_start:d.internship_start||null,
        payroll_start:d.payroll_start,payroll_end:d.payroll_end||null,
        graduation_month:d.graduation_month||null,archived:d.archived==='true'
      },'PATCH');
      return result.existing_finalized_months?.length?'정보를 저장했습니다. 기존 확정자료는 보존되므로 계산 결과를 재확인해 주세요.':'연구원 기본정보를 저장했습니다.';
    });
    const baseForm=$('base-setting');
    if(baseForm){
      const amount=baseForm.querySelector('[name=amount_krw]');
      const syncKind=()=>{
        const kind=baseForm.querySelector('[name=kind]').value;
        $('base-setting-amount').classList.toggle('hidden',kind==='EXCLUDE');
        amount.required=kind==='TALENT'||kind==='MANUAL';
        $('base-setting-help').textContent={
          NRF:'박사 단계인 달에 연구장려금 선정 기본급(전자전기 50만원, 지능형에너지 150만원)을 적용합니다. 다른 금액일 때만 월 금액을 입력하세요.',
          TALENT:'입학 전까지 이 금액을 지급하고 입학 전 월 50만원 지원은 적용하지 않습니다. 입학월부터는 석사·박사 기본급으로 바뀝니다. 2026년분은 결정인건비 화면(2027년 1월부터)에 나오지 않습니다.',
          EXCLUDE:'이 기간에는 입학 전 월 50만원을 지급하지 않습니다.',
          MANUAL:'해당 기간의 기본급을 입력한 금액으로 바꿉니다. 과제 인센티브는 그대로 더해집니다.'}[kind];
      };
      baseForm.querySelector('[name=kind]').addEventListener('change',e=>{amount.value=e.target.value==='TALENT'?1000000:'';syncKind();});
      syncKind();
    }
    bindForm('base-setting',async d=>{await api(`/api/researchers/${selected}/base-settings`,{kind:d.kind,start_month:d.start_month,end_month:d.end_month||null,
      amount_krw:d.amount_krw===''?null:Number(d.amount_krw),note:d.note});return '기본급 설정을 저장했습니다.';});
    document.querySelectorAll('[data-delete-base-setting]').forEach(b=>b.onclick=async()=>{
      if(!confirm('이 기본급 설정을 삭제할까요? 해당 기간의 결정인건비가 다시 계산됩니다.'))return;
      try{await api(`/api/researchers/${selected}/base-settings/${b.dataset.deleteBaseSetting}`,undefined,'DELETE');notify('기본급 설정을 삭제했습니다.');await render();}catch(err){notify(explainError(err),true);}
    });
    $('academic-preview-year')?.addEventListener('change',e=>{S.academicPreviewYear=Number(e.target.value);render();});
    bindForm('advance-doctorate',async d=>{const result=await api(`/api/researchers/${selected}/advance-doctorate`,{start_month:d.start_month,admission_date:d.admission_date,graduation_month:d.graduation_month||null});return '같은 연구원에 박사 진학을 기록했습니다. 기존 석사 기록은 유지됩니다.';});
    bindForm('track-request',async d=>{await api(`/api/researchers/${selected}/track`,d);return '트랙 변경사항을 적용했습니다.';});
    $('track-correction-select')?.addEventListener('change',e=>{S.selectedTrackEvent=Number(e.target.value);render();});
    bindForm('correct-track-record',async d=>{
      const tid=Number($('track-correction-select')?.value);
      await api(`/api/researchers/${selected}/track/${tid}`,{from_month:d.from_month,to_track:d.to_track},'PATCH');
      return '트랙 오등록 기록을 정정했습니다.';
    });
    if($('retro-preview'))$('retro-preview').onclick=async()=>{try{
      const m=document.querySelector('#track-request [name=from_month]').value;
      const r=await api(`/api/researchers/${selected}/withdrawal-preview?month=${m}`);
      $('retro-result').innerHTML=`<div class="callout"><b>소급 기본급 차액 추산: ${money(r.estimated_base_difference)}</b><p class="small">${esc(r.warning)}</p></div>`+
        grid(['과거 월','기존 기본급','석사 재산정','차액'],r.months,x=>`<tr><td>${esc(x.month)}</td><td>${money(x.old_base)}</td><td>${money(x.new_base)}</td><td class="numneg">${money(x.difference)}</td></tr>`);
    }catch(e){notify(explainError(e),true);}};
    document.querySelectorAll('[data-delete-researcher]').forEach(b=>b.onclick=async()=>{
      const rid=Number(b.dataset.deleteResearcher),r=rs.find(x=>x.id===rid);
      if(!confirm(`${r?.name||rid} 연구원을 삭제할까요? 사용 기록이 있으면 영구 삭제하지 않고 목록에서 숨깁니다.`))return;
      try{const result=await api(`/api/researchers/${rid}`,undefined,'DELETE');S.researcherRowMode=null;S.selectedResearcher=null;notify(result.notice);await render();}catch(err){notify(explainError(err),true);}
    });
    document.querySelectorAll('[data-purge-researcher]').forEach(b=>b.onclick=async()=>{
      if(!confirm('영구 삭제하면 복구할 수 없습니다. 급여·환수·참여·증빙기록이 있으면 차단됩니다. 진행할까요?'))return;
      try{await api(`/api/researchers/${b.dataset.purgeResearcher}/permanent`,undefined,'DELETE');notify('연구원을 영구 삭제했습니다.');await render();}
      catch(err){notify(explainError(err),true);}
    });
    document.querySelectorAll('[data-restore-researcher]').forEach(b=>b.onclick=async()=>{
      try{await api(`/api/researchers/${b.dataset.restoreResearcher}/restore`,{});S.researcherRowMode=null;notify('연구원을 복구했습니다.');await render();}catch(err){notify(explainError(err),true);}
    });
  }

  function projectInfoEditorHTML(p){
    return `<form id="edit-project"><div class="formgrid four">
        <label>수행기관 / 기업명<input name="sponsor" value="${esc(p.sponsor)}" maxlength="160" required/></label>
        <label>과제 공식 명칭<input name="name" value="${esc(p.name)}" maxlength="240" required/></label>
        <label>과제 종류<select name="kind"><option value="NATIONAL" ${p.kind==='NATIONAL'?'selected':''}>국가과제</option><option value="COMPANY" ${p.kind==='COMPANY'?'selected':''}>기업과제</option><option value="OTHER" ${p.kind==='OTHER'?'selected':''}>기타</option></select></label>
        <label>진행 상태<select name="status">${PROJECT_STATUSES.map(st=>`<option value="${st}" ${st===p.status?'selected':''}>${stateLabel(st)}</option>`).join('')}</select></label>
        <label>참여인력 배정<select name="requires_assignment" aria-label="참여인력 배정 필요 여부"><option value="1" ${p.requires_assignment!==0?'selected':''}>필요</option><option value="0" ${p.requires_assignment===0?'selected':''}>불필요</option></select></label>
        <label>과제 시작일<input name="start_date" type="date" value="${esc(p.start_date)}"/></label>
        <label>과제 종료일<input name="end_date" type="date" value="${esc(p.end_date)}"/></label>
        <label class="pool-option"><input type="checkbox" name="pooling" value="1" ${p.pooling?'checked':''}> 풀링제 적용</label>
        <label class="wide-field">비고 및 과제 설명<textarea name="note" maxlength="2000">${esc(p.note||'')}</textarea></label>
      </div><div class="actionbar project-edit-actions"><button class="primary" type="submit">변경사항 저장</button>
        <button type="button" class="danger" data-delete-project="${p.id}">영구 삭제</button></div></form>`;
  }
  function registerProjectHTML(){
    return `<div class="editor-drawer registration-drawer" id="project-registration-panel" role="region" aria-label="과제 등록">
      <div class="drawer-heading"><div><h4>새 과제 등록</h4><p class="muted small">등록 후 과제명·기업명·기간 등 모든 기본정보를 수정할 수 있습니다.</p></div>
      <button type="button" class="ghost project-add-close">✕ 닫기</button></div>
      <form id="new-project"><div class="formgrid four">
        <label>기업·기관명<input name="sponsor" maxlength="160" required/></label>
        <label>과제 공식 명칭<input name="name" maxlength="240" required/></label>
        <label>과제 종류<select name="kind"><option value="NATIONAL">국가과제</option><option value="COMPANY">기업과제</option><option value="OTHER">기타</option></select></label>
        <label>상태<select name="status"><option value="PLANNED">계획</option><option value="ACTIVE">진행 중</option><option value="COMPLETED">완료</option></select></label>
        <label>참여인력 배정<select name="requires_assignment" aria-label="참여인력 배정 필요 여부"><option value="1" selected>필요</option><option value="0">불필요</option></select></label>
        <label>시작일<input type="date" name="start_date"/></label><label>종료일<input type="date" name="end_date"/></label>
        <label class="pool-option"><input type="checkbox" name="pooling" value="1" checked> 풀링제 적용</label>
        <label class="wide-field">과제 비고<textarea name="note" maxlength="2000" placeholder="선택 입력"></textarea></label>
      </div><div class="actionbar"><button class="primary" type="submit">과제 등록 완료</button><button type="button" class="project-add-close">취소</button></div></form></div>`;
  }


  // The canonical order is the 연구원 page's 기본 정렬, with leads first.
  const researcherDisplayOrder = (a,b,rank) =>
    (rank.get(a.researcher_id)??Number.MAX_SAFE_INTEGER)-(rank.get(b.researcher_id)??Number.MAX_SAFE_INTEGER)
    || a.name.localeCompare(b.name,'ko');
  function groupAssignmentPeriods(assignments,rank){
    const groups=new Map();
    for(const entry of assignments){
      const id=entry.researcher_id;
      if(!groups.has(id))groups.set(id,{researcher_id:id,name:entry.researcher_name,periods:[]});
      for(const period of entry.role_periods||[entry]){
        groups.get(id).periods.push({...entry,...period,key:`${entry.id}-${period.start_month}`});
      }
    }
    const people=[...groups.values()];
    for(const person of people){
      person.periods.sort((a,b)=>a.start_month.localeCompare(b.start_month)||a.end_month.localeCompare(b.end_month));
    }
    const lead=person=>Number(person.periods.some(period=>period.role==='LEAD'));
    return people.sort((a,b)=>lead(b)-lead(a)||researcherDisplayOrder(a,b,rank));
  }

  function resetAssignmentEditor(){
    S.assignmentAddOpen=false;S.assignmentEditKey=null;
    S.assignmentResearcher=null;S.assignmentRole=null;S.assignmentSelected=[];
  }

  function assignmentPeriodFormHTML(entry,researchers,firstMonth,lastMonth){
    const missing=!researchers.some(r=>r.id===entry.researcher_id);
    const bounds=`min="${esc(firstMonth)}" max="${esc(lastMonth)}"`;
    return `<form id="project-assignment-edit-${entry.id}" class="assignment-period-form" data-assignment-edit="${entry.id}"
      data-period-researcher="${entry.researcher_id}"
      data-period-role="${esc(entry.role)}" data-period-start="${esc(entry.start_month)}" data-period-end="${esc(entry.end_month)}"
      aria-label="${esc(entry.start_month)} ~ ${esc(entry.end_month)} 참여기간 수정">
      <div class="formgrid four">
        <label>연구원<select name="researcher_id" required>
          ${missing?`<option value="" selected disabled>${esc(entry.researcher_name)} · 연구원 선택 필요</option>`:''}
          ${researchers.map(r=>`<option value="${r.id}" ${r.id===entry.researcher_id?'selected':''}>${esc(r.name)}</option>`).join('')}
        </select></label>
        <label>배정 역할<select name="role" required>
          ${Object.entries(ROLE_LABELS).map(([role,label])=>`<option value="${role}" ${role===entry.role?'selected':''}>${role==='INTERN'?'인턴 (입학 후 실무참여)':label}</option>`).join('')}
        </select></label>
        <label>시작월<input name="start_month" type="month" ${bounds} value="${esc(entry.start_month)}" required/></label>
        <label>종료월<input name="end_month" type="month" ${bounds} value="${esc(entry.end_month)}" required/></label>
      </div><div class="actionbar assignment-period-actions">
        <button type="submit" class="primary">변경사항 저장</button>
        <button type="button" data-close-assignment-edit>취소</button>
        <button type="button" class="danger" data-remove-assignment="${entry.id}">이 기간 삭제</button>
      </div>
    </form>`;
  }

  function assignmentEditorHTML(p,allResearchers){
    const editable=canEdit()&&Boolean(p.start_date);
    const minYear=Number(p.start_date.slice(0,4));
    const maxYear=Number(p.end_date.slice(0,4));
    const years=Array.from({length:maxYear-minYear+1},(_,i)=>minYear+i);
    const rank=new Map(allResearchers.map((r,i)=>[r.id,i]));
    const chosen=allResearchers.find(r=>r.id===S.assignmentResearcher);
    // A researcher is *not* assigned just because the picker shows that name.
    // Open the monthly editor only after both choices were made explicitly.
    const adding=editable&&S.assignmentAddOpen;
    const editing=adding&&Boolean(chosen)&&Object.hasOwn(ROLE_LABELS,S.assignmentRole);
    const firstMonth=p.start_date.slice(0,7),lastMonth=p.end_date.slice(0,7);
    const monthValid=m=>firstMonth<=m&&m<=lastMonth;
    const current=groupAssignmentPeriods(p.assignments,rank);
    const summary=current.length?`<div class="table-wrap"><table class="participation-people-table assignment-current-table grouped-participation-table">
      <thead><tr><th>연구원</th><th>배정 역할</th><th>참여기간</th>${editable?'<th class="assignment-edit-heading">관리</th>':''}</tr></thead>
      ${current.map(person=>{
        const expanded=editable&&person.periods.some(period=>period.key===S.assignmentEditKey);
        const span=person.periods.length+Number(expanded);
        return `<tbody aria-label="${esc(person.name)}">${person.periods.map((period,index)=>{
          const open=expanded&&S.assignmentEditKey===period.key;
          const role=ROLE_LABELS[period.role];
          return `<tr ${editable?`data-assignment-row="${period.key}" class="assignment-editable-row ${open?'selected-master-row':''}"`:''}>
            ${index===0?`<th scope="rowgroup" rowspan="${span}" class="assignment-name">${esc(person.name)}</th>`:''}
            <td>${role}</td><td>${esc(period.start_month)} ~ ${esc(period.end_month)}</td>
            ${editable?`<td class="assignment-edit-heading"><button id="assignment-edit-toggle-${period.key}" type="button"
              aria-label="${esc(person.name)} ${role} ${esc(period.start_month)} ~ ${esc(period.end_month)} ${open?'편집 닫기':'수정'}" aria-expanded="${open}">${open?'닫기':'수정'}</button></td>`:''}
          </tr>${open?`<tr class="assignment-period-row"><td colspan="3">
            ${assignmentPeriodFormHTML(period,allResearchers,firstMonth,lastMonth)}
          </td></tr>`:''}`;
        }).join('')}</tbody>`;
      }).join('')}</table></div>`:'<div class="empty">등록된 참여인력이 없습니다.</div>';
    const monthRows=editing?years.map((year,index)=>{
      const months=Array.from({length:12},(_,i)=>`${String(year).padStart(4,'0')}-${String(i+1).padStart(2,'0')}`);
      const cells=months.map(m=>{
        const entry=p.assignments.find(a=>a.researcher_id===chosen.id&&a.start_month<=m&&a.end_month>=m);
        const role=assignmentRoleInMonth(entry,m);
        const kind=ROLE_STYLES[role]||'empty';
        const state=ROLE_LABELS[role]||'미배정';
        return `<td><button type="button" class="assignment-cell ${kind}" data-assignment-month="${m}" data-assignment-person="${chosen.id}"
          aria-label="${esc(chosen.name)} ${m} ${state}" title="${esc(chosen.name)} · ${m} · ${state}"
          aria-pressed="false" ${!monthValid(m)?'disabled':''}></button></td>`;
      }).join('');
      return `<tr class="assignment-year-row ${index===0?'first-year':''}">
        ${index===0?`<th scope="rowgroup" class="assignment-person" rowspan="${years.length}">${esc(chosen.name)}</th>`:''}
        <th scope="row" class="assignment-year">${year}년</th>${cells}</tr>`;
    }).join(''):'';
    const dropdown=`<option value="">연구원 선택</option>`+
      allResearchers.map(r=>`<option value="${r.id}" ${chosen?.id===r.id?'selected':''}>${esc(r.name)}</option>`).join('');
    return `<div class="assignment-editor" id="assignment-editor" role="region" aria-label="참여인력 관리">
      <div class="assignment-summary-heading">
        <h5 class="assignment-current-title">배정된 참여인력 · ${current.length}명</h5>
        ${editable?`<button type="button" id="assignment-add-toggle" class="${adding?'':'primary'}" aria-expanded="${adding}">${adding?'추가 닫기':'+ 참여인력 추가'}</button>`:''}
      </div>
      ${summary}
      ${!p.start_date?'<p class="explain">과제 기간을 입력하면 참여인력을 배정할 수 있습니다.</p>':''}
      ${adding?`<div class="assignment-add-panel"><div class="assignment-toolbar multi-year">
        <label>연구원<select id="assignment-researcher" aria-label="배정할 연구원">${dropdown}</select></label>
        <label>배정 역할<select id="assignment-role" aria-label="배정할 역할">
          <option value="">배정 역할 선택</option>
          <option value="PARTICIPANT" ${S.assignmentRole==='PARTICIPANT'?'selected':''}>실무참여 · 월 30만원*</option>
          <option value="LEAD" ${S.assignmentRole==='LEAD'?'selected':''}>실무책임 · 월 60만원*</option>
          <option value="INTERN" ${S.assignmentRole==='INTERN'?'selected':''}>인턴 (입학 후 실무참여)</option>
        </select></label></div>`:''}
      ${editing?`<div class="assignment-month-editor" aria-label="${esc(chosen.name)} 월별 배정 편집">
        <h5 class="assignment-current-title">${esc(chosen.name)} · 월별 참여기간 편집</h5>
        <div class="assignment-legend"><span><i class="lead"></i> 실무책임</span><span><i class="participant"></i> 실무참여</span><span><i class="intern"></i> 인턴</span><span><i class="empty"></i> 미배정</span>
          <span class="muted small">* 기업과제·기타는 역할 인센티브 적용(책임 60만원/참여 30만원) · 국가과제는 미적용 · 지급 편성과는 별도</span></div>
        <div class="table-wrap assignment-timeline-wrap" id="assignment-timeline-scroll"><table class="assignment-timeline multi-year-table">
          <thead><tr><th class="assignment-person">연구원</th><th class="assignment-year">연도</th>
            ${Array.from({length:12},(_,i)=>`<th>${i+1}월</th>`).join('')}</tr></thead>
          <tbody>${monthRows}</tbody></table></div>
        <div class="assignment-selection-box">
          <div class="assignment-range-label" id="assignment-range-label">월 칸을 클릭하거나 드래그해 선택</div>
          <div class="actionbar"><button type="button" class="primary" id="assignment-set">선택 월에 역할 적용</button>
            <button type="button" id="assignment-clear">선택 월 참여 제외</button>
            <button type="button" id="assignment-unselect">선택 초기화</button>
            <span class="muted small">클릭: 선택/해제 · 드래그: 기간 선택 · 여러 연도 동시 선택 가능</span></div></div>
      </div>`:''}
      ${adding?'</div>':''}
    </div>`;
  }

  function projectParticipationOverviewHTML(projects,researcherRank){
    if(!projects.length)return '<div class="empty">조회 가능한 과제가 없습니다.</div>';
    const groups=PROJECT_KINDS.filter(kind=>projects.some(p=>p.kind===kind));
    return `<div class="participation-overview">${groups.map(kind=>{
      const items=projects.filter(p=>p.kind===kind).sort((a,b)=>a.sponsor.localeCompare(b.sponsor,'ko')||a.name.localeCompare(b.name,'ko'));
      return `<section class="project-kind-group"><div class="project-kind-heading"><h4>${kindLabel(kind)}</h4><span>${items.length}개 과제</span></div>
        ${items.map(p=>{
          const participants=groupAssignmentPeriods(p.assignments,researcherRank);
          return `<div class="participation-overview-project"><div class="space-between participation-overview-heading">
              <div><b>${esc(p.name)}</b><small>${esc(p.sponsor)} · ${esc(projectPeriod(p))} · ${participants.length}명</small></div>
              <button type="button" data-overview-open-project="${p.id}">${canEdit()?'참여인력 편집':'참여기간 보기'}</button></div>
            ${participants.length?`<div class="table-wrap"><table class="participation-people-table grouped-participation-table"><thead><tr><th>연구원</th><th>역할</th><th>참여기간</th></tr></thead>
              ${participants.map(person=>`<tbody aria-label="${esc(person.name)}">${person.periods.map((period,index)=>`<tr>
                ${index===0?`<th scope="rowgroup" rowspan="${person.periods.length}" class="assignment-name">${esc(person.name)}</th>`:''}
                <td>${ROLE_LABELS[period.role]}</td><td>${esc(period.start_month)} ~ ${esc(period.end_month)}</td>
              </tr>`).join('')}</tbody>`).join('')}</table></div>`:'<div class="muted small">등록된 참여인력이 없습니다.</div>'}</div>`;
        }).join('')}</section>`;
    }).join('')}</div>`;
  }

  function projectCards(items){
    if(!items.length)return '<div class="empty">선택한 조건의 과제가 없습니다.</div>';
    return `<div class="project-card-grid">${items.map(p=>{
      const period=p.start_date&&p.end_date
        ? `<time datetime="${esc(p.start_date)}">${esc(p.start_date.replaceAll('-','.'))}</time> ~ <time datetime="${esc(p.end_date)}">${esc(p.end_date.replaceAll('-','.'))}</time>`
        : '기간 미정';
      const metadata=`${p.pooling?'풀링제 · ':''}${p.sponsor} · ${kindLabel(p.kind)}`;
      return `<article class="project-card" aria-labelledby="project-name-${p.id}">
        <div class="project-card-heading"><h4 id="project-name-${p.id}" title="${esc(p.name)}">${esc(p.name)}</h4>${p.deleted_at?kw('neutral','삭제됨'):projectStatusPill(p.displayStatus)}</div>
        <div class="project-card-meta"><div class="project-card-sponsor" title="${esc(metadata)}">${esc(metadata)}</div>
          ${canEdit()?(p.deleted_at
             ? `<button type="button" data-restore-project="${p.id}">복구</button>`
             : `<button type="button" data-manage-project="${p.id}" aria-haspopup="dialog" aria-label="${esc(p.name)} 관리">관리</button>`)
            : ''}</div>
        <div class="project-card-period">${period}</div></article>`;
    }).join('')}</div>`;
  }

  function projectDate(){
    const parts=Object.fromEntries(projectDateFormat.formatToParts(new Date()).map(({type,value})=>[type,value]));
    return `${parts.year}-${parts.month}-${parts.day}`;
  }
  function projectDisplayStatus(project,today){
    if(project.status==='ENDED' || (project.status==='ACTIVE' && project.end_date && project.end_date<today)){
      return 'COMPLETED';
    }
    return project.status;
  }

  function projectManagementDialog(project,researchers){
    const assignmentView=S.projectRowMode==='assignments'&&project.requires_assignment!==0;
    return `<dialog class="project-management-dialog" id="project-management" aria-labelledby="project-management-title">
      <header class="project-management-heading"><h3 id="project-management-title">${esc(project.name)}</h3>
        <button type="button" id="project-management-close" class="ghost" autofocus>닫기</button></header>
      ${project.requires_assignment!==0?`<div class="chiprow project-management-views" role="group" aria-label="과제 관리">
        <button type="button" class="chip ${!assignmentView?'active':''}" id="project-manage-info" aria-pressed="${!assignmentView}">정보 수정</button>
        <button type="button" class="chip ${assignmentView?'active':''}" id="project-manage-assignments" aria-pressed="${assignmentView}">참여인력</button></div>`:''}
      ${assignmentView?assignmentEditorHTML(project,researchers):projectInfoEditorHTML(project)}
    </dialog>`;
  }
  async function projects(){
    S.showDeletedProjects=false;
    const ps=await api('/api/projects');
    const selected=ps.find(p=>p.id===S.selectedProject);
    const detail=selected&&['details','assignments'].includes(S.projectRowMode)?await api(`/api/projects/${selected.id}`):null;
    if(detail&&S.projectRowMode==='details'){
      detail.monthly=await api(`/api/projects/${detail.id}/monthly?month=${S.month}`);
      detail.irimWorkspace=await api(`/api/projects/${detail.id}/irim-workspace`);
      if(S.irimProject!==detail.id){S.irimProject=detail.id;S.irimPreviewInfo=null;S.projectIrimMode='view';}
    }
    if(!['ALL',...PROJECT_KINDS].includes(S.projectType)) S.projectType='ALL';
    if(!['ALL',...PROJECT_STATUSES].includes(S.projectFilter)) S.projectFilter='ALL';
    const displayProjects=S.projectDisplay==='participants'?ps.filter(p=>p.requires_assignment!==0):ps;
    const byType=S.projectType==='ALL'?displayProjects:displayProjects.filter(x=>x.kind===S.projectType);
    const agencies=[...new Set(byType.map(x=>x.sponsor))].sort((a,b)=>a.localeCompare(b,'ko'));
    if(S.projectAgency!=='ALL'&&!agencies.includes(S.projectAgency))S.projectAgency='ALL';
    const byAgency=S.projectAgency==='ALL'?byType:byType.filter(x=>x.sponsor===S.projectAgency);
    const today=projectDate();
    const filtered=byAgency.map(p=>({...p,displayStatus:projectDisplayStatus(p,today)}))
      .filter(p=>S.projectFilter==='ALL'?p.displayStatus!=='COMPLETED':p.displayStatus===S.projectFilter)
      .sort((a,b)=>PROJECT_STATUSES.indexOf(a.displayStatus)-PROJECT_STATUSES.indexOf(b.displayStatus)
        || (b.start_date||'').localeCompare(a.start_date||'')
        || a.name.localeCompare(b.name,'ko') || a.id-b.id);
    const [overviewData,orderedResearchers]=S.projectDisplay==='participants'
      ?await Promise.all([api('/api/projects/participation-overview'),api('/api/researchers?sort=doctor_admission')])
      :[{projects:[]},[]];
    const overview=overviewData.projects;
    const researcherRank=new Map(orderedResearchers.map((r,i)=>[r.id,i]));
    const rs=canEdit()&&detail&&['details','assignments'].includes(S.projectRowMode)?await api('/api/researchers'):[];
    if(canEdit()&&detail&&S.projectRowMode==='assignments'&&S.assignmentResearcher&&!rs.some(x=>x.id===S.assignmentResearcher)){S.assignmentResearcher=null;S.assignmentRole=null;S.assignmentSelected=[];}
    const users=[];
    const showingList=S.projectDisplay==='list';
    $('main').innerHTML=`<section class="panel list-first-panel project-index">
      <div class="list-header project-heading-toolbar"><div><h3>${showingList?'과제 목록':'과제별 참여인력 현황'}</h3></div>
      <div class="inline project-heading-actions"><div class="chiprow project-view-toggle"><button type="button" id="project-view-list" class="chip ${showingList?'active':''}" aria-pressed="${showingList}">과제 목록</button>
       <button type="button" id="project-view-participants" class="chip ${!showingList?'active':''}" aria-pressed="${!showingList}">참여인력 현황</button></div>
      ${canEdit()&&S.projectDisplay==='list'?`<button type="button" class="primary" id="project-add-toggle" aria-expanded="${S.projectRegisterOpen}" aria-controls="project-registration-panel">${S.projectRegisterOpen?'− 등록창 닫기':'+ 과제 등록'}</button>`:''}</div></div>
      <div class="project-list-filters">
        <div class="chiprow project-category-filters" role="group" aria-label="과제 구분">${['ALL',...PROJECT_KINDS].map(k=>`<button type="button" data-project-type="${k}" class="chip ${S.projectType===k?'active':''}" aria-pressed="${S.projectType===k}">${k==='ALL'?'전체':kindLabel(k)}</button>`).join('')}</div>
        <div class="project-secondary-filters">
          <select id="project-agency-filter" aria-label="수행기관"><option value="ALL">전체 기관</option>${agencies.map(a=>`<option value="${esc(a)}" ${S.projectAgency===a?'selected':''}>${esc(a)}</option>`).join('')}</select>
          <select id="project-status-filter" aria-label="진행 상태">${['ALL',...PROJECT_STATUSES].map(status=>`<option value="${status}" ${S.projectFilter===status?'selected':''}>${status==='ALL'?'진행·계획':stateLabel(status)}</option>`).join('')}</select>
        </div>
      </div>
      ${canEdit()&&!S.showDeletedProjects&&S.projectRegisterOpen&&S.projectDisplay==='list'?registerProjectHTML():''}
      ${showingList?projectCards(filtered):projectParticipationOverviewHTML(overview.filter(p=>filtered.some(item=>item.id===p.id)),researcherRank)}</section>
      ${showingList&&selected&&['edit','assignments'].includes(S.projectRowMode)?projectManagementDialog(detail||selected,rs):''}
      ${S.projectDisplay==='list'&&detail&&S.projectRowMode==='details'?(detail.deleted_at?`<section class="panel"><h3>${esc(detail.name)} — 삭제된 과제</h3><p class="explain">삭제된 과제의 연결된 기록은 보존됩니다. 수정하려면 먼저 복구하세요.</p></section>`:projectDetailHTML(detail,rs,users)):''}
      ${canEdit()&&S.projectDisplay==='list'?`<div class="project-reset-footer"><button type="button" class="project-reset-button" id="project-reset-all" title="프로젝트 목록의 맨 아래에 배치한 초기화 기능">과제 전체 초기화</button></div>`:''}`;
    if($('project-view-list'))$('project-view-list').onclick=()=>{S.projectDisplay='list';S.projectRowMode=null;S.selectedProject=null;render();};
    if($('project-view-participants'))$('project-view-participants').onclick=()=>{S.projectDisplay='participants';S.projectRowMode=null;S.selectedProject=null;S.projectRegisterOpen=false;render();};
    document.querySelectorAll('[data-overview-open-project]').forEach(b=>b.onclick=()=>{
      S.projectDisplay='list';S.selectedProject=Number(b.dataset.overviewOpenProject);S.projectRowMode='assignments';
      resetAssignmentEditor();render();
    });
    if($('project-add-toggle'))$('project-add-toggle').onclick=()=>{S.projectRegisterOpen=!S.projectRegisterOpen;S.projectRowMode=null;render();};
    if($('project-reset-all'))$('project-reset-all').onclick=async()=>{
      const agreed=prompt('현재 등록된 모든 과제를 영구 삭제합니다. 연결된 급여·지급·정산·증빙이 있으면 전체 초기화가 취소됩니다. 계속하려면 “초기화”를 입력하세요.');
      if(agreed!=='초기화')return;
      const b=$('project-reset-all');b.disabled=true;
      try{const result=await api('/api/projects/reset-all',{confirm_text:'초기화'});
        S.selectedProject=null;S.projectRowMode=null;S.projectRegisterOpen=false;notify(`${result.deleted_count}개 과제를 영구 삭제했습니다. 새로 등록할 수 있습니다.`);await render();
      }catch(e){notify(explainError(e),true);b.disabled=false;}
    };
    document.querySelectorAll('.project-add-close').forEach(b=>b.onclick=()=>{S.projectRegisterOpen=false;render();});
    for(const id of ['new-project','edit-project']){
      const f=$(id);if(!f)continue;
      const {kind,pooling}=f.elements;
      const updatePool=reset=>{
        pooling.disabled=kind.value!=='NATIONAL';
        if(reset||pooling.disabled)pooling.checked=!pooling.disabled;
        pooling.parentElement.hidden=pooling.disabled;
      };
      updatePool(false);kind.onchange=()=>updatePool(true);
    }
    bindForm('new-project',async (d,f)=>{d.pooling=Number(f.elements.pooling.checked);const r=await api('/api/projects',d);
      S.projectType='ALL';S.projectAgency='ALL';S.projectFilter='ALL';
      S.projectRegisterOpen=false;S.selectedProject=r.id;S.projectRowMode='edit';return '과제를 등록했습니다.';});
    bindForm('edit-project',async (d,f)=>{d.pooling=Number(f.elements.pooling.checked);
      const supported=['sponsor','name','kind','start_date','end_date','status','note','requires_assignment','pooling'];
      const payload=Object.fromEntries(supported.filter(key=>Object.hasOwn(d,key)).map(key=>[key,d[key]]));
      if(!payload.name||!payload.sponsor)throw Error('과제명과 수행기관을 확인해 주세요.');
      payload.requires_assignment=Number(payload.requires_assignment);
      const result=await api(`/api/projects/${S.selectedProject}`,payload,'PATCH');
      return result.assignment_notice||result.warning||(result.financial_recheck?'과제 정보를 저장했습니다. 관련 급여 계산을 재확인하세요.':'과제 기본정보를 저장했습니다.');
    });
    $('project-status-filter').onchange=e=>{S.projectFilter=e.target.value;S.projectRowMode=null;render();};
    document.querySelectorAll('[data-project-type]').forEach(b=>b.onclick=()=>{S.projectType=b.dataset.projectType;S.projectAgency='ALL';S.projectRowMode=null;render();});
    if($('project-agency-filter'))$('project-agency-filter').onchange=e=>{S.projectAgency=e.target.value;S.projectRowMode=null;render();};
    document.querySelectorAll('[data-manage-project]').forEach(b=>b.onclick=()=>{
      S.selectedProject=Number(b.dataset.manageProject);
      S.projectRowMode='edit';S.projectRegisterOpen=false;render();
    });
    const dialog=$('project-management');
    if(dialog){
      dialog.onclose=()=>{
        if(!dialog.isConnected)return;
        document.body.append($('toast'));
        S.projectRowMode=null;
        const trigger=document.querySelector(`[data-manage-project="${selected.id}"]`)||$('project-status-filter');
        trigger?.focus({preventScroll:true});
      };
      $('project-management-close').onclick=()=>dialog.close();
      if($('project-manage-info'))$('project-manage-info').onclick=()=>{
        if(S.projectRowMode==='edit')return;
        S.projectRowMode='edit';render();
      };
      if($('project-manage-assignments'))$('project-manage-assignments').onclick=()=>{
        if(S.projectRowMode==='assignments')return;
        S.projectRowMode='assignments';
        resetAssignmentEditor();render();
      };
      dialog.showModal();
      dialog.append($('toast'));
    }
    if(detail&&S.projectRowMode==='assignments')bindAssignmentEditor(detail,rs);

    document.querySelectorAll('[data-delete-project]').forEach(b=>b.onclick=async()=>{
      const pid=Number(b.dataset.deleteProject);
      const target=ps.find(p=>p.id===pid);
      if(!target)return;
      if(!window.confirm(`‘${target.name}’ 과제를 영구 삭제하시겠습니까?\n\n삭제된 과제와 참여인력 배정은 복구할 수 없습니다.\n[확인]을 눌러야 삭제가 진행됩니다.`))return;
      b.disabled=true;
      try{const result=await api(`/api/projects/${pid}`,undefined,'DELETE');S.selectedProject=null;S.projectRowMode=null;notify(result.notice);await render();}
      catch(err){
        // A blocked ordinary deletion can be escalated only after detailed impact
        // inspection, exact project-name confirmation and an explicit opt-in.
        try{
          if(!/연결|보존 대상|영구 삭제할 수 없습니다/.test(String(err.message)))throw err;
          const report=await api(`/api/projects/${pid}/delete-impact`);
          const details=Object.entries(report.affected).filter(([k,v])=>v>0).map(([k,v])=>`${k}: ${v}`).join('\n');
          if(!confirm(`연결된 급여·iRIMS·증빙 데이터가 존재합니다.\n\n${details}\n\n이 자료를 함께 삭제하면 확정 기록도 영향받을 수 있습니다. DB·첨부파일 백업 후 함께 삭제하려면 [확인]을 누르세요.`))return;
          const typed=prompt(`삭제 전 최종 확인: 아래 문구를 정확히 입력하세요.\n${report.requires_phrase}`);
          if(typed!==report.requires_phrase)return;
          const result=await api(`/api/projects/${pid}/delete-linked`,{impact_token:report.impact_token,confirm_text:typed,accept_irreversible:true});
          notify(`과제와 연결 데이터를 삭제했습니다. 백업: ${result.backup_file}`);S.selectedProject=null;await render();
        }catch(e){notify(explainError(e),true);}finally{b.disabled=false;}
      }
    });
    document.querySelectorAll('[data-restore-project]').forEach(b=>b.onclick=async()=>{
      try{await api(`/api/projects/${b.dataset.restoreProject}/restore`,{});S.selectedProject=null;S.projectRowMode=null;notify('과제를 복구했습니다.');await render();}
      catch(err){notify(explainError(err),true);}
    });
    if(detail&&S.projectRowMode==='details'&&!detail.deleted_at)attachProjectHandlers(detail);
  }

  function bindAssignmentEditor(detail,allResearchers){
    if(!canEdit())return;
    const addToggle=$('assignment-add-toggle');
    if(addToggle)addToggle.onclick=async()=>{
      const open=!S.assignmentAddOpen;
      resetAssignmentEditor();S.assignmentAddOpen=open;
      await render();
      if(open)$('assignment-researcher')?.focus();
    };
    document.querySelectorAll('[data-assignment-row]').forEach(row=>row.onclick=async()=>{
      const key=row.dataset.assignmentRow;
      const open=S.assignmentEditKey!==key;
      row.querySelector('button').focus({preventScroll:true});
      resetAssignmentEditor();
      S.assignmentEditKey=open?key:null;
      await render();
      if(open)$(`assignment-edit-toggle-${key}`)?.closest('tr')?.nextElementSibling?.scrollIntoView({block:'nearest'});
    });
    document.querySelectorAll('[data-close-assignment-edit]').forEach(b=>b.onclick=()=>{
      const toggle=$(`assignment-edit-toggle-${S.assignmentEditKey}`);
      toggle?.focus({preventScroll:true});
      resetAssignmentEditor();render();
    });
    const originalPeriod=form=>({researcher_id:Number(form.dataset.periodResearcher),
      role:form.dataset.periodRole,start_month:form.dataset.periodStart,end_month:form.dataset.periodEnd});
    document.querySelectorAll('form[data-assignment-edit]').forEach(form=>bindForm(form.id,async d=>{
      if(d.start_month>d.end_month)throw Error('종료월은 시작월보다 빠를 수 없습니다.');
      await api(`/api/assignments/${form.dataset.assignmentEdit}`,{
        ...d,researcher_id:Number(d.researcher_id),original_period:originalPeriod(form)
      },'PATCH');
      resetAssignmentEditor();
      return '참여인력 배정을 수정했습니다.';
    }));
    document.querySelectorAll('[data-remove-assignment]').forEach(b=>b.onclick=async()=>{
      const id=Number(b.dataset.removeAssignment);
      const entry=detail.assignments.find(a=>a.id===id);
      const period=originalPeriod(b.closest('form'));
      if(!entry||!confirm(`${entry.researcher_name} · ${ROLE_LABELS[period.role]} · ${period.start_month} ~ ${period.end_month} 참여기간을 삭제할까요?`))return;
      b.disabled=true;
      try{
        await api(`/api/assignments/${id}`,{original_period:period},'DELETE');
        resetAssignmentEditor();notify('참여기간을 삭제했습니다.');await render();
      }catch(err){notify(explainError(err),true);b.disabled=false;}
    });

    const person=$('assignment-researcher'),role=$('assignment-role');
    // No automatic choice: opening the editor never modifies the selected person or role.
    if(S.assignmentResearcher&&!allResearchers.some(x=>x.id===S.assignmentResearcher)){
      S.assignmentResearcher=null;S.assignmentRole=null;S.assignmentSelected=[];
    }
    const cells=[...document.querySelectorAll('[data-assignment-month]')];
    const validFor=(rid,m)=>cells.some(b=>Number(b.dataset.assignmentPerson)===rid&&b.dataset.assignmentMonth===m&&!b.disabled);
    function showSelection(){
      const months=new Set(S.assignmentSelected);
      for(const b of cells){const chosen=Number(b.dataset.assignmentPerson)===S.assignmentResearcher&&months.has(b.dataset.assignmentMonth);
        b.classList.toggle('selected',chosen);b.setAttribute('aria-pressed',String(chosen));}
      if(person&&S.assignmentResearcher)person.value=String(S.assignmentResearcher);
      const out=$('assignment-range-label');
      if(out){const chosen=[...months].sort();out.textContent=chosen.length?`선택: ${chosen.length}개월 · ${chosen.join(', ')}`:'월 칸을 클릭하거나 드래그해 선택';}
    }
    if(person)person.onchange=e=>{S.assignmentResearcher=Number(e.target.value)||null;S.assignmentSelected=[];render();};
    if(role)role.onchange=e=>{S.assignmentRole=e.target.value||null;S.assignmentSelected=[];render();};
    // Pointer painting, plus toggle-on/toggle-off by individual click. Each month is independent.
    const grid=$('assignment-timeline-scroll');
    let gesture=null;
    const matchingButton=e=>e.target?.closest?.('[data-assignment-month]');
    const rangeMonths=(a,b)=>{
      const first=a<=b?a:b,last=a<=b?b:a,items=[];
      const [ay,am]=first.split('-').map(Number);let y=ay,m=am;
      while(y*12+m<=Number(last.slice(0,4))*12+Number(last.slice(5))){
        const key=`${String(y).padStart(4,'0')}-${String(m).padStart(2,'0')}`;
        if(validFor(gesture.rid,key))items.push(key);
        m++;if(m===13){y++;m=1;}
      }
      return items;
    };
    const preview=(dest)=>{
      if(!gesture)return;
      const next=new Set(gesture.initial);
      for(const key of rangeMonths(gesture.start,dest)){
        if(gesture.mode==='add')next.add(key);else next.delete(key);
      }
      S.assignmentSelected=[...next].sort();showSelection();
    };
    if(grid){
      grid.addEventListener('pointerdown',e=>{
        const b=matchingButton(e);if(!b||b.disabled||e.button!==0)return;
        const rid=Number(b.dataset.assignmentPerson),month=b.dataset.assignmentMonth;
        if(rid!==S.assignmentResearcher){S.assignmentResearcher=rid;S.assignmentSelected=[];}
        const initial=new Set(S.assignmentSelected);
        gesture={rid,start:month,initial,mode:initial.has(month)?'remove':'add'};
        const release=()=>{gesture=null;document.removeEventListener('pointerup',release);document.removeEventListener('pointercancel',release);};
        document.addEventListener('pointerup',release);
        document.addEventListener('pointercancel',release);
        preview(month);
        e.preventDefault();
      });
      grid.addEventListener('pointerover',e=>{
        const b=matchingButton(e);if(!gesture||!b||b.disabled||Number(b.dataset.assignmentPerson)!==gesture.rid)return;
        preview(b.dataset.assignmentMonth);
      });
      grid.addEventListener('pointerup',()=>{gesture=null;});
      grid.addEventListener('pointercancel',()=>{gesture=null;});
      grid.addEventListener('keydown',e=>{
        if(e.key!=='Enter'&&e.key!==' ')return;
        const b=matchingButton(e);if(!b||b.disabled)return;
        e.preventDefault();const rid=Number(b.dataset.assignmentPerson),key=b.dataset.assignmentMonth;
        if(rid!==S.assignmentResearcher){S.assignmentResearcher=rid;S.assignmentSelected=[];}
        const next=new Set(S.assignmentSelected);if(next.has(key))next.delete(key);else next.add(key);
        S.assignmentSelected=[...next].sort();showSelection();
      });
    }
    if($('assignment-unselect'))$('assignment-unselect').onclick=()=>{S.assignmentSelected=[];showSelection();};
    const save=async(action)=>{
      const rid=S.assignmentResearcher,months=[...S.assignmentSelected].sort();
      if(!rid||!Object.hasOwn(ROLE_LABELS,S.assignmentRole)||!months.length)throw Error('연구원·배정 역할·월을 모두 선택해 주세요.');
      const who=allResearchers.find(x=>x.id===rid)?.name||`ID ${rid}`;
      const what=action==='CLEAR'?'참여 제외':(ROLE_LABELS[S.assignmentRole]);
      if(!confirm(`${who} · ${months.length}개월에 ${what}을 적용하시겠습니까?`))return;
      const result=await api(`/api/projects/${detail.id}/assignments/months`,{
        researcher_id:rid,role:S.assignmentRole,action,months,expected_snapshot:detail.assignment_snapshot});
      resetAssignmentEditor();notify(result.notice);await render();
    };
    for(const [id,action] of [['assignment-set','SET'],['assignment-clear','CLEAR']]){
      const b=$(id);if(b)b.onclick=async()=>{b.disabled=true;try{await save(action);}catch(e){notify(explainError(e),true);}finally{b.disabled=false;}};
    }
    showSelection();
  }
  function assignmentTimeline(assignments,year){
    if(!assignments.length)return '<div class="empty">등록된 참여인력이 없습니다.</div>';
    const months=Array.from({length:12},(_,i)=>`${year}-${String(i+1).padStart(2,'0')}`);
    return `<div class="timeline"><div class="tl-header"><div>연구원 · 역할</div>${months.map(m=>`<span>${Number(m.slice(5))}월</span>`).join('')}</div>`+
      assignments.map(a=>`<div class="tl-row"><div class="tl-person">${esc(a.researcher_name)} <small>${ROLE_LABELS[a.role]}</small></div>`+
       months.map(m=>`<div title="${esc(m)}" class="tl-cell ${m>=a.start_month&&m<=a.end_month?(a.role==='LEAD'?'lead':'participate'):''}"></div>`).join('')+'</div>').join('')+'</div>';
  }
  // One workspace serves the administrator's readonly review and the
  // professor/project clerk's explicitly separated edit screen.
  function projectIrimWorkspaceHTML(workspace,mode='view'){
    if(!workspace)return '<div class="empty">iRIMS 자료를 불러오지 못했습니다.</div>';
    const canManage=!!workspace.can_manage;
    const view=mode!=='edit'||!canManage;
    const people=workspace.people||[];
    const selected=(workspace.selected_ids||[]).map(Number);
    const detail=people.flatMap(p=>(p.months||[]).map(x=>({...x,name:p.name})));
    const personRows=people.map(p=>`<tr><td><b>${esc(p.name)}</b>${p.selected?'':` <span class="mini">(기존 업로드)</span>`}</td>
      <td>${p.months.length}개월</td><td class="right">${money(p.scheduled_total_krw)}</td><td class="right">${money(p.paid_total_krw)}</td>
      <td>${p.latest?`<a href="/api/project-files/${p.latest.file_id}" target="_blank" rel="noopener">원본 XLSX</a>`:'—'}</td></tr>`).join('');
    return `<div class="irim-workspace" data-project-id="${workspace.project.id}">
      <div class="space-between irim-workspace-top"><h4>iRIMS 월별 참여내역 원본 연동</h4>
        <div class="irim-mode-tabs" role="group" aria-label="iRIMS 조회 및 수정 화면">
          <button type="button" data-irim-mode="view" class="${view?'active':''}" aria-pressed="${view}">지급·예정 현황 확인</button>
          ${canManage?`<button type="button" data-irim-mode="edit" class="${!view?'active':''}" aria-pressed="${!view}">대상자 · 원본 수정</button>`:''}
        </div></div>
      ${view?`<div class="irim-summary-cards">
          <div><span>과제 지급기록 합계</span><strong>${money(workspace.paid_total_krw)}</strong></div>
          <div><span>과제 지급예정 합계</span><strong>${money(workspace.scheduled_total_krw)}</strong></div>
          <div><span>연동된 월별 기록</span><strong>${workspace.month_count}건</strong></div></div>
          <p class="explain">선택된 과제의 수행기간에 해당하는 최신 iRIMS 원본 자료만 합산합니다. 지급액은 iRIMS 행정 기록이며 실제 계좌 입금의 증빙은 아닙니다. 원본을 올리지 않은 인원은 합계에 포함되지 않습니다.</p>
          <h4>연구원별 지급·예정 합계</h4>
          ${people.length?`<div class="table-wrap"><table><thead><tr><th>연구원</th><th>연동 월수</th><th class="right">지급예정 합계</th><th class="right">지급기록 합계</th><th>최신 원본</th></tr></thead><tbody>${personRows}</tbody></table></div>`:'<div class="empty">등록된 대상자와 iRIMS 원본이 없습니다. 과제 담당자가 대상자를 선택한 뒤 원본을 업로드하세요.</div>'}
          <h4 style="margin-top:20px">연구원별 · 월별 지급 및 예정 내역</h4>
          ${detail.length?grid(['연구원','참여 월','지급예정액','iRIMS 지급기록','참여 제외','환수 대상'],detail,x=>`<tr>
            <td>${esc(x.name)}</td><td>${esc(x.month)}</td><td class="right">${money(x.scheduled_krw)}</td>
            <td class="right">${money(x.paid_krw)}</td><td>${irimFlag(x.excluded)}</td><td>${irimFlag(x.refund_target)}</td></tr>`):'<div class="empty">해당 과제 수행기간에 월별 자료가 없습니다.</div>'}`:
       `<div class="irim-editor"><h4>이 과제의 인건비 대상자 선택</h4>
          <p class="explain">대상자 선택은 iRIMS 원본을 등록할 연구원 목록만 지정합니다. 연구원의 기본급·결정인건비·과제 역할·기존 지급 원장은 변경하지 않습니다.</p>
          <form id="irim-roster-form" class="stack"><div class="irim-recipient-list">
            ${(workspace.candidates||[]).map(r=>`<label class="irim-recipient"><input type="checkbox" name="irim-recipient" value="${r.id}" ${selected.includes(r.id)?'checked':''}/><span>${esc(r.name)}</span></label>`).join('')}
          </div><div class="actionbar"><button class="primary" type="submit">선택한 인건비 대상자 저장</button><span class="mini">변경 전에 저장해야 업로드 대상에 반영됩니다.</span></div></form>
          <div class="divider"></div><h4>선택한 연구원의 iRIMS 원본 업로드·공유</h4>
          <form id="irim-upload" class="stack"><div class="formgrid two">
            <label>업로드 대상 연구원<select id="irim-person" required><option value="">연구원 선택</option>${(workspace.candidates||[]).filter(x=>selected.includes(x.id)).map(r=>`<option value="${r.id}">${esc(r.name)}</option>`).join('')}</select></label>
            <label>iRIMS 월별참여내역목록 XLSX<input id="irim-file" type="file" accept=".xlsx" required/></label></div>
            <label>업로드 메모 (선택)<input name="memo" maxlength="600" placeholder="나중에 확인할 내용"/></label>
            <label class="irim-acknowledge"><input id="irim-ack" type="checkbox"/>기존 지급기록 변경 또는 업로드 경고를 확인했습니다.</label>
            <div class="actionbar"><button type="button" id="irim-preview-btn">파일 검증·비교</button>
            <button type="submit" class="primary">원본 반영</button></div></form>
          <div id="irim-preview-result" aria-live="polite"></div>
          <p class="explain">최신 iRIMS 원본을 저장하면 조회 화면에 바로 반영됩니다. 기존 업로드 원본은 보존됩니다.</p></div>`}
    </div>`;
  }

  function attachIrimWorkspaceHandlers(workspace,modeKey){
    document.querySelectorAll('[data-irim-mode]').forEach(b=>b.onclick=()=>{
      S[modeKey]=b.dataset.irimMode;S.irimPreviewInfo=null;render();
    });
    const form=$('irim-roster-form'),pid=workspace?.project?.id;
    if(form)form.onsubmit=async e=>{
      e.preventDefault();
      const ids=[...form.querySelectorAll('input[name="irim-recipient"]:checked')].map(el=>Number(el.value));
      try{await api(`/api/projects/${pid}/irim-recipients`,{researcher_ids:ids});
        S.irimPreviewInfo=null;notify(`${ids.length}명의 인건비 대상자를 저장했습니다.`);render();}
      catch(err){notify(explainError(err),true);}
    };
    const file=$('irim-file');
    if(file)file.onchange=()=>{S.irimPreviewInfo=null;if($('irim-preview-result'))$('irim-preview-result').innerHTML='';};
    if($('irim-person'))$('irim-person').onchange=()=>{S.irimPreviewInfo=null;if($('irim-preview-result'))$('irim-preview-result').innerHTML='';};
    if($('irim-preview-btn'))$('irim-preview-btn').onclick=async()=>{
      try{
        const rid=Number($('irim-person').value),f=file?.files?.[0];
        if(!rid||!f)throw Error('업로드 대상 연구원과 iRIMS XLSX를 선택하세요.');
        const result=await upload(`/api/projects/${pid}/irim-preview`,f,{researcher_id:rid});
        S.irimPreviewInfo={pid,rid,file:f,token:result.preview_token};
        const counts=result.counts||{};
        $('irim-preview-result').innerHTML=`<div class="callout">${counts.rows||0}개월 검증 · ${esc(result.month_from||'')} ~ ${esc(result.month_to||'')}
          ${result.requires_acknowledgement?'<b> · 기존 기록과의 차이 경고</b>':''}</div>`+
          (result.warnings?.length?`<div class="banner warning">${result.warnings.map(esc).join(' / ')}</div>`:'')+
          (result.rows?.length?grid(['월','지급기록','지급예정','참여제외','환수대상',
            ...(Object.hasOwn(result.rows[0],'plan_difference_krw')?['계획과의 차이']:[])],result.rows,x=>`<tr>
            <td>${esc(x.month)}</td><td class="right">${money(x.paid_krw)}</td>
            <td class="right">${money(x.scheduled_krw)}</td><td>${irimFlag(x.excluded)}</td>
            <td>${irimFlag(x.refund_target)}</td>${Object.hasOwn(x,'plan_difference_krw')?`<td class="right">${money(x.plan_difference_krw)}</td>`:''}</tr>`):'');
      }catch(err){S.irimPreviewInfo=null;notify(explainError(err),true);}
    };
    if($('irim-upload'))$('irim-upload').onsubmit=async e=>{
      e.preventDefault();const rid=Number($('irim-person').value),f=file?.files?.[0],prev=S.irimPreviewInfo;
      if(!prev||prev.pid!==pid||prev.rid!==rid||prev.file!==f){notify('먼저 같은 대상자·파일로 검증해 주세요.',true);return;}
      if(!confirm('선택한 연구원의 iRIMS 원본을 반영하시겠습니까?'))return;
      try{const result=await upload(`/api/projects/${pid}/irim-import`,f,{researcher_id:rid,confirmed:'true',
        acknowledge_paid_changes:$('irim-ack').checked?'true':'false',preview_token:prev.token,
        memo:document.querySelector('#irim-upload [name="memo"]')?.value||''});
        S.irimPreviewInfo=null;notify(result.already_imported?'동일한 파일이 이미 반영되어 있습니다.':`${result.count}개월 iRIMS 월별 자료를 공유했습니다.`);render();}
      catch(err){notify(explainError(err),true);}
    };
  }
  function projectDetailHTML(p,rs,users){const pOpt=options(rs,'id','name','연구원 선택');
    const firstMonth=p.start_date.slice(0,7),lastMonth=p.end_date.slice(0,7);
    return `<section class="panel" id="project-detail"><div class="space-between"><div><h3>${esc(p.name)}</h3><p class="small muted">${esc(p.sponsor)} · ${esc(projectPeriod(p))}</p></div>${projectStatusPill(p.status)}</div>
      <div class="divider"></div><h4>참여 인력 기간별 현황</h4>
      ${assignmentTimeline(p.assignments,S.month.slice(0,4))}
      ${grid(['연구원','역할','시작월','종료월','관리'],p.assignments,(a)=>`<tr><td>${esc(a.researcher_name)}</td><td>${esc(assignmentPeriodRole(a))}</td><td>${esc(a.start_month)}</td><td>${esc(a.end_month)}</td><td>${canEdit()?`<button data-edit-asn="${a.id}">수정</button> <button class="danger" data-delete-asn="${a.id}">삭제</button>`:''}</td></tr>`)}
      ${canEdit()&&p.assignments.some(a=>a.id===S.editAssignment)?(()=>{
        const a=p.assignments.find(x=>x.id===S.editAssignment);
        return `<div class="inline-edit"><h4>참여 인력 수정 — #${a.id}</h4>
          <form id="edit-assignment" class="stack"><div class="formgrid four">
            <label>연구원<select name="researcher_id">${rs.map(r=>`<option value="${r.id}" ${r.id===a.researcher_id?'selected':''}>${esc(r.name)}</option>`).join('')}</select></label>
            <label>참여 역할<select name="role"><option value="LEAD" ${a.role==='LEAD'?'selected':''}>실무책임</option><option value="PARTICIPANT" ${a.role==='PARTICIPANT'?'selected':''}>일반 참여</option></select></label>
            <label>시작월<input type="month" name="start_month" min="${esc(firstMonth)}" max="${esc(lastMonth)}" value="${esc(a.start_month)}" required/></label>
            <label>종료월<input type="month" name="end_month" min="${esc(firstMonth)}" max="${esc(lastMonth)}" value="${esc(a.end_month)}" required/></label>
            <label>비고<input name="note" maxlength="300" value="${esc(a.note||'')}"/></label>
          </div><div class="actionbar"><button type="submit" class="primary">참여 내역 저장</button><button type="button" id="cancel-edit-asn">취소</button></div></form></div>`;
      })():''}
      ${canEdit()&&firstMonth?`<div class="divider"></div><h4>기간 일괄 참여자 등록 · 실무책임 교체</h4>
      <form id="assign-form"><div class="formgrid four"><label>연구원<select name="researcher_id" required>${pOpt}</select></label>
      <label>역할<select name="role"><option value="LEAD">실무책임 (한 명)</option><option value="PARTICIPANT">참여</option></select></label>
      <label>시작월<input name="start_month" type="month" min="${esc(firstMonth)}" max="${esc(lastMonth)}" value="${esc(firstMonth)}" required/></label>
      <label>종료월<input name="end_month" type="month" min="${esc(firstMonth)}" max="${esc(lastMonth)}" value="${esc(lastMonth)}" required/></label></div><div class="actionbar"><button class="primary" type="submit">선택 기간 전체 적용</button></div></form>
      <div class="callout">기존 실무책임자와 기간이 겹치면 해당 기간만 새 책임자로 교체하고 나머지 기간은 유지합니다. 일반 참여자의 중복 기간은 차단합니다.</div>`:''}
      <div class="divider"></div>${projectIrimWorkspaceHTML(p.irimWorkspace,S.projectIrimMode)}
      <div class="divider"></div><div class="space-between"><h4>선택 월의 행정 등록금액·지급 확인</h4>
        <input id="project-month" type="month" aria-label="월 선택" min="${START_MONTH}" value="${S.month}" class="irim-month-input"/></div>
      ${grid(['연구원','내부 계획액','행정 예정액','iRIMS 지급기록','참여제외','환수대상','기존 별도 확인','계획−예정'],p.monthly.rows,x=>`<tr>
        <td>${esc(x.name)}</td><td class="right">${money(x.approved_plan_krw)}</td>
        <td class="right">${money(x.registered_krw)}</td><td class="right">${money(x.irim_paid_krw)}</td>
        <td>${irimFlag(x.irim_excluded)}</td><td>${irimFlag(x.irim_refund_target)}</td>
        <td class="right">${money(x.confirmed_paid_krw)}</td><td class="right">${renderMoney(x.difference_from_irim_krw)}</td></tr>`)}
      </section>`;
  }
  function attachProjectHandlers(p){
    attachIrimWorkspaceHandlers(p.irimWorkspace,'projectIrimMode');
    document.querySelectorAll('[data-edit-asn]').forEach(b=>b.onclick=()=>{S.editAssignment=Number(b.dataset.editAsn);render();});
    if($('cancel-edit-asn'))$('cancel-edit-asn').onclick=()=>{S.editAssignment=null;render();};
    bindForm('edit-assignment',async d=>{
      await api(`/api/assignments/${S.editAssignment}`,{...d,researcher_id:Number(d.researcher_id)},'PATCH');
      S.editAssignment=null;
      return '참여 내역을 수정했습니다.';
    });
    bindForm('assign-form',async d=>{await api(`/api/projects/${p.id}/assignments`,{...d,researcher_id:Number(d.researcher_id)});});
    bindForm('project-user-form',async d=>{await api(`/api/projects/${p.id}/users`,{user_id:Number(d.user_id)});});
    document.querySelectorAll('[data-delete-asn]').forEach(b=>b.onclick=async()=>{if(!confirm('이 참여기간을 삭제할까요?'))return;try{await api(`/api/assignments/${b.dataset.deleteAsn}`,undefined,'DELETE');notify('삭제했습니다.');render();}catch(e){notify(explainError(e),true);}});
    if($('project-month'))$('project-month').onchange=e=>{S.month=e.target.value<START_MONTH?START_MONTH:e.target.value;render();};
  }
  // Graduation month is inclusive. A person becomes date-graduated in the
  // following month in Korea; this is a display/export filter only.
  function visibleInPayroll(person,currentMonth,hideGraduated=S.payrollHideGraduated){
    if(person.has_payroll_activity||person.refund_completed_krw)return true;
    const graduation=String(person.graduation_month_current||person.graduation_month||'').slice(0,7);
    if(hideGraduated && graduation && graduation<currentMonth)return false;
    if(hideGraduated && person.is_graduated_now)return false;
    return true;
  }
  function payrollGraduationFilter(){
    return `<label class="payroll-graduate-filter" title="조회 기간에 결정인건비, 지급 편성액 또는 완료된 환수액이 있는 졸업자는 항상 표시합니다.">
      <input id="payroll-hide-graduates" type="checkbox" ${S.payrollHideGraduated?'checked':''}/>
      <span>졸업 처리 인원 숨기기 (금액이 있는 인원은 표시)</span></label>`;
  }
  function bindPayrollGraduationFilter(){
    const control=$('payroll-hide-graduates');
    if(control)control.onchange=e=>{S.payrollHideGraduated=e.target.checked;S.gradEditMonth=null;render();};
  }
  // Yearly salary matrix retains source history, even if current graduates are hidden from the view.
  const yyyyOptions=(chosen)=>Array.from({length:31},(_,i)=>2027+i).map(y=>`<option value="${y}" ${y===Number(chosen)?'selected':''}>${y}년</option>`).join('');
  const inManwon=(n,maximumFractionDigits=2)=>n==null?'—':(n/10000).toLocaleString('ko-KR',{maximumFractionDigits});
  function wonInKoreanUnits(amount,{spaced=false}={}){
    if(amount==null)return '—';
    const value=Math.abs(amount);
    const eok=Math.floor(value/100000000);
    const man=Math.floor(value%100000000/10000);
    const units=value%10000;
    const parts=[];
    if(eok)parts.push(`${won(eok)}억`);
    if(man)parts.push(`${spaced?won(man):man}만`);
    if(units||!parts.length)parts.push(won(units));
    const suffix=spaced&&!units&&(eok||man)?' 원':'원';
    return `${amount<0?'-':''}${parts.join(' ')}${suffix}`;
  }
  const RESEARCHER_TRACKS=['DOCTOR','LINKED_MASTER','MASTER','INTERN','TALENT'];
  function researcherTrackCounts(researchers){
    const counts={DOCTOR:0,LINKED_MASTER:0,MASTER:0,INTERN:0,TALENT:0,GRADUATED:0,UNSET:0};
    for(const person of researchers){
      const track=person?.is_graduated?'GRADUATED':person?.current_internal_track;
      counts[Object.hasOwn(counts,track)?track:'UNSET']++;
    }
    return counts;
  }
  function annualTrackCounts(rows,researchers){
    const byId=new Map(researchers.map(person=>[person.id,person]));
    const counts=researcherTrackCounts(rows.map(row=>byId.get(row.researcher_id)));
    const tracks=RESEARCHER_TRACKS
      .map(track=>`<li><span class="annual-track-label">${trackLabel(track)}</span>
        <strong class="annual-person-value">${counts[track]}<small>명</small></strong></li>`).join('');
    const other=[['졸업',counts.GRADUATED],['트랙 미적용',counts.UNSET]]
      .filter(([,count])=>count).map(([label,count])=>`${label} ${count}명`).join(' · ');
    return {tracks,other};
  }
  // Both pages share the same index navigation. Annual is the default on entry.
  function payrollIndex(){
    const annual=S.payrollView!=='month';
    return `<div class="payroll-index" aria-label="결정인건비 화면 선택">
      <nav class="payroll-index-tabs" aria-label="결정인건비 조회 페이지">
        <button type="button" id="payroll-tab-annual" class="payroll-index-tab ${S.payrollView==='annual'?'active':''}" ${S.payrollView==='annual'?'aria-current="page"':''}>연간 결정인건비</button>
        <button type="button" id="payroll-tab-annual-detail" class="payroll-index-tab ${S.payrollView==='annual-detail'?'active':''}" ${S.payrollView==='annual-detail'?'aria-current="page"':''}>연간 상세 · 지급편성</button>
        <button type="button" id="payroll-tab-month" class="payroll-index-tab ${S.payrollView==='month'?'active':''}" ${S.payrollView==='month'?'aria-current="page"':''}>월별 상세 결정인건비</button>
      </nav>
      <div class="payroll-index-actions">
        ${annual?`<label class="visually-hidden" for="annual-year">연도 선택</label>
          <select id="annual-year" aria-label="연도 선택">${yyyyOptions(S.annualYear)}</select>
          <button id="export-annual" type="button" class="primary payroll-export">${S.payrollView==='annual-detail'?'상세 Excel 다운로드':'연간 Excel 다운로드'}</button>`:
          `<a class="payroll-export" href="/api/payroll/${S.month}/export" id="payroll-export-month">월별 Excel 다운로드</a>`}
      </div>
    </div>`;
  }
  function bindPayrollIndex(){
    $('payroll-tab-annual').onclick=()=>{
      if(S.payrollView==='annual')return;
      S.payrollView='annual';
      S.annualYear=Number(S.month.slice(0,4));
      render();
    };
    $('payroll-tab-annual-detail').onclick=()=>{S.payrollView='annual-detail';render();};
    $('payroll-tab-month').onclick=()=>{
      if(S.payrollView==='month')return;
      S.payrollView='month';
      if(Number(S.month.slice(0,4))!==S.annualYear)S.month=`${S.annualYear}-01`;
      render();
    };
    if($('annual-year'))$('annual-year').onchange=e=>{S.annualYear=Number(e.target.value);render();};
    if($('export-annual'))$('export-annual').onclick=()=>{
      openFile(S.payrollView==='annual-detail'?`/api/annual-salary/summary/export?year=${S.annualYear}&hide_graduated=${S.payrollHideGraduated}`:`/api/exports/annual-salary/${S.annualYear}?hide_expired=${S.payrollHideGraduated}&hide_manual_graduated=${S.payrollHideGraduated}`);
    };
    if($('payroll-export-month'))$('payroll-export-month').onclick=e=>{
      e.preventDefault();
      openFile(`/api/payroll/${S.month}/export?hide_expired=${S.payrollHideGraduated}&hide_manual_graduated=${S.payrollHideGraduated}`);
    };
  }

  function annualSalaryOverview(data){
    const rows=(data.people||[]).filter(p=>visibleInPayroll(p,data.current_month));
    const total=rows.reduce((sum,r)=>sum+Number(r.total_krw||0),0);
    return {rows,total};
  }
  async function payroll(){
    if(S.payrollView==='month')return payrollMonthly();
    if(S.payrollView==='annual-detail')return payrollAnnualDetail();
    const [data,researchers]=await Promise.all([
      api(`/api/annual-salary?year=${S.annualYear}`),api('/api/researchers?graduation_view=ALL')
    ]);
    const {rows,total:visibleTotal}=annualSalaryOverview(data);
    rows.sort((a,b)=>a.researcher_id-b.researcher_id);
    // Counts and totals must reflect the same visible people as the table.
    const monthTotals=Array.from({length:12},(_,i)=>{
      const nums=rows.map(r=>r.months?.[i]?.amount_krw).filter(v=>v!=null);
      return nums.length?nums.reduce((total,n)=>total+Number(n),0):null;
    });
    const trackCounts=annualTrackCounts(rows,researchers);
    $('main').innerHTML=payrollIndex()+`<section class="panel year-overview">
      <div class="list-header annual-topbar"><h3>연간 결정인건비 현황</h3></div>
      <div class="year-stats annual-key-stats">
        <div class="annual-kpi-count"><div class="annual-count-layout">
          <div class="annual-count-total"><span>조회 인원</span><strong class="annual-person-value">${rows.length}<small>명</small></strong>
            ${trackCounts.other?`<small class="annual-track-other">${esc(trackCounts.other)}</small>`:''}</div>
          <div class="annual-track-group" tabindex="0" role="group" aria-label="현재 트랙별 조회 인원">
            <span class="annual-track-paren" aria-hidden="true">(</span><ul class="annual-track-counts">${trackCounts.tracks}</ul><span class="annual-track-paren" aria-hidden="true">)</span>
          </div>
        </div></div>
        <div class="annual-kpi-total"><span>연간 결정인건비 합계</span>
          <div class="annual-kpi-values"><strong>${money(visibleTotal)}</strong>
            <small class="annual-total-reading">(${wonInKoreanUnits(visibleTotal)})</small></div></div>
      </div>
      <div class="payroll-display-toolbar"><div class="payroll-table-controls">${payrollGraduationFilter()}</div>
        <div class="annual-unit-note">이름을 누르면 결정 내역과 지급 편성이 펼쳐집니다 · 월별 단위 만원 · — 자료 없음</div></div>
      <div class="table-wrap annual-grid"><table><thead><tr><th class="annual-name">연구원</th>
        ${Array.from({length:12},(_,i)=>`<th>${i+1}월</th>`).join('')}<th class="annual-sum">총합</th></tr></thead>
        <tbody id="annual-grid-body">${rows.map(r=>`<tr class="person-summary"><td class="annual-name"><button type="button" class="annual-person-toggle" data-annual-parts="${r.researcher_id}" aria-expanded="false" aria-label="${esc(r.name)} 결정인건비 및 지급 편성 상세">${esc(r.name)}</button>${r.graduation_month?`<small>${esc(r.graduation_month)} 졸업</small>`:''}</td>
          ${r.months.map(cell=>`<td class="annual-money ${cell.source==='IMPORTED'?'historical':''} ${cell.source==='ERROR'?'calculation-error':''}" title="${esc(cell.error||cell.month+' · '+(cell.amount_krw===null?'자료 없음':money(cell.amount_krw)))}">${cell.source==='ERROR'?'확인':inManwon(cell.amount_krw,4)}</td>`).join('')}
          <td class="annual-sum">${wonInKoreanUnits(r.total_krw,{spaced:true})}</td></tr>`).join('')}
          <tr class="annual-total"><th class="annual-name">월별 합계</th>${monthTotals.map(v=>`<th>${inManwon(v,4)}</th>`).join('')}<th class="annual-sum">${wonInKoreanUnits(visibleTotal,{spaced:true})}</th></tr>
        </tbody></table></div>
      ${canEdit()&&S.annualYear===2026?`<div class="archive-upload"><form id="legacy-salary-import" class="inline">
        <label>2026년 1~8월 과거 결정인건비 가져오기<input type="file" accept=".xlsx" name="file" required/></label>
        <button type="submit">기존 계산기 엑셀 가져오기</button></form></div>`:''}
    </section>`;
    bindPayrollIndex();
    bindPayrollGraduationFilter();
    // Toggle: itemized rows (기본급 / 과제(실무책임) / 과제(실무참여) / 조정) under one researcher.
    $('annual-grid-body').onclick=e=>{
      const button=e.target.closest('.person-summary')?.querySelector('[data-annual-parts]');if(!button)return;
      const id=button.dataset.annualParts;
      const opened=button.getAttribute('aria-expanded')==='true';
      document.querySelectorAll(`[data-parts-of="${id}"]`).forEach(x=>x.remove());
      button.setAttribute('aria-expanded',String(!opened));
      if(opened)return;
      const person=rows.find(r=>String(r.researcher_id)===id);
      const labels=[...new Set(person.months.flatMap(cell=>(cell.parts||[]).map(p=>p.label)))];
      const detailRow=(label,values,kind='',showWon=false)=>{
        const total=values.reduce((t,v)=>t+(v??0),0);
        return `<tr class="annual-part-row ${kind}" data-parts-of="${id}"><td class="annual-name annual-part-label" title="${esc(label)}">${esc(label)}</td>
          ${values.map(v=>`<td class="annual-money" title="${v==null?'—':money(v)}">${showWon?money(v):inManwon(v,4)}</td>`).join('')}
          <td class="annual-sum">${showWon?money(total):wonInKoreanUnits(total,{spaced:true})}</td></tr>`;
      };
      const decision=labels.map(label=>detailRow(label,person.months.map(cell=>
        (cell.parts||[]).filter(p=>p.label===label).reduce((t,p)=>t+p.amount_krw,0)||null))).join('');
      const byMonth=person.months.map(cell=>cell.allocations||[]);
      const sources=new Map(byMonth.flat().map(s=>[s.source_id,s]));
      const names={BK:'BK 장학금',INSTITUTION:'기관계정',STIPEND:'스타이펜드'};
      const funding=sources.size?detailRow('지급 편성 합계 · 환수 전',byMonth.map(items=>
        items.length?items.reduce((sum,x)=>sum+x.amount_krw,0):null),'funding-total')+
        [...sources.values()].map(s=>detailRow(names[s.kind]||s.name,byMonth.map(items=>
          items.find(x=>x.source_id===s.source_id)?.amount_krw??null),'funding-item',s.kind==='STIPEND')).join(''):'';
      const html=decision+funding||`<tr class="annual-part-row" data-parts-of="${id}"><td class="annual-name annual-part-label" colspan="14">결정 세부 항목과 지급 편성 내역이 없습니다.</td></tr>`;
      button.closest('tr').insertAdjacentHTML('afterend',html);
    };
    const form=$('legacy-salary-import');if(form)form.onsubmit=async e=>{
      e.preventDefault();const f=form.querySelector('input[type=file]').files[0];if(!f)return;
      if(!confirm('2026년 1~8월 자료만 읽고 연간표에 가져옵니다. 기존 급여 계획·지급기록은 바꾸지 않습니다. 진행할까요?'))return;
      try{const r=await upload('/api/annual-salary/import-legacy',f);
        notify(`${r.imported_cells}개 월별 금액을 가져왔습니다. 등록되지 않은 연구원 ${r.unmatched_researchers.length}명은 제외했습니다.`);await render();}
      catch(err){notify(explainError(err),true);}
    };
  }

  function annualDetailMonthsHTML(person){
    const months=person.months;
    return `<tr class="annual-month-detail" id="annual-months-${person.researcher_id}"><td colspan="5">
      <div class="table-wrap annual-month-scroll" tabindex="0" role="region" aria-label="${esc(person.name)} 월별 결정인건비 및 지급편성">
        <table class="annual-month-table">
          <thead><tr><th scope="col">항목</th>${months.map((_,i)=>`<th scope="col">${i+1}월</th>`).join('')}</tr></thead>
          <tbody>
            <tr class="payroll-decision"><th scope="row">결정인건비</th>${months.map(m=>`<td>${money(m.salary_krw)}</td>`).join('')}</tr>
            <tr class="payroll-plan"><th scope="row">순 지급편성</th>${months.map(m=>`<td>${money(m.plan_krw)}</td>`).join('')}</tr>
            <tr class="payroll-refund"><th scope="row">환수 완료</th>${months.map(m=>`<td>${money(m.refund_completed_krw||null)}</td>`).join('')}</tr>
          </tbody>
        </table>
      </div>
    </td></tr>`;
  }

  async function payrollAnnualDetail(){
    const [data,people]=await Promise.all([api(`/api/annual-salary/summary?year=${S.annualYear}`),api('/api/researchers?sort=doctor_admission&graduation_view=ALL')]);
    const rank=new Map(people.map((p,i)=>[p.id,i]));
    const names=(data.people||[]).filter(p=>p.refund_completed_krw||visibleInPayroll(p,data.current_month))
      .sort((a,b)=>(rank.get(a.researcher_id)??99999)-(rank.get(b.researcher_id)??99999));
    const total=key=>names.reduce((sum,p)=>sum+(p[key]||0),0);
    $('main').innerHTML=payrollIndex()+`<section class="panel"><div class="list-header"><h3>${S.annualYear}년 연간 상세 결정인건비 · 지급편성</h3></div>
      <div class="payroll-display-toolbar"><div class="payroll-table-controls">${payrollGraduationFilter()}</div>
        <div class="annual-unit-note">— 자료 없음 · 지급편성에 완료된 환수액 차감 반영</div></div>
      <div class="table-wrap annual-detail-grid"><table class="annual-detail-table"><thead><tr>
        <th scope="col">연구원</th><th scope="col" class="payroll-decision">연간 결정인건비</th>
        <th scope="col" class="payroll-plan">연간 순 지급편성</th><th scope="col" class="payroll-refund">환수 완료</th>
        <th scope="col" class="payroll-difference">차액(순편성−결정)</th>
      </tr></thead><tbody id="annual-detail-people">
        ${names.map(p=>`<tr data-annual-person="${p.researcher_id}">
          <th scope="row"><button type="button" class="annual-person-toggle" aria-expanded="false" aria-label="${esc(p.name)} 월별 결정인건비 및 지급편성">${esc(p.name)}</button></th>
          <td class="right payroll-decision">${money(p.salary_total_krw)}</td>
          <td class="right payroll-plan">${money(p.plan_total_krw)}</td>
          <td class="right payroll-refund">${money(p.refund_completed_krw||null)}</td>
          <td class="right payroll-difference">${renderMoney(p.difference_krw)}</td>
        </tr>`).join('')||'<tr><td colspan="5" class="empty">조회할 인원이 없습니다.</td></tr>'}
      </tbody><tfoot><tr><th scope="row">전체 합계</th>
        <td class="right payroll-decision">${money(total('salary_total_krw'))}</td>
        <td class="right payroll-plan">${money(total('plan_total_krw'))}</td>
        <td class="right payroll-refund">${money(total('refund_completed_krw'))}</td>
        <td class="right payroll-difference">${renderMoney(total('plan_total_krw')-total('salary_total_krw'))}</td>
      </tr></tfoot></table></div></section>`;
    const tbody=$('annual-detail-people');
    let openRow=null;
    tbody.onclick=e=>{
      const row=e.target.closest('[data-annual-person]');
      if(!row||!tbody.contains(row))return;
      const closeOnly=openRow===row;
      if(openRow){
        const toggle=openRow.querySelector('button');
        $(toggle.getAttribute('aria-controls'))?.remove();
        toggle.removeAttribute('aria-controls');
        toggle.setAttribute('aria-expanded','false');
        openRow=null;
      }
      if(closeOnly)return;
      const person=names.find(p=>String(p.researcher_id)===row.dataset.annualPerson);
      row.insertAdjacentHTML('afterend',annualDetailMonthsHTML(person));
      const toggle=row.querySelector('button');
      toggle.setAttribute('aria-controls',`annual-months-${person.researcher_id}`);
      toggle.setAttribute('aria-expanded','true');
      openRow=row;
    };
    bindPayrollIndex();bindPayrollGraduationFilter();
  }

  const refundStatus=entry=>entry.status==='COMPLETED'?kw('','완료'):kw('pending','진행 중');
  const refundMonthAmount=n=>n?won(n):'—';
  function refundEntriesTable(entries,manage=false){
    const columns=['지급월','연구원','과제·재원','유형','환수 금액','상태','메모'];
    if(manage)columns.push('상태 변경');
    return grid(columns,entries,entry=>`<tr>
      <td>${esc(entry.month)}</td><td>${esc(entry.researcher_name)}</td><td>${esc(entry.source_name)}</td>
      <td>${esc(kindLabel(entry.source_kind))}</td><td class="right"><strong>${money(entry.amount_krw)}</strong></td>
      <td>${refundStatus(entry)}</td><td class="refund-note">${esc(entry.note||'—')}</td>
      ${manage?`<td>${entry.origin==='DIRECT'?`<div class="refund-status-actions" role="group" aria-label="환수 상태">
        <button type="button" data-refund-status="IN_PROGRESS" data-refund-entry="${entry.id}"
          aria-pressed="${entry.status==='IN_PROGRESS'}" ${entry.status==='IN_PROGRESS'?'disabled':''}>진행 중</button>
        <button type="button" data-refund-status="COMPLETED" data-refund-entry="${entry.id}"
          aria-pressed="${entry.status==='COMPLETED'}" ${entry.status==='COMPLETED'?'disabled':''}>완료</button>
      </div>`:'—'}</td>`:''}</tr>`,{tableClass:'refund-entry-table'});
  }

  function refundOverview(data){
    const byPerson=new Map(data.researchers.map(person=>[person.id,{...person,months:Array(12).fill(0),entries:[]}]));
    const monthlyTotals=Array(12).fill(0);
    for(const entry of data.entries){
      const person=byPerson.get(entry.researcher_id);
      person.entries.push(entry);
      if(entry.status==='COMPLETED'){
        const month=Number(entry.month.slice(5))-1;
        person.months[month]+=entry.amount_krw;
        monthlyTotals[month]+=entry.amount_krw;
      }
    }
    const total=months=>months.reduce((sum,amount)=>sum+amount,0);
    return {byPerson,html:`<div class="refund-table-heading"><h4>${data.year}년 월별 환수 완료액</h4>
      <small>단위 원 · 연구원 행을 누르면 지급월별 환수 내역이 펼쳐집니다.</small></div>
      <div class="table-wrap refund-overview-scroll" tabindex="0" role="region" aria-label="연구원별 연간 환수 현황">
        <table class="refund-overview-table"><thead><tr><th scope="col">연구원</th>
          ${monthlyTotals.map((_,i)=>`<th scope="col">${i+1}월</th>`).join('')}<th scope="col">연간 합계</th>
        </tr></thead><tbody id="refund-overview-people">
          ${[...byPerson.values()].map(person=>`<tr data-refund-person="${person.id}">
            <th scope="row"><button type="button" class="annual-person-toggle" aria-expanded="false">${esc(person.name)}</button></th>
            ${person.months.map(amount=>`<td>${refundMonthAmount(amount)}</td>`).join('')}
            <td class="refund-overview-total">${refundMonthAmount(total(person.months))}</td></tr>`).join('')||
            '<tr><td colspan="14" class="refund-empty">등록된 연구원이 없습니다.</td></tr>'}
        </tbody><tfoot><tr><th scope="row">월별 합계</th>
          ${monthlyTotals.map(amount=>`<td>${refundMonthAmount(amount)}</td>`).join('')}
          <td class="refund-overview-total">${refundMonthAmount(total(monthlyTotals))}</td></tr></tfoot></table>
      </div>`};
  }

  function refundEditor(data){
    const entries=[...data.entries].sort((a,b)=>(a.status==='COMPLETED')-(b.status==='COMPLETED')||b.month.localeCompare(a.month));
    return `<form id="refund-create" class="refund-form stack">
      <h4>환수 금액 입력</h4>
      <div class="formgrid four">
        <label>연구원<select name="researcher_id" required>${options(data.people,'id','name','연구원 선택')}</select></label>
        <label>지급월<select name="month" required><option value="">지급월 선택</option>
          ${Array.from({length:12},(_,i)=>`<option value="${data.year}-${String(i+1).padStart(2,'0')}">${i+1}월</option>`).join('')}</select></label>
        <label>과제·재원<select name="source_id" required>${options(projectChoices(data.sources,data.year).map(src=>({...src,label:`[${kindLabel(src.kind)}] ${src.name}`})),
          'id','label','과제 또는 재원 선택')}</select></label>
        <label>환수 금액 (원)<input name="amount_krw" type="number" min="1" max="100000000000" step="1" required inputmode="numeric"/></label>
      </div>
      <label>메모 (선택)<input name="note" maxlength="500"/></label>
      <div class="actionbar"><button type="submit" class="primary">진행 중으로 등록</button></div>
    </form>
    <div class="refund-table-heading"><h4>${data.year}년 환수 내역</h4>
      <small>완료로 표시한 금액은 선택한 지급월의 지급합계에서 차감됩니다.</small></div>
    ${refundEntriesTable(entries,true)}`;
  }

  async function refundAllocationPage(visible){
    S.refundYear??=S.allocationYear;
    const data=await api(`/api/payroll-refunds?year=${S.refundYear}`);
    data.researchers=data.researchers.filter(visible);
    data.people=data.people.filter(visible);
    data.entries=data.entries.filter(visible);
    const manage=S.refundView==='manage';
    const overview=manage?null:refundOverview(data);
    $('main').innerHTML=allocationModeTabs()+`<section class="panel refund-workspace">
      <div class="list-header"><h3>인건비 환수</h3>
        <label>조회·입력 연도<select id="refund-year">
          ${Array.from({length:75},(_,i)=>i+2026).map(year=>`<option value="${year}" ${year===data.year?'selected':''}>${year}년</option>`).join('')}
        </select></label></div>
      <div class="chiprow" role="group" aria-label="환수 화면">
        <button type="button" id="refund-overview" class="chip ${manage?'':'active'}" aria-pressed="${!manage}">연간 환수 현황</button>
        <button type="button" id="refund-manage" class="chip ${manage?'active':''}" aria-pressed="${manage}">환수 입력 · 관리</button>
      </div>
      ${manage?refundEditor(data):overview.html}
    </section>`;
    bindAllocationModeTabs();
    $('refund-year').onchange=e=>{S.refundYear=Number(e.target.value);render();};
    $('refund-overview').onclick=()=>{if(manage){S.refundView='overview';render();}};
    $('refund-manage').onclick=()=>{if(!manage){S.refundView='manage';render();}};

    if(manage){
      const requestKey=crypto.randomUUID();
      bindForm('refund-create',async d=>{
        await api('/api/payroll-refunds',{researcher_id:Number(d.researcher_id),source_id:Number(d.source_id),
          month:d.month,amount_krw:Number(d.amount_krw),note:d.note,request_key:requestKey});
        return '진행 중인 환수로 등록했습니다.';
      });
      const byId=new Map(data.entries.filter(entry=>entry.origin==='DIRECT').map(entry=>[entry.id,entry]));
      document.querySelectorAll('[data-refund-status]').forEach(button=>button.onclick=async()=>{
        const entry=byId.get(Number(button.dataset.refundEntry));
        const status=button.dataset.refundStatus;
        button.disabled=true;
        try{
          await api(`/api/payroll-refunds/${entry.id}/status`,{status,expected_status:entry.status},'PATCH');
          notify(status==='COMPLETED'?'환수 완료 금액을 지급합계에 반영했습니다.':'진행 중으로 변경했습니다.');
          await render();
        }catch(err){notify(explainError(err),true);}
        finally{button.disabled=false;}
      });
      return;
    }
    const tbody=$('refund-overview-people');
    let opened=null;
    tbody.onclick=e=>{
      const row=e.target.closest('[data-refund-person]');
      if(!row||!tbody.contains(row))return;
      const close=opened===row;
      if(opened){
        const button=opened.querySelector('button');
        $(button.getAttribute('aria-controls'))?.remove();
        button.removeAttribute('aria-controls');
        button.setAttribute('aria-expanded','false');
        opened=null;
      }
      if(close)return;
      const person=overview.byPerson.get(Number(row.dataset.refundPerson));
      const id=`refund-details-${person.id}`;
      row.insertAdjacentHTML('afterend',`<tr class="refund-details" id="${id}"><td colspan="14">
        <div class="refund-person-detail"><h4>${esc(person.name)} · 지급월별 환수 내역</h4>
        ${refundEntriesTable(person.entries)}</div></td></tr>`);
      const button=row.querySelector('button');
      button.setAttribute('aria-expanded','true');
      button.setAttribute('aria-controls',id);
      opened=row;
    };
  }

  const ALLOCATION_TABS=[
    ['person','연구원별 지급 편성'],['project','과제별 지급 편성'],
    ['semester','BK · 기관계정 편성'],['support','지원 대상 · 신청자료'],['stipend','스타이펜드 편성'],['refunds','인건비 환수']
  ];
  const periodLabel=m=>Number(m.slice(5))+'월';
  const stipendTerm=()=>S.stipendTerm||'2027-1';
  function termOptions(){
    const terms=[['2027-0','2027년 1~2월']];
    for(let y=2027;y<=2099;y++)for(const t of [1,2])terms.push([y+'-'+t,y+'년 '+t+'학기']);
    return terms.map(([key,label])=>`<option value="${key}" ${stipendTerm()===key?'selected':''}>${label}</option>`).join('');
  }
  function changeTerm(e){
    S.stipendTerm=e.target.value;S.supportMonth=1;S.gapFrom=S.gapTo=S.gapSelection=null;
    render();
  }
  function getStipendTerm(){
    const term=stipendTerm();
    return api('/api/stipend-allocations?year='+term.slice(0,4)+'&semester='+term);
  }
  function allocationStart(){
    if(['semester','support','stipend'].includes(S.allocationMode)){
      const [year,term]=(S.allocationMode==='semester'?S.semester:stipendTerm()).split('-');
      return year+({'0':'-01','1':'-03','2':'-09'})[term];
    }
    return (S.allocationMode==='refunds'?S.refundYear??S.allocationYear:S.allocationYear)+'-01';
  }
  function allocationModeTabs(){
    return `<div class="allocation-mode-tabs" role="group" aria-label="인건비 설정 화면">
      ${ALLOCATION_TABS.map(([mode,label])=>`<button type="button" id="allocation-mode-${mode}"
        class="${S.allocationMode===mode?'active':''}" aria-pressed="${S.allocationMode===mode}">${label}</button>`).join('')}
      <button ${S.allocationMode==="support"?"hidden":""} type="button" id="allocation-export-all" class="allocation-export-all">${S.allocationYear}년 랩원 전체 지급편성 Excel</button>
    </div><div class="allocation-graduates">
      <label class="graduate-choice"><input id="allocation-hide-graduates" type="checkbox" ${S.allocationShowGraduates?'':'checked'}/> 졸업 인원 숨기기</label>
      <span>${allocationStart()} 기준 · ${['semester','support','stipend'].includes(S.allocationMode)?'학기 시작 전 졸업자 제외':'조회 기간 시작 전 졸업자 제외'}</span>
    </div>`;
  }
  let allocationSwitchPending=false;
  function bindAllocationModeTabs(){
    $('allocation-hide-graduates').onchange=e=>{
      if(document.querySelector('.stipend-cell')&&[...document.querySelectorAll('.stipend-cell')].some(x=>x.value.trim()!==x.dataset.original)
        &&!confirm('저장하지 않은 스타이펜드 입력이 사라집니다. 목록을 바꿀까요?')){e.target.checked=!e.target.checked;return;}
      S.allocationShowGraduates=!e.target.checked;
      render();
    };
    const exportAll=$('allocation-export-all');
    if(exportAll)exportAll.onclick=()=>{openFile(`/api/exports/allocations/all/${S.allocationYear}`);};
    for(const [mode] of ALLOCATION_TABS){
      const element=$(`allocation-mode-${mode}`);
      if(element)element.onclick=async()=>{
        if(S.allocationMode===mode || allocationSwitchPending)return;
        allocationSwitchPending=true;
        S.allocationMode=mode;S.allocationIrimMode='view';S.irimPreviewInfo=null;
        // Immediate stable tab highlight without changing its dimensions.
        for(const [id] of ALLOCATION_TABS){
          const button=$(`allocation-mode-${id}`);
          if(button){button.classList.toggle('active',id===mode);button.setAttribute('aria-pressed',String(id===mode));}
        }
        try{await render({allocationTransition:true});}finally{allocationSwitchPending=false;}
      };
    }
  }
  function amountOrDash(value){return value===null||value===undefined?'—':money(value);}
  // Default order for every project dropdown: only projects running in `year` (not 계획, not ended before it);
  // national first, then by sponsor name, longest remaining period first. Non-project sources follow unchanged.
  function projectChoices(list,year){
    const from=`${year}-01-01`,to=`${year}-12-31`,rank={NATIONAL:0,COMPANY:1,OTHER:2};
    const isProject=x=>'project_id' in x?!!x.project_id:true;
    const live=list.filter(x=>isProject(x)&&x.status!=='PLANNED'&&x.start_date&&x.start_date<=to&&(!x.end_date||x.end_date>=from))
      .sort((a,b)=>(rank[a.kind]??3)-(rank[b.kind]??3)
        ||String(a.sponsor||'').localeCompare(String(b.sponsor||''),'en')
        ||String(b.end_date||'').localeCompare(String(a.end_date||''))
        ||String(a.name).localeCompare(String(b.name),'en'));
    return [...live,...list.filter(x=>!isProject(x))];
  }
  const pickerLabel=p=>p?`<span class="pp-name">${esc(p.name)}</span><span class="pp-sponsor">${esc(p.sponsor||'')}</span>`:'';
  // Per-project view: program allocation per researcher x month only (no iRIMS comparison).
  async function projectAllocationPage(visible){
    const ps=projectChoices((await api('/api/projects')).filter(p=>!p.deleted_at),S.allocationYear);
    if(!ps.some(p=>p.id===S.allocationProjectId))S.allocationProjectId=ps[0]?.id||null;
    if(!S.allocationProjectId){
      $('main').innerHTML=allocationModeTabs()+`<section class="panel"><h3>과제별 지급 편성</h3><div class="empty">${S.allocationYear}년에 진행 중인 과제가 없습니다.</div></section>`;
      bindAllocationModeTabs();return;
    }
    const pid=S.allocationProjectId;
    const report=await api(`/api/projects/${pid}/allocation-summary?year=${S.allocationYear}`);
    const people=report.people.filter(visible).filter(p=>p.totals.program_plan_krw!=null||p.totals.refund_completed_krw);
    const sum=values=>values.some(v=>v!=null)?values.reduce((t,v)=>t+(v??0),0):null;
    const total=Object.fromEntries(['program_plan_krw','refund_completed_krw','net_program_plan_krw'].map(key=>[key,sum(people.map(p=>p.totals[key]))]));
    report.monthly.forEach((m,i)=>m.program_plan_krw=sum(people.map(p=>p.months[i].program_plan_krw)));
    const cell=v=>`<td class="right">${amountOrDash(v)}</td>`;
    const body=people.map(p=>`<tr><th scope="row">${esc(p.name)}</th>${p.months.map(m=>cell(m.program_plan_krw)).join('')}
      <td class="right"><strong>${amountOrDash(p.totals.program_plan_krw)}</strong></td></tr>`).join('');
    const yearOptions=Array.from({length:31},(_,i)=>2026+i).map(y=>`<option value="${y}" ${y===S.allocationYear?'selected':''}>${y}년</option>`).join('');
    $('main').innerHTML=allocationModeTabs()+`<section class="panel allocation-project-summary">
      <div class="list-header"><h3>과제별 지급 편성</h3>
        <div class="inline allocation-project-filters">
          <div class="project-picker">
            <button type="button" id="allocation-project-picker" aria-haspopup="listbox" aria-expanded="false" aria-label="과제 선택: ${esc(report.project.name)}">${pickerLabel(ps.find(p=>p.id===pid))}</button>
            <ul class="project-picker-list" role="listbox" aria-label="과제 목록" hidden>${ps.map(p=>`<li role="option" tabindex="-1" data-pid="${p.id}" aria-selected="${p.id===pid}">${pickerLabel(p)}</li>`).join('')}</ul>
          </div>
          <select id="allocation-project-year" aria-label="연도 선택">${yearOptions}</select>
          <button id="allocation-project-export" class="primary" type="button">Excel 다운로드</button>
        </div></div>
      <div class="allocation-project-info"><strong>${esc(report.project.name)}</strong><span>${esc(projectPeriod(report.project))}</span></div>
      <div class="allocation-project-kpis">
        <div><span>지급편성 합계</span><strong>${amountOrDash(total.program_plan_krw)}</strong></div>
        <div><span>환수 완료 차감</span><strong>${total.refund_completed_krw?money(-total.refund_completed_krw):'—'}</strong></div>
        <div><span>순지급편성</span><strong>${amountOrDash(total.net_program_plan_krw)}</strong></div></div>
      <div class="table-wrap project-plan-grid"><table class="project-allocation-table">
        <thead><tr><th>연구원</th>${report.monthly.map((_,i)=>`<th class="right">${i+1}월</th>`).join('')}<th class="right">연간합계</th></tr></thead>
        <tbody>${body||'<tr><td colspan="14" class="empty">해당 연도에 이 과제로 편성된 인건비가 없습니다.</td></tr>'}
          ${people.length?`<tr class="project-allocation-total"><th>월별 합계</th>${report.monthly.map(m=>`<th class="right">${amountOrDash(m.program_plan_krw)}</th>`).join('')}
            <th class="right">${amountOrDash(total.program_plan_krw)}</th></tr>`:''}</tbody></table></div>
      <p class="muted small">단위: 원 · 공란(—)은 미편성 · 프로그램 지급 편성 기준이며 실제 입금 내역이 아닙니다.</p>
    </section>`;
    bindAllocationModeTabs();
    // Custom picker: a native <select> cannot align the sponsor to the right edge.
    const picker=$('allocation-project-picker'),list=picker.nextElementSibling,items=[...list.children];
    const open=show=>{list.hidden=!show;picker.setAttribute('aria-expanded',String(show));
      if(show)(items.find(li=>li.getAttribute('aria-selected')==='true')||items[0])?.focus();};
    const choose=li=>{list.hidden=true;S.allocationProjectId=Number(li.dataset.pid);render();};
    picker.onclick=()=>open(list.hidden);
    picker.onkeydown=e=>{if(e.key==='ArrowDown'){e.preventDefault();open(true);}};
    list.onclick=e=>{const li=e.target.closest('li');if(li)choose(li);};
    list.onkeydown=e=>{
      const i=items.indexOf(document.activeElement);
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();items[Math.max(0,Math.min(items.length-1,i+(e.key==='ArrowDown'?1:-1)))].focus();}
      else if(e.key==='Enter'||e.key===' '){e.preventDefault();if(i>=0)choose(items[i]);}
      else if(e.key==='Escape'||e.key==='Tab'){open(false);if(e.key==='Escape')picker.focus();}
    };
    list.onfocusout=e=>{if(!picker.parentNode.contains(e.relatedTarget))open(false);};
    $('allocation-project-year').onchange=e=>{S.allocationYear=Number(e.target.value);render();};
    $('allocation-project-export').onclick=()=>{openFile(`/api/exports/allocations/project/${pid}/${S.allocationYear}`);};
  }

  // Hotel-style source allocation range selection.
  async function allocationPage(){
    const year=S.allocationYear,showAll=S.allocationShowGraduates,mode=S.allocationMode,first=allocationStart();
    const all=await api('/api/researchers?sort=registered&graduation_view=ALL');
    if(year!==S.allocationYear||showAll!==S.allocationShowGraduates||mode!==S.allocationMode||first!==allocationStart()||S.tab!=='allocation')return;
    // Graduation month is inclusive. A later graduation must not hide earlier semesters.
    const graduated=new Set(all.filter(p=>{
      const end=p.graduation_month||p.expected_graduation?.slice(0,7)||(p.manual_graduated?p.payroll_end:null);
      return end?end<first:!!p.manual_graduated;
    }).map(p=>p.id));
    const visible=p=>showAll||!graduated.has(p.researcher_id??p.id);
    if(mode==='refunds')return refundAllocationPage(visible);
    if(mode==='project')return projectAllocationPage(visible);
    if(mode==='semester')return semesterAllocationPage(graduated);
    if(mode==='support')return supportPage(visible);
    if(mode==='stipend')return stipendAllocationPage(visible);
    const persons=all.filter(visible);
    if(!persons.some(p=>p.id===S.allocationResearcher)){
      S.allocationResearcher=persons[0]?.id||null;
      S.rangeStart=S.rangeEnd=S.rangeAnchor=null;
    }
    if(!S.allocationResearcher){
      $('main').innerHTML=allocationModeTabs()+`<section class="panel">
        <div class="inline"><select id="allocation-year" aria-label="조회 연도">${yyyyOptions(year)}</select>
        </div>
        <div class="empty">선택한 연도에 표시할 연구원이 없습니다.</div></section>`;
      $('allocation-year').onchange=e=>{S.allocationYear=+e.target.value;render();};
      bindAllocationModeTabs();return;
    }
    const selectedId=S.allocationResearcher;
    const data=await api(`/api/allocations/annual?year=${S.allocationYear}&researcher_id=${S.allocationResearcher}`);
    if(year!==S.allocationYear||showAll!==S.allocationShowGraduates||selectedId!==S.allocationResearcher||S.allocationMode!=='person'||S.tab!=='allocation')return;
    const choices=projectChoices(data.sources,S.allocationYear);
    if(!choices.some(x=>x.id===S.allocationSource))S.allocationSource=choices[0]?.id||null;
    const currentSource=data.sources.find(x=>x.id===S.allocationSource);
    const projectSources=choices.filter(s=>s.project_id);
    const summary=data.summary;
    const carryPeriod=summary.carryforward_2026_recorded!==undefined && S.allocationYear===2027;
    // A single signed 2026 Jan-Aug opening balance replaces legacy month-by-month entry.
    // Positive = excess; negative = shortage (new user-defined convention).
    const annualTotal=summary.plan_from_program_krw;
    const targetTotal=summary.target_from_program_krw;
    const hasBalance=summary.remaining_shortfall_krw!==null;
    const currentBalance=summary.remaining_shortfall_krw;
    const includedSources=data.display_sources||[];
    const activeMonths=data.months.filter(m=>!m.is_legacy_period);
    const balanceColumns=(carryPeriod?['2026 이월']:[]).concat(activeMonths.map(m=>`${Number(m.month.slice(-2))}월`));
    // + means overpayment/excess (red); - means shortfall (green).
    // Financial balances keep won precision even in the manwon table (4 decimals).
    const balanceSignClass=v=>v==null?'':Number(v)>0?'balance-excess':Number(v)<0?'balance-shortage':'balance-neutral';
    const balanceWon=v=>v==null?'—':`${Number(v)>0?'+':''}${money(v)}`;
    const balanceCell=(v,signed=false)=>`<td class="right ${signed?balanceSignClass(v):''}" title="${money(v)}">${signed?balanceWon(v):money(v)}</td>`;
    const janSalary=activeMonths.find(m=>m.month===`${S.allocationYear}-01`)?.salary_krw;
    const janNetRequired=carryPeriod && summary.carryforward_2026_recorded && janSalary!=null
      ?Math.max(0,janSalary-summary.carryforward_2026_krw):null;
    const balanceHistory=`<div class="table-wrap balance-history"><table>
      <thead><tr><th class="source-name-sticky">정산 항목 (원)</th>${balanceColumns.map(n=>`<th>${n}</th>`).join('')}</tr></thead>
      <tbody>
        <tr><th class="source-name-sticky">해당 월 결정인건비</th>${carryPeriod?balanceCell(null):''}${activeMonths.map(m=>balanceCell(m.salary_krw)).join('')}</tr>
        <tr><th class="source-name-sticky">해당 월 편성금액</th>${carryPeriod?balanceCell(null):''}${activeMonths.map(m=>balanceCell(m.plan_total_krw)).join('')}</tr>
        <tr><th class="source-name-sticky">당월 초과(+) · 부족(-)</th>${carryPeriod?balanceCell(summary.carryforward_2026_krw,true):''}${activeMonths.map(m=>balanceCell(m.shortfall_krw,true)).join('')}</tr>
        <tr class="balance-running"><th class="source-name-sticky">누적 초과(+) · 부족(-)</th>${carryPeriod?balanceCell(summary.carryforward_2026_krw,true):''}${activeMonths.map(m=>balanceCell(m.running_shortfall_krw,true)).join('')}</tr>
      </tbody></table></div>`;
    const openingPanel=summary.is_2026_transition?`<section class="legacy-settlement ${!summary.opening_recorded?'needs-entry':''}">
      <div><b>2026년 1~8월 누적 차액</b><p>기존 엑셀에서 이미 지급된 1~8월은 월별로 다시 입력하지 않습니다. 당시 실제 지급액 총액에서 결정인건비 총액을 뺀 차액만 입력하세요.</p></div>
      <form id="opening-2026-form" class="opening-form">
        <label>누적 차액 (원) · 양수: 초과 / 음수: 부족
          <input name="shortfall_krw" type="number" step="1" class="signed-balance-input ${balanceSignClass(summary.legacy_shortfall_krw)}" ${canEdit()?'':'disabled'} required placeholder="예: 300000 또는 -200000" value="${summary.legacy_shortfall_krw??''}"/></label>
        <label>메모 (선택)<input name="note" maxlength="500" ${canEdit()?'':'disabled'} value="${esc(summary.legacy_note||'')}" placeholder="정산 근거 등"/></label>
        ${canEdit()?`<button class="primary" type="submit">누적 차액 저장</button>`:''}
      </form>
      <div class="muted small">${summary.opening_recorded?'입력됨 · 9~12월 지급 편성과 연동됨':'미입력 · 아래 연말 잔여 부족액은 아직 확정되지 않습니다.'}</div>
    </section>`:'';
    const carryPanel=carryPeriod?`<section class="legacy-settlement ${!summary.carryforward_2026_recorded?'needs-entry':''}">
        <div><b>2026년 누적 차액 → 2027년 이월</b><p>2026년 실제 지급액에서 결정인건비를 뺀 최종 차액을 입력하세요. 초과 수령은 양수(+), 미수령·부족은 음수(−)입니다. 2026년 과제별 월별 금액은 다시 입력하지 않습니다.</p></div>
        <form id="carry-2026-form" class="opening-form">
          <label>최종 누적 초과(+) / 부족(-)액 (원)<input name="shortfall_krw" type="number" step="1" class="signed-balance-input ${balanceSignClass(summary.carryforward_2026_krw)}" required value="${summary.carryforward_2026_krw??''}" placeholder="미입력 · 0원이라면 0 입력"/></label>
          <label>정산 근거 메모<input name="note" maxlength="500" value="${esc(summary.carryforward_2026_note||'')}" placeholder="2026년 결정인건비 및 지급 엑셀 확인"/></label>
          ${canEdit()?`<button class="primary" type="submit">2027년 이월금 저장</button>`:''}
        </form><div class="muted small">${summary.carryforward_2026_recorded?'2027년 1월 누적 잔액에 반영됨':'미입력: 2027년 연간 잔여액은 확정되지 않습니다.'}</div></section>`:'';
        const balanceMessage=!hasBalance?'이월 차액 미입력':currentBalance<0?'추가 편성 필요':currentBalance>0?'초과 편성 · 확인 필요':'결정인건비 충족';
    const monthButtons=data.months.map((m,i)=>{
      const num=i+1,blocked=m.month<START_MONTH;
      const chosen=S.rangeStart!==null&&num>=S.rangeStart&&num<=S.rangeEnd;
      const selectedVal=currentSource?m.plans[String(currentSource.id)]:undefined;
      const paid=currentSource&&m.paid_source_ids.includes(currentSource.id);
      return `<button type="button" class="allocation-month ${chosen?'selected':''} ${selectedVal!==undefined?'allocated':''} ${paid?'paid':''}"
        data-allocation-month="${num}" aria-pressed="${chosen}" ${blocked?'disabled':''}
        title="${esc(m.month)} ${paid?'· 지급 확인 내역 있음':''}"><b>${num}월</b><span>${selectedVal===undefined?'미편성':inManwon(selectedVal)+'만원'}</span>
        ${paid?'<small>지급 확인</small>':''}</button>`;
    }).join('');
    const labels=choices.map(s=>`<option value="${s.id}" ${s.id===S.allocationSource?'selected':''}>${esc(kindLabel(s.kind))} · ${esc(s.name)}</option>`).join('');
    $('main').innerHTML=allocationModeTabs()+`<section class="panel allocation-workspace">
      <div class="list-header"><h3>연구원별 인건비 지급 편성</h3><div class="inline">
        <label class="allocation-select-unlabeled"><span class="visually-hidden">연도</span><select id="allocation-year" aria-label="조회 연도">${yyyyOptions(S.allocationYear)}</select></label>
        <label class="allocation-select-unlabeled"><span class="visually-hidden">연구원</span><select id="allocation-person" aria-label="연구원 선택">${persons.map(p=>`<option value="${p.id}" ${p.id===S.allocationResearcher?'selected':''}>${esc(p.name)} · ${esc(trackLabel(p.current_internal_track)||p.current_academic_label)}${p.is_graduated?' · 졸업':''}</option>`).join('')}</select></label>
      </div></div>
      <div class="allocation-overview">
        <div class="allocation-balance-primary ${hasBalance?balanceSignClass(currentBalance):''}">
          <span>${summary.is_2026_transition?'2026년 연말':'연간'} 잔여 초과(+) / 부족(-)</span>
          <strong class="${hasBalance?balanceSignClass(currentBalance):'balance-missing'}">${hasBalance?balanceWon(currentBalance):'미입력'}</strong>
          <small>${balanceMessage}</small>
        </div>
        <div class="allocation-balance-breakdown">
          ${carryPeriod?`<div><span>2026년 최종 이월 차액</span><b class="${balanceSignClass(summary.carryforward_2026_krw)}">${balanceWon(summary.carryforward_2026_krw)}</b></div>`:''}
          
          <div><span>${S.allocationYear}년 총 결정인건비</span><b>${money(targetTotal)}</b></div>
          <div><span>${S.allocationYear}년 총 지급 편성합계</span><b>${money(annualTotal)}</b></div>

        </div>
      </div>
      ${carryPanel}
      <div class="allocation-month-heading">${carryPeriod?'2026년 이월부터':'해당 연도'} 월별 초과·부족 누적 현황</div>
      <p class="balance-unit-help">표시 단위: 원</p>
      ${balanceHistory}
      <div class="allocation-config"><label>지급할 재원·과제<select id="allocation-source">${labels}</select></label>
        <label>선택 구간의 월 지급액 (원)<input type="number" id="allocation-amount" min="0" step="1" placeholder="예: 800000"/></label></div>
      <div class="allocation-month-heading">월 범위 선택 <span id="selected-range">${S.rangeStart&&S.rangeEnd?`${S.rangeStart}~${S.rangeEnd}월`:'시작월과 종료월 선택'}</span></div>
      <div class="allocation-month-grid" id="allocation-month-grid">${monthButtons}</div>
      <div class="actionbar">${canEdit()?`<button class="primary" id="apply-allocation">선택 기간에 금액 적용</button>
        <button id="clear-allocation">선택 기간 편성 삭제</button>`:''}<span class="muted small">월을 드래그하거나 시작월·종료월을 차례로 클릭해 선택</span></div>
    </section>
    <section class="panel"><div class="list-header"><h3>재원별 월간 지급 편성표</h3>
      <span class="muted small">원 단위 · 공란은 미편성 · 지급 확인 월 수정 제한</span></div>
      <div class="table-wrap allocation-ledger"><table><thead><tr><th class="source-name-sticky">재원</th>${data.months.map((m,i)=>`<th>${i+1}월</th>`).join('')}<th>연간합계</th></tr></thead>
        <tbody>${includedSources.map(s=>{
          const values=data.months.map(m=>m.plans[String(s.id)]);
          return `<tr class="${s.id===S.allocationSource?'selected-source-row':''}"><td class="source-name-sticky"><button type="button" data-source-pick="${s.id}" class="list-link">${esc(s.name)}</button><small>${esc(kindLabel(s.kind))}</small></td>
            ${values.map(v=>`<td class="right">${amountOrDash(v)}</td>`).join('')}<td class="right"><strong>${money(values.reduce((t,v)=>t+(v||0),0))}</strong></td></tr>`;
        }).join('') || `<tr><td colspan="14" class="empty">이 연구원에게 지급이 편성되거나 지급 기록이 있는 재원이 없습니다. 위 재원 선택창에서 새 편성을 시작할 수 있습니다.</td></tr>`}
        <tr class="refund-total-offset"><th class="source-name-sticky">환수 완료 차감</th>${data.months.map(m=>`<td class="right">${m.refund_completed_krw?money(-m.refund_completed_krw):'—'}</td>`).join('')}<td class="right">${data.months.some(m=>m.refund_completed_krw)?money(-data.months.reduce((v,m)=>v+m.refund_completed_krw,0)):'—'}</td></tr>
        <tr class="annual-total"><th class="source-name-sticky">환수 반영 순편성합계</th>${data.months.map(m=>`<th class="right">${m.is_legacy_period?'—':money(m.plan_total_krw)}</th>`).join('')}<th class="right">${money(annualTotal)}</th></tr>
        </tbody></table></div>
    </section>
    <section class="panel"><div class="list-header"><h3>연구원 전체 지급편성 엑셀</h3><button id="allocation-export-person" type="button" class="primary">선택 연구원 · 전체 과제 Excel 다운로드</button></div><div class="muted small">선택한 연도에 편성액이 있는 모든 과제·재원과 1~12월 금액 및 합계를 한 파일로 출력합니다.</div></section>
    <section class="panel"><div class="list-header"><h3>과제별 지급편성 엑셀 출력</h3><div class="inline">
       <label>과제<select id="allocation-export-project"><option value="">과제 선택</option>${projectSources.map(s=>`<option value="${s.project_id}">${esc(s.name)} · ${esc(s.sponsor||'')}</option>`).join('')}</select></label>
       <button id="allocation-export" type="button">선택 과제 Excel 다운로드</button></div></div></section>`;
    bindAllocationModeTabs();
    // Repaint the input immediately as the signed 2026 opening amount is edited.
    for(const input of document.querySelectorAll('.allocation-workspace .signed-balance-input')){
      input.addEventListener('input',()=>{
        input.classList.remove('balance-excess','balance-shortage','balance-neutral');
        if(input.value.trim()!=='')input.classList.add(balanceSignClass(Number(input.value)));
      });
    }
    if($('opening-2026-form'))$('opening-2026-form').onsubmit=async e=>{e.preventDefault();
      try{
        const raw=e.currentTarget.elements.shortfall_krw.value.trim();
        if(!/^-?\d+$/.test(raw)||!Number.isSafeInteger(Number(raw))||Math.abs(Number(raw))>1e11)
          throw Error('초과액은 양수, 부족액은 음수로 원 단위 정수를 입력하세요.');
        const amount=Number(raw);
        if(!confirm(`2026년 1~8월 누적 차액을 ${money(amount)}으로 저장하시겠습니까? 이전 1~8월 지급 내역은 수정하지 않습니다.`))return;
        await api('/api/allocations/opening-2026',{researcher_id:S.allocationResearcher,shortfall_krw:amount,note:e.currentTarget.elements.note.value});
        notify('2026년 1~8월 누적 차액을 저장했습니다.');await render();
      }catch(err){notify(explainError(err),true);}
    };
    if($('carry-2026-form'))$('carry-2026-form').onsubmit=async e=>{e.preventDefault();try{
      const raw=e.currentTarget.elements.shortfall_krw.value.trim();
      if(!/^-?\d+$/.test(raw)||!Number.isSafeInteger(Number(raw)))throw Error('원 단위 정수로 입력해 주세요.');
      const amount=Number(raw);if(!confirm(`2026년 최종 누적 차액 ${money(amount)}을 2027년으로 이월할까요?`))return;
      await api('/api/allocations/carryforward-2026',{researcher_id:S.allocationResearcher,shortfall_krw:amount,note:e.currentTarget.elements.note.value});
      notify('2026년 누적 차액을 2027년 이월액으로 저장했습니다.');await render();
    }catch(err){notify(explainError(err),true);}};
        $('allocation-export-person').onclick=()=>{openFile(`/api/exports/allocations/researcher/${S.allocationResearcher}/${S.allocationYear}`);};
    $('allocation-year').onchange=e=>{S.allocationYear=Number(e.target.value);S.rangeStart=null;S.rangeEnd=null;S.rangeAnchor=null;render();};
    $('allocation-person').onchange=e=>{S.allocationResearcher=Number(e.target.value);S.rangeStart=null;S.rangeEnd=null;S.rangeAnchor=null;render();};
    $('allocation-source').onchange=e=>{S.allocationSource=Number(e.target.value);S.rangeStart=null;S.rangeEnd=null;S.rangeAnchor=null;render();};
    document.querySelectorAll('[data-source-pick]').forEach(b=>b.onclick=()=>{S.allocationSource=Number(b.dataset.sourcePick);render();});
    const monthEls=[...document.querySelectorAll('[data-allocation-month]')];
    const highlight=()=>{monthEls.forEach(b=>{const n=Number(b.dataset.allocationMonth);const sel=S.rangeStart!==null&&n>=S.rangeStart&&n<=S.rangeEnd;
      b.classList.toggle('selected',sel);b.setAttribute('aria-pressed',String(sel));});
      $('selected-range').textContent=S.rangeStart!==null?`${S.rangeStart}~${S.rangeEnd}월`:'시작월과 종료월 선택';};
    let dragging=false,dragBegin=null,dragMoved=false;
    monthEls.forEach(b=>{
      b.onclick=()=>{if(dragMoved){dragMoved=false;return;}const n=Number(b.dataset.allocationMonth);
        if(S.rangeAnchor===null){S.rangeAnchor=n;S.rangeStart=n;S.rangeEnd=n;}
        else{S.rangeStart=Math.min(S.rangeAnchor,n);S.rangeEnd=Math.max(S.rangeAnchor,n);S.rangeAnchor=null;}
        highlight();};
      b.onpointerdown=()=>{dragging=true;dragBegin=Number(b.dataset.allocationMonth);dragMoved=false;};
      b.onpointerenter=()=>{if(dragging&&!b.disabled){const n=Number(b.dataset.allocationMonth);dragMoved=dragMoved||n!==dragBegin;
        if(dragMoved){S.rangeStart=Math.min(dragBegin,n);S.rangeEnd=Math.max(dragBegin,n);highlight();}}};
      b.onpointerup=()=>{if(dragging&&dragMoved){S.rangeAnchor=null;highlight();}dragging=false;};
    });
    const gridEl=$('allocation-month-grid');gridEl.onpointerleave=()=>{dragging=false;};
    async function applyAmount(clear){if(!currentSource)throw Error('재원을 선택하세요.');
      if(S.rangeStart===null||S.rangeEnd===null)throw Error('적용할 시작월과 종료월을 선택하세요.');
      const raw=$('allocation-amount').value;
      if(!clear&&(!/^\d+$/.test(raw)||!Number.isSafeInteger(Number(raw))))throw Error('원 단위의 0원 이상 정수를 입력하세요.');
      const amount=clear?null:Number(raw);const expected={};
      for(let n=S.rangeStart;n<=S.rangeEnd;n++){const m=data.months[n-1];expected[m.month]=m.revision;}
      if(!confirm(`${esc(currentSource.name)} · ${S.rangeStart}~${S.rangeEnd}월의 월 지급계획을 ${clear?'삭제':money(amount)+'으로 변경'}하시겠습니까?`))return;
      await api('/api/allocations/range',{year:S.allocationYear,researcher_id:S.allocationResearcher,source_id:S.allocationSource,
        start_month:S.rangeStart,end_month:S.rangeEnd,amount_krw:amount,expected_revisions:expected});
      notify(`${S.rangeStart}~${S.rangeEnd}월의 지급 편성정보를 저장했습니다.`);S.rangeAnchor=null;await render();
    }
    if($('apply-allocation'))$('apply-allocation').onclick=async()=>{try{await applyAmount(false);}catch(err){notify(explainError(err),true);}};
    if($('clear-allocation'))$('clear-allocation').onclick=async()=>{try{await applyAmount(true);}catch(err){notify(explainError(err),true);}};
    $('allocation-export').onclick=()=>{const pid=$('allocation-export-project').value;if(!pid){notify('과제를 선택하세요.',true);return;}
      openFile(`/api/exports/allocations/project/${pid}/${S.allocationYear}`);};
  }

  // In-place, expandable salary adjustments without navigating to a new page.
  function payrollAdjustInline(person,sources,month){
    const adjustments=person.adjustments||[];
    return `<tr class="payroll-adjust-expansion"><td colspan="10"><div class="payroll-adjust-detail">
      <div class="space-between"><h4>${esc(person.name)} · 별도 조정</h4><span class="mini">${esc(S.month)} · 조정 합계 ${money(person.adjustment_krw)} · 최종 결정인건비 ${money(person.salary_krw)}</span></div>
      ${person.graduation_zero_window?`<div class="callout">기본 결정액은 0원입니다. 결정액을 추가하려면 금액과 사유를 입력하세요. 지급 편성만 할 때는 아래 재원별 지급 편성을 이용하세요.</div>`:''}
      ${canEdit()?`<form id="pay-adjust" class="payroll-adjust-form"><div class="formgrid three">
        <label>조정 구분<select name="category">${person.graduation_zero_window?'<option value="GRADUATION_EXCEPTION">졸업 예외 결정액</option>':
          '<option value="OTHER">기타 조정</option><option value="BONUS">과제 인센티브</option><option value="ASSISTANT">실험조교</option>'}</select></label>
        <label>${person.graduation_zero_window?'추가 결정액 (원)':'조정 금액 (원) · + / −'}<input name="amount_krw" type="number" step="1" ${person.graduation_zero_window?'min="1"':''} required placeholder="예: 500000"/></label>
        <label>조정 사유<input name="reason" maxlength="500" required placeholder="조정 근거를 입력하세요."/></label></div>
        <div class="actionbar"><button type="submit" class="primary">조정 내역 추가 · 결정인건비 반영</button></div></form>`:''}
      <h4 style="margin-top:19px">등록된 조정 내역</h4>
      ${adjustments.length?grid(['구분','증감 금액','조정 사유','관리'],adjustments,a=>`<tr>
        <td>${esc(a.category==='GRADUATION_EXCEPTION'?'졸업 예외':a.category==='ASSISTANT'?'실험조교':a.category==='BONUS'?'인센티브':'기타')}</td>
        <td class="right ${a.amount_krw<0?'numneg':'numpos'}">${a.amount_krw>0?'+':''}${money(a.amount_krw)}</td>
        <td>${esc(a.reason)}</td><td>${canEdit()&&month.version?.status==='DRAFT'&&a.id?`<button class="danger" type="button" data-remove-adjust="${a.id}">삭제</button>`:'—'}</td></tr>`):'<div class="empty">등록된 별도 조정 내역이 없습니다.</div>'}
      <details class="payroll-inline-sources" ${person.graduation_zero_window?"open":""}><summary>재원별 지급 편성 상세 보기</summary>
        ${grid(['재원 종류','재원명','프로그램 계획액','iRIMS 예정액','iRIMS 지급기록'],sources,source=>{
          const x=(person.plan_cells||[]).find(v=>v.source_id===source.id);
          return `<tr><td>${esc(kindLabel(source.kind))}</td><td>${esc(source.name)}</td><td class="right">${money(x?.planned_krw)}</td><td class="right">${money(x?.registered_krw)}</td><td class="right">${money(x?.irim_paid_krw)}</td></tr>`;
        })}
        ${canEdit()?`<form id="pay-plan" class="payroll-source-plan"><div class="formgrid two"><label>재원<select name="source_id">${options(projectChoices(sources,Number(String(S.month).slice(0,4))).filter(x=>!x.project_id||(x.start_date?.slice(0,7)<=S.month && x.end_date?.slice(0,7)>=S.month)),'id','name','재원 선택')}</select></label>
          <label>계획금액 (원 · 공란은 입력 삭제)<input name="amount_krw" type="number" min="0" step="1" placeholder="예: 800000"/></label></div>
          <button type="submit">지급 편성 계획 수정</button></form>`:''}
      </details></div></td></tr>`;
  }

  async function payrollMonthly(){const [month,sources]=await Promise.all([api(`/api/payroll/${S.month}`),api('/api/sources')]);
    const people=(month.people||[]).filter(r=>r.refund_completed_krw||visibleInPayroll(r,month.current_month)).sort((a,b)=>a.researcher_id-b.researcher_id);
    const candidates=month.graduate_candidates||[];
    const pending=S.gradEditMonth===S.month&&S.payrollAdjustOpen&&candidates.find(p=>p.researcher_id===S.selectedResearcher);
    if(pending&&!people.some(p=>p.researcher_id===pending.researcher_id&&!p.refund_only)){
      const old=people.find(p=>p.researcher_id===pending.researcher_id);
      const row={...pending,post_graduation:true,graduation_zero_window:true,base_krw:0,salary_krw:0,
        adjustment_krw:0,net_plan_total_krw:old?.net_plan_total_krw||0,net_difference_krw:old?.net_plan_total_krw||0,
        refund_only:false,preview:true};
      if(old)Object.assign(old,row);else people.push(row);
    }
    const selected=people.find(r=>!r.refund_only&&r.researcher_id===S.selectedResearcher)||people.find(r=>!r.refund_only);
    const sourceKind=sources.reduce((m,s)=>(m[s.id]=s,m),{});
    const staleGraduation=people.filter(r=>r.finalized_needs_recheck);
    $('main').innerHTML=
    (staleGraduation.length?`<div class="banner warning"><b>졸업예정월 변경 후 재검토가 필요한 과거 확정자료 ${staleGraduation.length}건</b><p>과거 확정본은 변경하지 않습니다. 최신 계산 결과를 확인하고 새 수정본으로 기록하세요.</p></div>`:'')+
    `<section class="panel"><div class="inline">${monthInput()}
    ${canEdit()&&candidates.length?`<label>졸업 후 예외 입력<select id="graduate-payroll">
    <option value="">졸업 연구원 선택</option>${candidates.map(p=>`<option value="${p.researcher_id}">${esc(p.name)} · ${esc(p.graduation_month||'졸업')}</option>`).join('')}</select></label>
    <span class="muted small">선택한 달에만 결정액과 지급 편성을 각각 입력할 수 있습니다.</span>`:''}</div></section>
    <div class="kpi-grid"><div class="kpi"><div class="k-label">총 결정인건비</div><strong>${money(people.reduce((s,r)=>s+(r.salary_krw||0),0))}</strong><em>${people.filter(p=>!p.preview).length}명 계산</em></div>
    <div class="kpi"><div class="k-label">순 지급합계</div><strong>${money(people.reduce((s,r)=>s+r.net_plan_total_krw,0))}</strong><em>환수 완료 ${money(people.reduce((s,r)=>s+r.refund_completed_krw,0))} 차감</em></div>
    <div class="kpi"><div class="k-label">차액 사유 필요</div><strong>${people.filter(r=>(r.has_plan||r.refund_completed_krw)&&!(r.graduation_zero_window&&r.salary_krw===0)&&r.net_difference_krw!=null&&r.net_difference_krw!==0).length}명</strong><em>차이 사유 기록</em></div>
    <div class="kpi"><div class="k-label">국가과제 참여율 초과</div><strong>${people.filter(r=>r.national_percent>100).length}명</strong><em>100% 초과 주의</em></div></div>
    <section class="panel" style="margin-top:20px"><h3>월별 인건비 통합표</h3><div class="payroll-display-toolbar"><div class="payroll-table-controls">${payrollGraduationFilter()}</div><div class="annual-unit-note">— 자료 없음 · 완료된 환수액을 순 지급합계에 차감</div></div>${grid(['연구원','트랙','기본급','책임·참여','별도 조정','최종 결정액','순 지급합계','환수 완료','차액','상세'],people,r=>
      `<tr><td><b>${esc(r.name)}</b></td><td>${esc(trackLabel(r.track)||'—')}${r.graduation_zero_window?`<div style="margin-top:4px">${kw('pending',r.post_graduation?'졸업 후 예외':'졸업 직전·당월 0원')}</div>`:''}</td><td class="right">${money(r.base_krw)}</td><td class="right">${money(r.refund_only?null:(r.lead_bonus_krw||0)+(r.participant_bonus_krw||0))}</td><td class="right">${money(r.adjustment_krw)}</td>
      <td class="right"><strong>${money(r.salary_krw)}</strong></td><td class="right"><strong>${money(r.net_plan_total_krw)}</strong></td>
      <td class="right">${money(r.refund_completed_krw||null)}</td><td class="right">${renderMoney(r.net_difference_krw)}</td>
      <td>${r.refund_only?'—':`<button type="button" data-pay-person="${r.researcher_id}" aria-expanded="${S.payrollAdjustOpen&&selected?.researcher_id===r.researcher_id}">별도 조정</button>`}</td></tr>
      ${S.payrollAdjustOpen&&selected?.researcher_id===r.researcher_id?payrollAdjustInline(r,sources,month):''}`,{tableClass:'monthly-payroll-table',scrollClass:'monthly-payroll-scroll',widths:[9,10,10,10,9,11,11,10,11,9]})}</section>
    ${canEdit()?`<section class="panel"><h3>월별 기준본 저장 (선택)</h3>
      <div class="callout">월별 입력은 저장 즉시 반영됩니다. 기준본을 따로 보관할 때는 국가과제 한도·미입력 등을 검증하며, 이후 수정할 경우 새 작업본을 생성합니다. 교수님 승인 단계는 없습니다.</div>
      <form id="pay-submit" class="stack"><label>차액 사유 (필요한 경우 입력)<textarea name="variance_reason" placeholder="배분 차액이 발생한 사유, 보완 예정 조치 등"></textarea></label>
      <button class="primary" type="submit" ${!month.version||month.version.status!=='DRAFT'?'disabled':''}>현재 월 기준본 보관</button></form></section>`:''}`;
    $('main').insertAdjacentHTML('afterbegin',payrollIndex());
    bindPayrollIndex();
    wireMonth();
    bindPayrollGraduationFilter();
    if($('graduate-payroll'))$('graduate-payroll').onchange=async e=>{
      if(!e.target.value)return;
      S.selectedResearcher=Number(e.target.value);S.gradEditMonth=S.month;
      S.payrollAdjustOpen=true;
      await render();
      document.querySelector('.payroll-adjust-expansion')?.scrollIntoView({block:'center'});
    };
    document.querySelectorAll('[data-pay-person]').forEach(b=>b.onclick=()=>{
      const rid=Number(b.dataset.payPerson);
      S.payrollAdjustOpen=(S.selectedResearcher!==rid)||!S.payrollAdjustOpen;
      S.selectedResearcher=rid;render();
    });
    document.querySelectorAll('[data-remove-adjust]').forEach(b=>b.onclick=async()=>{
      if(!confirm('이 별도 조정 내역을 삭제하시겠습니까?'))return;
      try{await api(`/api/adjustments/${b.dataset.removeAdjust}`,undefined,'DELETE');notify('조정 내역을 삭제했습니다.');render();}
      catch(err){notify(explainError(err),true);}
    });
    bindForm('pay-plan',async d=>{if(!d.source_id)throw Error('재원을 선택해 주세요.');await api(`/api/payroll/${S.month}/plans`,{
      researcher_id:selected.researcher_id,source_id:Number(d.source_id),amount_krw:d.amount_krw===''?null:Number(d.amount_krw),expected_edit_revision:month.version?.status==='DRAFT'?month.version.edit_revision:0});});
    bindForm('pay-adjust',async d=>{await api(`/api/payroll/${S.month}/adjustments`,{
      researcher_id:selected.researcher_id,category:d.category,amount_krw:Number(d.amount_krw),reason:d.reason,expected_edit_revision:month.version?.status==='DRAFT'?month.version.edit_revision:0});});
    bindForm('pay-submit',async d=>{await api(`/api/payroll/${S.month}/close`,{...d,expected_edit_revision:month.version?.status==='DRAFT'?month.version.edit_revision:0});});
  }

  // Stipend: one funding source edited as a researcher x month grid. Only
  // changed cells are sent; the server stores them as ordinary allocations.
  function annualSupport(data,options){
    const year=data.year,editable=canEdit();
    const months=data.months.map((_,i)=>i+1);
    const gap=m=>m.suggested==null?null:Math.max(0,m.suggested-(m.amount_krw||0));
    const sum=list=>list.reduce((a,b)=>a+(b||0),0);
    const totals=months.map(n=>sum(data.people.map(p=>gap(p.months[n-1]))));
    const rows=data.people.map(p=>{
      const cells=p.months.map((m,i)=>{
        const v=gap(m);
        const title=[p.name,m.month,m.stage,m.reason||('기준 '+money(m.target)+' · 기존 재원 '+money(m.base)+' · 스타이펜드 '+money(m.amount_krw||0)),m.locked?'변경 잠금':''].join(' ');
        return `<td class="${v?(m.locked?'aid-locked':'aid-positive'):'aid-muted'}" title="${esc(title)}">${money(v)}${v&&m.locked?'*':''}</td>`;
      }).join('');
      return `<tr><th scope="row" class="annual-name"><label>${editable?`<input type="checkbox" checked data-gap-person="${p.id}">`:''}${esc(p.name)}</label></th>${cells}<td class="annual-sum">${money(sum(p.months.map(gap)))}</td></tr>`;
    }).join('');
    return `<section class="panel gap-year">
      <div class="list-header"><h3>학기별 스타이펜드 부족분</h3><div class="actionbar">
      <select aria-label="대상 학기" id="gap-year">${termOptions()}</select><button id="gap-detail">월별 상세</button></div></div>
      <div class="gap-tools">
        <label>반영 기간 <select aria-label="반영 시작월" id="gap-from">${options(S.gapFrom||1)}</select></label>
        <span>~</span><select aria-label="반영 종료월" id="gap-to">${options(S.gapTo||months.length)}</select>
        <span id="gap-count" aria-live="polite"></span>
        ${editable?'<button class="primary" id="gap-save" disabled>부족분 일괄 반영</button>':''}
      </div>
      <p class="explain">박사 1,100,000원 · 석사 800,000원 기준에서 과제, BK, 기관계정과 이미 편성한 스타이펜드를 뺀 부족분입니다. 월 제목을 누르면 계산 내역을 볼 수 있습니다.</p>
      <div class="gap-note">단위 원 · 0원 충족 · — 대상 외 또는 보류 · * 변경 잠금 · 총합은 선택 기간 기준</div>
      <div class="table-wrap annual-grid"><table><thead><tr><th class="annual-name"><label>${editable?'<input type="checkbox" id="gap-all" aria-label="전체 연구원 선택" checked>':''}연구원</label></th>
      ${months.map(n=>`<th><button data-gap-month="${n}">${data.labels[n-1]}</button></th>`).join('')}<th class="annual-sum">총합</th></tr></thead>
      <tbody>${rows||'<tr><td colspan="8">해당 학기에 조회할 인원이 없습니다.</td></tr>'}
      <tr class="annual-total"><th class="annual-name">월별 합계</th>${totals.map(v=>`<th>${money(v)}</th>`).join('')}<th class="annual-sum">${money(sum(totals))}</th></tr></tbody></table></div>
      </section>`;
  }

  function bindAnnualSupport(data){
    const showMonth=n=>{S.supportMonth=n;S.supportDetail=true;render();};
    $('gap-detail').onclick=()=>showMonth(S.supportMonth||1);
    $('gap-year').onchange=changeTerm;
    document.querySelectorAll('[data-gap-month]').forEach(b=>b.onclick=()=>showMonth(+b.dataset.gapMonth));
    const picks=[...document.querySelectorAll('[data-gap-person]')],all=$('gap-all'),save=$('gap-save');
    if(S.gapSelection?.term===data.semester){
      for(const x of picks)x.checked=S.gapSelection.ids.includes(x.dataset.gapPerson);
    }
    function refresh(){
      const start=S.gapFrom=+$('gap-from').value,end=S.gapTo=+$('gap-to').value;
      const table=document.querySelector('.gap-year table');
      for(const row of table.rows)for(const c of row.cells)c.classList.toggle('gap-range',c.cellIndex>=start&&c.cellIndex<=end);
      const selected=picks.filter(x=>x.checked);
      if(all)S.gapSelection={term:data.semester,ids:selected.map(x=>x.dataset.gapPerson)};
      if(all){all.checked=selected.length===picks.length;all.indeterminate=selected.length>0&&!all.checked;}
      const changes=[],lines=[];
      let total=0,empty=0;
      for(const [i,p] of data.people.entries()){
        if(picks[i]&&!picks[i].checked)continue;
        let amount=0;
        for(let month=start;month<=end;month++){
          const m=p.months[month-1],delta=m.suggested-(m.amount_krw||0);
          if(m.locked||!m.editable||delta<=0)continue;
          if(!m.base)empty++;
          amount+=delta;
          changes.push({researcher_id:p.id,month,amount_krw:m.suggested});
        }
        if(amount){total+=amount;lines.push(p.name+'  +'+money(amount));}
      }
      $('gap-count').textContent=start>end?'종료월을 시작월 이후로 선택하세요.':`${lines.length}명 · ${changes.length}건 · 추가 ${money(total)}`;
      if(!save)return;
      save.disabled=!changes.length;
      save.onclick=async()=>{
        if(!confirm([`${data.months[start-1]} ~ ${data.months[end-1]} · ${changes.length}건에 ${money(total)}을 추가할까요?`,...lines,
          empty?`과제·BK·기관계정 편성액이 0원인 ${empty}건도 포함됩니다.`:''].join('\n')))return;
        save.disabled=true;
        try{
          await api('/api/stipend-allocations',{year:data.year,semester:data.semester,changes,apply_gap:true,expected_revisions:data.revisions});
          notify(`${changes.length}건에 ${money(total)}을 추가했습니다.`);await render();
        }catch(e){notify(explainError(e),true);refresh();}
      };
    }
    if(all)all.onchange=()=>{picks.forEach(x=>x.checked=all.checked);refresh();};
    for(const el of [...picks,$('gap-from'),$('gap-to')])el.onchange=refresh;
    refresh();
  }

  async function supportPage(visible){
    const data=await getStipendTerm();
    data.people=data.people.filter(visible);
    data.labels=data.months.map(m=>+m.slice(0,4)===data.year?periodLabel(m):m.slice(0,4)+'년 '+periodLabel(m));
    const mo=S.supportMonth??=1,year=+data.months[mo-1].slice(0,4),calendarMonth=+data.months[mo-1].slice(5);
    const options=n=>data.labels.map((label,i)=>`<option value="${i+1}" ${n===i+1?'selected':''}>${label}</option>`).join('');
    const exportOptions=value=>Array.from({length:data.semester.endsWith('-2')?14:12},(_,i)=>{
      const m=(data.year+Math.floor(i/12))+'-'+String(i%12+1).padStart(2,'0');
      return `<option value="${m}" ${m===value?'selected':''}>${m.slice(0,4)}년 ${periodLabel(m)}</option>`;
    }).join('');
    const exportBar=`<section class="aid-download">
      <div class="aid-download-row"><strong>담당자용 신청자료</strong>
      <span class="aid-period"><select id="aid-start" aria-label="추출 시작월">${exportOptions(data.months[mo-1])}</select>~
      <select id="aid-end" aria-label="추출 종료월">${exportOptions(data.months[mo-1])}</select></span>
      <button type="button" class="primary" id="aid-export">신청자료 Excel 다운로드</button></div>
      <details><summary>설명 보기</summary><p>풀링제 · 기관계정 · 스타이펜드 3개 시트로 내보냅니다. 풀링제는 체크한 국가과제만 과제별로 표시합니다. 졸업 인원 숨기기와 관계없이 선택 기간에 저장한 편성액만 포함합니다. 아직 반영하지 않은 권장액은 제외됩니다.</p></details></section>`;
    const people=data.people.map(p=>({...p,...p.months[mo-1]})).filter(p=>p.editable||p.amount_krw||p.institution);
    const change=p=>(p.suggested??0)-(p.amount_krw||0);
    const selectable=p=>canEdit()&&!p.locked&&p.suggested!=null&&change(p)!==0;
    const rows=people.map(p=>{
      const diff=change(p);
      const state=p.reason||(p.suggested>0?'대상':p.base===p.target?'기준 충족':'기준 초과');
      return `<tr><th scope="row">${esc(p.name)}</th><td>${p.stage}</td>
        <td>${money(p.base-p.bk-p.institution)}</td><td>${money(p.bk)}</td>
        <td class="${p.institution?'funded':''}">${p.institution?'대상 · '+money(p.institution):'비대상'}</td>
        <td><b>${money(p.base)}</b></td><td>${money(p.target)}</td>
        <td class="${p.suggested?'funded':''}">${state}</td>
        <td>${money(p.amount_krw||0)}</td><td class="gap-value">${money(p.suggested)}</td>
        <td>${p.locked?'변경 잠금':selectable(p)?`<label><input type="checkbox" class="gap-pick" value="${p.id}" aria-label="${esc(p.name)} 반영"> ${diff>0?'+':''}${money(diff)}</label>`:diff===0&&p.suggested!=null?'일치':'—'}</td></tr>`;
    }).join('');
    $('main').innerHTML=allocationModeTabs()+exportBar+(S.supportDetail?`<section class="panel aid">
      <div class="list-header"><h3>기관계정 · 스타이펜드 대상 확인</h3>
      <div class="actionbar"><button id="gap-back">학기별 부족분</button><select aria-label="조회 학기" id="aid-year">${termOptions()}</select>
      <select aria-label="조회 월" id="aid-month">${options(mo)}</select></div></div>
      <div class="aid-summary"><span>기관계정 편성 <b>${people.filter(p=>p.institution).length}명</b></span>
      <span>스타이펜드 대상 <b>${people.filter(p=>p.suggested).length}명</b></span>
      <span>권장 편성 합계 <b>${money(people.reduce((s,p)=>s+(p.suggested||0),0))}</b></span></div>
      <p class="explain">기관계정은 편성액이 있는 사람만 대상으로 표시합니다. 과제·BK·기관계정의 환수 전 편성 합계에서 박사 1,100,000원, 석사 800,000원까지 부족한 금액이 스타이펜드 권장액입니다. 인턴은 제외합니다.</p>
      <div class="table-wrap"><table><thead><tr><th rowspan="2">연구원</th><th rowspan="2">학위</th><th colspan="4">기존 지급 편성</th><th colspan="5">스타이펜드</th></tr>
      <tr><th>전체 과제</th><th>BK</th><th>기관계정</th><th>합계</th><th>기준액</th><th>판정</th><th>현재</th><th>권장액</th><th>변경액</th></tr></thead>
      <tbody>${rows||'<tr><td colspan="11">조회할 인원이 없습니다.</td></tr>'}</tbody></table></div>
      ${canEdit()?`<div class="actionbar"><button id="aid-all">부족분만 선택</button><button id="aid-none">선택 해제</button>
      <button id="aid-apply" class="primary" disabled>선택한 인원 반영</button></div>`:''}
      <p class="muted small">선택한 월의 스타이펜드를 권장액으로 변경합니다. 기존 금액을 줄이려면 해당 행을 직접 선택하세요. 미편성 월은 재원 합계가 0원이므로 과제와 BK 편성을 먼저 확인하세요.</p>
      </section>`:annualSupport(data,options));
    bindAllocationModeTabs();
    if(S.supportDetail){
    $('gap-back').onclick=()=>{S.supportDetail=false;render();};
    $('aid-year').onchange=changeTerm;
    $('aid-month').onchange=e=>{S.supportMonth=+e.target.value;render();};
    }
    $('aid-start').onchange=()=>{if($('aid-end').value<$('aid-start').value)$('aid-end').value=$('aid-start').value;};
    $('aid-export').onclick=()=>{
      const a=$('aid-start').value,b=$('aid-end').value;
      if(a>b||(+b.slice(0,4)- +a.slice(0,4))*12+Number(b.slice(5))-Number(a.slice(5))>=12)
        return notify('시작월부터 최대 12개월까지 선택하세요.',true);
      openFile(`/api/exports/applications/${a.slice(0,4)}?start=${+a.slice(5)}&end=${+b.slice(5)}&end_year=${b.slice(0,4)}`);
    };
    if(!S.supportDetail)return bindAnnualSupport(data);
    if(!canEdit())return;
    const picks=[...document.querySelectorAll('.gap-pick')],apply=$('aid-apply');
    const person=x=>people.find(p=>p.id===+x.value);
    const selected=()=>picks.filter(x=>x.checked).map(person);
    const refresh=()=>{const n=selected().length;apply.disabled=!n;apply.textContent=n?`${calendarMonth}월 · ${n}명 반영`:'선택한 인원 반영';};
    picks.forEach(x=>x.onchange=refresh);
    $('aid-all').onclick=()=>{picks.forEach(x=>x.checked=change(person(x))>0);refresh();};
    $('aid-none').onclick=()=>{picks.forEach(x=>x.checked=false);refresh();};
    apply.onclick=async()=>{
      const list=selected();
      if(!list.length||!confirm(`${year}년 ${calendarMonth}월 스타이펜드를 변경할까요?\n`+list.map(p=>`${p.name}  ${money(p.amount_krw||0)} → ${money(p.suggested)}`).join('\n')))return;
      apply.disabled=true;
      try{
        await api('/api/stipend-allocations',{year:data.year,semester:data.semester,apply_gap:true,expected_revisions:data.revisions,
          changes:list.map(p=>({researcher_id:p.id,month:mo,amount_krw:p.suggested}))});
        notify('스타이펜드 편성에 반영했습니다.');await render();
      }catch(e){notify(explainError(e),true);refresh();}
    };
  }


  async function stipendAllocationPage(visible){
    const data=await getStipendTerm();
    const editable=canEdit();
    const body=data.people.filter(visible).map(p=>{
      const total=p.months.reduce((t,m)=>t+(m.amount_krw||0),0);
      return `<tr><th scope="row" class="source-name-sticky">${esc(p.name)}</th>${p.months.map((m,i)=>`<td>
        <input type="number" class="stipend-cell" min="0" step="1" data-rid="${p.id}" data-month="${i+1}"
          data-original="${m.amount_krw??''}" value="${m.amount_krw??''}" aria-label="${esc(p.name)} ${m.month} 스타이펜드"
          ${editable&&(m.editable||(m.manual_only&&S.stipendGraduates))?'':'disabled'} placeholder="${m.editable?'':'—'}" /></td>`).join('')}
        <td class="right"><strong>${money(total)}</strong></td></tr>`;
    }).join('')||'<tr><td colspan="8" class="empty">선택한 학기에 인건비 대상 연구원이 없습니다.</td></tr>';
    $('main').innerHTML=allocationModeTabs()+`<section class="panel stipend-workspace"><div class="list-header"><h3>스타이펜드 편성</h3>
      <label class="semester-choose">대상 학기<select id="stipend-year">${termOptions()}</select></label></div>
      <label class="graduate-choice"><input id="stipend-graduates" type="checkbox" ${S.stipendGraduates?'checked':''}/> 졸업 후 수동 편성 허용</label>
      <p class="explain">부족분 자동 계산은 ‘지원 대상 · 신청자료’에서 할 수 있습니다. 여기에서는 월별 금액(원)을 직접 입력하세요. 저장하면 연구원별 지급 편성의 재원 '스타이펜드'로 반영되어 편성합계·초과/부족에 포함됩니다. 칸을 비우면 편성이 해제됩니다.</p>
      <div class="table-wrap stipend-table"><table><thead><tr><th class="source-name-sticky">연구원</th> ${data.months.map(m=>`<th>${+m.slice(0,4)===data.year?'':m.slice(0,4)+'년 '}${periodLabel(m)}</th>`).join('')}<th>기간 합계</th></tr></thead>
        <tbody>${body}</tbody></table></div>
      ${editable?`<div class="actionbar"><button type="button" id="stipend-save" class="primary">변경한 칸 저장</button><span class="muted small" id="stipend-dirty">변경 없음</span></div>`:''}
      </section>`;
    bindAllocationModeTabs();
    $('stipend-graduates').onchange=e=>{S.stipendGraduates=e.target.checked;render();};
    $('stipend-year').onchange=changeTerm;
    const changes=()=>[...document.querySelectorAll('.stipend-cell')].filter(x=>x.value.trim()!==x.dataset.original);
    document.querySelectorAll('.stipend-cell').forEach(x=>x.oninput=()=>{
      x.classList.toggle('changed',x.value.trim()!==x.dataset.original);
      const n=changes().length;if($('stipend-dirty'))$('stipend-dirty').textContent=n?`${n}칸 변경됨`:'변경 없음';
    });
    if($('stipend-save'))$('stipend-save').onclick=async()=>{try{
      const list=changes().map(x=>{
        const raw=x.value.trim();
        if(raw!==''&&(!/^\d+$/.test(raw)||!Number.isSafeInteger(Number(raw))))throw Error('금액은 0 이상의 원 단위 정수로 입력하세요.');
        return {researcher_id:Number(x.dataset.rid),month:Number(x.dataset.month),amount_krw:raw===''?null:Number(raw)};
      });
      if(!list.length)throw Error('변경한 칸이 없습니다.');
      const result=await api('/api/stipend-allocations',{year:data.year,semester:data.semester,changes:list,expected_revisions:data.revisions});
      notify(`스타이펜드 ${result.changed_cells}칸을 저장했습니다.`);await render();
    }catch(e){notify(explainError(e),true);}};
  }

  // Safe semester batch editing. All changes are staged by a read-only
  // preview; the backend enforces month/revision conflicts atomically.
  async function semesterAllocationPage(graduated){
    const config=await api('/api/semester-allocations/options');
    if(!config.semesters.some(x=>x.value===S.semester))S.semester=config.semesters[0].value;
    const selected=config.semesters.find(x=>x.value===S.semester);
    const persons=config.people||[];
    const labels={BK_MASTER:'석사',BK_DOCTOR:'박사 재학',BK_COMPLETED:'박사 수료',INSTITUTION_MASTER:'석사',INSTITUTION_DOCTOR:'박사'};
    const keys=Object.keys(labels),kinds=['BK','INSTITUTION'];
    const ratesFor=k=>keys.filter(key=>key.startsWith(k+'_'));
    const cells=persons.map(p=>`<tr ${graduated.has(p.id)?'data-graduated':''}><th scope="row">${esc(p.name)}${graduated.has(p.id)?'<small> · 졸업</small>':''}</th>${kinds.map(k=>`<td class="semester-entry" data-rid="${p.id}" data-kind="${k}">
      <div class="rate-picks" role="radiogroup" aria-label="${esc(p.name)} ${kindLabel(k)}">
      ${['',...ratesFor(k),'manual'].map(key=>`<label><input type="radio" name="rate-${p.id}-${k}" value="${key}" ${!key?'checked':''}>
        <span>${!key?'미적용':key==='manual'?'직접 입력':labels[key]}${labels[key]?`<small data-price="${key}">${money(config.rates[key])}</small>`:''}</span></label>`).join('')}
      </div><input type="number" class="semester-amount" min="0" step="1" placeholder="월 금액(원)" aria-label="${esc(p.name)} ${kindLabel(k)} 월 금액" hidden disabled/>
    </td>`).join('')}</tr>`).join('');
    const editor=`<details class="rate-editor" id="rate-editor"><summary>월 기준액 설정</summary>
      <p class="explain">변경한 기준액은 다음 편성부터 사용합니다. 저장된 편성은 그대로 유지됩니다.</p>
      <form id="rate-form"><div class="rate-fields">${keys.map(key=>`<label>${key.startsWith('BK_')?'BK':'기관계정'} · ${labels[key]}
      <input name="${key}" type="number" min="1" max="100000000000" required step="1" value="${config.rates[key]}"></label>`).join('')}</div>
      <div class="actionbar"><button type="submit" class="primary">기준액 저장</button><button type="reset">취소</button></div></form></details>`;
    $('main').innerHTML=allocationModeTabs()+`<section class="panel semester-workspace"><div class="list-header"><h3>BK · 기관계정 편성</h3>
      <label class="semester-choose">대상 학기<select id="semester-choice">${config.semesters.map(x=>`<option value="${x.value}" ${x.value===S.semester?'selected':''}>${esc(x.label)}</option>`).join('')}</select></label></div>
      <p class="explain">${esc(selected.first)} ~ ${esc(selected.last)} · 매월 동일한 금액이 각 연구원의 BK·기관계정 재원에 입력됩니다. 2027년 1~2월은 개별 편성만 가능합니다.</p>
      ${editor}
      <p class="explain">지급 기준을 선택하세요. 석사는 재학·수료 기준이 같습니다. 미적용은 기존 금액을 유지하며, 지급액을 없애려면 직접 입력에서 0원을 지정하세요.</p>
      <div class="table-wrap semester-table"><table><thead><tr><th>연구원</th><th>BK 장학금 · 월 금액</th><th>기관계정 균등지급 · 월 금액</th></tr></thead><tbody>${cells}</tbody></table></div>
      <div class="actionbar"><button type="button" id="semester-preview" class="primary">적용 전 검증 · 미리보기</button><button type="button" id="semester-apply" disabled>검증된 편성 일괄 적용</button></div>
      <div id="semester-preview-result" aria-live="polite"></div></section>`;
    bindAllocationModeTabs();
    $('semester-choice').onchange=e=>{S.semester=e.target.value;S.semesterPreview=null;render();};
    const form=$('rate-form'),entries=[...document.querySelectorAll('.semester-entry')];
    let edit=0;
    function invalidate(){
      edit++;S.semesterPreview=null;$('semester-apply').disabled=true;
      $('semester-preview-result').replaceChildren();
    }
    invalidate();
    function filterSemester(){
      document.querySelectorAll('.semester-table [data-graduated]').forEach(row=>row.hidden=!S.allocationShowGraduates);
      invalidate();
    }
    filterSemester();
    $('allocation-hide-graduates').onchange=e=>{S.allocationShowGraduates=!e.target.checked;filterSemester();};
    const dirty=()=>keys.some(key=>form.elements[key].valueAsNumber!==config.rates[key]);
    form.oninput=invalidate;
    form.onreset=()=>{$('rate-editor').open=false;invalidate();};
    form.onsubmit=async e=>{
      e.preventDefault();invalidate();
      const rates=Object.fromEntries(keys.map(key=>[key,form.elements[key].valueAsNumber]));
      const submit=form.querySelector('[type=submit]');submit.disabled=true;
      try{
        const result=await api('/api/semester-allocations/rates',{previous:config.rates,rates});
        if(!form.isConnected)return;
        config.rates=result.rates;
        for(const key of keys)form.elements[key].defaultValue=String(config.rates[key]);
        form.querySelectorAll('input').forEach(input=>input.value=input.defaultValue);
        document.querySelectorAll('[data-price]').forEach(el=>el.textContent=money(config.rates[el.dataset.price]));
        invalidate();$('rate-editor').open=false;notify('월 기준액을 저장했습니다. 기존 편성은 유지됩니다.');
      }catch(err){notify(explainError(err),true);}finally{submit.disabled=false;}
    };
    for(const cell of entries){
      cell.oninput=()=>{
        invalidate();
        const manual=cell.querySelector('input:checked').value==='manual',field=cell.querySelector('.semester-amount');
        field.disabled=field.hidden=!manual;
        if(manual&&document.activeElement!==field)field.focus();
      };
    }
    const collect=()=>{
      if(dirty()){$('rate-editor').open=true;throw Error('변경한 기준액을 저장하거나 취소하세요.');}
      return entries.flatMap(cell=>{
        if(cell.closest('tr').hidden)return [];
        const key=cell.querySelector('input:checked').value;
        if(!key)return [];
        const manual=key==='manual';
        return [{researcher_id:Number(cell.dataset.rid),kind:cell.dataset.kind,preset:manual?null:key,
          amount_krw:manual?cell.querySelector('.semester-amount').valueAsNumber:config.rates[key]}];
      });
    };
    $('semester-preview').onclick=async()=>{try{
      const entries=collect();if(!entries.length)throw Error('BK 또는 기관계정 지급 대상자를 선택해 주세요.');
      if(entries.some(x=>!Number.isSafeInteger(x.amount_krw)||x.amount_krw<0))throw Error('월 금액을 원 단위 정수로 입력해 주세요.');
      const payload={semester:S.semester,entries};
      const revision=edit;
      const preview=await api('/api/semester-allocations/preview',payload);
      if(revision!==edit||!form.isConnected)return;
      S.semesterPreview={...preview,serialized:JSON.stringify(payload)};
      $('semester-preview-result').innerHTML=`<div class="${preview.conflicts.length?'banner warning':'callout'}">
        <b>${preview.conflicts.length?'적용 불가 · 충돌 확인':'검증 완료'}</b><p>${esc(preview.months[0]+' ~ '+preview.months.at(-1))} · ${entries.length}개 대상/재원 · ${preview.months.length}개월</p>
        ${preview.entries.map(x=>`<p>${esc(x.name)} · ${esc(x.source_name)} · ${labels[x.preset]||'직접 입력'} · 월 <b>${money(x.amount_krw)}</b></p>`).join('')}
        ${preview.conflicts.map(v=>`<p>${esc(v)}</p>`).join('')}
        ${preview.overwrites?.length?`<details open><summary>기존 개별 편성 변경 (${preview.overwrites.length}건)</summary>${preview.overwrites.map(v=>`<p>${esc(v)}</p>`).join('')}</details>`:'<p>기존 개별 편성의 다른 연구원·재원은 유지됩니다.</p>'}</div>`;
      $('semester-apply').disabled=!preview.can_apply;
    }catch(e){notify(explainError(e),true);$('semester-apply').disabled=true;}};
    $('semester-apply').onclick=async()=>{try{
      const payload={semester:S.semester,entries:collect()};
      if(!S.semesterPreview||S.semesterPreview.serialized!==JSON.stringify(payload))throw Error('입력값이 바뀌었습니다. 미리보기를 다시 진행하세요.');
      if(!confirm(`${selected.label}에 ${payload.entries.length}개 재원 금액을 일괄 적용하시겠습니까?`))return;
      const allowOverwrite=!S.semesterPreview.overwrites?.length||confirm(`${S.semesterPreview.overwrites.length}개의 기존 월별 지급편성을 덮어씁니다. 계속하시겠습니까?`);
      if(!allowOverwrite)return;
      const result=await api('/api/semester-allocations/apply',{...payload,expected_revisions:S.semesterPreview.revisions,confirm_overwrites:allowOverwrite});
      notify(`${result.changed_cells}개의 월별 편성을 저장했습니다.`);S.semesterPreview=null;await render();
    }catch(e){notify(explainError(e),true);}};
  }

  function auditEntries(items){
    return items.map(x=>`<article class="audit-reference"><div class="space-between"><b>#${x.id} · ${esc(logTitles[x.operation]||x.operation)}</b><span class="muted small">${esc(x.created_at)}</span></div>
      <div class="mini">처리자: ${esc(x.author||'시스템')}</div><p class="audit-human-text">${esc(x.description)}</p></article>`).join('')
      || '<div class="empty">기록된 변경 사항이 없습니다.</div>';
  }

  async function payrollAuditPanel(){
    const [items,requests,reviews,refunds]=await Promise.all([
      api('/api/payroll-audit?limit=120'),api('/api/change-requests'),
      api('/api/payroll-review-requests'),api('/api/refunds')]);
    const archived=[
      ...requests.map(x=>[x.created_at,`과제 변경 #${x.id} · ${x.project_name} · ${x.researcher_name} · ${x.month} · ${money(x.requested_krw)}`,x.reason]),
      ...reviews.map(x=>[x.created_at,`인건비 검토 #${x.id} · ${x.title} · ${x.month}`,x.reason]),
      ...refunds.map(x=>[x.updated_at,`환수·소급 정산 #${x.id} · ${x.researcher_name} · ${x.month} · 확인된 반납액 ${money(x.confirmed_refunded_krw)}`,x.reason]),
    ].sort((a,b)=>String(b[0]).localeCompare(String(a[0])));
    $('main').innerHTML=`<section class="panel"><h3>인건비 변경 로그</h3>${auditEntries(items)}</section>
      ${archived.length?`<details class="panel"><summary>이전 변경·환수 기록</summary>${archived.map(([date,title,reason])=>
        `<article class="audit-reference"><div class="space-between"><b>${esc(title)}</b><span class="muted small">${esc(date)}</span></div><p>${esc(reason)}</p></article>`).join('')}</details>`:''}`;
  }

  const logTitles={
    'plan.set':'과제 지급계획 변경','allocation.range':'기간별 인건비 편성','allocation.merge':'데이터 선택 병합','allocation.stipend':'스타이펜드 편성',
    'salary.adjustment':'결정인건비 특별 조정','salary.base_setting':'연구원 기본급 설정','salary.base_setting.delete':'연구원 기본급 설정 삭제','rate_policy.applied':'기본급 체계 변경',
    'refund.action':'환수 처리','refund.record':'환수 등록','refund.status':'환수 상태 변경','track.applied':'학위 트랙 변경',
    'opening.2026.final':'2026년 이월 차액 확정','payment.confirm':'지급 확인',
    'registration.import':'행정 등록현황 가져오기',
    'project.roster.import':'과제·참여인력 편성 반영','researcher.internship.import':'인턴 및 입학 예정 등록',
    'semester.rates':'BK·기관계정 기준액 변경',
    'semester.apply':'학기별 BK·기관계정 일괄 편성',
    'repayment.create':'환수 지시 등록','repayment.applied':'환수 행정 신청완료',
    'repayment.completed':'환수 실제 진행완료','repayment.cancelled':'환수 지시 취소'
  };
  // One researcher, one table: all monthly salary and project/source plans share
  // exactly the same column model, so numeric values never drift under headings.
  function personalAllocationMatrix(d){
    const months=d.months||[];
    const columnsById=new Map();
    const addColumn=(id,title,detail,kind='OTHER')=>{
      if(!columnsById.has(id))columnsById.set(id,{id,title:String(title||'미지정 과제'),detail:String(detail||''),kind});
    };
    for(const p of d.related_projects||[])addColumn(`P:${p.id}`,p.name,p.sponsor,p.kind);
    for(const m of months){
      for(const p of m.plans||[]){
        if(p.project_id!=null)addColumn(`P:${p.project_id}`,p.project_name||p.name,p.sponsor,p.kind);
        else addColumn(`S:${p.source_id}`,p.name,kindLabel(p.kind),p.kind);
      }
      for(const p of m.irim||[]){
        if(p.project_id!=null)addColumn(`P:${p.project_id}`,p.project_name||p.name,p.sponsor,p.kind);
      }
    }
    const order={NATIONAL:0,COMPANY:1,OTHER:2,INSTITUTION:3,BK:4,STIPEND:5};
    const columns=[...columnsById.values()].sort((a,b)=>
      (order[a.kind]??5)-(order[b.kind]??5)||a.detail.localeCompare(b.detail,'ko')||a.title.localeCompare(b.title,'ko')||a.id.localeCompare(b.id));
    const rows=months.map(m=>{
      const amounts=new Map();
      for(const p of m.plans||[]){
        const key=p.project_id!=null?`P:${p.project_id}`:`S:${p.source_id}`;
        amounts.set(key,(amounts.get(key)||0)+Number(p.amount_krw));
      }
      const salary=m.salary_krw==null?null:Number(m.salary_krw);
      const planned=Number(m.plan_total_krw||0);
      return {month:m.month,salary,planned,difference:salary==null?null:planned-salary,amounts};
    });
    return {columns,rows};
  }
  function accessHTML(a){
    if(window.payrollWeb)return `<section class="panel"><h3>접속 · 백업</h3><p class="explain">데이터는 로그인한 구글 드라이브의 [FEM LAB PAYROLL] 폴더에 저장됩니다. 그날 처음 저장하기 전에 payroll_backup_날짜.zip으로 백업합니다.</p></section>`;
    const editable=a.can_manage&&a.is_server_pc;
    return `<section class="panel"><h3>사용자 · 접속</h3>
      <div class="callout">각자 자기 이름과 인증번호로 들어오고, 변경 로그에도 그 이름이 남습니다. 등록한 사용자는 모든 인건비를 보고 수정할 수 있습니다.</div>
      ${grid(['이름','구분','관리'],a.users,u=>`<tr><td><b>${esc(u.name)}</b></td><td>${u.id===a.professor_id?'교수님 (사용자·접속 관리)':'추가 사용자'}</td>
        <td>${a.can_manage&&u.id!==a.professor_id?`<button type="button" class="danger" data-remove-user="${u.id}">접속 막기</button>`:'—'}</td></tr>`)}
      ${a.can_manage?`<form id="access-user" class="stack" autocomplete="off"><h4>사용자 추가 · 인증번호 재설정</h4><div class="formgrid three-responsive">
        <label>이름<input name="name" maxlength="50" required/></label>
        <label>인증번호 (숫자 6~12자리)<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6,12}" maxlength="12" autocomplete="new-password" required/></label>
        <label>인증번호 확인<input name="pin_confirm" type="password" inputmode="numeric" pattern="[0-9]{6,12}" maxlength="12" autocomplete="new-password" required/></label></div>
        <div class="actionbar"><button class="primary" type="submit">사용자 저장</button></div></form>`:''}
      <div class="divider"></div><h4>서버 PC 설정</h4>
      ${editable?`<form id="access-server" class="stack"><div class="formgrid two">
        <label>다른 PC에서 접속할 Tailscale 주소<input name="remote_host" value="${esc(a.remote_host||'')}" placeholder="예: lab-pc.tailnet이름.ts.net (비우면 원격 접속 차단)"/></label>
        <label>자동 백업 폴더<input name="backup_dir" value="${esc(a.backup_dir)}"/></label></div>
        <div class="actionbar"><button class="primary" type="submit">서버 설정 저장</button></div></form>`:
        `<p class="explain">접속 주소: ${esc(a.remote_host||'등록 안 됨')} · 백업 폴더: ${esc(a.backup_dir)}<br/>교수님이 서버 PC에서만 바꿀 수 있습니다.</p>`}
      ${a.backup_error?`<div class="banner errorbox">자동 백업 실패: ${esc(a.backup_error)}</div>`:`<p class="explain">하루 한 번 자동 백업하고 최근 30개를 보관합니다. 마지막 자동 백업: ${esc(a.last_backup||'아직 없음')}</p>`}</section>`;
  }
  function mergePanel(){
    return `<section class="panel merge-panel" id="merge-panel">
      <div class="list-header"><h3>데이터 비교 · 선택 병합</h3><button type="button" id="merge-export">현재 데이터 비교용 ZIP 내보내기</button></div>
      <p class="explain">현재 열린 교수님 데이터를 기준으로 비교합니다. 다른 PC에서 내보낸 비교용 ZIP, 백업 ZIP 또는 payroll.sqlite3를 선택하세요. 비교만으로 저장되지는 않습니다.</p>
      <div class="merge-tools">${window.payrollWeb?.defaultFile?'<button type="button" class="primary" id="sync-default">기본 데이터와 비교</button>':''}<input type="file" id="merge-file" accept=".zip,.sqlite3" aria-label="비교할 백업 파일">
      <button type="button" id="merge-preview" class="primary">차이 비교</button></div>
      <div id="merge-message" role="status" aria-live="polite"></div>
      <div id="merge-results"></div>
      <details><summary>비교 범위와 주의 사항</summary>
      <p>지급 편성, 이월금, 별도 조정, 환수, 연구원·과제 정보, 참여 기간, 개인 기본급과 트랙을 비교합니다. 결정인건비는 반영된 설정에 따라 다시 계산됩니다.</p>
      <p>교수님 쪽에만 있는 기록은 삭제하지 않습니다. 신규 연구원·과제는 기본정보를 먼저 등록하고 다시 비교하세요. 참여 기간과 별도 조정은 행에 표시된 묶음 단위로 교체합니다.</p>
      <p>계정·인증번호, 공통 급여 정책, 첨부파일, iRIMS 지급 증빙, 마감 기준본은 가져오지 않습니다. 신뢰하는 백업 파일만 사용하세요.</p></details>
    </section>`;
  }
  function bindMerge(){
    const input=$('merge-file'),preview=$('merge-preview'),output=$('merge-results'),msg=$('merge-message');
    if(!input)return;
    $('merge-export').onclick=()=>{if(confirm('연구원 이름과 인건비가 포함된 비교용 파일입니다. 교수님께만 안전하게 전달하세요. 로그인 정보와 첨부파일은 제외됩니다. 내보낼까요?'))openFile('/api/merge/export');};
    const status=(text,error=false)=>{msg.textContent=text;msg.classList.toggle('merge-error',error);};
    const busy=v=>{input.disabled=preview.disabled=v;output.inert=v;};
    input.onchange=()=>{output.replaceChildren();status('');if(input.files.length)compare();};
    async function compare(done=''){
      const file=input.files[0];
      if(!file)return status('비교할 파일을 선택하세요.',true);
      if(file.size>64*1024*1024)return status('64MB 이하의 백업 또는 DB 파일을 선택하세요.',true);
      busy(true);output.replaceChildren();status(done+' 비교 중…');
      try{
        const {rows,token}=await upload('/api/merge/preview',file);
        if(!rows.length){status(done+' 비교 범위에서 차이가 없습니다.');return;}
        const selected=new Set();
        status(done+` 차이 ${rows.length}건 · 선택 가능 ${rows.filter(x=>!x.blocked).length}건`);
        output.innerHTML=`<div class="merge-tools">
          <select id="merge-kind" aria-label="항목 종류"><option value="">전체 항목</option>${[...new Set(rows.map(x=>x.group))].map(g=>`<option>${esc(g)}</option>`).join('')}</select>
          <input type="search" id="merge-search" aria-label="차이 검색" placeholder="이름, 월, 과제명 검색">
          <label><input type="checkbox" id="merge-available"> 선택 가능만</label>
          <button id="merge-clear">선택 해제</button></div>
          <div class="table-wrap"><table><thead><tr><th><input type="checkbox" id="merge-all" aria-label="화면에 표시된 항목 전체 선택"></th>
          <th>구분</th><th>연구원 · 과제</th><th>기간</th><th>항목</th><th>교수님 데이터 · 현재</th><th>비교 파일 · 반영값</th></tr></thead>
          <tbody id="merge-list"></tbody></table></div>
          <div class="merge-tools"><strong id="merge-count"></strong><button class="primary" id="merge-save" disabled>백업 후 선택 항목 반영</button></div>
          <p class="muted small">체크한 행만 오른쪽 값으로 바뀝니다. 검색으로 가려진 선택도 포함됩니다. 백업이 실패하면 병합이 중단됩니다.</p>`;
        const list=$('merge-list'),all=$('merge-all'),save=$('merge-save');
        let shown=[];
        function refresh(){
          const available=shown.filter(x=>!x.blocked),n=available.filter(x=>selected.has(x.id)).length;
          all.checked=n>0&&n===available.length;all.indeterminate=n>0&&n<available.length;all.disabled=!available.length;
          $('merge-count').textContent=`표시 ${shown.length}건 · 선택 ${selected.size}건`+(selected.size>n?` (검색 밖 ${selected.size-n}건)`:'');
          save.disabled=!selected.size||!!window.payrollWeb?.preview;
          if(window.payrollWeb?.preview)save.textContent='미리보기 · 비교만 가능';
        }
        function draw(){
          const kind=$('merge-kind').value,query=$('merge-search').value.trim().toLowerCase();
          shown=rows.filter(x=>(!kind||x.group===kind)&&(!$('merge-available').checked||!x.blocked)&&
            [x.person,x.month,x.label,x.old,x.new].join(' ').toLowerCase().includes(query));
          list.innerHTML=shown.map(x=>`<tr class="${x.blocked?'merge-blocked':''}">
            <td><input type="checkbox" data-merge-id="${x.id}" aria-label="${esc(x.person+' '+x.month+' '+x.label)}" ${x.blocked?'disabled':''} ${selected.has(x.id)?'checked':''}></td>
            <td>${esc(x.group)}</td><td>${esc(x.person)}</td><td>${esc(x.month)}</td>
            <td>${esc(x.label)}${x.blocked?`<small>${esc(x.blocked)}</small>`:''}</td>
            <td>${esc(x.old)}</td><td>${esc(x.new)}</td></tr>`).join('')||'<tr><td colspan="7">조건에 맞는 차이가 없습니다.</td></tr>';
          refresh();
        }
        list.onchange=e=>{const id=+e.target.dataset.mergeId;if(e.target.checked)selected.add(id);else selected.delete(id);refresh();};
        all.onchange=()=>{for(const x of shown)if(!x.blocked)all.checked?selected.add(x.id):selected.delete(x.id);draw();};
        $('merge-clear').onclick=()=>{selected.clear();draw();};
        $('merge-search').oninput=$('merge-kind').onchange=$('merge-available').onchange=draw;
        draw();
        save.onclick=async()=>{
          if(!selected.size||input.files[0]!==file)return;
          const summary=[...new Set(rows.map(x=>x.group))].map(g=>[g,rows.filter(x=>x.group===g&&selected.has(x.id)).length]).filter(x=>x[1]).map(([g,n])=>g+' '+n+'건').join(', ');
          if(!confirm(`교수님 데이터를 먼저 백업하고 선택한 ${selected.size}건을 변경할까요?\n${summary}\n\n비교 파일: ${file.name}\n필터 밖에 선택한 항목도 포함됩니다.`))return;
          busy(true);status('백업 및 병합 중…');
          try{
            const result=await upload('/api/merge/apply',file,{token,selected:JSON.stringify([...selected])});
            notify(`${result.count}건 반영 완료`);
            if(input.isConnected)await compare(`${result.count}건 반영 완료 · 백업 ${result.backup}\n`);
          }catch(e){status(explainError(e),true);}
          finally{busy(false);}
        };
      }catch(e){status(done+explainError(e),true);}
      finally{busy(false);}
    }
    preview.onclick=()=>compare();
    if($('sync-default'))$('sync-default').onclick=async()=>{
      try{
        const incoming=await window.payrollWeb.defaultFile();
        if(!input.isConnected)return;
        const files=new DataTransfer();files.items.add(incoming);input.files=files.files;
        await compare('기본 데이터와 비교했습니다. ');
      }catch(e){status(explainError(e),true);}
    };
  }


  async function settings(){
    const isAdmin=S.user.role==='APPROVER';
    const effectiveMonth=isoMonth; // automatic current month, or 2027-01 before program start
    const [ps,rates,policies,access]=await Promise.all([
      api('/api/projects'),api(`/api/rates?month=${encodeURIComponent(effectiveMonth)}`),api('/api/rate-policies'),
      api('/api/access')
    ]);
    const approved=policies.filter(x=>x.status==='APPROVED');
    const latest=approved[approved.length-1];
    const proposal=null;
    const trks=['MASTER','LINKED_MASTER','DOCTOR','DOCTOR_NRF'];
    const depts=['EE','IE'];
    const addMonth=m=>{const [y,mm]=m.split('-').map(Number);return mm===12?`${y+1}-01`:`${y}-${String(mm+1).padStart(2,'0')}`;};
    const nowD=new Date(), nowM=`${nowD.getFullYear()}-${String(nowD.getMonth()+1).padStart(2,'0')}`;
    const earliest=addMonth(nowM);
    const suggested=latest?.end_month?addMonth(latest.end_month):latest?.start_month&&latest.start_month>earliest?addMonth(latest.start_month):earliest;
    const defaultFrom=suggested>earliest?suggested:earliest;
    const baseForForm=latest?.base_krw||rates.base_krw;
    const internForForm=latest?.intern_krw??rates.intern_krw??500000;
    const rateGroups=[
      {department:'ALL',rows:[{track:'INTERN',base:rates.intern_krw}]},
      ...depts.map(d=>({department:d,rows:trks.map(t=>({track:t,base:rates.base_krw[d]?.[t]}))}))
    ];
    const rateForm=depts.map(d=>`<div><h4>${esc(deptLabel(d))}</h4><div class="formgrid">${trks.map(t=>
       `<label>${esc(trackLabel(t))} (원)<input name="${d}_${t}" type="number" min="1" max="9999999999" step="1" required value="${esc(baseForForm[d]?.[t]??0)}"/></label>`).join('')}</div></div>`).join('<div class="divider"></div>');
    const history=grid(['적용 시작월','종료월','상태','전자전기공학과 (석사 / 연계 / 박사 / 박사 연구장려금)','지능형에너지산업융합학과 (석사 / 연계 / 박사 / 박사 연구장려금)','인턴 (학과 무관)','사유','관리'],policies,
      r=>`<tr><td><b>${esc(r.start_month)}</b></td><td>${esc(r.end_month||'계속 적용')}</td><td>${r.status==='APPROVED'?kw('blue','적용 기록'):kw('neutral','과거 요청')}</td>
      <td>${trks.map(t=>money(r.base_krw.EE[t])).join(' / ')}</td><td>${trks.map(t=>money(r.base_krw.IE[t])).join(' / ')}</td>
      <td class="right">${money(r.intern_krw)}</td>
      <td style="max-width:260px;white-space:normal">${esc(r.reason)}${r.decision_note?`<div class="mini">검토: ${esc(r.decision_note)}</div>`:''}</td>
      <td>—</td></tr>`);
    $('main').innerHTML=
    `${access.can_manage?mergePanel():''}<section class="panel"><div class="settings-toolbar"><h3>기본급 체계 현황</h3><div class="settings-toolbar-actions">
      ${isAdmin?`<button type="button" class="primary" id="rate-new-toggle" aria-expanded="${S.rateFormOpen}" aria-controls="salary-policy-panel">${S.rateFormOpen?'− 등록창 닫기':'+ 새 기본급 체계 등록'}</button>`:''}</div></div>
      <div class="callout">${rates.rate_policy_id?`자동 기준월 <b>${esc(effectiveMonth)}</b> · 적용 체계: <b>${esc(rates.effective_rate_reference)} ~ ${esc(rates.rate_end_month||'종료월 미정')}</b> (체계 #${rates.rate_policy_id})`:
      `<b>${esc(effectiveMonth)} 기준 등록된 기본급 체계가 없습니다.</b> 새 체계를 등록하기 전까지 해당 월의 결정인건비 계산은 불가능합니다.`}</div>
      <div class="base-rate-table"><div class="table-wrap">
        <table><colgroup><col class="base-rate-dept-col"/><col class="base-rate-track-col"/><col class="base-rate-amount-col"/></colgroup>
          <thead><tr><th scope="col">소속</th><th scope="col">트랙</th><th scope="col" class="base-rate-amount-heading">기본급</th></tr></thead>
          ${rateGroups.map(g=>`<tbody class="base-rate-group">
            ${g.rows.map((r,i)=>`<tr>
              ${i===0?`<th scope="rowgroup" rowspan="${g.rows.length}" class="base-rate-department">${g.department==='ALL'?'—':esc(deptLabel(g.department))}</th>`:''}
              <td class="base-rate-track">${esc(trackLabel(r.track))}</td>
              <td class="base-rate-amount">${money(r.base)}</td>
            </tr>`).join('')}
          </tbody>`).join('')}
        </table>
      </div></div></section>
    ${isAdmin&&S.rateFormOpen?`<section id="salary-policy-panel" class="editor-drawer rate-policy-drawer"><div class="drawer-heading"><h4>새 기본급 체계 등록 (미래 기간만)</h4><button type="button" class="ghost" id="rate-new-close">✕ 닫기</button></div>
      <div class="callout">기존 체계를 수정하거나 과거부터 다시 계산하지 않습니다. <b>${esc(earliest)} 이후</b> 시작월만 등록 가능합니다. 이전 체계는 새 체계 등록 시 그 직전 월에 종료됩니다. 종료월을 설정하면 그다음 월은 별도의 체계를 등록해야 합니다.</div>
      <form id="salary-policy-propose" class="stack"><div class="formgrid two">
        <label>적용 시작월<input type="month" name="start_month" min="${esc(earliest)}" value="${esc(defaultFrom)}" required/></label>
        <label>적용 종료월 (선택)<input type="month" name="end_month" min="${esc(defaultFrom)}" placeholder="미정이면 공란"/></label></div>
        ${rateForm}<label>입학 전 지원 월 금액 (2027년 2월까지만 적용, 원)<input name="intern_krw" type="number" min="1" step="1" required value="${internForForm}"/></label><label>변경 사유<input name="reason" maxlength="500" required placeholder="예: 2027학년도 연구실 기본급 조정"/></label>
        <button class="primary" type="submit" ${proposal?'disabled title="승인 대기 요청을 먼저 처리하세요"':''}>새 기본급 체계 적용</button></form></section>`:''}
    <section class="panel"><h3>기본급 체계 적용 이력</h3>
      <div class="callout">한 체계에 소속 2개 × 구분 4개 기본급이 모두 저장됩니다. 새 기본급 체계 적용 후에도 과거 기본급과 기존 기준본은 삭제되지 않습니다.</div>
      ${history}</section>
    ${accessHTML(access)}
    `;
    bindMerge();
    if(!window.payrollWeb){bindForm('access-user',async d=>{await api('/api/access/users',d);return `${d.name}님의 인증번호를 저장했습니다.`;});
    bindForm('access-server',async d=>{const r=await api('/api/access/server',d);if(r.backup_error)throw new Error(`설정은 저장했지만 백업하지 못했습니다. ${r.backup_error}`);return '서버 설정을 저장했습니다.';});}
    document.querySelectorAll('[data-remove-user]').forEach(b=>b.onclick=async()=>{
      if(!confirm('이 사용자의 접속을 막을까요? 지금까지의 변경 기록은 그대로 남습니다.'))return;
      try{await api(`/api/access/users/${b.dataset.removeUser}`,undefined,'DELETE');notify('접속을 막았습니다.');await render();}catch(err){notify(explainError(err),true);}
    });
    $('rate-new-toggle')?.addEventListener('click',()=>{S.rateFormOpen=!S.rateFormOpen;render();});
    $('rate-new-close')?.addEventListener('click',()=>{S.rateFormOpen=false;render();});
    bindForm('salary-policy-propose',async d=>{
      const base_krw={};for(const dept of depts){base_krw[dept]={};for(const tr of trks)base_krw[dept][tr]=Number(d[`${dept}_${tr}`]);}
      const text=`${d.start_month} ~ ${d.end_month||'종료월 미정'} 기본급 체계를 등록하시겠습니까?\n과거 월에는 소급 적용되지 않습니다.`;
      if(!confirm(text))throw new Error('요청을 취소했습니다.');
      await api('/api/rate-policies',{start_month:d.start_month,end_month:d.end_month||null,reason:d.reason,intern_krw:Number(d.intern_krw),base_krw});
      S.rateFormOpen=false;
    });

  }
  function lockError(msg){const el=$('lock-error');el.textContent=msg;el.classList.remove('hidden');}
  async function enter(response){
    S.csrf=response.headers.get('X-CSRF-Token')||'';
    const me=await api('/api/me');S.user=me;S.csrf=me.csrf;S.tab='dashboard';await render();
  }
  async function authPost(url,body){
    const r=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify(body)});
    if(!r.ok){const e=await r.json().catch(()=>({detail:r.statusText}));throw new Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail));}
    return r;
  }
  $('pin-setup-form').onsubmit=async e=>{e.preventDefault();const form=e.currentTarget,b=form.querySelector('[type=submit]');b.disabled=true;
    try{const d=formData(form);
      if(!/^\d{4,12}$/.test(d.pin||''))throw new Error('인증번호는 숫자 4~12자리로 정해 주세요.');
      if(d.pin!==d.pin_confirm)throw new Error('확인용 인증번호가 일치하지 않습니다.');
      await enter(await authPost('/api/auth/setup',d));form.reset();
      notify('인증번호를 설정했습니다. 다음부터는 이 인증번호로 바로 들어옵니다.');
    }catch(err){lockError(explainError(err));}finally{b.disabled=false;}};
  $('pin-unlock-form').onsubmit=async e=>{e.preventDefault();const form=e.currentTarget,b=form.querySelector('[type=submit]');b.disabled=true;
    try{const d=formData(form);await enter(await authPost('/api/auth/unlock',{pin:d.pin,user_id:Number(d.user_id)||null}));if(d.user_id)localStorage.setItem('labpay_user',d.user_id);form.reset();}
    catch(err){lockError(explainError(err));form.querySelector('input').select();}finally{b.disabled=false;}};
  $('about-app').onclick=()=>{const d=$('about-dialog');if(d&&d.showModal)d.showModal();};
  $('about-close').onclick=()=>{$('about-dialog').close();};
  $('change-pin').onclick=()=>{$('pin-dialog').showModal();};
  $('pin-close').onclick=()=>{$('pin-dialog').close();};
  $('change-pin-form').onsubmit=async e=>{e.preventDefault();
    const form=e.currentTarget,d=formData(form),submit=form.querySelector('[type=submit]');
    if(d.new_pin!==d.new_pin_confirm){notify('새 인증번호 확인이 일치하지 않습니다.',true);return;}
    if(submit)submit.disabled=true;
    try{await api('/api/auth/change-pin',d);$('pin-dialog').close();form.reset();notify('인증번호를 변경했습니다.');}
    catch(err){notify(explainError(err),true);}finally{if(submit)submit.disabled=false;}};
  $('lock-now').onclick=async()=>{try{await fetch('/api/auth/lock',{method:'POST',credentials:'same-origin'});}catch{}S.user=null;S.csrf='';S.rev=undefined;$('main').innerHTML='';showLock(true);};
  (async()=>{
    try{
      const st=await (await fetch('/api/auth/status',{credentials:'same-origin'})).json();
      if(st.unlocked){const me=await api('/api/me');S.user=me;S.csrf=me.csrf;await render();}
      else showLock(st.pin_set);
    }catch{showLock(true);lockError('프로그램 서버에 연결할 수 없습니다. 프로그램을 다시 실행해 주세요.');}
  })();
})();
