/* Shared exclusive streaming owner for programmes and camera; RAM only. */
(() => {
  'use strict';
  const I=CalibratorIO,C=CalibratorCore,P=CalibratorMotion.POLICY,sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const proto=CalibratorMotion.Controller.prototype;
  proto.stream=function(plan,source,action={}) {
    if(!(action.trusted||this.bus?.simulated))return Promise.reject(Error('请点击开始按钮'));
    if(this.busy||!this.ready)return Promise.reject(Error('请先连接串口并等待读取完成'));
    const speed=source.kind==='camera'?P.followSpeed:source.kind==='programme'?(action.speed??P.speed):P.speed;
    if(!I.PROGRAMME_SPEEDS.includes(speed))return Promise.reject(Error('节目速度应为300、600或1200'));
    this.clearWarnings();this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
    this.cancelOutput=()=>source.stop?.();
    const work=this.runStream(plan,source,token,speed).finally(()=>{source.stop?.();this.cancelOutput=null;this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
    this.operation=work;return work;
  };
  proto.runStream=async function(plan,source,token,speed=P.speed) {
    const valid=this.valid(token),permit=()=>valid()&&!this.cancelled,ids=plan.ids,owners=new Map();let taken=false,failure=null,completed=false,auth=null;
    const report={schema:'yinao-stream-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,mode:source.kind,createdAt:new Date().toISOString(),ids,commands:0,samples:0,speedCap:speed,programme:source.description??null,targetRanges:plan.ids.map(id=>({id,requested:[Infinity,-Infinity],sent:[Infinity,-Infinity],feedback:[Infinity,-Infinity]})),feedback:[],outcome:'preparing'};this.lastMotionReport=report;const ranges=new Map(report.targetRanges.map(r=>[r.id,r])),range=(values,p)=>{values[0]=Math.min(values[0],p);values[1]=Math.max(values[1],p);};
    try {
      if(!ids.length||ids.length>I.MAX_SYNC_AXES)throw Error('参与舵机数量应为1—35个');
      this.note('正在核对当前机器头，请稍候。');
      for(let i=0;i<ids.length;i++) {
        const id=ids[i];if(!this.states.has(id))throw Error(`ID${id}未连接，不能验证`);
        const s=this.health(await this.bus.snapshot(id,permit));this.states.set(id,s);
        if(!s.fineSpeed)throw Error(`ID${id}速度单位未经确认`);
        for(const p of plan.ranges[i])C.integer(p,s.min,s.max,`ID${id}标定端点／中位`);
        if(s.moving||s.measuredSpeedRaw)throw Error(`ID${id}还在移动，请稍候`);
      }
      await sleep(60);let initial=await this.groupFeedback(ids,permit);
      for(const [id,s] of initial){if(s.moving||s.measuredSpeedRaw)throw Error(`ID${id}还未停稳`);owners.set(id,this.rememberSpeed(s,P.speed));}
      const goals=new Map(ids.map(id=>{const s=initial.get(id);return [id,Math.max(s.min,Math.min(s.max,s.position))];}));
      taken=true;await this.bus.goals(goals,P.speed,permit);
      for(const [id,s] of initial)if(!s.torque)await this.bus.torque(id,1,permit);
      if(!permit())throw new I.Cancelled('验证已取消');
      auth=this.bus.beginStream(ids,speed,permit);
      await source.start?.();if(!permit())throw new I.Cancelled('验证已取消');
      this.phase='moving';this.note(source.kind==='programme'?'节目播放中。':'表情跟随中；未检测到人脸时平滑恢复中性。');
      let last=performance.now(),lastFeedback=-Infinity,cursor=0;const stable=new Map();
      while(permit()) {
        if(performance.now()-last>350)throw Error('页面控制更新中断，已停止验证');
        // Read the prior target before selecting the new audio/camera frame.
        // A slow read must not leave an already sampled pose waiting to play.
        if(performance.now()-lastFeedback>=70) {
          const id=ids[cursor++%ids.length],s=await this.feedback(id,permit,true,false);report.samples++;range(ranges.get(id).feedback,s.position);report.feedback.push({monotonicMs:performance.now(),id,encoder:s.position,goal:s.goal,voltage:s.voltage,temperature:s.temperature,status:s.status,load:s.load});if(report.feedback.length>240)report.feedback.shift();
          if(s.goal!==goals.get(id))throw Error(`ID${id}目标读回不一致，已停止验证`);
          let window=stable.get(id);if(!window||window.target!==s.goal){window=new CalibratorMotion.ArrivalWindow(s.goal);stable.set(id,window);}
          if(window.push(s.position,s.stamp))this.offsetWarning(s);
          lastFeedback=performance.now();this.changed();
        }
        const now=performance.now(),dt=(now-last)/1000;
        if(dt>.35)throw Error('页面控制更新中断，已停止验证');
        const desired=source.sample(now/1000);
        if(desired===null){completed=true;break;}
        if(!(desired instanceof Map)||desired.size!==ids.length||ids.some(id=>!desired.has(id)))throw Error('实时目标与参与舵机不一致');
        const next=new Map();
        for(const id of ids){const s=this.states.get(id),p=desired.get(id);if(!Number.isFinite(p)||p<s.min||p>s.max)throw Error(`ID${id}实时目标越限`);const previous=goals.get(id),step=speed*Math.min(.05,Math.max(0,dt));const target=Math.round(previous+Math.sign(p-previous)*Math.min(Math.abs(p-previous),step));next.set(id,target);range(ranges.get(id).requested,p);range(ranges.get(id).sent,target);}
        if(!permit())break;
        if(performance.now()-last>350)throw Error('页面控制更新中断，已撤销过时目标');
        for(const owner of owners.values()){owner.temporarySpeed=speed;if(!owner.temporarySpeeds.includes(speed))owner.temporarySpeeds.push(speed);}
        const sent=await this.bus.streamGoals(next,speed,permit,auth);report.wirePackets=(report.wirePackets??0)+(sent.axes?1:0);report.axesSent=(report.axesSent??0)+sent.axes;report.axesSuppressed=(report.axesSuppressed??0)+ids.length-sent.axes;report.lastTargets=[...next];report.commands++;for(const [id,p] of next)goals.set(id,p);
        last=now;source.progress?.();await sleep(16);
      }
    } catch(e){if(!(e instanceof I.Cancelled)){failure=e;report.failureTrace=(this.bus.faultTrace??this.bus.history).slice(-240);report.failureAt=new Date().toISOString();}}
    finally {
      this.bus.endStream(auth);source.stop?.();
      if(taken&&valid()) {
        this.phase='stopping';this.note('正在停止验证，请稍候。');
        try {
          const beforeFeedback=performance.now(),current=await this.groupFeedback(ids,valid),passMs=performance.now()-beforeFeedback,holds=new Map([...current].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))]));
          for(const owner of owners.values())owner.temporarySpeed=P.speed;
          await this.bus.goals(holds,P.speed,valid);await this.groupStopped(ids,valid,{measuredPassMs:passMs});
          for(const [id,o] of owners){await this.bus.restoreSpeed(id,o.speed,valid);this.pendingRestores.get(this.bus.port)?.delete(id);}
          this.note(completed?'节目已结束，保持当前位置。':'验证已停止，保持当前位置。');
        }catch(e){report.cleanupFailureTrace=(this.bus.faultTrace??this.bus.history).slice(-120);failure=Error(`${failure?failure.message+'；':''}验证停止／恢复速度未确认：${e.message}，请检查后重连`);}
      }else if(taken){failure??=Error('连接中断，无法确认机器头停止状态，请检查供电和USB');}
    }
    report.finishedAt=new Date().toISOString();report.outcome=failure?'failed':completed?'complete':'cancelled';
    if(failure){report.error=failure.message;failure.motionReport=report;if(taken){this.ready=false;this.phase='fault';this.motionFault=failure.message;}throw failure;}
  };
})();
