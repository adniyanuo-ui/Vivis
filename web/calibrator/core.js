/* Calibration data only. Runtime weight mixing remains authoritative Python. */
(() => {
  'use strict';
  const SCHEMA = 'yinao-calibration-project-1.0';
  const IDS = Array.from({length: 35}, (_, i) => i + 2);
  const NECK = new Set([32, 33, 34]);
  const ORAL = new Set([29, 31, 35, 36]);
  const clone = value => JSON.parse(JSON.stringify(value));
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const integer = (v, lo, hi, label) => {
    if (!Number.isInteger(v) || v < lo || v > hi) throw new Error(`${label}必须是${lo}—${hi}的整数`);
    return v;
  };
  function parseJSON(text) {
    if (typeof text !== 'string' || text.length > 4 * 1024 * 1024) throw new Error('文件过大或不是文本');
    text = text.replace(/^\uFEFF/, '');
    let i = 0;
    const space = () => { while (/\s/.test(text[i] || '') && i < text.length) i++; };
    function value(depth) {
      if (depth > 64) throw new Error('JSON嵌套过深');
      space(); const ch = text[i];
      if (ch === '"') {
        const start = i++;
        while (i < text.length) {
          if (text[i] === '\\') { i += 2; continue; }
          if (text[i++] === '"') return JSON.parse(text.slice(start, i));
        }
        throw new Error('JSON字符串未结束');
      }
      if (ch === '{') {
        i++; const result = Object.create(null), keys = new Set(); space();
        if (text[i] === '}') { i++; return result; }
        for (;;) {
          space(); if (text[i] !== '"') throw new Error('JSON对象键必须是字符串');
          const key = value(depth + 1);
          if (keys.has(key) || ['__proto__', 'constructor', 'prototype'].includes(key)) throw new Error(`重复或不允许的JSON键：${key}`);
          keys.add(key); space(); if (text[i++] !== ':') throw new Error('JSON缺少冒号');
          result[key] = value(depth + 1); space();
          const sep = text[i++]; if (sep === '}') return result;
          if (sep !== ',') throw new Error('JSON对象分隔符无效');
        }
      }
      if (ch === '[') {
        i++; const result = []; space(); if (text[i] === ']') { i++; return result; }
        for (;;) {
          if (result.length > 5000) throw new Error('JSON数组过长');
          result.push(value(depth + 1)); space(); const sep = text[i++];
          if (sep === ']') return result;
          if (sep !== ',') throw new Error('JSON数组分隔符无效');
        }
      }
      for (const [word, result] of [['true', true], ['false', false], ['null', null]]) {
        if (text.slice(i, i + word.length) === word) { i += word.length; return result; }
      }
      const match = text.slice(i).match(/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/);
      if (match) { i += match[0].length; const n = Number(match[0]); if (Number.isFinite(n)) return n; }
      throw new Error(`JSON值无效，位置${i}`);
    }
    const result = value(0); space(); if (i !== text.length) throw new Error('JSON末尾有多余内容');
    return result;
  }
  function names() { return globalThis.CALIBRATOR_DATA.channels.slice(); }
  function axisBase(id) {
    const row = globalThis.CALIBRATOR_DATA.roles.find(a => a.id === id);
    return {id, name: row?.name || `舵机${id}`, modelExpected: id >= 31 && id <= 35 ? 10760 : 521,
      neutral: 2047, fileMin: null, fileMax: null};
  }
  function blank(name = '新标定工程') {
    return {schema: SCHEMA, name, version: 1, axes: IDS.map(axisBase),
      shapes: names().map(shape => ({shape, positions: []})),
      safety: {oralConfirmed: false, jawClearance: null, tongueNeutral: 2047},
      sources: [], updatedAt: new Date().toISOString()};
  }
  function validShapeList(rows, key) {
    if (!Array.isArray(rows) || rows.length !== 52) throw new Error('必须包含52个基础表情');
    const known = new Set(names()), seen = new Set();
    for (const row of rows) {
      if (!row || !known.has(row[key]) || seen.has(row[key])) throw new Error(`未知或重复表情：${row?.[key]}`);
      seen.add(row[key]);
    }
  }
  function positions(rows, allowed = IDS) {
    if (!Array.isArray(rows) || rows.length > 35) throw new Error('舵机条目数无效');
    const seen = new Set(), valid = new Set(allowed);
    return rows.map(r => {
      if (!r || !valid.has(r.id) || seen.has(r.id)) throw new Error(`无效或重复舵机ID：${r?.id}`);
      seen.add(r.id); return {id: r.id, position: integer(r.position, 0, 4095, '位置')};
    });
  }
  function fromAFS(data, sourceName = '导入.afs') {
    if (!data || data.version !== '1.0.0' || data.shapeSize !== 52) throw new Error('不支持的AFS版本或表情数量');
    validShapeList(data.blenShapes, 'blendShape');
    const p = blank(sourceName.replace(/\.afs$/i, '')), metadata = new Map();
    p.shapes = data.blenShapes.map(s => {
      const rows = positions(s.servoInofs);
      for (const a of s.servoInofs) {
        const info = {id: a.id, name: String(a.descZh || a.descEn || `舵机${a.id}`).slice(0, 80),
          fileMin: integer(a.minPosition, 0, 4095, '文件下限'), fileMax: integer(a.maxPosition, 0, 4095, '文件上限')};
        if (info.fileMin > info.fileMax) throw new Error(`ID${a.id}文件上下限颠倒`);
        if (metadata.has(a.id) && JSON.stringify(metadata.get(a.id)) !== JSON.stringify(info)) throw new Error(`ID${a.id}在AFS中重复保存的资料冲突，请先核对`);
        metadata.set(a.id, info);
      }
      return {shape: s.blendShape, positions: rows.filter(r => r.position !== 2047)};
    });
    p.axes = p.axes.map(a => ({...a, ...(metadata.get(a.id) || {})}));
    p.sources.push({name: sourceName, format: 'afs', participation: '按非中位建议，需核对', importedAt: new Date().toISOString(), original: clone(data)});
    return p;
  }
  function fromRuntime(data, base = null, sourceName = '导入.json') {
    if (!data || data.version !== '1.0.0' || data.shapeSize !== 52) throw new Error('不支持的运行JSON版本或表情数量');
    validShapeList(data.blendShapes, 'shape'); const p = base ? clone(base) : blank(sourceName.replace(/\.json$/i, ''));
    p.shapes = data.blendShapes.map(s => {
      const values = positions(s.positions);
      if (s.posSize !== values.length) throw new Error(`${s.shape}的posSize与条目数不一致`);
      return {shape: s.shape, positions: values};
    });
    p.sources.push({name: sourceName, format: 'runtime-json', participation: '保留全部显式参与项，包括中位端点', importedAt: new Date().toISOString()});
    return validate(p);
  }
  function validate(raw) {
    if (!raw || raw.schema !== SCHEMA || raw.version !== 1) throw new Error('不支持的标定工程格式');
    const p = clone(raw);
    if (typeof p.name !== 'string' || !p.name.trim() || p.name.length > 100) throw new Error('工程名称应为1—100字');
    if (!Array.isArray(p.axes) || p.axes.length !== 35) throw new Error('工程必须有35轴资料，未参与轴也需保留');
    const seen = new Set();
    for (const a of p.axes) {
      if (!IDS.includes(a.id) || seen.has(a.id)) throw new Error('工程轴ID无效或重复');
      seen.add(a.id); integer(a.neutral, 0, 4095, '中位');
      if (typeof a.name !== 'string' || a.name.length > 80) throw new Error('轴名称无效');
      if (a.modelExpected !== axisBase(a.id).modelExpected) throw new Error(`ID${a.id}型号预期不匹配本版适配器`);
      for (const k of ['fileMin', 'fileMax']) if (a[k] !== null) integer(a[k], 0, 4095, '工程范围');
      if ((a.fileMin === null) !== (a.fileMax === null) || a.fileMin > a.fileMax) throw new Error('工程范围无效');
    }
    validShapeList(p.shapes, 'shape'); p.shapes = p.shapes.map(s => ({shape: s.shape, positions: positions(s.positions)}));
    if (!p.safety || typeof p.safety.oralConfirmed !== 'boolean') throw new Error('机构约束资料无效');
    integer(p.safety.tongueNeutral, 0, 4095, '舌部中位');
    if (p.safety.jawClearance !== null) integer(p.safety.jawClearance, 0, 4095, '开口避让位置');
    if (!Array.isArray(p.sources) || p.sources.length > 30) throw new Error('来源记录无效或过多');
    return p;
  }
  function importData(text, name, base = null) {
    const d = parseJSON(text);
    if (!d || typeof d !== 'object' || Array.isArray(d)) throw new Error('文件根节点必须是JSON对象');
    if (d.schema === SCHEMA) return validate(d);
    if (own(d, 'blenShapes')) return fromAFS(d, name);
    if (own(d, 'blendShapes')) return fromRuntime(d, base, name);
    throw new Error('未识别文件格式，请选择AFS、运行JSON或本工具的工程JSON');
  }
  function entry(project, shape, id) { return project.shapes.find(s => s.shape === shape)?.positions.find(p => p.id === id); }
  function setEntry(project, shape, id, selected, position) {
    integer(id, 2, 36, 'ID'); integer(position, 0, 4095, '位置');
    const s = project.shapes.find(s => s.shape === shape); if (!s) throw new Error('表情不存在');
    s.positions = s.positions.filter(p => p.id !== id);
    if (selected) s.positions.push({id, position});
    s.positions.sort((a, b) => a.id - b.id); project.updatedAt = new Date().toISOString();
  }
  function runtime(project) {
    const p = validate(project);
    return {blendShapes: p.shapes.map(s => ({posSize: s.positions.length, positions: clone(s.positions), shape: s.shape})), shapeSize: 52, version: '1.0.0'};
  }
  function audit(project, live = new Map()) {
    const issues = []; const axes = new Map(project.axes.map(a => [a.id, a]));
    for (const a of project.axes) if (a.neutral !== 2047) issues.push({kind: 'neutral', severity: 'error', id: a.id, message: '当前Orin配置未核验非2047中位'});
    for (const s of project.shapes) for (const e of s.positions) {
      const a = axes.get(e.id), state = live.get(e.id);
      if (NECK.has(e.id)) issues.push({kind: 'neck', severity: 'error', shape: s.shape, id: e.id, target: e.position, message: '当前52通道播放器不接管颈部，需另行处理'});
      if (a.fileMin !== null && (e.position < a.fileMin || e.position > a.fileMax)) issues.push({kind: 'file-limit', severity: 'warning', shape: s.shape, id: e.id, target: e.position, min: a.fileMin, max: a.fileMax, message: '超出导入文件范围'});
      if (state && !state.error && (e.position < state.min || e.position > state.max)) issues.push({kind: 'device-limit', severity: 'error', shape: s.shape, id: e.id, target: e.position, min: state.min, max: state.max, message: '超出本次读到的EEPROM范围'});
    }
    if (!live.size) issues.push({kind: 'unverified', severity: 'warning', message: '未连接设备，本工程尚未做本次硬件核对'});
    return {schema: 'yinao-calibration-check-1.0', checkedAt: new Date().toISOString(), project: project.name,
      mappingPolicy: '运行时以Orin现有Python为准；网页仅记录位置端点',
      shapes: 52, participatingEntries: project.shapes.reduce((n, s) => n + s.positions.length, 0),
      fileConflicts: issues.filter(i => i.kind === 'file-limit').length,
      deviceConflicts: issues.filter(i => i.kind === 'device-limit').length,
      realHardwareVerified: live.size === 35 && [...live.values()].every(s => !s.error && s.source === 'serial'),
      issues, device: [...live.values()].map(s => ({...s}))};
  }
  globalThis.CalibratorCore = {SCHEMA, IDS, NECK, ORAL, clone, integer, parseJSON, names, blank, fromAFS, fromRuntime,
    validate, importData, entry, setEntry, runtime, audit};
})();
