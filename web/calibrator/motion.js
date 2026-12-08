/* User-started endpoint motion and guarded neutral return; RAM writes only. */
(() => {
  'use strict';
  const C = CalibratorCore, I = CalibratorIO, sleep = ms => new Promise(r => setTimeout(r,ms));
  const POLICY=Object.freeze({speed:I.PREVIEW_SPEED,endpointSpeed:600,followSpeed:1200,pollMs:20,warningThreshold:30,arrivalComparisons:5,arrivalChange:10,arrivalIntervalMs:200,settleTimeoutMs:3000,settleIntervalMs:200,endpointPauseMs:1000});
  const HOME=Object.freeze({speed:POLICY.speed});
  class ArrivalWindow {
    constructor(target){this.target=target;this.reset();}
    reset(){this.positions=[];this.times=[];this.ready=false;}
    push(position,stamp=performance.now()) {
      const last=this.positions.at(-1),time=this.times.at(-1);
      if(time!==undefined&&stamp<time)return this.ready;
      if(last!==undefined&&Math.abs(position-last)>POLICY.arrivalChange)this.reset();
      if(this.times.length&&stamp-this.times.at(-1)<POLICY.arrivalIntervalMs)return this.ready;
      this.positions.push(position);this.times.push(stamp);
      if(this.positions.length>POLICY.arrivalComparisons+1){this.positions.shift();this.times.shift();}
      this.ready=this.positions.length===POLICY.arrivalComparisons+1;return this.ready;
    }
  }
  class GroupArrival {
    constructor(targets){this.windows=new Map([...targets].map(([id,target])=>[id,new ArrivalWindow(target)]));}
    push(states) {
      // Update every axis, even while an earlier axis is not yet qualified.
      const results=[...this.windows].map(([id,window])=>window.push(states.get(id).position,states.get(id).stamp));
      return results.every(Boolean);
    }
    snapshot(){return [...this.windows].map(([id,w])=>({id,target:w.target,positions:[...w.positions],times:[...w.times]}));}
  }
  class SettledGroup {
    constructor(ids){this.windows=new Map(ids.map(id=>[id,new ArrivalWindow(null)]));}
    push(states) {
      let settled=true;
      for(const [id,window] of this.windows) {
        const s=states.get(id);
        if(s.moving===0&&s.measuredSpeedRaw===0){if(!window.push(s.position,s.stamp))settled=false;}
        else{window.reset();settled=false;}
      }
      return settled;
    }
    pending(){return [...this.windows].filter(([,w])=>!w.ready).map(([id])=>id);}
  }
  function posePlan(starts,targets) {
    if(!(starts instanceof Map)||!(targets instanceof Map)||!targets.size||starts.size!==targets.size)throw new Error('联动起点与终点不匹配');
    const distances=new Map([...targets].map(([id,p])=>{
      C.integer(id,0,253,'ID');C.integer(p,0,4095,'联动终点');C.integer(starts.get(id),0,4095,'联动起点');
      return [id,Math.abs(p-starts.get(id))];
    }));
    const seconds=Math.max(...distances.values())/POLICY.speed;
    return {seconds,speeds:new Map([...distances].map(([id,d])=>[id,seconds?Math.max(1,Math.min(POLICY.speed,Math.ceil(d/seconds))):1]))};
  }
  class Controller {
    constructor(changed = () => {}, options = {}) {
      this.changed=changed; this.options=options; this.bus=null; this.states=new Map();
      this.busy=false; this.epoch=0; this.operation=null; this.cancelled=false; this.ready=false;
      this.phase='idle';this.motionFault='';this.pendingRestores=new Map();this.lastMotionReport=null;this.observation=null;this.telemetryId=null;this.warnings=new Map();this.observedWindows=new Map();
      this.message='请连接机器头，读取舵机ID和物理限位。';
    }
    note(message) { this.message=message; this.changed(); }
    get warningText(){return [...this.warnings.values()].map(w=>w.text).join('\n');}
    clearWarnings(){this.warnings.clear();this.observedWindows.clear();}
    offsetWarning(state,target=state.goal,report=null) {
      const id=state.id,counts=Math.abs(target-state.position),previous=this.warnings.get(id);
      if(!Number.isInteger(target)||target<0||target>4095||counts<=POLICY.warningThreshold) {
        if(this.warnings.delete(id))this.changed();return;
      }
      if(previous?.target===target&&previous.counts===counts)return;
      const warning={id,target,position:state.position,counts,text:`舵机ID${id}位置有${counts}偏差！`};
      this.warnings.set(id,warning);
      if(report){report.warnings??=[];report.warnings.push(warning);if(report.warnings.length>400)report.warnings.shift();}
      this.changed();
    }
    stableWarnings(states,report=null) {for(const s of states.values())this.offsetWarning(s,s.goal,report);}
    valid(token) { return () => token===this.epoch && this.bus?.opened && !this.bus.broken; }
    health(s, position=true) {
      const label=s?`ID${s.id}`:'未知舵机',reject=message=>{const e=new Error(message);e.servoState=s?{...s}:null;throw e;};
      if(!s)reject('没有读到舵机状态，请检查连接');
      if(s.error)reject(s.error);
      const invalid=[];
      if(s.deviceId!==s.id)invalid.push(`回读ID=${s.deviceId}（应为${s.id}）`);
      // Same verified SMS/STS model codes as runtime/startup.py; no ID-to-model assumptions.
      if(![521,10760,11272].includes(s.model))invalid.push(`型号=${s.model}（未支持）`);
      if(s.mode!==0)invalid.push(`位置模式=${s.mode}（应为0）`);
      if(invalid.length)reject(`${label}状态核验未通过：${invalid.join('；')}；请检查连接和舵机设置`);
      if (!(s.min>=0 && s.min<s.max && s.max<=4095) || ![0,1].includes(s.torque))reject(`${label}物理限位或扭矩状态无效`);
      if (s.status || s.temperature>s.maxTemperature || s.voltage<s.minVoltage || s.voltage>s.maxVoltage)reject(`${label}报警或温度／电压异常：状态=${s.status}，温度=${s.temperature}℃，电压原始值=${s.voltage}`);
      if (!Number.isInteger(s.position)||s.position<0||s.position>4095)reject(`${label}编码器读数无效：${s.position}`);
      return s;
    }
    async connect(port) {
      await this.disconnect(); this.states.clear();this.clearWarnings(); this.ready=false; this.busy=true; const token=++this.epoch;
      this.bus=new I.Bus(port,{...this.options,onFault:e=>{this.cancelOutput?.();this.epoch++;this.ready=false;this.cancelled=true;this.phase='fault';this.note(`串口异常：${e.message}，请重新连接`);}});
      try {
        await this.bus.open(); const permit=this.valid(token), found=[];
        for (const id of C.IDS) {
          if (await this.bus.probe(id,permit)) found.push(id);
          this.note(`正在查找舵机 ${id}/253，已找到${found.length}个…`);
        }
        // Drain late PING responses before switching to data reads.
        await sleep(this.options.probeTimeoutMs ?? 40);
        if (!found.length) throw new Error('未找到舵机，请检查供电、USB和厂家工具中的1Mbps设置');
        for (const id of found) {
          const s=await this.bus.snapshot(id,permit);
          try { this.health(s,false); this.states.set(id,s); }
          catch(e) { this.states.set(id,{...s,error:e.message}); }
          this.note(`正在读取物理限位 ${this.states.size}/${found.length}…`);
        }
        this.ready=[...this.states.values()].some(s=>!s.error);
        this.motionFault='';this.phase='idle';
        this.note(`已读取${this.states.size}个舵机；连接只读，没有发送运动指令。`);
      } catch(e) {
        this.ready=false;this.epoch++;
        // A failed discovery must release the port before another attempt.
        // No goals or torque commands have been sent at this stage.
        if(this.bus){await this.bus.close();this.bus=null;}
        this.note(`连接未完成：${e.message}`);throw e;
      } finally { this.busy=false;this.changed(); }
    }
    async feedback(id,permit,position=true,notify=true) {
      const cached=this.states.get(id),refresh=id===this.telemetryId&&performance.now()-(cached?.configStamp??-Infinity)>=1000;
      const s=refresh?await this.bus.snapshot(id,permit):{...cached,...await this.bus.feedback(id,permit)};
      this.health(s,position);this.states.set(id,s);if(notify)this.changed();return s;
    }
    observe(id) {
      if(this.busy||this.observation||!this.bus?.opened||this.bus.broken||!this.states.has(id))return Promise.resolve(null);
      const token=this.epoch,valid=this.valid(token),permit=()=>valid()&&!this.busy;
      const work=Promise.resolve().then(async()=>{
        try{
          if(!permit())return null;
          const sample=await this.bus.snapshot(id,permit);
          if(!permit())return null;
          try{this.health(sample,false);}catch(e){sample.error=e.message;}
          if(!sample.error) {
            let observed=this.observedWindows.get(id);
            if(!observed||observed.target!==sample.goal){observed=new ArrivalWindow(sample.goal);this.observedWindows.set(id,observed);this.warnings.delete(id);}
            if(observed.push(sample.position,sample.stamp))this.offsetWarning(sample);
          }
          this.states.set(id,sample);this.changed();return sample;
        }catch(e){if(e instanceof I.Cancelled)return null;throw e;}
      }).finally(()=>{if(this.observation===work)this.observation=null;});this.observation=work;return work;
    }
    rememberSpeed(s,temporarySpeed) {
      let records=this.pendingRestores.get(this.bus.port);if(!records){records=new Map();this.pendingRestores.set(this.bus.port,records);}
      const pending=records.get(s.id),identity=pending&&pending.model===s.model&&pending.min===s.min&&pending.max===s.max;
      if(identity&&pending.acceleration!==undefined&&!new Set([pending.acceleration,...(pending.temporaryAccelerations??[])]).has(s.acceleration))throw new Error(`ID${s.id}加速度与待恢复记录不一致，请检查参数后重连`);
      const same=identity&&(s.speed===pending.temporarySpeed||pending.temporarySpeeds?.includes(s.speed)||(pending.acceleration!==undefined&&s.speed===pending.speed));
      if(identity&&pending.acceleration!==undefined&&!same)throw new Error(`ID${s.id}速度与待恢复记录不一致，请检查参数后重连`);
      const owner={id:s.id,speed:same?pending.speed:s.speed,temporarySpeed,temporarySpeeds:[temporarySpeed],model:s.model,min:s.min,max:s.max};
      if(same&&pending.acceleration!==undefined){owner.acceleration=pending.acceleration;owner.temporaryAccelerations=[...(pending.temporaryAccelerations??[])];this.bus.originalAccelerations.set(s.id,owner.acceleration);}
      records.set(s.id,owner);this.bus.originalSpeeds.set(s.id,owner.speed);return owner;
    }
    async restoreOwner(owner,permit) {
      if(owner.acceleration!==undefined){await this.bus.restoreAcceleration(owner.id,owner.acceleration,permit);this.states.set(owner.id,{...this.states.get(owner.id),acceleration:owner.acceleration});}
      await this.bus.restoreSpeed(owner.id,owner.speed,permit);
    }
    preview(id,getTarget,held,action={}) {
      if (!(action.trusted || this.bus?.simulated)) return Promise.reject(new Error('请直接拖动滑杆或输入端点后按回车'));
      if(action.liveTarget&&action.continuous)return Promise.reject(new Error('拖动与往返演示不能同时执行'));
      if (this.busy || !this.ready) return Promise.reject(new Error(this.motionFault||'请先连接并读完物理限位'));
      this.clearWarnings();this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
      const work=this.runPreview(id,getTarget,held,token,action).finally(()=>{this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
      this.operation=work;return work;
    }
    async waitForStop(id,permit,target=null) {
      const started=performance.now(),settled=new SettledGroup([id]);
      while(performance.now()-started<POLICY.settleTimeoutMs) {
        if(!permit())throw new I.Cancelled('旧请求已撤销');
        const s=await this.feedback(id,permit);
        this.bus.event('settle_sample',{id,position:s.position,moving:s.moving,measured_speed_raw:s.measuredSpeedRaw,elapsed_ms:Math.round(performance.now()-started)});
        if(performance.now()-started>=POLICY.settleTimeoutMs)break;
        if(settled.push(new Map([[id,s]])))return s;
        await sleep(POLICY.settleIntervalMs);
      }
      throw new Error(`ID${id}仍未确认停稳`);
    }
    async runPreview(id,getTarget,held,token,action) {
      const valid=this.valid(token), permit=()=>valid()&&!this.cancelled&&held(),speed=action.liveTarget?POLICY.endpointSpeed:POLICY.speed;let owner=null,failure=null,completed=false,auth=null;
      const report={schema:'yinao-motion-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,id,createdAt:new Date().toISOString(),source:this.bus.simulated?'demo':'serial',mode:action.liveTarget?'endpoint':action.continuous?'cycle':'once',speed,endpoint:null,start:action.continuous?C.NEUTRAL:null,samples:[],commands:[],arrivals:[],atEndpoint:false,beforeStop:null,cleanup:null,outcome:'preparing'};
      this.lastMotionReport=report;
      const startedAt=performance.now(),elapsed=()=>Math.round(performance.now()-startedAt);
      const boundedPush=(list,item)=>{list.push(item);if(list.length>400)list.shift();};
      let lastGoal=null,lastSample=null;
      const sample=(state,target)=>{lastSample={elapsedMs:elapsed(),position:state.position,target,lastCommand:lastGoal,remaining:Math.abs(target-state.position),moving:state.moving,measuredSpeedRaw:state.measuredSpeedRaw,loadRaw:state.load,loadMagnitude:state.load&1023,status:state.status,voltage:state.voltage,temperature:state.temperature};boundedPush(report.samples,lastSample);};
      const command=async(position,stage,permission)=>{
        const commandSpeed=stage==='stop_hold'?POLICY.speed:speed;
        const record={elapsedMs:elapsed(),position,speed:commandSpeed,stage,readbackConfirmed:false};boundedPush(report.commands,record);
        await this.bus.goal(id,position,commandSpeed,permission,stage==='stop_hold'?null:auth);record.readbackConfirmed=true;lastGoal=position;
        this.states.set(id,{...this.states.get(id),goal:position,speed:commandSpeed});this.changed();
      };
      try {
        const s=await this.bus.snapshot(id,permit);this.health(s);this.states.set(id,s);
        report.initial={...s};
        if(!s.fineSpeed)throw new Error(`ID${id}速度设置未经确认，请先用厂家工具检查`);
        await sleep(60);const second=await this.feedback(id,permit);
        if (s.moving || second.moving || s.measuredSpeedRaw || second.measuredSpeedRaw || Math.abs(s.position-second.position)>POLICY.arrivalChange) throw new Error(`ID${id}还在移动，请稍后再试`);
        const end=C.integer(getTarget(),s.min,s.max,'表情位置'),start=action.continuous?C.integer(C.NEUTRAL,s.min,s.max,'固定中位'):second.position;
        report.endpoint=end;report.start=start;
        if(action.continuous&&start===end)throw new Error('试摆起点与表情位置相同，请调整后再开始');
        if (!permit()) throw new I.Cancelled('试摆已取消');
        if(action.liveTarget)auth=this.bus.beginStream([id],speed,permit);
        owner=this.rememberSpeed(s,speed);if(!owner.temporarySpeeds.includes(POLICY.speed))owner.temporarySpeeds.push(POLICY.speed);
        report.originalSpeed=owner.speed;
        if (s.torque===0){await command(Math.max(s.min,Math.min(s.max,second.position)),'prime',permit);await this.bus.torque(id,1,permit);}
        let target=action.continuous?start:action.liveTarget?C.integer(getTarget(),s.min,s.max,'表情位置'):end;
        if(action.liveTarget)report.endpoint=target;
        await command(target,'endpoint',permit);
        let arrival=new ArrivalWindow(target),pauseUntil=null,settled=new SettledGroup([id]);
        this.phase='moving';this.note(action.continuous?`ID${id}往返摆动中，点击停止摆动结束。`:`ID${id}正在前往目标；可拖动滑杆调整，或点击顶部停止。`);
        report.outcome='moving';
        while (permit()) {
          if(action.liveTarget) {
            // One latest value, no queue of pointer events or intermediate goals.
            const latest=C.integer(getTarget(),s.min,s.max,'表情位置');
            if(latest!==target) {
              target=latest;report.endpoint=target;await command(target,'endpoint',permit);
              arrival=new ArrivalWindow(target);settled=new SettledGroup([id]);pauseUntil=null;report.atEndpoint=false;this.warnings.delete(id);
            }
          }
          const state=await this.feedback(id,permit);C.integer(target,state.min,state.max,'端点');
          sample(state,target);
          {
            const atEndpoint=arrival.push(state.position,state.stamp),allStopped=settled.push(new Map([[id,state]]));
            if(atEndpoint)this.offsetWarning(state,target,report);
            if(atEndpoint&&!report.atEndpoint) {
              report.atEndpoint=true;
              boundedPush(report.arrivals,{elapsedMs:elapsed(),target,positions:[...arrival.positions],times:[...arrival.times]});
              if(action.continuous){pauseUntil=performance.now()+POLICY.endpointPauseMs;this.note(`ID${id}已到位，停留1秒后折返。`);}
              else this.note(`ID${id}位置已稳定，正在确认停稳。`);
            } else if(!atEndpoint&&report.atEndpoint) {
              report.atEndpoint=false;pauseUntil=null;this.note(`ID${id}运动中，目标${target}，当前${state.position}。`);
            }
            if(!action.continuous&&atEndpoint&&allStopped&&(!action.liveTarget||(action.released?.()!==false&&getTarget()===target))){completed=true;break;}
            if(atEndpoint&&pauseUntil!==null&&performance.now()>=pauseUntil) {
              if(!permit())break;
              target=target===start?end:start;await command(target,'endpoint',permit);
              arrival=new ArrivalWindow(target);pauseUntil=null;report.atEndpoint=false;this.warnings.delete(id);
              this.note(`ID${id}往返摆动中，目标${target}。`);
            }
          }
          await sleep(POLICY.pollMs);
        }
      } catch(e) {
        if (!(e instanceof I.Cancelled)) { failure=e;this.note(e.message); }
      } finally {
        this.bus.endStream(auth);
        // Capture the failure evidence BEFORE the stop hold replaces the goal.
        report.beforeStop=lastSample?{...lastSample}:null;report.lastCommandBeforeStop=lastGoal;report.error=failure?.message??null;
        if (owner && valid()) {
          this.phase='stopping';this.note(completed?`ID${id}已到位，正在恢复原速度。`:`ID${id}正在停止，请稍候。`);
          report.cleanup={stopped:false,speedRestored:false,originalSpeed:owner.speed,keptEndpoint:completed};
          try {
            if(completed){report.cleanup.stopped=true;report.cleanup.position=lastSample.position;}
            else {
              const s=await this.feedback(id,valid),holdGoal=Math.max(s.min,Math.min(s.max,s.position));await command(holdGoal,'stop_hold',valid);
              const stopped=await this.waitForStop(id,valid);
              Object.assign(report.cleanup,{stopped:true,position:stopped.position,holdGoal});
            }
            await this.restoreOwner(owner,valid);
            report.cleanup.speedRestored=true;
            this.pendingRestores.get(this.bus.port)?.delete(id);this.motionFault='';
            this.note(completed?`ID${id}运动完成，保持表情位置；原速度已恢复。`:`ID${id}已停止，原速度已恢复。`);
          } catch(e) {
            report.cleanup.error=e.message;
            this.ready=false;this.phase='fault';this.motionFault=`ID${id}停止／恢复速度未确认：${e.message}；原速度${owner.speed}，请检查后重连`;
            failure=new Error(failure?`${failure.message}；${this.motionFault}`:this.motionFault);this.note(this.motionFault);
          }
        }
      }
      report.outcome=failure?'failed':completed?'reached':'cancelled';report.finishedAt=new Date().toISOString();
      if(failure){report.error=failure.message;failure.motionReport=report;if(owner){this.ready=false;this.phase='fault';if(!this.motionFault)this.motionFault=`ID${id}运动未完成：${failure.message}；请检查后重连`;this.note(this.motionFault);}throw failure;}
    }
    pose(entries,held,action={}) {
      if(!(action.trusted||this.bus?.simulated))return Promise.reject(new Error('请直接点击联动按钮'));
      if(this.busy||!this.ready)return Promise.reject(new Error(this.motionFault||'请先连接并读完物理限位'));
      this.clearWarnings();this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
      const work=this.runPose(entries,held,token,action).finally(()=>{this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
      this.operation=work;return work;
    }
    async groupFeedback(ids,permit) {
      const states=new Map();for(const id of ids)states.set(id,await this.feedback(id,permit,true,false));this.changed();return states;
    }
    async runPose(entries,held,token,action) {
      const valid=this.valid(token),permit=()=>valid()&&!this.cancelled&&held(),owners=new Map();
      let failure=null,taken=false,completed=false,ids=[],lastSample=null;
      const report={schema:'yinao-motion-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,createdAt:new Date().toISOString(),source:this.bus.simulated?'demo':'serial',mode:action.continuous?'pose_cycle':'pose_once',speedCap:POLICY.speed,samples:[],commands:[],arrivals:[],atEndpoint:false,outcome:'preparing',cleanup:null};
      this.lastMotionReport=report;
      const started=performance.now(),elapsed=()=>Math.round(performance.now()-started),positions=states=>new Map([...states].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))]));
      const add=(list,item)=>{list.push(item);if(list.length>400)list.shift();};
      const command=async(targets,stage,permission,starts=null)=>{
        const plan=starts?posePlan(starts,targets):{seconds:null,speeds:new Map([...targets.keys()].map(id=>[id,POLICY.speed]))};
        const record={elapsedMs:elapsed(),stage,targets:[...targets],speeds:[...plan.speeds],nominalSeconds:plan.seconds,readbackConfirmed:false};add(report.commands,record);
        for(const [id,speed] of plan.speeds)owners.get(id).temporarySpeed=speed;
        taken=true;await this.bus.goals(targets,plan.speeds,permission);record.readbackConfirmed=true;
        for(const [id,goal] of targets)this.states.set(id,{...this.states.get(id),goal,speed:plan.speeds.get(id)});
        this.changed();
      };
      try {
        if(!Array.isArray(entries)||!entries.length)throw new Error('请先为当前表情勾选舵机并设置位置');
        if(entries.length>I.MAX_SYNC_AXES)throw new Error(`当前同步报文最多支持${I.MAX_SYNC_AXES}个舵机，请分组选取`);
        const endpoints=new Map();
        for(const p of entries){C.integer(p.id,0,253,'ID');C.integer(p.position,0,4095,'表情位置');if(endpoints.has(p.id))throw new Error('联动舵机ID重复');endpoints.set(p.id,p.position);}
        ids=[...endpoints.keys()].sort((a,b)=>a-b);report.ids=ids;report.endpoints=[...endpoints];
        if(action.continuous&&[...endpoints.values()].every(p=>p===C.NEUTRAL))throw new Error('所有端点都是2047，无需往返摆动');
        this.note('正在核对联动舵机，请稍候。');
        const snapshots=new Map();
        for(const id of ids) {
          if(!this.states.has(id))throw new Error(`ID${id}未连接，不能联动`);
          const s=this.health(await this.bus.snapshot(id,permit));
          C.integer(C.NEUTRAL,s.min,s.max,`ID${id}中位`);C.integer(endpoints.get(id),s.min,s.max,`ID${id}表情位置`);
          if(!s.fineSpeed)throw new Error(`ID${id}速度设置未经确认，请先用厂家工具检查`);
          if(s.moving||s.measuredSpeedRaw)throw new Error(`ID${id}还在移动，请稍后再试`);
          this.states.set(id,s);snapshots.set(id,s);
        }
        await sleep(60);let states=await this.groupFeedback(ids,permit);
        for(const [id,s] of states)if(s.moving||s.measuredSpeedRaw||Math.abs(s.position-snapshots.get(id).position)>POLICY.arrivalChange)throw new Error(`ID${id}还未停稳，请稍后再试`);
        if(!permit())throw new I.Cancelled('联动已取消');
        report.initial=[...snapshots.values()];
        for(const s of snapshots.values())owners.set(s.id,this.rememberSpeed(s,POLICY.speed));
        report.originalSpeeds=[...owners].map(([id,o])=>[id,o.speed]);
        if([...states.values()].some(s=>s.torque===0)) {
          // Prime the entire selected group before enabling any disabled axis.
          await command(positions(states),'prime',permit);
          for(const [id,s] of states)if(s.torque===0)await this.bus.torque(id,1,permit);
        }
        const neutral=new Map(ids.map(id=>[id,C.NEUTRAL]));
        let target=neutral,stage='neutral',arrived=false,pauseUntil=null,arrival=new GroupArrival(target),settled=new SettledGroup(ids);
        await command(target,stage,permit,positions(states));
        this.phase='moving';this.note('联动准备：正在回到2047。');report.outcome='moving';
        while(permit()) {
          states=await this.groupFeedback(ids,permit);
          lastSample={elapsedMs:elapsed(),stage,axes:[...states].map(([id,s])=>({id,position:s.position,target:target.get(id),goal:s.goal,moving:s.moving,measuredSpeedRaw:s.measuredSpeedRaw,temperature:s.temperature,status:s.status,load:s.load}))};
          add(report.samples,lastSample);
          const allArrived=arrival.push(states),allStopped=settled.push(states);report.atEndpoint=allArrived;
          if(allArrived)this.stableWarnings(states,report);
          if(!allArrived){arrived=false;pauseUntil=null;}
          else {
            if(!arrived) {
              arrived=true;add(report.arrivals,{elapsedMs:elapsed(),stage,axes:arrival.snapshot()});
              if(stage==='expression'&&!action.continuous)this.note('全部舵机已到位，保持100%表情。');
              else {pauseUntil=performance.now()+(action.continuous?POLICY.endpointPauseMs:0);this.note(action.continuous?'全部舵机已到位，停留1秒后折返。':'中性位已到位，正在联动到表情位置。');}
            }
            if(stage==='expression'&&!action.continuous) {
              // Do not replace the 100% goals with encoder holds on success.
              // Faster original speeds are restored only after all axes settle.
              if(allStopped){completed=true;break;}
            }else if(pauseUntil!==null&&performance.now()>=pauseUntil&&permit()) {
              stage=stage==='neutral'?'expression':'neutral';target=stage==='neutral'?neutral:endpoints;
              await command(target,stage,permit,positions(states));
              arrival=new GroupArrival(target);settled=new SettledGroup(ids);pauseUntil=null;arrived=false;report.atEndpoint=false;
              this.warnings.clear();this.note(stage==='expression'?'联动运动中，正在前往100%表情。':'联动摆动中，正在回到2047。');
            }
          }
          await sleep(POLICY.pollMs);
        }
      }catch(e){if(!(e instanceof I.Cancelled))failure=e;}
      finally {
        report.beforeStop=lastSample;report.error=failure?.message??null;
        if(taken&&valid()) {
          this.phase='stopping';this.note(completed?'已保持最终表情，正在恢复原速度。':'正在停止全部联动舵机，请稍候。');
          report.cleanup={stopped:false,speedRestored:false,keptEndpoint:completed};
          try {
            if(!completed){const states=await this.groupFeedback(ids,valid);await command(positions(states),'stop_hold',valid);await this.groupStopped(ids,valid);}
            report.cleanup.stopped=true;
            for(const [id,o] of owners){await this.restoreOwner(o,valid);this.pendingRestores.get(this.bus.port)?.delete(id);}
            report.cleanup.speedRestored=true;this.motionFault='';
            this.note(completed?'联动完成，保持100%表情；原速度已恢复。':'联动已停止，保持当前位置；原速度已恢复。');
          }catch(e) {
            const remaining=[...owners].filter(([id])=>this.pendingRestores.get(this.bus.port)?.has(id)).map(([id,o])=>`ID${id}原速度${o.speed}`).join('、');
            report.cleanup.error=e.message;failure=new Error(`${failure?failure.message+'；':''}联动停止／恢复速度未确认：${e.message}；${remaining}；请检查后重连`);
          }
        }
      }
      report.outcome=failure?'failed':completed?'reached':'cancelled';report.finishedAt=new Date().toISOString();
      if(failure){report.error=failure.message;failure.motionReport=report;if(taken){this.ready=false;this.phase='fault';this.motionFault=failure.message;}this.note(failure.message);throw failure;}
    }
    home(held,action={}) {
      if(!(action.trusted||this.bus?.simulated))return Promise.reject(new Error('请直接点击回中位'));
      if(this.busy||!this.ready)return Promise.reject(new Error(this.motionFault||'请先连接并读完物理限位'));
      this.clearWarnings();this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
      const work=this.runHome(held,token).finally(()=>{this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
      this.operation=work;return work;
    }
    homeHealth(s) {
      this.health(s);C.integer(C.NEUTRAL,s.min,s.max,`ID${s.id}中位`);
      return s;
    }
    async homeFeedback(ids,permit) {
      const states=new Map();for(const id of ids)states.set(id,this.homeHealth(await this.feedback(id,permit,false)));return states;
    }
    async groupStopped(ids,permit,{home=false,target=null,measuredPassMs=0}={}) {
      const settled=new SettledGroup(ids),started=performance.now(),deadline=Math.max(POLICY.settleTimeoutMs+ids.length*150,(measuredPassMs>0?(POLICY.arrivalComparisons+2)*(measuredPassMs+POLICY.settleIntervalMs)+POLICY.settleTimeoutMs:0));
      while(performance.now()-started<deadline) {
        const states=home?await this.homeFeedback(ids,permit):await this.groupFeedback(ids,permit);
        if(settled.push(states)&&performance.now()-started<deadline)return states;
        await sleep(POLICY.settleIntervalMs);
      }
      const pending=settled.pending();throw new Error(`${home?'回中':'联动'}停稳未确认：${(pending.length?pending:ids).map(id=>`ID${id}`).join('、')}`);
    }
    homeStopped(ids,permit,target=null){return this.groupStopped(ids,permit,{home:true,target});}
    async runHome(held,token) {
      const valid=this.valid(token),permit=()=>valid()&&!this.cancelled&&held(),owners=new Map();let failure=null,reached=false,taken=false;
      const ids=[...this.states.keys()].sort((a,b)=>a-b);
      const report={schema:'yinao-motion-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,mode:'home',createdAt:new Date().toISOString(),source:this.bus.simulated?'demo':'serial',ids,speed:HOME.speed,reference:'verified_endpoint',initial:[],commands:[],samples:[],arrivals:[],warnings:[],cleanup:null,outcome:'preparing'};
      this.lastMotionReport=report;
      const startedAt=performance.now(),elapsedMs=()=>Math.round(performance.now()-startedAt),add=(list,item)=>{list.push(item);if(list.length>400)list.shift();};
      let lastSample=null,lastGoals=null;
      const sample=states=>{
        lastSample={elapsedMs:elapsedMs(),axes:[...states].map(([id,s])=>({id,position:s.position,goal:s.goal,target:C.NEUTRAL,moving:s.moving,measuredSpeedRaw:s.measuredSpeedRaw,temperature:s.temperature,status:s.status,torqueLimit:s.torqueLimit}))};
        add(report.samples,lastSample);
      };
      const command=async(targets,stage,permission,feedback)=>{
        for(const [id,p] of targets){const s=this.states.get(id);C.integer(p,s.min,s.max,`ID${id}回中目标`);}
        const record={elapsedMs:elapsedMs(),stage,targets:[...targets],previousTargets:lastGoals?[...lastGoals]:null,feedback:feedback?[...feedback].map(([id,s])=>[id,s.position]):null,readbackConfirmed:false};add(report.commands,record);
        await this.bus.goals(targets,HOME.speed,permission);record.readbackConfirmed=true;lastGoals=new Map(targets);
        for(const [id,goal] of targets)this.states.set(id,{...this.states.get(id),goal,speed:HOME.speed});this.changed();
      };
      try {
        if(!ids.length)throw new Error('没有可回中的舵机');
        if(ids.length>I.MAX_SYNC_AXES)throw new Error(`当前同步报文最多支持${I.MAX_SYNC_AXES}个舵机，无法整组回中`);
        this.note('正在核对回中状态，请稍候。');
        const snapshots=new Map();
        for(const id of ids) {
          const raw=await this.bus.snapshot(id,permit);report.initial.push({...raw});const s=this.homeHealth(raw);
          if(!s.fineSpeed)throw new Error(`ID${id}速度设置不支持回中，请先用厂家工具检查`);
          if(s.moving||s.measuredSpeedRaw)throw new Error(`ID${id}还在移动，请稍后回中`);
          this.states.set(id,s);snapshots.set(id,s);
        }
        const states=await this.homeFeedback(ids,permit),start=new Map();
        for(const [id,s] of states) {
          if(s.moving||s.measuredSpeedRaw||Math.abs(s.position-snapshots.get(id).position)>POLICY.arrivalChange)throw new Error(`ID${id}还未停稳，请稍后回中`);
          start.set(id,Math.max(s.min,Math.min(s.max,s.position)));
        }
        if(!permit())throw new I.Cancelled('回中已取消');
        for(const s of snapshots.values())owners.set(s.id,this.rememberSpeed(s,HOME.speed));
        // Prime only when an axis needs enabling; never execute a stale goal.
        // Every new destination is sent once, then independently read back.
        // Every connected axis shares this packet, with no topology assumptions.
        report.originalSpeeds=[...owners].map(([id,o])=>[id,o.speed]);
        taken=true;
        if([...states.values()].some(s=>s.torque===0)) {
          await command(start,'prime',permit,states);
          for(const [id,s] of states)if(s.torque===0)await this.bus.torque(id,1,permit);
        }
        this.phase='moving';this.note('正在回中位，点击停止可结束。');
        const neutral=new Map(ids.map(id=>[id,C.NEUTRAL])),arrival=new GroupArrival(neutral),terminalSettled=new SettledGroup(ids);
        await command(neutral,'endpoint',permit,states);
        report.outcome='moving';
        while(permit()) {
          const current=await this.homeFeedback(ids,permit);
          sample(current);
          const stable=arrival.push(current),stopped=terminalSettled.push(current);
          if(stable) {
            this.stableWarnings(current,report);
            if(stopped){add(report.arrivals,{elapsedMs:elapsedMs(),axes:arrival.snapshot()});reached=true;break;}
          }
          await sleep(POLICY.pollMs);
        }
      } catch(e) {if(!(e instanceof I.Cancelled)){failure=e;report.failureDevice=e.servoState??null;report.failureTrace=this.bus.history.slice(-120);}}
      finally {
        report.beforeStop=lastSample;report.error=failure?.message??null;
        if(taken&&valid()) {
          this.phase='stopping';this.note('正在确认停稳，请稍候。');
          report.cleanup={stopped:false,speedRestored:false};
          try {
            const current=await this.homeFeedback(ids,valid);
            if(!reached)await command(new Map([...current].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))])),'stop_hold',valid,current);
            if(!reached)await this.homeStopped(ids,valid);
            report.cleanup.stopped=true;
            for(const [id,owner] of owners){await this.restoreOwner(owner,valid);this.pendingRestores.get(this.bus.port)?.delete(id);}
            report.cleanup.speedRestored=true;
            this.motionFault='';this.note(reached?'回中完成，反馈已稳定；原速度已恢复。':'回中已停止；原速度已恢复。');
          } catch(e) {
            report.cleanup.error=e.message;
            failure=new Error(`回中停止／恢复速度未确认：${e.message}；${[...owners].filter(([id])=>this.pendingRestores.get(this.bus.port)?.has(id)).map(([id,o])=>`ID${id}原速度${o.speed}`).join('、')}；请检查后重连`);
          }
        }
      }
      report.outcome=failure?'failed':reached?'reached':'cancelled';report.finishedAt=new Date().toISOString();
      if(failure){report.error=failure.message;failure.motionReport=report;if(taken){this.ready=false;this.phase='fault';this.motionFault=failure.message;}this.note(failure.message);throw failure;}
    }
    async stop() {
      this.cancelOutput?.();this.cancelled=true;
      if (this.operation) {if(this.phase!=='fault'){this.phase='stopping';this.note('正在停止，请稍候。');}await this.operation.catch(()=>{});}
      else if (this.busy) { this.epoch++;this.ready=false; }
    }
    async disconnect() {
      if (!this.bus) return;
      await this.stop();this.epoch++;const closed=await this.bus.close();this.bus=null;this.ready=false;
      this.note(closed.confirmed?'已断开；保持扭矩。':'已撤销新指令，串口关闭未确认，请检查USB。');
    }
  }
  globalThis.CalibratorMotion={Controller,POLICY,HOME,ArrivalWindow,GroupArrival,posePlan};
})();
