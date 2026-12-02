/* Single-axis finite manual positioning, no expression-weight implementation. */
(() => {
  'use strict';
  const C = globalThis.CalibratorCore, I = globalThis.CalibratorIO;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  class Controller {
    constructor(getProject, getShape, changed = () => {}) {
      this.getProject = getProject; this.getShape = getShape; this.changed = changed;
      this.bus = null; this.states = new Map(); this.owner = null; this.epoch = 0; this.pressedAt = 0;
      this.busy = false; this.holding = false; this.scanComplete = false; this.lastSent = new Map();
      this.message = '离线编辑；尚未连接设备'; this.log = []; this.hardwareConfirmed = false;
      this.lastSession = null;
    }
    note(message) {
      this.message = message; this.log.push({time: new Date().toISOString(), message});
      if (this.log.length > 200) this.log.shift(); this.changed();
    }
    valid(token) { return () => token === this.epoch && this.bus?.opened && !this.bus?.broken; }
    requireAction(action) {
      if (!(action?.trusted || this.bus?.simulated)) throw new Error('真机控制需要本页直接用户操作');
    }
    axis(id) { return this.getProject().axes.find(a => a.id === id); }
    health(state, requirePosition = true) {
      if (!state || state.error) throw new Error('该轴尚未完整读取');
      if (state.deviceId !== state.id || state.model !== this.axis(state.id).modelExpected || state.mode !== 0) throw new Error(`ID${state.id}设备ID、型号或位置模式不匹配，只读观察`);
      if (!(state.min >= 0 && state.min < state.max && state.max <= 4095)) throw new Error('设备限位无效');
      if (![0, 1].includes(state.torque) || state.status !== 0) throw new Error('设备扭矩状态或报警位异常');
      if (state.temperature > state.maxTemperature || state.voltage < state.minVoltage || state.voltage > state.maxVoltage) throw new Error('设备温度／电压核对未通过');
      if (requirePosition && !(state.position >= state.min && state.position <= state.max)) throw new Error(`ID${state.id}当前位置在限位外，请先用厂家工具核对恢复`);
      return state;
    }
    async connect(port) {
      await this.disconnect(); this.states.clear(); this.lastSent.clear(); this.scanComplete = false; this.hardwareConfirmed = false;
      const token = ++this.epoch;
      this.bus = new I.Bus(port, {onFault: e => { this.epoch++; this.busy = false; this.holding = false; this.owner = null; this.scanComplete = false; this.note(`链路故障：${e.message}。未确认停止／恢复速度，需核对后重连。`); }});
      this.busy = true;
      try {
        await this.bus.open(); this.note(this.bus.simulated ? '模拟设备已打开：不会连接任何USB' : '串口已打开，只读核对35轴');
        const permit = this.valid(token);
        for (const id of C.IDS) {
          if (!permit()) throw new I.Cancelled('读取已取消');
          try { const s = await this.bus.snapshot(id, permit); this.states.set(id, s); this.health(s, false); }
          catch (e) { this.states.set(id, {id, error: e.message, source: this.bus.simulated ? 'demo' : 'serial'}); if (this.bus.broken || e instanceof I.Cancelled) throw e; }
          this.note(`只读核对 ${this.states.size}/35`);
        }
        this.scanComplete = [...this.states.values()].every(s => !s.error);
        this.note(this.scanComplete ? '35轴读取完成；尚未接管任何轴，也未发送位置／扭矩指令' : '读取有异常，保持只读，请先核对设备');
      } finally { if (token === this.epoch) this.busy = false; this.changed(); }
    }
    async fresh(id, permit) {
      const s = await this.bus.snapshot(id, permit); this.states.set(id, s); this.health(s); this.changed(); return s;
    }
    async feedback(id, permit) {
      const old = this.states.get(id); if (!old) throw new Error('未读取初始配置');
      const s = {...old, ...await this.bus.feedback(id, permit), readAt: new Date().toISOString()};
      this.states.set(id, s); this.health(s); this.changed(); return s;
    }
    async oral(id, permit) {
      if (!C.ORAL.has(id)) return;
      const rules = this.getProject().safety;
      if (!rules.oralConfirmed || !Number.isInteger(rules.jawClearance)) throw new Error('口舌轴需先填写并现场确认开口避让位置；当前只读');
      if (rules.tongueNeutral !== this.axis(29).neutral) throw new Error('舌部中位与工程不一致');
      const jaw = await this.fresh(31, permit), tongue = await this.fresh(29, permit);
      if (rules.jawClearance < jaw.min || rules.jawClearance > jaw.max) throw new Error('开口避让位置超出设备限位');
      if (id !== 29 && Math.abs(tongue.position - rules.tongueNeutral) > 5) throw new Error('先将舌部安全回到已确认中位，再控制下颌／附加口部轴');
      if (id !== 31 && Math.abs(jaw.position - rules.jawClearance) > 5) throw new Error('先在舌部中位条件下将下颌调整到已确认的开口避让位置');
    }
    async arm(id, action) {
      this.requireAction(action);
      if (this.busy || !this.scanComplete) throw new Error('先完成本次35轴只读核对');
      if (!this.hardwareConfirmed) throw new Error('请先确认本机中位和机构条件');
      if (C.NECK.has(id)) throw new Error('颈部32／33／34为耦合机构，本版只读，不独立试动');
      if (!C.entry(this.getProject(), this.getShape(), id)) throw new Error('先勾选此表情的参与轴');
      await this.endAxis(); const token = ++this.epoch, permit = this.valid(token); this.busy = true;
      try {
        const s = await this.fresh(id, permit); await sleep(70); const second = await this.feedback(id, permit);
        if (s.moving || second.moving || Math.abs(s.position - second.position) > 3) throw new Error('该轴尚未稳定，请等待后再接管');
        await this.oral(id, permit);
        this.bus.originalSpeeds.set(id, s.speed); this.owner = {id, originalSpeed: s.speed, shape: this.getShape(), project: this.getProject(), started: Date.now(), ready: false};
        // Explicit user takeover preloads a current-position hold before enable.
        await this.bus.goal(id, second.position, 30, permit); this.lastSent.set(id, second.position);
        if (s.torque === 0) await this.bus.torque(id, 1, permit);
        if (!permit()) throw new I.Cancelled('接管已取消');
        await this.fresh(id, permit); this.owner.ready = true; this.note(`已接管ID${id}，仅单轴低速；未执行导入姿态`);
      } catch (e) {
        this.holding = false; this.note(`接管未完成：${e.message}；请检查扭矩和速度状态`); throw e;
      } finally { if (token === this.epoch) this.busy = false; this.changed(); }
    }
    async goal(target, token) {
      const permit = this.valid(token), owner = this.owner;
      if (!owner?.ready || !this.scanComplete || !this.hardwareConfirmed || owner.project !== this.getProject() || owner.shape !== this.getShape()) throw new I.Cancelled('控制范围或机构确认已改变');
      const state = await this.feedback(owner.id, permit); await this.oral(owner.id, permit);
      C.integer(target, state.min, state.max, '试摆目标');
      if (Math.abs(target - state.position) > 6) throw new Error('单次运行目标最多偏移6计数');
      await this.bus.goal(owner.id, target, 30, permit); this.lastSent.set(owner.id, target); this.changed();
    }
    async jog(delta, action) {
      this.requireAction(action); C.integer(delta, -5, 5, '小步');
      if (!this.owner?.ready || !this.scanComplete || !this.hardwareConfirmed || this.busy || this.holding) throw new Error('先完成机构确认和单轴接管，或等待当前操作结束');
      const token = this.epoch; this.busy = true;
      try {
        const s = await this.feedback(this.owner.id, this.valid(token));
        await this.goal(s.position + delta, token); this.note('小步目标已读回，实际位置以编码器为准');
      } catch (e) { await this.abort(e); throw e; }
      finally { if (token === this.epoch) this.busy = false; this.changed(); }
    }
    heartbeat() { if (this.holding) this.pressedAt = performance.now(); }
    async hold(getTarget, action) {
      this.requireAction(action);
      if (!this.owner?.ready || !this.scanComplete || !this.hardwareConfirmed || this.busy || this.holding) throw new Error('先完成机构确认和单轴接管，或等待当前操作结束');
      const token = ++this.epoch; this.holding = true; this.pressedAt = performance.now(); this.busy = true;
      const started = performance.now();
      const permit = () => this.valid(token)() && this.owner?.ready && this.hardwareConfirmed && this.scanComplete && this.holding && performance.now() - this.pressedAt < 350 && document.visibilityState === 'visible';
      try {
        while (permit() && performance.now() - started < 30000) {
          const s = await this.feedback(this.owner.id, permit), target = getTarget();
          C.integer(target, s.min, s.max, '请求位置');
          if (Math.abs(target - s.position) <= 1 && !s.moving) { this.note('编码器已接近当前请求位置；未验证胶皮效果'); break; }
          if (s.moving) { await sleep(60); continue; }
          await this.oral(this.owner.id, permit);
          const next = s.position + Math.sign(target - s.position) * Math.min(6, Math.abs(target - s.position));
          // Check the gesture lease again at the actual bus dispatch.
          await this.bus.goal(this.owner.id, next, 30, permit); this.lastSent.set(this.owner.id, next);
          this.changed(); await sleep(80);
        }
      } catch (e) { if (!(e instanceof I.Cancelled)) { await this.abort(e); throw e; } }
      finally { if (token === this.epoch) { this.holding = false; this.busy = false; } this.changed(); }
    }
    cancel() { this.epoch++; this.holding = false; }
    async stop() {
      this.cancel(); const token = this.epoch, owner = this.owner;
      if (!owner || !this.bus?.opened || this.bus.broken) { this.busy = false; this.note('已撤销后续请求；没有可确认的保持指令'); return; }
      this.busy = true;
      try {
        const s = await this.feedback(owner.id, this.valid(token));
        if (!this.valid(token)()) throw new I.Cancelled('停止请求过期');
        await this.bus.goal(owner.id, s.position, 30, this.valid(token)); this.lastSent.set(owner.id, s.position);
        this.note('已读回当前位置保持目标，扭矩保留；实际停止仍需反馈核对');
      } catch (e) { if (token === this.epoch) { this.scanComplete = false; if (this.owner) this.owner.ready = false; this.note(`已撤销新目标；保持指令未核验：${e.message}`); } }
      finally { if (token === this.epoch) this.busy = false; this.changed(); }
    }
    async endAxis(release = false, action = null) {
      if (release) this.requireAction(action);
      const owner = this.owner; if (!owner) return;
      await this.stop(); const token = this.epoch, permit = this.valid(token);
      if (!permit()) { this.owner = null; this.note('连接不可用，原速度／扭矩未能核验'); throw new Error('需核对后重连，不能接管另一轴'); }
      this.busy = true;
      try {
        if (release) await this.bus.torque(owner.id, 0, permit);
        else {
          const a = await this.feedback(owner.id, permit); await sleep(90); const b = await this.feedback(owner.id, permit);
          if (a.moving || b.moving || Math.abs(a.position - b.position) > 2) throw new Error('尚未确认停稳，未恢复原速度');
        }
        await this.bus.restoreSpeed(owner.id, owner.originalSpeed, permit);
        await this.fresh(owner.id, permit);
        this.note(`ID${owner.id}原速度已恢复并读回；${release ? '当前轴扭矩已释放' : '扭矩保持原有使能状态'}`);
      } catch (e) { this.scanComplete = false; this.note(`结束控制未完整核验：${e.message}；原速度记录${owner.originalSpeed}`); throw e; }
      finally { this.owner = null; this.busy = false; this.changed(); }
    }
    async abort(error) { this.cancel(); this.busy = false; this.note(`控制已撤销：${error.message}；不重放目标`); }
    async poll() {
      if (!this.owner || this.busy || this.holding || !this.bus?.opened || this.bus.broken) return;
      const token = this.epoch;
      this.busy = true;
      try { await this.feedback(this.owner.id, this.valid(token)); }
      catch (e) { if (token === this.epoch) await this.abort(e); }
      finally { if (token === this.epoch) this.busy = false; this.changed(); }
    }
    async disconnect() {
      const bus = this.bus;
      if (!bus) return;
      try { await this.endAxis(); } catch (_) {} this.cancel(); const closed = await bus.close();
      this.lastSession = {project: this.getProject().name, transactions: bus.history.slice(), originalSpeeds: [...bus.originalSpeeds], closed}; this.bus = null; this.busy = false;
      this.owner = null; this.scanComplete = false; this.hardwareConfirmed = false;
      this.note(closed.confirmed ? '串口已关闭，旧请求已清除；未自动释放其他轴扭矩' : '旧请求已撤销；串口关闭未能确认，请检查驱动／重新插拔USB，勿直接假定设备已停稳');
    }
  }
  globalThis.CalibratorMotion = {Controller};
})();
