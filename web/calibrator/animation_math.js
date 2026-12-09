/* Pose snapshots and one-track 60 Hz animation. No devices or DOM. */
(() => {
  'use strict';
  const C=CalibratorCore,FPS=60,SCHEMA='yinao-machine-animation-1.0',NEUTRAL='@neutral';
  const SPEEDS=CalibratorIO.ANIMATION_SPEEDS,ACCELS=CalibratorIO.ANIMATION_ACCELERATIONS,MAX_INTERVALS=36000;
  const clone=C.clone,integer=C.integer;
  function blank(){return {schema:SCHEMA,fps:FPS,settings:{speed:600,acceleration:128,loop:false,returnFrames:60},sources:[],timeline:[{pose:NEUTRAL,transitionFrames:0,holdFrames:0,strength:100}]};}
  function source(filename,text){const p=C.importData(text,filename);if(!C.isLibrary(p))throw Error('请选择综合表情库JSON');return {filename,data:C.projectFile(p)};}
  function validate(raw) {
    if(raw?.schema!==SCHEMA||raw.fps!==FPS||!Array.isArray(raw.sources)||raw.sources.length>16||!Array.isArray(raw.timeline)||raw.timeline.length>256)throw Error('动画文件格式不正确');
    const p=clone(raw);delete p.name;delete p.generated;
    if(new TextEncoder().encode(JSON.stringify(p.sources)).byteLength>8*1024*1024)throw Error('表情库快照合计不能超过8MB');
    const s=p.settings;if(!s||!SPEEDS.includes(s.speed)||!ACCELS.includes(s.acceleration)||typeof s.loop!=='boolean')throw Error('动画速度或加速度不正确');
    integer(s.returnFrames,1,3600,'循环回程帧数');
    p.sources=p.sources.map(x=>{if(typeof x.filename!=='string'||x.filename.length>160)throw Error('表情库来源不正确');return source(x.filename,JSON.stringify(x.data));});
    for(const [i,k] of p.timeline.entries()) {
      if(typeof k.pose!=='string'||!k.pose||k.pose.length>1024)throw Error('关键帧表情名称不正确');
      integer(k.transitionFrames,i===0?0:1,i===0?0:3600,'过渡帧数');integer(k.holdFrames,0,3600,'停留帧数');integer(k.strength,0,100,'强度');
    }
    return p;
  }
  function merge(sources) {
    const poses=new Map(),limits=new Map(),errors=[],aliases=new Map();
    const alias=(name,key)=>{if(!aliases.has(name))aliases.set(name,new Set());aliases.get(name).add(key);};
    for(const source of sources) {
      const p=C.importData(JSON.stringify(source.data),source.filename),bounds=new Map(p.limits.map(l=>[l.id,l]));
      for(const e of p.expressions) {
        const identity=C.expressionIdentity(p,e),name=C.expressionLabel(p,e),key='@pose:'+JSON.stringify(identity);
        if(identity[0]===NEUTRAL||identity[0].startsWith('@pose:'))errors.push(`表情家族名使用了保留标识，请在“${source.filename}”中改名`);
        alias(name,key);if(identity[0]===identity[1])alias(identity[0],key);
        let reason=e.positions.length&&!p.savedExpressions.includes(e.id)?'尚未保存确认':'';
        const axes=e.positions.map(a=>{const l=bounds.get(a.id);if(!l)reason=`ID${a.id}缺少物理限位`;else if(a.position<l.min||a.position>l.max)reason=`ID${a.id}端点超出库中限位`;
          if(l){const old=limits.get(a.id);if(old&&(old.min!==l.min||old.max!==l.max))errors.push(`标定范围冲突：ID${a.id}在“${old.filename}”与“${source.filename}”的物理限位不同`);else limits.set(a.id,{...l,filename:source.filename});}
          return {id:a.id,min:l?.min??null,max:l?.max??null,position:a.position};}).sort((a,b)=>a.id-b.id);
        const signature=JSON.stringify(axes),previous=poses.get(key);
        if(previous) {
          if(previous.signature!==signature) {
            const ids=[...new Set([...previous.axes,...axes].map(a=>a.id))].sort((a,b)=>a-b),differences=[];
            for(const id of ids){const a=previous.axes.find(a=>a.id===id),b=axes.find(a=>a.id===id);if(JSON.stringify(a)!==JSON.stringify(b))differences.push(`ID${id}：${a?`${a.min}—${a.max} / ${a.position}`:'未参与'} ↔ ${b?`${b.min}—${b.max} / ${b.position}`:'未参与'}`);}
            errors.push(`表情冲突：“${name}”在“${previous.sources[0]}”与“${source.filename}”的信息不同（限位 / 端点）：${differences.join('；')}`);
          }else{previous.sources.push(source.filename);previous.descriptions.push({source:source.filename,description:e.description});if(name!==identity[0])previous.name=name;if(!reason)previous.reason='';}
        } else poses.set(key,{key,name,identity,axes,signature,sources:[source.filename],descriptions:[{source:source.filename,description:e.description}],reason});
      }
    }
    const labels=new Map();
    for(const pose of poses.values()) {
      const previous=labels.get(pose.name);if(previous&&previous!==pose.key)errors.push(`表情显示名称“${pose.name}”有歧义，请修改家族或子表情名称后重新导入`);labels.set(pose.name,pose.key);
      pose.token=pose.name===pose.identity[0]&&aliases.get(pose.name)?.size===1?pose.name:pose.key;
    }
    return {poses,aliases,limits,errors:[...new Set(errors)]};
  }
  function resolve(merged,token){if(merged.poses.has(token))return merged.poses.get(token);const keys=merged.aliases.get(token);if(keys?.size>1)throw Error(`表情名称“${token}”有歧义，请重新选择具体子表情`);return keys?.size===1?merged.poses.get([...keys][0]):undefined;}
  function poseLabel(merged,token){if(token===NEUTRAL)return '中位';try{const p=resolve(merged,token);if(p)return p.name;if(token.startsWith('@pose:')){const parts=JSON.parse(token.slice(6));if(Array.isArray(parts)&&parts.length===2&&parts.every(p=>typeof p==='string'))return parts.join(' / ');}}catch{}return token;}
  function context(p) {
    const merged=merge(p.sources);if(merged.errors.length)throw Error(merged.errors.join('\n'));
    if(!p.timeline.length)throw Error('请先添加关键帧');
    const used=p.timeline.map(k=>{if(k.pose===NEUTRAL)return null;const pose=resolve(merged,k.pose);if(!pose)throw Error(`找不到表情“${poseLabel(merged,k.pose)}”`);if(pose.reason)throw Error(`“${pose.name}”${pose.reason}，请完善表情库后重新导入`);return pose;});
    const neutralAll=used.some(pose=>!pose||!pose.axes.length);
    const ids=[...new Set(used.flatMap(pose=>pose?.axes.map(a=>a.id)??[]))].sort((a,b)=>a-b);
    if((!ids.length&&!neutralAll)||ids.length>35)throw Error('动画需包含1—35个参与舵机');
    const bounds=ids.map(id=>{const l=merged.limits.get(id);if(!l||l.min>2047||l.max<2047)throw Error(`ID${id}的物理限位必须包含中位2047`);return {id,min:l.min,max:l.max};});
    const targets=p.timeline.map((k,index)=>ids.map(id=>{const end=used[index]?.axes.find(a=>a.id===id)?.position??2047;return Math.round(2047+(end-2047)*k.strength/100);}));
    return {ids,bounds,targets,neutralAll};
  }
  const smooth=u=>u*u*u*(10+u*(-15+6*u));
  function minFrames(a,b,speed,acceleration) {
    if(!SPEEDS.includes(speed)||!ACCELS.includes(acceleration))throw Error('运动参数无效');
    const d=Math.max(0,...a.map((v,i)=>Math.abs(v-b[i]))),acc=(acceleration===0?255:acceleration)*100;
    // Quintic rest-to-rest: max q'=1.875; max |q''|=10/sqrt(3).
    // Raw zero is hardware maximum; use 255 for planning only, still write zero.
    return d===0?1:Math.max(1,Math.ceil(FPS*Math.max(1.875*d/speed,Math.sqrt((10/Math.sqrt(3))*d/acc))));
  }
  function fit(raw) {
    const p=validate(raw),c=context(p),s=p.settings;
    for(let i=1;i<p.timeline.length;i++)p.timeline[i].transitionFrames=Math.max(p.timeline[i].transitionFrames,minFrames(c.targets[i-1],c.targets[i],s.speed,s.acceleration));
    if(s.loop)s.returnFrames=Math.max(s.returnFrames,minFrames(c.targets.at(-1),c.targets[0],s.speed,s.acceleration));
    return p;
  }
  function compile(raw) {
    const p=validate(raw),c=context(p),s=p.settings,spans=[],marks=[{frame:0,pose:p.timeline[0].pose}],start=c.targets[0];let cursor=0,previous=start;
    const span=(a,b,n)=>{if(n){spans.push({start:cursor,end:cursor+n,a,b});cursor+=n;}if(cursor>MAX_INTERVALS)throw Error('动画总时长不能超过10分钟');};
    for(let i=0;i<p.timeline.length;i++) {
      const k=p.timeline[i],next=c.targets[i];
      if(i){const minimum=minFrames(previous,next,s.speed,s.acceleration);if(k.transitionFrames<minimum)throw Error(`第${i+1}关键帧过渡过短，至少${(minimum/FPS).toFixed(2)}秒；可点击“延长过短过渡”`);span(previous,next,k.transitionFrames);marks.push({frame:cursor,pose:k.pose});}
      span(next,next,k.holdFrames);previous=next;
    }
    let closure=false;
    if(s.loop&&previous.some((v,i)=>v!==start[i])){
      const minimum=minFrames(previous,start,s.speed,s.acceleration);if(s.returnFrames<minimum)throw Error(`循环回程过短，至少${(minimum/FPS).toFixed(2)}秒；可点击“延长过短过渡”`);
      span(previous,start,s.returnFrames);marks.push({frame:cursor,pose:p.timeline[0].pose});closure=true;
    }
    if(!cursor)throw Error('动画需至少1帧停留或过渡时间');
    const frames=cursor+1,buffer=new ArrayBuffer(frames*c.ids.length*2),view=new DataView(buffer);let index=0;
    for(let f=0;f<frames;f++) {
      while(index<spans.length-1&&f>spans[index].end)index++;
      const seg=spans[index],u=smooth(Math.max(0,Math.min(1,(f-seg.start)/(seg.end-seg.start))));
      for(let j=0;j<c.ids.length;j++)view.setUint16((f*c.ids.length+j)*2,Math.round(seg.a[j]+(seg.b[j]-seg.a[j])*u),true);
    }
    return {fps:FPS,frames,intervals:cursor,duration:cursor/FPS,ids:c.ids,bounds:c.bounds,targets:CalibratorVerifyMath.encode(new Uint8Array(buffer)),marks,closure,...(c.neutralAll?{neutralAll:true}:{})};
  }
  function expandNeutral(work,inventory) {
    if(!work.neutralAll)return work;
    if(!Array.isArray(work.ids)||new Set(work.ids).size!==work.ids.length||!Number.isInteger(work.frames)||work.frames<2||work.frames>MAX_INTERVALS+1)throw Error('动画帧信息无效');
    const ids=[...new Set([...work.ids,...inventory.keys()])].sort((a,b)=>a-b);
    if(!ids.length||ids.length>35)throw Error('中位动画需连接1—35个舵机');ids.forEach(id=>integer(id,0,253,'ID'));
    const bytes=CalibratorVerifyMath.decode(work.targets,3*1024*1024);
    if(bytes.byteLength!==work.frames*work.ids.length*2)throw Error('动画轨迹长度不正确');
    if(ids.length===work.ids.length)return work;
    const old=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength),out=new Uint8Array(work.frames*ids.length*2),view=new DataView(out.buffer),indices=ids.map(id=>work.ids.indexOf(id));
    for(let f=0;f<work.frames;f++)for(let j=0;j<ids.length;j++)view.setUint16((f*ids.length+j)*2,indices[j]<0?C.NEUTRAL:old.getUint16((f*work.ids.length+indices[j])*2,true),true);
    return {...work,ids,targets:CalibratorVerifyMath.encode(out),bounds:ids.map(id=>work.bounds?.find(a=>a.id===id)??{id,min:inventory.get(id)?.min,max:inventory.get(id)?.max})};
  }
  function targetAt(work,bytes,seconds){
    // A frame time such as 123/60 can multiply back to 122.99999999999999.
    // Preserve exact authored boundaries without changing programme sampling.
    const frame=Math.min(work.frames-1,Math.max(0,Math.floor(seconds*work.fps+1e-7))),view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
    return new Map(work.ids.map((id,i)=>[id,view.getUint16((frame*work.ids.length+i)*2,true)]));
  }
  globalThis.CalibratorAnimationMath={SCHEMA,FPS,NEUTRAL,SPEEDS,ACCELS,blank,source,validate,merge,resolve,poseLabel,context,smooth,minFrames,fit,compile,expandNeutral,targetAt};
})();
