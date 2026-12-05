/* Virtual FT-SCS device for offline rehearsal/tests. Never uses navigator.serial. */
(() => {
  'use strict';
  const I = globalThis.CalibratorIO;
  class DemoPort {
    constructor({delayMs = 1, echo = true, devices = globalThis.CALIBRATOR_TEST_DEVICES} = {}) {
      this.simulated = true; this.delayMs = delayMs; this.echo = echo; this.tx = []; this.writes = [];
      this.devices = new Map(); this.closed = true; this.dropNext = false; this.corruptNext = false; this.wrongIdNext = false;
      this.dropReads=0;this.corruptReads=0;
      for (const row of devices) {
        const b = new Uint8Array(71); const set = (i, v) => b.set(I.bytes16(v), i);
        set(3, row.model); b[5] = row.id; b[6] = 0; b[8] = 1; set(9, row.min); set(11, row.max);
        b[13] = 80; b[14] = 90; b[15] = 40; b[33] = 0; b[40] = 0; b[41] = row.id === 32 ? 128 : 0;
        set(42, 2047); set(46, 600); b[55] = 1; set(56, 2047); b[62] = 72; b[63] = 28;
        this.devices.set(row.id, {b, position: 2047, last: performance.now()});
      }
    }
    async open() {
      this.closed = false;
      this.readable = new ReadableStream({start: c => { this.rx = c; }, cancel: () => { this.rx = null; }});
      this.writable = new WritableStream({write: data => this.command(data)});
    }
    async setSignals() {}
    update(d) {
      const now = performance.now(), dt = Math.max(0, (now - d.last) / 1000); d.last = now;
      const goal = I.u16(d.b, 42), step = Math.max(1, I.u16(d.b, 46)) * dt;
      if (d.b[40]) d.position += Math.sign(goal - d.position) * Math.min(Math.abs(goal - d.position), step);
      d.b.set(I.bytes16(Math.round(d.position)), 56); d.b[66] = d.b[40] && Math.abs(goal - d.position) > 1 ? 1 : 0;
    }
    async command(input) {
      const raw = Uint8Array.from(input); this.tx.push([...raw]);
      if ((raw.slice(2).reduce((a, b) => a + b, 0) & 255) !== 255) throw new Error('虚拟设备收到损坏报文');
      if (raw[4] === 0x83) {
        const address = raw[5], count = raw[6], id = raw[7], d = this.devices.get(id);
        if (!d || ![40, 42, 46].includes(address)) throw new Error('虚拟设备拒绝未知写入');
        this.update(d); d.b.set(raw.slice(8, 8 + count), address);
        this.writes.push({id, address, values: [...raw.slice(8, 8 + count)]});
        if (this.echo) setTimeout(() => { if (!this.closed && this.rx) this.rx.enqueue(raw); }, this.delayMs);
        return;
      }
      if (raw[4] === 1) {
        const d = this.devices.get(raw[2]);
        const response = d ? I.packet(raw[2],0) : new Uint8Array();
        const bytes = this.echo ? Uint8Array.from([...raw,...response]) : response;
        queueMicrotask(() => { if (!this.closed && this.rx && bytes.length) this.rx.enqueue(bytes); });
        return;
      }
      if (raw[4] !== 2) throw new Error('虚拟设备只支持PING、READ和受限SyncWrite');
      if(this.dropReads>0){this.dropReads--;return;}
      if (this.dropNext) { this.dropNext = false; return; }
      const d = this.devices.get(raw[2]); if (!d) return; this.update(d);
      let result = I.packet(raw[2], 0, [...d.b.slice(raw[5], raw[5] + raw[6])]);
      if (this.wrongIdNext) { this.wrongIdNext = false; result[2]++; }
      if (this.corruptNext) { this.corruptNext = false; result[result.length - 1] ^= 1; }
      if(this.corruptReads>0){this.corruptReads--;result[result.length-1]^=1;}
      const bytes = this.echo ? Uint8Array.from([...raw, ...result]) : result;
      setTimeout(() => {
        if (this.closed || !this.rx) return;
        // Exercise split and coalesced packets using the exact production parser.
        for (let i = 0; i < bytes.length; i += 3) this.rx.enqueue(bytes.slice(i, i + 3));
      }, this.delayMs);
    }
    unplug() { if (!this.closed && this.rx) { this.rx.close(); this.rx = null; } this.closed = true; }
    async close() { this.unplug(); }
  }
  globalThis.CalibratorDemo = {DemoPort};
})();
