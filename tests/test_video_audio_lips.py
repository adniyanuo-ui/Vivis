"""Audio-driven mouth timing stays separate from observed face/head timing."""
import csv
import hashlib
import json
import unittest
from pathlib import Path

import numpy as np

from vivis.paths import ROOT
from vivis.motion.mapping import inputs,compile_trajectory
from vivis.motion.performance import video_with_audio_mouth,edge_envelope,performance_smile
from vivis.motion.channel_gain import mouth_channel_gain_targets
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets


class VideoAudioMouthTests(unittest.TestCase):
    def setUp(self):
        with (ROOT/'configs/schemas/blendshape_channels_61.csv').open() as stream:self.order=next(csv.reader(stream))[2:]

    def test_fractional_mouth_advance_keeps_nonmouth_exact_and_no_input_mutation(self):
        video=np.full((120,61),.4);audio=np.zeros((121,61));video[:,52:]=np.arange(120)[:,None]/100
        col=self.order.index('JawOpen');audio[:,col]=np.arange(121)/121
        before=video.copy();old_audio=audio.copy()
        result,report=video_with_audio_mouth(video,audio,self.order,advance_ms=80)
        # 80ms at60Hz is4.8frames, not integer5, and never shifts the head.
        self.assertAlmostEqual(result[60,col],64.8/121)
        for i,name in enumerate(self.order):
            if not name.startswith(('Mouth','Jaw','Tongue')):
                np.testing.assert_array_equal(result[:,i],video[:,i])
        np.testing.assert_array_equal(video,before);np.testing.assert_array_equal(audio,old_audio)
        self.assertEqual(report['mouth_advance_ms'],80)

    def test_video_smile_cannot_pull_audio_round_lips_or_jaw_and_edges_release(self):
        video=np.zeros((120,61));audio=np.zeros_like(video)
        video[:,self.order.index('MouthSmileLeft')]=1
        audio[:,self.order.index('MouthPucker')]=.8
        audio[:,self.order.index('JawOpen')]=.5
        result,_=video_with_audio_mouth(video,audio,self.order)
        np.testing.assert_array_equal(result[:,self.order.index('MouthSmileLeft')],0)
        self.assertEqual(result[60,self.order.index('MouthPucker')],.8)
        mouth=[i for i,n in enumerate(self.order) if n.startswith(('Mouth','Jaw','Tongue'))]
        np.testing.assert_array_equal(result[[0,-1]][:,mouth],0)
        # Beyond the audio's end there is zero, never an indefinitely held vowel.
        np.testing.assert_array_equal(result[-4:][:,mouth],0)

    def test_reject_invalid_sources_timing_order_and_truncated_coverage(self):
        video=np.zeros((120,61));audio=np.zeros_like(video)
        for advance in (-1,201,True,float('nan'),float('inf')):
            with self.assertRaises(ValueError):video_with_audio_mouth(video,audio,self.order,advance_ms=advance)
        for bad in (audio[:-1],np.zeros((122,61)),np.zeros((120,60)),np.full((120,61),float('nan')),np.full((120,61),1.1)):
            with self.assertRaises(ValueError):video_with_audio_mouth(video,bad,self.order)
        with self.assertRaises(ValueError):video_with_audio_mouth(video,audio,self.order,fps=30)
        with self.assertRaises(ValueError):video_with_audio_mouth(video,audio,['JawOpen']*61)

    def test_zero_advance_has_no_hidden_compute_latency_or_gain(self):
        video=np.zeros((120,61));audio=np.full_like(video,.3)
        result,_=video_with_audio_mouth(video,audio,self.order,advance_ms=0)
        np.testing.assert_allclose(result[:,self.order.index('JawOpen')],.3*edge_envelope(120,60,.2))

    def test_smile_is_visible_at_rest_and_yields_to_round_and_closed_lip_phonemes(self):
        source=np.zeros((240,61));left=self.order.index('MouthSmileLeft');right=self.order.index('MouthSmileRight')
        source[:,left]=.1;source[:,right]=.2
        source[70:100,self.order.index('MouthFunnel')]=.5
        source[140:170,self.order.index('MouthClose')]=.7
        source[:,self.order.index('JawOpen')]=.3
        before=source.copy();out,report=performance_smile(source,self.order,.65)
        self.assertAlmostEqual(out[30,left],.65)
        self.assertAlmostEqual(out[30,right],.65)
        for col in (left,right):
            np.testing.assert_array_equal(out[70:100,col],source[70:100,col])
            np.testing.assert_array_equal(out[140:170,col],source[140:170,col])
        untouched=[j for j in range(61) if j not in (left,right)]
        np.testing.assert_array_equal(out[:,untouched],source[:,untouched])
        np.testing.assert_array_equal(source,before)
        self.assertGreater(report['changed_frames'],100)
        for strength in (-1,1.1,True,float('nan')):
            with self.assertRaises(ValueError):performance_smile(source,self.order,strength)

    def test_video_smile_reuses_original_curve_and_keeps_a2f_on_strong_phonemes(self):
        video=np.zeros((240,61));audio=np.zeros_like(video);t=np.arange(240)/60
        video[:,self.order.index('MouthSmileLeft')]=.4+.3*np.sin(t)
        video[:,self.order.index('MouthSmileRight')]=.3+.2*np.cos(t)
        video[:,self.order.index('MouthDimpleLeft')]=.08
        video[:,self.order.index('BrowInnerUp')]=.8
        audio[:,self.order.index('MouthSmileLeft')]=.1
        audio[:,self.order.index('MouthDimpleLeft')]=.02
        audio[:,self.order.index('JawOpen')]=.4
        audio[40:70,self.order.index('MouthFunnel')]=.5
        baseline,_=video_with_audio_mouth(video,audio,self.order)
        result,report=video_with_audio_mouth(video,audio,self.order,smile_source='video',brow_gain=.5)
        np.testing.assert_allclose(result[100:150,self.order.index('MouthSmileLeft')],video[100:150,self.order.index('MouthSmileLeft')],atol=1e-12)
        for name in ('MouthSmileLeft','MouthSmileRight','MouthDimpleLeft','MouthDimpleRight'):
            col=self.order.index(name);np.testing.assert_array_equal(result[45:55,col],baseline[45:55,col])
        allowed=set(report['smile_base']['channels']+report['brow_channels'])
        for col,name in enumerate(self.order):
            if name not in allowed:np.testing.assert_array_equal(result[:,col],baseline[:,col])
        np.testing.assert_array_equal(result[:,self.order.index('BrowInnerUp')],video[:,self.order.index('BrowInnerUp')]*.5)
        self.assertEqual(report['smile_base']['source'],'original_enhanced_video')

    def test_video_smile_rejects_conflicting_floor_and_invalid_brow_gain(self):
        video=np.zeros((120,61))
        with self.assertRaises(ValueError):video_with_audio_mouth(video,video,self.order,smile_source='video',smile_strength=.65)
        for gain in (-1,1.1,True,float('nan')):
            with self.assertRaises(ValueError):video_with_audio_mouth(video,video,self.order,brow_gain=gain)
        with self.assertRaises(ValueError):performance_smile(video,self.order,0,authored=video[:-1])


