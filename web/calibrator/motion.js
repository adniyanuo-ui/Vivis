/* One explicitly held single-axis preview; no EEPROM or pose automation. */
(() => {
  'use strict';
  const C = CalibratorCore, I = CalibratorIO, sleep = ms => new Promise(r => setTimeout(r,ms));
  class Controller {
    constructor(changed = () => {}, options = {}) {
      this.changed=changed; this.options=options; this.bus=null; this.states=new Map();
      this.busy=false; this.epoch=0; this.operation=null; this.cancelled=false; this.ready=false;
      this.message='请连接机器头，读取舵机ID和物理限位。';
    }
    note(message) { this.message=message; this.changed(); }
    valid(token) { return () => token===this.epoch && this.bus?.opened && !this.bus.broken; }
    health(s, position=true) {
      if (!s || s.error || s.deviceId!==s.id || ![521,10760].includes(s.model) || s.mode!==0) throw new Error('舵机ID、型号或位置模式不正确，请先用厂家工具检查');
      if (!(s.min>=0 && s.min<s.max && s.max<=4095) || ![0,1].includes(s.torque)) throw new Error('物理限位或扭矩状态无效');
      if (s.status || s.temperature>s.maxTemperature || s.voltage<s.minVoltage || s.voltage>s.maxVoltage) throw new Error('舵机报警或温度／电压异常');
      if (position && (s.position<s.min || s.position>s.max)) throw new Error(`ID${s.id}当前位置在物理限位外，请先用厂家工具恢复`);
      return s;
    }
    async connect(port) {
      await this.disconnect(); this.states.clear(); this.ready=false; this.busy=true; const token=++this.epoch;
      this.bus=new I.Bus(port,{...this.options,onFault:e=>{this.epoch++;this.ready=false;this.cancelled=true;this.note(`串口异常：${e.message}，请重新连接`);}});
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
          catch(e) { this.states.set(id,{id,error:e.message}); }
          this.note(`正在读取物理限位 ${this.states.size}/${found.length}…`);
        }
        this.ready=[...this.states.values()].some(s=>!s.error);
        this.note(`已读取${this.states.size}个舵机；连接只读，没有发送运动指令。`);
      } catch(e) {
        this.ready=false;this.epoch++;
        // A failed discovery must release the port before another attempt.
        // No goals or torque commands have been sent at this stage.
        if(this.bus){await this.bus.close();this.bus=null;}
        this.note(`连接未完成：${e.message}`);throw e;
      } finally { this.busy=false;this.changed(); }
    }
    async feedback(id,permit) {
      const s={...this.states.get(id),...await this.bus.feedback(id,permit)};
      this.health(s);this.states.set(id,s);this.changed();return s;
    }
    preview(id,getTarget,held,action) {
      if (!(action?.trusted || this.bus?.simulated)) return Promise.reject(new Error('请直接按住试摆按钮'));
      if (this.busy || !this.ready) return Promise.reject(new Error('请先连接并读完物理限位'));
      if (C.NECK.has(id)) return Promise.reject(new Error('颈部为耦合机构，本版仅记录端点，实际调试使用厂家工具'));
      this.busy=true;this.cancelled=false;const token=++this.epoch;
      const work=this.runPreview(id,getTarget,held,token).finally(()=>{this.busy=false;this.operation=null;this.changed();});
      this.operation=work;return work;
    }
    async runPreview(id,getTarget,held,token) {
      const valid=this.valid(token), permit=()=>valid()&&!this.cancelled&&held(); let owner=null;
      try {
        const s=await this.bus.snapshot(id,permit);this.health(s);this.states.set(id,s);
        await sleep(60);const second=await this.feedback(id,permit);
        if (s.moving || second.moving || Math.abs(s.position-second.position)>3) throw new Error('舵机还在移动，请稍后再试');
        C.integer(getTarget(),s.min,s.max,'端点');
        if (!permit()) throw new I.Cancelled('试摆已取消');
        owner={id,speed:s.speed};this.bus.originalSpeeds.set(id,s.speed);
        await this.bus.goal(id,second.position,30,permit);
        if (s.torque===0) await this.bus.torque(id,1,permit);
        let lastGoal=second.position;
        const started=performance.now();this.note(`ID${id}低速试摆中，松手即停。`);
        while (permit() && performance.now()-started<30000) {
          const state=await this.feedback(id,permit),target=getTarget();C.integer(target,state.min,state.max,'端点');
          if (lastGoal===target&&Math.abs(target-state.position)<=1&&!state.moving) break;
          if (!state.moving) {
            const next=state.position+Math.sign(target-state.position)*Math.min(6,Math.abs(target-state.position));
            await this.bus.goal(id,next,30,permit);
            lastGoal=next;
          }
          await sleep(60);
        }
      } catch(e) {
        if (!(e instanceof I.Cancelled)) { this.note(e.message);throw e; }
      } finally {
        if (owner && valid()) {
          try {
            const s=await this.feedback(id,valid);await this.bus.goal(id,s.position,30,valid);
            const a=await this.feedback(id,valid);await sleep(90);const b=await this.feedback(id,valid);
            if (a.moving||b.moving||Math.abs(a.position-b.position)>2) throw new Error('尚未确认停稳');
            await this.bus.restoreSpeed(id,owner.speed,valid);
            this.note(`ID${id}试摆结束，保持扭矩，原速度已恢复。`);
          } catch(e) { this.ready=false;this.note(`停止／恢复速度未能确认：${e.message}；原速度${owner.speed}，请检查后重连`); }
        }
      }
    }
    async stop() {
      this.cancelled=true;
      if (this.operation) await this.operation.catch(()=>{});
      else if (this.busy) { this.epoch++;this.ready=false; }
    }
    async disconnect() {
      if (!this.bus) return;
      await this.stop();this.epoch++;const closed=await this.bus.close();this.bus=null;this.ready=false;
      this.note(closed.confirmed?'已断开；保持扭矩。':'已撤销新指令，串口关闭未确认，请检查USB。');
    }
  }
  globalThis.CalibratorMotion={Controller};
})();
