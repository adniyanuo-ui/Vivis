/* Verified FT-SCS framing, a single transaction at a time, RAM whitelist only. */
(() => {
  'use strict';
  const C = globalThis.CalibratorCore;
  const PREVIEW_SPEED=300,BAUD=1000000;
  const PROGRAMME_SPEEDS=Object.freeze([PREVIEW_SPEED,600,1200]),STREAM_AUTH=new WeakSet(),POST_WRITE_QUIET_MS=2;
  const ANIMATION_SPEEDS=Object.freeze([300,600,900,1200]),ANIMATION_ACCELERATIONS=Object.freeze([32,64,96,128,200,0]);
  const MAX_PARAMS=250,MAX_SYNC_AXES=Math.floor((MAX_PARAMS-2)/7);
  class Cancelled extends Error {}
  class SerialFault extends Error {}
  class ReadFailure extends SerialFault {}
  const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
  const u16 = (b, i) => b[i] | (b[i + 1] << 8);
  const bytes16 = v => [v & 255, v >> 8];
  function packet(id, instruction, params = []) {
    C.integer(id, 0, 254, '协议ID');
    if (!Array.isArray(params) || params.length > MAX_PARAMS || params.some(v => !Number.isInteger(v) || v < 0 || v > 255)) throw new Error('协议参数无效');
    const body = [id, params.length + 2, instruction, ...params];
    return Uint8Array.from([255, 255, ...body, (~body.reduce((a, b) => a + b, 0)) & 255]);
  }
  function allowed(raw, restore = null, stream = null) {
    if (!(raw instanceof Uint8Array) || raw.length < 6 || raw[0] !== 255 || raw[1] !== 255 || raw[3] !== raw.length - 4 || (raw.slice(2).reduce((a, b) => a + b, 0) & 255) !== 255) throw new Error('发送报文无效');
    if (raw[4] === 1 && raw.length === 6 && C.IDS.includes(raw[2])) return;
    if (raw[4] === 2 && raw.length === 8 && C.IDS.includes(raw[2]) && raw[5] <= 70 && raw[6] >= 1 && raw[6] <= 8 && raw[5] + raw[6] <= 71) return;
    if (raw[4] !== 0x83 || raw[2] !== 254 || !C.IDS.includes(raw[7])) throw new Error('拒绝非白名单指令');
    const address = raw[5], count = raw[6];
    if (address === 40 && count === 1 && raw.length === 10 && [0, 1].includes(raw[8])) return;
    if(stream&&(!STREAM_AUTH.has(stream)||!stream.permit()))throw new Cancelled('节目控制许可已撤销');
    if(address===41&&count===1&&raw.length===10&&((stream?.kind==='animation'&&stream.ids.includes(raw[7])&&raw[8]===stream.acceleration)||(restore?.id===raw[7]&&restore.acceleration===raw[8])))return;
    const speedCap=stream?stream.speed:PREVIEW_SPEED;
    if (address === 42 && count === 6 && raw.length >= 15 && (raw.length-8)%7===0 && (raw.length-8)/7<=MAX_SYNC_AXES) {
      const ids=new Set();
      for(let offset=7;offset<raw.length-1;offset+=7) {
        const id=raw[offset];
        if(!C.IDS.includes(id)||ids.has(id)||u16(raw,offset+1)>4095||u16(raw,offset+3)!==0||u16(raw,offset+5)<1||u16(raw,offset+5)>speedCap||(stream&&!stream.ids.includes(id)))throw new Error('拒绝无效的同步位置指令');
        ids.add(id);
      }
      return;
    }
    if (address === 46 && count === 2 && raw.length === 11 && restore?.id === raw[7] && restore?.speed === u16(raw, 8)) return;
    throw new Error('拒绝EEPROM或未核验的RAM写入');
  }
  class Bus {
    constructor(port, {timeoutMs = 180, probeTimeoutMs = 40, onFault = () => {}, onEvent = () => {}} = {}) {
      this.port = port; this.timeoutMs = timeoutMs; this.onFault = onFault; this.onEvent = onEvent;
      this.probeTimeoutMs = probeTimeoutMs;
      this.opened = false; this.broken = false; this.pending = null; this.buffer = []; this.chain = Promise.resolve();
      this.simulated = port.simulated === true; this.originalSpeeds = new Map();this.originalAccelerations=new Map(); this.history = [];
      this.recentTransmits = [];
      this.draining=false;this.readRequests=0;this.readFailures=0;
    }
    event(type, fields = {}) {
      const e = {time: new Date().toISOString(),monotonicMs:performance.now(),type,...fields}; this.history.push(e);
      if (this.history.length > 600) this.history.shift(); this.onEvent(e);
    }
    async open() {
      await this.port.open({baudRate: BAUD, dataBits: 8, stopBits: 1, parity: 'none', flowControl: 'none', bufferSize: 4096});
      this.opened = true;
      try { await this.port.setSignals?.({dataTerminalReady: false, requestToSend: false}); } catch (e) { this.event('signals_unsupported', {message: e.message}); }
      this.reader = this.port.readable.getReader(); this.writer = this.port.writable.getWriter();
      this.readTask = this.receive(); this.event('opened', {source: this.simulated ? 'demo' : 'serial'});
    }
    async receive() {
      try {
        while (this.opened) {
          const {value, done} = await this.reader.read();
          if (done) { if (this.opened) this.fail(new SerialFault('串口读取结束；旧操作已撤销')); break; }
          if (value) this.feed(value);
        }
      } catch (e) { if (this.opened) this.fail(new SerialFault(`串口读取失败：${e.message}`)); }
    }
    feed(data) {
      if(this.draining){this.event('drained',{bytes:data.length});return;}
      this.buffer.push(...data);
      if (this.buffer.length > 4096) return this.fail(new SerialFault('串口数据超出缓冲上限'));
      while (this.buffer.length >= 2) {
        if (this.buffer[0] !== 255 || this.buffer[1] !== 255) { this.buffer.shift(); continue; }
        if (this.buffer.length < 4) return;
        const length = this.buffer[3] + 4;
        if (length < 6 || length > 253) {
          const p=this.pending;
          if(p&&!p.probe)return this.rejectRead(new ReadFailure(`舵机通信异常（ID${p.id}），请重新连接`),{received:this.buffer.slice(),command:[...p.command]});
          return this.fail(new SerialFault('串口数据异常，请重新连接'));
        }
        if (this.buffer.length < length) return;
        const raw = Uint8Array.from(this.buffer.splice(0, length));
        const echo = this.recentTransmits.findIndex(tx => same([...raw], tx));
        if (echo >= 0) { this.recentTransmits.splice(echo, 1); this.event('echo_ignored'); continue; }
        if (!this.pending) { this.event('unsolicited', {hex: [...raw]}); continue; }
        const p = this.pending;
        if (p.probe && raw[2] !== p.id) { this.event('late_probe_response', {id:raw[2]}); continue; }
        const checksumOk=(raw.slice(2).reduce((a,b)=>a+b,0)&255)===255;
        if (raw[2] !== p.id || raw.length !== p.count + 6 || !checksumOk) {
          this.event('response_mismatch',{expected_id:p.id,received_id:raw[2],checksum_ok:checksumOk,expected_bytes:p.count+6,command:[...p.command],received:[...raw]});
          // A bad checksum makes the ID untrusted too. Discard the whole frame
          // and use the existing ONE fresh-READ retry, never repair its bytes.
          // An intact frame from another ID remains a hard attribution fault.
          if(!p.probe&&(!checksumOk||raw[2]===p.id))return this.rejectRead(new ReadFailure(`舵机通信异常（ID${p.id}），请重新连接`));
          return this.fail(new SerialFault(`舵机通信异常（ID${p.id}），请重新连接`));
        }
        clearTimeout(p.timer); this.pending = null;
        if (raw[4] !== 0) { p.reject(new SerialFault(`ID${p.id}报告报警位0x${raw[4].toString(16)}`)); continue; }
        this.event('rx', {id: raw[2], data: [...raw.slice(5, -1)]}); p.resolve(raw.slice(5, -1));
      }
    }
    rejectRead(error,details={}) {
      const p=this.pending;if(!p)return;
      clearTimeout(p.timer);this.pending=null;this.buffer=[];
      this.event('read_rejected',{message:error.message,...details});p.reject(error);
    }
    async drain(permit) {
      // This protocol has no request sequence number. Quarantine late/partial
      // replies across a complete response deadline before the single retry.
      this.draining=true;this.buffer=[];
      try {
        const start=performance.now();
        while(performance.now()-start<this.timeoutMs){
          if(!this.opened||this.broken)throw new SerialFault('串口不可用，请重新连接');
          if(permit&&!permit())throw new Cancelled('旧请求已撤销');
          await new Promise(r=>setTimeout(r,Math.min(5,this.timeoutMs)));
        }
      } finally {this.draining=false;this.buffer=[];}
    }
    fail(error) {
      if (this.broken) return;
      this.broken = true;
      if (this.pending) { clearTimeout(this.pending.timer); this.pending.reject(error); this.pending = null; }
      this.event('fault', {message: error.message});this.faultTrace=this.history.slice();this.onFault(error);
    }
    enqueue(action, permit = null) {
      const work = this.chain.catch(() => {}).then(() => {
        if (!this.opened || this.broken) throw new SerialFault('串口不可用，请重新连接');
        if (permit && !permit()) throw new Cancelled('旧请求已撤销');
        return action();
      });
      this.chain = work; return work;
    }
    async transmit(raw, permit, restore = null, stream = null) {
      if (!this.opened || this.broken) throw new SerialFault('串口不可用');
      if (permit && !permit()) throw new Cancelled('旧请求已撤销');
      if(stream?.bus&&stream.bus!==this)throw new Error('节目控制许可不属于当前串口');
      allowed(raw,restore,stream);this.event('tx', {hex: [...raw]});
      this.recentTransmits.push([...raw]); if (this.recentTransmits.length > 12) this.recentTransmits.shift();
      let timer;
      try {
        await Promise.race([this.writer.write(raw),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('发送等待超时')),this.timeoutMs);})]);
      }
      catch (e) { const fault = new SerialFault(`串口发送失败：${e.message}`); this.fail(fault); throw fault; }
      finally { clearTimeout(timer); }
      if(raw[4]===0x83) {
        // writer.write resolves at the driver boundary, not at the UART's last
        // bit. Budget the 8N1 packet plus a quiet turnaround before any READ.
        const wireMs=raw.length*10/BAUD*1000,deadline=performance.now()+wireMs+POST_WRITE_QUIET_MS;
        this.event('post_write_quiet',{wireMs,quietMs:POST_WRITE_QUIET_MS});
        while(performance.now()<deadline)await new Promise(r=>setTimeout(r,Math.max(1,deadline-performance.now())));
      }
    }
    read(id, address, count, permit = null) {
      C.integer(id, 0, 253, 'ID'); C.integer(address, 0, 70, '读取地址'); C.integer(count, 1, 8, '读取长度');
      const command = packet(id, 2, [address, count]); allowed(command);
      return this.enqueue(async()=>{
        this.readRequests++;
        for(let attempt=0;attempt<2;attempt++) {
          try {
            const data=await new Promise((resolve,reject)=>{
              const timer=setTimeout(()=>this.rejectRead(new ReadFailure(`舵机无响应（ID${id}），请重新连接`)),this.timeoutMs);
              this.pending={id,count,command,timer,resolve,reject};
              this.transmit(command,permit).catch(e=>{clearTimeout(timer);if(this.pending?.timer===timer)this.pending=null;reject(e);});
            });
            return data;
          } catch(e) {
            if(!(e instanceof ReadFailure))throw e;
            if(!attempt)this.readFailures++;
            if(attempt||(this.readRequests>=100&&this.readFailures/this.readRequests>.05)) {this.fail(e);throw e;}
            this.event('read_retry',{id,address,count});await this.drain(permit);
          }
        }
      },permit);
    }
    probe(id, permit = null) {
      const command = packet(id, 1); allowed(command);
      return this.enqueue(() => new Promise((resolve,reject) => {
        const timer = setTimeout(() => { if (this.pending?.timer === timer) { this.pending = null; resolve(null); } }, this.probeTimeoutMs);
        this.pending = {id,count:0,command,timer,resolve:() => resolve(true),reject,probe:true};
        this.transmit(command,permit).catch(e => { clearTimeout(timer); if(this.pending?.timer===timer)this.pending=null; reject(e); });
      }),permit);
    }
    async chunks(id, address, count, permit = null) {
      const result = [];
      for (let i = 0; i < count; i += 2) result.push(...await this.read(id, address + i, Math.min(2, count - i), permit));
      return Uint8Array.from(result);
    }
    async snapshot(id, permit = null) {
      const config = await this.chunks(id, 0, 40, permit), ram = await this.chunks(id, 40, 31, permit);
      return {id, deviceId: config[5], model: u16(config, 3), mode: config[33], min: u16(config, 9), max: u16(config, 11),
        maxTemperature: config[13], maxVoltage: config[14], minVoltage: config[15], maximumTorque:u16(config,16), fineSpeed:!!(config[18]&4),
        pid:{p:config[21],d:config[22],i:config[23]},deadband:{positive:config[26],negative:config[27]},
        torque: ram[0], acceleration: ram[1], goal: u16(ram, 2), speed: u16(ram, 6),torqueLimit:u16(ram,8),
        position: u16(ram, 16), measuredSpeedRaw:u16(ram,18)&32767, positionTolerance:Math.min(5,Math.max(1,config[26],config[27])), load: u16(ram, 20), voltage: ram[22], temperature: ram[23],
        status: ram[25], moving: ram[26], current: u16(ram, 29),
        source: this.simulated ? 'demo' : 'serial', readAt: new Date().toISOString(), stamp: performance.now(),configStamp:performance.now()};
    }
    async feedback(id, permit = null) {
      const a = await this.chunks(id, 56, 8, permit), b = await this.read(id, 65, 2, permit), torque=await this.read(id,40,1,permit),limit=await this.read(id,48,2,permit),goal=await this.read(id,42,2,permit);
      return {position: u16(a, 0), measuredSpeedRaw:u16(a,2)&32767, load: u16(a, 4), voltage: a[6], temperature: a[7], status: b[0], moving: b[1],torque:torque[0],torqueLimit:u16(limit,0),goal:u16(goal,0), stamp: performance.now()};
    }
    async sync(id, address, values, permit, restore = null, auth = null) {
      const raw = packet(254, 0x83, [address, values.length, id, ...values]);
      allowed(raw, restore, auth);
      return this.enqueue(() => this.transmit(raw, permit, restore, auth), permit);
    }
    // New destinations are written once; READ verifies receipt separately.
    // Corrupt READ retries never replay a position write.
    async goal(id, position, speed, permit, auth = null) {
      if(auth&&(!STREAM_AUTH.has(auth)||auth.bus!==this||!auth.permit()))throw new Cancelled('运动许可已撤销');
      C.integer(position, 0, 4095, '目标'); C.integer(speed, 1, auth?.speed??PREVIEW_SPEED, '运动速度');
      await this.sync(id, 42, [...bytes16(position), 0, 0, ...bytes16(speed)], permit, null, auth);
      const data = await this.chunks(id, 42, 6, permit);
      if (u16(data, 0) !== position || u16(data, 2) !== 0 || u16(data, 4) !== speed) {
        const error = new SerialFault('位置／速度写入未能独立读回，停止本次控制'); this.fail(error); throw error;
      }
    }
    async goals(targets,speed,permit) {
      if(!(targets instanceof Map)||!targets.size)throw new Error('同步舵机数量无效');
      if(targets.size>MAX_SYNC_AXES)throw new Error(`当前同步报文最多支持${MAX_SYNC_AXES}个舵机，请分组选取`);
      if(speed instanceof Map) {
        if(speed.size!==targets.size||[...speed.keys()].some(id=>!targets.has(id)))throw new Error('同步速度与舵机不匹配');
      } else C.integer(speed,1,PREVIEW_SPEED,'运动速度');
      const speeds=new Map([...targets.keys()].map(id=>[id,C.integer(speed instanceof Map?speed.get(id):speed,1,PREVIEW_SPEED,'运动速度')]));
      const params=[42,6];
      for(const [id,position] of targets){C.integer(id,0,253,'ID');C.integer(position,0,4095,'目标');params.push(id,...bytes16(position),0,0,...bytes16(speeds.get(id)));}
      const raw=packet(254,0x83,params);allowed(raw);
      await this.enqueue(()=>this.transmit(raw,permit),permit);
      for(const [id,position] of targets) {
        const data=await this.chunks(id,42,6,permit);
        if(u16(data,0)!==position||u16(data,2)!==0||u16(data,4)!==speeds.get(id)) {
          const error=new SerialFault(`ID${id}同步位置／速度写入未能读回`);this.fail(error);throw error;
        }
      }
    }
    beginStream(ids,speed,permit) {
      if(!Array.isArray(ids)||!ids.length||ids.length>MAX_SYNC_AXES||new Set(ids).size!==ids.length||!PROGRAMME_SPEEDS.includes(speed)||!permit?.())throw new Error('实时播放许可或速度无效');
      ids.forEach(id=>C.integer(id,0,253,'ID'));
      const auth=Object.freeze({bus:this,ids:Object.freeze([...ids]),speed,permit,cache:new Map()});STREAM_AUTH.add(auth);return auth;
    }
    beginAnimation(ids,speed,acceleration,permit) {
      if(!Array.isArray(ids)||!ids.length||ids.length>MAX_SYNC_AXES||new Set(ids).size!==ids.length||!ANIMATION_SPEEDS.includes(speed)||!ANIMATION_ACCELERATIONS.includes(acceleration)||!permit?.())throw new Error('动画参数或许可无效');
      ids.forEach(id=>C.integer(id,0,253,'ID'));
      const auth=Object.freeze({bus:this,kind:'animation',ids:Object.freeze([...ids]),speed,acceleration,permit,cache:new Map()});STREAM_AUTH.add(auth);return auth;
    }
    async acceleration(id,value,permit,auth) {
      if(!STREAM_AUTH.has(auth)||auth.bus!==this||auth.kind!=='animation'||!auth.permit()||!auth.ids.includes(id)||auth.acceleration!==value)throw new Cancelled('动画加速度许可已撤销');
      await this.sync(id,41,[value],permit,null,auth);
      if((await this.read(id,41,1,permit))[0]!==value){const error=new SerialFault(`ID${id}加速度写入未能读回`);this.fail(error);throw error;}
    }
    endStream(auth){if(auth)STREAM_AUTH.delete(auth);}
    async streamGoals(targets,speed,permit,auth=null) {
      if(!(targets instanceof Map)||!targets.size||targets.size>MAX_SYNC_AXES)throw new Error('实时舵机数量无效');
      if(auth&&(!STREAM_AUTH.has(auth)||auth.bus!==this||!auth.permit()))throw new Cancelled('节目控制许可已撤销');
      C.integer(speed,1,auth?.speed??PREVIEW_SPEED,'实时速度');const params=[42,6],changed=[];
      for(const [id,p] of targets){C.integer(id,0,253,'ID');C.integer(p,0,4095,'目标');if(auth&&!auth.ids.includes(id))throw new Error('实时舵机超出本次许可');if(auth?.cache.get(id)===`${p}/${speed}`)continue;params.push(id,...bytes16(p),0,0,...bytes16(speed));changed.push([id,p]);}
      if(!changed.length){if(permit&&!permit())throw new Cancelled('旧请求已撤销');return {axes:0,bytes:0};}
      const raw=packet(254,0x83,params);allowed(raw,null,auth);
      await this.enqueue(()=>this.transmit(raw,permit,null,auth),permit);
      // Only successful writes advance the suppression cache. New sessions
      // start empty; no previous motion is replayed after reconnect/cancel.
      if(auth)for(const [id,p] of changed)auth.cache.set(id,`${p}/${speed}`);
      return {axes:changed.length,bytes:raw.length};
    }
    async torque(id, value, permit) {
      C.integer(value, 0, 1, '扭矩开关'); await this.sync(id, 40, [value], permit);
      if ((await this.read(id, 40, 1, permit))[0] !== value) {
        const error = new SerialFault('扭矩开关未能读回核验'); this.fail(error); throw error;
      }
    }
    async restoreSpeed(id, speed, permit) {
      if (this.originalSpeeds.get(id) !== speed) throw new Error('只能恢复本会话原读回速度');
      C.integer(speed, 0, 32767, '原速度'); const restore = {id, speed};
      await this.sync(id, 46, bytes16(speed), permit, restore);
      if (u16(await this.read(id, 46, 2, permit), 0) !== speed) throw new SerialFault('原速度恢复未核验');
    }
    async restoreAcceleration(id,acceleration,permit) {
      if(this.originalAccelerations.get(id)!==acceleration)throw new Error('只能恢复本会话原读回加速度');
      C.integer(acceleration,0,254,'原加速度');await this.sync(id,41,[acceleration],permit,{id,acceleration});
      if((await this.read(id,41,1,permit))[0]!==acceleration)throw new SerialFault(`ID${id}原加速度恢复未核验`);
    }
    async close() {
      this.opened = false;
      if (this.pending) { clearTimeout(this.pending.timer); this.pending.reject(new Cancelled('连接已关闭')); this.pending = null; }
      const errors = [];
      const bounded = async fn => {
        let timer;
        try { await Promise.race([fn(), new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('关闭等待超时')), 500); })]); }
        catch (e) { errors.push(e.message); }
        finally { clearTimeout(timer); }
      };
      await bounded(() => this.reader?.cancel()); await bounded(() => this.readTask);
      try { this.reader?.releaseLock(); } catch (e) { errors.push(e.message); }
      try { this.writer?.releaseLock(); } catch (e) { errors.push(e.message); }
      await bounded(() => this.port.close());
      const result = {confirmed: errors.length === 0, errors}; this.event('closed', result); return result;
    }
  }
  globalThis.CalibratorIO = {Bus, Cancelled, SerialFault, packet, allowed, u16, bytes16,PREVIEW_SPEED,MAX_SYNC_AXES,PROGRAMME_SPEEDS,ANIMATION_SPEEDS,ANIMATION_ACCELERATIONS};
})();
