"""Windows endpoint/library client, exercised in Chromium with virtual serial ports."""
import base64
import csv
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import threading
import time
import unittest
import zipfile

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser
from vivis.hardware.feetech.protocol import goal_packet
from vivis.motion.mapping import CompiledFaceMapping
from vivis.runtime.robot import Robot


@unittest.skipUnless((shutil.which('chromium') or shutil.which('google-chrome')) and importlib.util.find_spec('websocket'),'Chromium and websocket-client required')
class WebCalibratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder=ROOT/'outputs/calibration_tests/endpoint_0_2_7';cls.folder.mkdir(parents=True,exist_ok=True)
        cls.package=cls.folder/'client';cls.archive=build(cls.package);cls.browser=Browser(cls.folder)
        cls.rows=json.loads((ROOT/'web/calibrator/examples/模拟设备范围.json').read_text())['axes']
        cls.rows=[dict(a,id=45) if a['id']==36 else a for a in cls.rows]
        cls.open()

    @classmethod
    def tearDownClass(cls):cls.browser.close()

    @classmethod
    def open(cls):
        cls.browser.open((cls.package/'标定工具.html').as_uri())
        cls.browser.evaluate('globalThis.CALIBRATOR_TEST_DEVICES='+json.dumps(cls.rows)+';'+(ROOT/'web/calibrator/testing/demo.js').read_text())
        cls.browser.evaluate("globalThis.confirm=()=>true;globalThis.serialRequestCount=0;if(navigator.serial)navigator.serial.requestPort=async()=>{serialRequestCount++;throw new Error('Real USB is blocked by offline testing')};")

    def test_01_data_protocol_and_manual_motion(self):
        results=self.browser.evaluate((ROOT/'web/calibrator/tests.js').read_text())
        (self.folder/'javascript_results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
        self.assertGreaterEqual(len(results),49)
        for r in results:
            with self.subTest(case=r['name']):self.assertTrue(r['ok'],r.get('error'))

    def test_02_new_file_and_minimal_interface(self):
        self.open()
        result=self.browser.evaluate("({shapes:document.querySelectorAll('#shapes button').length,rows:document.querySelectorAll('#axes tr').length,zero:CalibratorApp.project.calibration.blendShapes.every(s=>s.posSize===0),saved:CalibratorApp.project.savedShapes.length,text:document.body.innerText})")
        self.assertEqual(result['shapes'],52);self.assertEqual(result['rows'],35);self.assertTrue(result['zero']);self.assertEqual(result['saved'],0)
        for word in ['AFS','口舌机构确认','模拟设备','核对报告','原始版','恢复本机草稿']:
            self.assertNotIn(word,result['text'])

    def test_03_saved_shape_visibility_add_remove_and_draft(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort());
          // Force app to refresh the inventory after a programmatic virtual connection.
          $('new').click();await pause(30);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(30);
          document.querySelector('tr[data-id="3"] input[type=checkbox]').click();await pause(30);
          const n=document.querySelector('input[data-position="2"]');n.value=2100;n.dispatchEvent(new Event('change'));
          $('save-shape').click();await pause(30);
          const savedRows=document.querySelectorAll('#axes tr').length;
          $('show-all').click();await pause(10);document.querySelector('tr[data-id="4"] input[type=checkbox]').click();await pause(30);
          $('save-shape').click();await pause(30);const addedRows=document.querySelectorAll('#axes tr').length;
          document.querySelector('tr[data-id="3"] input[type=checkbox]').click();await pause(30);$('save-shape').click();await pause(30);
          const removedRows=document.querySelectorAll('#axes tr').length;
          const blobs=[];URL.createObjectURL=blob=>{blobs.push(blob);return 'blob:test'};HTMLAnchorElement.prototype.click=function(){};
          $('save-draft').click();await pause(20);const draft=JSON.parse(await blobs[0].text());
          const copy=CalibratorCore.importData(JSON.stringify(draft),'draft.json');
          return {savedRows,addedRows,removedRows,saved:copy.savedShapes.length,positions:copy.calibration.blendShapes[0].positions,limits:copy.limits.length,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result['savedRows'],2);self.assertEqual(result['addedRows'],3);self.assertEqual(result['removedRows'],2)
        self.assertEqual(result['saved'],1);self.assertEqual(result['positions'],[dict(id=2,position=2100),dict(id=4,position=2047)])
        self.assertEqual(result['limits'],35);self.assertIsNone(result['error'])
        (self.folder/'ui_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        screenshot=b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'client.png').write_bytes(base64.b64decode(screenshot['data']))

    def test_04_packet_parity_and_zip_contains_only_required_files(self):
        records=self.browser.evaluate("(()=>{const rows=[];for(const id of [0,2,31,45,253])for(const position of [0,2047,4095])for(const speed of [1,30,60,300])rows.push({id,position,speed,raw:[...CalibratorIO.packet(254,131,[42,6,id,...CalibratorIO.bytes16(position),0,0,...CalibratorIO.bytes16(speed)])]});return rows})()")
        for r in records:self.assertEqual(r['raw'],list(goal_packet({r['id']:r['position']},{r['id']:r['speed']})))
        with zipfile.ZipFile(self.archive) as z:
            names=z.namelist();self.assertEqual(len(names),5)
            self.assertFalse(any('.afs' in n or '示例' in n or '验收步骤' in n for n in names))
            manifest=json.loads(z.read('client/manifest.json'))
            for r in manifest['files']:self.assertEqual(hashlib.sha256(z.read('client/'+r['path'])).hexdigest(),r['sha256'])
            html=z.read('client/标定工具.html').decode();self.assertNotIn('/home/james',html);self.assertNotIn('fromAFS',html);self.assertNotIn('CalibratorDemo',html);self.assertNotIn('<script src=',html)
            guide=z.read('client/使用说明.txt').decode().lower()
            for word in ['orin','codex','python','eeprom','ram','mbps']:self.assertNotIn(word,guide)

    def test_05_json_roundtrip_preserves_all_formal_mapping_results(self):
        with (ROOT/'configs/schemas/blendshape_channels_61.csv').open() as f:order=next(csv.reader(f))[2:]
        profile=Robot(ROOT/'configs/robots/mojia/robot.json').motion_profile();profile['excluded_actuator_ids']=[]
        profile['motors']=[dict(id=i,neutral=2047,safe_min=0,safe_max=4095) for i in range(2,37)]
        values=np.zeros((309,len(order)));values[1:53,:52]=np.eye(52);values[53:,:52]=np.random.default_rng(20261204).random((256,52))
        files=[ROOT/'web/calibrator/examples'/n for n in ['墨甲2号原始标定.json','标准头小翌12.2.json','标准头小翌12.2_过滤±5.json']]
        files.append(ROOT/'web/calibrator/testing/标准头小翌12.3.json')
        for file in files:
            raw=json.loads(file.read_text());literal=json.dumps(raw,ensure_ascii=False)
            exported=self.browser.evaluate(f'CalibratorCore.importData({json.dumps(literal)},"history.json").calibration')
            self.assertEqual(exported,raw)
            convert=lambda d:{s['shape']:{p['id']:p['position'] for p in s['positions']} for s in d['blendShapes']}
            before=CompiledFaceMapping(order,convert(raw),profile,eye_input='blendshapes');after=CompiledFaceMapping(order,convert(exported),profile,eye_input='blendshapes')
            np.testing.assert_array_equal(before.map(values),after.map(values))

    def test_06_history_import_n_rows_and_zero_row_rule(self):
        self.open();b=self.browser;source=ROOT/'web/calibrator/testing/标准头小翌12.3.json'
        doc=b.call('DOM.getDocument')['root']['nodeId'];field=b.call('DOM.querySelector',dict(nodeId=doc,selector='#import'))['nodeId']
        b.call('DOM.setFileInputFiles',dict(nodeId=field,files=[str(source)]));time.sleep(.15)
        result=b.evaluate("({rows:document.querySelectorAll('#axes tr').length,n:CalibratorCore.shape(CalibratorApp.project,CalibratorApp.shape).posSize,saved:CalibratorApp.project.savedShapes.length})")
        self.assertEqual(result['rows'],result['n']);self.assertGreater(result['n'],0);self.assertEqual(result['saved'],52)
        b.evaluate("document.getElementById('show-all').click()")
        self.assertEqual(b.evaluate("document.querySelectorAll('#axes tr').length"),35)

    def test_07_native_draft_export_and_eeprom_bounds_validation(self):
        self.open();b=self.browser
        directory=self.folder/'downloads';directory.mkdir(exist_ok=True)
        for p in directory.glob('*.json'):p.unlink()
        b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(directory)))
        b.evaluate("document.getElementById('save-draft').click()")
        end=time.monotonic()+5
        while not list(directory.glob('*.json')) and time.monotonic()<end:time.sleep(.03)
        draft=json.loads(next(directory.glob('*.json')).read_text());self.assertTrue(all(s['posSize']==0 for s in draft['calibration']['blendShapes']))
        self.assertEqual(draft['savedShapes'],[])
        b.evaluate("document.getElementById('export').click()")
        self.assertIn('0/52',b.evaluate("document.getElementById('error').textContent"));self.assertEqual(b.evaluate('serialRequestCount'),0)
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=()=>new Promise(r=>setTimeout(r,8));
          await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort());$('new').click();await pause();
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause();
          const input=document.querySelector('input[data-position="2"]');input.value=2100;input.dispatchEvent(new Event('change'));
          input.value=3000;input.dispatchEvent(new Event('change'));const rejected=CalibratorCore.shape(CalibratorApp.project,CalibratorApp.shape).positions[0].position===2100;
          for(const s of CalibratorApp.project.calibration.blendShapes){document.querySelector(`[data-shape="${s.shape}"]`).click();await pause();$('save-shape').click();await pause();}
          $('export').click();await pause();return {saved:CalibratorApp.project.savedShapes.length,rejected,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result,dict(saved=52,rejected=True,error=None))
        end=time.monotonic()+5
        while not (directory/'新标定.json').exists() and time.monotonic()<end:time.sleep(.03)
        exported=json.loads((directory/'新标定.json').read_text())
        self.assertEqual(set(exported),{'blendShapes','shapeSize','version'});self.assertEqual(exported['shapeSize'],52)
        self.assertEqual(exported['blendShapes'][0]['positions'],[dict(id=2,position=2100)])

    def test_08_loopback_entry_and_no_runtime_errors(self):
        handler=partial(SimpleHTTPRequestHandler,directory=str(self.package));server=ThreadingHTTPServer(('127.0.0.1',0),handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            from urllib.parse import quote
            self.browser.open(f'http://127.0.0.1:{server.server_port}/'+quote('标定工具.html'))
            self.assertTrue(self.browser.evaluate('isSecureContext&&!!navigator.serial'))
            self.assertEqual(self.browser.evaluate('CalibratorApp.project.calibration.blendShapes.length'),52)
        finally:server.shutdown();server.server_close();thread.join(timeout=3)
        self.assertFalse([e for e in self.browser.events if e.get('method')=='Runtime.exceptionThrown'])

    def test_09_real_click_cycles_until_second_click_stops(self):
        self.open();b=self.browser
        b.evaluate('CalibratorApp.ctrl.options.probeTimeoutMs=2;globalThis.testPort=new CalibratorDemo.DemoPort();navigator.serial.requestPort=async()=>testPort')
        def click(selector,hold=0):
            point=b.evaluate(f'(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}};}})()')
            b.call('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',clickCount=1,**point))
            if hold:time.sleep(hold)
            b.call('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',clickCount=1,**point))
        click('#connect')
        end=time.monotonic()+20
        while not b.evaluate('CalibratorApp.ctrl.ready&&!CalibratorApp.ctrl.busy') and time.monotonic()<end:time.sleep(.05)
        self.assertTrue(b.evaluate('CalibratorApp.ctrl.ready'),b.evaluate('({ready:CalibratorApp.ctrl.ready,busy:CalibratorApp.ctrl.busy,message:CalibratorApp.ctrl.message,error:document.getElementById("error").textContent})'));self.assertEqual(b.evaluate('testPort.writes.length'),0)
        b.evaluate("document.querySelector('tr[data-id=\"2\"] input[type=checkbox]').click()")
        time.sleep(.03)
        b.evaluate("const endpoint=document.querySelector('input[data-position=\"2\"]');endpoint.value=2053;endpoint.dispatchEvent(new Event('change'))")
        self.assertEqual(b.evaluate('testPort.writes.length'),0)
        self.assertEqual(b.evaluate("document.querySelector('[data-start=\"2\"]').textContent"),'2047（固定）')
        click('[data-trial="2"]')
        end=time.monotonic()+6
        while time.monotonic()<end:
            reversed_=b.evaluate("(()=>{const goals=testPort.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,0));const end=goals.indexOf(2053);return end>=0&&goals.slice(end+1).includes(2047)})()")
            if reversed_:break
            time.sleep(.05)
        self.assertTrue(reversed_,'Expected 2047→2053→2047, not a one-shot movement')
        self.assertTrue(b.evaluate('!!CalibratorApp.ctrl.operation'))
        self.assertEqual(b.evaluate("document.querySelector('[data-trial=\"2\"]').textContent"),'停止摆动')
        click('[data-trial="2"]')
        end=time.monotonic()+5
        while b.evaluate('!!CalibratorApp.ctrl.operation') and time.monotonic()<end:time.sleep(.03)
        result=b.evaluate('({position:CalibratorIO.u16(testPort.devices.get(2).b,56),speed:CalibratorIO.u16(testPort.devices.get(2).b,46),writes:testPort.writes.length,eeprom:testPort.writes.some(w=>w.address<40),other:testPort.writes.some(w=>w.id!==2)})')
        self.assertGreaterEqual(result['position'],2047);self.assertLessEqual(result['position'],2053);self.assertEqual(result['speed'],600)
        self.assertFalse(result['eeprom']);self.assertFalse(result['other'])
        time.sleep(.2);self.assertEqual(b.evaluate('testPort.writes.length'),result['writes'])
        b.evaluate('CalibratorApp.ctrl.disconnect()')

    def test_10_manual_library_create_download_reopen_and_edit(self):
        self.open();b=self.browser
        directory=self.folder/'library_downloads';directory.mkdir(exist_ok=True)
        for p in directory.glob('*.json'):p.unlink()
        b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(directory)))
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=()=>new Promise(r=>setTimeout(r,15));
          $('mode-library').click();await pause();$('save-draft').click();await pause();const namedFirst=$('error').textContent.includes('先填写');
          CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort());
          $('mode-calibration').click();await pause();$('mode-library').click();await pause();
          $('name').value='小翌表情库12.3.json';$('name').dispatchEvent(new Event('change'));
          $('expression-name').value='温和微笑';$('expression-name').dispatchEvent(new Event('change'));
          for(const [id,value] of [[45,2050],[2,2100]]){
            document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause();
            const n=document.querySelector(`input[data-position="${id}"]`);n.value=value;n.dispatchEvent(new Event('change'));
          }
          $('save-shape').click();await pause();const alwaysAll=document.querySelectorAll('#axes tr').length===35;
          $('add-expression').click();await pause();$('expression-name').value='期待';$('expression-name').dispatchEvent(new Event('change'));
          document.querySelector('tr[data-id="3"] input[type=checkbox]').click();await pause();
          // Unfinished last expression is included in the downloadable library.
          $('save-draft').click();await pause();
          $('mode-calibration').click();await pause();const calibrationUntouched=CalibratorApp.project.calibration.blendShapes.every(s=>s.posSize===0);
          $('mode-library').click();await pause();
          return {namedFirst,alwaysAll,calibrationUntouched,shape:CalibratorApp.shape,hidden:[$('export').hidden,$('show-all-label').hidden],writes:CalibratorApp.ctrl.bus.port.writes.length,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result,dict(namedFirst=True,alwaysAll=True,calibrationUntouched=True,shape='pose_6',hidden=[True,True],writes=0,error=None))
        file=directory/'小翌表情库12.3.json'
        end=time.monotonic()+5
        while not file.exists() and time.monotonic()<end:time.sleep(.03)
        raw=json.loads(file.read_text());self.assertEqual(raw['schema'],'yinao-expression-library-1.0');self.assertNotIn('calibration',raw)
        self.assertEqual(len(raw['expressions']),6);self.assertEqual(raw['expressions'][0]['name'],'温和微笑')
        self.assertEqual(raw['expressions'][0]['positions'],[dict(id=2,position=2100),dict(id=45,position=2050)])
        self.assertEqual(raw['savedExpressions'],['pose_1']);self.assertEqual(raw['expressions'][5]['posSize'],1)
        self.assertTrue(all(s['intensity']==1 for s in raw['expressions']))
        self.open();doc=b.call('DOM.getDocument')['root']['nodeId'];field=b.call('DOM.querySelector',dict(nodeId=doc,selector='#import'))['nodeId']
        b.call('DOM.setFileInputFiles',dict(nodeId=field,files=[str(file)]));time.sleep(.15)
        edited=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=()=>new Promise(r=>setTimeout(r,15));
          const rows=[...document.querySelectorAll('#axes tr')].map(r=>Number(r.dataset.id));
          document.querySelector('tr[data-id="45"] input[type=checkbox]').click();await pause();$('save-shape').click();await pause();
          $('add-expression').click();await pause();$('expression-name').value='<img src=x onerror=alert(1)>';$('expression-name').dispatchEvent(new Event('change'));
          $('save-draft').click();await pause();
          return {isLibrary:CalibratorCore.isLibrary(CalibratorApp.project),rows,remaining:CalibratorApp.project.expressions[0].positions,length:CalibratorApp.project.expressions.length,images:document.querySelectorAll('img').length,error:$('error').hidden?null:$('error').textContent,serial:serialRequestCount};
        })()""")
        self.assertTrue(edited['isLibrary']);self.assertEqual(edited['rows'],sorted(r['id'] for r in self.rows))
        self.assertEqual(edited['remaining'],[dict(id=2,position=2100)]);self.assertEqual(edited['length'],7)
        self.assertEqual(edited['images'],0);self.assertEqual(edited['serial'],0);self.assertIsNone(edited['error'])
        screenshot=b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'library.png').write_bytes(base64.b64decode(screenshot['data']))

    def test_11_move_precedes_cycle_and_holds_command_until_manual_stop(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;const port=new CalibratorDemo.DemoPort();await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);
          const end=document.querySelector('input[data-position="2"]');end.value=2060;end.dispatchEvent(new Event('change'));
          const move=document.querySelector('[data-move="2"]'),cycle=document.querySelector('[data-trial="2"]'),a=move.getBoundingClientRect(),b=cycle.getBoundingClientRect();
          const layout=a.right<=b.left&&Math.abs(a.y-b.y)<1&&move.parentElement.children[0]===move;
          move.click();await pause(5);const running=move.textContent==='停止'&&cycle.disabled;
          for(let i=0;i<100&&!CalibratorApp.ctrl.lastMotionReport?.atEndpoint;i++)await pause(30);
          const holding=!!CalibratorApp.ctrl.operation,endpointGoal=CalibratorIO.u16(port.devices.get(2).b,42);move.click();for(let i=0;i<100&&CalibratorApp.ctrl.operation;i++)await pause(30);
          return {holding,endpointGoal,layout,running,finished:!CalibratorApp.ctrl.operation,text:move.textContent,position:CalibratorIO.u16(port.devices.get(2).b,56),speed:CalibratorIO.u16(port.devices.get(2).b,46),error:$('error').hidden?null:$('error').textContent,goals:port.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,4))};
        })()""")
        self.assertTrue(result['layout']);self.assertTrue(result['running']);self.assertTrue(result['holding']);self.assertEqual(result['endpointGoal'],2060);self.assertTrue(result['finished']);self.assertEqual(result['text'],'运动')
        self.assertLessEqual(abs(result['position']-2060),1);self.assertEqual(result['speed'],600);self.assertIsNone(result['error'])
        self.assertTrue(result['goals']);self.assertEqual(set(result['goals']),{300})

    def test_12_losing_focus_cancels_cycle_and_neutral_is_not_editable(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;const port=new CalibratorDemo.DemoPort();await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);
          const start=document.querySelector('[data-start="2"]'),end=document.querySelector('input[data-position="2"]');const fixed=start.textContent==='2047（固定）'&&!start.querySelector('input');end.value=2100;end.dispatchEvent(new Event('change'));
          const reopened=CalibratorCore.importData(JSON.stringify(CalibratorApp.project),'draft.json'),savedStart=reopened.previewStarts??null;
          document.querySelector('[data-trial="2"]').click();for(let i=0;i<80&&!port.writes.length;i++)await pause(10);
          window.dispatchEvent(new Event('blur'));for(let i=0;i<100&&CalibratorApp.ctrl.operation;i++)await pause(30);
          const count=port.writes.length;await pause(150);
          return {fixed,savedStart,stopped:!CalibratorApp.ctrl.operation,speed:CalibratorIO.u16(port.devices.get(2).b,46),unchanged:count===port.writes.length,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result,dict(fixed=True,savedStart=None,stopped=True,speed=600,unchanged=True,error=None))

    def test_13_home_header_is_shared_and_stops_current_action_before_homing(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)});await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          const connect=$('connect'),home=$('home'),stop=$('stop'),r=home.getBoundingClientRect();
          const layout=connect.nextElementSibling===home&&home.nextElementSibling===stop&&Math.abs(r.y-connect.getBoundingClientRect().y)<1;
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);
          const end=document.querySelector('input[data-position="2"]');end.value=2100;end.dispatchEvent(new Event('change'));
          document.querySelector('[data-trial="2"]').click();for(let i=0;i<200&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          home.click();for(let i=0;i<800&&(CalibratorApp.ctrl.operation||CalibratorApp.ctrl.busy||home.disabled);i++)await pause(20);
          const homed=CalibratorApp.ctrl.message.includes('已回中位'),position=CalibratorIO.u16(port.devices.get(2).b,56),speed=CalibratorIO.u16(port.devices.get(2).b,46),error=$('error').hidden?null:$('error').textContent;
          $('mode-library').click();await pause(30);const shared=!home.disabled&&document.querySelectorAll('#home').length===1;
          return {layout,homed,position,speed,shared,error};
        })()""")
        self.assertEqual(result,dict(layout=True,homed=True,position=2047,speed=600,shared=True,error=None))

    def test_14_home_quintic_matches_authoritative_runtime(self):
        from vivis.runtime.homing import smooth_home_targets
        starts={2:2547,32:1900,33:2123,34:2300};duration,at=smooth_home_targets(starts,{sid:2047 for sid in starts},60)
        times=[0,.1,1,duration/2,duration,duration+1]
        result=self.browser.evaluate("(()=>{const p=CalibratorMotion.homePath(new Map("+json.dumps(list(starts.items()))+"));return {duration:p.duration,targets:"+json.dumps(times)+".map(t=>Object.fromEntries(p.at(t)))};})()")
        self.assertAlmostEqual(result['duration'],duration)
        for t,row in zip(times,result['targets']):
            expected=at(t)
            for sid,position in row.items():self.assertLessEqual(abs(position-expected[int(sid)]),.5)

    def test_15_focus_loss_during_stop_does_not_start_a_delayed_home(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2),settleMs:200});await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);
          const end=document.querySelector('input[data-position="2"]');end.value=2100;end.dispatchEvent(new Event('change'));
          document.querySelector('[data-trial="2"]').click();for(let i=0;i<200&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          $('home').click();window.dispatchEvent(new Event('blur'));await pause(1000);
          for(let i=0;i<100&&CalibratorApp.ctrl.operation;i++)await pause(20);
          return {homing:port.writes.some(w=>w.address===42&&CalibratorIO.u16(w.values,4)===60),cancelled:CalibratorApp.ctrl.message.includes('回中已取消'),stopped:!CalibratorApp.ctrl.operation,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result,dict(homing=False,cancelled=True,stopped=True,error=None))


    def test_16_id5_waits_past_2_5_seconds_and_shows_live_state_until_manual_stop(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;
          const port=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]});
          const d=port.devices.get(5);d.position=2203;d.b.set(CalibratorIO.bytes16(2203),42);d.b.set(CalibratorIO.bytes16(2203),56);d.b.set(CalibratorIO.bytes16(1000),46);d.b[26]=d.b[27]=5;d.b[63]=45;
          port.update=d=>{d.last=performance.now();d.b.set(CalibratorIO.bytes16(2203),56);d.b[66]=0;d.b.set([0,0],58);d.b.set(CalibratorIO.bytes16(1104),60);};
          await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          document.querySelector('tr[data-id="5"] input[type=checkbox]').click();await pause(20);
          const input=document.querySelector('input[data-position="5"]');input.value=2238;input.dispatchEvent(new Event('change'));
          document.querySelector('[data-move="5"]').click();for(let i=0;i<200&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          await pause(3200);const running=CalibratorApp.ctrl.phase==='moving'&&!!CalibratorApp.ctrl.operation&&CalibratorApp.ctrl.ready,errorBefore=$('error').hidden?null:$('error').textContent,panel=$('telemetry').innerText;
          $('stop').click();for(let i=0;i<200&&CalibratorApp.ctrl.operation;i++)await pause(20);
          const report=CalibratorApp.ctrl.lastMotionReport;
          globalThis.askCount=0;globalThis.confirm=()=>{askCount++;return false;};$('new').click();await pause(20);
          return {running,errorBefore,panel,report,asks:askCount,restored:CalibratorIO.u16(d.b,46),ready:CalibratorApp.ctrl.ready,readsOnlyShort:port.tx.filter(p=>p[4]===2).every(p=>p[6]<=2),noEEPROM:port.writes.every(w=>[40,42,46].includes(w.address))};
        })()""")
        self.assertTrue(result['running']);self.assertIsNone(result['errorBefore']);self.assertTrue(result['ready']);self.assertEqual(result['asks'],1);self.assertEqual(result['restored'],1000)
        for text in ['ID5 状态','编码器 2203','设置端点 2238','已下发 2238','温度 45℃','负载 80','扭矩上限 1000']:
            self.assertIn(text,result['panel'])
        self.assertTrue(result['readsOnlyShort']);self.assertTrue(result['noEEPROM'])
        r=result['report'];self.assertEqual(r['endpoint'],2238);self.assertEqual(r['beforeStop']['position'],2203);self.assertEqual(r['beforeStop']['lastCommand'],2238);self.assertEqual(r['beforeStop']['remaining'],35)
        self.assertEqual(r['lastCommandBeforeStop'],2238);self.assertEqual(r['cleanup']['holdGoal'],2203);self.assertTrue(r['cleanup']['stopped']);self.assertTrue(r['cleanup']['speedRestored'])
        self.assertEqual(r['outcome'],'cancelled');self.assertIsNone(r['error']);self.assertLessEqual(len(r['samples']),400)

    def test_17_successful_motion_diagnostic_does_not_claim_failure_or_change_speed(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          await c.connect(port);const work=c.preview(5,()=>2053,()=>true);for(let i=0;i<300&&!c.lastMotionReport?.atEndpoint;i++)await new Promise(r=>setTimeout(r,10));await c.stop();await work;const r=c.lastMotionReport;await c.disconnect();return r;
        })()""")
        self.assertEqual(result['outcome'],'reached');self.assertIsNone(result['error']);self.assertTrue(result['cleanup']['stopped']);self.assertTrue(result['cleanup']['speedRestored']);self.assertEqual(result['originalSpeed'],600)

    def test_18_alarm_diagnostic_download_keeps_dirty_draft_and_source_values(self):
        self.open();b=self.browser
        directory=self.folder/'diagnostic_downloads';directory.mkdir(exist_ok=True)
        for p in directory.glob('*.json'):p.unlink()
        b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(directory)))
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));CalibratorApp.ctrl.options.probeTimeoutMs=2;
          const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5)}),d=port.devices.get(5);
          await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);document.querySelector('tr[data-id="5"] input[type=checkbox]').click();await pause(20);
          const input=document.querySelector('input[data-position="5"]');input.value=2100;input.dispatchEvent(new Event('change'));
          const oldUpdate=port.update.bind(port);port.update=d=>{oldUpdate(d);if(CalibratorApp.ctrl.phase==='moving')d.b[65]=4;};
          document.querySelector('[data-move="5"]').click();for(let i=0;i<300&&(CalibratorApp.ctrl.operation||!CalibratorApp.ctrl.motionFault);i++)await pause(20);
          globalThis.askCount=0;globalThis.confirm=()=>{askCount++;return false;};$('new').click();await pause(20);
          return {report:CalibratorApp.ctrl.lastMotionReport,asks:askCount,locked:!CalibratorApp.ctrl.ready};
        })()""")
        self.assertEqual(result['asks'],1);self.assertTrue(result['locked']);self.assertEqual(result['report']['outcome'],'failed');self.assertEqual(result['report']['endpoint'],2100)
        for i in range(50):
            files=list(directory.glob('运动诊断_ID5_*.json'))
            if files:break
            time.sleep(.05)
        self.assertEqual(len(files),1);saved=json.loads(files[0].read_text());self.assertEqual(saved['endpoint'],2100);self.assertEqual(saved['id'],5)

    def test_19_idle_telemetry_is_read_only_and_updates_the_selected_axis(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));CalibratorApp.ctrl.options.probeTimeoutMs=2;
          const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5)});port.devices.get(5).b.set([32,18,2],21);port.devices.get(5).b.set([4,7],26);await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          const d=port.devices.get(5);d.position=2203;d.b.set(CalibratorIO.bytes16(2203),56);d.b[63]=49;d.b.set(CalibratorIO.bytes16(900),16);d.b.set(CalibratorIO.bytes16(800),48);d.b.set(CalibratorIO.bytes16(1104),60);
          // EEPROM maximum is cached from connection; RAM limit is live.
          await pause(650);const panel=$('telemetry').innerText,writeCount=port.writes.length;
          await CalibratorApp.ctrl.disconnect();await pause(300);const offline=$('telemetry').innerText;
          return {panel,offline,writeCount};
        })()""")
        self.assertEqual(result['writeCount'],0)
        for text in ['编码器 2203','温度 49℃','负载 80','扭矩上限 800','PID P32 D18 I2','死区（正/反）4/7']:self.assertIn(text,result['panel'])
        self.assertIn('已断开（最后读数）',result['offline'])

    def test_20_idle_observation_yields_to_motion_without_overwriting_new_state(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5),delayMs:3}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});await c.connect(port);
          const observation=c.observe(5);await new Promise(r=>setTimeout(r,1));const motion=c.preview(5,()=>2053,()=>true);
          for(let i=0;i<300&&!c.lastMotionReport?.atEndpoint;i++)await new Promise(r=>setTimeout(r,10));await c.stop();const values=await Promise.all([observation,motion]);const result={cancelledObservation:values[0]===null,ready:c.ready,broken:c.bus.broken,position:c.states.get(5).position,torque:c.states.get(5).torque,originalSpeed:CalibratorIO.u16(port.devices.get(5).b,46)};await c.disconnect();return result;
        })()""")
        self.assertTrue(result['cancelledObservation']);self.assertTrue(result['ready']);self.assertFalse(result['broken']);self.assertLessEqual(abs(result['position']-2053),1);self.assertEqual(result['torque'],1);self.assertEqual(result['originalSpeed'],600)

    def test_21_point_with_static_offset_remains_active_past_30_seconds_until_manual_stop(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO;
          const port=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=port.devices.get(5);
          d.position=2156;d.b.set(I.bytes16(2156),42);d.b.set(I.bytes16(2156),56);d.b.set(I.bytes16(1000),46);
          port.update=d=>{d.last=performance.now();d.b.set(I.bytes16(2156),56);d.b[66]=0;d.b.set([0,0],58);d.b.set(I.bytes16(40),60);};
          await c.connect(port);let failure=null;const work=c.preview(5,()=>2167,()=>true).catch(e=>{failure=e.message;});
          for(let i=0;i<200&&c.phase!=='moving';i++)await pause(10);const started=performance.now();
          await pause(31000);const running=c.phase==='moving'&&!!c.operation&&c.ready,goal=I.u16(d.b,42),position=I.u16(d.b,56),elapsed=performance.now()-started;
          await c.stop();await work;const report=c.lastMotionReport,restored=I.u16(d.b,46);await c.disconnect();return {running,goal,position,elapsed,failure,report,restored};
        })()""")
        self.assertTrue(result['running']);self.assertEqual(result['goal'],2167);self.assertEqual(result['position'],2156);self.assertGreaterEqual(result['elapsed'],30000);self.assertIsNone(result['failure']);self.assertEqual(result['restored'],1000)
        self.assertEqual(result['report']['outcome'],'reached');self.assertTrue(result['report']['cleanup']['stopped']);self.assertLessEqual(len(result['report']['samples']),400);self.assertLessEqual(len(result['report']['commands']),400)

    def test_22_cycle_sends_only_full_endpoints_and_waits_one_second_after_each_arrival(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          await c.connect(port);const work=c.preview(2,()=>2300,()=>true,{continuous:true});
          for(let i=0;i<1000&&c.lastMotionReport.commands.filter(x=>x.stage==='endpoint').length<3;i++)await pause(10);
          await c.stop();await work;const r=c.lastMotionReport,speed=CalibratorIO.u16(port.devices.get(2).b,46);await c.disconnect();return {report:r,speed};
        })()""")
        r=result['report'];commands=[x for x in r['commands'] if x['stage']=='endpoint'];self.assertGreaterEqual(len(commands),3)
        self.assertEqual([x['position'] for x in commands[:3]],[2047,2300,2047]);self.assertEqual({x['speed'] for x in commands},{300});self.assertFalse(any(x['stage']=='segment' for x in r['commands']))
        self.assertGreaterEqual(commands[1]['elapsedMs']-r['arrivals'][0]['elapsedMs'],1000);self.assertGreaterEqual(commands[2]['elapsedMs']-r['arrivals'][1]['elapsedMs'],1000)
        for a in r['arrivals'][:2]:
            self.assertEqual(len(a['positions']),3);self.assertTrue(all(abs(p-a['target'])<=30 for p in a['positions']));self.assertTrue(all(abs(a['positions'][i]-a['positions'][i-1])<=10 for i in [1,2]))
        self.assertEqual(result['speed'],600)

    def test_23_stop_during_endpoint_pause_cannot_send_a_late_reverse(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          await c.connect(port);const work=c.preview(2,()=>2300,()=>true,{continuous:true});for(let i=0;i<300&&!c.lastMotionReport.arrivals.length;i++)await pause(10);
          const arrived=c.lastMotionReport.arrivals.length===1;await c.stop();await work;const n=port.writes.length;await pause(1100);
          const r=c.lastMotionReport;await c.disconnect();return {arrived,unchanged:n===port.writes.length,endpoints:r.commands.filter(x=>x.stage==='endpoint').map(x=>x.position),cleanup:r.cleanup};
        })()""")
        self.assertTrue(result['arrived']);self.assertTrue(result['unchanged']);self.assertEqual(result['endpoints'],[2047]);self.assertTrue(result['cleanup']['stopped']);self.assertTrue(result['cleanup']['speedRestored'])

    def test_24_static_eleven_count_offset_counts_as_arrived_without_rewriting_the_endpoint(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,port=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=port.devices.get(5);
          d.position=2156;d.b.set(I.bytes16(2156),42);d.b.set(I.bytes16(2156),56);d.b[40]=1;
          port.update=d=>{d.last=performance.now();d.b.set(I.bytes16(2156),56);d.b[66]=0;d.b.set([0,0],58);};
          await c.connect(port);const work=c.preview(5,()=>2167,()=>true);for(let i=0;i<300&&!c.lastMotionReport.atEndpoint;i++)await pause(10);
          await pause(250);const active=!!c.operation,goal=I.u16(d.b,42),reached=c.lastMotionReport.atEndpoint,arrivals=[...c.lastMotionReport.arrivals],beforeWrites=port.writes.filter(w=>w.address===42).map(w=>I.u16(w.values,0));
          await c.stop();await work;const hold=I.u16(d.b,42);await c.disconnect();return {active,goal,reached,arrivals,beforeWrites,hold};
        })()""")
        self.assertTrue(result['active']);self.assertTrue(result['reached']);self.assertEqual(result['goal'],2167);self.assertEqual(result['beforeWrites'],[2167]);self.assertEqual(result['arrivals'][0]['positions'],[2156,2156,2156]);self.assertEqual(result['hold'],2156)

    def test_25_stable_feedback_outside_thirty_counts_does_not_reverse(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=port.devices.get(2);
          d.position=2000;d.b.set(I.bytes16(2000),42);d.b.set(I.bytes16(2000),56);
          port.update=d=>{d.last=performance.now();d.b.set(I.bytes16(2000),56);d.b[66]=0;d.b.set([0,0],58);};
          await c.connect(port);const work=c.preview(2,()=>2300,()=>true,{continuous:true});await pause(1600);const active=!!c.operation,arrivals=c.lastMotionReport.arrivals.length,endpoints=c.lastMotionReport.commands.filter(x=>x.stage==='endpoint').map(x=>x.position);
          await c.stop();await work;await c.disconnect();return {active,arrivals,endpoints};
        })()""")
        self.assertEqual(result,dict(active=True,arrivals=0,endpoints=[2047]))


if __name__=='__main__':unittest.main()
