(() => {
  'use strict';
  const C = CalibratorCore, $ = id => document.getElementById(id), D = CALIBRATOR_DATA;
  let project, shape = D.channels[0], selected = 2, uiBusy = false, pointer = null, draftTimer;
  const ctrl = new CalibratorMotion.Controller(() => project, () => shape, () => renderDevice());
  const text = (id, value) => { $(id).textContent = value; };
  const node = (tag, value, cls) => { const n = document.createElement(tag); if (value !== undefined) n.textContent = value; if (cls) n.className = cls; return n; };
  function error(e) { $('error').hidden = false; text('error', e?.message || String(e)); }
  function dirty() {
    project.updatedAt = new Date().toISOString(); clearTimeout(draftTimer);
    draftTimer = setTimeout(() => { try { localStorage.setItem('yinao-calibration-draft', JSON.stringify(project)); } catch (_) { error(new Error('浏览器未能保存本机草稿，请用“保存工程”下载文件')); } }, 400);
  }
  async function task(fn) {
    if (uiBusy) return;
    uiBusy = true; $('error').hidden = true; renderDevice();
    try { await fn(); } catch (e) { error(e); }
    finally { uiBusy = false; renderDevice(); }
  }
  function saveFile(name, value) {
    const blob = new Blob([JSON.stringify(value, null, 2)], {type: 'application/json;charset=utf-8'});
    const url = URL.createObjectURL(blob), a = node('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  const safeName = () => project.name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').slice(0, 70);
  function report() { return {...C.audit(project, ctrl.states), serialOpen: !!ctrl.bus?.opened, serialBroken: !!ctrl.bus?.broken,
    controls: ctrl.log, transactions: ctrl.bus?.history || ctrl.lastSession?.transactions || [],
    originalSpeeds: ctrl.bus ? [...ctrl.bus.originalSpeeds] : ctrl.lastSession?.originalSpeeds || [],
    transactionsProject: ctrl.bus ? project.name : ctrl.lastSession?.project || null,
    closeResult: ctrl.lastSession?.closed || null, version: D.version, buildCommit: D.commit,
    onsiteMotionValidated: false, note: '读取设备不等于胶皮动作验收；报告不证明现场运动通过'}; }
  function renderAudit() {
    if (!project) return;
    const a = C.audit(project, ctrl.states), box = $('audit'); box.replaceChildren();
    box.append(node('span', `${a.shapes}个表情 · ${a.participatingEntries}项参与记录 · `), node('strong', `文件范围冲突 ${a.fileConflicts} · 本次设备范围冲突 ${a.deviceConflicts}`));
    box.append(node('div', a.realHardwareVerified && !ctrl.bus?.broken && ctrl.bus?.opened ? '已完成本次实机只读核对；仍需现场确认表情和胶皮动作。' : '当前未完成本次实机核对，导出应标记“待核验”。', 'muted'));
    text('stats', `35轴资料 / ${a.participatingEntries}项端点`);
  }
  function renderNav() {
    const query = $('search').value.toLowerCase(), nav = $('shapes'); nav.replaceChildren();
    for (const s of project.shapes) {
      if (query && !`${s.shape} ${D.translations[s.shape] || ''}`.toLowerCase().includes(query)) continue;
      const b = node('button', undefined, s.shape === shape ? 'active' : ''); b.type = 'button'; b.dataset.shape = s.shape;
      b.append(node('span', s.shape), node('b', s.positions.length)); b.title = D.translations[s.shape] || s.shape;
      b.onclick = () => task(async () => { await ctrl.endAxis(); shape = s.shape; renderAll(); }); nav.append(b);
    }
  }
  function renderRows() {
    const table = $('axes'); table.replaceChildren();
    for (const axis of project.axes) {
      const s = ctrl.states.get(axis.id), e = C.entry(project, shape, axis.id), tr = node('tr'); tr.dataset.id = axis.id;
      tr.className = `${e ? '' : 'inactive'} ${selected === axis.id ? 'selected' : ''}`;
      const checkCell = node('td'), check = node('input'); check.type = 'checkbox'; check.checked = !!e; check.setAttribute('aria-label', `ID${axis.id}参与`);
      check.disabled = C.NECK.has(axis.id) && !e; checkCell.append(check); tr.append(checkCell);
      const name = node('td'); name.append(node('strong', `ID ${axis.id}`), node('div', axis.name, 'axis-name')); tr.append(name);
      const ranges = node('td'); ranges.append(node('span', axis.fileMin === null ? '文件未提供范围' : `文件 ${axis.fileMin} — ${axis.fileMax}`, 'range'));
      ranges.append(node('span', s && !s.error ? `${s.source === 'demo' ? '模拟' : '设备'} ${s.min} — ${s.max}` : s?.error ? '设备读取异常' : '设备未连接', 'range')); tr.append(ranges);
      const valueCell = node('td'), number = node('input'), slider = node('input');
      number.type = 'number'; number.min = '0'; number.max = '4095'; number.step = '1'; number.value = e?.position ?? axis.neutral;
      number.setAttribute('aria-label', `ID${axis.id}端点`); number.dataset.position = axis.id; slider.type = 'range'; slider.step = '1';
      slider.min = s && !s.error ? s.min : axis.fileMin ?? 0; slider.max = s && !s.error ? s.max : axis.fileMax ?? 4095;
      slider.value = number.value; slider.setAttribute('aria-label', `ID${axis.id}位置滑杆`);
      number.disabled = slider.disabled = !e || C.NECK.has(axis.id);
      const styleValue = () => { number.classList.toggle('invalid', !!s && !s.error && (+number.value < s.min || +number.value > s.max)); };
      styleValue();
      const update = value => {
        C.integer(value, 0, 4095, '端点位置'); C.setEntry(project, shape, axis.id, true, value); number.value = slider.value = value;
        styleValue(); dirty(); renderAudit(); renderDevice();
      };
      number.onchange = () => { try { update(Number(number.value)); } catch (err) { error(err); number.value = C.entry(project, shape, axis.id)?.position ?? axis.neutral; } };
      slider.oninput = () => { try { update(Number(slider.value)); } catch (err) { error(err); } };
      check.onchange = () => task(async () => { const want = check.checked; await ctrl.endAxis(); C.setEntry(project, shape, axis.id, want, e?.position ?? axis.neutral); dirty(); renderAll(); });
      valueCell.append(number, slider); tr.append(valueCell);
      const selectCell = node('td'), b = node('button', selected === axis.id ? '已选' : '选择'); b.dataset.select = axis.id;
      b.onclick = () => task(async () => { if (ctrl.owner?.id !== axis.id) await ctrl.endAxis(); selected = axis.id; renderAll(); }); selectCell.append(b); tr.append(selectCell); table.append(tr);
    }
  }
  function renderAll() {
    $('project-name').value = project.name; text('shape-title', shape); text('shape-zh', D.translations[shape] || '基础表情端点');
    $('jaw-clearance').value = project.safety.jawClearance ?? ''; $('oral-confirmed').checked = project.safety.oralConfirmed;
    renderNav(); renderRows(); renderAudit(); renderDevice();
  }
  function renderDevice() {
    if (!project) return;
    const bus = ctrl.bus, s = ctrl.states.get(selected), e = C.entry(project, shape, selected), active = ctrl.owner?.id === selected;
    const connected = bus?.opened && !bus?.broken, blocked = ctrl.busy || uiBusy;
    text('mode', connected ? bus.simulated ? '模拟设备 · 非实机' : '实机已连接' : bus?.broken ? '连接故障' : '离线编辑');
    text('status', ctrl.message); text('selected-title', `ID ${selected} · ${project.axes.find(a => a.id === selected).name}`);
    text('requested', e?.position ?? '未参与'); text('sent', ctrl.lastSent.get(selected) ?? '—'); text('feedback', s && !s.error ? s.position : '—');
    text('settled', !active ? '未接管' : s?.moving ? '运动中' : Math.abs((ctrl.lastSent.get(selected) ?? -9999) - (s?.position ?? 9999)) <= 2 ? '反馈接近目标' : '尚未到位');
    text('telemetry', s && !s.error ? `${s.source === 'demo' ? '模拟' : '实读'}型号 ${s.model} · 电压原码 ${s.voltage} · ${s.temperature}℃ · 扭矩 ${s.torque} · RAM速度 ${s.speed} · 加速度原码 ${s.acceleration}` : s?.error || '选定一轴后，可在只读核对完成后接管。');
    $('hardware-confirmed').checked = ctrl.hardwareConfirmed;
    $('connect').disabled = $('demo').disabled = !!connected || blocked;
    $('disconnect').disabled = !bus || blocked;
    $('arm').disabled = !connected || blocked || !ctrl.scanComplete || !ctrl.hardwareConfirmed || !e || C.NECK.has(selected) || active;
    $('capture').disabled = !connected || !s || !!s.error || !e || blocked;
    for (const id of ['minus5', 'minus1', 'plus1', 'plus5', 'end', 'release']) $(id).disabled = !active || blocked;
    for (const id of ['minus5', 'minus1', 'plus1', 'plus5']) $(id).disabled ||= !ctrl.owner?.ready || !ctrl.hardwareConfirmed || !ctrl.scanComplete;
    $('hold').disabled = (!active || blocked || !ctrl.owner?.ready || !ctrl.hardwareConfirmed || !ctrl.scanComplete) && !ctrl.holding;
    $('stop').disabled = !bus; $('hold').classList.toggle('pressed', ctrl.holding);
    text('log', ctrl.log.slice(-35).map(x => `${x.time.slice(11, 19)}  ${x.message}`).join('\n'));
    for (const id of ['formal-sample', 'latest-sample', 'sample', 'new', 'save', 'restore', 'export', 'report']) $(id).disabled = blocked;
  }
  async function replace(next) {
    await ctrl.disconnect(); ctrl.states.clear(); ctrl.lastSent.clear(); ctrl.hardwareConfirmed = false;
    project = C.validate(next); shape = project.shapes[0].shape; selected = 2; dirty(); renderAll();
  }
  $('sample').onclick = () => task(() => replace(C.fromRuntime(D.runtime, C.fromAFS(D.afs, '标准头小翌11.18.afs'), '墨甲2号原始标定.json')));
  $('latest-sample').onclick = () => task(() => replace(C.fromRuntime(D.updatedRuntime, null, '标准头小翌12.2.json')));
  $('formal-sample').onclick = () => task(() => replace(C.fromRuntime(D.formalRuntime, null, '标准头小翌12.2_过滤±5.json')));
  $('new').onclick = () => task(() => replace(C.blank()));
  $('import').onchange = () => task(async () => {
    const file = $('import').files[0]; if (!file) return;
    if (file.size > 4 * 1024 * 1024) throw new Error('文件最多4MiB');
    const source = await file.text(), next = C.importData(source, file.name, project);
    if (crypto.subtle && next.sources.length) {
      const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
      next.sources[next.sources.length - 1].sha256 = [...new Uint8Array(hash)].map(x => x.toString(16).padStart(2, '0')).join('');
    }
    await replace(next); $('import').value = '';
  });
  $('restore').onclick = () => task(async () => { const value = localStorage.getItem('yinao-calibration-draft'); if (!value) throw new Error('此浏览器没有本机草稿'); await replace(C.importData(value, '本机草稿')); });
  $('save').onclick = () => task(() => saveFile(`${safeName()}.工程.json`, C.validate(project)));
  $('report').onclick = () => task(() => saveFile(`${safeName()}.核对报告.json`, report()));
  $('export').onclick = () => task(() => {
    const a = report(), pending = !a.realHardwareVerified || !ctrl.bus?.opened || ctrl.bus?.broken || a.issues.length > 0;
    if (pending && !$('draft').checked) throw new Error('尚有未核验项；请修正，或勾选“允许导出待核验草稿”。不会静默修改端点。');
    saveFile(`${safeName()}${pending ? '_待核验' : '_位置记录'}.json`, C.runtime(project));
  });
  $('project-name').onchange = () => { try { const next = {...project, name: $('project-name').value.trim()}; C.validate(next); project.name = next.name; dirty(); } catch (e) { error(e); $('project-name').value = project.name; } };
  $('search').oninput = renderNav;
  $('connect').onclick = event => task(async () => {
    if (!event.isTrusted) throw new Error('请直接点击连接按钮');
    if (!globalThis.isSecureContext || !navigator.serial) throw new Error('请使用Windows桌面Chrome/Edge；若本地文件无法授权，请使用包内“启动本机网页.cmd”。');
    const options = $('all-ports').checked ? {} : {filters: [{usbVendorId: 0x1a86, usbProductId: 0x55d3}]};
    const port = await navigator.serial.requestPort(options); await ctrl.connect(port); renderAll();
  });
  $('demo').onclick = () => task(async () => { await ctrl.connect(new CalibratorDemo.DemoPort()); renderAll(); });
  $('disconnect').onclick = () => task(async () => { await ctrl.disconnect(); renderAll(); });
  $('hardware-confirmed').onchange = () => { ctrl.hardwareConfirmed = $('hardware-confirmed').checked; if (!ctrl.hardwareConfirmed) { pointer = null; ctrl.stop().catch(error); } renderDevice(); };
  $('arm').onclick = event => task(() => ctrl.arm(selected, {trusted: event.isTrusted}));
  $('capture').onclick = () => task(async () => {
    if (!ctrl.bus?.opened || ctrl.bus.broken) throw new Error('请连接设备后重新读取当前位置，不能采纳旧缓存');
    await ctrl.fresh(selected, ctrl.valid(ctrl.epoch));
    const s = ctrl.states.get(selected); if (!s || s.error) throw new Error('没有可用的当前位置');
    C.setEntry(project, shape, selected, true, s.position); dirty(); renderAll();
  });
  for (const [id, delta] of [['minus5', -5], ['minus1', -1], ['plus1', 1], ['plus5', 5]]) $(id).onclick = event => task(() => ctrl.jog(delta, {trusted: event.isTrusted}));
  function stopGesture() { pointer = null; if (ctrl.holding) ctrl.stop().catch(error); }
  function heartbeat() { if (pointer !== null) { ctrl.heartbeat(); requestAnimationFrame(heartbeat); } }
  $('hold').onpointerdown = event => {
    if (event.button !== 0 || uiBusy || ctrl.busy || pointer !== null) return;
    event.preventDefault(); pointer = event.pointerId; $('hold').setPointerCapture(pointer); heartbeat();
    ctrl.hold(() => C.entry(project, shape, selected)?.position, {trusted: event.isTrusted}).catch(error).finally(() => { pointer = null; renderDevice(); });
  };
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) $('hold').addEventListener(type, stopGesture);
  window.addEventListener('pointerup', stopGesture);
  // Keyboard uses explicit one-count buttons; the hold gesture is pointer-only.
  $('stop').onclick = () => { pointer = null; ctrl.stop().catch(error); };
  $('end').onclick = () => task(() => ctrl.endAxis());
  $('release').onclick = event => task(() => ctrl.endAxis(true, {trusted: event.isTrusted}));
  $('jaw-clearance').onchange = () => { try { const raw = $('jaw-clearance').value, value = raw === '' ? null : C.integer(Number(raw), 0, 4095, '下颌避让位置'); project.safety.jawClearance = value; project.safety.oralConfirmed = false; $('oral-confirmed').checked = false; dirty(); } catch (e) { error(e); } };
  $('oral-confirmed').onchange = () => { project.safety.oralConfirmed = $('oral-confirmed').checked; dirty(); };
  window.addEventListener('blur', stopGesture);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState !== 'visible') stopGesture(); });
  window.addEventListener('pagehide', () => ctrl.cancel());
  navigator.serial?.addEventListener('disconnect', event => { if (event.target === ctrl.bus?.port) { ctrl.cancel(); ctrl.bus.fail(new CalibratorIO.SerialFault('USB端口已断开')); } });
  text('browser-support', globalThis.isSecureContext && navigator.serial ? '浏览器支持Web Serial。只在点击连接并授权后访问USB。' : '可离线编辑和模拟。真机连接请用桌面Chrome/Edge及包内本机启动器。');
  project = C.fromRuntime(D.formalRuntime, null, '标准头小翌12.2_过滤±5.json'); renderAll();
  setInterval(() => ctrl.poll(), 250);
  // Read-only inspection hook used by the offline browser tests; no port opener exposed.
  globalThis.CalibratorApp = {get project() { return project; }, get shape() { return shape; }, ctrl, report};
})();
