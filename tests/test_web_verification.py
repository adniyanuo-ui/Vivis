"""Offline browser+virtual serial acceptance of standalone effect verification."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import time
import unittest
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from web_calibrator_browser import Browser
from build_web_calibrator import build
from calibrator_resources import resources
from vivis.motion.mapping import CompiledFaceMapping

class VerificationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.folder=ROOT/'outputs/calibration_tests/verification_0_3_0';cls.folder.mkdir(parents=True,exist_ok=True)
  cls.package=cls.folder/'client';build(cls.package);cls.browser=Browser(cls.folder)
  cls.cal=json.loads((ROOT/'web/calibrator/examples/标准头小翌12.2_过滤±5.json').read_text())
  cls.open()
  cls.sample=cls.browser.evaluate("""(async()=>{const p=JSON.parse(document.getElementById('verification-resources').textContent).programmes[0],m=await CalibratorVerification.generator(testCal,p),w={schema:'yinao-verification-work-1.0',id:'sample/wz2',name:'标准头小翌12.3_宇飞剧本',calibration:testCal,programmeId:p.id,audioHash:p.audioHash,...m};w.targetsHash=await CalibratorVerifyMath.hash(CalibratorVerifyMath.decode(w.targets));await CalibratorVerification.db('readwrite',s=>s.put(w));return w})()""")
 @classmethod
 def tearDownClass(cls):cls.browser.close()
 @classmethod
 def open(cls):
  b=cls.browser;b.open((cls.package/'标定工具.html').as_uri())
  rows=[dict(id=i,model=11272 if i==31 else 521,min=0,max=4095) for i in range(2,37)]
  b.evaluate('globalThis.CALIBRATOR_TEST_DEVICES='+json.dumps(rows)+';'+(ROOT/'web/calibrator/testing/demo.js').read_text())
  b.evaluate('globalThis.confirm=()=>true;globalThis.testCal='+json.dumps(cls.cal)+';globalThis.sampleWork='+json.dumps(getattr(cls,'sample',None))+';')
  b.evaluate("if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real port blocked')};")
 def test_01_three_original_media(self):
  r=resources();self.assertEqual([p['title'] for p in r['programmes']],['宇飞剧本','白骨夫人','给你'])
  for p in r['programmes']:
   self.assertEqual(len(base64.b64decode(p['weights'])),p['frames']*52*8)
   self.assertEqual(hashlib.sha256(base64.b64decode(p['audio'])).hexdigest(),p['audioHash'])
  self.assertEqual(hashlib.sha256(base64.b64decode(r['camera']['files']['face_landmarker.task'])).hexdigest(),'64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff')
 def test_02_bounded_math_python_parity_without_body_role_inference(self):
  self.open();b=self.browser
  channels=b.evaluate('CalibratorCore.names()')
  rng=np.random.default_rng(20261205);values=np.vstack([np.zeros((1,52)),np.eye(52),rng.random((256,52))])
  # Compare the authoritative generic branch: relabel IDs only in the reference
  # to avoid importing its device-specific jaw/eyelid/neck-role assumptions.
  shapes={s['shape']:{p['id']+100:p['position'] for p in s['positions']} for s in self.cal['blendShapes']}
  ids=sorted({i for shape in shapes.values() for i in shape})
  profile=dict(mixing='bounded_weighted_deltas',jaw_owner='all_calibrated',paired_eye_look_is_already_in_lids=False,motion_gain=1,eye_angle_endpoints_rad=None,motors=[dict(id=i,neutral=2047,safe_min=0,safe_max=4095) for i in ids])
  mapping=CompiledFaceMapping(channels+list('abcdefghi'),shapes,profile,eye_input='blendshapes')
  expected,_=mapping.map(np.column_stack([values,np.zeros((len(values),9))]))
  got=b.evaluate('(()=>{const p=CalibratorVerifyMath.compile(testCal,CalibratorCore.names());return '+json.dumps(values.tolist())+'.map(v=>CalibratorVerifyMath.map(p,v));})()')
  np.testing.assert_array_equal(np.array(got),expected)
  explicit=b.evaluate("(()=>{const c=CalibratorCore.blank().calibration;c.blendShapes[0].positions=[{id:137,position:2147}];c.blendShapes[0].posSize=1;c.blendShapes[1].positions=[{id:137,position:2047}];c.blendShapes[1].posSize=1;const p=CalibratorVerifyMath.compile(c,CalibratorCore.names()),w=new Array(52).fill(0);w[0]=w[1]=1;return CalibratorVerifyMath.map(p,w)[0]})()")
  self.assertEqual(explicit,2097)
 def test_03_generate_all_full_clips_in_worker(self):
  b=self.browser
  result=b.evaluate("""(async()=>{const R=JSON.parse(document.getElementById('verification-resources').textContent),out=[];globalThis.generated=[];for(const p of R.programmes){const m=await CalibratorVerification.generator(testCal,p),w={schema:'yinao-verification-work-1.0',id:'test/'+p.id,name:'标准头小翌12.3_'+p.title,calibration:testCal,programmeId:p.id,audioHash:p.audioHash,...m};w.targetsHash=await CalibratorVerifyMath.hash(CalibratorVerifyMath.decode(w.targets));await CalibratorVerification.verify(w);generated.push(w);out.push({name:w.name,frames:w.frames,ids:w.ids,duration:w.duration});}return out})()""")
  self.assertEqual([r['frames'] for r in result],[823,6774,15509]);self.assertTrue(all(r['ids'] for r in result))
  (self.folder/'generated_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
 def test_04_saved_work_reload_and_portable_validation(self):
  b=self.browser
  self.assertTrue(b.evaluate("(async()=>{await CalibratorVerification.db('readwrite',s=>s.clear());await CalibratorVerification.db('readwrite',s=>s.put(sampleWork));await CalibratorVerification.refresh();return document.getElementById('work-list').textContent.includes('宇飞剧本')})()"))
  b.open((self.package/'标定工具.html').as_uri())
  self.assertTrue(b.evaluate("(async()=>{await CalibratorVerification.refresh();const w=CalibratorVerification.selected;await CalibratorVerification.verify(w);return w.name==='标准头小翌12.3_宇飞剧本'})()"))
 def test_05_ui_import_make_save_switch_tabs(self):
  self.open();b=self.browser
  result=b.evaluate("""(async()=>{const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));$('mode-verification').click();await pause(30);const f=new File([JSON.stringify(testCal)],'测试标定.json',{type:'application/json'}),dt=new DataTransfer();dt.items.add(f);$('verify-calibration').files=dt.files;$('verify-calibration').dispatchEvent(new Event('change'));await pause(50);for(const c of $('programme-choices').querySelectorAll('input'))c.checked=c.value==='wz2';$('make-works').click();for(let i=0;i<500&&($('make-works').disabled||!$('work-list').textContent.includes('测试标定_宇飞剧本'));i++)await pause(20);const name=$('work-list').textContent,shown=!$('verification-page').hidden;$('mode-library').click();await pause(30);return {shown,name,lib:CalibratorCore.isLibrary(CalibratorApp.project),editor:!$('editor-main').hidden,error:$('verify-message').textContent};})()""")
  self.assertTrue(result['shown']);self.assertIn('测试标定_宇飞剧本',result['name']);self.assertTrue(result['lib']);self.assertTrue(result['editor'])
 def test_06_stream_stop_restores_speed_ram_only(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const ctrl=CalibratorApp.ctrl,port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,31].includes(d.id))});ctrl.options.probeTimeoutMs=1;await ctrl.connect(port);const plan={ids:[2,31],ranges:[[2047,2200],[2000,2047]]};let started=0,stopped=0;const source={kind:'programme',start:()=>started++,sample:()=>new Map([[2,2200],[31,2000]]),stop:()=>stopped++};const run=ctrl.stream(plan,source);while(!started)await new Promise(r=>setTimeout(r,10));await new Promise(r=>setTimeout(r,600));await ctrl.stop();await run;return {started,stopped,writes:port.writes,busy:ctrl.busy,ready:ctrl.ready,report:ctrl.lastMotionReport,speeds:[...port.devices.values()].map(d=>CalibratorIO.u16(d.b,46)),torques:[...port.devices.values()].map(d=>d.b[40])}})()""")
  self.assertEqual(r['started'],1);self.assertGreater(r['stopped'],0);self.assertFalse(r['busy']);self.assertTrue(r['ready']);self.assertGreater(r['report']['commands'],3);self.assertEqual(r['speeds'],[600,600]);self.assertEqual(r['torques'],[1,1]);self.assertTrue(all(w['address'] in [40,42,46] for w in r['writes']))
 def test_07_live_limits_and_missing_id_prevent_writes_and_audio(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const ctrl=CalibratorApp.ctrl,port=new CalibratorDemo.DemoPort({devices:[{id:137,model:521,min:1800,max:2100}]});ctrl.options.probeTimeoutMs=1;await ctrl.connect(port);let started=0,errors=[];for(const p of [{ids:[2],ranges:[[2047,2090]]},{ids:[137],ranges:[[2047,2200]]}]){try{await ctrl.stream(p,{kind:'programme',start:()=>started++,sample:()=>null,stop:()=>{}})}catch(e){errors.push(e.message)}}return {started,errors,writes:port.writes.length,ready:ctrl.ready}})()""")
  self.assertEqual(r['started'],0);self.assertEqual(r['writes'],0);self.assertEqual(len(r['errors']),2);self.assertTrue(r['ready'])
 def test_08_single_face_adapter_and_loss_filter_match_formal(self):
  self.open();b=self.browser
  r=b.evaluate("""(()=>{const M=CalibratorVerifyMath,n=CalibratorCore.names(),c=[{categoryName:'_neutral',score:.5},...n.filter(s=>s!=='TongueOut').map(s=>({categoryName:s[0].toLowerCase()+s.slice(1),score:s==='EyeBlinkLeft'?1:0}))],w=M.adapter(c,n),f=new M.Filter();f.sample(0,w,0);const samples=[.06,.15,.3,.45,.65,.85,1.1].map(t=>Array.from(f.sample(t)));let bad=false;try{M.adapter(c.slice(1),n)}catch{bad=true}return {w,samples,bad}})()""")
  self.assertTrue(r['bad']);channels=b.evaluate('CalibratorCore.names()');i=channels.index('EyeBlinkLeft');self.assertEqual(r['w'][i],1);self.assertEqual(r['w'][channels.index('TongueOut')],0);self.assertGreater(r['samples'][0][i],.6);self.assertLess(r['samples'][-1][i],.01)
 def test_09_camera_model_runs_completely_offline_and_no_face_result(self):
  self.open();b=self.browser
  expr=r"""(async()=>{
    const M=CalibratorVerifyMath,f=JSON.parse(document.getElementById('verification-resources').textContent).camera.files;
    const code=n=>new TextDecoder().decode(M.decode(f[n]));
    const src=`var exports={};${code('vision_bundle.cjs')};${code('vision_wasm_internal.js')};onmessage=async e=>{try{self.Module={wasmBinary:e.data.wasm};const model=await exports.FaceLandmarker.createFromOptions({wasmBinaryPath:'offline.wasm'},{baseOptions:{modelAssetBuffer:e.data.model,delegate:'CPU'},runningMode:'VIDEO',numFaces:1,outputFaceBlendshapes:true});const canvas=new OffscreenCanvas(640,480),r=model.detectForVideo(canvas,100);postMessage({ok:true,faces:r.faceLandmarks.length});model.close();}catch(e){postMessage({error:e.message})}}`;
    const u=URL.createObjectURL(new Blob([src],{type:'application/javascript'})),w=new Worker(u);
    return new Promise(resolve=>{const t=setTimeout(()=>{w.terminate();URL.revokeObjectURL(u);resolve({timeout:true})},25000);w.onmessage=e=>{clearTimeout(t);w.terminate();URL.revokeObjectURL(u);resolve(e.data)};w.onerror=e=>{clearTimeout(t);w.terminate();resolve({error:e.message})};w.postMessage({wasm:M.decode(f['vision_wasm_internal.wasm']),model:M.decode(f['face_landmarker.task'])});});})()"""
  r=b.evaluate(expr);self.assertTrue(r.get('ok'),r);self.assertEqual(r['faces'],0)
 def test_10_corrupt_work_rejected(self):
  b=self.browser
  r=b.evaluate("""(async()=>{await CalibratorVerification.refresh();const w=JSON.parse(JSON.stringify(sampleWork));w.targets=w.targets.slice(0,-4);try{await CalibratorVerification.verify(w);return false}catch(e){return true}})()""")
  self.assertTrue(r)

 def test_11_real_wav_decoding_all_programmes(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const c=new OfflineAudioContext(2,1,48000),p=JSON.parse(document.getElementById('verification-resources').textContent).programmes,out=[];for(const x of p){const buffer=await c.decodeAudioData(CalibratorVerifyMath.decode(x.audio).buffer);out.push({id:x.id,duration:buffer.duration,expected:x.duration,channels:buffer.numberOfChannels})}return out})()""")
  self.assertEqual(len(r),3)
  for item in r:self.assertAlmostEqual(item['duration'],item['expected'],places=4)
 def test_12_ui_audio_and_targets_cancel_together(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),ctrl=CalibratorApp.ctrl;ctrl.options.probeTimeoutMs=1;const p=new CalibratorDemo.DemoPort();await ctrl.connect(p);await CalibratorVerification.refresh();$('mode-verification').click();await pause(30);globalThis.audioTrace={starts:0,stops:0,closed:0};globalThis.AudioContext=class{constructor(){this.created=performance.now()/1000;this.state='running';this.destination={}}get currentTime(){return performance.now()/1000-this.created}resume(){return Promise.resolve()}decodeAudioData(){return Promise.resolve({duration:27.4333125})}getOutputTimestamp(){return {contextTime:this.currentTime}}createBufferSource(){return {connect(){},disconnect(){},start(){audioTrace.starts++},stop(){audioTrace.stops++}}}close(){audioTrace.closed++;return Promise.resolve()}};$('play-work').click();for(let i=0;i<1000&&ctrl.phase!=='moving';i++)await pause(10);await pause(250);const playing=ctrl.phase==='moving';$('stop-work').click();await ctrl.operation;await pause(30);return {playing,trace:audioTrace,report:ctrl.lastMotionReport,ready:ctrl.ready,late:ctrl.busy,writes:p.writes.length,message:$('verify-message').textContent,status:$('status').textContent}})()""")
  self.assertTrue(r['playing'],r);self.assertEqual(r['trace']['starts'],1);self.assertGreater(r['trace']['stops'],0);self.assertEqual(r['report']['outcome'],'cancelled');self.assertFalse(r['late']);self.assertTrue(r['ready'])
 def test_13_stop_during_preflight_has_no_writes(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort({delayMs:3,devices:[{id:2,model:521,min:1800,max:2300}]});c.options.probeTimeoutMs=1;await c.connect(p);let start=0,stop=0;const run=c.stream({ids:[2],ranges:[[2047,2200]]},{kind:'programme',start:()=>start++,sample:()=>new Map([[2,2200]]),stop:()=>stop++});await new Promise(r=>setTimeout(r,15));await c.stop();await run;return {start,stop,writes:p.writes.length,busy:c.busy}})()""")
  self.assertEqual(r['start'],0);self.assertGreater(r['stop'],0);self.assertEqual(r['writes'],0);self.assertFalse(r['busy'])
 def test_14_serial_loss_stops_output_and_never_replays(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort({devices:[{id:137,model:521,min:1800,max:2300}]});c.options.probeTimeoutMs=1;await c.connect(p);let start=0,stop=0,error='';const run=c.stream({ids:[137],ranges:[[2047,2200]]},{kind:'programme',start:()=>start++,sample:()=>new Map([[137,2200]]),stop:()=>stop++}).catch(e=>error=e.message);while(!start)await new Promise(r=>setTimeout(r,10));p.unplug();await run;const atFault=stop;const newer=new CalibratorDemo.DemoPort({devices:[{id:137,model:521,min:1800,max:2300}]});await c.connect(newer);await new Promise(r=>setTimeout(r,100));return {atFault,error,start,writes:newer.writes.length,ready:c.ready}})()""")
  self.assertGreater(r['atFault'],0);self.assertTrue(r['error']);self.assertEqual(r['start'],1);self.assertEqual(r['writes'],0);self.assertTrue(r['ready'])
 def test_15_work_backup_import_via_file_ui(self):
  self.open();b=self.browser
  r=b.evaluate("""(async()=>{const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));await CalibratorVerification.refresh();const w=CalibratorVerification.selected,p=JSON.parse($('verification-resources').textContent).programmes.find(p=>p.id===w.programmeId),value={schema:'yinao-verification-bundle-1.0',works:[{...w,audio:p.audio}]};await CalibratorVerification.db('readwrite',s=>s.clear());await CalibratorVerification.refresh();const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(value)],'backup.json',{type:'application/json'}));$('import-works').files=dt.files;$('import-works').dispatchEvent(new Event('change'));for(let i=0;i<500&&!CalibratorVerification.selected;i++)await pause(10);return {name:CalibratorVerification.selected?.name,message:$('verify-message').textContent}})()""")
  self.assertTrue(r.get('name'));self.assertEqual(r['message'],'作品已导入。')

 def test_16_saved_works_survive_full_browser_restart(self):
  profile=self.folder/'persistent-profile'
  first=Browser(self.folder,profile=profile)
  try:
   first.open((self.package/'标定工具.html').as_uri())
   first.evaluate("(async()=>{await CalibratorVerification.db('readwrite',s=>s.put("+json.dumps(self.sample)+"));})()")
  finally:first.close()
  second=Browser(self.folder,profile=profile)
  try:
   second.open((self.package/'标定工具.html').as_uri())
   self.assertTrue(second.evaluate("(async()=>{await CalibratorVerification.refresh();await CalibratorVerification.verify(CalibratorVerification.selected);return CalibratorVerification.selected.name==='标准头小翌12.3_宇飞剧本'})()"))
  finally:second.close()

if __name__=='__main__':unittest.main()