class ProducedVideoAudioMouthTests(unittest.TestCase):
    def test_current_mojia2_assets_reproduce_gain_and_preserve_video_upper_face_and_neck(self):
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json');work=robot.work('video_singing_imitation_enhanced')
        production=work['source_clip'].parent/'production.json'
        report=json.loads(production.read_text())
        if report.get('mouth_owner')!='audio_A2F':self.skipTest('separate audio-mouth assets not supplied')
        self.assertEqual(report['mouth_advance_ms'],80)
        original=ROOT/report['original_video_source']
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),report['original_video_source_sha256'])
        a=np.array(json.loads(original.read_text())['blendShapes'])
        b,fps,order,shapes=inputs(work['source_clip'],robot.calibration,robot.resolve('channels'),set(robot.axes))
        raw=np.array(json.loads((production.parent/'audio_mouth_source.json').read_text())['blendShapes'])
        smile=report.get('smile_base',{})
        expected,_=video_with_audio_mouth(a,raw,order,advance_ms=80,smile_strength=smile.get('strength',0),
            smile_source='video' if smile.get('source')=='original_enhanced_video' else 'floor',brow_gain=report.get('brow_gain',1))
        np.testing.assert_array_equal(b,expected)
        ids,positions,fps=load_targets(work['targets'],robot.profile('video_singing_imitation_enhanced'),work['audio'],robot.calibration)
        for name in order[:52]:
            if name.startswith('Brow'):a[:,order.index(name)]*=report.get('brow_gain',1)
        _,old_positions,_=compile_trajectory(a,order,shapes,robot.motion_profile(),'face_eyes')
        for col,sid in enumerate(ids):
            if sid not in robot.motion_profile()['mouth_motion_ids']:
                np.testing.assert_array_equal(positions[:,col],old_positions[:,col])
        gained,gains=mouth_channel_gain_targets(robot,work,ids,positions,fps,1.6,2)
        self.assertEqual(gains['baseline_reproduction_max_error_counts'],0)
        for col,sid in enumerate(ids):
            self.assertGreaterEqual(gained[:,col].min(),robot.axes[sid]['safe_min'])
            self.assertLessEqual(gained[:,col].max(),robot.axes[sid]['safe_max'])
        self.assertEqual(work['neck_score_sha256'],report['previous_work_entry']['neck_score_sha256'])
        self.assertEqual(work['audio_sha256'],report['previous_work_entry']['audio_sha256'])
        for body in ('mojia','xiaoshuai'):
            other=Robot(ROOT/'configs/robots'/body/'robot.json').work('video_singing_imitation_enhanced')
            self.assertEqual(other['source_clip'],original)


if __name__=='__main__':unittest.main()
