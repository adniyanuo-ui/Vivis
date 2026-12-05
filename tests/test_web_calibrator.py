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
        cls.folder=ROOT/'outputs/calibration_tests/endpoint_0_2_1';cls.folder.mkdir(parents=True,exist_ok=True)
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
        self.assertGreaterEqual(len(results),33)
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
        records=self.browser.evaluate("(()=>{const rows=[];for(const id of [0,2,31,45,253])for(const position of [0,2047,4095])for(const speed of [1,30,60])rows.push({id,position,speed,raw:[...CalibratorIO.packet(254,131,[42,6,id,...CalibratorIO.bytes16(position),0,0,...CalibratorIO.bytes16(speed)])]});return rows})()")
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

    def test_09_real_pointer_preview_is_explicit_and_stops_on_release(self):
        self.open();b=self.browser
        b.evaluate('CalibratorApp.ctrl.options.probeTimeoutMs=2;globalThis.testPort=new CalibratorDemo.DemoPort();navigator.serial.requestPort=async()=>testPort')
        def click(selector,hold=0):
            point=b.evaluate(f'(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}};}})()')
            b.call('Input.dispatchMouseEvent',dict(type='mousePressed',button='left',clickCount=1,**point))
            if hold:time.sleep(hold)
            b.call('Input.dispatchMouseEvent',dict(type='mouseReleased',button='left',clickCount=1,**point))
        click('#connect')
        end=time.monotonic()+10
        while not b.evaluate('CalibratorApp.ctrl.ready&&!CalibratorApp.ctrl.busy') and time.monotonic()<end:time.sleep(.05)
        self.assertTrue(b.evaluate('CalibratorApp.ctrl.ready'));self.assertEqual(b.evaluate('testPort.writes.length'),0)
        b.evaluate("document.querySelector('tr[data-id=\"2\"] input[type=checkbox]').click()")
        time.sleep(.03)
        b.evaluate("const endpoint=document.querySelector('input[data-position=\"2\"]');endpoint.value=2200;endpoint.dispatchEvent(new Event('change'))")
        self.assertEqual(b.evaluate('testPort.writes.length'),0)
        click('[data-trial="2"]',hold=.7)
        end=time.monotonic()+5
        while b.evaluate('!!CalibratorApp.ctrl.operation') and time.monotonic()<end:time.sleep(.03)
        result=b.evaluate('({position:CalibratorIO.u16(testPort.devices.get(2).b,56),speed:CalibratorIO.u16(testPort.devices.get(2).b,46),writes:testPort.writes.length,eeprom:testPort.writes.some(w=>w.address<40),other:testPort.writes.some(w=>w.id!==2)})')
        self.assertGreater(result['position'],2047);self.assertLess(result['position'],2200);self.assertEqual(result['speed'],600)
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


if __name__=='__main__':unittest.main()
