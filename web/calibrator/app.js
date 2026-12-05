(() => {
  'use strict';
  const C=CalibratorCore, D=CALIBRATOR_DATA, $=id=>document.getElementById(id);
  let project=C.blank(), shape=C.names()[0], showAll=false, editingIds=[], trialRun=null, homeRun=null, heartbeatAt=0, uiBusy=false, needsDownload=false;
  let mode='calibration';const slots={};
  const ctrl=new CalibratorMotion.Controller(()=>renderStatus());
  const text=(id,value)=>{$(id).textContent=value;};
  const node=(tag,value,cls)=>{const n=document.createElement(tag);if(value!==undefined)n.textContent=value;if(cls)n.className=cls;return n;};
  const connected=()=>!!ctrl.bus?.opened&&!ctrl.bus.broken;
  function limits() { return connected()?ctrl.states:new Map(project.limits.map(l=>[l.id,l])); }
  function inventory() {
    const ids=new Set([...limits().keys(),...C.entries(project).flatMap(s=>s.positions.map(p=>p.id))]);
    if (!connected()&&!project.limits.length) C.DEFAULT_IDS.forEach(id=>ids.add(id));
    return [...ids].sort((a,b)=>a-b);
  }
  function fail(e) { $('error').hidden=false;text('error',e.message||String(e)); }
  async function task(fn) {
    if(uiBusy)return;uiBusy=true;$('error').hidden=true;renderStatus();
    try { await fn(); } catch(e) { fail(e); }
    finally { uiBusy=false;renderStatus(); }
  }
  function changed() { needsDownload=true;renderNav();renderStatus(); }
  function renderNav() {
    const nav=$('shapes');nav.replaceChildren();
    for(const s of C.entries(project)) {
      const id=C.key(s),library=C.isLibrary(project);
      const b=node('button',undefined,id===shape?'active':'');b.type='button';b.dataset.shape=id;
      const label=node('span');label.append(node('strong',library?s.name:D.translations[id]||id));if(!library)label.append(node('small',id));
      b.append(label,node('b',`${s.posSize}${C.saved(project).includes(id)?' ✓':''}`));
      b.onclick=()=>task(async()=>{await ctrl.stop();shape=id;showAll=false;editingIds=[];renderAll();});nav.append(b);
    }
  }
  function renderRows() {
    const table=$('axes');table.replaceChildren();const s=C.shape(project,shape), bounds=limits();
    const ids=C.visibleIds(project,shape,inventory(),showAll,editingIds);
    $('show-all').checked=showAll||s.posSize===0;$('show-all').disabled=s.posSize===0;
    for(const id of ids) {
      const entry=s.positions.find(p=>p.id===id), l=bounds.get(id), valid=l&&!l.error;
      const tr=node('tr');tr.dataset.id=id;
      const cell=node('td'), check=node('input');check.type='checkbox';check.checked=!!entry;check.setAttribute('aria-label',`选择ID${id}`);
      check.onchange=()=>task(async()=>{
        const selected=check.checked;await ctrl.stop();
        const value=entry?.position??(valid?Math.max(l.min,Math.min(l.max,l.position??2047)):2047);
        if(s.posSize===0&&selected)showAll=true;
        if(!editingIds.includes(id))editingIds.push(id);C.setEntry(project,shape,id,selected,value);changed();renderRows();
      });cell.append(check);tr.append(cell);
      const name=node('td');name.append(node('strong',`ID ${id}`),node('small',D.roles.find(a=>a.id===id)?.name||'舵机'));tr.append(name);
      const range=node('td',valid?`${l.min} — ${l.max}`:l?.error?'读取异常':'未读取','bounds');tr.append(range);
      const startCell=node('td',`${C.NEUTRAL}（固定）`,'neutral');startCell.dataset.start=id;tr.append(startCell);
      const value=node('td'), number=node('input'), slider=node('input');number.type='number';slider.type='range';number.step=slider.step='1';
      number.dataset.position=id;slider.dataset.slider=id;number.setAttribute('aria-label',`ID${id}端点`);slider.setAttribute('aria-label',`ID${id}端点滑杆`);
      number.min=slider.min=valid?l.min:0;number.max=slider.max=valid?l.max:4095;number.value=entry?.position??2047;slider.value=number.value;
      number.disabled=slider.disabled=!entry||!valid;number.classList.toggle('invalid',!!entry&&!!valid&&(entry.position<l.min||entry.position>l.max));
      function update(n) {
        if(!valid)throw new Error('请先读取物理限位');C.integer(n,l.min,l.max,`ID${id}端点`);
        C.setEntry(project,shape,id,true,n);number.value=slider.value=n;number.classList.remove('invalid');changed();
      }
      number.onchange=()=>{try{if(number.value==='')throw new Error('端点不能为空');update(Number(number.value));}catch(e){fail(e);number.value=C.shape(project,shape).positions.find(p=>p.id===id).position;slider.value=number.value;}};
      slider.oninput=()=>{try{update(Number(slider.value));}catch(e){fail(e);}};
      value.append(number,slider);tr.append(value);
      const trial=node('td'),buttons=node('div',undefined,'motion-buttons'),move=node('button','运动','move'),button=node('button','开始摆动','trial');
      move.dataset.move=id;button.dataset.trial=id;
      move.disabled=button.disabled=!entry||!valid||!connected()||C.NECK.has(id);
      if(C.NECK.has(id))move.title=button.title='颈部仅记录端点，实际调试使用厂家工具';
      const begin=(e,kind)=>{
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
    text('empty',s.posSize===0?'当前表情无参与舵机，请从全部ID中勾选。':`当前表情参与 ${s.posSize} 个舵机。`);
  }
  function renderStatus() {
    if(!project)return;
    const library=C.isLibrary(project);
    text('status',ctrl.message);text('progress',library?`${project.expressions.length}个综合表情 · 100%姿态`:`已保存 ${project.savedShapes.length}/52`);
    text('connect',connected()?'断开串口':'连接串口');$('connect').disabled=uiBusy||ctrl.busy;
    $('stop').disabled=!connected()||ctrl.phase==='stopping';
    $('home').disabled=!connected()||!ctrl.ready||uiBusy||ctrl.phase==='stopping';
    const blocked=uiBusy||ctrl.busy;
    for(const id of ['new','export','save-shape','name','show-all','expression-name','add-expression','mode-calibration','mode-library'])$(id).disabled=blocked||(id==='show-all'&&C.shape(project,shape).posSize===0);
    $('save-draft').disabled=uiBusy;
    $('import').disabled=blocked;
    text('saved-state',C.saved(project).includes(shape)?'已保存到本次工作':'待保存');
    for(const row of $('axes').children) {
      const id=Number(row.dataset.id),l=limits().get(id),entry=C.shape(project,shape).positions.find(p=>p.id===id), valid=l&&!l.error;
      row.querySelector('input[type=checkbox]').disabled=blocked;
      for(const input of row.querySelectorAll('input[type=number],input[type=range]'))input.disabled=blocked||!entry||!valid;
      const button=row.querySelector('.trial'),move=row.querySelector('.move'),active=trialRun?.id===id,start=C.NEUTRAL,badStart=valid&&(start<l.min||start>l.max),badEnd=entry&&valid&&(entry.position<l.min||entry.position>l.max);
      const activeCycle=active&&trialRun.kind==='cycle',activeMove=active&&trialRun.kind==='once',stopping=ctrl.phase==='stopping',unavailable=blocked||!entry||!valid||!connected()||!ctrl.ready||C.NECK.has(id)||badEnd;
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
    text('save-draft',library?'保存表情库':'保存草稿');text('aside-label',library?'综合表情库':'52个基础表情');
    text('position-heading','表情位置（100%）／试摆终点');
    text('footnote',`固定速度${CalibratorMotion.POLICY.speed}计数/秒。“运动”到终点后结束；“开始摆动”在固定中位2047与终点之间往返。点击停止后等待停稳。`);
    for(const m of ['calibration','library']){$(`mode-${m}`).classList.toggle('active',m===mode);$(`mode-${m}`).setAttribute('aria-pressed',String(m===mode));}
    renderNav();renderRows();renderStatus();
  }
  function stopTrial() { if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;if(ctrl.operation||ctrl.busy)ctrl.stop().catch(fail); }
  function cacheLimits() {
    if(connected())project.limits=[...ctrl.states.values()].filter(s=>!s.error).map(s=>({id:s.id,min:s.min,max:s.max}));
  }
  function filename() { return project.name.replace(/\.json$/i,'').replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').replace(/[. ]+$/,'').slice(0,80)||'标定'; }
  function download(name,value) {
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json;charset=utf-8'}));
    const a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);needsDownload=false;
  }
  function stash() { slots[mode]={project,shape,showAll,editingIds,needsDownload}; }
  function mayReplace(dirty=needsDownload) { return !dirty||window.confirm('有尚未下载的修改。仍要新建或打开其他文件吗？'); }
  async function activate(nextMode) {
    await ctrl.stop();stash();mode=nextMode;
    const state=slots[mode]||{project:mode==='library'?C.blankLibrary():C.blank(),shape:mode==='library'?'pose_1':C.names()[0],showAll:false,editingIds:[],needsDownload:false};
    ({project,shape,showAll,editingIds,needsDownload}=state);cacheLimits();renderAll();
  }
  async function replace(next) {
    next=C.validate(next);const target=C.isLibrary(next)?'library':'calibration';
    await ctrl.stop();if(target!==mode)stash();mode=target;project=next;shape=C.key(C.entries(project)[0]);showAll=false;editingIds=[];needsDownload=false;cacheLimits();renderAll();
  }
  for(const m of ['calibration','library'])$(`mode-${m}`).onclick=()=>task(()=>activate(m));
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
  window.addEventListener('pagehide',()=>{if(trialRun)trialRun.active=false;if(homeRun)homeRun.active=false;ctrl.cancelled=true;});
  window.addEventListener('beforeunload',e=>{if(needsDownload||Object.entries(slots).some(([m,s])=>m!==mode&&s.needsDownload)){e.preventDefault();e.returnValue='';}});
  globalThis.CalibratorApp={get project(){return project;},get shape(){return shape;},ctrl,limits};
  renderAll();
})();
