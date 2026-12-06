(() => {
  'use strict';
  const C=CalibratorCore, D=CALIBRATOR_DATA, $=id=>document.getElementById(id);
  let project=C.blank(), shape=C.names()[0], showAll=false, editingIds=[], trialRun=null, homeRun=null, poseRun=null, heartbeatAt=0, uiBusy=false, needsDownload=false;
  let verificationActive=false;
  let mode='calibration',focusAxis=null,telemetryError='';const slots={};
  const ctrl=new CalibratorMotion.Controller(()=>renderStatus());
  const text=(id,value)=>{$(id).textContent=value;};
  const node=(tag,value,cls)=>{const n=document.createElement(tag);if(value!==undefined)n.textContent=value;if(cls)n.className=cls;return n;};
  const connected=()=>!!ctrl.bus?.opened&&!ctrl.bus.broken;
  function focus(id){focusAxis=id;ctrl.telemetryId=id;telemetryError='';renderTelemetry();}
  function renderTelemetry() {
    const s=ctrl.states.get(focusAxis),title=$('telemetry-title'),values=$('telemetry-values');
    title.textContent=focusAxis===null?'舵机状态':`ID${focusAxis} 状态`;
    if(!s){values.textContent='连接后点击舵机行查看状态。';return;}
    const value=v=>v===undefined?'未提供':v;
    const age=s.stamp===undefined?'':` · ${((performance.now()-s.stamp)/1000).toFixed(1)}秒前`;
    const connection=connected()?'':' · 已断开（最后读数）';
    const endpoint=C.shape(project,shape)?.positions.find(p=>p.id===focusAxis)?.position;
    const pid=s.pid?`P${value(s.pid.p)} D${value(s.pid.d)} I${value(s.pid.i)}`:'未提供',deadband=s.deadband?`${value(s.deadband.positive)}/${value(s.deadband.negative)}`:'未提供';
    values.textContent=`编码器 ${value(s.position)} · 设置端点 ${value(endpoint)} · 已下发 ${value(s.goal)} · 温度 ${s.temperature===undefined?'未提供':s.temperature+'℃'} · 负载 ${s.load===undefined?'未提供':s.load&1023} · 扭矩上限 ${value(s.torqueLimit)} · PID ${pid} · 死区（正/反）${deadband} · 扭矩${s.torque===1?'开启':s.torque===0?'关闭':'状态未知'} · ${s.status===undefined?'状态未知':s.status?'报警0x'+s.status.toString(16):'无报警'}${age}${connection}${telemetryError?' · 读取失败：'+telemetryError:''}`;
  }
  setInterval(()=>{
    renderTelemetry();if(!connected()||ctrl.busy||uiBusy||document.visibilityState!=='visible'||focusAxis===null)return;
    const id=focusAxis;
    ctrl.observe(id).then(s=>{if(s&&id===focusAxis)telemetryError='';renderTelemetry();}).catch(e=>{if(id===focusAxis)telemetryError=e.message;renderTelemetry();});
  },250);
  function limits() { return connected()?ctrl.states:new Map(project.limits.map(l=>[l.id,l])); }
  function inventory() {
    return [...limits().keys()].sort((a,b)=>a-b);
  }
  const downloadedReports=new WeakSet();
  function fail(e) {
    $('error').hidden=false;text('error',e.message||String(e));
    if(e.motionReport&&!downloadedReports.has(e.motionReport)) {
      downloadedReports.add(e.motionReport);
      const report=e.motionReport.mode==='programme'?{...e.motionReport,project:e.motionReport.programme?.name??'节目验证'}:{...e.motionReport,expression:shape,project:project.name};
      const stamp=report.createdAt.replace(/[^0-9]/g,'').slice(0,14);
      download(`运动诊断_${report.mode==='home'?'回中':report.mode==='programme'?'节目':report.id===undefined?'联动':'ID'+report.id}_${stamp}.json`,report,{markSaved:false});
      $('error').append(document.createTextNode('；诊断文件已请求下载，请保留。'));
    }
    renderStatus();
  }
  async function task(fn) {
    if(uiBusy)return;uiBusy=true;$('error').hidden=true;renderStatus();
    try { await fn(); } catch(e) { fail(e); }
    finally { uiBusy=false;renderStatus(); }
  }
  function changed() { needsDownload=true;renderNav();renderStatus(); }
  function renderNav() {
    const nav=$('shapes'),library=C.isLibrary(project),query=library?'':$('shape-search').value.trim().toLowerCase();nav.replaceChildren();
    for(const s of C.entries(project)) {
      const id=C.key(s);
      if(query&&!`${D.translations[id]||''} ${id}`.toLowerCase().includes(query))continue;
      const b=node('button',undefined,id===shape?'active':'');b.type='button';b.dataset.shape=id;
      const label=node('span');label.append(node('strong',library?s.name:D.translations[id]||id));if(!library)label.append(node('small',id));
      b.append(label,node('b',`${s.posSize}${C.saved(project).includes(id)?' ✓':''}`));
      b.onclick=()=>task(async()=>{await ctrl.stop();shape=id;showAll=false;editingIds=[];renderAll();});nav.append(b);
    }
    if(!nav.children.length)nav.append(node('p','未找到匹配表情','search-empty'));
  }
  function renderRows() {
    const table=$('axes');table.replaceChildren();const s=C.shape(project,shape), bounds=limits();
    const missing=s.positions.filter(p=>!bounds.has(p.id)),unavailable=$('unavailable-bindings');unavailable.replaceChildren();unavailable.hidden=!missing.length;
    if(missing.length) {
      unavailable.append(node('span','这些历史关联尚未读到对应舵机，不能执行运动；取消勾选可移除：'));
      for(const p of missing) {
        const label=node('label'),check=node('input');check.type='checkbox';check.checked=true;check.dataset.unavailable=p.id;check.setAttribute('aria-label',`保留未读取的ID${p.id}关联`);
        check.onchange=()=>task(async()=>{await ctrl.stop();C.setEntry(project,shape,p.id,false,p.position);changed();renderRows();});
        label.append(check,document.createTextNode(`ID ${p.id}（${p.position}）`));unavailable.append(label);
      }
    }
    const ids=C.visibleIds(project,shape,inventory(),showAll,editingIds);
    if(!ids.includes(focusAxis))focusAxis=ids[0]??null;
    ctrl.telemetryId=focusAxis;
    $('show-all').checked=showAll||s.posSize===0;$('show-all').disabled=s.posSize===0;
    for(const id of ids) {
      const entry=s.positions.find(p=>p.id===id), l=bounds.get(id), valid=l&&!l.error;
      const tr=node('tr');tr.dataset.id=id;
      tr.onpointerdown=()=>focus(id);
      const cell=node('td'), check=node('input');check.type='checkbox';check.checked=!!entry;check.setAttribute('aria-label',`选择ID${id}`);
      check.onchange=()=>task(async()=>{
        const selected=check.checked;focus(id);await ctrl.stop();
        const value=entry?.position??(valid?Math.max(l.min,Math.min(l.max,l.position??2047)):2047);
        if(s.posSize===0&&selected)showAll=true;
        if(!editingIds.includes(id))editingIds.push(id);C.setEntry(project,shape,id,selected,value);changed();renderRows();
      });cell.append(check);tr.append(cell);
      const name=node('td');name.append(node('strong',`ID ${id}`));tr.append(name);
      const range=node('td',valid?`${l.min} — ${l.max}`:l?.error?'读取异常':'未读取','bounds');tr.append(range);
      const startCell=node('td',`${C.NEUTRAL}（固定）`,'neutral');startCell.dataset.start=id;tr.append(startCell);
      const value=node('td'), number=node('input'), slider=node('input');number.type='number';slider.type='range';number.step=slider.step='1';
      number.dataset.position=id;slider.dataset.slider=id;number.setAttribute('aria-label',`ID${id}端点`);slider.setAttribute('aria-label',`ID${id}端点滑杆`);
      number.min=slider.min=valid?l.min:0;number.max=slider.max=valid?l.max:4095;number.value=entry?.position??2047;slider.value=number.value;
      number.disabled=slider.disabled=!entry||!valid;number.classList.toggle('invalid',!!entry&&!!valid&&(entry.position<l.min||entry.position>l.max));
      function update(n) {
        focus(id);
        if(!valid)throw new Error('请先读取物理限位');C.integer(n,l.min,l.max,`ID${id}端点`);
        C.setEntry(project,shape,id,true,n);number.value=slider.value=n;number.classList.remove('invalid');changed();
      }
      number.onchange=()=>{try{if(number.value==='')throw new Error('端点不能为空');update(Number(number.value));}catch(e){fail(e);number.value=C.shape(project,shape).positions.find(p=>p.id===id).position;slider.value=number.value;}};
      slider.oninput=()=>{try{update(Number(slider.value));}catch(e){fail(e);}};
      value.append(number,slider);tr.append(value);
      const trial=node('td'),buttons=node('div',undefined,'motion-buttons'),move=node('button','运动','move'),button=node('button','开始摆动','trial');
      move.dataset.move=id;button.dataset.trial=id;
      move.disabled=button.disabled=!entry||!valid||!connected();
      const begin=(e,kind)=>{
        focus(id);
        if(trialRun?.id===id&&trialRun.kind===kind){stopTrial();return;}
        if(ctrl.busy||uiBusy||trialRun)return;$('error').hidden=true;
        const key={id,shape,project,kind,active:true};trialRun=key;heartbeatAt=performance.now();
        const beat=()=>{if(trialRun===key&&key.active){heartbeatAt=performance.now();requestAnimationFrame(beat);}};beat();
        const held=()=>trialRun===key&&key.active&&project===key.project&&shape===key.shape&&document.visibilityState==='visible'&&performance.now()-heartbeatAt<350;
        ctrl.preview(id,()=>C.shape(project,key.shape).positions.find(p=>p.id===id)?.position,held,{trusted:e.isTrusted,continuous:kind==='cycle'}).catch(fail).finally(()=>{if(trialRun===key)trialRun=null;renderStatus();});
        renderStatus();
      };
      move.onclick=e=>begin(e,'once');button.onclick=e=>begin(e,'cycle');buttons.append(move,button);
      trial.append(buttons,node('small',valid&&l.position!==undefined?`当前 ${l.position}`:'','feedback'));tr.append(trial);table.append(tr);
    }
    text('empty',!inventory().length?'请连接串口，读取舵机ID和物理限位。':s.posSize===0?'当前表情无参与舵机，请从全部ID中勾选。':`当前表情绑定 ${s.posSize} 个舵机ID。`);
  }
  function renderStatus() {
    if(!project)return;
    renderTelemetry();
    const library=C.isLibrary(project);
    text('warning',ctrl.warningText);$('warning').hidden=!ctrl.warningText;
    text('status',ctrl.message);$('status').hidden=!$('error').hidden&&!!ctrl.message&&($('error').textContent===ctrl.message||$('error').textContent.startsWith(ctrl.message+'；'));
    text('progress',library?`${project.expressions.length}个综合表情 · 100%姿态`:`已保存 ${project.savedShapes.length}/52`);
    text('connect',connected()?'断开串口':'连接串口');$('connect').disabled=uiBusy||ctrl.busy;
    $('stop').disabled=!connected()||ctrl.phase==='stopping';
    $('home').disabled=!connected()||!ctrl.ready||uiBusy||ctrl.phase==='stopping';
    const blocked=uiBusy||ctrl.busy;
    for(const kind of ['move','cycle']) {
      const button=$(`pose-${kind}`),active=poseRun?.kind===kind,stopping=ctrl.phase==='stopping';
      button.textContent=active?(stopping?'停止中…':kind==='move'?'停止联动':'停止摆动'):kind==='move'?'联动运动':'联动摆动';
      button.disabled=active?stopping:blocked||!library||!connected()||!ctrl.ready||!C.shape(project,shape).positions.length;
    }
    for(const id of ['new','export','save-shape','name','show-all','expression-name','add-expression','mode-calibration','mode-library','mode-verification'])$(id).disabled=blocked||(id==='show-all'&&C.shape(project,shape).posSize===0);
    if(verificationActive)for(const m of ['calibration','library','verification'])$(`mode-${m}`).disabled=uiBusy;
    for(const input of $('unavailable-bindings').querySelectorAll('input'))input.disabled=blocked;
    $('save-draft').disabled=uiBusy;
    $('import').disabled=blocked;
    text('saved-state',C.saved(project).includes(shape)?'已保存到本次工作':'待保存');
    for(const row of $('axes').children) {
      const id=Number(row.dataset.id),l=limits().get(id),entry=C.shape(project,shape).positions.find(p=>p.id===id), valid=l&&!l.error;
      row.querySelector('.bounds').textContent=valid?`${l.min} — ${l.max}`:l?.error?'读取异常':'未读取';
      row.querySelector('input[type=checkbox]').disabled=blocked;
      for(const input of row.querySelectorAll('input[type=number],input[type=range]')){input.disabled=blocked||!entry||!valid;if(valid){input.min=l.min;input.max=l.max;}if(input.type==='number')input.classList.toggle('invalid',!!entry&&!!valid&&(entry.position<l.min||entry.position>l.max));}
      const button=row.querySelector('.trial'),move=row.querySelector('.move'),active=trialRun?.id===id,start=C.NEUTRAL,badStart=valid&&(start<l.min||start>l.max),badEnd=entry&&valid&&(entry.position<l.min||entry.position>l.max);
      const activeCycle=active&&trialRun.kind==='cycle',activeMove=active&&trialRun.kind==='once',stopping=ctrl.phase==='stopping',unavailable=blocked||!entry||!valid||!connected()||!ctrl.ready||badEnd;
      button.textContent=activeCycle?(stopping?'停止中…':'停止摆动'):'开始摆动';button.disabled=(activeCycle&&stopping)||(!activeCycle&&(unavailable||badStart));
      move.textContent=activeMove?(stopping?'停止中…':'停止'):'运动';move.disabled=(activeMove&&stopping)||(!activeMove&&unavailable);
      const feedback=row.querySelector('.feedback');if(l?.position!==undefined)feedback.textContent=`当前 ${l.position}`;
    }
  }
  function renderAll() {
    const library=C.isLibrary(project),s=C.shape(project,shape);
    $('name').value=project.name;$('name').placeholder=library?'例如：小翌表情库12.3':'例如：标准头小翌12.3';
    text('shape-name',library?s.name:D.translations[shape]||shape);text('shape-code',library?'手动设置 · 强度100%':shape);
    $('shape-name').hidden=library;$('expression-name').hidden=!library;$('expression-name').value=library?s.name:'';
    $('add-expression').hidden=!library;$('show-all-label').hidden=library;$('export').hidden=library;
    $('pose-move').hidden=$('pose-cycle').hidden=!library;
    $('shape-search').hidden=library;
    text('save-draft',library?'保存表情库':'保存草稿');text('aside-label',library?'综合表情库':'52个基础表情');
    text('position-heading','表情位置（100%）／试摆终点');
    text('footnote',`单轴固定速度${CalibratorMotion.POLICY.speed}计数/秒；往返稳定后停留1秒再折返。${library?'联动最高300计数/秒，全部参与轴均稳定才算完成。':''}稳定：连续5次相邻读数差<10计数。位置偏差>30计数仅提示，不停止。点击停止保持当前位置。`);
    for(const m of ['calibration','library']){$(`mode-${m}`).classList.toggle('active',!verificationActive&&m===mode);$(`mode-${m}`).setAttribute('aria-pressed',String(!verificationActive&&m===mode));}
    renderNav();renderRows();renderStatus();
  }
  function stopTrial() { globalThis.CalibratorVerification?.cancelPending?.(); if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;if(poseRun)poseRun.active=false;if(ctrl.operation||ctrl.busy)ctrl.stop().catch(fail); }
  function cacheLimits() {
    if(connected())project.limits=[...ctrl.states.values()].filter(s=>!s.error).map(s=>({id:s.id,min:s.min,max:s.max}));
  }
  function filename() { return project.name.replace(/\.json$/i,'').replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').replace(/[. ]+$/,'').slice(0,80)||'标定'; }
  function download(name,value,{markSaved=true}={}) {
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json;charset=utf-8'}));
    const a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);if(markSaved)needsDownload=false;
  }
  function stash() { slots[mode]={project,shape,showAll,editingIds,needsDownload}; }
  function mayReplace(dirty=needsDownload) { return !dirty||window.confirm('有尚未下载的修改。仍要新建或打开其他文件吗？'); }
  async function activate(nextMode) {
    await globalThis.CalibratorVerification?.leave();verificationActive=false;$('verification-page').hidden=true;$('editor-toolbar').hidden=false;$('editor-main').hidden=false;$('mode-verification').classList.remove('active');$('mode-verification').setAttribute('aria-pressed','false');
    await ctrl.stop();stash();mode=nextMode;
    const state=slots[mode]||{project:mode==='library'?C.blankLibrary():C.blank(),shape:mode==='library'?'pose_1':C.names()[0],showAll:false,editingIds:[],needsDownload:false};
    ({project,shape,showAll,editingIds,needsDownload}=state);cacheLimits();renderAll();
  }
  async function replace(next) {
    next=C.validate(next);const target=C.isLibrary(next)?'library':'calibration';
    await ctrl.stop();if(target!==mode)stash();mode=target;project=next;shape=C.key(C.entries(project)[0]);showAll=false;editingIds=[];needsDownload=false;$('shape-search').value='';cacheLimits();renderAll();
  }
  $('shape-search').oninput=$('shape-search').onsearch=renderNav;
  for(const m of ['calibration','library'])$(`mode-${m}`).onclick=()=>task(()=>activate(m));
  $('mode-verification').onclick=()=>task(async()=>{await ctrl.stop();verificationActive=true;$('editor-toolbar').hidden=true;$('editor-main').hidden=true;$('verification-page').hidden=false;for(const m of ['calibration','library']){$(`mode-${m}`).classList.remove('active');$(`mode-${m}`).setAttribute('aria-pressed','false');}$('mode-verification').classList.add('active');$('mode-verification').setAttribute('aria-pressed','true');CalibratorVerification.enter();});
  $('new').onclick=()=>task(async()=>{if(mayReplace())await replace(C.isLibrary(project)?C.blankLibrary():C.blank());});
  $('import').onchange=()=>task(async()=>{
    try { const file=$('import').files[0];if(!file)return;if(!/\.json$/i.test(file.name))throw new Error('只支持标定JSON、草稿或表情库JSON');
      if(file.size>4*1024*1024)throw new Error('文件不能超过4MiB');const next=C.importData(await file.text(),file.name),target=C.isLibrary(next)?'library':'calibration';
      if(mayReplace(target===mode?needsDownload:(slots[target]?.needsDownload??false)))await replace(next);
    } finally {$('import').value='';}
  });
  $('name').onchange=()=>{const name=$('name').value.trim();if(!name||name.length>100){fail(new Error('文件名应为1—100字'));$('name').value=project.name;return;}project.name=name;changed();};
  $('expression-name').onchange=()=>{try{C.rename(project,shape,$('expression-name').value);changed();renderAll();}catch(e){fail(e);$('expression-name').value=C.shape(project,shape).name;}};
  $('add-expression').onclick=()=>task(async()=>{await ctrl.stop();let name='新表情',i=2;while(project.expressions.some(s=>s.name===name))name=`新表情${i++}`;shape=C.addExpression(project,name);editingIds=[];showAll=false;changed();renderAll();$('expression-name').focus();$('expression-name').select();});
  $('show-all').onchange=()=>{showAll=$('show-all').checked;editingIds=[];renderRows();renderStatus();};
  $('save-shape').onclick=()=>task(()=>{C.saveShape(project,shape,limits());needsDownload=true;editingIds=[];showAll=false;renderAll();text('saved-state',C.isLibrary(project)?'已保存到本次工作；退出前请保存表情库':'已保存到本次工作；退出前请保存草稿');});
  $('save-draft').onclick=()=>task(()=>{cacheLimits();if(C.isLibrary(project))download(`${filename()}.json`,C.libraryFile(project));else download(`${filename()}.草稿.json`,C.validate(project));});
  $('export').onclick=()=>task(()=>{download(`${filename()}.json`,C.runtime(project,limits()));});
  for(const kind of ['move','cycle'])$(`pose-${kind}`).onclick=e=>{
    if(poseRun?.kind===kind){stopTrial();return;}
    if(uiBusy||ctrl.busy||poseRun||!C.isLibrary(project))return;
    $('error').hidden=true;
    const key={kind,project,shape,active:true};poseRun=key;let lastBeat=performance.now();
    const held=()=>poseRun===key&&key.active&&project===key.project&&shape===key.shape&&document.visibilityState==='visible'&&performance.now()-lastBeat<350;
    const beat=()=>{if(poseRun===key&&key.active){lastBeat=performance.now();requestAnimationFrame(beat);}};beat();
    ctrl.pose(C.shape(project,shape).positions,held,{trusted:e.isTrusted,continuous:kind==='cycle'}).catch(fail).finally(()=>{key.active=false;if(poseRun===key)poseRun=null;renderStatus();});
    renderStatus();
  };
  $('connect').onclick=e=>task(async()=>{
    if(connected()){await ctrl.disconnect();renderAll();return;}
    if(!e.isTrusted)throw new Error('请直接点击连接串口');
    if(!isSecureContext||!navigator.serial)throw new Error('请用桌面版Edge或Chrome浏览器打开本页');
    // The operator chooses the USB adapter; no device is selected automatically.
    const port=await navigator.serial.requestPort();await ctrl.connect(port);cacheLimits();renderAll();
  });
  $('home').onclick=e=>task(async()=>{
    const key={active:true};homeRun=key;let lastBeat=performance.now();
    const held=()=>homeRun===key&&key.active&&document.visibilityState==='visible'&&performance.now()-lastBeat<350;
    const beat=()=>{if(homeRun===key&&key.active){lastBeat=performance.now();requestAnimationFrame(beat);}};beat();
    try{
      if(trialRun)trialRun.active=false;await ctrl.stop();
      if(!held()){ctrl.note('回中已取消。');return;}
      if(!ctrl.ready)throw new Error(ctrl.motionFault||'请先连接并读完物理限位');
      await ctrl.home(held,{trusted:e.isTrusted});
    }finally{key.active=false;if(homeRun===key)homeRun=null;}
  });
  $('stop').onclick=stopTrial;
  window.addEventListener('blur',stopTrial);
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible')stopTrial();});
  window.addEventListener('pagehide',()=>{if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;if(poseRun)poseRun.active=false;ctrl.cancelled=true;});
  window.addEventListener('beforeunload',e=>{if(needsDownload||Object.entries(slots).some(([m,s])=>m!==mode&&s.needsDownload)){e.preventDefault();e.returnValue='';}});
  globalThis.CalibratorApp={get project(){return project;},get shape(){return shape;},ctrl,limits,reportFailure:fail};
  renderAll();
})();
