/* Body-independent 52-channel bounded displacement mapping; no device roles. */
(() => {
  'use strict';
  const NEUTRAL=2047, POLICY='bounded-weighted-deltas/2047/v1';
  const finite=(n,min,max)=>typeof n==='number'&&Number.isFinite(n)&&n>=min&&n<=max;
  function compile(calibration,names) {
    if(!Array.isArray(calibration?.blendShapes)||calibration.blendShapes.length!==52||names.length!==52)throw Error('需要52项基础表情标定');
    const seen=new Set(),ids=new Set(),rules=[];
    for(const shape of calibration.blendShapes) {
      const index=names.indexOf(shape.shape);
      if(index<0||seen.has(index)||!Array.isArray(shape.positions)||shape.posSize!==shape.positions.length)throw Error('表情标定格式不正确');seen.add(index);
      const axes=new Set();
      for(const p of shape.positions){if(!Number.isInteger(p.id)||!finite(p.id,0,253)||axes.has(p.id)||!Number.isInteger(p.position)||!finite(p.position,0,4095))throw Error('舵机绑定或位置不正确');axes.add(p.id);ids.add(p.id);}
      rules.push({index,positions:shape.positions.map(p=>({...p}))});
    }
    const active=[...ids].sort((a,b)=>a-b),lookup=new Map(active.map((id,i)=>[id,i]));
    const rows=rules.map(r=>({index:r.index,positions:r.positions.map(p=>[lookup.get(p.id),p.position-NEUTRAL])}));
    const ranges=active.map(id=>{const values=[NEUTRAL,...rules.flatMap(r=>r.positions.filter(p=>p.id===id).map(p=>p.position))];return [Math.min(...values),Math.max(...values)];});
    return {ids:active,ranges,rows};
  }
  function weights(values) {if(values.length!==52||Array.from(values).some(v=>!finite(v,0,1)))throw Error('表情权重无效');return values;}
  function map(plan,values) {
    weights(values);const delta=new Float64Array(plan.ids.length),sum=new Float64Array(plan.ids.length);
    for(const rule of plan.rows){const w=values[rule.index];for(const [axis,d] of rule.positions){delta[axis]+=w*d;sum[axis]+=w;}}
    return Array.from(delta,(d,i)=>NEUTRAL+d/Math.max(1,sum[i]));
  }
  function round(n){const f=Math.floor(n),r=n-f;return r===.5?(f%2?f+1:f):Math.round(n);}
  function encode(bytes){let s='';for(let i=0;i<bytes.length;i+=32768)s+=String.fromCharCode(...bytes.subarray(i,i+32768));return btoa(s);}
  function decode(s,max=80*1024*1024){if(typeof s!=='string'||s.length>max*4/3+4||!/^[A-Za-z0-9+/]*={0,2}$/.test(s))throw Error('作品二进制资料无效或过大');const raw=atob(s);return Uint8Array.from(raw,c=>c.charCodeAt(0));}
  async function hash(bytes){return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');}
  function generate(calibration,names,programme) {
    const plan=compile(calibration,names);if(!plan.ids.length||plan.ids.length>35)throw Error('作品需绑定1—35个舵机');
    if(!finite(programme.fps,1,120)||!Number.isInteger(programme.frames)||!finite(programme.frames,1,72000))throw Error('节目帧信息不正确');
    const raw=decode(programme.weights),input=new DataView(raw.buffer),out=new Uint8Array(programme.frames*plan.ids.length*2),view=new DataView(out.buffer);
    if(raw.length!==programme.frames*52*8)throw Error('节目权重长度不正确');
    for(let f=0;f<programme.frames;f++){const w=Array.from({length:52},(_,i)=>input.getFloat64((f*52+i)*8,true));const target=map(plan,w);target.forEach((v,j)=>view.setUint16((f*target.length+j)*2,round(v),true));}
    return {ids:plan.ids,targets:encode(out),fps:programme.fps,frames:programme.frames,duration:programme.duration,policy:POLICY};
  }
  function targetAt(work,bytes,seconds){const index=Math.min(work.frames-1,Math.max(0,Math.floor(seconds*work.fps))),view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);return new Map(work.ids.map((id,i)=>[id,view.getUint16((index*work.ids.length+i)*2,true)]));}
  function validateWork(work,names) {
    if(work?.schema!=='yinao-verification-work-1.0'||work.policy!==POLICY||typeof work.name!=='string'||!work.name.trim()||work.name.length>160||!finite(work.fps,1,120)||!Number.isInteger(work.frames)||!finite(work.frames,1,72000)||!finite(work.duration,.01,600)||Math.abs(work.duration-work.frames/work.fps)>1/work.fps)throw Error('作品格式或版本不正确');
    const plan=compile(work.calibration,names);
    if(plan.ids.length<1||plan.ids.length>35||JSON.stringify(plan.ids)!==JSON.stringify(work.ids))throw Error('作品舵机与标定不一致');
    const bytes=decode(work.targets,6*1024*1024),view=new DataView(bytes.buffer);
    if(bytes.length!==work.frames*plan.ids.length*2)throw Error('作品动作长度不正确');
    for(let f=0;f<work.frames;f++)for(let j=0;j<plan.ids.length;j++){const p=view.getUint16((f*plan.ids.length+j)*2,true),r=plan.ranges[j];if(p<r[0]||p>r[1])throw Error(`ID${plan.ids[j]}作品目标超出标定范围`);}
    return {plan,bytes};
  }
  function adapter(categories,names) {
    if(!Array.isArray(categories)||categories.length!==52)throw Error('人脸通道数不正确');
    const source=new Map(categories.map(c=>[c.categoryName,c.score]));
    if(source.size!==52||!source.has('_neutral'))throw Error('人脸通道名称不正确');
    const result=names.map(n=>n==='TongueOut'?0:source.get(n[0].toLowerCase()+n.slice(1)));
    weights(result);return result;
  }
  class Filter {
    constructor(){this.current=new Float64Array(52);this.raw=new Float64Array(52);this.last=null;this.validAt=-Infinity;}
    sample(now,observation=null,captureTime=now){
      if(!Number.isFinite(now)||(this.last!==null&&now<this.last))throw Error('跟随时钟异常');
      const dt=this.last===null?0:now-this.last;this.last=now;
      if(observation&&now-captureTime>=0&&now-captureTime<=.3){weights(observation);this.raw=Float64Array.from(observation);this.validAt=captureTime;}
      const age=now-this.validAt,fade=age<=.45?1:Math.max(0,1-(age-.45)/.4),a=-Math.expm1(-dt/.06);
      for(let i=0;i<52;i++)this.current[i]+=(this.raw[i]*fade-this.current[i])*a;
      return this.current;
    }
  }
  globalThis.CalibratorVerifyMath={NEUTRAL,POLICY,compile,map,round,encode,decode,hash,generate,targetAt,validateWork,adapter,Filter};
})();
