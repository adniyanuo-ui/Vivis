(async () => {
  const C=CalibratorCore,I=CalibratorIO,M=CalibratorMotion,D=CALIBRATOR_TEST_DEVICES;
  const results=[],sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const ok=(v,m='assertion failed')=>{if(!v)throw new Error(m);};
  const eq=(a,b)=>ok(JSON.stringify(a)===JSON.stringify(b),`${JSON.stringify(a)} != ${JSON.stringify(b)}`);
  const rejects=async fn=>{let failed=false;try{await fn();}catch(_){failed=true;}ok(failed,'expected rejection');};
  async function test(name,fn){console.debug('标定自检',name);try{await fn();results.push({name,ok:true});}catch(e){results.push({name,ok:false,error:e.stack||String(e)});}}
  const known=new Map(D.map(a=>[a.id,a]));
  const ready=(p)=>{for(const s of p.calibration.blendShapes)C.saveShape(p,s.shape,known);return p;};
  async function fixture(){const port=new CalibratorDemo.DemoPort(),c=new M.Controller(()=>{},{probeTimeoutMs:2});await c.connect(port);return{port,c};}
  await test('New calibration has all 52 posSize zero and no saved expressions',()=>{const p=C.blank();eq(p.calibration.blendShapes.length,52);ok(p.calibration.blendShapes.every(s=>s.posSize===0&&s.positions.length===0));eq(p.savedShapes,[]);});
  await test('Partial work is draft-only, retaining pending progress and bounds',async()=>{const p=C.blank();C.setEntry(p,C.names()[0],2,true,2100);await rejects(()=>C.runtime(p,known));C.saveShape(p,C.names()[0],known);p.limits=[{id:2,min:1900,max:2547}];eq(C.importData(JSON.stringify(p),'draft.json'),p);});
  await test('Empty shape shows all IDs; populated shape shows only its N IDs',()=>{const p=C.blank(),n=C.names()[0];eq(C.visibleIds(p,n,[2,3,4],false),[2,3,4]);C.setEntry(p,n,2,true,2047);C.setEntry(p,n,4,true,2047);eq(C.visibleIds(p,n,[2,3,4],false),[2,4]);eq(C.visibleIds(p,n,[2,3,4],true),[2,3,4]);});
  await test('Explicit neutral survives save, draft reopening and formal export',()=>{const p=C.blank(),n=C.names()[0];C.setEntry(p,n,2,true,2047);ready(p);const out=C.runtime(C.importData(JSON.stringify(p),'draft.json'),known);eq(out.blendShapes[0].positions,[{id:2,position:2047}]);});
  await test('Removing the last selected servo restores zero and all IDs pending',()=>{const p=C.blank(),n=C.names()[0];C.setEntry(p,n,2,true,2100);C.saveShape(p,n,known);C.setEntry(p,n,2,false,2100);eq(C.shape(p,n).posSize,0);ok(!p.savedShapes.includes(n));eq(C.visibleIds(p,n,[2,3],false),[2,3]);});
  await test('Out-of-physical-limit values cannot be saved or exported',async()=>{for(const v of [1899,2548]){const p=C.blank(),n=C.names()[0];C.setEntry(p,n,2,true,v);await rejects(()=>C.saveShape(p,n,known));p.savedShapes=C.names();await rejects(()=>C.runtime(p,known));}});
  await test('Unknown physical limits block selected endpoints, not draft preservation',async()=>{const p=C.blank();C.setEntry(p,C.names()[0],2,true,2047);await rejects(()=>C.saveShape(p,C.names()[0],new Map()));eq(C.validate(p).calibration.blendShapes[0].posSize,1);});
  await test('All device IDs may be recorded, independent of AFS/model-by-ID guesses',()=>{const p=C.blank(),n=C.names()[0];C.setEntry(p,n,45,true,2050);const limits=new Map([[45,{id:45,min:1900,max:2200}]]);for(const name of C.names())C.saveShape(p,name,limits);eq(C.runtime(p,limits).blendShapes[0].positions,[{id:45,position:2050}]);});
  await test('Reject AFS, duplicate JSON keys, wrong posSize and duplicate IDs',async()=>{
    await rejects(()=>C.importData('{"blenShapes":[],"shapeSize":52,"version":"1.0.0"}','old.afs'));
    await rejects(()=>C.importData('{"shapeSize":52,"shapeSize":52}','bad.json'));
    const p=C.blank();p.calibration.blendShapes[0].posSize=1;await rejects(()=>C.calibration(p.calibration));
    const q=C.blank();q.calibration.blendShapes[0].positions=[{id:2,position:2047},{id:2,position:2047}];q.calibration.blendShapes[0].posSize=2;await rejects(()=>C.calibration(q.calibration));
  });
  await test('No silent filtering of near-neutral/neutral values during JSON roundtrip',()=>{const p=C.blank(),n=C.names()[0];for(const[id,v]of[[2,2046],[3,2047],[4,2048]])C.setEntry(p,n,id,true,v);const raw=p.calibration;eq(C.importData(JSON.stringify(raw),'test.json').calibration,raw);});
  await test('Packet whitelist rejects EEPROM, acceleration and arbitrary register writes',async()=>{for(const a of [5,6,9,11,21,41,48,55])await rejects(()=>I.allowed(I.packet(254,131,[a,1,2,1])));});
  await test('Absent PING is expected; two failed reads still fault the link',async()=>{const p=new CalibratorDemo.DemoPort(),b=new I.Bus(p,{probeTimeoutMs:2,timeoutMs:15});await b.open();try{eq(await b.probe(200),null);ok(!b.broken);p.dropReads=2;await rejects(()=>b.read(2,9,2));ok(b.broken);eq(p.writes.length,0);}finally{await b.close();}});
  await test('Discover every actual ID, including non-default 45, using only read/PING',async()=>{const{port,c}=await fixture();try{eq(c.states.size,D.length);ok(c.states.has(45));ok(!c.states.has(36));eq(port.writes.length,0);eq(port.tx.filter(p=>p[4]===1).length,254);ok(port.tx.every(p=>[1,2].includes(p[4])));}finally{await c.disconnect();}});
  await test('EEPROM bounds and reported ID are read from each actual servo',async()=>{const{port,c}=await fixture();try{for(const[id,s]of c.states){eq(s.deviceId,id);eq(s.min,known.get(id).min);eq(s.max,known.get(id).max);}}finally{await c.disconnect();}});
  await test('No oral confirmation stage; explicit oral single-axis preview works',async()=>{const{port,c}=await fixture();try{await c.preview(31,()=>2046,()=>true);ok(port.writes.some(w=>w.id===31&&w.address===42));ok(!port.writes.some(w=>w.id!==31));}finally{await c.disconnect();}});
  await test('Release before takeover cannot enable or move an axis',async()=>{const{port,c}=await fixture();try{await c.preview(2,()=>2100,()=>false);eq(port.writes.length,0);}finally{await c.disconnect();}});
  await test('Stop cancels future segments and restores exact original zero RAM speed',async()=>{const{port,c}=await fixture();try{port.devices.get(2).b.set([0,0],46);let held=true;const op=c.preview(2,()=>2200,()=>held);await sleep(350);held=false;await c.stop();await op;eq(I.u16(port.devices.get(2).b,46),0);const count=port.writes.length;await sleep(150);eq(port.writes.length,count);ok(I.u16(port.devices.get(2).b,56)<2200);}finally{await c.disconnect();}});
  await test('Single-axis trial does not alter EEPROM, acceleration or other axes',async()=>{const{port,c}=await fixture();try{const before=[...port.devices.values()].map(d=>[...d.b.slice(0,40),d.b[41]]);await c.preview(2,()=>2048,()=>true);eq([...port.devices.values()].map(d=>[...d.b.slice(0,40),d.b[41]]),before);ok(port.writes.every(w=>w.id===2&&[40,42,46].includes(w.address)));}finally{await c.disconnect();}});
  await test('Out-of-bounds target, unsupported model, alarms and coupled neck cannot trial',async()=>{const{port,c}=await fixture();try{await rejects(()=>c.preview(2,()=>3000,()=>true));await rejects(()=>c.preview(32,()=>2048,()=>true));const d=port.devices.get(2);d.b[3]=0;await rejects(()=>c.preview(2,()=>2048,()=>true));d.b[3]=9;d.b[65]=4;await rejects(()=>c.preview(2,()=>2048,()=>true));eq(port.writes.length,0);}finally{await c.disconnect();}});
  await test('Repeated corruption and disconnect never replay targets on a new connection',async()=>{const{port,c}=await fixture();try{port.corruptReads=2;await rejects(()=>c.preview(2,()=>2100,()=>true));ok(c.bus.broken);const next=new CalibratorDemo.DemoPort();await c.connect(next);eq(next.writes.length,0);}finally{await c.disconnect();}});
  await test('A failed connection closes the port; reconnect starts with reads only',async()=>{
    const port=new CalibratorDemo.DemoPort(),c=new M.Controller(()=>{},{probeTimeoutMs:2});port.corruptReads=2;
    await rejects(()=>c.connect(port));ok(port.closed);ok(!c.bus&&!c.ready&&!c.busy);eq(port.writes.length,0);
    const next=new CalibratorDemo.DemoPort();try{await c.connect(next);ok(c.ready);eq(next.writes.length,0);}finally{await c.disconnect();}
  });
  await test('Manual library is independent of 52 shapes, sorted, and full-intensity only',()=>{
    const p=C.blankLibrary();eq(p.expressions.map(s=>s.name),['微笑','大笑','悲伤','生气','担忧']);ok(!p.calibration);
    C.setEntry(p,'pose_1',45,true,2050);C.setEntry(p,'pose_1',2,true,2047);
    eq(C.shape(p,'pose_1').positions,[{id:2,position:2047},{id:45,position:2050}]);eq(C.visibleIds(p,'pose_1',[45,3,2],false),[2,3,45]);
    eq(p.expressions[0].intensity,1);C.saveShape(p,'pose_1',known);ok(C.saved(p).includes('pose_1'));
  });
  await test('Library add/rename preserves poses and refuses duplicate or empty names',async()=>{
    const p=C.blankLibrary(),id=C.addExpression(p,'期待');C.setEntry(p,id,2,true,2100);C.rename(p,id,'得意');eq(C.shape(p,id).positions,[{id:2,position:2100}]);
    await rejects(()=>C.rename(p,id,'微笑'));await rejects(()=>C.rename(p,id,'  '));await rejects(()=>C.addExpression(p,'大笑'));
    eq(C.shape(p,id).name,'得意');
  });
  await test('Partial library downloads require a filename and reopen without losing unfinished work',async()=>{
    const p=C.blankLibrary();await rejects(()=>C.libraryFile(p));p.name='小翌表情库12.3';C.setEntry(p,'pose_2',2,true,2100);
    const out=C.libraryFile(p);eq(out.savedExpressions,[]);eq(C.importData(JSON.stringify(out),'小翌表情库12.3.json'),p);
    await rejects(()=>C.runtime(p,known));C.setEntry(p,'pose_2',2,false,2100);eq(C.shape(p,'pose_2').posSize,0);
  });
  await test('Library imports reject malformed IDs, counts, progress, strength and duplicate names',async()=>{
    for(const mutate of [p=>p.expressions[0].intensity=.5,p=>p.expressions[0].posSize=1,p=>p.expressions[1].id='pose_1',p=>p.expressions[1].name='微笑',p=>p.savedExpressions=['missing'],p=>p.version='2.0.0']){
      const p=C.blankLibrary();mutate(p);await rejects(()=>C.importData(JSON.stringify(p),'bad.json'));
    }
  });
  await test('Library endpoint save respects actual bounds; cached files preserve originals for correction',async()=>{
    const p=C.blankLibrary();p.name='未完成';C.setEntry(p,'pose_1',2,true,3000);await rejects(()=>C.saveShape(p,'pose_1',known));
    eq(C.libraryFile(p).expressions[0].positions[0].position,3000);eq(C.saved(p),[]);
  });
  await test('A stalled write faults the link without replaying later goals',async()=>{
    const port=new CalibratorDemo.DemoPort(),bus=new I.Bus(port,{timeoutMs:20});await bus.open();const writer=bus.writer;
    try{bus.writer={write:()=>new Promise(()=>{})};await rejects(()=>bus.sync(2,42,[...I.bytes16(2100),0,0,...I.bytes16(30)]));ok(bus.broken);await rejects(()=>bus.read(2,9,2));eq(port.writes.length,0);}
    finally{bus.writer=writer;await bus.close();}
  });
  await test('One damaged READ is queried once more; only a fresh valid response is returned',async()=>{
    const p=new CalibratorDemo.DemoPort(),b=new I.Bus(p,{timeoutMs:15});await b.open();
    try{p.corruptNext=true;eq([...await b.read(2,9,2)],I.bytes16(known.get(2).min));ok(!b.broken);eq(p.tx.length,2);eq(p.writes.length,0);eq(b.history.filter(e=>e.type==='read_retry').length,1);}
    finally{await b.close();}
  });
  await test('Missing first response can recover, while wrong ID cannot be retried',async()=>{
    const p=new CalibratorDemo.DemoPort(),b=new I.Bus(p,{timeoutMs:15});await b.open();
    try{p.dropNext=true;eq([...await b.read(2,9,2)],I.bytes16(known.get(2).min));p.wrongIdNext=true;const n=p.tx.length;await rejects(()=>b.read(2,9,2));ok(b.broken);eq(p.tx.length,n+1);eq(p.writes.length,0);}
    finally{await b.close();}
  });
  await test('Corrupt length and ID12 onsite checksum failures are rejected before a valid retry',async()=>{
    for(const raw of [[255,255,12,4,0,80,2,149],[255,255,12,0,0,0,1,238]]){
      const p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:15});await b.open();
      try{p.dropNext=true;const read=b.read(12,36,2);await sleep(2);b.feed(Uint8Array.from(raw));const data=await read;eq([...data],[...p.devices.get(12).b.slice(36,38)]);ok(!b.broken);eq(p.tx.length,2);eq(p.writes.length,0);}
      finally{await b.close();}
    }
  });
  await test('Old packets are drained before retry and cannot become the next register value',async()=>{
    const p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();
    try{p.dropNext=true;const read=b.read(2,9,2);await sleep(2);b.feed(I.packet(2,0,[1,2]).map((v,i,a)=>i===a.length-1?v^1:v));
      setTimeout(()=>b.feed(I.packet(2,0,[99,99])),8);
      eq([...await read],I.bytes16(known.get(2).min));eq([...await b.read(2,11,2)],I.bytes16(known.get(2).max));ok(b.history.some(e=>e.type==='drained'));}
    finally{await b.close();}
  });
  await test('Frequent faults exceed the read-quality budget; cancellation prevents retry',async()=>{
    const p=new CalibratorDemo.DemoPort(),b=new I.Bus(p,{timeoutMs:15});await b.open();
    try{b.readRequests=100;b.readFailures=5;p.corruptNext=true;await rejects(()=>b.read(2,9,2));ok(b.broken);eq(p.tx.length,1);}
    finally{await b.close();}
    const q=new CalibratorDemo.DemoPort(),c=new I.Bus(q,{timeoutMs:15});await c.open();let permit=true;
    try{q.corruptNext=true;const read=c.read(2,9,2,()=>permit);await sleep(4);permit=false;await rejects(()=>read);eq(q.tx.length,1);eq(q.writes.length,0);}
    finally{await c.close();}
  });
  await test('All controller reads stay short, including feedback and goal readback',async()=>{
    const{port,c}=await fixture();try{await c.preview(2,()=>2048,()=>true);ok(port.tx.filter(p=>p[4]===2).every(p=>p[6]<=2));}
    finally{await c.disconnect();}
  });
  return results;
})();
