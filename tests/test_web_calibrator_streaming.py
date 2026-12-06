"""Fault replay and programme/manual speed separation. Virtual serial only."""
import json
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from web_calibrator_browser import Browser
from build_web_calibrator import build

class StreamingTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.folder=ROOT/'outputs/calibration_tests/streaming_0_3_1';cls.folder.mkdir(parents=True,exist_ok=True);cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)
 @classmethod
 def tearDownClass(cls):cls.b.close()
 def setUp(self):
  self.b.open((self.package/'标定工具.html').as_uri())
  self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:12,model:521,min:1000,max:3000},{id:31,model:11272,min:1500,max:2200}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())
 def test_01_wire_time_quiet_before_read_and_no_loss(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort(),b=new I.Bus(p,{timeoutMs:25}),command=p.command.bind(p);let deadline=0,early=0;p.command=async raw=>{if(raw[4]===131)deadline=performance.now()+raw.length*.01+2;else if(raw[4]===2&&performance.now()<deadline-.1)early++;await command(raw)};await b.open();await b.goals(new Map([[12,2100],[31,2000]]),300);const q=b.history.filter(e=>e.type==='post_write_quiet'),out={early,quiet:q.length,retries:b.history.filter(e=>e.type==='read_retry').length};await b.close();return out})()""")
  self.assertEqual(r['early'],0);self.assertEqual(r['quiet'],1);self.assertEqual(r['retries'],0)
 def test_02_speed_cap_is_session_bound_and_manual_stays_300(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort(),b=new I.Bus(p);await b.open();let active=true;const permit=()=>active,auth=b.beginStream([12],1200,permit),errors=[];try{I.allowed(I.packet(254,131,[42,6,12,...I.bytes16(2100),0,0,...I.bytes16(1200)]))}catch(e){errors.push('manual')};await b.streamGoals(new Map([[12,2100]]),1200,permit,auth);try{await b.streamGoals(new Map([[31,2000]]),1200,permit,auth)}catch(e){errors.push('ids')};active=false;try{await b.streamGoals(new Map([[12,2200]]),1200,permit,auth)}catch(e){errors.push('cancel')};b.endStream(auth);active=true;try{await b.streamGoals(new Map([[12,2200]]),1200,permit,auth)}catch(e){errors.push('revoked')};const out={errors,speed:CalibratorIO.u16(p.devices.get(12).b,46),policy:CalibratorMotion.POLICY.speed,home:CalibratorMotion.HOME.speed,defaultSpeed:document.getElementById('programme-speed').value};await b.close();return out})()""")
  self.assertEqual(r['errors'],['manual','ids','cancel','revoked']);self.assertEqual(r['speed'],1200);self.assertEqual(r['policy'],300);self.assertEqual(r['home'],300);self.assertEqual(r['defaultSpeed'],'300')
 def test_03_changed_goals_only_and_speed_changes_are_not_suppressed(self):
  r=self.b.evaluate("""(async()=>{const p=new CalibratorDemo.DemoPort(),b=new CalibratorIO.Bus(p);await b.open();const a=b.beginStream([12,31],1200,()=>true),rows=[];rows.push(await b.streamGoals(new Map([[12,2100],[31,2000]]),1200,()=>true,a));rows.push(await b.streamGoals(new Map([[12,2100],[31,2000]]),1200,()=>true,a));rows.push(await b.streamGoals(new Map([[12,2101],[31,2000]]),1200,()=>true,a));rows.push(await b.streamGoals(new Map([[12,2101],[31,2000]]),600,()=>true,a));const out={axes:rows.map(r=>r.axes),packets:p.tx.filter(x=>x[4]===131).length};b.endStream(a);const fresh=b.beginStream([12,31],1200,()=>true);out.fresh=(await b.streamGoals(new Map([[12,2101],[31,2000]]),600,()=>true,fresh)).axes;await b.close();return out})()""")
  self.assertEqual(r['axes'],[2,0,1,2]);self.assertEqual(r['packets'],3);self.assertEqual(r['fresh'],2)
 def test_04_real_bad_length_fixture_rejected_then_fresh_read_only(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();p.dropNext=true;const read=b.read(12,42,2);await new Promise(r=>setTimeout(r,3));b.feed(Uint8Array.from([255,255,12,0,0,255,7,233]));const data=await read;const out={value:I.u16(data,0),retries:b.history.filter(e=>e.type==='read_retry').length,rejected:b.history.some(e=>e.type==='read_rejected'),writes:p.writes.length,broken:b.broken};await b.close();return out})()""")
  self.assertEqual(r['value'],2047);self.assertEqual(r['retries'],1);self.assertTrue(r['rejected']);self.assertEqual(r['writes'],0);self.assertFalse(r['broken'])
 def test_05_stream_fault_preserves_bad_packet_and_stops_audio(self):
  r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl;c.options={probeTimeoutMs:1,timeoutMs:20};const p=new CalibratorDemo.DemoPort();await c.connect(p);let started=0,stopped=0,error='',report=null;const run=c.stream({ids:[12],ranges:[[2047,2200]]},{kind:'programme',description:{name:'test'},start:()=>{started++;p.corruptReads=2},sample:()=>new Map([[12,2200]]),stop:()=>stopped++},{speed:1200}).catch(e=>{error=e.message;report=e.motionReport});await run;return {started,stopped,error,ready:c.ready,trace:report.failureTrace.filter(e=>['response_mismatch','read_rejected','fault'].includes(e.type)),meta:report.programme,speed:report.speedCap,broken:c.bus.broken}})()""")
  self.assertEqual(r['started'],1);self.assertGreater(r['stopped'],0);self.assertTrue(r['error']);self.assertFalse(r['ready']);self.assertTrue(r['broken']);self.assertTrue(any(x.get('received') for x in r['trace']));self.assertEqual(r['meta']['name'],'test');self.assertEqual(r['speed'],1200)
 def test_06_programme_1200_and_stop_restore_original_zero(self):
  r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();p.devices.get(12).b.set(CalibratorIO.bytes16(0),46);c.options.probeTimeoutMs=1;await c.connect(p);let started=false;const run=c.stream({ids:[12],ranges:[[2047,2300]]},{kind:'programme',start:()=>started=true,sample:()=>new Map([[12,2300]]),stop:()=>{}},{speed:1200});while(!started)await new Promise(r=>setTimeout(r,5));await new Promise(r=>setTimeout(r,250));await c.stop();await run;return {ready:c.ready,report:c.lastMotionReport,speed:CalibratorIO.u16(p.devices.get(12).b,46),writes:p.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,4))}})()""")
  self.assertTrue(r['ready']);self.assertEqual(r['speed'],0);self.assertIn(1200,r['writes']);self.assertEqual(r['report']['speedCap'],1200);self.assertGreater(r['report']['targetRanges'][0]['sent'][1],2100)
 def test_07_camera_uses_authorized_1200_independently_of_programme_selection(self):
  r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);let count=0;await c.stream({ids:[12],ranges:[[2047,2100]]},{kind:'camera',sample:()=>count++>4?null:new Map([[12,2100]]),stop:()=>{}},{speed:300});return {speed:c.lastMotionReport.speedCap,writes:p.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,4))}})()""")
  self.assertEqual(r['speed'],1200);self.assertIn(1200,r['writes']);self.assertTrue(all(v in [300,1200] for v in r['writes']))

 def test_08_ui_speed_choice_reaches_runtime_with_original_work(self):
  r=self.b.evaluate("""(async()=>{const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),M=CalibratorVerifyMath,c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const cal=CalibratorCore.blank().calibration,s=cal.blendShapes.find(s=>s.shape==='JawOpen');s.positions=[{id:12,position:2300}];s.posSize=1;const programme=JSON.parse($('verification-resources').textContent).programmes[0],motion=await CalibratorVerification.generator(cal,programme),work={schema:'yinao-verification-work-1.0',id:'speed-ui',name:'test_宇飞剧本',calibration:cal,programmeId:programme.id,audioHash:programme.audioHash,...motion};work.targetsHash=await M.hash(M.decode(work.targets));await CalibratorVerification.db('readwrite',s=>s.clear());await CalibratorVerification.db('readwrite',s=>s.put(work));await CalibratorVerification.refresh();$('mode-verification').click();await pause(30);globalThis.AudioContext=class{constructor(){this.created=performance.now()/1000;this.state='running';this.destination={}}get currentTime(){return performance.now()/1000-this.created}resume(){return Promise.resolve()}decodeAudioData(){return Promise.resolve({duration:27.4333125})}getOutputTimestamp(){return {contextTime:this.currentTime}}createBufferSource(){return {connect(){},disconnect(){},start(){},stop(){}}}close(){return Promise.resolve()}};$('programme-speed').value='1200';$('play-work').click();for(let i=0;i<500&&c.phase!=='moving';i++)await pause(10);const disabled=$('programme-speed').disabled;await pause(100);$('stop-work').click();await c.operation;return {speed:c.lastMotionReport.speedCap,disabled,name:c.lastMotionReport.programme.name,originalSpeed:CalibratorIO.u16(p.devices.get(12).b,46)}})()""")
  self.assertEqual(r['speed'],1200);self.assertTrue(r['disabled']);self.assertEqual(r['name'],'test_宇飞剧本');self.assertEqual(r['originalSpeed'],600)

if __name__=='__main__':unittest.main()
