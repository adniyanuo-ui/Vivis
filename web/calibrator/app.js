(() => {
  'use strict';
  const C=CalibratorCore, D=CALIBRATOR_DATA, $=id=>document.getElementById(id);
  let project=C.blank(), shape=C.names()[0], showAll=false, trialRun=null, homeRun=null, poseRun=null, heartbeatAt=0, uiBusy=false, needsDownload=false;
  let verificationActive=false,endpointGesture=null,suppressSliderInput=false;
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
    const endpoint=focusAxis===null?undefined:C.endpoint(project,shape,focusAxis);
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
      const report=e.motionReport.mode==='animation'?{...e.motionReport,project:e.motionReport.animation?.filename??'真机动画'}:e.motionReport.mode==='programme'?{...e.motionReport,project:e.motionReport.programme?.name??'节目验证'}:{...e.motionReport,expression:shape,project:project.name};
      const stamp=report.createdAt.replace(/[^0-9]/g,'').slice(0,14);
      download(`运动诊断_${report.mode==='animation'?'真机动画':report.mode==='home'?'回中':report.mode==='programme'?'节目':report.id===undefined?'联动':'ID'+report.id}_${stamp}.json`,report,{markSaved:false});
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
  function startEndpoint(e,id,target) {
    if(!(e.isTrusted||ctrl.bus?.simulated)||!connected())return;
    if(trialRun?.id===id&&trialRun.kind==='endpoint'&&trialRun.active&&ctrl.phase!=='stopping') {
      trialRun.target=target;return;
    }
    if(ctrl.busy||uiBusy||trialRun)return;
    $('error').hidden=true;
    const key={id,shape,project,kind:'endpoint',target,active:true};trialRun=key;let lastBeat=performance.now();
    const beat=()=>{if(trialRun===key&&key.active){lastBeat=performance.now();requestAnimationFrame(beat);}};beat();
    const held=()=>trialRun===key&&key.active&&project===key.project&&shape===key.shape&&document.visibilityState==='visible'&&performance.now()-lastBeat<350;
    const released=()=>!endpointGesture||endpointGesture.id!==id||endpointGesture.project!==project||endpointGesture.shape!==shape;
    ctrl.preview(id,()=>key.target,held,{trusted:e.isTrusted,liveTarget:true,released}).catch(fail).finally(()=>{key.active=false;if(trialRun===key)trialRun=null;renderStatus();});
  }
  function renderNav() {
    const nav=$('shapes'),library=C.isLibrary(project),query=library?'':$('shape-search').value.trim().toLowerCase();nav.replaceChildren();
    const append=(s,multiple=false)=>{
      const id=C.key(s);
      if(query&&!`${D.translations[id]||''} ${id}`.toLowerCase().includes(query))return;
      const b=node('button',undefined,[id===shape?'active':'',multiple?'child-expression':''].join(' '));b.type='button';b.dataset.shape=id;
      const label=node('span');label.append(node('strong',library?s.name:D.translations[id]||id));if(!library)label.append(node('small',id));else{b.title=s.description||'请填写表情描述';if(multiple)label.append(node('small',s.description?s.description.slice(0,55):'待填写描述'));}
      b.append(label,node('b',`${s.posSize}${C.saved(project).includes(id)&&(!library||s.description.trim())?' ✓':''}`));
      b.onclick=()=>task(async()=>{await ctrl.stop();shape=id;showAll=false;renderAll();});nav.append(b);
    };
    if(library)for(const f of project.families){const list=C.children(project,f.id);if(list.length>1)nav.append(node('div',`${f.name}（${list.length}）`,'family-heading'));for(const s of list)append(s,list.length>1);}
    else for(const s of C.entries(project))append(s);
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
    const ids=C.visibleIds(project,shape,inventory(),showAll);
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
        const value=entry?.position??C.NEUTRAL;
        if(s.posSize===0&&selected)showAll=true;
        C.setEntry(project,shape,id,selected,value);changed();renderRows();
      });cell.append(check);tr.append(cell);
      const name=node('td');name.append(node('strong',`ID ${id}`));tr.append(name);
      const range=node('td',valid?`${l.min} — ${l.max}`:l?.error?'读取异常':'未读取','bounds');tr.append(range);
      const startCell=node('td',`${C.NEUTRAL}（固定）`,'neutral');startCell.dataset.start=id;tr.append(startCell);
      const value=node('td'), number=node('input'), slider=node('input');number.type='number';slider.type='range';number.step=slider.step='1';
      number.dataset.position=id;slider.dataset.slider=id;number.setAttribute('aria-label',`ID${id}端点`);slider.setAttribute('aria-label',`ID${id}端点滑杆`);
      number.min=!entry?C.NEUTRAL:valid?l.min:0;number.max=!entry?C.NEUTRAL:valid?l.max:4095;
      slider.min=valid?l.min:0;slider.max=valid?l.max:4095;
      number.value=C.endpoint(project,shape,id);slider.value=valid?(l.position??Math.max(l.min,Math.min(l.max,C.NEUTRAL))):C.NEUTRAL;
      number.disabled=!entry||!valid;slider.disabled=number.disabled||!connected();number.classList.toggle('invalid',!!entry&&!!valid&&(entry.position<l.min||entry.position>l.max));
      number.title='输入表情端点，按回车运动';slider.title='从当前编码器位置开始，拖到哪里就前往哪里';
      function update(n) {
        focus(id);
        const current=limits().get(id);
        if(!current||current.error)throw new Error('请先读取物理限位');C.integer(n,current.min,current.max,`ID${id}端点`);
        C.setEntry(project,shape,id,true,n);number.value=n;number.classList.remove('invalid');
      }
      const numberValue=()=>{if(number.value==='')throw new Error('端点不能为空');return Number(number.value);};
      number.onchange=()=>{try{update(numberValue());changed();}catch(e){fail(e);number.value=C.endpoint(project,shape,id);}};
      number.onkeydown=e=>{if(e.key!=='Enter'||e.repeat||e.isComposing)return;e.preventDefault();try{const n=numberValue();update(n);startEndpoint(e,id,n);changed();}catch(err){fail(err);}};
      slider.onpointerdown=e=>{if(!slider.disabled&&(e.isTrusted||ctrl.bus?.simulated)){suppressSliderInput=false;endpointGesture={id,pointerId:e.pointerId,project,shape};}};
      slider.onkeydown=e=>{if(!e.repeat&&(e.isTrusted||ctrl.bus?.simulated)&&['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown'].includes(e.key))suppressSliderInput=false;};
      slider.oninput=e=>{if(suppressSliderInput)return;try{const n=Number(slider.value);update(n);startEndpoint(e,id,n);changed();}catch(err){fail(err);}};
      value.append(number,slider);tr.append(value);
      const trial=node('td'),buttons=node('div',undefined,'motion-buttons'),button=node('button','开始摆动','trial');
      button.dataset.trial=id;button.disabled=!entry||!valid||!connected();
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
      button.onclick=e=>begin(e,'cycle');buttons.append(button);
      trial.append(buttons,node('small',valid&&l.position!==undefined?`当前 ${l.position}`:'','feedback'));tr.append(trial);table.append(tr);
    }
    text('empty',!inventory().length?'请连接串口，读取舵机ID和物理限位。':s.posSize===0?'当前表情无参与舵机，端点均为2047；可从全部ID中勾选。':`当前表情绑定 ${s.posSize} 个舵机ID。`);
  }
  function renderStatus() {
    if(!project)return;
    renderTelemetry();
    const library=C.isLibrary(project);
    text('warning',ctrl.warningText);$('warning').hidden=!ctrl.warningText;
    text('status',ctrl.message);$('status').hidden=!$('error').hidden&&!!ctrl.message&&($('error').textContent===ctrl.message||$('error').textContent.startsWith(ctrl.message+'；'));
    text('progress',library?`${project.families.length}个家族 · ${project.expressions.length}个子表情`:`已保存 ${project.savedShapes.length}/52`);
    text('connect',connected()?'断开串口':'连接串口');$('connect').disabled=uiBusy||ctrl.busy;
    $('stop').disabled=!connected()||ctrl.phase==='stopping';
    $('home').disabled=!connected()||!ctrl.ready||uiBusy||ctrl.phase==='stopping';
    const blocked=uiBusy||ctrl.busy;
    for(const kind of ['move','cycle']) {
      const button=$(`pose-${kind}`),active=poseRun?.kind===kind,stopping=ctrl.phase==='stopping';
      button.textContent=active?(stopping?'停止中…':kind==='move'?'停止联动':'停止摆动'):kind==='move'?'联动运动':'联动摆动';
      button.disabled=active?stopping:blocked||!library||!connected()||!ctrl.ready||!C.shape(project,shape).positions.length;
    }
    for(const id of ['new','export','save-shape','name','show-all','expression-name','add-expression','family-name','expression-description','add-child','copy-child','copy-family','delete-child','mode-calibration','mode-library','mode-verification','mode-animation'])$(id).disabled=blocked||(id==='show-all'&&C.shape(project,shape).posSize===0);
    if(verificationActive)for(const m of ['calibration','library','verification'])$(`mode-${m}`).disabled=uiBusy;
    for(const input of $('unavailable-bindings').querySelectorAll('input'))input.disabled=blocked;
    $('save-draft').disabled=uiBusy;
    $('import').disabled=blocked;
    text('saved-state',library&&!C.shape(project,shape).description.trim()?'请填写描述后保存当前表情':C.saved(project).includes(shape)?'已保存到页面；退出前请下载草稿或表情库':'待保存');
    for(const row of $('axes').children) {
      const id=Number(row.dataset.id),l=limits().get(id),entry=C.shape(project,shape).positions.find(p=>p.id===id), valid=l&&!l.error;
      row.querySelector('.bounds').textContent=valid?`${l.min} — ${l.max}`:l?.error?'读取异常':'未读取';
      row.querySelector('input[type=checkbox]').disabled=blocked;
      const active=trialRun?.id===id,editing=active&&trialRun.kind==='endpoint'&&trialRun.active&&ctrl.phase!=='stopping';
      const number=row.querySelector('input[type=number]'),slider=row.querySelector('input[type=range]');
      number.disabled=(blocked&&!editing)||!entry||!valid;
      if(!entry){number.min=number.max=C.NEUTRAL;number.value=C.NEUTRAL;}else if(valid){number.min=l.min;number.max=l.max;}
      number.classList.toggle('invalid',!!entry&&!!valid&&(entry.position<l.min||entry.position>l.max));
      slider.disabled=number.disabled||!connected()||!ctrl.ready;
      if(valid){slider.min=l.min;slider.max=l.max;if(editing)slider.value=trialRun.target;else if(l.position!==undefined&&!endpointGesture)slider.value=l.position;}
      const button=row.querySelector('.trial'),start=C.NEUTRAL,badStart=valid&&(start<l.min||start>l.max),badEnd=entry&&valid&&(entry.position<l.min||entry.position>l.max);
      const activeCycle=active&&trialRun.kind==='cycle',stopping=ctrl.phase==='stopping',unavailable=blocked||!entry||!valid||!connected()||!ctrl.ready||badEnd;
      button.textContent=activeCycle?(stopping?'停止中…':'停止摆动'):'开始摆动';button.disabled=(activeCycle&&stopping)||(!activeCycle&&(unavailable||badStart));
      const feedback=row.querySelector('.feedback');if(l?.position!==undefined)feedback.textContent=`当前 ${l.position}`;
    }
    globalThis.CalibratorAnimation?.renderStatus();
  }
  function renderAll() {
    const library=C.isLibrary(project),s=C.shape(project,shape);
    $('name').value=project.name;$('name').placeholder=library?'例如：小翌表情库12.3':'例如：标准头小翌12.3';
    text('shape-name',library?s.name:D.translations[shape]||shape);text('shape-code',library?'手动设置 · 强度100%':shape);
    $('shape-name').hidden=library;$('expression-name').hidden=!library;$('expression-name').value=library?s.name:'';
    $('library-details').hidden=!library;
    if(library){const f=C.family(project,shape),multiple=C.children(project,f.id).length>1;$('family-name-label').hidden=!multiple;$('family-name').value=f.name;$('expression-name').setAttribute('aria-label',multiple?'子表情名称':'表情名称');$('expression-description').value=s.description;$('copy-family').replaceChildren();for(const family of project.families){const option=node('option',family.name);option.value=family.id;option.selected=family.id===f.id;$('copy-family').append(option);}}
    $('add-expression').hidden=!library;$('show-all-label').hidden=false;$('export').hidden=false;
    $('pose-move').hidden=$('pose-cycle').hidden=!library;
    $('shape-search').hidden=library;
    text('save-draft','保存草稿');text('export',library?'保存表情库':'导出JSON');text('aside-label',library?'表情家族':'52个基础表情');text('add-expression','新增家族');
    text('position-heading','表情端点（回车运动）／实时拖动');
    text('footnote',`拖动滑杆或在端点框按回车，以${CalibratorMotion.POLICY.endpointSpeed}计数/秒前往目标；滑杆从编码器位置起步，松开后到最后目标保持。往返演示仍${CalibratorMotion.POLICY.speed}计数/秒，端点停留1秒。${library?'联动演示最高300计数/秒。':''}连续5次相邻读数差≤10计数视为稳定；偏差>30只提示。顶部停止可中止运动。`);
    for(const m of ['calibration','library']){const selected=!verificationActive&&!globalThis.CalibratorAnimation?.active&&m===mode;$(`mode-${m}`).classList.toggle('active',selected);$(`mode-${m}`).setAttribute('aria-pressed',String(selected));}
    renderNav();renderRows();renderStatus();
  }
  function stopTrial() { if(endpointGesture||trialRun?.kind==='endpoint')suppressSliderInput=true;endpointGesture=null;globalThis.CalibratorVerification?.cancelPending?.();globalThis.CalibratorAnimation?.cancelPending(); if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;if(poseRun)poseRun.active=false;if(ctrl.operation||ctrl.busy)ctrl.stop().catch(fail); }
  function cacheLimits() {
    if(connected())project.limits=[...ctrl.states.values()].filter(s=>!s.error).map(s=>({id:s.id,min:s.min,max:s.max}));
  }
  function filename() {
    const name=C.fileBaseName($('name').value);
    if(project.name!==name){project.name=name;changed();}
    $('name').value=name;return name;
  }
  function download(name,value,{markSaved=true}={}) {
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json;charset=utf-8'}));
    const a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);if(markSaved)needsDownload=false;
  }
  function stash() { slots[mode]={project,shape,showAll,needsDownload}; }
  function mayReplace(dirty=needsDownload) { return !dirty||window.confirm('有尚未下载的修改。仍要新建或打开其他文件吗？'); }
  async function activate(nextMode) {
    await globalThis.CalibratorAnimation?.leave();
    await globalThis.CalibratorVerification?.leave();verificationActive=false;$('verification-page').hidden=true;$('editor-toolbar').hidden=false;$('editor-main').hidden=false;$('mode-verification').classList.remove('active');$('mode-verification').setAttribute('aria-pressed','false');
    await ctrl.stop();stash();mode=nextMode;
    const state=slots[mode]||{project:mode==='library'?C.blankLibrary():C.blank(),shape:mode==='library'?'pose_1':C.names()[0],showAll:false,needsDownload:false};
    ({project,shape,showAll,needsDownload}=state);cacheLimits();renderAll();
  }
  async function replace(next) {
    next=C.validate(next);const target=C.isLibrary(next)?'library':'calibration';
    await ctrl.stop();if(target!==mode)stash();mode=target;project=next;shape=C.key(C.entries(project)[0]);showAll=false;needsDownload=false;$('shape-search').value='';cacheLimits();renderAll();
  }
  $('shape-search').oninput=$('shape-search').onsearch=renderNav;
  for(const m of ['calibration','library'])$(`mode-${m}`).onclick=()=>task(()=>activate(m));
  $('mode-verification').onclick=()=>task(async()=>{await globalThis.CalibratorAnimation?.leave();await ctrl.stop();verificationActive=true;$('editor-toolbar').hidden=true;$('editor-main').hidden=true;$('verification-page').hidden=false;for(const m of ['calibration','library']){$(`mode-${m}`).classList.remove('active');$(`mode-${m}`).setAttribute('aria-pressed','false');}$('mode-verification').classList.add('active');$('mode-verification').setAttribute('aria-pressed','true');CalibratorVerification.enter();});
  $('new').onclick=()=>task(async()=>{if(mayReplace())await replace(C.isLibrary(project)?C.blankLibrary():C.blank());});
  $('import').onchange=()=>task(async()=>{
    try { const file=$('import').files[0];if(!file)return;if(!/\.json$/i.test(file.name))throw new Error('只支持标定JSON、草稿或表情库JSON');
      if(file.size>4*1024*1024)throw new Error('文件不能超过4MiB');const next=C.importData(await file.text(),file.name),target=C.isLibrary(next)?'library':'calibration';
      if(mayReplace(target===mode?needsDownload:(slots[target]?.needsDownload??false)))await replace(next);
    } finally {$('import').value='';}
  });
  $('name').onchange=()=>{try{filename();}catch(e){fail(e);$('name').value=project.name;}};
  $('expression-name').onchange=()=>{try{C.rename(project,shape,$('expression-name').value);changed();renderAll();}catch(e){fail(e);$('expression-name').value=C.shape(project,shape).name;}};
  $('family-name').onchange=()=>{try{C.renameFamily(project,C.family(project,shape).id,$('family-name').value);changed();renderAll();}catch(e){fail(e);$('family-name').value=C.family(project,shape).name;}};
  $('expression-description').oninput=()=>{try{C.describe(project,shape,$('expression-description').value);changed();}catch(e){fail(e);}};
  $('add-expression').onclick=()=>task(async()=>{await ctrl.stop();let name='新表情',i=2;while(project.families.some(s=>s.name===name))name=`新表情${i++}`;shape=C.addExpression(project,name);showAll=false;changed();renderAll();$('expression-name').focus();$('expression-name').select();});
  $('add-child').onclick=()=>task(async()=>{await ctrl.stop();shape=C.addChild(project,C.family(project,shape).id);showAll=false;changed();renderAll();$('expression-name').focus();$('expression-name').select();});
  $('copy-child').onclick=()=>task(async()=>{const target=$('copy-family').value;await ctrl.stop();shape=C.copyChild(project,shape,target);showAll=false;changed();renderAll();$('expression-name').focus();$('expression-name').select();});
  $('delete-child').onclick=()=>task(async()=>{if(!confirm(`删除“${C.expressionLabel(project,C.shape(project,shape))}”？已下载的原文件不会改变。`))return;await ctrl.stop();shape=C.deleteChild(project,shape);showAll=false;changed();renderAll();});
  $('show-all').onchange=()=>{showAll=$('show-all').checked;renderRows();renderStatus();};
  $('save-shape').onclick=()=>task(()=>{C.saveShape(project,shape,limits());needsDownload=true;showAll=false;renderAll();text('saved-state','已保存到页面；退出前请下载草稿或表情库');});
  $('save-draft').onclick=()=>task(()=>{const name=filename();cacheLimits();const draft=C.isLibrary(project)?C.libraryFile(project,{draft:true}):C.projectFile(project);download(`${name}.草稿.json`,draft);});
  $('export').onclick=()=>task(()=>{const name=filename();cacheLimits();download(`${name}.json`,C.isLibrary(project)?C.libraryFile(project):C.runtime(project,limits()));});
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
  window.addEventListener('pointerup',e=>{if(endpointGesture?.pointerId===e.pointerId)endpointGesture=null;});
  window.addEventListener('pointercancel',e=>{if(endpointGesture?.pointerId===e.pointerId)stopTrial();});
  window.addEventListener('lostpointercapture',e=>{if(endpointGesture?.pointerId===e.pointerId)stopTrial();});
  window.addEventListener('mouseup',()=>{endpointGesture=null;});
  window.addEventListener('blur',stopTrial);
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible')stopTrial();});
  window.addEventListener('pagehide',()=>{endpointGesture=null;if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;if(poseRun)poseRun.active=false;ctrl.cancelled=true;});
  window.addEventListener('beforeunload',e=>{if(needsDownload||Object.entries(slots).some(([m,s])=>m!==mode&&s.needsDownload)){e.preventDefault();e.returnValue='';}});
  globalThis.CalibratorApp={get project(){return project;},get shape(){return shape;},ctrl,limits,reportFailure:fail};
  renderAll();
})();
