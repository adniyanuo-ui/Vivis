"""Operator workflow regression. Only canvas/virtual devices; never real USB."""
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser


class EndpointWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder=ROOT/'outputs/calibration_tests/endpoint_workflow_0_3_5'
        cls.folder.mkdir(parents=True,exist_ok=True)
        cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)

    @classmethod
    def tearDownClass(cls):
        cls.b.close()

    def setUp(self):
        self.b.open((self.package/'标定工具.html').as_uri())
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1000,max:3000},{id:5,model:521,min:1987,max:2277},{id:31,model:11272,min:1500,max:2500}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())
        self.b.evaluate("""(()=>{
          globalThis.$=id=>document.getElementById(id);globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));
          globalThis.waitFor=async test=>{for(let i=0;i<1200;i++){if(test())return;await pause(10)}throw Error('Test wait expired')};
          globalThis.confirm=()=>true;
          if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real USB forbidden')};
          globalThis.connectDemo=async()=>{const c=CalibratorApp.ctrl;c.options.probeTimeoutMs=1;globalThis.port=new CalibratorDemo.DemoPort();await c.connect(port);$('new').click();await pause(30)};
          globalThis.selectAxis=async id=>{document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(30)};
          globalThis.rows=()=>[...document.querySelectorAll('#axes tr')].map(r=>Number(r.dataset.id));
          globalThis.captureFiles=()=>{globalThis.files=[];URL.createObjectURL=blob=>{files.push({blob});return 'blob:offline-download'};HTMLAnchorElement.prototype.click=function(){files.at(-1).name=this.download}};
        })()""")

    def test_01_camera_speed_1200_is_separate_from_manual_and_restores_original(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const c=CalibratorApp.ctrl,p=port,d=p.devices.get(2);d.b.set(CalibratorIO.bytes16(1000),46);
          let started=false;const run=c.stream({ids:[2],ranges:[[2047,2300]]},{kind:'camera',start:()=>started=true,sample:()=>new Map([[2,2300]]),stop:()=>{}},{speed:300});
          await waitFor(()=>started);await pause(250);await c.stop();await run;
          let blocked=false;try{CalibratorIO.allowed(CalibratorIO.packet(254,131,[42,6,2,...CalibratorIO.bytes16(2300),0,0,...CalibratorIO.bytes16(1200)]))}catch{blocked=true}
          return {report:c.lastMotionReport,speeds:p.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,4)),restored:CalibratorIO.u16(d.b,46),manual:CalibratorMotion.POLICY.speed,home:CalibratorMotion.HOME.speed,blocked,display:$('follow-speed').textContent,writes:p.writes};
        })()""")
        self.assertEqual(r['report']['speedCap'],1200)
        self.assertIn(1200,r['speeds']);self.assertEqual(r['restored'],1000)
        self.assertEqual(r['manual'],300);self.assertEqual(r['home'],300);self.assertTrue(r['blocked'])
        self.assertEqual(r['display'],'1200');self.assertTrue(all(w['address'] in [40,42,46] for w in r['writes']))

    def test_02_library_show_all_filters_sorted_selected_ids_and_empty_defaults_all(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();$('mode-library').click();await pause(30);const empty=rows(),emptyChecked=$('show-all').checked;
          await selectAxis(31);await selectAxis(2);$('show-all').click();await pause(20);const selected=rows();
          $('show-all').click();await pause(20);const all=rows();$('show-all').click();await pause(20);
          await selectAxis(2);const removed=rows();await selectAxis(31);
          return {empty,emptyChecked,selected,all,removed,cleared:rows(),emptyEnd:CalibratorApp.project.expressions[0],labelVisible:!$('show-all-label').hidden,writes:port.writes.length};
        })()""")
        self.assertEqual(r['empty'],[2,5,31]);self.assertTrue(r['emptyChecked'])
        self.assertEqual(r['selected'],[2,31]);self.assertEqual(r['all'],[2,5,31]);self.assertEqual(r['removed'],[31])
        self.assertEqual(r['cleared'],[2,5,31]);self.assertEqual(r['emptyEnd']['positions'],[])
        self.assertTrue(r['labelVisible']);self.assertEqual(r['writes'],0)

    def test_03_imported_library_initially_shows_only_bindings(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const p=CalibratorCore.blankLibrary();p.name='已有表情库';p.limits=[...CalibratorApp.limits()].map(([id,s])=>({id,min:s.min,max:s.max}));
          CalibratorCore.setEntry(p,'pose_1',31,true,2200);CalibratorCore.setEntry(p,'pose_1',2,true,2100);
          const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(p)],'已有表情库.json'));$('import').files=dt.files;$('import').dispatchEvent(new Event('change'));await pause(50);
          const initial=rows();$('show-all').click();await pause(20);const all=rows();
          document.querySelector('[data-shape="pose_2"]').click();await pause(30);
          return {initial,all,empty:rows(),checked:$('show-all').checked,writes:port.writes.length};
        })()""")
        self.assertEqual(r['initial'],[2,31]);self.assertEqual(r['all'],[2,5,31]);self.assertEqual(r['empty'],[2,5,31]);self.assertTrue(r['checked'])
        self.assertEqual(r['writes'],0)

    def test_04_unselected_endpoints_neutral_without_changing_physical_limits(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const outcomes=[];
          for(const mode of ['calibration','library']){
            $('mode-'+mode).click();await pause(30);const c=CalibratorApp.ctrl,d=port.devices.get(5);d.position=2200;d.b.set(CalibratorIO.bytes16(2200),56);c.states.get(5).position=2200;
            await selectAxis(5);const selectedDefault=document.querySelector('[data-position="5"]').value;
            const input=document.querySelector('[data-position="5"]');input.value=2238;input.dispatchEvent(new Event('change'));
            await selectAxis(5);const number=document.querySelector('[data-position="5"]'),slider=document.querySelector('[data-slider="5"]');
            $('save-shape').click();await pause(30);
            outcomes.push({mode,selectedDefault,number:{min:number.min,max:number.max,value:number.value,disabled:number.disabled},slider:{min:slider.min,max:slider.max,value:slider.value},start:document.querySelector('[data-start="5"]').textContent,physical:document.querySelector('tr[data-id="5"] .bounds').textContent,shape:CalibratorCore.shape(CalibratorApp.project,CalibratorApp.shape),implicit:CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,5)});
          }return {outcomes,writes:port.writes.length};
        })()""")
        for a in r['outcomes']:
            self.assertEqual(a['selectedDefault'],'2047',a)
            self.assertEqual(a['number'],dict(min='2047',max='2047',value='2047',disabled=True),a)
            self.assertEqual(a['slider'],dict(min='1987',max='2277',value='2200'),a)
            self.assertEqual(a['implicit'],2047);self.assertIn('2047',a['start']);self.assertEqual(a['physical'],'1987 — 2277')
            self.assertEqual(a['shape']['posSize'],0);self.assertEqual(a['shape']['positions'],[])
        self.assertEqual(r['writes'],0)

    def test_05_library_draft_retains_incomplete_edits_and_reopens(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();$('mode-library').click();await pause(30);$('name').value='小翌表情库12.7';$('name').dispatchEvent(new Event('change'));
          for(const e of CalibratorApp.project.expressions)CalibratorCore.describe(CalibratorApp.project,e.id,'用于草稿工作流测试');$('expression-description').value=CalibratorApp.project.expressions[0].description;
          await selectAxis(2);const n=document.querySelector('[data-position="2"]');n.value=2100;n.dispatchEvent(new Event('change'));
          captureFiles();$('save-shape').click();await pause(30);const inMemoryOnly=files.length===0,savedText=$('saved-state').textContent;
          $('add-expression').click();await pause(30);$('expression-name').value='未完成惊喜';$('expression-name').dispatchEvent(new Event('change'));$('expression-description').value='用于草稿工作流测试';$('expression-description').dispatchEvent(new Event('input'));await selectAxis(5);
          document.querySelector('[data-position="5"]').value=2200;document.querySelector('[data-position="5"]').dispatchEvent(new Event('change'));
          $('save-draft').click();await pause(30);const file=files[0],draft=JSON.parse(await file.blob.text());
          $('new').click();await pause(30);const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(draft)],file.name));$('import').files=dt.files;$('import').dispatchEvent(new Event('change'));await pause(50);
          const restored=structuredClone(CalibratorApp.project);$('export').click();await pause(30);
          return {inMemoryOnly,savedText,draftName:file.name,draft,restored,libraryName:files[1].name,library:JSON.parse(await files[1].blob.text()),buttons:[$('save-draft').textContent,$('export').textContent],error:$('error').hidden?null:$('error').textContent,writes:port.writes.length};
        })()""")
        self.assertTrue(r['inMemoryOnly']);self.assertIn('页面',r['savedText'])
        self.assertEqual(r['draftName'],'小翌表情库12.7.草稿.json');self.assertEqual(r['libraryName'],'小翌表情库12.7.json')
        self.assertNotIn('name',r['draft']);self.assertNotIn('name',r['library']);self.assertEqual(r['restored']['name'],'小翌表情库12.7')
        self.assertEqual(r['draft'],{k:v for k,v in r['restored'].items() if k!='name'});self.assertEqual(r['library'],r['draft'])
        self.assertEqual(r['draft']['savedExpressions'],['pose_1'])
        self.assertEqual(r['draft']['expressions'][-1]['positions'],[dict(id=5,position=2200)])
        self.assertEqual(r['buttons'],['保存草稿','保存表情库']);self.assertIsNone(r['error']);self.assertEqual(r['writes'],0)

    def test_06_single_point_finishes_automatically_keeps_endpoint_and_live_state(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const d=port.devices.get(2);d.b.set(CalibratorIO.bytes16(1000),46);
          await selectAxis(2);const input=document.querySelector('[data-position="2"]');input.value=2100;input.dispatchEvent(new Event('change'));
          input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));await waitFor(()=>CalibratorApp.ctrl.lastMotionReport?.outcome==='reached'&&!CalibratorApp.ctrl.operation);await pause(50);
          const count=port.writes.length;d.b[63]=46;await pause(400);
          return {report:CalibratorApp.ctrl.lastMotionReport,ready:CalibratorApp.ctrl.ready,busy:CalibratorApp.ctrl.busy,goal:CalibratorIO.u16(d.b,42),speed:CalibratorIO.u16(d.b,46),torque:d.b[40],noMove:!document.querySelector('[data-move]'),writesAfter:port.writes.length-count,live:$('telemetry-values').textContent};
        })()""")
        self.assertEqual(r['goal'],2100);self.assertEqual(r['speed'],1000);self.assertEqual(r['torque'],1)
        self.assertTrue(r['ready']);self.assertFalse(r['busy']);self.assertTrue(r['noMove']);self.assertEqual(r['report']['speed'],600);self.assertEqual(r['writesAfter'],0)
        self.assertIn('温度 46℃',r['live'])
        self.assertTrue(r['report']['cleanup']['keptEndpoint']);self.assertTrue(r['report']['cleanup']['speedRestored'])
        self.assertEqual(len([c for c in r['report']['commands'] if c['stage']=='endpoint']),1)
        self.assertFalse(any(c['stage']=='stop_hold' for c in r['report']['commands']))

    def test_07_large_static_offset_auto_finishes_with_warning_without_rewriting_goal(self):
        r=self.b.evaluate("""(async()=>{
          const I=CalibratorIO,p=new CalibratorDemo.DemoPort(),d=p.devices.get(5),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:1});d.position=2203;d.b.set(I.bytes16(2203),42);d.b.set(I.bytes16(2203),56);d.b.set(I.bytes16(1000),46);
          p.update=d=>{d.last=performance.now();if(d===p.devices.get(5)){d.position=2203;d.b.set(I.bytes16(2203),56);d.b[66]=0;d.b.set([0,0],58)}};
          await c.connect(p);await c.preview(5,()=>2238,()=>true);return {report:c.lastMotionReport,goal:I.u16(d.b,42),speed:I.u16(d.b,46),ready:c.ready,warnings:c.warningText};
        })()""")
        self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(r['goal'],2238);self.assertEqual(r['speed'],1000);self.assertTrue(r['ready'])
        self.assertIn('ID5位置有35偏差',r['warnings']);self.assertTrue(r['report']['cleanup']['keptEndpoint'])

    def test_08_ten_count_changes_qualify_but_eleven_resets_and_samples_are_spaced(self):
        r=self.b.evaluate("""(()=>{
          const w=new CalibratorMotion.ArrivalWindow(2047),result=[2000,2010,2000,2010,2000,2010].map((p,i)=>w.push(p,i*200));
          const reset=w.push(2021,1200),count=w.positions.length;
          const fast=new CalibratorMotion.ArrivalWindow(2047);for(let i=0;i<6;i++)fast.push(2047,i*20);
          return {result,reset,count,fast:fast.ready,fastCount:fast.positions.length};
        })()""")
        self.assertEqual(r['result'],[False]*5+[True]);self.assertFalse(r['reset']);self.assertEqual(r['count'],1)
        self.assertFalse(r['fast']);self.assertEqual(r['fastCount'],1)

    def test_09_stable_encoder_does_not_restore_fast_speed_while_motor_reports_moving(self):
        r=self.b.evaluate("""(async()=>{
          const I=CalibratorIO,p=new CalibratorDemo.DemoPort(),d=p.devices.get(2),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:1});let stopped=false;
          p.update=d=>{d.last=performance.now();const moving=d===p.devices.get(2)&&I.u16(d.b,42)===2200&&!stopped;d.b[66]=moving?1:0;d.b.set(I.bytes16(moving?1:0),58)};
          await c.connect(p);const run=c.preview(2,()=>2200,()=>true);await waitFor(()=>c.lastMotionReport.atEndpoint);await pause(100);
          const waiting=!!c.operation,speedWhileMoving=I.u16(d.b,46);stopped=true;await run;
          return {waiting,speedWhileMoving,finalSpeed:I.u16(d.b,46),report:c.lastMotionReport};
        })()""")
        self.assertTrue(r['waiting']);self.assertEqual(r['speedWhileMoving'],300);self.assertEqual(r['finalSpeed'],600)
        self.assertEqual(r['report']['outcome'],'reached')

    def test_10_manual_cancel_before_arrival_still_holds_encoder_and_restores(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const c=CalibratorApp.ctrl,run=c.preview(2,()=>2500,()=>true);
          await waitFor(()=>c.phase==='moving');await pause(120);await c.stop();await run;
          const count=port.writes.length;await pause(200);
          return {report:c.lastMotionReport,goal:CalibratorIO.u16(port.devices.get(2).b,42),ready:c.ready,late:port.writes.length-count};
        })()""")
        self.assertEqual(r['report']['outcome'],'cancelled');self.assertFalse(r['report']['cleanup']['keptEndpoint']);self.assertLess(r['goal'],2500)
        self.assertTrue(r['ready']);self.assertEqual(r['late'],0)


if __name__=='__main__':
    unittest.main()
