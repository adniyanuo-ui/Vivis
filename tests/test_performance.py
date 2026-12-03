"""Offline musical/video authoring, immutable face reuse and unarmed neck data."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from unittest.mock import Mock,patch

import numpy as np

from vivis.paths import ROOT
from vivis.motion.performance import rhythm,musical_pose,video_performance,reference_neck_candidate,enhance_video_expressions
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets


class PerformanceTests(unittest.TestCase):
    def audio(self,path,silent=False):
        rate=16000;t=np.arange(rate*5)/rate;y=np.zeros(len(t))
        if not silent:
            for beat in np.arange(.5,4.8,.5):
                ix=(t>=beat)&(t<beat+.04)
                y[ix]=.7*np.sin(2*np.pi*880*(t[ix]-beat))*np.hanning(ix.sum())
        with wave.open(str(path),'wb') as stream:
            stream.setparams((1,2,rate,len(y),'NONE','not compressed'));stream.writeframes((y*32767).astype('<i2').tobytes())
        return y,rate

    def test_onsets_follow_known_pulses_without_claiming_a_unique_tempo(self):
        with tempfile.TemporaryDirectory() as folder:
            audio,rate=self.audio(Path(folder)/'pulse.wav');result=rhythm(audio,rate)
        self.assertGreater(result['confidence'],.2)
        self.assertGreater(len(result['beat_seconds']),5)
        # Half/double-meter ambiguity is allowed; detected beats must follow
        # the actual periodic attacks rather than unrelated clock timestamps.
        beats=np.asarray(result['beat_seconds']);beats=beats[(beats>.4)&(beats<4.6)]
        error=np.abs(beats/.5-np.round(beats/.5))*.5
        self.assertLess(float(np.median(error)),.11)

    def test_musical_score_keeps_inputs_and_audio_and_starts_ends_at_neutral(self):
        import csv
        with (ROOT/'configs/schemas/blendshape_channels_61.csv').open() as f:order=next(csv.reader(f))[2:]
        values=np.zeros((300,61));values[:,order.index('MouthSmileLeft')]=.3;before=values.copy()
        with tempfile.TemporaryDirectory() as folder:
            audio=Path(folder)/'pulse.wav';self.audio(audio);digest=hashlib.sha256(audio.read_bytes()).hexdigest()
            pose,report=musical_pose(audio,values,order,60)
            self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(),digest)
            self.audio(audio,True);neutral,_=musical_pose(audio,values,order,60)
        np.testing.assert_array_equal(values,before);np.testing.assert_array_equal(neutral,np.zeros((300,3)))
        np.testing.assert_array_equal(pose[[0,-1]],np.zeros((2,3)))
        self.assertGreater(abs(pose).max(),.005);self.assertLessEqual(abs(pose[:,0]).max(),np.deg2rad(6))
        self.assertTrue(report['nod_accent_seconds'])
        self.assertTrue(all(b-a>=1.4 for a,b in zip(report['nod_accent_seconds'],report['nod_accent_seconds'][1:])))

    def observation(self):
        t=np.linspace(0,5,151);yaw=.25*np.sin(t*2*np.pi/3)
        r=np.zeros((len(t),3,3));r[:,0,0]=r[:,2,2]=np.cos(yaw);r[:,1,1]=1
        r[:,0,2]=np.sin(yaw);r[:,2,0]=-np.sin(yaw)
        return dict(times=t,valid=np.ones(len(t),bool),rotation=r,weights=np.full((len(t),52),.3),
                    screen_roll_rad=np.zeros(len(t)))

    def test_video_pose_is_smooth_bounded_neutral_relative_and_face_fades_are_explicit(self):
        obs=self.observation();old=obs['weights'].copy();face,pose,report=video_performance(obs,5)
        self.assertEqual(face.shape,(300,52));np.testing.assert_array_equal(obs['weights'],old)
        np.testing.assert_array_equal(pose[[0,-1]],np.zeros((2,3)))
        np.testing.assert_array_equal(face[[0,-1]],np.zeros((2,52)))
        np.testing.assert_allclose(face[100],.3)
        self.assertLessEqual(abs(pose[:,0]).max(),np.deg2rad(10)+1e-12)
        self.assertTrue(np.isfinite(pose).all());self.assertLessEqual(report['pose_amplitude_scale'],1.)
        self.assertGreater(abs(pose).max(),.02)

    def test_long_video_gaps_and_repeated_timestamps_do_not_invent_motion(self):
        obs=self.observation();obs['valid'][35:55]=False
        with self.assertRaisesRegex(ValueError,'gap exceeds'):video_performance(obs,5)
        obs=self.observation();obs['times'][10]=obs['times'][9]
        with self.assertRaisesRegex(ValueError,'timestamps'):video_performance(obs,5)

    def test_full_video_amplitude_has_no_hidden_design_scale_or_face_change(self):
        obs=self.observation();face,limited,report=video_performance(obs,5)
        full_face,full,full_report=video_performance(obs,5,pose_limits_degrees=None)
        self.assertEqual(full_report['pose_amplitude_scale'],1.)
        np.testing.assert_array_equal(face,full_face)
        np.testing.assert_allclose(full*report['pose_amplitude_scale'],limited,atol=1e-12)
        self.assertGreater(abs(full[:,0]).max(),abs(limited[:,0]).max())
        np.testing.assert_array_equal(full[[0,-1]],np.zeros((2,3)))

    def test_expression_enhancement_preserves_articulation_gaze_blinks_and_zero_edges(self):
        import csv
        with (ROOT/'configs/schemas/blendshape_channels_61.csv').open() as f:order=next(csv.reader(f))[2:]
        values=np.full((10,52),.4);values[[0,-1]]=0
        values[3,order.index('BrowInnerUp')]=.9;before=values.copy()
        stronger,report=enhance_video_expressions(values,order)
        np.testing.assert_array_equal(values,before)
        for name in ('JawOpen','JawForward','MouthFunnel','MouthPucker','EyeBlinkLeft','EyeLookInRight','TongueOut'):
            np.testing.assert_array_equal(stronger[:,order.index(name)],values[:,order.index(name)])
        self.assertAlmostEqual(stronger[4,order.index('MouthSmileLeft')],.6)
        self.assertEqual(stronger[3,order.index('BrowInnerUp')],1.)
        np.testing.assert_array_equal(stronger[[0,-1]],values[[0,-1]])
        self.assertEqual(report['saturated_samples'],1)

    def test_old_geometry_candidate_is_bounded_but_never_claims_to_be_playable(self):
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json')
        reference=json.loads((ROOT/'configs/robots/mojia/parallel_neck.json').read_text())
        t=np.arange(300)/60;pose=np.column_stack([.1*np.sin(t),.03*np.sin(t*1.5),.02*np.sin(t*1.2)])
        before=pose.copy();candidate=reference_neck_candidate(pose,robot,reference,'reference-hash')
        p=np.asarray(candidate['positions']);np.testing.assert_array_equal(pose,before)
        np.testing.assert_allclose(p[[0,-1]],np.full((2,3),2047))
        self.assertFalse(candidate['playback_allowed']);self.assertFalse(candidate['device_limits_applied'])
        self.assertNotEqual(candidate['schema_version'],'mojia-motor-targets-0.1')
        for j,sid in enumerate([32,33,34]):
            self.assertGreaterEqual(p[:,j].min(),robot.axes[sid]['device_min'])
            self.assertLessEqual(p[:,j].max(),robot.axes[sid]['device_max'])
        self.assertLessEqual(candidate['maximum_speed_counts_s'],reference['motion']['max_speed_counts_s'])

    def test_optional_neck_asset_hash_is_verified_without_hardware(self):
        from vivis.runtime.assets import verify_assets
        with tempfile.TemporaryDirectory() as folder:
            work={}
            for key in ['audio','targets','neck_score']:
                path=Path(folder)/key;path.write_bytes(key.encode());work[key]=path
                work[key+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
            robot=Mock();robot.works={'works':{'new':{}}};robot.work.return_value=work
            self.assertEqual(len(verify_assets(robot)),3)
            work['neck_score'].write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'SHA256'):verify_assets(robot)


class ProducedPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.robot=Robot(ROOT/'configs/robots/mojia2/robot.json')
        if not {'00012_live','video_495ce81f'}<=set(self.robot.works['works']):self.skipTest('separate performance assets not supplied')

    def test_baigufuren_face_and_audio_are_exact_and_new_neck_is_separate(self):
        base=self.robot.work('00012');live=self.robot.work('00012_live')
        a=json.loads(base['targets'].read_text());b=json.loads(live['targets'].read_text())
        np.testing.assert_array_equal(a['positions'],b['positions'])
        self.assertEqual(hashlib.sha256(base['audio'].read_bytes()).hexdigest(),hashlib.sha256(live['audio'].read_bytes()).hexdigest())
        original=np.array(json.loads(base['source_clip'].read_text())['blendShapes'])
        current=np.array(json.loads(live['source_clip'].read_text())['blendShapes'])
        np.testing.assert_array_equal(original[:,:52],current[:,:52])
        self.assertGreater(abs(current[:,52:55]).max(),.01)

    def test_both_works_pass_face_only_checks_and_neck_stays_excluded(self):
        from vivis.runtime.developer import run_example
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('device opened')):
            for name in ['00012_live','video_495ce81f']:
                work=self.robot.work(name)
                ids,positions,fps=load_targets(work['targets'],self.robot.profile(name),work['audio'],self.robot.calibration)
                self.assertFalse({32,33,34}&set(ids))
                with wave.open(str(work['audio'])) as stream:seconds=stream.getnframes()/stream.getframerate()
                self.assertLess(abs(len(positions)/fps-seconds),1/fps)
                with redirect_stdout(io.StringIO()) as out:
                    run_example('face',['--robot',str(self.robot.path),'--work',name,'--check'])
                self.assertTrue(json.loads(out.getvalue())['offline_valid'])


if __name__=='__main__':unittest.main()
