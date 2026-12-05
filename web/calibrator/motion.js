/* User-started endpoint motion and guarded neutral return; RAM writes only. */
(() => {
  'use strict';
  const C = CalibratorCore, I = CalibratorIO, sleep = ms => new Promise(r => setTimeout(r,ms));
  const POLICY=Object.freeze({speed:I.PREVIEW_SPEED,pollMs:20,arrivalTolerance:30,arrivalSamples:3,arrivalChange:10,settleTimeoutMs:1500,settleIntervalMs:90,settleSamples:3,settleSpread:2,endpointPauseMs:1000});
  const HOME=Object.freeze({speed:60,maxSegmentSeconds:.1,excluded:Object.freeze([9,24]),nearNeutralTolerance:5,realignMaxCounts:30});
  class ArrivalWindow {
    constructor(target){this.target=target;this.positions=[];}
    push(position) {
      if(Math.abs(position-this.target)>POLICY.arrivalTolerance){this.positions=[];return false;}
      if(this.positions.length&&Math.abs(position-this.positions.at(-1))>POLICY.arrivalChange)this.positions=[];
      this.positions.push(position);if(this.positions.length>POLICY.arrivalSamples)this.positions.shift();
      return this.positions.length===POLICY.arrivalSamples;
    }
  }
  class GroupArrival {
    constructor(targets){this.windows=new Map([...targets].map(([id,target])=>[id,new ArrivalWindow(target)]));}
    push(states) {
      // Update every axis, even while an earlier axis is not yet qualified.
      const results=[...this.windows].map(([id,window])=>window.push(states.get(id).position));
      return results.every(Boolean);
    }
    snapshot(){return [...this.windows].map(([id,w])=>({id,target:w.target,positions:[...w.positions]}));}
  }
  class SettledGroup {
    constructor(ids){this.positions=new Map(ids.map(id=>[id,[]]));}
    push(states,target=null) {
      let settled=true;
      for(const [id,points] of this.positions) {
        const s=states.get(id);
        if(s.moving===0&&s.measuredSpeedRaw===0&&(target===null||Math.abs(s.position-target)<=(s.positionTolerance??1))) {
          points.push(s.position);if(points.length>POLICY.settleSamples)points.shift();
        }else points.length=0;
        if(points.length<POLICY.settleSamples||Math.max(...points)-Math.min(...points)>POLICY.settleSpread)settled=false;
      }
      return settled;
    }
    pending(){return [...this.positions].filter(([,p])=>p.length<POLICY.settleSamples||Math.max(...p)-Math.min(...p)>POLICY.settleSpread).map(([id])=>id);}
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
  // Same common-duration quintic used by runtime/homing.py; endpoint mapping
  // remains authoritative in Python and is not reimplemented here.
  function homePath(start) {
    const duration=Math.max(1,1.875*Math.max(...[...start.values()].map(p=>Math.abs(C.NEUTRAL-p)))/HOME.speed);
    return {duration,at:elapsed=>{const u=Math.max(0,Math.min(1,elapsed/duration)),blend=u*u*u*(10+u*(-15+6*u));return new Map([...start].map(([id,p])=>[id,Math.round(p+(C.NEUTRAL-p)*blend)]));}};
  }
  class Controller {
    constructor(changed = () => {}, options = {}) {
      this.changed=changed; this.options=options; this.bus=null; this.states=new Map();
      this.busy=false; this.epoch=0; this.operation=null; this.cancelled=false; this.ready=false;
      this.phase='idle';this.motionFault='';this.pendingRestores=new Map();this.lastMotionReport=null;this.observation=null;this.telemetryId=null;
      this.message='请连接机器头，读取舵机ID和物理限位。';
    }
    note(message) { this.message=message; this.changed(); }
    valid(token) { return () => token===this.epoch && this.bus?.opened && !this.bus.broken; }
    health(s, position=true) {
      const label=s?`ID${s.id}`:'未知舵机',reject=message=>{const e=new Error(message);e.servoState=s?{...s}:null;throw e;};
      if(!s)reject('没有读到舵机状态，请检查连接');
      if(s.error)reject(s.error);
      const invalid=[];
      if(s.deviceId!==s.id)invalid.push(`回读ID=${s.deviceId}（应为${s.id}）`);
      if(![521,10760].includes(s.model))invalid.push(`型号=${s.model}（未支持）`);
      if(s.mode!==0)invalid.push(`位置模式=${s.mode}（应为0）`);
      if(invalid.length)reject(`${label}状态核验未通过：${invalid.join('；')}；请检查连接和舵机设置`);
      if (!(s.min>=0 && s.min<s.max && s.max<=4095) || ![0,1].includes(s.torque))reject(`${label}物理限位或扭矩状态无效`);
      if (s.status || s.temperature>s.maxTemperature || s.voltage<s.minVoltage || s.voltage>s.maxVoltage)reject(`${label}报警或温度／电压异常：状态=${s.status}，温度=${s.temperature}℃，电压原始值=${s.voltage}`);
      if (position && (s.position<s.min || s.position>s.max))reject(`${label}当前位置在物理限位外，请先用厂家工具恢复`);
      return s;
    }
    async connect(port) {
      await this.disconnect(); this.states.clear(); this.ready=false; this.busy=true; const token=++this.epoch;
      this.bus=new I.Bus(port,{...this.options,onFault:e=>{this.epoch++;this.ready=false;this.cancelled=true;this.phase='fault';this.note(`串口异常：${e.message}，请重新连接`);}});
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
          this.states.set(id,sample);this.changed();return sample;
        }catch(e){if(e instanceof I.Cancelled)return null;throw e;}
      }).finally(()=>{if(this.observation===work)this.observation=null;});this.observation=work;return work;
    }
    rememberSpeed(s,temporarySpeed) {
      let records=this.pendingRestores.get(this.bus.port);if(!records){records=new Map();this.pendingRestores.set(this.bus.port,records);}
      const pending=records.get(s.id),same=pending&&pending.model===s.model&&pending.min===s.min&&pending.max===s.max&&s.speed===pending.temporarySpeed;
      const owner={id:s.id,speed:same?pending.speed:s.speed,temporarySpeed,model:s.model,min:s.min,max:s.max};
      records.set(s.id,owner);this.bus.originalSpeeds.set(s.id,owner.speed);return owner;
    }
    preview(id,getTarget,held,action={}) {
      if (!(action.trusted || this.bus?.simulated)) return Promise.reject(new Error('请直接点击运动按钮'));
      if (this.busy || !this.ready) return Promise.reject(new Error(this.motionFault||'请先连接并读完物理限位'));
      if (C.NECK.has(id)) return Promise.reject(new Error('颈部为耦合机构，不支持单轴运动；可在综合表情库同时选择ID32、33、34联动'));
      this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
      const work=this.runPreview(id,getTarget,held,token,action).finally(()=>{this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
      this.operation=work;return work;
    }
    async waitForStop(id,permit,target=null) {
      const started=performance.now(),positions=[];
      while(performance.now()-started<POLICY.settleTimeoutMs) {
        if(!permit())throw new I.Cancelled('旧请求已撤销');
        const s=await this.feedback(id,permit);
        this.bus.event('settle_sample',{id,position:s.position,moving:s.moving,measured_speed_raw:s.measuredSpeedRaw,elapsed_ms:Math.round(performance.now()-started)});
        if(performance.now()-started>=POLICY.settleTimeoutMs)break;
        if(s.moving===0&&s.measuredSpeedRaw===0&&(target===null||Math.abs(s.position-target)<=(s.positionTolerance??1))) {
          positions.push(s.position);if(positions.length>POLICY.settleSamples)positions.shift();
          if(positions.length===POLICY.settleSamples&&Math.max(...positions)-Math.min(...positions)<=POLICY.settleSpread)return s;
        } else positions.length=0;
        await sleep(POLICY.settleIntervalMs);
      }
      throw new Error(`ID${id}仍未确认停稳`);
    }
    async runPreview(id,getTarget,held,token,action) {
      const valid=this.valid(token), permit=()=>valid()&&!this.cancelled&&held();let owner=null,failure=null;
      const report={schema:'yinao-motion-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,id,createdAt:new Date().toISOString(),source:this.bus.simulated?'demo':'serial',mode:action.continuous?'cycle':'once',speed:POLICY.speed,endpoint:null,start:action.continuous?C.NEUTRAL:null,samples:[],commands:[],arrivals:[],atEndpoint:false,beforeStop:null,cleanup:null,outcome:'preparing'};
      this.lastMotionReport=report;
      const startedAt=performance.now(),elapsed=()=>Math.round(performance.now()-startedAt);
      const boundedPush=(list,item)=>{list.push(item);if(list.length>400)list.shift();};
      let lastGoal=null,lastSample=null;
      const sample=(state,target)=>{lastSample={elapsedMs:elapsed(),position:state.position,target,lastCommand:lastGoal,remaining:Math.abs(target-state.position),moving:state.moving,measuredSpeedRaw:state.measuredSpeedRaw,loadRaw:state.load,loadMagnitude:state.load&1023,status:state.status,voltage:state.voltage,temperature:state.temperature};boundedPush(report.samples,lastSample);};
      const command=async(position,stage,permission)=>{
        const record={elapsedMs:elapsed(),position,speed:POLICY.speed,stage,readbackConfirmed:false};boundedPush(report.commands,record);
        await this.bus.goal(id,position,POLICY.speed,permission);record.readbackConfirmed=true;lastGoal=position;
        this.states.set(id,{...this.states.get(id),goal:position,speed:POLICY.speed});this.changed();
      };
      try {
        const s=await this.bus.snapshot(id,permit);this.health(s);this.states.set(id,s);
        report.initial={...s};
        if(!s.fineSpeed)throw new Error(`ID${id}速度设置未经确认，请先用厂家工具检查`);
        await sleep(60);const second=await this.feedback(id,permit);
        if (s.moving || second.moving || s.measuredSpeedRaw || second.measuredSpeedRaw || Math.abs(s.position-second.position)>3) throw new Error(`ID${id}还在移动，请稍后再试`);
        const end=C.integer(getTarget(),s.min,s.max,'表情位置'),start=action.continuous?C.integer(C.NEUTRAL,s.min,s.max,'固定中位'):second.position;
        report.endpoint=end;report.start=start;
        if(action.continuous&&start===end)throw new Error('试摆起点与表情位置相同，请调整后再开始');
        if (!permit()) throw new I.Cancelled('试摆已取消');
        owner=this.rememberSpeed(s,POLICY.speed);
        report.originalSpeed=owner.speed;
        if (s.torque===0){await command(second.position,'prime',permit);await this.bus.torque(id,1,permit);}
        let target=action.continuous?start:end;
        await command(target,'endpoint',permit);
        let arrival=new ArrivalWindow(target),pauseUntil=null;
        this.phase='moving';this.note(action.continuous?`ID${id}往返摆动中，点击停止摆动结束。`:`ID${id}点控中，未到位时可点击停止结束。`);
        report.outcome='moving';
        while (permit()) {
          const state=await this.feedback(id,permit);C.integer(target,state.min,state.max,'端点');
          sample(state,target);
          if(pauseUntil!==null) {
            if(performance.now()>=pauseUntil) {
              if(!permit())break;
              target=target===start?end:start;await command(target,'endpoint',permit);
              arrival=new ArrivalWindow(target);pauseUntil=null;report.atEndpoint=false;
              this.note(`ID${id}往返摆动中，目标${target}。`);
            }
          } else {
            const atEndpoint=arrival.push(state.position);
            if(atEndpoint&&!report.atEndpoint) {
              report.atEndpoint=true;
              boundedPush(report.arrivals,{elapsedMs:elapsed(),target,positions:[...arrival.positions]});
              if(action.continuous){pauseUntil=performance.now()+POLICY.endpointPauseMs;this.note(`ID${id}已到位，停留1秒后折返。`);}
              else this.note(`ID${id}已到位，继续显示反馈；点击停止保持当前位置。`);
            } else if(!atEndpoint&&!action.continuous&&report.atEndpoint) {
              report.atEndpoint=false;this.note(`ID${id}点控中，目标${target}，当前${state.position}。`);
            }
          }
          await sleep(POLICY.pollMs);
        }
      } catch(e) {
        if (!(e instanceof I.Cancelled)) { failure=e;this.note(e.message); }
      } finally {
        // Capture the failure evidence BEFORE the stop hold replaces the goal.
        report.beforeStop=lastSample?{...lastSample}:null;report.lastCommandBeforeStop=lastGoal;report.error=failure?.message??null;
        if (owner && valid()) {
          this.phase='stopping';this.note(`ID${id}正在停止，请稍候。`);
          report.cleanup={stopped:false,speedRestored:false,originalSpeed:owner.speed};
          try {
            const s=await this.feedback(id,valid);await command(s.position,'stop_hold',valid);
            const stopped=await this.waitForStop(id,valid);
            Object.assign(report.cleanup,{stopped:true,position:stopped.position,holdGoal:s.position});
            await this.bus.restoreSpeed(id,owner.speed,valid);
            report.cleanup.speedRestored=true;
            this.pendingRestores.get(this.bus.port)?.delete(id);this.motionFault='';
            this.note(`ID${id}已停止，原速度已恢复。`);
          } catch(e) {
            report.cleanup.error=e.message;
            this.ready=false;this.phase='fault';this.motionFault=`ID${id}停止／恢复速度未确认：${e.message}；原速度${owner.speed}，请检查后重连`;
            failure=new Error(failure?`${failure.message}；${this.motionFault}`:this.motionFault);this.note(this.motionFault);
          }
        }
      }
      report.outcome=failure?'failed':(!action.continuous&&report.atEndpoint)?'reached':'cancelled';report.finishedAt=new Date().toISOString();
      if(failure){report.error=failure.message;failure.motionReport=report;if(owner){this.ready=false;this.phase='fault';if(!this.motionFault)this.motionFault=`ID${id}运动未完成：${failure.message}；请检查后重连`;this.note(this.motionFault);}throw failure;}
    }
    pose(entries,held,action={}) {
      if(!(action.trusted||this.bus?.simulated))return Promise.reject(new Error('请直接点击联动按钮'));
      if(this.busy||!this.ready)return Promise.reject(new Error(this.motionFault||'请先连接并读完物理限位'));
      this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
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
      const started=performance.now(),elapsed=()=>Math.round(performance.now()-started),positions=states=>new Map([...states].map(([id,s])=>[id,s.position]));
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
        if(!Array.isArray(entries)||!entries.length||entries.length>35)throw new Error('请先为当前表情勾选舵机并设置位置');
        const endpoints=new Map();
        for(const p of entries){C.integer(p.id,0,253,'ID');C.integer(p.position,0,4095,'表情位置');if(endpoints.has(p.id))throw new Error('联动舵机ID重复');endpoints.set(p.id,p.position);}
        ids=[...endpoints.keys()].sort((a,b)=>a-b);report.ids=ids;report.endpoints=[...endpoints];
        const neck=ids.filter(id=>C.NECK.has(id));
        if(neck.length&&neck.length!==C.NECK.size)throw new Error('颈部联动需要同时勾选ID32、33、34');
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
        for(const [id,s] of states)if(s.moving||s.measuredSpeedRaw||Math.abs(s.position-snapshots.get(id).position)>3)throw new Error(`ID${id}还未停稳，请稍后再试`);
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
        let target=neutral,stage='neutral',arrived=false,pauseUntil=null,arrival=new GroupArrival(target),settled=new SettledGroup(ids),nextSettleAt=0;
        await command(target,stage,permit,positions(states));
        this.phase='moving';this.note('联动准备：正在回到2047。');report.outcome='moving';
        while(permit()) {
          states=await this.groupFeedback(ids,permit);
          lastSample={elapsedMs:elapsed(),stage,axes:[...states].map(([id,s])=>({id,position:s.position,target:target.get(id),goal:s.goal,moving:s.moving,measuredSpeedRaw:s.measuredSpeedRaw,temperature:s.temperature,status:s.status,load:s.load}))};
          add(report.samples,lastSample);
          const allArrived=arrival.push(states);report.atEndpoint=allArrived;
          if(!allArrived){arrived=false;pauseUntil=null;settled=new SettledGroup(ids);nextSettleAt=0;}
          else {
            if(!arrived) {
              arrived=true;add(report.arrivals,{elapsedMs:elapsed(),stage,axes:arrival.snapshot()});
              if(stage==='expression'&&!action.continuous)this.note('全部舵机已到位，保持100%表情。');
              else {pauseUntil=performance.now()+(action.continuous?POLICY.endpointPauseMs:0);this.note(action.continuous?'全部舵机已到位，停留1秒后折返。':'中性位已到位，正在联动到表情位置。');}
            }
            if(stage==='expression'&&!action.continuous) {
              // Do not replace the 100% goals with encoder holds on success.
              // Faster original speeds are restored only after all axes settle.
              if(performance.now()>=nextSettleAt){nextSettleAt=performance.now()+POLICY.settleIntervalMs;if(settled.push(states)){completed=true;break;}}
            }else if(pauseUntil!==null&&performance.now()>=pauseUntil&&permit()) {
              stage=stage==='neutral'?'expression':'neutral';target=stage==='neutral'?neutral:endpoints;
              await command(target,stage,permit,positions(states));
              arrival=new GroupArrival(target);settled=new SettledGroup(ids);nextSettleAt=0;pauseUntil=null;arrived=false;report.atEndpoint=false;
              this.note(stage==='expression'?'联动运动中，正在前往100%表情。':'联动摆动中，正在回到2047。');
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
            for(const [id,o] of owners){await this.bus.restoreSpeed(id,o.speed,valid);this.pendingRestores.get(this.bus.port)?.delete(id);}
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
      this.busy=true;this.cancelled=false;this.phase='preparing';const token=++this.epoch;
      const work=this.runHome(held,token).finally(()=>{this.busy=false;this.operation=null;if(this.phase!=='fault')this.phase='idle';this.changed();});
      this.operation=work;return work;
    }
    homeHealth(s) {
      this.health(s,false);C.integer(C.NEUTRAL,s.min,s.max,`ID${s.id}中位`);
      // Encoder deadband near neutral is accepted, never an out-of-range goal.
      if((s.position<s.min||s.position>s.max)&&Math.abs(s.position-C.NEUTRAL)>HOME.nearNeutralTolerance)throw new Error(`ID${s.id}当前位置超限，请先用厂家工具恢复`);
      return s;
    }
    async homeFeedback(ids,permit) {
      const states=new Map();for(const id of ids)states.set(id,this.homeHealth(await this.feedback(id,permit,false)));return states;
    }
    async groupStopped(ids,permit,{home=false,target=null}={}) {
      const settled=new SettledGroup(ids),started=performance.now(),deadline=POLICY.settleTimeoutMs+ids.length*150;
      while(performance.now()-started<deadline) {
        const states=home?await this.homeFeedback(ids,permit):await this.groupFeedback(ids,permit);
        if(settled.push(states,target)&&performance.now()-started<deadline)return states;
        await sleep(POLICY.settleIntervalMs);
      }
      const pending=settled.pending();throw new Error(`${home?'回中':'联动'}停稳未确认：${(pending.length?pending:ids).map(id=>`ID${id}`).join('、')}`);
    }
    homeStopped(ids,permit,target=null){return this.groupStopped(ids,permit,{home:true,target});}
    async homeRealign(ids,permit,previousGoals) {
      const stable=new SettledGroup(ids);let states=null,confirmed=false;
      for(let pass=0;pass<POLICY.settleSamples;pass++) {
        states=await this.homeFeedback(ids,permit);
        for(const [id,s] of states) {
          const gap=Math.abs(s.position-previousGoals.get(id));
          if(gap>HOME.realignMaxCounts)throw new Error(`回中反馈偏离过大：ID${id}目标${previousGoals.get(id)}，反馈${s.position}，相差${gap}计数`);
          if(s.moving||s.measuredSpeedRaw)throw new Error(`ID${id}仍在移动，不能重新规划回中`);
        }
        confirmed=stable.push(states);
        if(pass<POLICY.settleSamples-1)await sleep(POLICY.settleIntervalMs);
      }
      if(!confirmed)throw new Error('回中反馈仍在变化，未重新规划，请检查机器头');
      return states;
    }
    async runHome(held,token) {
      const valid=this.valid(token),permit=()=>valid()&&!this.cancelled&&held(),owners=new Map();let failure=null,reached=false,taken=false;
      const ids=[...this.states.keys()].filter(id=>!HOME.excluded.includes(id)).sort((a,b)=>a-b);
      const report={schema:'yinao-motion-diagnostic-1.0',version:globalThis.CALIBRATOR_DATA?.version,mode:'home',createdAt:new Date().toISOString(),source:this.bus.simulated?'demo':'serial',ids,excluded:[...HOME.excluded],speed:HOME.speed,maxStep:Math.ceil(HOME.speed*HOME.maxSegmentSeconds),initial:[],commands:[],samples:[],replans:[],cleanup:null,outcome:'preparing'};
      this.lastMotionReport=report;
      const startedAt=performance.now(),elapsedMs=()=>Math.round(performance.now()-startedAt),add=(list,item)=>{list.push(item);if(list.length>400)list.shift();};
      let lastSample=null;
      const sample=(states,pathGoals)=>{
        lastSample={elapsedMs:elapsedMs(),axes:[...states].map(([id,s])=>({id,position:s.position,goal:s.goal,pathGoal:pathGoals?.get(id),moving:s.moving,measuredSpeedRaw:s.measuredSpeedRaw,temperature:s.temperature,status:s.status,torqueLimit:s.torqueLimit}))};
        add(report.samples,lastSample);
      };
      const command=async(targets,stage,permission,feedback)=>{
        for(const [id,p] of targets){const s=this.states.get(id);C.integer(p,s.min,s.max,`ID${id}回中目标`);}
        const record={elapsedMs:elapsedMs(),stage,targets:[...targets],feedback:feedback?[...feedback].map(([id,s])=>[id,s.position]):null,readbackConfirmed:false};add(report.commands,record);
        await this.bus.goals(targets,HOME.speed,permission);record.readbackConfirmed=true;
        for(const [id,goal] of targets)this.states.set(id,{...this.states.get(id),goal,speed:HOME.speed});this.changed();
      };
      try {
        if(!ids.length||ids.length>35)throw new Error('没有可回中的舵机，或数量超过支持范围');
        const neck=ids.filter(id=>C.NECK.has(id));if(neck.length&&neck.length!==C.NECK.size)throw new Error('颈部舵机未全部连接，无法回中');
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
          if(s.moving||s.measuredSpeedRaw||Math.abs(s.position-snapshots.get(id).position)>3)throw new Error(`ID${id}还未停稳，请稍后回中`);
          start.set(id,Math.max(s.min,Math.min(s.max,s.position)));
        }
        if(!permit())throw new I.Cancelled('回中已取消');
        for(const s of snapshots.values())owners.set(s.id,this.rememberSpeed(s,HOME.speed));
        // Prime ALL goals and read them back before enabling a disabled axis.
        // The three neck axes always share one synchronized trajectory packet.
        report.originalSpeeds=[...owners].map(([id,o])=>[id,o.speed]);
        taken=true;await command(start,'prime',permit,states);
        for(const [id,s] of states)if(s.torque===0)await this.bus.torque(id,1,permit);
        this.phase='moving';this.note('正在回中位，点击停止可结束。');
        let path=homePath(start);const deadline=performance.now()+Math.max(30000,(path.duration*20+10)*1000),step=report.maxStep;
        let elapsed=0,lastProgress=performance.now(),best=Infinity,neutralSent=[...start.values()].every(p=>p===C.NEUTRAL);const alignmentDistances=new Map();
        report.outcome='moving';
        while(permit()&&performance.now()<deadline) {
          let current=await this.homeFeedback(ids,permit);const distance=Math.max(...[...current.values()].map(s=>Math.abs(C.NEUTRAL-s.position)));
          sample(current,path.at(elapsed));
          if(distance<best){best=distance;lastProgress=performance.now();}
          if(neutralSent&&[...current.values()].every(s=>!s.moving&&!s.measuredSpeedRaw&&Math.abs(C.NEUTRAL-s.position)<=(s.positionTolerance??1))) {await this.homeStopped(ids,permit,C.NEUTRAL);reached=true;break;}
          if(performance.now()-lastProgress>15000)throw new Error('回中位置未继续变化，请检查机器头');
          if([...current.values()].some(s=>s.moving||s.measuredSpeedRaw)){await sleep(POLICY.pollMs);continue;}
          const previousGoals=path.at(elapsed);
          if([...previousGoals].some(([id,p])=>Math.abs(p-current.get(id).position)>step)) {
            // A stationary encoder can differ from its goal under load. Verify
            // bounded, stable feedback, then restart the COMMON smooth curve.
            // Every subsequent command remains within six counts of feedback.
            current=await this.homeRealign(ids,permit,previousGoals);
            for(const [id,s] of current)if(Math.abs(s.position-previousGoals.get(id))>step) {
              const distance=Math.abs(C.NEUTRAL-s.position),previous=alignmentDistances.get(id);
              if(previous!==undefined&&distance>=previous)throw new Error(`ID${id}连续偏移且未接近中位，已停止：中位${C.NEUTRAL}，反馈${s.position}，请检查负载或舵机状态`);
              alignmentDistances.set(id,distance);
            }
            const freshStart=new Map([...current].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))]));
            add(report.replans,{elapsedMs:elapsedMs(),previousGoals:[...previousGoals],feedback:[...current].map(([id,s])=>[id,s.position]),start:[...freshStart]});
            path=homePath(freshStart);elapsed=0;neutralSent=false;this.note('反馈已稳定，正从当前位置继续平滑回中。');
          }
          let next=Math.min(path.duration,elapsed+.1),targets=path.at(next);
          const safe=goals=>[...goals].every(([id,p])=>Math.abs(p-current.get(id).position)<=step);
          if(!safe(targets)) {
            let lo=elapsed,hi=next;
            for(let i=0;i<16;i++){const mid=(lo+hi)/2;if(safe(path.at(mid)))lo=mid;else hi=mid;}
            next=lo;targets=path.at(next);
            if(!safe(targets))throw new Error(`回中无法生成安全目标：${[...targets].filter(([id,p])=>Math.abs(p-current.get(id).position)>step).map(([id,p])=>`ID${id}目标${p}／反馈${current.get(id).position}`).join('、')}`);
          }
          await command(targets,'segment',permit,current);elapsed=next;neutralSent=elapsed===path.duration;
          await sleep(POLICY.pollMs);
        }
        if(!reached&&permit())throw new Error('回中超时，未确认到达中位');
      } catch(e) {if(!(e instanceof I.Cancelled)){failure=e;report.failureDevice=e.servoState??null;report.failureTrace=this.bus.history.slice(-120);}}
      finally {
        report.beforeStop=lastSample;report.error=failure?.message??null;
        if(taken&&valid()) {
          this.phase='stopping';this.note('正在确认停稳，请稍候。');
          report.cleanup={stopped:false,speedRestored:false};
          try {
            const current=await this.homeFeedback(ids,valid);
            if(!reached)await command(new Map([...current].map(([id,s])=>[id,Math.max(s.min,Math.min(s.max,s.position))])),'stop_hold',valid,current);
            await this.homeStopped(ids,valid,reached?C.NEUTRAL:null);
            report.cleanup.stopped=true;
            for(const [id,owner] of owners){await this.bus.restoreSpeed(id,owner.speed,valid);this.pendingRestores.get(this.bus.port)?.delete(id);}
            report.cleanup.speedRestored=true;
            this.motionFault='';this.note(reached?'已回中位；原速度已恢复。':'回中已停止；原速度已恢复。');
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
      this.cancelled=true;
      if (this.operation) {if(this.phase!=='fault'){this.phase='stopping';this.note('正在停止，请稍候。');}await this.operation.catch(()=>{});}
      else if (this.busy) { this.epoch++;this.ready=false; }
    }
    async disconnect() {
      if (!this.bus) return;
      await this.stop();this.epoch++;const closed=await this.bus.close();this.bus=null;this.ready=false;
      this.note(closed.confirmed?'已断开；保持扭矩。':'已撤销新指令，串口关闭未确认，请检查USB。');
    }
  }
  globalThis.CalibratorMotion={Controller,POLICY,HOME,homePath,ArrivalWindow,GroupArrival,posePlan};
})();
