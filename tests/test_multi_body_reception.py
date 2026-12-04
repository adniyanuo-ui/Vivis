"""Shared reception across three rigs; no serial/camera/audio/cloud access."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import shutil
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.p1_service import ROBOTS, command, robot_path
from vivis.interaction.dialogue import program_command
from vivis.interaction.intents import IntentRouter
from vivis.interaction.standby import plan
from vivis.motion.stage import compile_stage_neck


def tool(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'tools'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class MultiBodyReceptionTests(unittest.TestCase):
    def test_mojia2_default_camera_is_left_for_every_implicit_caller(self):
        from vivis.vision.pursuit import camera_axes
        from vivis.motion.ownership import MojiaPlaybackGaze
        robot=Robot(robot_path('mojia2'))
        tracking=robot.tracking(reception=True)
        self.assertEqual(tracking['control']['camera_eye'],'left')
        self.assertEqual(tracking['camera']['rotation_deg'],0)
        self.assertEqual(tuple(a['id'] for a in camera_axes(tracking)),(8,7))
        self.assertEqual(tracking['camera']['device'],robot.definition['cameras']['left']['device'])
        self.assertIn('/by-path/',tracking['camera']['device'])
        self.assertNotEqual(tracking['camera']['device'],robot.definition['cameras']['right']['device'])
        profile,ids,_,_,source,_=plan(robot,json.loads((ROOT/'configs/interaction/interaction.json').read_text()),1.)
        gaze=MojiaPlaybackGaze(source.tracking,profile,ids,SimpleNamespace(poll=lambda now:None))
        self.assertEqual(gaze.camera_eye_id,8)
        self.assertEqual(gaze.feedback_priority_ids[0],8)
        # An explicit commissioning override still selects the requested eye.
        right=robot.tracking('right',device='/dev/explicit-right')
        self.assertEqual(right['camera']['rotation_deg'],-24)
        self.assertEqual(tuple(a['id'] for a in camera_axes(right)),(23,22))
        self.assertEqual(Robot(robot_path('mojia')).tracking()['control']['camera_eye'],'right')
        self.assertIsNone(Robot(robot_path('xiaoshuai')).tracking()['control']['camera_eye'])

    def test_prerecorded_launcher_inherits_left_camera_but_keeps_explicit_override(self):
        from vivis.runtime.developer import run_example
        base=['--robot',str(robot_path('mojia2')),'--work','00012','--check']
        for extra,side in (([],'left'),(['--camera','right','--camera-device','/dev/explicit-right'],'right')):
            with patch('vivis.runtime.show.main') as show:
                run_example('eyes-neck',base+extra)
            args=show.call_args.args[0]
            self.assertEqual(args[args.index('--camera')+1],side)

    def test_service_wait_and_run_always_resolve_the_same_body(self):
        for body in ROBOTS:
            wait=command('wait',body);run=command('run',body)
            for arguments in (wait,run):
                self.assertEqual(arguments[arguments.index('--robot')+1],str(robot_path(body)))
            self.assertIn('vivis.interaction.programs',run)
        for invalid in ('../mojia','mojia2;reboot','unknown',''):
            with self.assertRaises(ValueError):command('run',invalid)

    def test_service_entry_does_not_change_device_settings(self):
        from vivis.runtime.p1_service import main
        with patch.dict(os.environ,{}),patch('vivis.runtime.p1_service.os.execv') as execute:
            main(['run','--robot','mojia2'])
            self.assertEqual(os.environ['VIVIS_P1_AUDIO_DEVICE'],'USB2.0 Device')
        self.assertEqual(execute.call_args.args[1],command('run','mojia2'))

    def test_service_camera_env_and_explicit_override_reach_all_tracking_callers(self):
        from vivis.runtime.p1_service import main,selection_text,camera_options
        robot=Robot(robot_path('mojia2'))
        for side,axis in (('left',8),('right',23)):
            with patch.dict(os.environ,{},clear=True),patch('vivis.runtime.p1_service.os.execv'):
                main(['check','--robot','mojia2','--camera',side,'--camera-device','/dev/selected-camera'])
                self.assertEqual(robot.default_camera(),side)
                self.assertEqual(robot.tracking()['control']['camera_eye'],side)
                self.assertEqual(robot.tracking()['camera']['device'],'/dev/selected-camera')
                explicit='right' if side=='left' else 'left'
                self.assertEqual(robot.tracking(explicit)['camera']['device'],robot.definition['cameras'][explicit]['device'])
                self.assertEqual(robot.tracking(device='/dev/override')['camera']['device'],'/dev/override')
                with patch('vivis.runtime.show.main') as show:
                    from vivis.runtime.developer import run_example
                    run_example('eyes-neck',['--robot',str(robot.path),'--work','00012','--check'])
                args=show.call_args.args[0];self.assertEqual(args[args.index('--camera')+1],side)
        self.assertEqual(selection_text('mojia2','left','/dev/video2'),
            'VIVIS_ROBOT=mojia2\nVIVIS_CAMERA=left\nVIVIS_CAMERA_DEVICE=/dev/video2\n')
        for side,path in [('bad',None),('left','/tmp/file'),('right','/dev/video0\nVIVIS_ROBOT=mojia'),
                          ('left','/dev/../etc/passwd'),('left','/dev/$(reboot)'),('left','/dev/%n')]:
            with self.assertRaises(ValueError):camera_options(side,path)

    def test_service_audio_is_shared_but_standalone_hardware_stays_original(self):
        robot=Robot(robot_path('mojia'));original=robot.hardware['runtime']['audio_device']
        with patch.dict(os.environ,{'VIVIS_P1_AUDIO_DEVICE':'USB2.0 Device'}):
            self.assertEqual(robot.motion_profile()['audio_device'],'USB2.0 Device')
        self.assertEqual(robot.hardware['runtime']['audio_device'],original)

    def test_selection_unit_keeps_name_credentials_shutdown_and_no_restart_loop(self):
        module=tool('manage_p1_service')
        text=module.unit_text(ROOT,'james',Path('/home/james'))
        for item in ('EnvironmentFile=/etc/vivis/p1.env','p1_service wait','p1_service run',
                'LoadCredential=dashscope_api_key:','KillMode=mixed','Restart=no','TimeoutStopSec=30','UMask=0077'):
            self.assertIn(item,text)
        self.assertNotIn('DASHSCOPE_API_KEY=',text)
        self.assertNotIn('configs/robots/xiaoshuai',text)
        with self.assertRaises(ValueError):module.unit_text(Path('/tmp/invalid path'),'james',Path('/home/james'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'p1.env';module.atomic_write(path,'VIVIS_ROBOT=mojia\n')
            module.atomic_write(path,'VIVIS_ROBOT=mojia2\n')
            self.assertEqual(path.read_text(),'VIVIS_ROBOT=mojia2\n')
            self.assertEqual(list(path.parent.iterdir()),[path])

    @unittest.skipUnless(shutil.which('systemd-analyze'),'systemd verifier optional')
    def test_actual_systemd_parser_accepts_generated_unit(self):
        module=tool('manage_p1_service')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'vivis-p1.service';path.write_text(module.unit_text(ROOT,'james',Path('/home/james')))
            result=subprocess.run(['systemd-analyze','verify',str(path)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_all_programs_have_same_ids_but_own_calibration(self):
        catalog=json.loads((ROOT/'configs/interaction/programs.json').read_text())
        router=IntentRouter(catalog)
        self.assertEqual(router.parse('播放白骨夫人Live',state='interaction').get('program'),'baigufuren_live')
        self.assertEqual(router.parse('播放视频演唱模仿',state='interaction').get('program'),'video_singing_imitation')
        self.assertEqual(router.parse('播放视频演唱模仿增强版',state='interaction').get('program'),'video_singing_imitation_enhanced')
        self.assertEqual(router.parse('视频模仿或者视频模仿增强版',state='interaction').get('name'),'clarify')
        self.assertEqual(router.parse('不要播放视频模仿增强版',state='interaction')['kind'],'ignore')
        self.assertEqual(router.parse('播放白骨夫人Live或者白骨夫人',state='interaction').get('name'),'clarify')
        self.assertEqual(router.parse('不要播放白骨夫人Live',state='interaction')['kind'],'ignore')
        for body in ROBOTS:
            robot=Robot(robot_path(body))
            for program in catalog['programs']:
                if 'work' in program:
                    work=robot.work(program['work'])
                    self.assertEqual(work['calibration_sha256'],robot.calibration_sha256)
            self.assertEqual(robot.definition['identity']['display_name'],'小翌' if body=='mojia2' else '小帅')
            expected='mojia2' if body=='mojia2' else 'xiaoshuai'
            self.assertEqual(robot.definition['knowledge'],'../../knowledge/'+expected+'.json')

    def test_reception_plans_use_own_topology_and_only_owned_home_axes(self):
        settings=json.loads((ROOT/'configs/interaction/interaction.json').read_text())
        for body in ROBOTS:
            robot=Robot(robot_path(body));profile,ids,home,*_=plan(robot,settings,1.)
            self.assertEqual(set(ids),{m['id'] for m in profile['motors']})
            self.assertEqual(set(ids),{a['id'] for a in home['axes']})
            self.assertTrue({32,33,34}<=set(profile['gaze_owner_ids']))
            tracking=robot.tracking(reception=True)
            if body=='xiaoshuai':
                self.assertEqual(tracking['control']['camera_mount'],'fixed') # fixed to head, not to room
                self.assertTrue(tracking['independent_neck']['enabled'])
            else:
                self.assertEqual(tracking['control']['camera_mount'],'eye')
                self.assertTrue(tracking['parallel_neck']['enabled'])

    def test_mojia2_a2f_speech_uses_accepted_named_gains_without_affecting_jaw_open(self):
        robot=Robot(robot_path('mojia2'))
        profile,ids,home,mapper,source,_=plan(robot,json.loads((ROOT/'configs/interaction/interaction.json').read_text()),1.)
        weights=[0.]*52
        for name,value in [('MouthFunnel',.3),('MouthPucker',.8),('JawForward',.3),('JawOpen',.4)]:
            weights[mapper.order.index(name)]=value
        source.mouth=SimpleNamespace(sample=lambda now:weights)
        with patch.object(mapper,'map_weights',wraps=mapper.map_weights) as mapped:
            source.sample(0.,100.)
        actual=mapped.call_args.args[0]
        for name,value in [('MouthFunnel',.48),('MouthPucker',1.),('JawForward',.6),('JawOpen',.4)]:
            self.assertAlmostEqual(actual[mapper.order.index(name)],value)
        self.assertEqual(weights[mapper.order.index('MouthFunnel')],.3)
        self.assertIn(35,profile['direct_position_ids'])

    def test_program_switch_chooses_stage_ownership_and_original_ordinary_gaze(self):
        robot=Robot(robot_path('mojia2'));folder=ROOT/'outputs/test/0001'
        settings=json.loads((ROOT/'configs/interaction/p1.json').read_text())
        speech=json.loads((ROOT/'configs/perception/speech.json').read_text())
        catalog=json.loads((ROOT/'configs/interaction/programs.json').read_text())
        for program in catalog['programs']:
            if program['kind']!='prerecorded':continue
            args=program_command(program,robot,folder,speech,settings)
            self.assertEqual('--stage-neck' in args,program.get('stage_neck',False))
            self.assertEqual('--parallel-neck' in args,not program.get('stage_neck',False))
            self.assertIn('1.6',args);self.assertIn('2.0',args)

    def test_stage_real_scores_fit_each_rig_and_return_to_neutral(self):
        for body in ROBOTS:
            robot=Robot(robot_path(body))
            for name in ('baigufuren_live','video_singing_imitation'):
                work=robot.work(name);positions,report=compile_stage_neck(robot,work,work['frames'],60)
                np.testing.assert_allclose(positions[[0,-1]],2047.,atol=1e-7)
                self.assertLessEqual(report['max_speed_counts_s'],100.)
                self.assertLessEqual(report['max_acceleration_counts_s2'],400.)
                self.assertLessEqual(report['max_jerk_counts_s3'],4000.)
                for j,sid in enumerate((32,33,34)):
                    self.assertGreaterEqual(positions[:,j].min(),robot.axes[sid]['safe_min'])
                    self.assertLessEqual(positions[:,j].max(),robot.axes[sid]['safe_max'])
                self.assertFalse(report['physical_motion_validated'])
                self.assertFalse(report['camera_tracking'])

    def test_stage_refuses_stale_wrong_timeline_or_excluded_neck(self):
        robot=Robot(robot_path('mojia2'));work=robot.work('baigufuren_live')
        with self.assertRaisesRegex(ValueError,'missing or changed'):
            compile_stage_neck(robot,{**work,'neck_score_sha256':'bad'},work['frames'],60)
        with self.assertRaisesRegex(ValueError,'timeline'):
            compile_stage_neck(robot,work,work['frames']-1,60)
        with patch.object(robot,'motion_profile',return_value={'motors':[]}):
            with self.assertRaisesRegex(ValueError,'excluded or disabled'):
                compile_stage_neck(robot,work,work['frames'],60)

    def test_enhanced_video_has_larger_bounded_motion_without_changing_original(self):
        from vivis.runtime.assets import verify_assets
        for body in ROBOTS:
            robot=Robot(robot_path(body));new=robot.work('video_singing_imitation_enhanced');old=robot.work('video_singing_imitation')
            self.assertEqual(new['audio_sha256'],old['audio_sha256'])
            a,report=compile_stage_neck(robot,new,new['frames'],60)
            b,_=compile_stage_neck(robot,old,old['frames'],60)
            self.assertEqual(report['execution_profile'],'video_amplitude')
            np.testing.assert_allclose(a[[0,-1]],2047,atol=1e-7)
            self.assertLessEqual(report['max_acceleration_counts_s2'],400)
            self.assertLessEqual(report['max_jerk_counts_s3'],4000)
            for j,sid in enumerate((32,33,34)):
                # Original Mojia still has a lower commissioned speed; the
                # enhanced artistic profile must not override that envelope.
                improvement=3.8 if body=='mojia2' else 2. if body=='xiaoshuai' else 1.
                self.assertGreater(np.ptp(a[:,j]),improvement*np.ptp(b[:,j]))
                self.assertGreaterEqual(a[:,j].min(),max(robot.axes[sid]['safe_min'],robot.axes[sid]['device_min']))
                self.assertLessEqual(a[:,j].max(),min(robot.axes[sid]['safe_max'],robot.axes[sid]['device_max']))
                self.assertLessEqual(np.max(abs(np.diff(a[:,j])*60)),robot.axes[sid]['max_speed_counts_s'])
            self.assertFalse(report['physical_motion_validated'])
            self.assertFalse(report['camera_tracking'])
            self.assertTrue(verify_assets(robot))

    def test_stage_asset_cannot_invent_an_unregistered_motion_profile(self):
        robot=Robot(robot_path('mojia2'));work=robot.work('video_singing_imitation_enhanced')
        score=json.loads(work['neck_score'].read_text());score['execution_profile']='uncapped'
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'score.json';path.write_text(json.dumps(score))
            with self.assertRaisesRegex(ValueError,'Unknown stage execution profile'):
                compile_stage_neck(robot,{**work,'neck_score':path,'neck_score_sha256':hashlib.sha256(path.read_bytes()).hexdigest()},work['frames'],60)

    def test_stage_dry_run_no_gaze_owner_or_held_eye_commands(self):
        from vivis.interaction.prerecorded import main
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('opened hardware')):
            for body in ROBOTS:
                output=io.StringIO()
                with contextlib.redirect_stdout(output):
                    main(['--robot',str(robot_path(body)),'--work','video_singing_imitation','--stage-neck','--check'])
                report=json.loads(output.getvalue())
                self.assertTrue(report['neck_score_applied'])
                self.assertFalse(report['camera_required'])
                self.assertFalse(report['gaze_owner_ids'])
                self.assertFalse(set(report['commanded'])&{7,8,22,23})
                self.assertTrue({32,33,34}<=set(report['commanded']))
                self.assertEqual(set(report['commanded']),set(report['home_ids']))


if __name__=='__main__':unittest.main()
