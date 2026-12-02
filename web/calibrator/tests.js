// Offline tests run in a real Chromium page, with virtual streams only.
(async () => {
  const C = CalibratorCore, I = CalibratorIO, M = CalibratorMotion, D = CALIBRATOR_DATA;
  const results = [], sleep = ms => new Promise(r => setTimeout(r, ms));
  const ok = (value, why = 'assertion failed') => { if (!value) throw new Error(why); };
  const eq = (a, b) => ok(JSON.stringify(a) === JSON.stringify(b), `${JSON.stringify(a)} != ${JSON.stringify(b)}`);
  const rejects = async fn => { let failed = false; try { await fn(); } catch (_) { failed = true; } ok(failed, 'expected rejection'); };
  async function test(name, fn) { try { await fn(); results.push({name, ok: true}); } catch (e) { results.push({name, ok: false, error: e.stack || String(e)}); } }
  const base = () => C.fromRuntime(D.runtime, C.fromAFS(D.afs), 'baseline.json');
  async function fixture() {
    const project = base(), state = {shape: project.shapes[0].shape}, port = new CalibratorDemo.DemoPort();
    const controller = new M.Controller(() => project, () => state.shape);
    await controller.connect(port); controller.hardwareConfirmed = true;
    return {project, state, port, controller};
  }
  await test('AFS sparse extraction exactly matches 153 original participants', () => { eq(C.runtime(C.fromAFS(D.afs)), D.runtime); eq(C.audit(base()).participatingEntries, 153); });
  await test('12.2 independent sample keeps 136 entries and explicit 35/36, omits 9/24', () => {
    const p = C.fromRuntime(D.updatedRuntime), ids = new Set(p.shapes.flatMap(s => s.positions.map(x => x.id)));
    eq(C.runtime(C.importData(JSON.stringify(p), '12.2.project')), D.updatedRuntime); eq(C.audit(p).participatingEntries, 136);
    ok(ids.has(35) && ids.has(36) && !ids.has(9) && !ids.has(24)); ok(p.axes.every(a => a.fileMin === null));
  });
  await test('Formal 132 and original 136 are separate supplied files, export never filters', () => {
    const original = C.fromRuntime(D.updatedRuntime), formal = C.fromRuntime(D.formalRuntime);
    eq(C.runtime(original), D.updatedRuntime); eq(C.runtime(formal), D.formalRuntime);
    eq(C.audit(original).participatingEntries, 136); eq(C.audit(formal).participatingEntries, 132);
    eq([...new Set(original.shapes.flatMap(s => s.positions.map(p => p.id)))].sort(), [...new Set(formal.shapes.flatMap(s => s.positions.map(p => p.id)))].sort());
  });
  await test('Original AFS metadata survives native save/reopen', () => { const p = C.importData(JSON.stringify(base()), 'project'); eq(p.sources[0].original, D.afs); });
  await test('Explicit neutral membership survives export and reopen', () => { const p = base(); C.setEntry(p, p.shapes[0].shape, 35, true, 2047); eq(C.entry(C.fromRuntime(C.runtime(p)), p.shapes[0].shape, 35), {id: 35, position: 2047}); });
  await test('Removing a participant updates posSize without changing other rows', () => { const p = base(), s = p.shapes[0], old = C.runtime(p); C.setEntry(p, s.shape, s.positions[0].id, false, 2047); const v = C.runtime(p); eq(v.blendShapes[0].posSize, old.blendShapes[0].posSize - 1); eq(v.blendShapes.slice(1), old.blendShapes.slice(1)); });
  await test('Exact existing format exported, no project metadata leakage', () => { eq(Object.keys(C.runtime(base())).sort(), ['blendShapes', 'shapeSize', 'version']); });
  await test('Original file conflicts reported without clamping', () => { const p = base(); eq(C.audit(p).fileConflicts, 49); eq(C.runtime(p), D.runtime); });
  await test('Parser rejects duplicate keys, prototype keys, NaN, trailing text, roots', async () => {
    for (const s of ['{"version":1,"version":2}', '{"__proto__":{}}', 'NaN', '{}false', 'null', '[1]']) await rejects(() => C.importData(s, 'bad'));
  });
  await test('Reject duplicate axes and duplicate or missing shape names', async () => {
    for (const change of [p => p.axes[1].id = p.axes[0].id, p => p.shapes[1].shape = p.shapes[0].shape, p => p.shapes.pop()]) { const p = base(); change(p); await rejects(() => C.validate(p)); }
  });
  await test('Reject malformed runtime counts, endpoints, ids and floats', async () => {
    for (const change of [p => p.blendShapes[0].posSize++, p => p.blendShapes[0].positions[0].id = 1, p => p.blendShapes[0].positions[0].position = 4096, p => p.blendShapes[0].positions[0].position = 1.2]) { const p = C.clone(D.runtime); change(p); await rejects(() => C.fromRuntime(p)); }
  });
  await test('AFS repeated metadata disagreement is rejected', async () => { const p = C.clone(D.afs); p.blenShapes[0].servoInofs[0].minPosition++; await rejects(() => C.fromAFS(p)); });
  await test('Read-only whitelist never permits permanent/register arbitrary writes', async () => {
    for (const raw of [I.packet(2, 3, [9, 0, 0]), I.packet(254, 0x83, [9, 2, 2, 0, 0]), I.packet(254, 0x83, [41, 1, 2, 0]), I.packet(254, 0x83, [42, 6, 2, 0, 8, 0, 0, 0, 0]), I.packet(254, 0x83, [40, 1, 2, 2]), I.packet(254, 0x83, [46, 2, 2, 88, 2])]) await rejects(() => I.allowed(raw));
  });
  await test('Modeled protocol verifies exact echo, fragmented responses and 35-axis reads', async () => {
    const f = await fixture(); try { eq(f.controller.states.size, 35); ok(f.controller.scanComplete); eq(f.port.writes.length, 0); eq(f.controller.owner, null); ok(f.port.tx.every(p => p[4] === 2)); eq(C.audit(f.project, f.controller.states).realHardwareVerified, false); eq(C.audit(f.project, f.controller.states).deviceConflicts, 47); } finally { await f.controller.disconnect(); }
  });
  await test('Corrupt, wrong id and missing replies poison port; writes not replayed', async () => {
    for (const fault of ['corruptNext', 'wrongIdNext', 'dropNext']) { const p = new CalibratorDemo.DemoPort(), b = new I.Bus(p, {timeoutMs: 30}); await b.open(); try { p[fault] = true; await rejects(() => b.read(2, 9, 2)); ok(b.broken); await rejects(() => b.goal(2, 2048, 30)); eq(p.writes.length, 0); } finally { await b.close(); } }
  });
  await test('Cancellation is checked at actual dispatch, not just enqueue', async () => {
    const p = new CalibratorDemo.DemoPort({delayMs: 20}), b = new I.Bus(p); await b.open();
    try { let valid = true; const reading = b.read(2, 9, 2), writing = b.goal(2, 2048, 30, () => valid); valid = false; await reading; await rejects(() => writing); eq(p.writes.length, 0); } finally { await b.close(); }
  });
  await test('Takeover preloads actual position before torque; bounded jog and speed restore', async () => {
    const f = await fixture(); try { const c = f.controller; await c.arm(2); eq(f.port.writes.map(w => w.address), [42, 40]); eq(I.u16(f.port.devices.get(2).b, 42), 2047); await c.jog(5); eq(c.lastSent.get(2), 2052); await sleep(240); await c.endAxis(); eq(I.u16(f.port.devices.get(2).b, 46), 600); eq(f.port.devices.get(2).b[40], 1); ok(f.port.writes.every(w => [40, 42, 46].includes(w.address))); } finally { await f.controller.disconnect(); }
  });
  await test('Takeover denied without confirmation, participation or for coupled neck', async () => {
    const f = await fixture(); try { const c = f.controller; c.hardwareConfirmed = false; await rejects(() => c.arm(2)); c.hardwareConfirmed = true; await rejects(() => c.arm(32)); await rejects(() => c.arm(36)); eq(f.port.writes.length, 0); } finally { await f.controller.disconnect(); }
  });
  await test('Original RAM speed zero is restored exactly, never used as a trial speed', async () => {
    const f = await fixture(); try {
      f.port.devices.get(2).b.set([0, 0], 46); await f.controller.arm(2); await f.controller.jog(1); await sleep(100); await f.controller.endAxis();
      eq(I.u16(f.port.devices.get(2).b, 46), 0);
      ok(f.port.writes.filter(w => w.address === 42).every(w => I.u16(w.values, 4) === 30));
    } finally { await f.controller.disconnect(); }
  });
  await test('Oral axes require explicit clearance and dependency feedback', async () => {
    const f = await fixture(); try { C.setEntry(f.project, f.state.shape, 29, true, 2047); await rejects(() => f.controller.arm(29)); eq(f.port.writes.length, 0); f.project.safety = {oralConfirmed: true, jawClearance: 2000, tongueNeutral: 2047}; await rejects(() => f.controller.arm(29)); eq(f.port.writes.length, 0); f.project.safety.jawClearance = 2047; await f.controller.arm(29); eq(f.controller.owner.id, 29); } finally { await f.controller.disconnect(); }
  });
  await test('Position mode, model, overheat and voltage prevent takeover', async () => {
    for (const [address, value] of [[33, 1], [3, 0], [63, 100], [62, 10]]) { const f = await fixture(); try { f.port.devices.get(2).b[address] = value; await rejects(() => f.controller.arm(2)); eq(f.port.writes.length, 0); } finally { await f.controller.disconnect(); } }
  });
  await test('Targets outside EEPROM and oversized jogs do not move', async () => {
    const f = await fixture(); try { await f.controller.arm(2); const n = f.port.writes.length; await rejects(() => f.controller.jog(6)); await rejects(() => f.controller.goal(3000, f.controller.epoch)); eq(f.port.writes.length, n); } finally { await f.controller.disconnect(); }
  });
  await test('Held trial is finite, small segments only and stop cancels old targets', async () => {
    const f = await fixture(); try {
      const c = f.controller; await c.arm(2); let target = 2100; const keep = setInterval(() => c.heartbeat(), 20);
      const trial = c.hold(() => target); await sleep(400); await c.stop(); await trial; clearInterval(keep);
      const count = f.port.writes.length; await sleep(240); eq(f.port.writes.length, count); ok(c.lastSent.get(2) < target);
      ok(f.port.writes.filter(w => w.address === 42).every(w => I.u16(w.values, 4) === 30)); ok(!c.busy && !c.holding);
    } finally { await f.controller.disconnect(); }
  });
  await test('Missing pointer heartbeat halts future segments without time-based replay', async () => {
    const f = await fixture(); try { await f.controller.arm(2); await f.controller.hold(() => 2100); const n = f.port.writes.length; await sleep(200); eq(f.port.writes.length, n); ok(f.controller.lastSent.get(2) < 2100); } finally { await f.controller.disconnect(); }
  });
  await test('Changing shape invalidates queued request', async () => {
    const f = await fixture(); try { await f.controller.arm(2); f.state.shape = f.project.shapes[1].shape; const n = f.port.writes.length; await rejects(() => f.controller.goal(2048, f.controller.epoch)); eq(f.port.writes.length, n); } finally { await f.controller.disconnect(); }
  });
  await test('Independent torque release affects selected axis only', async () => {
    const f = await fixture(); try { await f.controller.arm(2); await f.controller.endAxis(true); eq(f.port.devices.get(2).b[40], 0); ok(f.port.writes.every(w => w.id === 2)); eq(I.u16(f.port.devices.get(2).b, 46), 600); } finally { await f.controller.disconnect(); }
  });
  await test('All EEPROM bytes and acceleration remain unchanged after positioning', async () => {
    const f = await fixture(); try {
      const before = [...f.port.devices.values()].map(d => [...d.b.slice(0, 40), d.b[41]]);
      await f.controller.arm(2); await f.controller.jog(1); await sleep(100); await f.controller.endAxis();
      eq([...f.port.devices.values()].map(d => [...d.b.slice(0, 40), d.b[41]]), before);
    } finally { await f.controller.disconnect(); }
  });
  await test('Goal write/readback mismatch invalidates the link instead of retrying', async () => {
    const p = new CalibratorDemo.DemoPort(), b = new I.Bus(p); await b.open();
    const original = p.command.bind(p); p.command = raw => { if (raw[4] === 0x83 && raw[5] === 42) { p.writes.push({blocked: true}); return; } return original(raw); };
    try { await rejects(() => b.goal(2, 2050, 30)); ok(b.broken); await rejects(() => b.goal(2, 2051, 30)); eq(p.writes.length, 1); } finally { await b.close(); }
  });
  await test('Revoking confirmation and incomplete takeover never allow a next movement', async () => {
    const f = await fixture(); try {
      await f.controller.arm(2); const n = f.port.writes.length; f.controller.hardwareConfirmed = false;
      await rejects(() => f.controller.jog(1)); await rejects(() => f.controller.hold(() => 2100));
      f.controller.hardwareConfirmed = true; f.controller.owner.ready = false;
      await rejects(() => f.controller.goal(2048, f.controller.epoch)); await rejects(() => f.controller.hold(() => 2100)); eq(f.port.writes.length, n);
    } finally { await f.controller.disconnect(); }
  });
  await test('Failure to restore original speed blocks subsequent takeover', async () => {
    const f = await fixture(); try { await f.controller.arm(2); f.controller.bus.restoreSpeed = async () => { throw new Error('mock readback fault'); };
      await rejects(() => f.controller.endAxis()); ok(!f.controller.scanComplete); await rejects(() => f.controller.arm(3));
    } finally { await f.controller.disconnect(); }
  });
  await test('Canceled background feedback cannot unlock controls during stop', async () => {
    const f = await fixture(); try { await f.controller.arm(2); f.port.delayMs = 25;
      const polling = f.controller.poll(); await sleep(2); const stopping = f.controller.stop(); await polling;
      ok(f.controller.busy); await stopping; ok(!f.controller.busy);
    } finally { await f.controller.disconnect(); }
  });
  await test('Failed close is reported as uncertain, not successful disconnection', async () => {
    const f = await fixture(); f.port.close = async () => { throw new Error('mock close failure'); };
    await f.controller.disconnect(); eq(f.controller.lastSession.closed.confirmed, false); ok(f.controller.message.includes('未能确认'));
  });
  await test('Unplug cancels scope and fresh reconnect stays read-only', async () => {
    const f = await fixture(); try { await f.controller.arm(2); f.port.unplug(); await sleep(10); ok(f.controller.bus.broken); eq(f.controller.owner, null); const next = new CalibratorDemo.DemoPort(); await f.controller.connect(next); eq(next.writes.length, 0); eq(f.controller.hardwareConfirmed, false); eq(f.controller.lastSent.size, 0); } finally { await f.controller.disconnect(); }
  });
  return results;
})();
