"""Live slider/Enter control in the packaged browser; virtual devices only."""
import base64
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser


class DragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder=ROOT/'outputs/calibration_tests/drag_0_3_5'
        cls.folder.mkdir(parents=True,exist_ok=True)
        cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)

    @classmethod
    def tearDownClass(cls):cls.b.close()

    def setUp(self):
        self.b.open((self.package/'标定工具.html').as_uri())
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1000,max:3000},{id:5,model:11272,min:1987,max:2277}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())
        self.b.evaluate("""(()=>{
          globalThis.$=id=>document.getElementById(id);globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));globalThis.confirm=()=>true;
          globalThis.waitFor=async f=>{for(let i=0;i<1200;i++){if(f())return;await pause(10)}throw Error('Wait expired')};
          if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real USB forbidden')};
          globalThis.connectDemo=async()=>{globalThis.c=CalibratorApp.ctrl;c.options.probeTimeoutMs=1;globalThis.p=new CalibratorDemo.DemoPort();await c.connect(p);$('new').click();await pause(30)};
          globalThis.readAxis=async id=>{for(let i=0;i<10;i++){if(c.observation)await c.observation;const s=await c.observe(id);if(s)return s}throw Error('Read did not run')};
          globalThis.select=async id=>{document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(30)};
          globalThis.slider=id=>document.querySelector(`[data-slider="${id}"]`);
          globalThis.number=id=>document.querySelector(`[data-position="${id}"]`);
          globalThis.drag=(id,n)=>{const s=slider(id);s.value=n;s.dispatchEvent(new Event('input'))};
          globalThis.down=id=>slider(id).dispatchEvent(new PointerEvent('pointerdown',{pointerId:7,bubbles:true}));
          globalThis.up=()=>window.dispatchEvent(new PointerEvent('pointerup',{pointerId:7}));
          globalThis.enter=(id,n)=>{number(id).value=n;number(id).dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))};
          globalThis.endpoints=()=>c.lastMotionReport.commands.filter(x=>x.stage==='endpoint');
          globalThis.done=()=>waitFor(()=>!c.operation&&c.lastMotionReport?.outcome==='reached');
        })()""")

    def test_01_both_editors_start_slider_at_encoder_keep_saved_endpoint_and_never_move_on_open(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const out=[];
          for(const mode of ['calibration','library']){
            $('mode-'+mode).click();await pause(30);p.devices.get(5).position=2191;p.devices.get(5).b.set(CalibratorIO.bytes16(2191),56);await readAxis(5);
            await select(5);number(5).value=2238;number(5).dispatchEvent(new Event('change'));$('save-shape').click();await pause(30);
            out.push({mode,min:slider(5).min,max:slider(5).max,start:slider(5).value,endpoint:number(5).value,moveButtons:document.querySelectorAll('[data-move]').length,cycle:document.querySelector('[data-trial="5"]').textContent});
          }return {out,writes:p.writes};
        })()""")
        for a in r['out']:
            self.assertEqual((a['min'],a['max'],a['start'],a['endpoint']),('1987','2277','2191','2238'))
            self.assertEqual(a['moveButtons'],0);self.assertEqual(a['cycle'],'开始摆动')
        self.assertEqual(r['writes'],[])

    def test_02_drag_coalesces_burst_keeps_editing_and_finishes_latest_target_only_after_release(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);p.devices.get(2).b.set(CalibratorIO.bytes16(1000),46);
          down(2);drag(2,2200);await waitFor(()=>c.phase==='moving');
          const ownEnabled=!slider(2).disabled&&!number(2).disabled,othersDisabled=slider(5).disabled,cycleDisabled=document.querySelector('[data-trial="2"]').disabled;
          for(let n=2210;n<2300;n++)drag(2,n);drag(2,2244);
          await waitFor(()=>c.states.get(2).goal===2244);await pause(1600);const held=!!c.operation;
          up();await done();const count=p.writes.length;await pause(200);
          return {ownEnabled,othersDisabled,cycleDisabled,held,commands:endpoints(),report:c.lastMotionReport,goal:CalibratorIO.u16(p.devices.get(2).b,42),speed:CalibratorIO.u16(p.devices.get(2).b,46),stored:CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,2),late:p.writes.length-count};
        })()""")
        for k in ['ownEnabled','othersDisabled','cycleDisabled','held']:self.assertTrue(r[k],k)
        self.assertEqual(r['goal'],2244);self.assertEqual(r['stored'],2244);self.assertEqual(r['speed'],1000);self.assertEqual(r['late'],0)
        self.assertEqual([x['position'] for x in r['commands']],[2200,2244]);self.assertEqual({x['speed'] for x in r['commands']},{600})
        self.assertTrue(r['report']['cleanup']['keptEndpoint']);self.assertFalse(any(x['stage']=='stop_hold' for x in r['report']['commands']))

    def test_03_enter_exact_position_and_update_mid_motion_in_both_editors(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const out=[];
          for(const mode of ['calibration','library']){
            $('mode-'+mode).click();await pause(30);await select(5);
            enter(5,2238);await waitFor(()=>c.phase==='moving');enter(5,2167);await done();
            out.push({mode,goal:c.states.get(5).goal,stored:CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,5),positions:endpoints().map(x=>x.position),speed:c.lastMotionReport.speed,restored:CalibratorIO.u16(p.devices.get(5).b,46),error:$('error').hidden?null:$('error').textContent});
          }return out;
        })()""")
        for a in r:
            self.assertEqual((a['goal'],a['stored'],a['speed'],a['restored']),(2167,2167,600,600));self.assertIsNone(a['error']);self.assertEqual(a['positions'],[2238,2167])

    def test_04_invalid_enter_never_transmits_or_corrupts_saved_endpoint(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(5);const out=[];
          for(const n of [2278,1986,'',2100.5]){enter(5,n);await pause(40);out.push({n,error:$('error').hidden?null:$('error').textContent,stored:CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,5)})}
          return {out,writes:p.writes};
        })()""")
        self.assertEqual(r['writes'],[])
        for a in r['out']:self.assertTrue(a['error']);self.assertEqual(a['stored'],2047)

    def test_05_cancel_during_preflight_prevents_any_write_and_does_not_restart(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);down(2);drag(2,2400);$('stop').click();up();await waitFor(()=>!c.operation);await pause(250);
          return {writes:p.writes,report:c.lastMotionReport,ready:c.ready};
        })()""")
        self.assertEqual(r['writes'],[]);self.assertEqual(r['report']['outcome'],'cancelled');self.assertTrue(r['ready'])

    def test_06_stop_holds_encoder_and_revokes_queued_target_updates(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);p.devices.get(2).b.set(CalibratorIO.bytes16(0),46);
          down(2);drag(2,2900);await waitFor(()=>c.phase==='moving');drag(2,2800);$('stop').click();up();await waitFor(()=>!c.operation);const count=p.writes.length;await pause(250);
          return {report:c.lastMotionReport,ready:c.ready,speed:CalibratorIO.u16(p.devices.get(2).b,46),late:p.writes.length-count,writes:p.writes};
        })()""")
        self.assertEqual(r['report']['outcome'],'cancelled');self.assertTrue(r['ready']);self.assertEqual(r['speed'],0);self.assertEqual(r['late'],0)
        self.assertEqual(r['report']['commands'][-1]['stage'],'stop_hold');self.assertEqual(r['report']['commands'][-1]['speed'],300)
        self.assertTrue(all(w['id']==2 and w['address'] in [40,42,46] for w in r['writes']))

    def test_07_blur_and_pointer_cancel_stop_without_replaying(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);const out=[];
          for(const reason of ['blur','pointercancel','lostpointercapture']){
            down(2);drag(2,2900);await waitFor(()=>c.phase==='moving');
            if(reason==='blur')window.dispatchEvent(new Event('blur'));else window.dispatchEvent(new PointerEvent(reason,{pointerId:7}));
            await waitFor(()=>!c.operation);up();const count=p.writes.length;await pause(180);out.push({reason,outcome:c.lastMotionReport.outcome,ready:c.ready,late:p.writes.length-count});
          }return out;
        })()""")
        for a in r:self.assertEqual(a['outcome'],'cancelled');self.assertTrue(a['ready']);self.assertEqual(a['late'],0)

    def test_08_keyboard_slider_and_exact_number_do_not_change_cycle_speed_or_dwell(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);drag(2,2110);await done();
          const keyboardSpeed=c.lastMotionReport.speed;
          const button=document.querySelector('[data-trial="2"]');button.click();await waitFor(()=>endpoints().length>=3);await c.stop();await waitFor(()=>!c.operation);
          return {keyboardSpeed,report:c.lastMotionReport};
        })()""")
        self.assertEqual(r['keyboardSpeed'],600);self.assertEqual(r['report']['mode'],'cycle')
        commands=[x for x in r['report']['commands'] if x['stage']=='endpoint'];self.assertEqual([x['position'] for x in commands[:3]],[2047,2110,2047])
        self.assertEqual({x['speed'] for x in commands},{300})
        for a,b in zip(r['report']['arrivals'],commands[1:]):self.assertGreaterEqual(b['elapsedMs']-a['elapsedMs'],995)

    def test_09_new_600_permission_is_bound_to_bus_id_speed_and_cancellation(self):
        r=self.b.evaluate("""(async()=>{
          const I=CalibratorIO,p1=new CalibratorDemo.DemoPort(),p2=new CalibratorDemo.DemoPort(),a=new I.Bus(p1),b=new I.Bus(p2),errors=[];await a.open();await b.open();let live=true;const permit=()=>live,auth=a.beginStream([2],600,permit);
          for(const [name,fn] of [['manual',()=>a.goal(2,2200,600,permit)],['id',()=>a.goal(5,2200,600,permit,auth)],['speed',()=>a.goal(2,2200,601,permit,auth)],['bus',()=>b.goal(2,2200,600,permit,auth)]]){try{await fn()}catch{errors.push(name)}}
          await a.goal(2,2200,600,permit,auth);live=false;try{await a.goal(2,2100,600,permit,auth)}catch{errors.push('cancel')};live=true;a.endStream(auth);try{await a.goal(2,2100,600,permit,auth)}catch{errors.push('revoked')};
          const out={errors,writes:p1.writes,other:p2.writes};await a.close();await b.close();return out;
        })()""")
        self.assertEqual(r['errors'],['manual','id','speed','bus','cancel','revoked']);self.assertEqual(len(r['writes']),1);self.assertEqual(r['other'],[])

    def test_10_large_static_bias_warns_without_stopping_drag_and_keeps_full_endpoint(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();const d=p.devices.get(5);d.position=2203;d.b.set(CalibratorIO.bytes16(2203),56);d.b.set(CalibratorIO.bytes16(2203),42);d.b[40]=1;
          p.update=d=>{d.last=performance.now();d.b[66]=0;d.b.set([0,0],58)};await readAxis(5);await select(5);down(5);drag(5,2238);await waitFor(()=>c.warningText.includes('35偏差'));
          const holding=!!c.operation;up();await done();return {holding,ready:c.ready,warning:c.warningText,goal:c.states.get(5).goal,report:c.lastMotionReport};
        })()""")
        self.assertTrue(r['holding']);self.assertTrue(r['ready']);self.assertEqual(r['goal'],2238);self.assertIn('ID5位置有35偏差',r['warning']);self.assertEqual(r['report']['outcome'],'reached')

    def test_11_real_pointer_and_keyboard_events_in_packaged_ui(self):
        self.b.evaluate('connectDemo().then(()=>select(2))')
        rect=self.b.evaluate("(()=>{const r=slider(2).getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()")
        y=rect['y']+rect['h']/2;x=rect['x']+rect['w']*.65
        self.b.call('Input.dispatchMouseEvent',dict(type='mousePressed',x=x,y=y,button='left',clickCount=1))
        self.b.call('Input.dispatchMouseEvent',dict(type='mouseMoved',x=rect['x']+rect['w']*.7,y=y,button='left',buttons=1))
        self.b.call('Input.dispatchMouseEvent',dict(type='mouseReleased',x=rect['x']+rect['w']*.7,y=y,button='left',clickCount=1))
        r=self.b.evaluate("(async()=>{await done();return {mode:c.lastMotionReport.mode,endpoint:c.lastMotionReport.endpoint,goal:c.states.get(2).goal,stored:CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,2)}})()")
        self.assertEqual(r['mode'],'endpoint');self.assertGreater(r['goal'],2300);self.assertEqual(r['goal'],r['endpoint']);self.assertEqual(r['goal'],r['stored'])
        self.b.evaluate("number(2).focus();number(2).value=2167")
        self.b.call('Input.dispatchKeyEvent',dict(type='keyDown',key='Enter',code='Enter',windowsVirtualKeyCode=13))
        self.b.call('Input.dispatchKeyEvent',dict(type='keyUp',key='Enter',code='Enter',windowsVirtualKeyCode=13))
        self.assertEqual(self.b.evaluate('(async()=>{await done();return c.states.get(2).goal})()'),2167)
        shot=self.b.call('Page.captureScreenshot',dict(format='png'));(self.folder/'slider_and_number.png').write_bytes(base64.b64decode(shot['data']))

    def test_12_offline_number_edits_save_without_motion_and_slider_is_disabled(self):
        r=self.b.evaluate("""(async()=>{
          const C=CalibratorCore,proj=C.blank();proj.limits=[{id:5,min:1987,max:2277}];C.setEntry(proj,C.names()[0],5,true,2238);
          const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(proj)],'草稿.json'));$('import').files=dt.files;$('import').dispatchEvent(new Event('change'));await pause(50);
          enter(5,2167);return {stored:C.endpoint(CalibratorApp.project,CalibratorApp.shape,5),disabled:slider(5).disabled,bus:!!CalibratorApp.ctrl.bus,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(r,dict(stored=2167,disabled=True,bus=False,error=None))

    def test_13_released_drag_does_not_restore_speed_until_measured_stop(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);let stopped=false;
          p.update=d=>{d.last=performance.now();const moving=d===p.devices.get(2)&&CalibratorIO.u16(d.b,42)===2200&&!stopped;d.b[66]=moving?1:0;d.b.set(CalibratorIO.bytes16(moving?1:0),58)};
          enter(2,2200);await waitFor(()=>c.lastMotionReport.atEndpoint);await pause(100);const active=!!c.operation,speed=CalibratorIO.u16(p.devices.get(2).b,46),restores=p.writes.filter(w=>w.address===46).length;
          stopped=true;await done();return {active,speed,restores,final:c.lastMotionReport.outcome};
        })()""")
        self.assertTrue(r['active']);self.assertEqual(r['speed'],600);self.assertEqual(r['restores'],0);self.assertEqual(r['final'],'reached')

    def test_14_communication_failure_revokes_drag_with_no_late_commands(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);c.bus.timeoutMs=20;down(2);drag(2,2900);await waitFor(()=>c.phase==='moving');p.corruptReads=2;
          await waitFor(()=>!c.operation);up();const count=p.writes.length;await pause(180);
          return {outcome:c.lastMotionReport.outcome,ready:c.ready,broken:c.bus.broken,visible:!$('error').hidden,late:p.writes.length-count};
        })()""")
        self.assertEqual(r['outcome'],'failed');self.assertFalse(r['ready']);self.assertTrue(r['broken']);self.assertTrue(r['visible']);self.assertEqual(r['late'],0)

    def test_15_endpoint_input_uses_the_latest_read_limits_even_without_rebuilding_row(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(5);p.devices.get(5).b.set(CalibratorIO.bytes16(2100),9);await readAxis(5);await waitFor(()=>c.states.get(5).min===2100);
          enter(5,2090);await pause(80);return {min:number(5).min,sliderMin:slider(5).min,error:$('error').textContent,writes:p.writes};
        })()""")
        self.assertEqual(r['min'],'2100');self.assertEqual(r['sliderMin'],'2100');self.assertIn('2100',r['error']);self.assertEqual(r['writes'],[])

    def test_16_typing_or_blurring_endpoint_only_edits_until_explicit_enter(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(5);number(5).value=2167;number(5).dispatchEvent(new Event('input'));await pause(100);
          const typedWrites=p.writes.length;number(5).dispatchEvent(new Event('change'));number(5).dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowUp'}));await pause(100);const editedWrites=p.writes.length;
          enter(5,2167);await done();return {typedWrites,editedWrites,goal:c.states.get(5).goal,speed:c.lastMotionReport.speed};
        })()""")
        self.assertEqual(r,dict(typedWrites=0,editedWrites=0,goal=2167,speed=600))

    def test_17_stop_requires_new_gesture_before_ignoring_cancelled_slider_stream(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);down(2);drag(2,2800);await waitFor(()=>c.phase==='moving');$('stop').click();await waitFor(()=>!c.operation);
          const count=p.writes.length,stored=CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,2);drag(2,2600);up();drag(2,2500);slider(2).dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',repeat:true}));drag(2,2400);await pause(200);
          const ignored=p.writes.length===count&&CalibratorCore.endpoint(CalibratorApp.project,CalibratorApp.shape,2)===stored;
          slider(2).dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}));drag(2,2111);await done();
          return {ignored,goal:c.states.get(2).goal,speed:c.lastMotionReport.speed};
        })()""")
        self.assertEqual(r,dict(ignored=True,goal=2111,speed=600))

    def test_18_preflight_drag_updates_replace_the_initial_goal_before_torque_ready(self):
        r=self.b.evaluate("""(async()=>{
          await connectDemo();await select(2);let release;const torque=c.bus.torque.bind(c.bus);
          c.bus.torque=async(...args)=>{await torque(...args);await new Promise(r=>release=r)};
          down(2);drag(2,2200);await waitFor(()=>!!release);drag(2,2300);up();release();await done();
          return {commands:endpoints().map(x=>x.position),goal:c.states.get(2).goal,report:c.lastMotionReport};
        })()""")
        self.assertEqual(r['commands'],[2300]);self.assertEqual(r['goal'],2300);self.assertEqual(r['report']['speed'],600)


if __name__=='__main__':unittest.main()
