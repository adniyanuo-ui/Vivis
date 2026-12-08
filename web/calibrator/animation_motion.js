/* Exclusive, cancellable animation playback; temporary RAM parameters only. */
(() => {
  'use strict';
  const C=CalibratorCore,I=CalibratorIO,M=CalibratorAnimationMath,P=CalibratorMotion.POLICY,sleep=ms=>new Promise(r=>setTimeout(r,ms)),proto=CalibratorMotion.Controller.prototype;
  const recipe=work=>[work.fps,work.frames,work.duration,work.targets,JSON.stringify(work.ids),JSON.stringify(work.marks),!!work.neutralAll];
  const profile=s=>JSON.stringify([s.speed,s.acceleration,s.loop,s.returnFrames??null]);
  const inventory=controller=>JSON.stringify([...controller.states].map(([id,s])=>[id,s.model,s.min,s.max]).sort((a,b)=>a[0]-b[0]));
  proto.prepareAnimation=function(work,settings,held,action={}) {
    if(!(action.trusted||this.bus?.simulated))return Promise.reject(Error('请直接点击制作动画'));
    if(this.busy||!this.ready)return Promise.reject(Error(this.motionFault||'请先连接串口并读完物理限位'));
    if(!M.SPEEDS.includes(settings.speed)||!M.ACCELS.includes(settings.acceleration)||typeof settings.loop!=='boolean')return Promise.reject(Error('动画运行参数无效'));
    const requestedAt=performance.now(),originalRecipe=recipe(work);
    try{work=M.expandNeutral(work,this.states);}catch(e){return Promise.reject(e);}
    this.clearWarnings();this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
    let resolveReady,rejectReady,release;
    const readiness=new Promise((resolve,reject)=>{resolveReady=resolve;rejectReady=reject;});
    const session={recipe:originalRecipe,settings:profile(settings),token,bus:this.bus,inventory:inventory(this),ready:false,played:false,notified:false,resolveReady,rejectReady,gate:new Promise(resolve=>{release=resolve;}),release:()=>release()};
    this.animationSession=session;
    this.cancelOutput=()=>{action.cancel?.();session.release();};
    const run=this.runAnimation(work,{...settings},held,token,{...action,requestedAt,session}).then(result=>{if(!session.notified)rejectReady(new I.Cancelled('制作动画已取消'));return result;},e=>{if(!session.notified)rejectReady(e);throw e;}).finally(()=>{this.animationSession=null;this.cancelOutput=null;this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
    // Readiness reports preparation errors; the full operation remains available
    // to its owner for errors after arming and for confirmed cancellation.
    run.catch(()=>{});this.operation=run;return readiness;
  };
  proto.animate=function(work,settings,held,action={}) {
    const s=this.animationSession;
    if(!(action.trusted||this.bus?.simulated))return Promise.reject(Error('请直接点击播放动画'));
    if(!s?.ready||s.played||this.phase!=='armed')return Promise.reject(Error('请先点击制作动画，完成真机准备后再播放'));
    const current=recipe(work),same=s.recipe.every((v,i)=>v===current[i]);
    if(s.token!==this.epoch||s.bus!==this.bus||!this.ready||this.bus.broken||!same||s.settings!==profile(settings)||s.inventory!==inventory(this)||!held()||!s.permit()) {
      this.cancelOutput?.();this.cancelled=true;return Promise.reject(Error('动画准备已失效，请重新制作动画'));
    }
    s.played=true;s.playRequestedAt=performance.now();this.phase='moving';
    // Force the first goal onto the bus now; no new preparation READ precedes it.
    s.auth.cache.clear();s.firstWrite=this.bus.streamGoals(s.first,settings.speed,s.permit,s.auth).then(sent=>{s.report.commands+=sent.axes?1:0;s.report.startLatencyMs=Math.round(performance.now()-s.playRequestedAt);s.mark('play_first_goal_sent');});
    s.firstWrite.catch(()=>{});s.release();this.changed();return this.operation;
  };
  proto.runAnimation=async function(work,settings,held,token,action) {
    const session=action.session,valid=this.valid(token),permit=()=>valid()&&!this.cancelled&&!session.invalidated&&held(),owners=new Map(),bus=this.bus;
    let taken=false,completed=false,failure=null,auth=null,goals=null,ids=[];
    const report={schema:'yinao-animation-diagnostic-1.0',mode:'animation',createdAt:new Date().toISOString(),version:CALIBRATOR_DATA.version,animation:{filename:action.filename??'动画',fps:60,nominalDuration:work.duration},settings,commands:0,feedback:[],cycles:0,timingSlipMs:0,observedTickGapsMs:[],originals:[],outcome:'preparing'};this.lastMotionReport=report;
    const requestedAt=action.requestedAt??performance.now();let previousStage=requestedAt;report.stages=[];
    const mark=(stage,message)=>{const now=performance.now(),entry={stage,elapsedMs:Math.round(now-requestedAt),durationMs:Math.round(now-previousStage),readRequests:bus.readRequests};report.stages.push(entry);previousStage=now;if(message)this.note(message);return entry;};
    mark('targets_expanded');
    const recordGap=ms=>{report.observedTickGapsMs.push(Math.round(ms*100)/100);if(report.observedTickGapsMs.length>600)report.observedTickGapsMs.shift();};
    try {
      ids=work.ids;
      if(!Array.isArray(ids)||!ids.length||ids.length>35||new Set(ids).size!==ids.length||work.fps!==60||!Number.isInteger(work.frames)||work.frames<2||work.frames>36001||!Number.isFinite(work.duration)||Math.abs(work.duration-(work.frames-1)/60)>1e-8)throw Error('动画帧信息无效');
      ids.forEach(id=>C.integer(id,0,253,'ID'));
      const bytes=CalibratorVerifyMath.decode(work.targets,3*1024*1024);
      if(bytes.byteLength!==work.frames*ids.length*2)throw Error('动画轨迹长度不正确');
      const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength),ranges=ids.map(()=>[4095,0]);
      for(let f=0;f<work.frames;f++)for(let j=0;j<ids.length;j++){const v=view.getUint16((f*ids.length+j)*2,true);if(v>4095)throw Error('动画目标无效');ranges[j][0]=Math.min(ranges[j][0],v);ranges[j][1]=Math.max(ranges[j][1],v);}
      report.ids=[...ids];report.plannedRanges=ids.map((id,i)=>({id,min:ranges[i][0],max:ranges[i][1]}));
      if(!Array.isArray(work.marks)||work.marks.some((m,i)=>!Number.isInteger(m.frame)||m.frame<0||m.frame>=work.frames||(i&&m.frame<work.marks[i-1].frame)))throw Error('动画关键帧信息无效');
      if(settings.loop&&ids.some((id,j)=>view.getUint16(j*2,true)!==view.getUint16(((work.frames-1)*ids.length+j)*2,true)))throw Error('循环动画首尾未衔接，请重新制作');
      mark('trajectory_checked','制作动画：读取当前舵机状态与物理限位。');
      for(let i=0;i<ids.length;i++) {
        const id=ids[i];if(!this.states.has(id))throw Error(`ID${id}未连接`);
        const s=this.health(await bus.snapshot(id,permit));this.states.set(id,s);
        if(!s.fineSpeed)throw Error(`ID${id}速度单位未经确认`);
        C.integer(s.acceleration,0,254,`ID${id}原加速度`);
        for(const p of ranges[i])C.integer(p,s.min,s.max,`ID${id}动画目标`);
        if(s.moving||s.measuredSpeedRaw)throw Error(`ID${id}还在移动`);
      }
      mark('device_states_checked','制作动画：核对舵机静止状态。');
      await sleep(60);const feedbackStarted=performance.now(),initial=await this.groupFeedback(ids,permit),initialPassMs=performance.now()-feedbackStarted;
      for(const [id,s] of initial) {
        if(s.moving||s.measuredSpeedRaw)throw Error(`ID${id}尚未停稳`);
        const owner=this.rememberSpeed(s,P.speed);owner.temporarySpeeds.push(settings.speed);
        owner.acceleration??=s.acceleration;owner.temporaryAccelerations??=[];
        if(!owner.temporaryAccelerations.includes(settings.acceleration))owner.temporaryAccelerations.push(settings.acceleration);
        bus.originalAccelerations.set(id,owner.acceleration);owners.set(id,owner);
      }
      report.originals=[...owners.values()].map(o=>({id:o.id,speed:o.speed,acceleration:o.acceleration}));
      mark('initial_feedback_checked','制作动画：设置并核验临时运动参数。');
      auth=bus.beginAnimation(ids,settings.speed,settings.acceleration,permit);
      goals=new Map([...initial].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))]));
      taken=true;await bus.goals(goals,P.speed,permit);
      mark('current_goals_primed');
      for(const [id,s] of initial)if(!s.torque)await bus.torque(id,1,permit);
      mark('torque_ready');
      for(const [id,s] of initial)if(s.acceleration!==settings.acceleration)await bus.acceleration(id,settings.acceleration,permit,auth);
      for(const [id,s] of initial)this.states.set(id,{...this.states.get(id),acceleration:settings.acceleration});
      mark('parameters_verified','制作动画：移动到动画起点。');
      let feedbackAt=-Infinity,cursor=0;
      const pump=async(duration,getTarget,marks,progress)=>{
        let started=performance.now(),last=started,lastFrame=-1,markIndex=0;
        const endFrame=Math.round(duration*60);
        while(permit()) {
          let now=performance.now();if(now-last>350)throw Error('动画控制更新中断超过350毫秒');
          if(now-feedbackAt>=70) {
            const id=ids[cursor++%ids.length],s=await this.feedback(id,permit,true,false);
            if(s.goal!==goals.get(id))throw Error(`ID${id}动画目标读回不一致`);
            report.feedback.push({id,encoder:s.position,goal:s.goal,temperature:s.temperature,status:s.status,torqueLimit:s.torqueLimit,stamp:s.stamp});if(report.feedback.length>240)report.feedback.shift();
            feedbackAt=performance.now();this.changed();
          }
          now=performance.now();if(now-last>350)throw Error('动画控制更新中断超过350毫秒');
          let frame=Math.min(endFrame,Math.max(0,Math.floor((now-started)*.06)));
          while(markIndex<marks.length&&marks[markIndex]<=lastFrame)markIndex++;
          if(markIndex<marks.length&&marks[markIndex]<=frame) {
            const next=marks[markIndex];if(frame>next){const slip=(frame-next)/60*1000;started+=slip;report.timingSlipMs+=slip;frame=next;}
          }
          if(frame!==lastFrame) {
            const next=getTarget(frame/60);
            if(next.size!==ids.length||ids.some(id=>!next.has(id)))throw Error('动画目标ID不匹配');
            for(const [id,p] of next){const s=this.states.get(id);C.integer(p,s.min,s.max,`ID${id}动画位置`);}
            if(!permit())throw new I.Cancelled('动画已取消');
            const sent=await bus.streamGoals(next,settings.speed,permit,auth);report.commands+=sent.axes?1:0;
            for(const [id,p] of next){goals.set(id,p);this.states.set(id,{...this.states.get(id),goal:p,speed:settings.speed});}
            recordGap(now-last);lastFrame=frame;
          }
          last=now;progress?.(frame/endFrame);
          if(frame===endFrame)return;
          const due=started+(frame+1)/60*1000;await sleep(Math.max(1,Math.min(16,due-performance.now())));
        }
        throw new I.Cancelled('动画已取消');
      };
      const first=M.targetAt(work,bytes,0),starts=ids.map(id=>goals.get(id)),ends=ids.map(id=>first.get(id));
      const prepareFrames=M.minFrames(starts,ends,settings.speed,settings.acceleration);
      await pump(prepareFrames/60,t=>new Map(ids.map((id,j)=>[id,Math.round(starts[j]+(ends[j]-starts[j])*M.smooth(Math.min(1,t/(prepareFrames/60))))])),[0,prepareFrames]);
      mark('first_target_sent','制作动画：起点目标已下发，正在确认停稳。');
      await this.groupStopped(ids,permit,{measuredPassMs:initialPassMs});this.stableWarnings(new Map(ids.map(id=>[id,this.states.get(id)])),report);
      if(!permit())throw new I.Cancelled('制作已取消');
      report.preparationMs=mark('ready_to_play').elapsedMs;report.outcome='ready';this.phase='armed';
      Object.assign(session,{ready:true,notified:true,inventory:inventory(this),first:new Map(first),auth,permit,report,mark});
      this.note(`制作完成（${(report.preparationMs/1000).toFixed(2)}秒），机器头已就位；点击播放，修改请先停止。`);session.resolveReady();
      let monitor=0;
      while(!session.played) {
        await Promise.race([sleep(100),session.gate]);
        if(!permit())throw new I.Cancelled('制作已取消');if(session.played)break;
        const id=ids[monitor++%ids.length];
        try {
          const fields=[[56,2,b=>({position:I.u16(b,0)})],[58,2,b=>({measuredSpeedRaw:I.u16(b,0)&32767})],[60,2,b=>({load:I.u16(b,0)})],[62,2,b=>({voltage:b[0],temperature:b[1]})],[65,2,b=>({status:b[0],moving:b[1]})],[40,1,b=>({torque:b[0]})],[41,1,b=>({acceleration:b[0]})],[42,2,b=>({goal:I.u16(b,0)})],[46,2,b=>({speed:I.u16(b,0)})],[48,2,b=>({torqueLimit:I.u16(b,0)})]];
          for(const [address,count,decode] of fields) {
            if(session.played)break;
            // Finish the in-flight READ's integrity check/retry even if play is
            // clicked. Do not enqueue further observation after that READ.
            const data=await bus.read(id,address,count,permit),state=this.health({...this.states.get(id),...decode(data),stamp:performance.now()});this.states.set(id,state);
            if(state.goal!==first.get(id)||!state.torque||state.moving||state.measuredSpeedRaw)throw Error(`ID${id}准备状态已改变，请重新制作动画`);
            if(state.acceleration!==settings.acceleration)throw Error(`ID${id}加速度已改变，请重新制作动画`);
            if(state.speed!==settings.speed)throw Error(`ID${id}速度已改变，请重新制作动画`);
          }
        }catch(e){session.invalidated=true;throw e;}
      }
      if(!permit())throw new I.Cancelled('播放已取消');await session.firstWrite;
      mark('timeline_started');report.outcome='playing';feedbackAt=performance.now();this.note('动画播放中；可点击停止。');
      do {
        await pump(work.duration,t=>M.targetAt(work,bytes,t),work.marks.map(m=>m.frame).concat(work.frames-1),action.progress);
        report.cycles++;if(!settings.loop)break;
      }while(permit());
      if(!permit())throw new I.Cancelled('动画已取消');
      completed=true;
    }catch(e){if(!(e instanceof I.Cancelled))failure=e;}
    finally {
      bus.endStream(auth);
      if(taken&&valid()) {
        this.phase='stopping';this.note(completed?'动画结束，正在确认停稳并恢复参数。':'正在停止动画并恢复参数。');
        report.cleanup={stopped:false,restored:[],keptEndpoint:completed};
        try {
          const started=performance.now(),states=await this.groupFeedback(ids,valid),passMs=performance.now()-started;
          if(!completed){goals=new Map([...states].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))]));await bus.goals(goals,P.speed,valid);}
          await this.groupStopped(ids,valid,{measuredPassMs:passMs});this.stableWarnings(new Map(ids.map(id=>[id,this.states.get(id)])),report);report.cleanup.stopped=true;
          mark('all_stopped');
          for(const [id,owner] of owners){await this.restoreOwner(owner,valid);this.pendingRestores.get(bus.port)?.delete(id);report.cleanup.restored.push(id);}
          mark('parameters_restored');
          this.note(completed?`动画已完成（准备${(report.preparationMs/1000).toFixed(2)}秒），保持末帧；原速度和加速度已恢复。`:'动画已停止；原速度和加速度已恢复。');
        }catch(e){failure=Error(`${failure?failure.message+'；':''}动画停止／参数恢复未确认：${e.message}，请检查后重连`);}
      }else if(taken)failure??=Error('连接中断，无法确认动画停稳与参数恢复');
    }
    report.finishedAt=new Date().toISOString();report.outcome=failure?'failed':completed?'complete':'cancelled';
    if(failure){report.error=failure.message;report.failureTrace=(bus.faultTrace??bus.history).slice(-240);failure.motionReport=report;if(taken){this.ready=false;this.phase='fault';this.motionFault=failure.message;}throw failure;}
  };
})();
