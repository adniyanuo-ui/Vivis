"""Camera lifecycle with canvas video, offline model and virtual serial only."""
import json
from pathlib import Path
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser


class CameraLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = ROOT / 'outputs/calibration_tests/camera_0_3_3'
        cls.folder.mkdir(parents=True, exist_ok=True)
        cls.package = cls.folder / 'client'
        build(cls.package)
        cls.b = Browser(cls.folder)
        cls.downloads = cls.folder / 'downloads'
        cls.downloads.mkdir(exist_ok=True)
        cls.b.call('Page.setDownloadBehavior', dict(behavior='allow', downloadPath=str(cls.downloads)))

    @classmethod
    def tearDownClass(cls):
        cls.b.close()

    def setUp(self):
        self.b.open((self.package / '标定工具.html').as_uri())
        self.b.evaluate("""(()=>{
          globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));
          globalThis.waitFor=async test=>{for(let i=0;i<1000;i++){if(test())return;await pause(20)}throw Error('test wait expired')};
          globalThis.$=id=>document.getElementById(id);
          if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real serial forbidden')};
          globalThis.videoCanvas=document.createElement('canvas');videoCanvas.width=640;videoCanvas.height=480;
          const paint=()=>{const c=videoCanvas.getContext('2d');c.fillStyle='#aaa';c.fillRect(0,0,640,480)};
          paint();setInterval(paint,33);
          globalThis.testStreams=[];globalThis.permissionWait=null;globalThis.enumerationWait=null;
          navigator.mediaDevices.getUserMedia=async()=>{
            if(permissionWait)await permissionWait;
            const stream=videoCanvas.captureStream(20);stream.getVideoTracks()[0].getSettings=()=>({deviceId:'left'});
            testStreams.push(stream);return stream;
          };
          navigator.mediaDevices.enumerateDevices=async()=>{if(enumerationWait)await enumerationWait;return [{kind:'videoinput',deviceId:'left',label:'Left camera'}]};
          $('mode-verification').click();
          globalThis.installWorker=()=>{globalThis.fakeWorkers=[];globalThis.Worker=class extends EventTarget{
            constructor(){super();this.dead=false;fakeWorkers.push(this)}
            terminate(){this.dead=true}
            postMessage(data){
              if(data.init){setTimeout(()=>{if(!this.dead)this.onmessage?.({data:{ready:true}})},60);return;}
              data.frame.close();
              const names=CalibratorCore.names(),categories=[{categoryName:'_neutral',score:0},...names.filter(n=>n!=='TongueOut').map(n=>({categoryName:n[0].toLowerCase()+n.slice(1),score:n==='EyeBlinkLeft'?.5:0}))];
              setTimeout(()=>{if(!this.dead)this.onmessage?.({data:{stamp:data.stamp,landmarks:Array.from({length:478},()=>({x:.5,y:.5})),categories}})},5);
            }
          }};
        })()""")

    def open_camera(self, real_model=False):
        if not real_model:
            self.b.evaluate('installWorker()')
        self.b.evaluate("(async()=>{$('camera-open').click();await waitFor(()=>CalibratorVerification.camera?.ready);return true})()")

    def start_follow(self):
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1000,max:3000}];" +
                        (ROOT / 'web/calibrator/testing/demo.js').read_text())
        self.b.evaluate("""(async()=>{
          const ctrl=CalibratorApp.ctrl;ctrl.options.probeTimeoutMs=1;
          globalThis.port=new CalibratorDemo.DemoPort();await ctrl.connect(port);
          const cal=CalibratorCore.blank().calibration,s=cal.blendShapes.find(s=>s.shape==='EyeBlinkLeft');
          s.positions=[{id:2,position:2200}];s.posSize=1;
          const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(cal)],'camera.json'));
          $('verify-calibration').files=dt.files;$('verify-calibration').dispatchEvent(new Event('change'));
          await waitFor(()=>!$('follow-start').disabled);$('follow-start').click();
          await waitFor(()=>ctrl.phase==='moving');await pause(200);
        })()""")

    def test_01_real_offline_model_preview_survives_visible_blur(self):
        self.open_camera(real_model=True)
        r = self.b.evaluate("""(async()=>{
          const state=CalibratorVerification.camera;await pause(4000);
          window.dispatchEvent(new Event('blur'));await pause(2000);
          return {same:state===CalibratorVerification.camera,ready:state.ready,live:state.stream.active,
            video:!!$('camera-video').srcObject,info:$('camera-info').textContent,events:CalibratorVerification.cameraEvents};
        })()""")
        self.assertTrue(r['same'], r)
        self.assertTrue(r['ready'], r)
        self.assertTrue(r['live'], r)
        self.assertTrue(r['video'], r)
        self.assertEqual(r['info'], '未检测到人脸')
        self.assertEqual(r['events'][-1]['type'], 'blur')
        graphics = self.b.evaluate('CalibratorVerification.camera.graphics')
        self.assertIn('WebGL 2', graphics['version'])

    def test_02_permission_and_model_loading_blur_keeps_preview(self):
        self.b.evaluate('installWorker();permissionWait=new Promise(r=>globalThis.grant=r);true')
        r = self.b.evaluate("""(async()=>{
          $('camera-open').click();window.dispatchEvent(new Event('blur'));grant();
          await waitFor(()=>CalibratorVerification.camera?.worker);window.dispatchEvent(new Event('blur'));
          await waitFor(()=>CalibratorVerification.camera?.ready);await pause(200);
          return {live:CalibratorVerification.camera.stream.active,workers:fakeWorkers.length,info:$('camera-info').textContent};
        })()""")
        self.assertTrue(r['live'], r)
        self.assertEqual(r['workers'], 1)
        self.assertIn('478', r['info'])

    def test_03_blur_stops_following_but_not_video_or_restarts(self):
        self.open_camera()
        self.start_follow()
        r = self.b.evaluate("""(async()=>{
          const ctrl=CalibratorApp.ctrl,state=CalibratorVerification.camera;
          window.dispatchEvent(new Event('blur'));await ctrl.operation;await pause(50);
          const writes=port.writes.length;window.dispatchEvent(new Event('focus'));await pause(300);
          return {same:state===CalibratorVerification.camera,live:state.stream.active,ready:state.ready,
            outcome:ctrl.lastMotionReport.outcome,speedCap:ctrl.lastMotionReport.speedCap,busy:ctrl.busy,button:$('follow-start').textContent,
            writes,after:port.writes.length,speed:CalibratorIO.u16(port.devices.get(2).b,46)};
        })()""")
        self.assertTrue(r['same'] and r['live'] and r['ready'], r)
        self.assertEqual(r['outcome'], 'cancelled', r)
        self.assertEqual(r['speedCap'], 1200, r)
        self.assertFalse(r['busy'], r)
        self.assertEqual(r['button'], '开始跟随')
        self.assertEqual(r['writes'], r['after'])
        self.assertEqual(r['speed'], 600)

    def test_04_model_error_stops_motion_retains_picture_and_reason(self):
        self.open_camera()
        self.start_follow()
        r = self.b.evaluate("""(async()=>{
          const ctrl=CalibratorApp.ctrl,state=CalibratorVerification.camera;
          const old=state.worker.onmessage;old({data:{error:'test model failure'}});
          await ctrl.operation;await pause(100);old({data:{ready:true}});
          return {live:state.stream.active,same:state===CalibratorVerification.camera,ready:state.ready,
            outcome:ctrl.lastMotionReport.outcome,info:$('camera-info').textContent,message:$('verify-message').textContent,
            disabled:$('follow-start').disabled,worker:!!state.worker};
        })()""")
        self.assertTrue(r['live'] and r['same'], r)
        self.assertFalse(r['ready'] or r['worker'], r)
        self.assertTrue(r['disabled'])
        self.assertEqual(r['outcome'], 'cancelled', r)
        self.assertIn('test model failure', r['message'])
        self.assertIn('画面保留', r['info'])

    def test_05_device_ended_closes_picture_with_reason_and_stops(self):
        self.open_camera()
        self.start_follow()
        r = self.b.evaluate("""(async()=>{
          const ctrl=CalibratorApp.ctrl,state=CalibratorVerification.camera;
          state.stream.getVideoTracks()[0].dispatchEvent(new Event('ended'));
          await ctrl.operation;await pause(100);
          return {camera:!!CalibratorVerification.camera,video:!!$('camera-video').srcObject,live:state.stream.active,
            outcome:ctrl.lastMotionReport.outcome,info:$('camera-info').textContent,message:$('verify-message').textContent};
        })()""")
        self.assertFalse(r['camera'] or r['video'] or r['live'], r)
        self.assertEqual(r['outcome'], 'cancelled', r)
        self.assertIn('画面中断', r['info'])
        self.assertIn('画面中断', r['message'])

    def test_06_hidden_and_pagehide_release_and_do_not_reopen(self):
        self.open_camera()
        r = self.b.evaluate("""(async()=>{
          const state=CalibratorVerification.camera;
          Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
          document.dispatchEvent(new Event('visibilitychange'));await pause(50);
          const released=!state.stream.active&&!CalibratorVerification.camera&&!$('camera-video').srcObject;
          Object.defineProperty(document,'visibilityState',{configurable:true,value:'visible'});
          document.dispatchEvent(new Event('visibilitychange'));await pause(100);
          return {released,reopened:!!CalibratorVerification.camera,info:$('camera-info').textContent};
        })()""")
        self.assertTrue(r['released'], r)
        self.assertFalse(r['reopened'], r)
        self.assertIn('页面已隐藏', r['info'])
        self.open_camera()
        r = self.b.evaluate("""(()=>{const s=CalibratorVerification.camera;window.dispatchEvent(new Event('pagehide'));return {live:s.stream.active,camera:!!CalibratorVerification.camera,info:$('camera-info').textContent}})()""")
        self.assertFalse(r['live'] or r['camera'], r)
        self.assertIn('页面已关闭', r['info'])

    def test_07_hide_during_permission_or_enumeration_releases_late_stream(self):
        for pending in ['permissionWait', 'enumerationWait']:
            with self.subTest(pending=pending):
                self.setUp()
                r = self.b.evaluate("""(async()=>{
                  installWorker();await pause(50);
                  """ + pending + """=new Promise(r=>globalThis.finish=r);
                  $('camera-open').click();await pause(20);
                  Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
                  document.dispatchEvent(new Event('visibilitychange'));finish();await pause(200);
                  return {streams:testStreams.length,live:testStreams.some(s=>s.active),camera:!!CalibratorVerification.camera,
                    workers:fakeWorkers.length,info:$('camera-info').textContent};
                })()""")
                self.assertEqual(r['streams'], 1, r)
                self.assertFalse(r['live'] or r['camera'], r)
                self.assertEqual(r['workers'], 0)
                self.assertIn('页面已隐藏', r['info'])

    def test_08_close_during_video_play_does_not_spawn_late_worker(self):
        r = self.b.evaluate("""(async()=>{
          installWorker();const video=$('camera-video'),realPlay=video.play.bind(video);
          video.play=async()=>{await new Promise(r=>globalThis.resumePlay=r);await realPlay().catch(()=>{})};
          $('camera-open').click();await waitFor(()=>!!globalThis.resumePlay);
          const s=CalibratorVerification.camera;await CalibratorVerification.leave();resumePlay();await pause(150);
          return {live:s.stream.active,workers:fakeWorkers.length,camera:!!CalibratorVerification.camera,info:$('camera-info').textContent};
        })()""")
        self.assertFalse(r['live'] or r['camera'], r)
        self.assertEqual(r['workers'], 0, r)
        self.assertIn('已离开效果验证', r['info'])

    def test_09_old_worker_error_cannot_close_new_camera(self):
        self.open_camera()
        r = self.b.evaluate("""(async()=>{
          const old=CalibratorVerification.camera,lateError=old.worker.onerror,lateResult=old.worker.onmessage;
          $('camera-open').click();await waitFor(()=>!CalibratorVerification.camera);await pause(20);
          $('camera-open').click();await waitFor(()=>CalibratorVerification.camera?.ready);
          const current=CalibratorVerification.camera;
          lateError({message:'obsolete worker failure'});lateResult({data:{error:'obsolete result'}});await pause(100);
          return {same:current===CalibratorVerification.camera,live:current.stream.active,ready:current.ready,
            oldLive:old.stream.active,message:$('verify-message').textContent};
        })()""")
        self.assertTrue(r['same'] and r['live'] and r['ready'], r)
        self.assertFalse(r['oldLive'], r)
        self.assertNotIn('obsolete', r['message'])

    def test_10_capture_failure_is_explicit_and_releases_picture(self):
        self.open_camera()
        r = self.b.evaluate("""(async()=>{
          globalThis.createImageBitmap=async()=>{throw Error('test capture failure')};
          await waitFor(()=>!CalibratorVerification.camera);
          return {live:testStreams.some(s=>s.active),info:$('camera-info').textContent,message:$('verify-message').textContent};
        })()""")
        self.assertFalse(r['live'], r)
        self.assertIn('取帧失败', r['info'])
        self.assertIn('test capture failure', r['message'])

    def test_11_preview_model_error_saves_no_images_and_status_above_picture(self):
        self.open_camera()
        before = set(self.downloads.glob('*.json'))
        r = self.b.evaluate("""(()=>{
          const state=CalibratorVerification.camera;
          state.worker.onmessage({data:{error:'preview-only diagnostic test'}});
          const info=$('camera-info').getBoundingClientRect(),picture=$('camera-video').getBoundingClientRect();
          return {live:state.stream.active,above:info.bottom<=picture.top,visible:info.bottom<innerHeight,
            red:$('camera-info').classList.contains('error-text'),message:$('camera-info').textContent};
        })()""")
        self.assertTrue(r['live'] and r['above'] and r['visible'] and r['red'], r)
        self.assertIn('preview-only diagnostic test', r['message'])
        for _ in range(100):
            created = set(self.downloads.glob('*.json')) - before
            if created:
                break
            time.sleep(.02)
        self.assertEqual(len(created), 1)
        diagnostic = json.loads(created.pop().read_text())
        self.assertEqual(diagnostic['stage'], 'model-error')
        self.assertEqual(diagnostic['message'], '人脸识别失败：preview-only diagnostic test')
        self.assertEqual(set(diagnostic), {'schema', 'version', 'createdAt', 'stage', 'message', 'events', 'video', 'model', 'tracks'})
        self.assertEqual(diagnostic['video']['width'], 640)
        self.assertLess(len(json.dumps(diagnostic)), 16000)

    def test_12_enumeration_failure_releases_stream_and_shows_reason(self):
        r = self.b.evaluate("""(async()=>{
          installWorker();await pause(50);navigator.mediaDevices.enumerateDevices=async()=>{throw Error('test enumeration failure')};
          $('camera-open').click();await waitFor(()=>$('camera-info').textContent.includes('test enumeration failure'));
          return {live:testStreams.some(s=>s.active),workers:fakeWorkers.length,camera:!!CalibratorVerification.camera,
            info:$('camera-info').textContent,red:$('camera-info').classList.contains('error-text')};
        })()""")
        self.assertFalse(r['live'] or r['camera'], r)
        self.assertTrue(r['red'], r)
        self.assertEqual(r['workers'], 0)

    def test_13_missing_webgl_fails_before_ready_keeps_preview_and_explains(self):
        r = self.b.evaluate("""(async()=>{
          const create=URL.createObjectURL.bind(URL);
          URL.createObjectURL=blob=>create(blob.type==='application/javascript'?new Blob([
            `const nativeContext=OffscreenCanvas.prototype.getContext;OffscreenCanvas.prototype.getContext=function(kind,...args){return /^webgl/.test(kind)?null:nativeContext.call(this,kind,...args)};`,blob
          ],{type:blob.type}):blob);
          $('camera-open').click();await waitFor(()=>!!CalibratorVerification.camera?.failure);
          const state=CalibratorVerification.camera;
          return {live:state.stream.active,ready:state.ready,failure:state.failure,modelError:state.modelError,
            disabled:$('follow-start').disabled,message:$('camera-info').textContent};
        })()""")
        self.assertTrue(r['live'] and r['disabled'], r)
        self.assertFalse(r['ready'], r)
        self.assertEqual(r['failure']['stage'], 'graphics-init', r)
        self.assertEqual(r['modelError']['stage'], 'graphics-init', r)
        self.assertIn('图形功能不可用', r['message'])
        self.assertNotIn('activeTexture', r['message'])


if __name__ == '__main__':
    unittest.main()
