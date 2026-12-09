/* Endpoint data only. No EEPROM writes, AFS or weight mixing. */
(() => {
  'use strict';
  const SCHEMA = 'yinao-calibration-draft-2.0';
  const LIBRARY_SCHEMA = 'yinao-expression-library-2.0',LEGACY_LIBRARY_SCHEMA='yinao-expression-library-1.0';
  const IDS = Array.from({length: 254}, (_, i) => i);
  const NEUTRAL = 2047;
  const clone = value => JSON.parse(JSON.stringify(value));
  const integer = (v, lo, hi, label) => {
    if (!Number.isInteger(v) || v < lo || v > hi) throw new Error(`${label}必须是${lo}—${hi}的整数`);
    return v;
  };
  function parseJSON(text,maxLength=4*1024*1024) {
    if (!Number.isInteger(maxLength)||maxLength<1||maxLength>16*1024*1024||typeof text !== 'string' || text.length > maxLength) throw new Error('文件过大或不是文本');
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
  const names = () => CALIBRATOR_DATA.channels.slice();
  function calibration(raw) {
    if (!raw || raw.version !== '1.0.0' || raw.shapeSize !== 52 || !Array.isArray(raw.blendShapes) || raw.blendShapes.length !== 52) throw new Error('请选择包含52个表情的标定JSON或本工具草稿');
    const known = new Set(names()), seen = new Set();
    const blendShapes = raw.blendShapes.map(s => {
      if (!s || !known.has(s.shape) || seen.has(s.shape) || !Array.isArray(s.positions) || s.positions.length > 254 || s.posSize !== s.positions.length) throw new Error('表情名称、数量或posSize不正确');
      seen.add(s.shape); const ids = new Set();
      const positions = s.positions.map(p => {
        if (!p || ids.has(p.id)) throw new Error('表情中有重复舵机');
        integer(p.id, 0, 253, '舵机ID'); integer(p.position, 0, 4095, '端点'); ids.add(p.id);
        return {id:p.id, position:p.position};
      });
      return {posSize:positions.length, positions, shape:s.shape};
    });
    return {blendShapes, shapeSize:52, version:'1.0.0'};
  }
  function blank(name = '新标定') {
    return {schema:SCHEMA, name, calibration:{blendShapes:names().map(shape => ({posSize:0, positions:[], shape})), shapeSize:52, version:'1.0.0'}, savedShapes:[], limits:[]};
  }
  const isLibrary = p => [LIBRARY_SCHEMA,LEGACY_LIBRARY_SCHEMA].includes(p?.schema);
  const entries = p => isLibrary(p) ? p.expressions : p.calibration.blendShapes;
  const key = s => s.id ?? s.shape;
  const saved = p => isLibrary(p) ? p.savedExpressions : p.savedShapes;
  function blankLibrary() {
    const labels=['微笑','大笑','悲伤','生气','担忧'];
    return {schema:LIBRARY_SCHEMA,version:'2.0.0',name:'',families:labels.map((name,i)=>({id:`family_${i+1}`,name})),expressions:labels.map((name,i)=>({id:`pose_${i+1}`,familyId:`family_${i+1}`,name,description:'',posSize:0,positions:[]})),savedExpressions:[],limits:[]};
  }
  const family=(p,id)=>p.families.find(f=>f.id===(shape(p,id)?.familyId??id));
  const children=(p,familyId)=>p.expressions.filter(e=>e.familyId===familyId);
  const expressionLabel=(p,e)=>{const f=family(p,e.id);return children(p,f.id).length===1?f.name:`${f.name} / ${e.name}`;};
  const expressionIdentity=(p,e)=>[family(p,e.id).name,e.name];
  const uniqueId=prefix=>`${prefix}_${crypto.randomUUID()}`;
  function description(value) {if(typeof value!=='string'||value.length>2000)throw Error('表情描述应为不超过2000字的文本');return value;}
  function describe(p,id,value){if(!isLibrary(p))throw Error('只有综合表情可以填写描述');const e=shape(p,id);if(!e)throw Error('没有这个表情');e.description=description(value);p.savedExpressions=p.savedExpressions.filter(k=>k!==id);}
  function upgradeLibrary(raw) {
    const p=clone(raw);if(p.schema!==LEGACY_LIBRARY_SCHEMA)return p;
    if(p.version!=='1.0.0'||!Array.isArray(p.expressions))throw Error('旧表情库格式不正确');
    const names=new Set(),oldIds=new Set(p.expressions.map(e=>e?.id));p.families=p.expressions.map((e,i)=>{if(!e||Object.keys(e).some(k=>!['id','name','description','posSize','positions'].includes(k)))throw Error('旧综合表情包含未定义字段');const name=expressionName(e.name);if(names.has(name))throw Error('综合表情名称重复');names.add(name);let id=`family_${i+1}`,suffix=2;while(oldIds.has(id))id=`family_${i+1}_${suffix++}`;return {id,name};});
    p.expressions=p.expressions.map((e,i)=>({...e,familyId:p.families[i].id,description:e.description===undefined?'':e.description}));p.schema=LIBRARY_SCHEMA;p.version='2.0.0';return p;
  }
  function expressionName(value) {
    if (typeof value !== 'string' || !value.trim() || value.trim().length > 60) throw new Error('表情名称应为1—60字');
    return value.trim();
  }
  function rename(p,id,name) {
    if (!isLibrary(p)) throw new Error('只有综合表情可以改名');
    name=expressionName(name);
    const s=shape(p,id);if(!s)throw new Error('没有这个表情');const f=family(p,id);
    if(children(p,f.id).length===1)return renameFamily(p,f.id,name);
    if(children(p,f.id).some(e=>e.id!==id&&e.name===name))throw Error('家族内已有同名子表情');s.name=name;
  }
  function renameFamily(p,id,name){name=expressionName(name);const f=family(p,id);if(!f)throw Error('没有这个表情家族');if(p.families.some(x=>x.id!==f.id&&x.name===name))throw Error('已有同名表情家族');f.name=name;const list=children(p,f.id);if(list.length===1)list[0].name=name;}
  function addExpression(p,name) {
    if (!isLibrary(p)) throw new Error('请先切换到综合表情库');
    name=expressionName(name);
    if(p.families.some(s=>s.name===name))throw new Error('已有同名表情家族');
    if(p.expressions.length>=256)throw new Error('一个表情库最多256个表情');
    const f={id:uniqueId('family'),name};p.families.push(f);const s={id:uniqueId('pose'),familyId:f.id,name,description:'',posSize:0,positions:[]};p.expressions.push(s);return s.id;
  }
  function addChild(p,familyId){const f=family(p,familyId);if(!f)throw Error('没有这个表情家族');if(p.expressions.length>=256)throw Error('一个表情库最多256个子表情');let i=children(p,f.id).length+1;while(children(p,f.id).some(e=>e.name===`子表情${i}`))i++;const e={id:uniqueId('pose'),familyId:f.id,name:`子表情${i}`,description:'',posSize:0,positions:[]};p.expressions.push(e);return e.id;}
  function copyChild(p,id,targetFamilyId){const original=shape(p,id),f=family(p,targetFamilyId);if(!original||!f)throw Error('请选择有效的子表情和目标家族');if(p.expressions.length>=256)throw Error('一个表情库最多256个子表情');let name=original.name.slice(0,55)+' 副本',i=2;while(children(p,f.id).some(e=>e.name===name))name=original.name.slice(0,50)+` 副本${i++}`;const e={...clone(original),id:uniqueId('pose'),familyId:f.id,name};p.expressions.push(e);return e.id;}
  function deleteChild(p,id){const e=shape(p,id);if(!e)throw Error('没有这个子表情');if(p.expressions.length===1)throw Error('请至少保留一个表情家族');const f=family(p,id);p.expressions=p.expressions.filter(x=>x.id!==id);p.savedExpressions=p.savedExpressions.filter(x=>x!==id);const list=children(p,f.id);if(!list.length)p.families=p.families.filter(x=>x.id!==f.id);else if(list.length===1)list[0].name=f.name;return list[0]?.id??p.expressions[0].id;}
  function validate(raw) {
    if (!raw || ![SCHEMA,LIBRARY_SCHEMA,LEGACY_LIBRARY_SCHEMA].includes(raw.schema) || typeof raw.name !== 'string' || (!isLibrary(raw)&&!raw.name.trim()) || raw.name.length > 100) throw new Error('草稿或文件名称不正确');
    const p = isLibrary(raw)?upgradeLibrary(raw):clone(raw);
    if(isLibrary(p)) {
      if(p.version!=='2.0.0'||!Array.isArray(p.expressions)||!p.expressions.length||p.expressions.length>256||!Array.isArray(p.families)||!p.families.length||p.families.length>256)throw new Error('表情库版本、家族或表情数量不正确');
      const validId=id=>typeof id==='string'&&/^[a-zA-Z0-9_-]{1,64}$/.test(id),families=new Map(),familyNames=new Set();
      for(const f of p.families){if(!f||!validId(f.id)||families.has(f.id)||Object.keys(f).some(k=>!['id','name'].includes(k)))throw Error('表情家族ID重复或无效');f.name=expressionName(f.name);if(familyNames.has(f.name))throw Error('表情家族名称重复');families.set(f.id,f);familyNames.add(f.name);}
      const ids=new Set(),labels=new Set();
      for(const s of p.expressions) {
        if(!s||!validId(s.id)||ids.has(s.id)||families.has(s.id)||!families.has(s.familyId))throw new Error('子表情ID重复、无效或未关联家族');
        ids.add(s.id);s.name=expressionName(s.name);const label=JSON.stringify([s.familyId,s.name]);if(labels.has(label))throw new Error('家族内子表情名称重复');labels.add(label);s.description=description(s.description);
        if(Object.keys(s).some(k=>!['id','familyId','name','description','posSize','positions'].includes(k)))throw new Error('综合表情包含未定义字段');
        if(!Array.isArray(s.positions)||s.positions.length>254||s.posSize!==s.positions.length)throw new Error('posSize必须与参与舵机数一致');
        const axes=new Set();
        for(const a of s.positions){if(!a||axes.has(a.id))throw new Error('综合表情中有重复舵机');integer(a.id,0,253,'舵机ID');integer(a.position,0,4095,'位置');axes.add(a.id);}
        s.positions.sort((a,b)=>a.id-b.id);
      }
      for(const f of p.families){const list=children(p,f.id);if(!list.length)throw Error('表情家族至少需要一个子表情');if(list.length===1&&list[0].name!==f.name)throw Error('单一子表情名称应与家族一致');}
    } else p.calibration = calibration(p.calibration);
    const progress=saved(p),keys=entries(p).map(key);
    if (!Array.isArray(progress) || new Set(progress).size !== progress.length || progress.some(s => !keys.includes(s))) throw new Error('文件保存进度不正确');
    if (!Array.isArray(p.limits) || p.limits.length > 254) throw new Error('草稿限位资料不正确');
    const ids = new Set();
    for (const a of p.limits) {
      integer(a.id,0,253,'舵机ID'); integer(a.min,0,4095,'物理下限'); integer(a.max,0,4095,'物理上限');
      if (ids.has(a.id) || a.min >= a.max) throw new Error('草稿限位重复或无效'); ids.add(a.id);
    }
    return p;
  }
  function fileBaseName(value) {
    if(typeof value!=='string'||!value.trim()||value.trim().length>100)throw new Error('请先填写文件名（1—100字）');
    let base=value.trim().replace(/\.json$/i,'');
    // The draft marker is added on download, not part of the editable name.
    // Preserve a browser's duplicate-download suffix, e.g. " (1)".
    let previous;
    do{previous=base;base=base.replace(/\.草稿(?=(?: \(\d+\))?$)/,'');}while(base!==previous);
    base=base.replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').slice(0,80).replace(/[. ]+$/,'');
    if(!base)throw new Error('请填写有效的文件名');
    return base;
  }
  function importData(text, filename) {
    const d = parseJSON(text);
    // The on-disk name is authoritative; old top-level name metadata is unused.
    if ([SCHEMA,LIBRARY_SCHEMA,LEGACY_LIBRARY_SCHEMA].includes(d?.schema))return validate({...d,name:fileBaseName(filename)});
    const p = blank(fileBaseName(filename)); p.calibration = calibration(d); p.savedShapes = p.calibration.blendShapes.map(s => s.shape); return p;
  }
  function projectFile(p) {
    // Keep the filename in page state only. Expression names remain intact.
    const file=validate(p);delete file.name;return file;
  }
  const shape = (p, name) => entries(p).find(s => key(s) === name);
  function endpoint(p,name,id) {
    const s=shape(p,name);if(!s)throw new Error('没有这个表情');
    return s.positions.find(a=>a.id===id)?.position??NEUTRAL;
  }
  function setEntry(p, name, id, selected, value) {
    integer(id,0,253,'舵机ID'); integer(value,0,4095,'端点'); const s = shape(p,name); if (!s) throw new Error('没有这个表情');
    const existing = s.positions.find(x => x.id === id);
    if (!selected) s.positions = s.positions.filter(x => x.id !== id);
    else if (existing) existing.position = value;
    else { s.positions.push({id,position:value}); s.positions.sort((a,b) => a.id-b.id); }
    s.posSize = s.positions.length;
    const field=isLibrary(p)?'savedExpressions':'savedShapes';p[field]=p[field].filter(n => n !== name);
  }
  function boundsError(s, limits) {
    for (const p of s.positions) {
      const l = limits.get(p.id);
      if (!l || l.error) return `ID${p.id}没有读到物理限位，请连接后再保存`;
      if (p.position < l.min || p.position > l.max) return `ID${p.id}端点${p.position}超出物理限位${l.min}—${l.max}`;
    }
    return null;
  }
  function saveShape(p, name, limits) {
    const s = shape(p,name), error = boundsError(s,limits); if (error) throw new Error(error);
    if(isLibrary(p)&&!s.description.trim())throw Error('请填写当前子表情的描述 description');
    if (!saved(p).includes(name)) saved(p).push(name);
  }
  function runtime(p, limits) {
    p = validate(p);
    if(isLibrary(p))throw new Error('综合表情库请使用“保存表情库”');
    if (p.savedShapes.length !== 52) throw new Error(`已保存${p.savedShapes.length}/52个表情；请继续设置，或先保存草稿`);
    for (const s of p.calibration.blendShapes) { const error = boundsError(s,limits); if (error) throw new Error(`${s.shape}：${error}`); }
    return clone(p.calibration);
  }
  function visibleIds(p, name, inventory, showAll) {
    const rows=shape(p,name).positions,available=new Set(inventory);
    return (showAll || rows.length === 0 ? [...available] : rows.map(x=>x.id)).filter(id=>available.has(id)).sort((a,b)=>a-b);
  }
  function libraryFile(p,{draft=false}={}) {
    if(!isLibrary(p))throw new Error('不是综合表情库');
    if(!p.name.trim())throw new Error('请先填写表情库文件名，例如“小翌表情库12.3”');
    const file=projectFile(p);if(!draft){const missing=file.expressions.filter(e=>!e.description.trim());if(missing.length)throw Error(`请填写表情描述 description：${missing.map(e=>expressionLabel(file,e)).join('、')}；未完成可保存草稿`);}return file;
  }
  globalThis.CalibratorCore = {SCHEMA,LIBRARY_SCHEMA,LEGACY_LIBRARY_SCHEMA,IDS,NEUTRAL,clone,integer,parseJSON,names,blank,blankLibrary,isLibrary,entries,key,saved,rename,renameFamily,addExpression,addChild,copyChild,deleteChild,family,children,expressionLabel,expressionIdentity,describe,validate,calibration,fileBaseName,importData,projectFile,shape,endpoint,setEntry,boundsError,saveShape,runtime,visibleIds,libraryFile};
})();
