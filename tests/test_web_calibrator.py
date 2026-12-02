"""Headless browser and unchanged Python compiler verification; no real devices."""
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
import tempfile
import threading
import unittest
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser
from vivis.hardware.feetech.protocol import goal_packet
from vivis.motion.mapping import CompiledFaceMapping
from vivis.runtime.robot import Robot


@unittest.skipUnless((shutil.which('chromium') or shutil.which('google-chrome')) and importlib.util.find_spec('websocket'), 'Chromium and websocket-client required for browser tests')
class WebCalibratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = ROOT / 'outputs/calibration_tests/browser'
        cls.folder.mkdir(parents=True, exist_ok=True)
        cls.package = cls.folder / 'client'
        cls.archive = build(cls.package)
        cls.browser = Browser(cls.folder)
        cls.browser.open((cls.package / '标定工具.html').as_uri())

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()

    def test_01_core_protocol_motion_in_real_browser(self):
        results = self.browser.evaluate((ROOT / 'web/calibrator/tests.js').read_text())
        (self.folder / 'javascript_results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))
        for result in results:
            with self.subTest(case=result['name']):
                self.assertTrue(result['ok'], result.get('error'))
        self.assertGreaterEqual(len(results), 24)

    def test_02_packet_parity_with_authoritative_python(self):
        samples = self.browser.evaluate("""(() => {const a=[]; for(let id=2;id<=36;id++) for(const pos of [0,2047,4095]) for(const speed of [1,30,60]) a.push({id,pos,speed,raw:[...CalibratorIO.packet(254,131,[42,6,id,...CalibratorIO.bytes16(pos),0,0,...CalibratorIO.bytes16(speed)])]}); return a;})()""")
        for row in samples:
            self.assertEqual(row['raw'], list(goal_packet({row['id']: row['pos']}, {row['id']: row['speed']})))

    def test_03_export_compiles_identically_for_309_frames(self):
        exported = self.browser.evaluate('CalibratorCore.runtime(CalibratorCore.fromRuntime(CALIBRATOR_DATA.runtime))')
        baseline = json.loads((ROOT / 'web/calibrator/examples/墨甲2号原始标定.json').read_text())
        self.assertEqual(exported, baseline)
        with (ROOT / 'configs/schemas/blendshape_channels_61.csv').open() as stream:
            order = next(csv.reader(stream))[2:]
        robot = Robot(ROOT / 'configs/robots/mojia/robot.json')
        profile = robot.motion_profile()
        # Full-source numerical bench uses explicit sample-2 read-only ranges.
        # Old-head axes 9/24 deliberately lack commissioned safe ranges, so do
        # not silently invent deployment values or change the robot profile.
        snapshot = json.loads((ROOT / 'web/calibrator/examples/模拟设备范围.json').read_text())['axes']
        profile['motors'] = [dict(id=a['id'], neutral=2047, safe_min=a['min'], safe_max=a['max']) for a in snapshot]
        profile['excluded_actuator_ids'] = []
        shapes = lambda d: {s['shape']: {p['id']: p['position'] for p in s['positions']} for s in d['blendShapes']}
        original = CompiledFaceMapping(order, shapes(baseline), profile, eye_input='blendshapes')
        actual = CompiledFaceMapping(order, shapes(exported), profile, eye_input='blendshapes')
        values = np.zeros((309, len(order)))
        values[1:53, :52] = np.eye(52)
        values[53:, :52] = np.random.default_rng(20261202).random((256, 52))
        self.assertEqual(original.active, actual.active)
        np.testing.assert_array_equal(original.map(values), actual.map(values))
        latest = self.browser.evaluate('CalibratorCore.runtime(CalibratorCore.fromRuntime(CALIBRATOR_DATA.updatedRuntime))')
        latest_baseline = json.loads((ROOT / 'web/calibrator/examples/标准头小翌12.2.json').read_text())
        self.assertEqual(latest, latest_baseline)
        latest_original = CompiledFaceMapping(order, shapes(latest_baseline), profile, eye_input='blendshapes')
        latest_actual = CompiledFaceMapping(order, shapes(latest), profile, eye_input='blendshapes')
        np.testing.assert_array_equal(latest_original.map(values), latest_actual.map(values))
        formal = self.browser.evaluate('CalibratorCore.runtime(CalibratorCore.fromRuntime(CALIBRATOR_DATA.formalRuntime))')
        formal_baseline = json.loads((ROOT / 'web/calibrator/examples/标准头小翌12.2_过滤±5.json').read_text())
        self.assertEqual(formal, formal_baseline)
        formal_original = CompiledFaceMapping(order, shapes(formal_baseline), profile, eye_input='blendshapes')
        formal_actual = CompiledFaceMapping(order, shapes(formal), profile, eye_input='blendshapes')
        np.testing.assert_array_equal(formal_original.map(values), formal_actual.map(values))
        (self.folder / 'mapping_equivalence.json').write_text(json.dumps(dict(
            frames_per_file=309, seed=20261202, eye_input='blendshapes',
            nominal_ranges='prior Mojia2 read-only sample; not old-head deployment commissioning',
            results=[dict(source='11.18', raw_max_difference=0, clamped_max_difference=0),
                     dict(source='12.2 original', raw_max_difference=0, clamped_max_difference=0),
                     dict(source='12.2 supplied formal 132', raw_max_difference=0, clamped_max_difference=0)]), indent=2))
        (self.folder / 'exported_runtime.json').write_text(json.dumps(exported, ensure_ascii=False, indent=2))

    def test_04_zip_is_self_contained_and_integrity_manifest_matches(self):
        with zipfile.ZipFile(self.archive) as package:
            names = package.namelist()
            self.assertTrue(all('..' not in Path(n).parts and not n.startswith('/') for n in names))
            manifest = json.loads(package.read('client/manifest.json'))
            for row in manifest['files']:
                raw = package.read('client/' + row['path'])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), row['sha256'])
            html = package.read('client/标定工具.html').decode()
            self.assertNotIn('/home/james/', html)
            self.assertNotIn('<script src=', html)
            self.assertNotIn('fetch(', html)
            self.assertNotIn('XMLHttpRequest', html)
            self.assertIn('connect-src \'none\'', html)

    def test_05_ui_edit_export_reopen_and_demo(self):
        b = self.browser
        result = b.evaluate("""(async () => {
          const $=id=>document.getElementById(id), pause=ms=>new Promise(r=>setTimeout(r,ms));
          $('sample').click(); await pause(40);
          const tr=document.querySelector('tr[data-id="35"]'), check=tr.querySelector('input[type=checkbox]');
          check.click(); await pause(40); const input=document.querySelector('input[data-position="35"]'); input.value=2047; input.dispatchEvent(new Event('change'));
          const saved=JSON.stringify(CalibratorApp.project), copy=CalibratorCore.importData(saved,'test');
          const neutral=CalibratorCore.entry(copy,CalibratorApp.shape,35);
          const downloads=[]; URL.createObjectURL=blob=>{downloads.push(blob);return 'blob:mock'}; HTMLAnchorElement.prototype.click=function(){};
          $('draft').checked=true; $('export').click(); await pause(20); const exported=JSON.parse(await downloads[0].text());
          $('sample').click(); await pause(40); $('demo').click();
          for(let i=0;i<150&&(!CalibratorApp.ctrl.scanComplete);i++) await pause(20);
          const noWrite=CalibratorApp.ctrl.bus.port.writes.length;
          $('hardware-confirmed').click(); $('arm').click();
          for(let i=0;i<100&&(!CalibratorApp.ctrl.owner||CalibratorApp.ctrl.busy);i++) await pause(20);
          $('plus1').click(); await pause(200); const sent=CalibratorApp.ctrl.lastSent.get(2);
          $('end').click(); await pause(350);
          return {shapes:document.querySelectorAll('#shapes button').length,axes:document.querySelectorAll('#axes tr').length,neutral,exported:exported.blendShapes[0].positions.find(p=>p.id===35),noWrite,sent,error:$('error').hidden?null:$('error').textContent,secure:isSecureContext,serial:!!navigator.serial};
        })()""")
        self.assertEqual(result['shapes'], 52)
        self.assertEqual(result['axes'], 35)
        self.assertEqual(result['neutral'], dict(id=35, position=2047))
        self.assertEqual(result['exported'], result['neutral'])
        self.assertEqual(result['noWrite'], 0)
        self.assertEqual(result['sent'], 2048)
        self.assertIsNone(result['error'])
        self.assertTrue(result['secure'])
        self.assertTrue(result['serial'])
        (self.folder / 'ui_results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        image = b.call('Page.captureScreenshot', dict(format='png', captureBeyondViewport=False))
        (self.folder / 'client.png').write_bytes(base64.b64decode(image['data']))
        errors = [e for e in b.events if e.get('method') == 'Runtime.exceptionThrown']
        self.assertEqual(errors, [])

    def test_06_loopback_static_source_also_supports_offline_client(self):
        handler = partial(SimpleHTTPRequestHandler, directory=str(self.package))
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            from urllib.parse import quote
            self.browser.open(f'http://127.0.0.1:{server.server_port}/' + quote('标定工具.html'))
            self.assertEqual(self.browser.evaluate('({secure:isSecureContext, serial:!!navigator.serial, shapes:CalibratorApp.project.shapes.length})'), dict(secure=True, serial=True, shapes=52))
        finally:
            server.shutdown(); server.server_close(); worker.join(timeout=3)

    def test_07_import_inputs_through_real_file_controls(self):
        self.browser.open((self.package / '标定工具.html').as_uri())
        samples = ROOT / 'web/calibrator/examples'
        bom_file = self.folder / 'UTF8_BOM.json'
        bom_file.write_bytes(b'\xef\xbb\xbf' + (samples / '标准头小翌12.2.json').read_bytes())
        for file, expected_sources, expected_entries in [(samples / '标准头小翌11.18.afs', 1, 153), (samples / '墨甲2号原始标定.json', 2, 153), (samples / '标准头小翌12.2.json', 3, 136), (bom_file, 4, 136)]:
            doc = self.browser.call('DOM.getDocument')['root']['nodeId']
            selector = self.browser.call('DOM.querySelector', dict(nodeId=doc, selector='#import'))['nodeId']
            self.browser.call('DOM.setFileInputFiles', dict(nodeId=selector, files=[str(file)]))
            import time
            time.sleep(.2)
            value = self.browser.evaluate('({sources:CalibratorApp.project.sources.length, entries:CalibratorApp.report().participatingEntries, error:document.getElementById("error").hidden?null:document.getElementById("error").textContent})')
            self.assertIsNone(value['error'])
            self.assertEqual(value['entries'], expected_entries)
            self.assertEqual(value['sources'], expected_sources)
            self.assertEqual(self.browser.evaluate('CalibratorApp.project.sources.at(-1).sha256'), hashlib.sha256(file.read_bytes()).hexdigest())

    def test_08_latest_sample_button_uses_own_metadata(self):
        result = self.browser.evaluate("""(async () => {document.getElementById('latest-sample').click(); await new Promise(r=>setTimeout(r,30)); return {entries:CalibratorApp.report().participatingEntries,fileConflicts:CalibratorApp.report().fileConflicts,source:CalibratorApp.project.sources[0].name,hasLegacyRanges:CalibratorApp.project.axes.some(a=>a.fileMin!==null),captureDisabled:document.getElementById('capture').disabled,states:CalibratorApp.ctrl.states.size,sent:document.getElementById('sent').textContent};})()""")
        self.assertEqual(result, dict(entries=136, fileConflicts=0, source='标准头小翌12.2.json', hasLegacyRanges=False, captureDisabled=True, states=0, sent='—'))

    def test_09_formal_sample_and_raw_sample_remain_distinct(self):
        self.browser.open((self.package / '标定工具.html').as_uri())
        self.assertEqual(self.browser.evaluate('CalibratorApp.report().participatingEntries'), 132)
        self.assertEqual(self.browser.evaluate('CalibratorCore.runtime(CalibratorApp.project)'), json.loads((ROOT / 'web/calibrator/examples/标准头小翌12.2_过滤±5.json').read_text()))
        self.browser.evaluate('document.getElementById("latest-sample").click()')
        import time
        time.sleep(.05)
        self.assertEqual(self.browser.evaluate('CalibratorApp.report().participatingEntries'), 136)
        self.browser.evaluate('document.getElementById("formal-sample").click()')
        time.sleep(.05)
        self.assertEqual(self.browser.evaluate('CalibratorApp.report().participatingEntries'), 132)


if __name__ == '__main__':
    unittest.main()
