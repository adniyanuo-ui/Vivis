/* Local verification: embedded media, saved works, local camera inference. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id),M=CalibratorVerifyMath,C=CalibratorCore,app=CalibratorApp,ctrl=app.ctrl;
  let resources=null,calibration=null,calName='',works=[],selected=null,making=false,audio=null,camera=null,cameraEpoch=0,following=false,launching=false,launchEpoch=0,userCameraChoice=false,openingCamera=false;
  const R=()=>resources??=JSON.parse($('verification-resources').textContent);
  const fail=e=>{ if(e.motionReport)app.reportFailure(e);$('verify-message').textContent=e.message||String(e);$('verify-message').classList.add('error-text'); };
  const note=t=>{$('verify-message').textContent=t;$('verify-message').classList.remove('error-text');};
  const safeName=n=>n.replace(/\.json$/i,'').replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').slice(0,100)||'标定';
  function blobWorker(code){const url=URL.createObjectURL(new Blob([code],{type:'application/javascript'})),w=new Worker(url);w.addEventListener('error',()=>URL.revokeObjectURL(url),{once:true});setTimeout(()=>URL.revokeObjectURL(url),10000);return w;}
  function generator(cal,programme) {
    return new Promise((resolve,reject)=>{
      const w=blobWorker($('verification-math').textContent+`;onmessage=e=>{try{postMessage({value:CalibratorVerifyMath.generate(e.data.cal,e.data.names,e.data.programme)})}catch(x){postMessage({error:x.message})}};`);
      const timer=setTimeout(()=>{w.terminate();reject(Error('制作超时，请重试'));},60000);
      w.onmessage=e=>{clearTimeout(timer);w.terminate();e.data.error?reject(Error(e.data.error)):resolve(e.data.value);};
      w.onerror=e=>{clearTimeout(timer);w.terminate();reject(Error('制作失败：'+e.message));};
      const {audio,...motion}=programme;w.postMessage({cal,names:C.names(),programme:motion});
    });
  }
  const dbPromise=new Promise((resolve,reject)=>{
    if(!globalThis.indexedDB){reject(Error('浏览器未提供作品保存功能，请使用普通浏览窗口'));return;}
    const r=indexedDB.open('yinao-calibrator-verification-v1',1);r.onupgradeneeded=()=>r.result.createObjectStore('works',{keyPath:'id'});r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(Error('无法打开本机作品库；请允许浏览器保存本地资料'));
  });
  dbPromise.catch(fail);
  async function db(mode,fn) {
    const connection=await dbPromise;
    return new Promise((resolve,reject)=>{const tx=connection.transaction('works',mode),request=fn(tx.objectStore('works'));tx.oncomplete=()=>resolve(request?.result);tx.onerror=tx.onabort=()=>reject(Error('作品保存失败：'+(tx.error?.message||'请检查可用空间')));});
  }
  async function refresh(){works=(await db('readonly',s=>s.getAll())).sort((a,b)=>a.name.localeCompare(b.name,'zh'));const before=$('work-list').value;$('work-list').replaceChildren();for(const w of works){const o=document.createElement('option');o.value=w.id;o.textContent=w.name;$('work-list').append(o);}$('work-list').value=works.some(w=>w.id===before)?before:(works[0]?.id??'');selected=works.find(w=>w.id===$('work-list').value)??null;render();}
  function download(name,value){const url=URL.createObjectURL(new Blob([JSON.stringify(value)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);}
  function portable(work){return {...work,audio:R().programmes.find(p=>p.id===work.programmeId&&p.audioHash===work.audioHash)?.audio??work.audio};}
  async function verify(work){
    const result=M.validateWork(work,C.names());
    if(await M.hash(result.bytes)!==work.targetsHash)throw Error('作品动作校验失败');
    const programme=R().programmes.find(p=>p.id===work.programmeId);
    const bytes=M.decode(programme?.audioHash===work.audioHash?programme.audio:work.audio);
    if(await M.hash(bytes)!==work.audioHash)throw Error('作品音频校验失败');
    return {...result,audio:bytes};
  }
  function render(){
    const busy=ctrl.busy||making||following||launching;
    $('verify-calibration').disabled=$('make-works').disabled=$('import-works').disabled=busy;
    $('make-works').disabled=busy||!calibration;
    $('play-work').disabled=busy||!selected||!ctrl.ready;
    $('stop-work').disabled=(!ctrl.busy&&!launching)||ctrl.phase==='stopping';
    $('delete-work').disabled=$('backup-work').disabled=busy||!selected;
    $('work-list').disabled=$('programme-speed').disabled=busy;
    $('camera-open').textContent=openingCamera?'正在打开…':camera?'关闭摄像头':'打开摄像头';$('camera-open').disabled=openingCamera||making||launching||ctrl.busy&&!following;
    $('camera-select').disabled=busy||!!camera;
    $('follow-start').textContent=following?'停止跟随':'开始跟随';$('follow-start').disabled=making||launching||ctrl.busy&&!following||!camera?.ready||!calibration||!ctrl.ready;
    for(const input of $('programme-choices').querySelectorAll('input'))input.disabled=busy;
  }
  $('verify-calibration').onchange=async()=>{
    try{const file=$('verify-calibration').files[0];if(!file)return;if(file.size>4*1024*1024)throw Error('标定文件不能超过4MB');const p=C.importData(await file.text(),file.name);if(C.isLibrary(p)||p.savedShapes.length!==52)throw Error('请选择已完成52项的标定JSON');const next=C.calibration(p.calibration);M.compile(next,C.names());calibration=next;calName=safeName(file.name);$('calibration-label').textContent=file.name;note('标定文件已读取，可以制作节目或开始跟随。');}catch(e){fail(e);}finally{$('verify-calibration').value='';render();}
  };
  $('make-works').onclick=async()=>{
    if(making||ctrl.busy||!calibration)return;
    const choices=[...$('programme-choices').querySelectorAll('input:checked')].map(c=>c.value);if(!choices.length){fail(Error('请至少选择一个节目'));return;}
    making=true;render();
    try{
      const hash=await M.hash(new TextEncoder().encode(JSON.stringify(calibration))),created=[];
      for(const id of choices){const p=R().programmes.find(p=>p.id===id);note(`正在制作：${p.title}…`);const motion=await generator(calibration,p),work={schema:'yinao-verification-work-1.0',id:`${calName}/${hash}/${id}`,name:`${calName}_${p.title}`,calibration:C.clone(calibration),calibrationHash:hash,programmeId:id,sourceHash:p.sourceHash,audioHash:p.audioHash,createdAt:new Date().toISOString(),...motion};work.targetsHash=await M.hash(M.decode(work.targets));await db('readwrite',s=>s.put(work));created.push(work);}
      await refresh();$('work-list').value=created[0].id;selected=created[0];note(`已制作并保存在本机：${created.length}个作品。可直接播放；建议下载备份。`);
    }catch(e){await refresh().catch(()=>{});fail(e);}finally{making=false;render();}
  };
  $('work-list').onchange=()=>{selected=works.find(w=>w.id===$('work-list').value)??null;render();};
  $('backup-work').onclick=()=>{if(selected)download(selected.name+'.验证作品.json',{schema:'yinao-verification-bundle-1.0',works:[portable(selected)]});};
  $('delete-work').onclick=async()=>{try{if(selected&&confirm(`删除本机作品“${selected.name}”？`)){await db('readwrite',s=>s.delete(selected.id));await refresh();}}catch(e){fail(e);}};
  $('import-works').onchange=async()=>{
    try{const file=$('import-works').files[0];if(!file)return;if(file.size>100*1024*1024)throw Error('作品文件过大');const bundle=JSON.parse((await file.text()).replace(/^\uFEFF/,''));if(bundle.schema!=='yinao-verification-bundle-1.0'||!Array.isArray(bundle.works)||!bundle.works.length||bundle.works.length>3)throw Error('请选择验证作品备份');for(const w of bundle.works){await verify(w);if(typeof w.id!=='string'||w.id.length>300)throw Error('作品编号无效');}for(const w of bundle.works)await db('readwrite',s=>s.put(w));await refresh();note('作品已导入。');}catch(e){fail(e);}finally{$('import-works').value='';render();}
  };
  function audioSource(context,buffer,work,bytes){
    let node=null,start=Infinity,stopped=false,lastHeard=-1,lastAdvance=performance.now();
    return {kind:'programme',description:{name:work.name,fps:work.fps,frames:work.frames,duration:work.duration,calibrationHash:work.calibrationHash},start:async()=>{if(stopped)return;await context.resume();if(stopped)return;node=context.createBufferSource();node.buffer=buffer;node.connect(context.destination);start=context.currentTime+.08;node.start(start);},
      sample:()=>{if(stopped)return null;if(context.state!=='running')throw Error('电脑音频输出已暂停，请检查后重新播放');const stamp=context.getOutputTimestamp?.(),heard=stamp?.contextTime>0?stamp.contextTime:context.currentTime-(context.outputLatency||context.baseLatency||0),t=Math.max(0,heard-start);if(heard>lastHeard){lastHeard=heard;lastAdvance=performance.now();}else if(performance.now()-lastAdvance>1500)throw Error('音频播放时钟未前进，已停止验证');if(t>=buffer.duration)return null;return M.targetAt(work,bytes,t);},
      progress:()=>{$('work-progress').value=Math.min(1,Math.max(0,(context.currentTime-start)/buffer.duration));},
      stop:()=>{if(stopped)return;stopped=true;try{node?.stop();}catch{}node?.disconnect();context.close().catch(()=>{});}};
  }
  $('play-work').onclick=async e=>{
    if(!selected||ctrl.busy||making||launching)return;
    // Unlock audio on the click, before decoding or serial preflight awaits.
    launching=true;const launch=++launchEpoch;render();const context=new AudioContext();context.resume().catch(()=>{});let source=null;
    try{await stopCamera();const checked=await verify(selected),buffer=await context.decodeAudioData(checked.audio.buffer.slice(0));if(Math.abs(buffer.duration-selected.duration)>.1)throw Error('音频与动作时长不符');if(launch!==launchEpoch)return;source=audioSource(context,buffer,selected,checked.bytes);audio=source;await ctrl.stream(checked.plan,source,{trusted:e.isTrusted,speed:Number($('programme-speed').value)});note('节目播放已结束。');}catch(e){fail(e);}finally{source?.stop();if(!source)context.close().catch(()=>{});audio=null;launching=false;render();}
  };
  $('stop-work').onclick=()=>{launchEpoch++;audio?.stop();ctrl.stop().catch(fail);};
  async function cameras(){
    if(!navigator.mediaDevices?.enumerateDevices)throw Error('请用桌面Edge或Chrome打开，允许使用摄像头');
    const all=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='videoinput'),old=$('camera-select').value;
    $('camera-select').replaceChildren();for(const [i,d] of all.entries()){const o=document.createElement('option');o.value=d.deviceId;o.textContent=d.label||`摄像头${i+1}`;$('camera-select').append(o);}
    const left=all.find(d=>/左|\bleft\b/i.test(d.label));if(left)$('camera-select').value=left.deviceId;else if(all.some(d=>d.deviceId===old))$('camera-select').value=old;
    return all;
  }
  async function stopCamera(){
    cameraEpoch++;if(following){following=false;await ctrl.stop();}
    if(camera){camera.stream.getTracks().forEach(t=>t.stop());camera.worker?.terminate();camera.urls?.forEach(u=>URL.revokeObjectURL(u));camera=null;}
    $('camera-video').srcObject=null;$('camera-info').textContent='摄像头未打开';$('camera-overlay').getContext('2d').clearRect(0,0,640,480);render();
  }
  $('camera-select').onchange=()=>{userCameraChoice=true;};
  async function openCamera(){
    const epoch=++cameraEpoch;note('正在打开摄像头和载入人脸模型…');
    let first=await navigator.mediaDevices.getUserMedia({video:$('camera-select').value?{deviceId:{exact:$('camera-select').value},width:{ideal:640},height:{ideal:480}}:{width:{ideal:640},height:{ideal:480}},audio:false});
    if(epoch!==cameraEpoch){first.getTracks().forEach(t=>t.stop());return;}
    const devices=await cameras(),left=devices.find(d=>/左|\bleft\b/i.test(d.label));
    if(!userCameraChoice&&left&&first.getVideoTracks()[0].getSettings().deviceId!==left.deviceId){first.getTracks().forEach(t=>t.stop());first=await navigator.mediaDevices.getUserMedia({video:{deviceId:{exact:left.deviceId},width:{ideal:640},height:{ideal:480}},audio:false});}
    if(epoch!==cameraEpoch){first.getTracks().forEach(t=>t.stop());return;}
    camera={stream:first,worker:null,urls:[],ready:false,weights:null,stamp:-Infinity,inflight:false,lastFrame:-1};const state=camera;
    $('camera-video').srcObject=first;await $('camera-video').play();
    const id=first.getVideoTracks()[0].getSettings().deviceId;$('camera-select').value=id;
    if(!devices.some(d=>/左|\bleft\b/i.test(d.label)))note('系统未标注左右摄像头；请按画面确认，必要时关闭后改选。');
    const files=R().camera.files;
    const decodeCode=n=>new TextDecoder().decode(M.decode(files[n]));
    const worker=blobWorker(`var exports={};${decodeCode('vision_bundle.cjs')};${decodeCode('vision_wasm_internal.js')};onmessage=async e=>{try{if(e.data.init){self.Module={wasmBinary:e.data.wasmBytes};globalThis.model=await exports.FaceLandmarker.createFromOptions({wasmBinaryPath:'offline.wasm'},{baseOptions:{modelAssetBuffer:e.data.model,delegate:'CPU'},runningMode:'VIDEO',numFaces:1,outputFaceBlendshapes:true,minFaceDetectionConfidence:.5,minFacePresenceConfidence:.5,minTrackingConfidence:.5});postMessage({ready:true});}else{const r=model.detectForVideo(e.data.frame,e.data.stamp);e.data.frame.close();postMessage({stamp:e.data.stamp,landmarks:r.faceLandmarks[0]||[],categories:r.faceBlendshapes[0]?.categories||[]});}}catch(x){e.data.frame?.close();postMessage({error:x.message});}};`);
    state.worker=worker;setTimeout(()=>{if(camera===state&&!state.ready){fail(Error('人脸模型载入超时，请关闭摄像头后重试'));stopCamera().catch(fail);}},20000);
    worker.onmessage=e=>{
      if(camera!==state||epoch!==cameraEpoch)return;
      if(e.data.error){fail(Error('人脸识别失败：'+e.data.error));stopCamera().catch(fail);return;}
      if(e.data.ready){state.ready=true;$('camera-info').textContent='摄像头已就绪';note('摄像头已就绪，可开始跟随。');render();return;}
      state.inflight=false;const r=e.data,canvas=$('camera-overlay'),ctx=canvas.getContext('2d');ctx.clearRect(0,0,canvas.width,canvas.height);
      try{if(r.landmarks.length===478&&performance.now()-r.stamp<=300){state.weights=M.adapter(r.categories,C.names());state.stamp=r.stamp/1000;ctx.fillStyle='#56e5bd';for(const p of r.landmarks){ctx.beginPath();ctx.arc(p.x*640,p.y*480,1.1,0,2*Math.PI);ctx.fill();}$('camera-info').textContent='已检测到人脸 · 478个关键点';}else $('camera-info').textContent='未检测到人脸';}catch(e){fail(e);stopCamera().catch(fail);}
    };
    worker.onerror=e=>{fail(Error('人脸模型无法运行：'+e.message));stopCamera().catch(fail);};
    worker.postMessage({init:true,wasmBytes:M.decode(files['vision_wasm_internal.wasm']),model:M.decode(files['face_landmarker.task'])});
    const loop=async()=>{
      if(camera!==state||epoch!==cameraEpoch)return;
      const video=$('camera-video');
      if(state.ready&&!state.inflight&&video.readyState>=2&&video.currentTime!==state.lastFrame){
        state.inflight=true;state.lastFrame=video.currentTime;const stamp=performance.now();
        try{const frame=await createImageBitmap(video,{resizeWidth:640,resizeHeight:480});if(camera!==state){frame.close();return;}worker.postMessage({frame,stamp},[frame]);}catch(e){state.inflight=false;fail(e);await stopCamera();return;}
      }
      setTimeout(loop,33);
    };loop();render();
  }
  $('camera-open').onclick=async()=>{if(openingCamera)return;openingCamera=true;render();try{if(camera)await stopCamera();else await openCamera();}catch(e){await stopCamera();const messages={NotAllowedError:'未获得摄像头权限，请在浏览器中允许后重试',NotFoundError:'没有找到摄像头，请检查连接',NotReadableError:'摄像头无法打开，请关闭其他使用摄像头的软件后重试'};fail(Error(messages[e.name]||e.message));}finally{openingCamera=false;render();}};
  $('follow-start').onclick=async e=>{
    if(following){following=false;await ctrl.stop();render();return;}
    if(!camera?.ready||!calibration||ctrl.busy)return;
    const state=camera,filter=new M.Filter(),plan=M.compile(calibration,C.names());following=true;render();
    const source={kind:'camera',sample:now=>{if(camera!==state||!following)return null;const values=filter.sample(now,state.stamp>filter.validAt?state.weights:null,state.stamp),positions=M.map(plan,values);return new Map(plan.ids.map((id,i)=>[id,positions[i]]));},stop:()=>{following=false;}};
    try{await ctrl.stream(plan,source,{trusted:e.isTrusted});}catch(e){fail(e);}finally{following=false;render();}
  };
  window.addEventListener('blur',()=>{launchEpoch++;audio?.stop();if(following)ctrl.stop().catch(fail);if(camera)stopCamera().catch(fail);});
  window.addEventListener('pagehide',()=>{launchEpoch++;audio?.stop();ctrl.stop().catch(fail);stopCamera().catch(fail);});
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible'){launchEpoch++;audio?.stop();ctrl.stop().catch(fail);stopCamera().catch(fail);}});
  function changed(){render();}
  const original=ctrl.changed;ctrl.changed=()=>{original();changed();};
  globalThis.CalibratorVerification={render,verify,refresh,db,generator,get selected(){return selected;},get camera(){return camera;},cancelPending(){launchEpoch++;audio?.stop();},async leave(){launchEpoch++;audio?.stop();await ctrl.stop();await stopCamera();},enter(){refresh().catch(fail);cameras().catch(()=>{});render();}};
  refresh().catch(fail);
})();
