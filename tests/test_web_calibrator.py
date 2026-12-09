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
        cls.folder=ROOT/'outputs/calibration_tests/endpoint_0_2_14';cls.folder.mkdir(parents=True,exist_ok=True)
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
        self.assertGreaterEqual(len(results),53)
        for r in results:
            with self.subTest(case=r['name']):self.assertTrue(r['ok'],r.get('error'))

    def test_02_new_file_and_minimal_interface(self):
        self.open()
        result=self.browser.evaluate("({shapes:document.querySelectorAll('#shapes button').length,rows:document.querySelectorAll('#axes tr').length,zero:CalibratorApp.project.calibration.blendShapes.every(s=>s.posSize===0),saved:CalibratorApp.project.savedShapes.length,text:document.body.innerText})")
        self.assertEqual(result['shapes'],52);self.assertEqual(result['rows'],0);self.assertTrue(result['zero']);self.assertEqual(result['saved'],0)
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
            names=z.namelist();self.assertEqual(len(names),6)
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
        self.assertEqual(result['rows'],0);self.assertGreater(result['n'],0);self.assertEqual(result['saved'],52)
        self.assertEqual(b.evaluate("document.querySelectorAll('[data-unavailable]').length"),result['n'])
        b.evaluate("""(async()=>{const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort());$('mode-library').click();await pause(30);$('mode-calibration').click();await pause(30);$('show-all').click();})()""")
        self.assertEqual(b.evaluate("document.querySelectorAll('#axes tr').length"),len(self.rows))

    def test_07_native_draft_export_and_eeprom_bounds_validation(self):
        self.open();b=self.browser
        directory=self.folder/'downloads';directory.mkdir(exist_ok=True)
        for p in directory.glob('*.json'):p.unlink()
        b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(directory)))
        b.evaluate("document.getElementById('save-draft').click()")
        end=time.monotonic()+5
        while not list(directory.glob('*.json')) and time.monotonic()<end:time.sleep(.03)
        draft=json.loads(next(directory.glob('*.json')).read_text());self.assertTrue(all(s['posSize']==0 for s in draft['calibration']['blendShapes']))
        self.assertEqual(draft['savedShapes'],[]);self.assertNotIn('name',draft)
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
          $('mode-library').click();await pause();$('export').click();await pause();const namedFirst=$('error').textContent.includes('先填写');
          CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort());
          $('mode-calibration').click();await pause();$('mode-library').click();await pause();
          $('name').value='小翌表情库12.3.json';$('name').dispatchEvent(new Event('change'));
          $('expression-name').value='温和微笑';$('expression-name').dispatchEvent(new Event('change'));
          for(const e of CalibratorApp.project.expressions)CalibratorCore.describe(CalibratorApp.project,e.id,e.name+'，用于库编辑测试');
          for(const [id,value] of [[45,2050],[2,2100]]){
            document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause();
            const n=document.querySelector(`input[data-position="${id}"]`);n.value=value;n.dispatchEvent(new Event('change'));
          }
          $('save-shape').click();await pause();const onlySelected=document.querySelectorAll('#axes tr').length===2;
          $('add-expression').click();await pause();$('expression-name').value='期待';$('expression-name').dispatchEvent(new Event('change'));
          document.querySelector('tr[data-id="3"] input[type=checkbox]').click();await pause();
          // Unsaved pose edits remain in the file; all descriptions must be present.
          $('expression-description').value='期待的表情，用于等待好消息';$('expression-description').dispatchEvent(new Event('input'));$('export').click();await pause();
          $('mode-calibration').click();await pause();const calibrationUntouched=CalibratorApp.project.calibration.blendShapes.every(s=>s.posSize===0);
          $('mode-library').click();await pause();
          return {namedFirst,onlySelected,calibrationUntouched,shape:CalibratorApp.shape,hidden:[$('export').hidden,$('show-all-label').hidden],writes:CalibratorApp.ctrl.bus.port.writes.length,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertTrue(result.pop('shape').startswith('pose_'));self.assertEqual(result,dict(namedFirst=True,onlySelected=True,calibrationUntouched=True,hidden=[False,False],writes=0,error=None))
        file=directory/'小翌表情库12.3.json'
        end=time.monotonic()+5
        while not file.exists() and time.monotonic()<end:time.sleep(.03)
        raw=json.loads(file.read_text());self.assertEqual(raw['schema'],'yinao-expression-library-2.0');self.assertNotIn('calibration',raw);self.assertNotIn('name',raw)
        self.assertEqual(len(raw['expressions']),6);self.assertEqual(raw['expressions'][0]['name'],'温和微笑')
        self.assertEqual(raw['expressions'][0]['positions'],[dict(id=2,position=2100),dict(id=45,position=2050)])
        self.assertEqual(raw['savedExpressions'],['pose_1']);self.assertEqual(raw['expressions'][5]['posSize'],1)
        self.assertTrue(all(set(s)=={'id','familyId','name','description','posSize','positions'} for s in raw['expressions']))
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
        self.assertTrue(edited['isLibrary']);self.assertEqual(edited['rows'],[2,45])
        self.assertEqual(edited['remaining'],[dict(id=2,position=2100)]);self.assertEqual(edited['length'],7)
        self.assertEqual(edited['images'],0);self.assertEqual(edited['serial'],0);self.assertIsNone(edited['error'])
        screenshot=b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'library.png').write_bytes(base64.b64decode(screenshot['data']))

    def test_11_enter_replaces_move_button_and_finishes_at_exact_endpoint(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          CalibratorApp.ctrl.options.probeTimeoutMs=2;const port=new CalibratorDemo.DemoPort();await CalibratorApp.ctrl.connect(port);$('new').click();await pause(20);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);
          const end=document.querySelector('[data-position="2"]');end.value=2060;end.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
          const cycle=document.querySelector('[data-trial="2"]'),running=cycle.disabled;
          for(let i=0;i<500&&CalibratorApp.ctrl.operation;i++)await pause(20);
          return {missing:!document.querySelector('[data-move]'),running,endpointGoal:CalibratorIO.u16(port.devices.get(2).b,42),finished:!CalibratorApp.ctrl.operation,position:CalibratorIO.u16(port.devices.get(2).b,56),speed:CalibratorIO.u16(port.devices.get(2).b,46),error:$('error').hidden?null:$('error').textContent,goals:port.writes.filter(w=>w.address===42).map(w=>CalibratorIO.u16(w.values,4))};
        })()""")
        self.assertTrue(result['missing']);self.assertTrue(result['running']);self.assertEqual(result['endpointGoal'],2060);self.assertTrue(result['finished'])
        self.assertLessEqual(abs(result['position']-2060),1);self.assertEqual(result['speed'],600);self.assertIsNone(result['error'])
        self.assertTrue(result['goals']);self.assertEqual(set(result['goals']),{600})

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
          const homed=CalibratorApp.ctrl.message.includes('回中完成'),position=CalibratorIO.u16(port.devices.get(2).b,56),speed=CalibratorIO.u16(port.devices.get(2).b,46),error=$('error').hidden?null:$('error').textContent;
          $('mode-library').click();await pause(30);const shared=!home.disabled&&document.querySelectorAll('#home').length===1;
          return {layout,homed,position,speed,shared,error};
        })()""")
        self.assertEqual(result,dict(layout=True,homed=True,position=2047,speed=600,shared=True,error=None))

    def test_14_enabled_home_sends_one_verified_full_group_destination_at_300(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,9,24,32,33,34].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          for(const[id,d]of p.devices){const position=id===2?2400:id===32?1900:2100;d.position=position;d.b.set(I.bytes16(position),56);d.b.set(I.bytes16(position),42);d.b[40]=1;}
          await c.connect(p);const before=[...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]);await c.home(()=>true);
          const result={report:c.lastMotionReport,packets:p.tx.filter(p=>p[4]===131&&p[5]===42),unchanged:JSON.stringify(before)===JSON.stringify([...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]])),ready:c.ready};await c.disconnect();return result;
        })()""")
        self.assertTrue(r['ready']);self.assertTrue(r['unchanged']);self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(r['report']['speed'],300)
        self.assertEqual([w['stage'] for w in r['report']['commands']],['endpoint']);self.assertTrue(r['report']['commands'][0]['readbackConfirmed']);self.assertEqual(len(r['packets']),1)
        raw=r['packets'][0];self.assertEqual([raw[k] for k in range(7,len(raw)-1,7)],[2,9,24,32,33,34])
        for k in range(7,len(raw)-1,7):self.assertEqual((raw[k+1]|raw[k+2]<<8,raw[k+5]|raw[k+6]<<8),(2047,300))
        (self.folder/'home_direct_300.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))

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
          return {homing:CalibratorApp.ctrl.lastMotionReport?.mode==='home',cancelled:CalibratorApp.ctrl.message.includes('回中已取消'),stopped:!CalibratorApp.ctrl.operation,error:$('error').hidden?null:$('error').textContent};
        })()""")
        self.assertEqual(result,dict(homing=False,cancelled=True,stopped=True,error=None))


    def test_16_id5_static_offset_auto_finishes_and_continues_live_state(self):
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
          document.querySelector('[data-position="5"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));for(let i=0;i<200&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          await pause(3200);const running=CalibratorApp.ctrl.phase==='moving'&&!!CalibratorApp.ctrl.operation&&CalibratorApp.ctrl.ready,errorBefore=$('error').hidden?null:$('error').textContent,panel=$('telemetry').innerText;
          $('stop').click();for(let i=0;i<200&&CalibratorApp.ctrl.operation;i++)await pause(20);
          const report=CalibratorApp.ctrl.lastMotionReport;
          globalThis.askCount=0;globalThis.confirm=()=>{askCount++;return false;};$('new').click();await pause(20);
          return {running,errorBefore,panel,report,asks:askCount,restored:CalibratorIO.u16(d.b,46),ready:CalibratorApp.ctrl.ready,readsOnlyShort:port.tx.filter(p=>p[4]===2).every(p=>p[6]<=2),noEEPROM:port.writes.every(w=>[40,42,46].includes(w.address))};
        })()""")
        self.assertFalse(result['running']);self.assertIsNone(result['errorBefore']);self.assertTrue(result['ready']);self.assertEqual(result['asks'],1);self.assertEqual(result['restored'],1000)
        for text in ['ID5 状态','编码器 2203','设置端点 2238','已下发 2238','温度 45℃','负载 80','扭矩上限 1000']:
            self.assertIn(text,result['panel'])
        self.assertTrue(result['readsOnlyShort']);self.assertTrue(result['noEEPROM'])
        r=result['report'];self.assertEqual(r['endpoint'],2238);self.assertEqual(r['beforeStop']['position'],2203);self.assertEqual(r['beforeStop']['lastCommand'],2238);self.assertEqual(r['beforeStop']['remaining'],35)
        self.assertEqual(r['lastCommandBeforeStop'],2238);self.assertTrue(r['cleanup']['keptEndpoint']);self.assertTrue(r['cleanup']['stopped']);self.assertTrue(r['cleanup']['speedRestored'])
        self.assertEqual(r['outcome'],'reached');self.assertIsNone(r['error']);self.assertLessEqual(len(r['samples']),400);self.assertEqual(r['warnings'][0]['text'],'舵机ID5位置有35偏差！')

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
          document.querySelector('[data-position="5"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));for(let i=0;i<300&&(CalibratorApp.ctrl.operation||!CalibratorApp.ctrl.motionFault);i++)await pause(20);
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
          // EEPROM maximum and the live RAM limit intentionally differ.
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

    def test_21_point_with_static_offset_finishes_without_a_timeout_or_manual_stop(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO;
          const port=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=port.devices.get(5);
          d.position=2156;d.b.set(I.bytes16(2156),42);d.b.set(I.bytes16(2156),56);d.b.set(I.bytes16(1000),46);
          port.update=d=>{d.last=performance.now();d.b.set(I.bytes16(2156),56);d.b[66]=0;d.b.set([0,0],58);d.b.set(I.bytes16(40),60);};
          await c.connect(port);let failure=null;const work=c.preview(5,()=>2167,()=>true).catch(e=>{failure=e.message;});
          for(let i=0;i<200&&c.phase!=='moving';i++)await pause(10);const started=performance.now();
          await work;await pause(250);const running=c.phase==='moving'&&!!c.operation&&c.ready,goal=I.u16(d.b,42),position=I.u16(d.b,56),elapsed=performance.now()-started;
          await c.stop();await work;const report=c.lastMotionReport,restored=I.u16(d.b,46);await c.disconnect();return {running,goal,position,elapsed,failure,report,restored};
        })()""")
        self.assertFalse(result['running']);self.assertEqual(result['goal'],2167);self.assertEqual(result['position'],2156);self.assertGreaterEqual(result['elapsed'],900);self.assertLess(result['elapsed'],5000);self.assertIsNone(result['failure']);self.assertEqual(result['restored'],1000)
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
            self.assertEqual(len(a['positions']),6);self.assertTrue(all(abs(a['positions'][i]-a['positions'][i-1])<10 for i in range(1,6)))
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
        self.assertFalse(result['active']);self.assertTrue(result['reached']);self.assertEqual(result['goal'],2167);self.assertEqual(result['beforeWrites'],[2167]);self.assertEqual(result['arrivals'][0]['positions'],[2156]*6);self.assertEqual(result['hold'],2167)

    def test_25_stable_feedback_outside_thirty_counts_warns_and_still_reverses(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=port.devices.get(2);
          d.position=2000;d.b.set(I.bytes16(2000),42);d.b.set(I.bytes16(2000),56);
          port.update=d=>{d.last=performance.now();d.b.set(I.bytes16(2000),56);d.b[66]=0;d.b.set([0,0],58);};
          await c.connect(port);const work=c.preview(2,()=>2300,()=>true,{continuous:true});for(let i=0;i<400&&!c.warningText;i++)await pause(10);const warning=c.warningText;
          for(let i=0;i<600&&c.lastMotionReport.commands.filter(x=>x.stage==='endpoint').length<2;i++)await pause(10);const active=!!c.operation,arrivals=c.lastMotionReport.arrivals.length,endpoints=c.lastMotionReport.commands.filter(x=>x.stage==='endpoint').map(x=>x.position),ready=c.ready;
          await c.stop();await work;await c.disconnect();return {active,arrivals,endpoints,warning,ready};
        })()""")
        self.assertTrue(result['active']);self.assertTrue(result['ready']);self.assertGreaterEqual(result['arrivals'],1);self.assertEqual(result['endpoints'][:2],[2047,2300]);self.assertEqual(result['warning'],'舵机ID2位置有47偏差！')


    def test_26_library_linked_buttons_precede_save_and_finish_with_endpoints_held(self):
        self.open();b=self.browser
        result=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));
          const hidden=$('pose-move').hidden&&$('pose-cycle').hidden;
          const port=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))});globalThis.linkedPort=port;
          CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(port);$('mode-library').click();await pause(20);
          for(const [id,p] of [[2,2250],[3,1960]]){document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(20);const n=document.querySelector(`input[data-position="${id}"]`);n.value=p;n.dispatchEvent(new Event('change'));}
          const order=$('pose-move').nextElementSibling===$('pose-cycle')&&$('pose-cycle').nextElementSibling===$('save-shape');
          return {hidden,order,shown:!$('pose-move').hidden&&!$('pose-cycle').hidden,enabled:!$('pose-move').disabled};
        })()""")
        self.assertEqual(result,dict(hidden=True,order=True,shown=True,enabled=True))
        rect=b.evaluate("(()=>{const r=document.getElementById('pose-move').getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()")
        b.call('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',clickCount=1,**rect));b.call('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',clickCount=1,**rect))
        end=time.monotonic()+8
        while b.evaluate('!!CalibratorApp.ctrl.operation') and time.monotonic()<end:time.sleep(.03)
        result=b.evaluate("({active:!!CalibratorApp.ctrl.operation,report:CalibratorApp.ctrl.lastMotionReport,goals:[...linkedPort.devices].map(([id,d])=>[id,CalibratorIO.u16(d.b,42)]),speeds:[...linkedPort.devices].map(([id,d])=>[id,CalibratorIO.u16(d.b,46)]),writes:linkedPort.writes,saveEnabled:!document.getElementById('save-shape').disabled,error:document.getElementById('error').hidden?null:document.getElementById('error').textContent})")
        self.assertFalse(result['active']);self.assertIsNone(result['error']);self.assertTrue(result['saveEnabled']);self.assertEqual(result['report']['outcome'],'reached')
        self.assertEqual(result['goals'],[[2,2250],[3,1960]]);self.assertEqual(result['speeds'],[[2,600],[3,600]])
        self.assertTrue(result['report']['cleanup']['keptEndpoint']);self.assertFalse(any(w['stage']=='stop_hold' for w in result['report']['commands']))
        self.assertTrue(all(w['id'] in [2,3] and w['address'] in [40,42,46] for w in result['writes']))
        screenshot=b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'linked_library.png').write_bytes(base64.b64decode(screenshot['data']))

    def test_27_one_axis_with_over_ten_count_jumps_prevents_group_arrival(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),update=p.update.bind(p),command=p.command.bind(p);let frame=0;
          p.command=raw=>{if(raw[4]===2&&raw[2]===3&&raw[5]===56&&I.u16(p.devices.get(3).b,42)===2160)frame++;return command(raw);};
          p.update=d=>{if(d===p.devices.get(3)&&I.u16(d.b,42)===2160){d.last=performance.now();d.position=frame%2?2100:2112;d.b.set(I.bytes16(d.position),56);d.b[66]=0;d.b.set([0,0],58);}else update(d);};
          await c.connect(p);const work=c.pose([{id:2,position:2100},{id:3,position:2160}],()=>true);await pause(3400);
          const active=!!c.operation,arrivals=c.lastMotionReport.arrivals.filter(a=>a.stage==='expression').length,at=c.lastMotionReport.atEndpoint,position=c.states.get(2).position;
          await c.stop();await work;const report=c.lastMotionReport;await c.disconnect();return {active,arrivals,at,position,report};
        })()""")
        self.assertTrue(r['active']);self.assertFalse(r['at']);self.assertEqual(r['arrivals'],0);self.assertEqual(r['position'],2100);self.assertEqual(r['report']['outcome'],'cancelled')

    def test_28_linked_cycle_includes_full_neck_and_waits_after_all_axes_arrive(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),ids=[2,3,32,33,34],p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[...ids,9,24].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          await c.connect(p);const work=c.pose([{id:2,position:2167},{id:3,position:1987},{id:32,position:2077},{id:33,position:2027},{id:34,position:2057}],()=>true,{continuous:true});
          for(let i=0;i<900&&c.lastMotionReport.commands.filter(w=>['neutral','expression'].includes(w.stage)).length<3;i++)await pause(10);
          await c.stop();await work;const report=c.lastMotionReport,tx=p.tx,writes=p.writes;await c.disconnect();return {report,tx,writes};
        })()""")
        commands=[w for w in r['report']['commands'] if w['stage'] in ['neutral','expression']];self.assertGreaterEqual(len(commands),3)
        self.assertEqual([w['stage'] for w in commands[:3]],['neutral','expression','neutral'])
        for i in [0,1]:self.assertGreaterEqual(commands[i+1]['elapsedMs']-r['report']['arrivals'][i]['elapsedMs'],1000)
        for arrival in r['report']['arrivals'][:2]:
            self.assertEqual(len(arrival['axes']),5)
            for a in arrival['axes']:
                self.assertEqual(len(a['positions']),6);self.assertTrue(all(abs(a['positions'][j]-a['positions'][j-1])<10 for j in range(1,6)))
        for raw in [raw for raw in r['tx'] if raw[4]==131 and raw[5]==42]:
            self.assertEqual([raw[k] for k in range(7,len(raw)-1,7)],[2,3,32,33,34]);self.assertTrue(all(1<=(raw[k+5]|raw[k+6]<<8)<=300 for k in range(7,len(raw)-1,7)))
        self.assertFalse(any(w['id'] in [9,24] or w['address']<40 or w['address']==41 for w in r['writes']))

    def test_29_stop_in_group_dwell_prevents_late_reverse_and_restores_each_original_speed(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});p.devices.get(2).b.set(I.bytes16(1000),46);
          await c.connect(p);const work=c.pose([{id:2,position:2100},{id:3,position:2080}],()=>true,{continuous:true});for(let i=0;i<400&&!c.lastMotionReport.arrivals.length;i++)await pause(10);
          const arrived=c.lastMotionReport.arrivals.length===1;await c.stop();await work;const n=p.writes.length;await pause(1100);const unchanged=n===p.writes.length,report=c.lastMotionReport,speeds=[...p.devices].map(([id,d])=>[id,I.u16(d.b,46)]);await c.disconnect();return {arrived,unchanged,report,speeds};
        })()""")
        self.assertTrue(r['arrived']);self.assertTrue(r['unchanged']);self.assertEqual(r['speeds'],[[2,1000],[3,600]]);self.assertTrue(r['report']['cleanup']['stopped'])
        self.assertFalse(any(w['stage']=='expression' for w in r['report']['commands']));self.assertEqual(r['report']['outcome'],'cancelled')

    def test_30_invalid_group_rejects_before_any_ram_write(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,results=[];
          for(const kind of ['missing','duplicate','endpoint','neutral','speed','moving','empty']) {
            const p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3,32,33,34].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});await c.connect(p);let entries=[{id:2,position:2100},{id:3,position:2100}];
            if(kind==='missing')entries.push({id:200,position:2050});if(kind==='duplicate')entries.push({id:2,position:2100});if(kind==='endpoint')entries[1].position=4095;if(kind==='empty')entries=[];
            const d=p.devices.get(3);if(kind==='neutral'){d.b.set(I.bytes16(2050),9);d.position=2100;d.b.set(I.bytes16(2100),42);d.b.set(I.bytes16(2100),56);}if(kind==='speed')d.b[18]=0;if(kind==='moving'){d.b[40]=1;d.b.set(I.bytes16(1),46);d.b.set(I.bytes16(2200),42);}
            let error=null;try{await c.pose(entries,()=>true);}catch(e){error=e.message;}results.push({kind,error,writes:p.writes.length});await c.disconnect();
          }return results;
        })()""")
        self.assertEqual(len(r),7)
        for case in r:
            with self.subTest(case=case['kind']):self.assertIsNotNone(case['error']);self.assertEqual(case['writes'],0)

    def test_31_unsettled_group_never_restores_faster_speeds(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id)),settleMs:5000}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});for(const d of p.devices.values())d.b.set(I.bytes16(1000),46);
          await c.connect(p);let error=null;const work=c.pose([{id:2,position:2160},{id:3,position:2100}],()=>true,{continuous:true}).catch(e=>{error=e.message;});for(let i=0;i<400&&c.phase!=='moving';i++)await pause(10);await c.stop();await work;
          const ready=c.ready,restores=p.writes.filter(w=>w.address===46),report=c.lastMotionReport;await c.disconnect();return {error,ready,restores,report};
        })()""")
        self.assertFalse(r['ready']);self.assertTrue(r['error']);self.assertIn('原速度1000',r['error']);self.assertEqual(r['restores'],[]);self.assertEqual(r['report']['outcome'],'failed')

    def test_32_cancel_during_group_preflight_does_not_start_any_axis(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id)),delayMs:3}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});await c.connect(p);
          const work=c.pose([{id:2,position:2100},{id:3,position:2000}],()=>true);await pause(5);await c.stop();await work;const result={writes:p.writes.length,active:!!c.operation,report:c.lastMotionReport};await c.disconnect();return result;
        })()""")
        self.assertEqual(r['writes'],0);self.assertFalse(r['active']);self.assertEqual(r['report']['outcome'],'cancelled')

    def test_33_static_eleven_count_group_offsets_keep_full_expression_goals(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          p.update=d=>{const goal=I.u16(d.b,42);d.position=goal===2047?2047:goal-11;d.b.set(I.bytes16(d.position),56);d.b[66]=0;d.b.set([0,0],58);};
          await c.connect(p);await c.pose([{id:2,position:2167},{id:3,position:2100}],()=>true);const report=c.lastMotionReport,goals=[...p.devices].map(([id,d])=>[id,I.u16(d.b,42)]),positions=[...p.devices].map(([id,d])=>[id,I.u16(d.b,56)]);await c.disconnect();return {report,goals,positions};
        })()""")
        self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(r['goals'],[[2,2167],[3,2100]]);self.assertEqual(r['positions'],[[2,2156],[3,2089]])
        self.assertTrue(r['report']['cleanup']['keptEndpoint']);self.assertFalse(any(w['stage']=='stop_hold' for w in r['report']['commands']))

    def test_34_losing_focus_stops_all_linked_axes_without_replaying(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms));CalibratorApp.ctrl.options.probeTimeoutMs=2;
          const p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))});await CalibratorApp.ctrl.connect(p);$('mode-library').click();await pause(20);
          for(const id of [2,3]){document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(20);const n=document.querySelector(`input[data-position="${id}"]`);n.value=2100;n.dispatchEvent(new Event('change'));}
          $('pose-cycle').click();for(let i=0;i<400&&!p.writes.length;i++)await pause(10);const busy=$('mode-calibration').disabled&&$('save-shape').disabled;window.dispatchEvent(new Event('blur'));
          for(let i=0;i<400&&CalibratorApp.ctrl.operation;i++)await pause(10);const n=p.writes.length;await pause(1100);return {busy,stopped:!CalibratorApp.ctrl.operation,unchanged:n===p.writes.length,report:CalibratorApp.ctrl.lastMotionReport};
        })()""")
        self.assertTrue(r['busy']);self.assertTrue(r['stopped']);self.assertTrue(r['unchanged']);self.assertTrue(r['report']['cleanup']['stopped'])

    def test_35_group_disconnect_fault_blocks_new_motion_and_reconnect_does_not_replay(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),rows=CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id)),p=new CalibratorDemo.DemoPort({devices:rows}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});await c.connect(p);
          let error=null;const entries=[{id:2,position:2160},{id:3,position:2100}],work=c.pose(entries,()=>true,{continuous:true}).catch(e=>{error=e.message;});for(let i=0;i<400&&c.phase!=='moving';i++)await pause(10);
          p.unplug();await work;const ready=c.ready,n=p.writes.length;let refused=false;try{await c.pose(entries,()=>true);}catch(e){refused=true;}await pause(100);const unchanged=n===p.writes.length;
          const next=new CalibratorDemo.DemoPort({devices:rows});await c.connect(next);const result={error,ready,refused,unchanged,newWrites:next.writes.length};await c.disconnect();return result;
        })()""")
        self.assertTrue(r['error']);self.assertFalse(r['ready']);self.assertTrue(r['refused']);self.assertTrue(r['unchanged']);self.assertEqual(r['newWrites'],0)


    def test_36_home_model_mode_failure_names_axis_downloads_diagnostic_and_is_not_duplicated(self):
        self.open();b=self.browser;directory=self.folder/'home_diagnostic_downloads';directory.mkdir(exist_ok=True)
        b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(directory)))
        r=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)});CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(20);
          p.devices.get(2).b[33]=1;$('home').click();for(let i=0;i<400&&$('error').hidden;i++)await pause(10);await pause(30);
          return {text:$('error').textContent,duplicateHidden:$('status').hidden,report:CalibratorApp.ctrl.lastMotionReport,writes:p.writes.length};
        })()""")
        self.assertIn('ID2',r['text']);self.assertIn('位置模式=1',r['text']);self.assertTrue(r['duplicateHidden']);self.assertEqual(r['writes'],0)
        self.assertEqual(r['report']['mode'],'home');self.assertEqual(r['report']['failureDevice']['mode'],1);self.assertEqual(r['report']['outcome'],'failed');self.assertIsNone(r['report']['cleanup'])
        end=time.monotonic()+4
        while not list(directory.glob('运动诊断_回中_*.json')) and time.monotonic()<end:time.sleep(.03)
        self.assertTrue(list(directory.glob('运动诊断_回中_*.json')))

    def home_drift(self,shift,*,neck=False,cancel=False,unstable=False,persistent=False):
        self.open()
        return self.browser.evaluate("""(async()=>{
          const shift=SHIFT,neck=NECK,cancel=CANCEL,unstable=UNSTABLE,persistent=PERSISTENT,pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,ids=neck?[2,9,24,32,33,34]:[2],p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>ids.includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=p.devices.get(2),update=p.update.bind(p),command=p.command.bind(p);
          d.position=2100;d.b.set(I.bytes16(2100),42);d.b.set(I.bytes16(2100),56);d.b.set(I.bytes16(1000),46);let forced=false,primed=false,frame=0,entered=false;
          p.update=x=>{if(forced&&x===d){x.last=performance.now();x.position=(persistent?I.u16(x.b,42):2100)+shift+(unstable&&frame%2?4:0);x.b.set(I.bytes16(x.position),56);x.b[66]=0;x.b.set([0,0],58);}else update(x);};
          p.command=async raw=>{if(forced&&raw[4]===2&&raw[2]===2&&raw[5]===56)frame++;if(raw[4]===131&&raw[5]===42){if(!primed){primed=true;await command(raw);forced=true;return;}if(!persistent)forced=false;}return command(raw);};
          await c.connect(p);const before=[...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]);let error=null;const work=c.home(()=>true).catch(e=>{error=e.message;});
          if(cancel){for(let i=0;i<1000&&!entered;i++){entered=c.lastMotionReport.commands.some(w=>w.stage==='endpoint'&&w.targets.every(([,p])=>p===2047));if(!entered)await pause(10);}await c.stop();}await work;
          const result={error,entered,ready:c.ready,report:c.lastMotionReport,tx:p.tx,writes:p.writes,goals:[...p.devices].map(([id,d])=>[id,I.u16(d.b,42)]),speeds:[...p.devices].map(([id,d])=>[id,I.u16(d.b,46)]),unchanged:JSON.stringify(before)===JSON.stringify([...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]))};await c.disconnect();return result;
        })()""".replace('SHIFT',str(shift)).replace('NECK',str(neck).lower()).replace('CANCEL',str(cancel).lower()).replace('UNSTABLE',str(unstable).lower()).replace('PERSISTENT',str(persistent).lower()))

    def test_37_home_sends_direct_neutral_once_and_ignores_stable_encoder_bias(self):
        r=self.home_drift(11,neck=True)
        self.assertIsNone(r['error']);self.assertTrue(r['ready']);self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(r['report']['reference'],'verified_endpoint');self.assertTrue(r['unchanged'])
        self.assertEqual(dict(r['speeds'])[2],1000)
        self.assertEqual([w['stage'] for w in r['report']['commands']],['prime','endpoint'])
        self.assertTrue(all(w['readbackConfirmed'] for w in r['report']['commands']))
        self.assertTrue(all(p==2047 for _,p in r['report']['commands'][1]['targets']))
        for raw in [raw for raw in r['tx'] if raw[4]==131 and raw[5]==42]:
            self.assertEqual([raw[k] for k in range(7,len(raw)-1,7)],[2,9,24,32,33,34]);self.assertTrue(all((raw[k+5]|raw[k+6]<<8)==300 for k in range(7,len(raw)-1,7)))
        (self.folder/'home_offset_success.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))

    def test_38_home_feedback_beyond_thirty_counts_only_warns_and_finishes(self):
        r=self.home_drift(45,persistent=True)
        self.assertIsNone(r['error']);self.assertTrue(r['ready']);self.assertEqual(r['report']['outcome'],'reached');self.assertTrue(r['unchanged'])
        self.assertEqual(r['report']['warnings'][0]['text'],'舵机ID2位置有45偏差！');self.assertTrue(r['report']['cleanup']['stopped']);self.assertEqual(dict(r['goals'])[2],2047)

    def test_39_sub_ten_count_home_jitter_and_small_bias_are_silently_accepted(self):
        r=self.home_drift(11,unstable=True,persistent=True)
        self.assertIsNone(r['error']);self.assertTrue(r['ready']);self.assertEqual(r['report']['warnings'],[]);self.assertTrue(r['unchanged'])

    def test_40_cancel_during_home_stability_confirmation_cannot_restart_the_curve(self):
        r=self.home_drift(11,cancel=True)
        self.assertIsNone(r['error']);self.assertTrue(r['entered']);self.assertEqual(r['report']['outcome'],'cancelled');self.assertEqual(r['report']['arrivals'],[])
        self.assertEqual(r['report']['commands'][-1]['stage'],'stop_hold');self.assertTrue(r['report']['cleanup']['stopped']);self.assertTrue(r['unchanged'])

    def test_41_idle_status_rereads_full_configuration_goal_and_runtime_torque_limit(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5)});CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(20);
          const d=p.devices.get(5);d.b.set([16,12,3],21);d.b[26]=4;d.b[27]=6;d.b.set(I.bytes16(800),48);d.b.set(I.bytes16(2180),42);d.position=2177;d.b.set(I.bytes16(2177),56);d.b[63]=42;
          await CalibratorApp.ctrl.observe(5);for(let i=0;i<200&&!$('telemetry').textContent.includes('P16 D12 I3');i++)await pause(10);const panel=$('telemetry').innerText,result={panel,state:CalibratorApp.ctrl.states.get(5),writes:p.writes.length};await CalibratorApp.ctrl.disconnect();return result;
        })()""")
        for text in ['编码器 2177','已下发 2180','扭矩上限 800','P16 D12 I3','死区（正/反）4/6','温度 42℃']:self.assertIn(text,r['panel'])
        self.assertEqual(r['writes'],0)

    def test_42_active_status_refreshes_configuration_without_changing_it(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===5)});CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(20);
          document.querySelector('tr[data-id="5"] input[type=checkbox]').click();await pause(20);const n=document.querySelector('input[data-position="5"]');n.value=2167;n.dispatchEvent(new Event('change'));document.querySelector('[data-position="5"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));for(let i=0;i<300&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          const d=p.devices.get(5);d.b.set([12,9,1],21);d.b.set(I.bytes16(650),48);CalibratorApp.ctrl.states.get(5).configStamp=performance.now()-1100;
          for(let i=0;i<300&&!$('telemetry').textContent.includes('P12 D9 I1');i++)await pause(10);const panel=$('telemetry').innerText;$('stop').click();for(let i=0;i<400&&CalibratorApp.ctrl.operation;i++)await pause(10);
          return {panel,ready:CalibratorApp.ctrl.ready,noConfigurationWrites:p.writes.every(w=>[40,42,46].includes(w.address)),limit:I.u16(d.b,48),pid:[...d.b.slice(21,24)]};
        })()""")
        self.assertIn('P12 D9 I1',r['panel']);self.assertIn('扭矩上限 650',r['panel']);self.assertTrue(r['ready']);self.assertTrue(r['noConfigurationWrites']);self.assertEqual(r['limit'],650);self.assertEqual(r['pid'],[12,9,1])

    def test_43_persistent_home_bias_does_not_walk_the_reference_or_stop_calibration(self):
        r=self.home_drift(11,persistent=True)
        self.assertIsNone(r['error']);self.assertTrue(r['ready']);self.assertTrue(r['unchanged']);self.assertEqual(r['report']['warnings'],[])
        endpoints=[w for w in r['report']['commands'] if w['stage']=='endpoint'];self.assertEqual(len(endpoints),1);self.assertEqual(endpoints[0]['targets'],[[2,2047]])
        self.assertEqual(r['report']['outcome'],'reached');self.assertTrue(r['report']['cleanup']['stopped'])


    def test_44_large_offset_warning_is_visible_once_and_never_interrupts_point_motion(self):
        self.open();b=self.browser
        r=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]}),d=p.devices.get(5);globalThis.warningPort=p;globalThis.alertCalls=0;globalThis.alert=()=>alertCalls++;
          d.position=2203;d.b.set(I.bytes16(2203),42);d.b.set(I.bytes16(2203),56);d.b[40]=1;p.update=d=>{d.last=performance.now();d.position=2203;d.b.set(I.bytes16(2203),56);d.b[66]=0;d.b.set([0,0],58);};
          CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(20);document.querySelector('tr[data-id="5"] input[type=checkbox]').click();await pause(20);
          const n=document.querySelector('input[data-position="5"]');n.value=2238;n.dispatchEvent(new Event('change'));document.querySelector('[data-position="5"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));for(let i=0;i<500&&$('warning').hidden;i++)await pause(10);await pause(200);
          return {warning:$('warning').textContent,visible:!$('warning').hidden,active:!!CalibratorApp.ctrl.operation,ready:CalibratorApp.ctrl.ready,noError:$('error').hidden,alerts:alertCalls,goals:p.writes.filter(w=>w.address===42).map(w=>I.u16(w.values,0)),nodes:document.querySelectorAll('#warning').length};
        })()""")
        self.assertEqual(r['warning'],'舵机ID5位置有35偏差！');self.assertTrue(r['visible']);self.assertFalse(r['active']);self.assertTrue(r['ready']);self.assertTrue(r['noError']);self.assertEqual(r['alerts'],0);self.assertEqual(r['goals'],[2238]);self.assertEqual(r['nodes'],1)
        screenshot=b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'offset_warning.png').write_bytes(base64.b64decode(screenshot['data']))
        b.evaluate("document.getElementById('stop').click()")
        end=time.monotonic()+5
        while b.evaluate('!!CalibratorApp.ctrl.operation') and time.monotonic()<end:time.sleep(.03)
        self.assertTrue(b.evaluate('CalibratorApp.ctrl.ready'))

    def test_45_group_finishes_with_large_stable_offsets_and_keeps_full_goals(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),update=p.update.bind(p);
          p.update=d=>{if(d.b[40]){d.last=performance.now();d.position=I.u16(d.b,42)+(d===p.devices.get(2)?35:-11);d.b.set(I.bytes16(d.position),56);d.b[66]=0;d.b.set([0,0],58);}else update(d);};
          await c.connect(p);await c.pose([{id:2,position:2250},{id:3,position:1960}],()=>true);const r={report:c.lastMotionReport,ready:c.ready,warning:c.warningText,goals:[...p.devices].map(([id,d])=>[id,I.u16(d.b,42)]),writes:p.writes};await c.disconnect();return r;
        })()""")
        self.assertTrue(r['ready']);self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(r['warning'],'舵机ID2位置有35偏差！');self.assertEqual(r['goals'],[[2,2250],[3,1960]])
        self.assertFalse(any(w['stage']=='stop_hold' for w in r['report']['commands']));self.assertTrue(all(w['address'] in [40,42,46] for w in r['writes']))

    def test_46_feedback_outside_eeprom_range_is_advisory_but_commands_stay_inside(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:[{id:5,model:521,min:1987,max:2277}]}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=p.devices.get(5);d.position=2290;d.b.set(I.bytes16(2290),56);d.b.set(I.bytes16(2277),42);d.b[40]=1;
          p.update=d=>{d.last=performance.now();d.position=2290;d.b.set(I.bytes16(2290),56);d.b[66]=0;d.b.set([0,0],58);};await c.connect(p);const work=c.preview(5,()=>2260,()=>true);for(let i=0;i<500&&!c.lastMotionReport.atEndpoint;i++)await pause(10);
          const arrived=c.lastMotionReport.atEndpoint,warning=c.warningText;await c.stop();await work;const r={arrived,warning,ready:c.ready,report:c.lastMotionReport,goals:p.writes.filter(w=>w.address===42).map(w=>I.u16(w.values,0))};await c.disconnect();return r;
        })()""")
        self.assertTrue(r['arrived']);self.assertEqual(r['warning'],'');self.assertTrue(r['ready']);self.assertEqual(r['goals'],[2260]);self.assertTrue(r['report']['cleanup']['keptEndpoint'])

    def test_47_position_warning_does_not_downgrade_a_real_hardware_alarm(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=p.devices.get(2);
          // A point now auto-completes on stability. Keep a cycle active so the
          // injected alarm occurs while this controller still owns the axis.
          p.update=d=>{d.last=performance.now();d.position=2047;d.b.set(I.bytes16(2047),56);d.b[66]=0;d.b.set([0,0],58);};await c.connect(p);let error=null;const work=c.preview(2,()=>2250,()=>true,{continuous:true}).catch(e=>{error=e.message;});for(let i=0;i<500&&!c.warningText;i++)await pause(10);const warned=!!c.warningText;d.b[65]=1;await work;
          const r={warned,error,ready:c.ready,outcome:c.lastMotionReport.outcome};await c.disconnect();return r;
        })()""")
        self.assertTrue(r['warned']);self.assertTrue(r['error']);self.assertFalse(r['ready']);self.assertEqual(r['outcome'],'failed')

    def test_48_target_write_is_never_repeated_for_mismatch_or_retried_reads(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,results=[];
          for(const group of [false,true])for(const lost of [false,true]) {
            const p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>[2,3].includes(d.id))}),bus=new I.Bus(p,{timeoutMs:40});await bus.open();const command=p.command.bind(p);let injected=false,error=null;
            p.command=async raw=>{if(!injected&&raw[4]===131&&raw[5]===42){injected=true;if(lost){p.tx.push([...raw]);return;}await command(raw);p.corruptNext=true;return;}return command(raw);};
            try{if(group)await bus.goals(new Map([[2,2100],[3,2000]]),300);else await bus.goal(2,2100,300);}catch(e){error=e.message;}
            results.push({group,lost,error,broken:bus.broken,packets:p.tx.filter(p=>p[4]===131&&p[5]===42).length,retries:bus.history.filter(e=>e.type==='read_retry').length,readback:[...p.devices].map(([id,d])=>[id,I.u16(d.b,42)])});await bus.close();
          }return results;
        })()""")
        for row in r:
            with self.subTest(group=row['group'],lost=row['lost']):
                self.assertEqual(row['packets'],1)
                self.assertEqual(row['broken'],row['lost'])
                if row['lost']:self.assertTrue(row['error'])
                else:self.assertIsNone(row['error']);self.assertEqual(row['retries'],1)
        (self.folder/'write_once_read_confirmation.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))

    def test_49_cancel_during_home_prime_confirmation_never_sends_delayed_neutral(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const I=CalibratorIO,pause=ms=>new Promise(r=>setTimeout(r,ms)),p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2}),d=p.devices.get(2);d.position=2200;d.b.set(I.bytes16(2200),42);d.b.set(I.bytes16(2200),56);
          await c.connect(p);const command=p.command.bind(p);let primed=false,blocked=false,release,error=null;
          p.command=async raw=>{if(raw[4]===131&&raw[5]===42)primed=true;if(primed&&!blocked&&raw[4]===2&&raw[5]===42){blocked=true;await new Promise(r=>release=r);}return command(raw);};
          const work=c.home(()=>true).catch(e=>{error=e.message;});for(let i=0;i<500&&!blocked;i++)await pause(10);if(!release)throw new Error('prime was not confirmed');const stop=c.stop();release();await stop;await work;
          const count=p.writes.length;await pause(200);const result={error,blocked,ready:c.ready,report:c.lastMotionReport,after:p.writes.length-count,goals:p.writes.filter(w=>w.address===42).map(w=>I.u16(w.values,0))};await c.disconnect();return result;
        })()""")
        self.assertIsNone(r['error']);self.assertTrue(r['blocked']);self.assertTrue(r['ready']);self.assertEqual(r['after'],0);self.assertNotIn(2047,r['goals']);self.assertEqual(r['report']['outcome'],'cancelled')
        self.assertEqual([w['stage'] for w in r['report']['commands']],['prime','stop_hold'])

    def test_50_expression_search_preserves_edits_motion_and_mode_state(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),q=$('shape-search'),search=value=>{q.value=value;q.dispatchEvent(new Event('input'));return [...document.querySelectorAll('#shapes button')].map(b=>b.dataset.shape);};
          const original=JSON.stringify(CalibratorApp.project),initialShape=CalibratorApp.shape,zh=search('微笑'),en=search('  eYeBlInKlEfT  ');
          document.querySelector('#shapes button').click();await pause(30);const selected=CalibratorApp.shape,afterSelection=search('no_such_shape'),emptyText=$('shapes').textContent,unchanged=JSON.stringify(CalibratorApp.project)===original,stillSelected=CalibratorApp.shape===selected;
          q.value='';q.dispatchEvent(new Event('search'));const cleared=document.querySelectorAll('#shapes button').length;
          const p=new CalibratorDemo.DemoPort({devices:CALIBRATOR_TEST_DEVICES.filter(d=>d.id===2)});CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(30);
          document.querySelector('tr[data-id="2"] input[type=checkbox]').click();await pause(20);const input=document.querySelector('input[data-position="2"]');input.value=2100;input.dispatchEvent(new Event('change'));
          const edited=JSON.stringify(CalibratorApp.project);document.querySelector('[data-position="2"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));for(let i=0;i<300&&CalibratorApp.ctrl.phase!=='moving';i++)await pause(10);
          const endpointCount=()=>CalibratorApp.ctrl.lastMotionReport.commands.filter(w=>w.stage==='endpoint').length;const before=endpointCount();search('brow');await pause(300);const motionPreserved=CalibratorApp.ctrl.phase==='moving'&&endpointCount()===before&&JSON.stringify(CalibratorApp.project)===edited;$('stop').click();for(let i=0;i<500&&CalibratorApp.ctrl.operation;i++)await pause(10);
          $('mode-library').click();await pause(30);const libraryIgnoresQuery=q.hidden&&document.querySelectorAll('#shapes button').length===5;
          $('mode-calibration').click();await pause(30);const restored=!q.hidden&&q.value==='brow'&&JSON.stringify(CalibratorApp.project)===edited;
          $('new').click();await pause(30);const fresh=q.value===''&&document.querySelectorAll('#shapes button').length===52;
          const result={zh,en,selected,initialShape,afterSelection,emptyText,unchanged,stillSelected,cleared,motionPreserved,libraryIgnoresQuery,restored,fresh,error:$('error').hidden?null:$('error').textContent};await CalibratorApp.ctrl.disconnect();return result;
        })()""")
        self.assertEqual(r['zh'],['MouthSmileLeft','MouthSmileRight']);self.assertEqual(r['en'],['EyeBlinkLeft']);self.assertEqual(r['selected'],'EyeBlinkLeft');self.assertEqual(r['afterSelection'],[]);self.assertIn('未找到匹配表情',r['emptyText']);self.assertEqual(r['cleared'],52)
        for key in ['unchanged','stillSelected','motionPreserved','libraryIgnoresQuery','restored','fresh']:self.assertTrue(r[key],key)
        self.assertIsNone(r['error']);(self.folder/'expression_search.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))
        self.browser.evaluate("document.getElementById('shape-search').value='微笑';document.getElementById('shape-search').dispatchEvent(new Event('input'))")
        shot=self.browser.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False));(self.folder/'expression_search.png').write_bytes(base64.b64decode(shot['data']))

    def test_51_both_editors_use_actual_ids_for_33_35_and_sparse_device_sets(self):
        variants=[list(range(2,35)),list(range(2,37)),[0,9,24,36,137,253]]
        evidence=[]
        for ids in variants:
            self.open();r=self.browser.evaluate("""(async()=>{
              const ids=IDS,$=id=>document.getElementById(id),C=CalibratorCore,pause=ms=>new Promise(r=>setTimeout(r,ms)),p=new CalibratorDemo.DemoPort({devices:ids.map((id,i)=>({id,model:i%2?521:10760,min:1900,max:2500}))});
              CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(p);$('new').click();await pause(30);const rows=[...$('axes').children].map(r=>Number(r.dataset.id)),labels=[...$('axes').children].map(r=>r.children[1].innerText);
              for(const [id,position]of [[ids[0],2111],[ids.at(-1),2190]]){document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(20);const input=document.querySelector(`input[data-position="${id}"]`);input.value=position;input.dispatchEvent(new Event('change'));}
              $('save-shape').click();await pause(20);const basic=structuredClone(CalibratorApp.project);for(const s of basic.calibration.blendShapes)C.saveShape(basic,s.shape,CalibratorApp.ctrl.states);const exported=C.runtime(basic,CalibratorApp.ctrl.states);
              $('mode-library').click();await pause(30);$('name').value='通用表情库';$('name').dispatchEvent(new Event('change'));const libraryRows=[...$('axes').children].map(r=>Number(r.dataset.id));
              for(const [id,position]of [[ids[0],2111],[ids.at(-1),2190]]){document.querySelector(`tr[data-id="${id}"] input[type=checkbox]`).click();await pause(20);const input=document.querySelector(`input[data-position="${id}"]`);input.value=position;input.dispatchEvent(new Event('change'));}
              for(const e of CalibratorApp.project.expressions)C.describe(CalibratorApp.project,e.id,e.name+'，用于多设备测试');$('save-shape').click();await pause(20);const library=C.libraryFile(CalibratorApp.project),result={rows,labels,libraryRows,positions:exported.blendShapes[0].positions,libraryPositions:library.expressions[0].positions,outputKeys:Object.keys(exported).sort(),writes:p.writes.length,rolesBundled:!!CALIBRATOR_DATA.roles,error:$('error').hidden?null:$('error').textContent};await CalibratorApp.ctrl.disconnect();return result;
            })()""".replace('IDS',json.dumps(ids)))
            with self.subTest(ids=ids):
                self.assertEqual(r['rows'],ids);self.assertEqual(r['libraryRows'],ids);self.assertEqual(r['labels'],[f'ID {sid}' for sid in ids]);self.assertEqual(r['writes'],0);self.assertFalse(r['rolesBundled']);self.assertIsNone(r['error'])
                expected=[dict(id=ids[0],position=2111),dict(id=ids[-1],position=2190)]
                self.assertEqual(r['positions'],expected);self.assertEqual(r['libraryPositions'],expected);self.assertEqual(r['outputKeys'],['blendShapes','shapeSize','version'])
            evidence.append(r)
        (self.folder/'actual_id_editors.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))

    def test_52_home_uses_all_actual_ids_with_no_legacy_exclusions(self):
        evidence=[]
        for count in [33,35]:
            self.open();r=self.browser.evaluate("""(async()=>{
              const I=CalibratorIO,ids=Array.from({length:COUNT},(_,i)=>i+2),p=new CalibratorDemo.DemoPort({devices:ids.map(id=>({id,model:521,min:1900,max:2500}))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
              for(const d of p.devices.values()){d.position=2055;d.b.set(I.bytes16(2055),42);d.b.set(I.bytes16(2055),56);d.b[40]=1;}
              await c.connect(p);const initial=[...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]);await c.home(()=>true);const result={ready:c.ready,report:c.lastMotionReport,packets:p.tx.filter(raw=>raw[4]===131&&raw[5]===42),unchanged:JSON.stringify(initial)===JSON.stringify([...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]))};await c.disconnect();return result;
            })()""".replace('COUNT',str(count)))
            with self.subTest(count=count):
                self.assertTrue(r['ready']);self.assertTrue(r['unchanged']);self.assertEqual(r['report']['ids'],list(range(2,count+2)));self.assertEqual(r['report']['outcome'],'reached');self.assertEqual(len(r['packets']),1)
                raw=r['packets'][0];self.assertEqual([raw[k] for k in range(7,len(raw)-1,7)],list(range(2,count+2)))
                for k in range(7,len(raw)-1,7):self.assertEqual((raw[k+1]|raw[k+2]<<8,raw[k+5]|raw[k+6]<<8),(2047,300))
            evidence.append(r)
        (self.folder/'all_ids_home.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))

    def test_53_manual_motion_does_not_infer_other_axis_ids(self):
        self.open();r=self.browser.evaluate("""(async()=>{
          const pause=ms=>new Promise(r=>setTimeout(r,ms)),I=CalibratorIO,p=new CalibratorDemo.DemoPort({devices:[{id:33,model:521,min:1900,max:2500},{id:71,model:10760,min:1900,max:2500}]}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});await c.connect(p);
          let error=null;const work=c.preview(33,()=>2077,()=>true).catch(e=>error=e.message);for(let i=0;i<500&&!c.lastMotionReport.atEndpoint&&!error;i++)await pause(10);const arrived=c.lastMotionReport.atEndpoint;await c.stop();await work;
          const pointIds=[...new Set(p.writes.map(w=>w.id))];p.tx=[];p.writes=[];await c.pose([{id:71,position:2150}],()=>true);const poseIds=[...new Set(p.writes.map(w=>w.id))],result={error,arrived,pointIds,poseIds,ready:c.ready,report:c.lastMotionReport};await c.disconnect();return result;
        })()""")
        self.assertIsNone(r['error']);self.assertTrue(r['arrived']);self.assertEqual(r['pointIds'],[33]);self.assertEqual(r['poseIds'],[71]);self.assertTrue(r['ready']);self.assertEqual(r['report']['outcome'],'reached')

    def test_54_imported_bindings_never_create_hardware_or_rename_a_servo(self):
        evidence=[]
        for library in [False,True]:
            self.open();b=self.browser
            source=b.evaluate("""(()=>{const C=CalibratorCore,p=LIBRARY?C.blankLibrary():C.blank(),s=C.entries(p)[0];C.setEntry(p,C.key(s),31,true,2120);C.setEntry(p,C.key(s),99,true,2220);if(LIBRARY){C.describe(p,s.id,'历史表情，用于缺失ID的导入校验');p.name='旧表情库';p.savedExpressions=[s.id];p.limits=[{id:31,min:1900,max:2500},{id:99,min:1900,max:2500}];return p;}return p.calibration;})()""".replace('LIBRARY',str(library).lower()))
            path=self.folder/('old_library_missing_id.json' if library else 'old_calibration_missing_id.json');path.write_text(json.dumps(source,ensure_ascii=False,indent=2))
            b.evaluate("""(async()=>{CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort({devices:[{id:4,model:521,min:1900,max:2500},{id:31,model:10760,min:1900,max:2500}]}));document.getElementById('new').click();await new Promise(r=>setTimeout(r,30));})()""")
            doc=b.call('DOM.getDocument')['root']['nodeId'];field=b.call('DOM.querySelector',dict(nodeId=doc,selector='#import'))['nodeId'];b.call('DOM.setFileInputFiles',dict(nodeId=field,files=[str(path)]));time.sleep(.15)
            r=b.evaluate("""(async()=>{
              const $=id=>document.getElementById(id),C=CalibratorCore,pause=ms=>new Promise(r=>setTimeout(r,ms)),p=CalibratorApp.project,s=C.shape(p,CalibratorApp.shape),before=structuredClone(s.positions),rows=[...$('axes').children].map(r=>Number(r.dataset.id)),unavailable=[...document.querySelectorAll('[data-unavailable]')].map(i=>Number(i.dataset.unavailable)),labels=[...$('axes').children].map(r=>r.children[1].innerText);let error=null;
              try{await CalibratorApp.ctrl.pose(s.positions,()=>true);}catch(e){error=e.message;}const writes=CalibratorApp.ctrl.bus.port.writes.length,preserved=JSON.stringify(s.positions)===JSON.stringify(before);
              document.querySelector('[data-unavailable="99"]').click();await pause(40);$('save-shape').click();await pause(40);const result={rows,unavailable,labels,error,writes,preserved,positions:structuredClone(s.positions),remaining:document.querySelectorAll('[data-unavailable]').length,ready:CalibratorApp.ctrl.ready,uiError:$('error').hidden?null:$('error').textContent};await CalibratorApp.ctrl.disconnect();return result;
            })()""")
            with self.subTest(library=library):
                self.assertEqual(r['rows'],[31]);self.assertEqual(r['unavailable'],[99]);self.assertEqual(r['labels'],[f'ID {i}' for i in r['rows']]);self.assertIn('ID99',r['error']);self.assertEqual(r['writes'],0);self.assertTrue(r['preserved']);self.assertTrue(r['ready']);self.assertIsNone(r['uiError']);self.assertEqual(r['remaining'],0);self.assertEqual(r['positions'],[dict(id=31,position=2120)])
            self.assertEqual(json.loads(path.read_text()),source);evidence.append(r)
        (self.folder/'historical_bindings_live_inventory.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))

    def test_55_observed_11272_state_and_mixed_model_home_point_and_pose(self):
        self.open();state=json.loads((ROOT/'web/calibrator/testing/ID31_11272状态.json').read_text())['state']
        r=self.browser.evaluate("""(async()=>{
          const observed=STATE,I=CalibratorIO,pause=ms=>new Promise(r=>setTimeout(r,ms)),ids=Array.from({length:33},(_,i)=>i+2),p=new CalibratorDemo.DemoPort({devices:ids.map(id=>({id,model:id<31?521:11272,min:id===31?observed.min:1900,max:id===31?observed.max:2500}))}),c=new CalibratorMotion.Controller(()=>{},{probeTimeoutMs:2});
          c.health(observed);c.health({...observed,id:77,deviceId:77});
          for(const [id,d]of p.devices)if(id>=31){d.b[13]=observed.maxTemperature;d.b[14]=observed.maxVoltage;d.b[15]=observed.minVoltage;d.b[62]=observed.voltage;}
          const d=p.devices.get(31);d.position=observed.position;d.b.set(I.bytes16(observed.position),56);d.b.set(I.bytes16(observed.goal),42);d.b.set(I.bytes16(observed.speed),46);d.b[63]=observed.temperature;d.b.set([observed.pid.p,observed.pid.d,observed.pid.i],21);d.b[26]=observed.deadband.positive;d.b[27]=observed.deadband.negative;
          await c.connect(p);const connected=[...c.states].map(([id,s])=>({id,model:s.model,error:s.error})),before=[...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]]);console.debug('mixed model home');await c.home(()=>true);const home=structuredClone(c.lastMotionReport);
          console.debug('11272 point');let error=null;const work=c.preview(31,()=>2000,()=>true).catch(e=>error=e.message);await work;const pointArrived=c.lastMotionReport.atEndpoint,point=structuredClone(c.lastMotionReport);
          console.debug('mixed model pose');await c.pose([{id:2,position:2110},{id:31,position:2010}],()=>true);const result={connected,home,pointArrived,point,error,pose:c.lastMotionReport,ready:c.ready,originalSpeedRestored:I.u16(d.b,46),unchanged:JSON.stringify(before)===JSON.stringify([...p.devices].map(([id,d])=>[id,[...d.b.slice(0,40),d.b[41]]])),addresses:[...new Set(p.writes.map(w=>w.address))]};await c.disconnect();return result;
        })()""".replace('STATE',json.dumps(state)))
        self.assertTrue(r['ready']);self.assertIsNone(r['error']);self.assertTrue(r['unchanged']);self.assertTrue(all(not s.get('error') for s in r['connected']));self.assertEqual({s['model'] for s in r['connected']},{521,11272})
        self.assertEqual(r['home']['outcome'],'reached');self.assertEqual(r['home']['ids'],list(range(2,35)));self.assertEqual(r['home']['initial'][29]['model'],11272);self.assertEqual([w['stage'] for w in r['home']['commands']],['prime','endpoint'])
        self.assertTrue(r['pointArrived']);self.assertEqual(r['point']['outcome'],'reached');self.assertEqual(r['pose']['outcome'],'reached');self.assertEqual(r['originalSpeedRestored'],state['speed']);self.assertTrue(set(r['addresses'])<=set([40,42,46]))
        (self.folder/'mixed_model_11272.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))

    def test_56_11272_support_preserves_model_id_mode_range_and_alarm_guards(self):
        self.open();state=json.loads((ROOT/'web/calibrator/testing/ID31_11272状态.json').read_text())['state']
        r=self.browser.evaluate("""(()=>{
          const base=STATE,c=new CalibratorMotion.Controller(),results=[];
          for(const [kind,patch]of [['unknown',{model:11273}],['mode',{mode:1}],['id',{deviceId:30}],['range',{min:2100,max:2000}],['alarm',{status:1}],['hot',{temperature:81}],['voltage',{voltage:80}],['encoder',{position:5000}]]){let error=null;try{c.health({...base,...patch});}catch(e){error=e.message;}results.push({kind,error});}return {results,bus:c.bus,ready:c.ready};
        })()""".replace('STATE',json.dumps(state)))
        self.assertTrue(all(item['error'] for item in r['results']));self.assertEqual(len(r['results']),8);self.assertIsNone(r['bus']);self.assertFalse(r['ready'])

    def test_57_current_eeprom_limits_override_an_imported_draft_for_the_same_id(self):
        self.open();b=self.browser
        source=b.evaluate("""(()=>{const C=CalibratorCore,p=C.blank('旧标定');C.setEntry(p,C.names()[0],31,true,2200);p.limits=[{id:31,min:1500,max:2600}];p.savedShapes=[C.names()[0]];return p;})()""")
        path=self.folder/'draft_with_other_head_limits.json';path.write_text(json.dumps(source,ensure_ascii=False,indent=2))
        b.evaluate("""(async()=>{CalibratorApp.ctrl.options.probeTimeoutMs=2;await CalibratorApp.ctrl.connect(new CalibratorDemo.DemoPort({devices:[{id:31,model:11272,min:1850,max:2050}]}));document.getElementById('new').click();await new Promise(r=>setTimeout(r,30));})()""")
        doc=b.call('DOM.getDocument')['root']['nodeId'];field=b.call('DOM.querySelector',dict(nodeId=doc,selector='#import'))['nodeId'];b.call('DOM.setFileInputFiles',dict(nodeId=field,files=[str(path)]));time.sleep(.15)
        r=b.evaluate("""(async()=>{
          const $=id=>document.getElementById(id),pause=ms=>new Promise(r=>setTimeout(r,ms)),n=document.querySelector('[data-position="31"]'),slider=document.querySelector('[data-slider="31"]'),row=n.closest('tr'),before={bounds:row.querySelector('.bounds').textContent,min:Number(n.min),max:Number(n.max),sliderMin:Number(slider.min),sliderMax:Number(slider.max),value:Number(n.value),invalid:n.classList.contains('invalid'),motionDisabled:row.querySelector('[data-trial]').disabled};
          $('save-shape').click();await pause(30);const rejected=$('error').textContent.includes('1850—2050');n.value=2040;n.dispatchEvent(new Event('change'));$('save-shape').click();await pause(30);const p=CalibratorApp.ctrl.bus.port,I=CalibratorIO,d=p.devices.get(31),result={before,rejected,cachedLimits:CalibratorApp.project.limits,actualLimits:[I.u16(d.b,9),I.u16(d.b,11)],positions:CalibratorCore.shape(CalibratorApp.project,CalibratorApp.shape).positions,writes:p.writes.length,error:$('error').hidden?null:$('error').textContent};await CalibratorApp.ctrl.disconnect();return result;
        })()""")
        self.assertEqual(r['before'],dict(bounds='1850 — 2050',min=1850,max=2050,sliderMin=1850,sliderMax=2050,value=2200,invalid=True,motionDisabled=True));self.assertTrue(r['rejected']);self.assertEqual(r['cachedLimits'],[dict(id=31,min=1850,max=2050)]);self.assertEqual(r['actualLimits'],[1850,2050]);self.assertEqual(r['positions'],[dict(id=31,position=2040)]);self.assertEqual(r['writes'],0);self.assertIsNone(r['error']);self.assertEqual(json.loads(path.read_text()),source)
        (self.folder/'actual_limits_over_import.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))


if __name__=='__main__':unittest.main()
