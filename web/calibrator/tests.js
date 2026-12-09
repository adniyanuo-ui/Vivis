(async () => {
  const C=CalibratorCore,I=CalibratorIO,M=CalibratorMotion,D=CALIBRATOR_TEST_DEVICES;
  const results=[],sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const ok=(v,m='assertion failed')=>{if(!v)throw new Error(m);};
  const eq=(a,b)=>ok(JSON.stringify(a)===JSON.stringify(b),`${JSON.stringify(a)} != ${JSON.stringify(b)}`);
  const rejects=async fn=>{let failed=false;try{await fn();}catch(_){failed=true;}ok(failed,'expected rejection');};
  async function test(name,fn){console.debug('标定自检',name);try{await fn();results.push({name,ok:true});}catch(e){results.push({name,ok:false,error:e.stack||String(e)});}}
  async function point(c,id,getTarget,held=()=>true,action={}) {
    let failure=null;const work=c.preview(id,getTarget,held,action).catch(e=>{failure=e;});
    try{for(let i=0;i<500&&c.operation&&!c.lastMotionReport?.atEndpoint&&!failure;i++)await sleep(20);
      if(c.operation&&!c.lastMotionReport?.atEndpoint&&!failure)throw new Error('Point did not reach the endpoint');
    }finally{await c.stop();await work;}
    if(failure)throw failure;
  }
  const known=new Map(D.map(a=>[a.id,a]));
  const ready=(p)=>{for(const s of p.calibration.blendShapes)C.saveShape(p,s.shape,known);return p;};
  async function fixture(){const port=new CalibratorDemo.DemoPort(),c=new M.Controller(()=>{},{probeTimeoutMs:2});await c.connect(port);return{port,c};}
  await test('New calibration has all 52 posSize zero and no saved expressions',()=>{const p=C.blank();eq(p.calibration.blendShapes.length,52);ok(p.calibration.blendShapes.every(s=>s.posSize===0&&s.positions.length===0));eq(p.savedShapes,[]);});
  await test('Partial work is draft-only, retaining pending progress and bounds',async()=>{const p=C.blank();C.setEntry(p,C.names()[0],2,true,2100);await rejects(()=>C.runtime(p,known));C.saveShape(p,C.names()[0],known);p.limits=[{id:2,min:1900,max:2547}];eq(C.importData(JSON.stringify(p),'draft.json'),{...p,name:'draft'});});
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
  await test('No oral confirmation stage; explicit oral single-axis preview works',async()=>{const{port,c}=await fixture();try{await point(c,31,()=>2046,()=>true);ok(port.writes.some(w=>w.id===31&&w.address===42));ok(!port.writes.some(w=>w.id!==31));}finally{await c.disconnect();}});
  await test('Release before takeover cannot enable or move an axis',async()=>{const{port,c}=await fixture();try{await point(c,2,()=>2100,()=>false);eq(port.writes.length,0);}finally{await c.disconnect();}});
  await test('Stop cancels future segments and restores exact original zero RAM speed',async()=>{const{port,c}=await fixture();try{port.devices.get(2).b.set([0,0],46);let held=true;const op=c.preview(2,()=>2200,()=>held);await sleep(350);held=false;await c.stop();await op;eq(I.u16(port.devices.get(2).b,46),0);const count=port.writes.length;await sleep(150);eq(port.writes.length,count);ok(I.u16(port.devices.get(2).b,56)<2200);}finally{await c.disconnect();}});
  await test('Single-axis trial does not alter EEPROM, acceleration or other axes',async()=>{const{port,c}=await fixture();try{const before=[...port.devices.values()].map(d=>[...d.b.slice(0,40),d.b[41]]);await point(c,2,()=>2048,()=>true);eq([...port.devices.values()].map(d=>[...d.b.slice(0,40),d.b[41]]),before);ok(port.writes.every(w=>w.id===2&&[40,42,46].includes(w.address)));}finally{await c.disconnect();}});
  await test('Out-of-bounds target, unsupported model and alarms cannot trial',async()=>{const{port,c}=await fixture();try{await rejects(()=>c.preview(2,()=>3000,()=>true));const d=port.devices.get(2);d.b[3]=0;await rejects(()=>c.preview(2,()=>2048,()=>true));d.b[3]=9;d.b[65]=4;await rejects(()=>c.preview(2,()=>2048,()=>true));eq(port.writes.length,0);}finally{await c.disconnect();}});
  await test('Repeated corruption and disconnect never replay targets on a new connection',async()=>{const{port,c}=await fixture();try{port.corruptReads=2;await rejects(()=>c.preview(2,()=>2100,()=>true));ok(c.bus.broken);const next=new CalibratorDemo.DemoPort();await c.connect(next);eq(next.writes.length,0);}finally{await c.disconnect();}});
  await test('A failed connection closes the port; reconnect starts with reads only',async()=>{
    const port=new CalibratorDemo.DemoPort(),c=new M.Controller(()=>{},{probeTimeoutMs:2});port.corruptReads=2;
    await rejects(()=>c.connect(port));ok(port.closed);ok(!c.bus&&!c.ready&&!c.busy);eq(port.writes.length,0);
    const next=new CalibratorDemo.DemoPort();try{await c.connect(next);ok(c.ready);eq(next.writes.length,0);}finally{await c.disconnect();}
  });
  await test('Manual library is independent of 52 shapes, sorted, and stores only endpoint fields',()=>{
    const p=C.blankLibrary();eq(p.expressions.map(s=>s.name),['微笑','大笑','悲伤','生气','担忧']);ok(!p.calibration);
    C.setEntry(p,'pose_1',45,true,2050);C.setEntry(p,'pose_1',2,true,2047);
    eq(C.shape(p,'pose_1').positions,[{id:2,position:2047},{id:45,position:2050}]);eq(C.visibleIds(p,'pose_1',[45,3,2],false),[2,45]);eq(C.visibleIds(p,'pose_1',[45,3,2],true),[2,3,45]);
    eq(Object.keys(p.expressions[0]).sort(),['description','familyId','id','name','posSize','positions']);C.describe(p,'pose_1','微笑，适合轻松问候');C.saveShape(p,'pose_1',known);ok(C.saved(p).includes('pose_1'));
  });
  await test('Library add/rename preserves poses and refuses duplicate or empty names',async()=>{
    const p=C.blankLibrary(),id=C.addExpression(p,'期待');C.setEntry(p,id,2,true,2100);C.rename(p,id,'得意');eq(C.shape(p,id).positions,[{id:2,position:2100}]);
    await rejects(()=>C.rename(p,id,'微笑'));await rejects(()=>C.rename(p,id,'  '));await rejects(()=>C.addExpression(p,'大笑'));
    eq(C.shape(p,id).name,'得意');
  });
  await test('Partial library downloads require a filename and reopen without losing unfinished work',async()=>{
    const p=C.blankLibrary();await rejects(()=>C.libraryFile(p));p.name='小翌表情库12.3';C.setEntry(p,'pose_2',2,true,2100);
    const out=C.libraryFile(p,{draft:true}),copy=C.importData(JSON.stringify(out),'小翌表情库12.3.json');eq(out.savedExpressions,[]);ok(!Object.hasOwn(out,'name'));eq(C.projectFile(copy),out);eq(copy.name,p.name);
    await rejects(()=>C.runtime(p,known));C.setEntry(p,'pose_2',2,false,2100);eq(C.shape(p,'pose_2').posSize,0);
  });
  await test('Library imports reject malformed IDs, counts, progress, undefined fields and duplicate names',async()=>{
    for(const mutate of [p=>p.expressions[0].unused=true,p=>p.expressions[0].posSize=1,p=>p.expressions[1].id='pose_1',p=>p.expressions[1].name='微笑',p=>p.savedExpressions=['missing'],p=>p.version='99.0.0']){
      const p=C.blankLibrary();mutate(p);await rejects(()=>C.importData(JSON.stringify(p),'bad.json'));
    }
  });
  await test('Library endpoint save respects actual bounds; cached files preserve originals for correction',async()=>{
    const p=C.blankLibrary();p.name='未完成';C.setEntry(p,'pose_1',2,true,3000);await rejects(()=>C.saveShape(p,'pose_1',known));
    eq(C.libraryFile(p,{draft:true}).expressions[0].positions[0].position,3000);eq(C.saved(p),[]);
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
  await test('Missing first response can recover, while a CRC-valid wrong ID cannot be retried',async()=>{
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
    const{port,c}=await fixture();try{await point(c,2,()=>2048,()=>true);ok(port.tx.filter(p=>p[4]===2).every(p=>p[6]<=2));}
    finally{await c.disconnect();}
  });
  async function smallFixture(options={}){const port=new CalibratorDemo.DemoPort({devices:[D.find(a=>a.id===2)],...options}),c=new M.Controller(()=>{},{probeTimeoutMs:2});await c.connect(port);return{port,c};}
  async function waitForTakeover(c,port){for(let i=0;i<200&&!(c.phase==='moving'&&port.devices.get(2).b[40]===1);i++)await sleep(10);ok(c.phase==='moving'&&port.devices.get(2).b[40]===1,'Expected actual single-axis takeover');await sleep(30);}
  await test('Stop waits through a finite settling delay before restoring the original 1000 speed',async()=>{
    const{port,c}=await smallFixture({settleMs:300});port.devices.get(2).b.set(I.bytes16(1000),46);let run=true;
    const original=c.bus.restoreSpeed.bind(c.bus);let checked=false;
    c.bus.restoreSpeed=async(...args)=>{const s=await c.bus.feedback(2);ok(!s.moving&&s.measuredSpeedRaw===0);checked=true;return original(...args);};
    try{const work=c.preview(2,()=>2200,()=>run);await waitForTakeover(c,port);run=false;await c.stop();await work;ok(checked);eq(I.u16(port.devices.get(2).b,46),1000);ok(c.ready);ok(c.bus.history.some(e=>e.type==='settle_sample'&&e.moving));}
    finally{await c.disconnect();}
  });
  await test('Persistent unsettled motion preserves low speed and reports the ID/original speed immediately',async()=>{
    const{port,c}=await smallFixture({settleMs:5000});port.devices.get(2).b.set(I.bytes16(1000),46);
    try{const work=c.preview(2,()=>2200,()=>true);await waitForTakeover(c,port);await c.stop();await rejects(()=>work);ok(!c.ready);eq(c.phase,'fault');eq(I.u16(port.devices.get(2).b,46),M.POLICY.speed);ok(c.motionFault.includes('ID2')&&c.motionFault.includes('1000'));await rejects(()=>c.preview(2,()=>2053,()=>true));}
    finally{await c.disconnect();}
  });
  await test('Reconnect is read-only; the same port/axis can finish a recorded speed restoration',async()=>{
    const{port,c}=await smallFixture({settleMs:5000});port.devices.get(2).b.set(I.bytes16(1000),46);
    try{const work=c.preview(2,()=>2200,()=>true);await waitForTakeover(c,port);await c.stop();await rejects(()=>work);port.settleMs=0;port.devices.get(2).settleUntil=0;
      const n=port.writes.length;await c.connect(port);eq(port.writes.length,n);await point(c,2,()=>2048,()=>true);eq(I.u16(port.devices.get(2).b,46),1000);}
    finally{await c.disconnect();}
  });
  await test('Over-ten-count jumps or nonzero measured speed never pass stop confirmation',async()=>{
    const{c}=await smallFixture();let pos=2047;
    try{const state=c.states.get(2);c.feedback=async()=>({...state,stamp:performance.now(),position:pos+=11,moving:0,measuredSpeedRaw:0});await rejects(()=>c.waitForStop(2,()=>true));
      c.feedback=async()=>({...state,stamp:performance.now(),moving:0,measuredSpeedRaw:1});await rejects(()=>c.waitForStop(2,()=>true));}
    finally{await c.disconnect();}
  });
  await test('Continuous preview reverses between the two selected endpoints and stops without later goals',async()=>{
    const{port,c}=await smallFixture();let run=true;
    try{const work=c.preview(2,()=>2053,()=>run,{continuous:true});let reversed=false;
      for(let i=0;i<140;i++){await sleep(60);const goals=port.writes.filter(w=>w.address===42).map(w=>I.u16(w.values,0)),n=goals.indexOf(2053);if(n>=0&&goals.slice(n+1).includes(2047)){reversed=true;break;}}
      ok(reversed);ok(c.operation);run=false;await c.stop();await work;const n=port.writes.length;await sleep(150);eq(port.writes.length,n);ok(port.writes.every(w=>w.id===2&&[40,42,46].includes(w.address)));eq(I.u16(port.devices.get(2).b,46),600);}
    finally{await c.disconnect();}
  });
  await test('Equal or out-of-physical-range endpoints are rejected before any writes',async()=>{
    const{port,c}=await smallFixture();try{await rejects(()=>c.preview(2,()=>2047,()=>true,{continuous:true}));port.devices.get(2).b.set(I.bytes16(2060),9);port.devices.get(2).position=2070;port.devices.get(2).b.set(I.bytes16(2070),56);await rejects(()=>c.preview(2,()=>2100,()=>true,{continuous:true}));eq(port.writes.length,0);}
    finally{await c.disconnect();}
  });
  await test('Neutral is fixed at 2047 and is not a second editable/exported endpoint',()=>{
    eq(C.NEUTRAL,2047);ok(!C.setPreviewStart);for(const p of [C.blank(),C.blankLibrary()]){const name=C.key(C.entries(p)[0]);C.setEntry(p,name,2,true,2100);const copy=C.importData(JSON.stringify(p),'partial.json');eq(C.shape(copy,name).positions,[{id:2,position:2100}]);ok(!copy.previewStarts);}
  });
  await test('Point sends its full endpoint once at 300; 301 and arbitrary writes are refused',async()=>{
    eq(M.POLICY.speed,300);const{port,c}=await smallFixture();try{await point(c,2,()=>2100,()=>true);const goals=port.writes.filter(w=>w.address===42);ok(goals.every(w=>I.u16(w.values,4)===300));
      await rejects(()=>I.allowed(I.packet(254,131,[42,6,2,...I.bytes16(2100),0,0,...I.bytes16(301)])));eq(c.lastMotionReport.commands.filter(w=>w.stage==='endpoint'&&w.position===2100).length,1);ok(!c.lastMotionReport.commands.some(w=>w.stage==='segment'));}
    finally{await c.disconnect();}
  });
  await test('A new port never inherits an old device speed recovery record',async()=>{
    const{port,c}=await smallFixture();c.pendingRestores.set(port,new Map([[2,{id:2,speed:1000,temporarySpeed:300,model:521,min:known.get(2).min,max:known.get(2).max}]]));
    const next=new CalibratorDemo.DemoPort({devices:[D.find(a=>a.id===2)]});next.devices.get(2).b.set(I.bytes16(300),46);
    try{await c.connect(next);await point(c,2,()=>2048,()=>true);eq(I.u16(next.devices.get(2).b,46),300);}
    finally{await c.disconnect();}
  });
  async function homeFixture(ids=[2,6,9,24,32,33,34]){const port=new CalibratorDemo.DemoPort({devices:D.filter(a=>ids.includes(a.id))}),c=new M.Controller(()=>{},{probeTimeoutMs:2});await c.connect(port);return{port,c};}
  await test('Both reported axes ID2 and ID6 wait for settlement before restoring 1000',async()=>{
    const{port,c}=await homeFixture([2,6]);try{port.settleMs=300;for(const id of [2,6]){port.devices.get(id).b.set(I.bytes16(1000),46);await point(c,id,()=>2053,()=>true);eq(I.u16(port.devices.get(id).b,46),1000);}ok(c.ready);}finally{await c.disconnect();}
  });
  await test('Home primes before enabling, then sends one full 300 destination to every connected ID',async()=>{
    const{port,c}=await homeFixture();const before=[...port.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]);
    for(const[id,d]of port.devices){d.position=id===33?2039:Math.min(known.get(id).max,2055);d.b.set(I.bytes16(d.position),56);d.b.set(I.bytes16(1000),46);}
    try{await c.home(()=>true);ok(c.ready);for(const[id,d]of port.devices){ok(Math.abs(I.u16(d.b,56)-C.NEUTRAL)<=1);eq(I.u16(d.b,46),1000);}
      eq([...port.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]),before);
      const enabled=port.writes.findIndex(w=>w.address===40);eq(port.writes.slice(0,enabled).filter(w=>w.address===42).length,port.devices.size);
      const packets=port.tx.filter(p=>p[4]===131&&p[5]===42);eq(packets.length,2);eq(c.lastMotionReport.commands.map(w=>w.stage),['prime','endpoint']);ok(c.lastMotionReport.commands.every(w=>w.readbackConfirmed));eq(M.HOME.speed,300);
      for(const tx of packets){const ids=[];for(let k=7;k<tx.length-1;k+=7){ids.push(tx[k]);eq(I.u16(tx,k+5),300);}eq(ids,[...port.devices.keys()]);}
      for(let k=7;k<packets[1].length-1;k+=7)eq(I.u16(packets[1],k+1),2047);
    }finally{await c.disconnect();}
  });
  await test('Home preflight rejects invalid neutral, uncommissioned speed or moving axis without writes',async()=>{
    for(const type of ['neutral','phase','moving','invalid_encoder']){const{port,c}=await homeFixture([2]);try{const d=port.devices.get(2);if(type==='neutral')d.b.set(I.bytes16(2060),9);if(type==='phase')d.b[18]=0;if(type==='moving'){d.b[40]=1;d.b.set(I.bytes16(2200),42);}if(type==='invalid_encoder'){d.position=5000;d.b.set(I.bytes16(5000),56);}await rejects(()=>c.home(()=>true));eq(port.writes.length,0);}finally{await c.disconnect();}}
  });
  await test('Stopping home never resends the neutral destination and restores only after all axes stop',async()=>{
    const{port,c}=await homeFixture([2,6]);for(const d of port.devices.values()){d.position=2100;d.b.set(I.bytes16(2100),56);}
    try{const work=c.home(()=>true);for(let i=0;i<300&&c.phase!=='moving';i++)await sleep(10);ok(c.phase==='moving');await c.stop();await work;ok(c.ready);const count=port.writes.length;await sleep(180);eq(port.writes.length,count);for(const d of port.devices.values())eq(I.u16(d.b,46),600);ok(!c.message.includes('已回中位'));}finally{await c.disconnect();}
  });
  await test('One unsettled home axis prevents restoration of every faster original speed',async()=>{
    const{port,c}=await homeFixture([2,6]);port.settleMs=5000;for(const d of port.devices.values())d.b.set(I.bytes16(1000),46);
    try{const work=c.home(()=>true);for(let i=0;i<300&&c.phase!=='moving';i++)await sleep(10);ok(c.phase==='moving');await c.stop();await rejects(()=>work);ok(!c.ready);ok(c.motionFault.includes('ID2')&&c.motionFault.includes('ID6'));ok(!port.writes.some(w=>w.address===46));for(const d of port.devices.values())eq(I.u16(d.b,46),300);}finally{await c.disconnect();}
  });
  await test('Home groups reject duplicate IDs, nonzero time and excessive speed, including long echoed packets',async()=>{
    const entry=id=>[id,...I.bytes16(2047),0,0,...I.bytes16(60)];
    await rejects(()=>I.allowed(I.packet(254,131,[42,6,...entry(2),...entry(2)])));
    const wrong=entry(2);wrong[3]=1;await rejects(()=>I.allowed(I.packet(254,131,[42,6,...wrong])));
    const port=new CalibratorDemo.DemoPort(),bus=new I.Bus(port);await bus.open();
    try{const targets=new Map(D.map(d=>[d.id,2047]));await bus.goals(targets,60);ok(!bus.broken);ok(port.tx.some(p=>p.length>32));await rejects(()=>bus.goals(targets,301));}finally{await bus.close();}
  });
  await test('Arrival ignores target error and needs five at-most-ten comparisons over six spaced readings',()=>{
    const a=new M.ArrivalWindow(2200);eq([1000,1009,1018,1027,1036,1045].map((p,i)=>a.push(p,i*200)),[false,false,false,false,false,true]);
    const b=new M.ArrivalWindow(2200);eq([1000,1009,1020,1020,1020,1020,1020,1020].map((p,i)=>b.push(p,i*200)),[false,false,false,false,false,false,false,true]);
    const c=new M.ArrivalWindow(2200);eq([0,20,40,60,80,100].map(t=>c.push(1000,t)),[false,false,false,false,false,false]);
    eq([200,400,600,800,1000].map(t=>c.push(1000,t)),[false,false,false,false,true]);
  });
  await test('Group arrival checks every axis and requires simultaneous qualified windows',()=>{
    const a=new M.GroupArrival(new Map([[2,2200],[3,2000]])),state=(x,y,t)=>new Map([[2,{position:x,stamp:t}],[3,{position:y,stamp:t}]]);
    eq(Array.from({length:6},(_,i)=>a.push(state(2100+i*11,1990,i*200))),[false,false,false,false,false,false]);
    eq(a.snapshot().find(s=>s.id===3).positions,Array(6).fill(1990));
    eq([1,2,3,4,5].map(i=>a.push(state(2155,1990,1000+i*200))),[false,false,false,false,true]);
    eq(a.push(state(2166,1990,2200)),false);
  });
  await test('Only offsets over thirty create one non-blocking warning per real axis',()=>{
    const c=new M.Controller();c.ready=true;const s={id:17,min:1500,max:2500,goal:2080,position:2050};c.offsetWarning(s);eq(c.warningText,'');
    c.offsetWarning({...s,goal:2081});eq(c.warningText,'舵机ID17位置有31偏差！');eq(c.warnings.size,1);c.offsetWarning({...s,goal:2081});eq(c.warnings.size,1);ok(c.ready&&!c.cancelled&&c.phase==='idle');
    c.offsetWarning({...s,goal:2079});eq(c.warningText,'');
    c.offsetWarning({...s,goal:0});eq(c.warningText,'舵机ID17位置有2050偏差！');
  });
  await test('Linked speeds share a duration, never exceed 300, and preserve neutral endpoints',()=>{
    const starts=new Map([[2,2047],[3,2047],[4,2047]]),targets=new Map([[2,2647],[3,1747],[4,2047]]),p=M.posePlan(starts,targets);
    eq(p.seconds,2);eq([...p.speeds],[[2,300],[3,150],[4,1]]);eq([...targets],[[2,2647],[3,1747],[4,2047]]);
    eq([...M.posePlan(starts,starts).speeds.values()],[1,1,1]);
  });
  await test('One group packet carries individual capped speeds and refuses incomplete or faster speed maps',async()=>{
    const port=new CalibratorDemo.DemoPort({devices:D.filter(a=>[2,3].includes(a.id))}),bus=new I.Bus(port);await bus.open();
    try{await bus.goals(new Map([[2,2100],[3,2000]]),new Map([[2,300],[3,150]]));
      eq(port.writes.map(w=>[w.id,I.u16(w.values,0),I.u16(w.values,4)]),[[2,2100,300],[3,2000,150]]);
      const n=port.writes.length;await rejects(()=>bus.goals(new Map([[2,2100],[3,2000]]),new Map([[2,300]])));
      await rejects(()=>bus.goals(new Map([[2,2100]]),new Map([[2,301]])));eq(port.writes.length,n);
    }finally{await bus.close();}
  });
  return results;
})();
