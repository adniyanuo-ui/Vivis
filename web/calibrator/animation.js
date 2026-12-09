/* Small offline animation editor: libraries -> keyframes -> verified RAM playback. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id),C=CalibratorCore,M=CalibratorAnimationMath,ctrl=CalibratorApp.ctrl;
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
  for(const [id,values] of [['animation-speed',M.SPEEDS],['animation-acceleration',M.ACCELS]])for(const value of values){const option=node('option',value===0?'0（最大）':String(value));option.value=value;$(id).append(option);}
  let project=M.blank(),name='新动画',work=null,selected=null,dirty=false,active=false,entering=false,working=false,epoch=0,run=null;
  function note(text,error=false){$('animation-message').textContent=text;$('animation-message').classList.toggle('error-text',error);}
  function fail(e){note(e.message||String(e),true);if(e.motionReport)CalibratorApp.reportFailure(e);}
  function changed(){dirty=true;work=null;$('animation-progress').value=0;render();}
  function normalize(){project.timeline.forEach((k,i)=>{if(!i)k.transitionFrames=0;else if(!k.transitionFrames)k.transitionFrames=60;});}
  function move(from,to){if(ctrl.busy||working||entering||to<0||to>=project.timeline.length)return;const [k]=project.timeline.splice(from,1);project.timeline.splice(to,0,k);selected=k;normalize();changed();}
  function select(k) {
    if(ctrl.busy||working||entering)return;selected=k;
    for(const row of $('animation-keys').children){const yes=project.timeline[Number(row.dataset.key)]===selected;row.classList.toggle('selected',yes);row.setAttribute('aria-selected',String(yes));}
    for(const chip of $('animation-ruler').children)chip.setAttribute('aria-pressed',String(project.timeline[Number(chip.dataset.key)]===selected));
  }
  function download(draft) {
    if(!draft&&!work)throw Error('请先制作动画，再保存动画。');
    name=C.fileBaseName($('animation-name').value);$('animation-name').value=name;
    const value=M.validate(project);if(!draft)value.generated=C.clone(work);
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json;charset=utf-8'})),a=node('a');
    a.href=url;a.download=`${name}${draft?'.草稿':''}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);dirty=false;note(draft?'已请求下载草稿，可重新打开继续。':'已请求下载完整动画，可重新打开播放或修改。');renderStatus();
  }
  async function generate(event) {
    work=M.compile(project);$('animation-progress').value=0;renderStatus();
    if(!ctrl.bus?.opened||ctrl.bus.broken||!ctrl.ready){note('动画文件已制作，可保存。连接串口后请再次点击制作动画，完成真机准备。');return;}
    const key={active:true,prepared:false,epoch};run=key;let beat=performance.now();
    const pulse=()=>{if(run===key&&key.active){beat=performance.now();requestAnimationFrame(pulse);}};pulse();
    key.held=()=>run===key&&key.active&&active&&key.epoch===epoch&&document.visibilityState==='visible'&&performance.now()-beat<350;
    const ready=ctrl.prepareAnimation(work,project.settings,key.held,{trusted:event.isTrusted,filename:name,cancel:()=>{key.active=false;},progress:v=>{$('animation-progress').value=v;}}),operation=ctrl.operation;
    if(operation)operation.catch(e=>{key.failed=true;if(key.prepared)fail(e);}).finally(()=>{key.active=false;if(run===key)run=null;if(!key.failed)note(ctrl.lastMotionReport?.outcome==='complete'?'播放结束；再次播放请点击制作动画，完成起点准备。':'动画准备已取消；可修改或重新制作。');renderStatus();});
    try{await ready;if(run!==key||!key.held()){await ctrl.stop();return;}key.prepared=true;note('制作完成，机器头已就位。点击播放；修改编排请先停止。');}
    finally{if(!operation){key.active=false;if(run===key)run=null;}renderStatus();}
  }
  function renderStatus() {
    const busy=ctrl.busy||working||entering,armed=run?.prepared&&run.active&&ctrl.phase==='armed';
    for(const e of $('animation-page').querySelectorAll('button,input,select'))e.disabled=busy;
    for(const e of $('animation-keys').querySelectorAll('[data-first]'))e.disabled=true;
    const connected=ctrl.bus?.opened&&!ctrl.bus.broken&&ctrl.ready;
    $('animation-play').disabled=!armed||!work||!connected;
    $('animation-save').disabled=(busy&&!armed)||!work;$('animation-save').title=work?'保存已制作的动画':'请先制作动画';
    $('animation-draft').disabled=busy&&!armed;$('animation-name').disabled=busy&&!armed;
    $('animation-stop').disabled=!run||ctrl.phase==='stopping';
    if(active||entering)for(const mode of ['calibration','library','verification','animation'])$(`mode-${mode}`).disabled=busy;
    if(active)$('progress').textContent=`真机动画 · ${project.timeline.length}个关键帧`;
    for(const b of $('animation-materials').children)if(b.dataset.unavailable||b.dataset.conflict)b.disabled=true;
    if(work)$('animation-summary').textContent=`${project.timeline.length}个关键帧 · ${work.neutralAll?'全部已连接舵机':work.ids.length+'个舵机'} · ${work.duration.toFixed(2)}秒${work.closure?' · 含平滑循环回程':''}`;
    else $('animation-summary').textContent='尚未制作；修改素材、关键帧或参数后请重新制作。';
  }
  function timeCell(k,index,field) {
    const td=node('td'),row=node('div');row.className='animation-time';
    const seconds=node('input');seconds.type='number';seconds.min=field==='transitionFrames'&&index?'0.01':'0';seconds.max=60;seconds.step='0.01';seconds.value=Number((k[field]/M.FPS).toFixed(2));
    seconds.setAttribute('aria-label',`第${index+1}关键帧${field==='holdFrames'?'停留':'过渡'}时间（秒）`);seconds.dataset.key=index;seconds.dataset.field=field;
    if(!index&&field==='transitionFrames')seconds.dataset.first='';
    seconds.onchange=()=>{try{if(seconds.value==='')throw Error('时间不能为空');const n=Number(seconds.value);if(!Number.isFinite(n)||n<0||n>60)throw Error('时间需在0—60秒之间');const v=Math.round(n*M.FPS);if(field==='transitionFrames'&&index&&v<1)throw Error('过渡时间需大于0秒');k[field]=v;changed();}catch(e){fail(e);seconds.value=Number((k[field]/M.FPS).toFixed(2));}};
    row.append(seconds,node('small','秒'));td.append(row);return td;
  }
  function render() {
    if(!project.timeline.includes(selected))selected=null;
    $('animation-name').value=name;$('animation-speed').value=project.settings.speed;$('animation-acceleration').value=project.settings.acceleration;
    $('animation-loop').checked=project.settings.loop;$('animation-return').value=Number((project.settings.returnFrames/M.FPS).toFixed(2));$('animation-return-label').hidden=!project.settings.loop;
    const merged=M.merge(project.sources),conflicts=$('animation-conflicts');conflicts.textContent=merged.errors.join('\n');conflicts.hidden=!merged.errors.length;
    $('animation-sources').replaceChildren();
    project.sources.forEach((s,i)=>{const row=node('div'),text=node('span',s.filename),remove=node('button','移除');remove.onclick=()=>{project.sources.splice(i,1);changed();};row.append(text,remove);$('animation-sources').append(row);});
    $('animation-materials').replaceChildren();
    const add=(pose,label,reason='')=>{const b=node('button',label);b.dataset.pose=pose;b.title=reason;b.disabled=!!reason||!!merged.errors.length;
      b.onclick=()=>{if(project.timeline.length>=256){fail(Error('最多256个关键帧'));return;}const index=project.timeline.indexOf(selected),at=index<0?project.timeline.length:index+1,k={pose,transitionFrames:at?60:0,holdFrames:30,strength:100};project.timeline.splice(at,0,k);selected=k;changed();note('已加入时间线；点击一行，再从左侧添加，可插入该行后面。');};
      if(reason)b.dataset.unavailable='true';if(merged.errors.length)b.dataset.conflict='true';$('animation-materials').append(b);};
    add(M.NEUTRAL,'＋ 中位');for(const pose of merged.poses.values()){add(pose.token,`＋ ${pose.name}${pose.reason?'（'+pose.reason+'）':''}`,pose.reason);$('animation-materials').lastChild.title=pose.descriptions.filter(d=>d.description).map(d=>`${d.source}：${d.description}`).join('\n')||pose.reason;}
    $('animation-keys').replaceChildren();$('animation-ruler').replaceChildren();let cursor=0;
    project.timeline.forEach((k,i)=>{
      cursor+=k.transitionFrames;const tr=node('tr');tr.dataset.key=i;tr.draggable=true;tr.tabIndex=0;tr.classList.toggle('selected',selected===k);tr.setAttribute('aria-selected',String(selected===k));
      tr.onclick=e=>{if(!e.target.closest('button'))select(k);};tr.onkeydown=e=>{if(e.target===tr&&['Enter',' '].includes(e.key)){e.preventDefault();select(k);}};
      tr.ondragstart=e=>{if(ctrl.busy||working||entering)e.preventDefault();else e.dataTransfer.setData('text/x-vivis-keyframe',String(i));};tr.ondragover=e=>{if(!ctrl.busy&&!working&&!entering)e.preventDefault();};tr.ondrop=e=>{e.preventDefault();const v=e.dataTransfer.getData('text/x-vivis-keyframe');if(!v||ctrl.busy||working||entering)return;const n=Number(v);if(Number.isInteger(n)&&n>=0&&n<project.timeline.length)move(n,i);};
      tr.append(node('td',String(i+1)),node('td',M.poseLabel(merged,k.pose)),timeCell(k,i,'transitionFrames'),timeCell(k,i,'holdFrames'));
      const intensity=node('td'),input=node('input');input.type='number';input.min=0;input.max=100;input.step=1;input.value=k.strength;input.setAttribute('aria-label',`第${i+1}帧强度`);input.onchange=()=>{try{if(input.value==='')throw Error('强度不能为空');k.strength=C.integer(Number(input.value),0,100,'强度');changed();}catch(e){fail(e);input.value=k.strength;}};intensity.append(input);tr.append(intensity);
      const actions=node('td');for(const [label,fn] of [['上移',()=>move(i,i-1)],['下移',()=>move(i,i+1)],['删除',()=>{project.timeline.splice(i,1);if(selected===k)selected=project.timeline[Math.max(0,i-1)]??null;normalize();changed();}]]){const b=node('button',label);b.onclick=()=>{try{fn();}catch(e){fail(e);}};actions.append(b);}tr.append(actions);$('animation-keys').append(tr);
      const chip=node('button',`${i+1}. ${M.poseLabel(merged,k.pose)} · ${(cursor/60).toFixed(2)}秒`);chip.dataset.key=i;chip.setAttribute('aria-pressed',String(selected===k));chip.onclick=()=>{select(k);tr.scrollIntoView({block:'center',behavior:'smooth'});};$('animation-ruler').append(chip);cursor+=k.holdFrames;
    });
    renderStatus();
    for(const b of $('animation-materials').children)if(b.dataset.unavailable||b.dataset.conflict)b.disabled=true;
  }
  function cancelPending(){if(run)run.active=false;}
  async function leave(){epoch++;cancelPending();active=false;entering=false;working=false;$('animation-page').hidden=true;$('mode-animation').classList.remove('active');$('mode-animation').setAttribute('aria-pressed','false');await ctrl.stop();}
  $('mode-animation').onclick=async()=>{
    if(ctrl.busy||entering)return;entering=true;const token=++epoch;renderStatus();
    try{await CalibratorVerification.leave();await ctrl.stop();if(token!==epoch)return;active=true;$('editor-toolbar').hidden=true;$('editor-main').hidden=true;$('verification-page').hidden=true;$('animation-page').hidden=false;
      for(const mode of ['calibration','library','verification']){$(`mode-${mode}`).classList.remove('active');$(`mode-${mode}`).setAttribute('aria-pressed','false');}
      $('mode-animation').classList.add('active');$('mode-animation').setAttribute('aria-pressed','true');render();
    }catch(e){fail(e);}finally{entering=false;renderStatus();}
  };
  $('animation-name').onchange=()=>{try{name=C.fileBaseName($('animation-name').value);$('animation-name').value=name;dirty=true;}catch(e){fail(e);$('animation-name').value=name;}};
  $('animation-new').onclick=()=>{if(dirty&&!confirm('有尚未下载的动画修改，仍要新建吗？'))return;epoch++;project=M.blank();name='新动画';work=null;selected=null;dirty=false;render();note('0秒起点为中位；请添加综合表情库。');};
  $('animation-libraries').onchange=async()=>{
    const token=++epoch;working=true;renderStatus();
    try{const files=[...$('animation-libraries').files];if(files.length>16||files.reduce((n,f)=>n+f.size,0)>8*1024*1024)throw Error('一次最多16个表情库，合计不超过8MB');
      const next=C.clone(project.sources);for(const file of files){if(!/\.json$/i.test(file.name)||file.size>4*1024*1024)throw Error('请选择不超过4MB的表情库JSON');const source=M.source(file.name,await file.text());const index=next.findIndex(s=>s.filename===file.name);if(index<0)next.push(source);else next[index]=source;}
      if(token!==epoch)return;if(next.length>16)throw Error('最多导入16个表情库');const index=project.timeline.indexOf(selected);project=M.validate({...project,sources:next});selected=project.timeline[index]??null;changed();note('表情库已读取；同文件名的库已更新。存在冲突时请修改原库后重新导入。');
    }catch(e){if(token===epoch)fail(e);}finally{if(token===epoch){working=false;$('animation-libraries').value='';render();}}
  };
  $('animation-import').onchange=async()=>{
    const token=++epoch;working=true;renderStatus();
    try{const file=$('animation-import').files[0];if(!file)return;if(file.size>16*1024*1024)throw Error('动画文件不能超过16MB');const raw=C.parseJSON(await file.text(),16*1024*1024),next=M.validate(raw);let generated=null;
      if(raw.generated){generated=M.compile(next);if(raw.generated.targets!==generated.targets||raw.generated.frames!==generated.frames||JSON.stringify(raw.generated.ids)!==JSON.stringify(generated.ids))throw Error('动画轨迹与关键帧不一致，请检查文件');}
      if(token!==epoch)return;if(dirty&&!confirm('有尚未下载的动画修改，仍要打开其他动画吗？'))return;
      name=C.fileBaseName(file.name);project=next;work=generated;selected=null;dirty=false;render();note(generated?'动画文件已核验，可保存或继续编辑；播放前请点击制作动画完成真机准备。':'草稿已读取，请继续编排并制作。');
    }catch(e){if(token===epoch)fail(e);}finally{if(token===epoch){working=false;$('animation-import').value='';render();}}
  };
  for(const [id,key] of [['animation-speed','speed'],['animation-acceleration','acceleration'],['animation-return','returnFrames']])$(id).onchange=()=>{const previous=project.settings[key];try{let value=Number($(id).value);if(key==='returnFrames'){if($(id).value===''||!Number.isFinite(value)||value<=0||value>60)throw Error('回程时间需大于0秒，且不超过60秒');value=Math.round(value*M.FPS);if(value<1)throw Error('回程时间需大于0秒');}project.settings[key]=value;M.validate(project);changed();}catch(e){project.settings[key]=previous;fail(e);render();}};
  $('animation-loop').onchange=()=>{project.settings.loop=$('animation-loop').checked;changed();};
  $('animation-fit').onclick=()=>{try{const index=project.timeline.indexOf(selected);project=M.fit(project);selected=project.timeline[index]??null;changed();note('已延长过短过渡，请重新制作动画；原有较长过渡保持。');}catch(e){fail(e);}};
  $('animation-generate').onclick=e=>{generate(e).catch(fail);};
  $('animation-draft').onclick=()=>{try{download(true);}catch(e){fail(e);}};
  $('animation-save').onclick=()=>{try{download(false);}catch(e){fail(e);}};
  $('animation-play').onclick=e=>{
    const key=run;if(!key?.prepared||!work||ctrl.phase!=='armed')return;
    ctrl.animate(work,project.settings,key.held,{trusted:e.isTrusted}).catch(fail);renderStatus();
  };
  $('animation-stop').onclick=()=>{cancelPending();ctrl.stop().catch(fail);};
  window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
  globalThis.CalibratorAnimation={get active(){return active;},get project(){return project;},get work(){return work;},renderStatus,cancelPending,leave};
  render();
})();
