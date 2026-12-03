"""Named lip gains preserve media, timing, unrelated motion and hardware."""
import hashlib,io,json,tempfile,unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import numpy as np

from vivis.motion.channel_gain import round_lip_gain_targets,mouth_channel_gain_targets
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets


class RoundLipGainTests(unittest.TestCase):
    def fixture(self,name='wz2'):
        robot=Robot();work=robot.work(name)
        ids,positions,fps=load_targets(work['targets'],robot.profile(name),work['audio'],robot.calibration)
        return robot,work,ids,positions,fps

    def test_default_is_exact_noop_and_needs_no_source(self):
        robot,work,ids,a,fps=self.fixture();work.pop('source_clip')
        with patch('vivis.motion.channel_gain.inputs',side_effect=AssertionError('source read')):
            b,report=round_lip_gain_targets(robot,work,ids,a,fps)
        np.testing.assert_array_equal(a,b);self.assertEqual(report['gain'],1.)

    def test_two_channels_only_and_preserves_all_unrelated_columns_and_files(self):
        robot,work,ids,a,fps=self.fixture();old=a.copy();hardware=robot.motion_profile()
        paths=[work['source_clip'],work['targets'],work['audio'],robot.calibration,robot.resolve('hardware')]
        digests={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        b,report=round_lip_gain_targets(robot,work,ids,a,fps,1.2)
        affected=[10,11,12,13,15,25,26,27,28,30]
        self.assertEqual(report['changed_ids'],affected);self.assertEqual(report['baseline_reproduction_max_error_counts'],0.)
        for name,data in report['coefficients'].items():
            self.assertIn(name,('MouthFunnel','MouthPucker'))
            self.assertAlmostEqual(data['peak_after'],1.2*data['peak_before']);self.assertEqual(data['saturated_frames'],0)
        self.assertFalse(any(report['position_clipped_frames_by_id'].values()))
        np.testing.assert_array_equal(a,old)
        for j,sid in enumerate(ids):
            if sid not in affected:np.testing.assert_array_equal(a[:,j],b[:,j])
        self.assertEqual(robot.motion_profile(),hardware)
        self.assertEqual({p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},digests)

    def test_bad_gain_missing_or_corrupt_source_and_mismatched_baseline_fail(self):
        robot,work,ids,a,fps=self.fixture()
        for gain in (0,-1,float('nan'),float('inf'),True):
            with self.assertRaises(ValueError):round_lip_gain_targets(robot,work,ids,a,fps,gain)
        with self.assertRaisesRegex(ValueError,'verified source'):
            round_lip_gain_targets(robot,{},ids,a,fps,1.2)
        with tempfile.TemporaryDirectory() as folder:
            wrong=Path(folder)/'source.json';wrong.write_text('{}')
            with self.assertRaisesRegex(ValueError,'SHA256'):
                round_lip_gain_targets(robot,{**work,'source_clip':wrong},ids,a,fps,1.2)
        a[0,ids.index(12)]+=1
        with self.assertRaisesRegex(ValueError,'reproduce accepted'):
            round_lip_gain_targets(robot,work,ids,a,fps,1.2)

    def test_all_examples_propagate_gain_without_opening_devices(self):
        from vivis.runtime.developer import run_example
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('serial opened')), \
             patch('vivis.runtime.developer.subprocess.Popen',side_effect=AssertionError('camera opened')):
            for work in ('0001','wz2'):
                for mode in ('face','eyes','eyes-neck'):
                    with redirect_stdout(io.StringIO()) as output:
                        run_example(mode,['--check','--work',work,'--repeat','2','--round-lip-gain','1.2',
                                          '--mouth-speed','1200','--mouth-command-mode','lips-direct'])
                    report=json.loads(output.getvalue())
                    self.assertEqual(report['round_lip_gain_report']['gain'],1.2)
                    self.assertEqual(report['mouth_speed_override']['speed_counts_s'],1200)
                    self.assertEqual(report['mouth_gain_report']['gain'],1.)
                    self.assertEqual(report['repeat'],2)

    def test_work0001_verified_60fps_source_and_only_two_channel_effects(self):
        robot,work,ids,a,fps=self.fixture('0001');before=a.copy()
        b,report=round_lip_gain_targets(robot,work,ids,a,fps,1.2)
        self.assertEqual(report['source_fps'],60.);self.assertEqual(report['baseline_reproduction_max_error_counts'],0.)
        self.assertEqual(report['changed_ids'],[10,11,12,13,15,25,26,27,28,30])
        self.assertFalse(any(report['position_clipped_frames_by_id'].values()))
        for data in report['coefficients'].values():
            self.assertAlmostEqual(data['peak_after'],1.2*data['peak_before']);self.assertEqual(data['saturated_frames'],0)
        for column,sid in enumerate(ids):
            if sid not in report['affected_ids']:np.testing.assert_array_equal(a[:,column],b[:,column])
        np.testing.assert_array_equal(a,before)

    def test_combined_mojia2_gains_keep_shared_mapping_and_all_other_columns(self):
        from vivis.paths import ROOT
        from vivis.motion.mapping import inputs,compile_trajectory
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json');work=robot.work('00012')
        ids,a,fps=load_targets(work['targets'],robot.profile('00012'),work['audio'],robot.calibration)
        before=a.copy();hardware=robot.motion_profile()
        paths=[work['targets'],work['source_clip'],work['audio'],robot.calibration,robot.resolve('hardware')]
        digests={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        b,report=mouth_channel_gain_targets(robot,work,ids,a,fps,1.6,3.)
        # Compare the shared axes with a joint source-channel mapping. Separate
        # recompilation/column replacement would lose one gain on shared axes.
        values,_,order,shapes=inputs(work['source_clip'],robot.calibration,robot.resolve('channels'),set(robot.axes))
        for name,gain in [('MouthFunnel',1.6),('MouthPucker',1.6),('JawForward',3.)]:
            column=order.index(name);values[:,column]=np.clip(values[:,column]*gain,0,1)
        expected_ids,expected,_=compile_trajectory(values,order,shapes,robot.motion_profile(),'face_eyes')
        self.assertEqual(expected_ids,ids)
        self.assertEqual(report['changed_ids'],[10,11,12,13,15,25,26,27,28,30,31,35])
        for j,sid in enumerate(ids):
            np.testing.assert_array_equal(b[:,j],expected[:,j] if sid in report['affected_ids'] else a[:,j])
        self.assertAlmostEqual(b[:,ids.index(35)].max()-2047,3*(a[:,ids.index(35)].max()-2047))
        self.assertFalse(any(report['position_clipped_frames_by_id'].values()))
        for j,sid in enumerate(ids):
            self.assertGreaterEqual(b[:,j].min(),robot.axes[sid]['safe_min'])
            self.assertLessEqual(b[:,j].max(),robot.axes[sid]['safe_max'])
        np.testing.assert_array_equal(a,before)
        self.assertEqual(robot.motion_profile(),hardware)
        self.assertEqual({p:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},digests)

    def test_forward_gain_validation_and_provenance_covers_its_own_axes(self):
        robot,work,ids,a,fps=self.fixture('0001')
        for gain in (0,-1,float('nan'),float('inf'),True):
            with self.assertRaises(ValueError):mouth_channel_gain_targets(robot,work,ids,a,fps,jaw_forward_gain=gain)
        a[0,ids.index(35)]+=1
        with self.assertRaisesRegex(ValueError,'reproduce accepted'):
            mouth_channel_gain_targets(robot,work,ids,a,fps,jaw_forward_gain=3.)

    def test_forward_gain_clamps_channel_weight_not_hardware_or_other_axes(self):
        robot,work,ids,a,fps=self.fixture('0001')
        b,report=mouth_channel_gain_targets(robot,work,ids,a,fps,jaw_forward_gain=20.)
        self.assertEqual(report['channels'],['JawForward'])
        self.assertEqual(report['coefficients']['JawForward']['peak_after'],1.)
        self.assertGreater(report['coefficients']['JawForward']['saturated_frames'],0)
        for j,sid in enumerate(ids):
            if sid not in report['affected_ids']:np.testing.assert_array_equal(a[:,j],b[:,j])

    def test_mojia2_enhanced_cli_and_explicit_legacy_delivery_are_offline(self):
        from vivis.paths import ROOT
        from vivis.runtime.developer import run_example
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('serial opened')), \
             patch('vivis.runtime.developer.subprocess.Popen',side_effect=AssertionError('camera opened')):
            for extra,mode,direct in [([], 'lips-direct',[10,11,12,13,15,25,26,27,28,30,31,35]),
                                      (['--mouth-command-mode','limited'],'limited',[])]:
                with redirect_stdout(io.StringIO()) as output:
                    run_example('face',['--robot',str(ROOT/'configs/robots/mojia2/robot.json'),
                        '--work','00012','--check','--round-lip-gain','1.6','--jaw-forward-gain','3',*extra])
                report=json.loads(output.getvalue())
                self.assertEqual(report['mouth_command_mode'],mode)
                self.assertEqual(report['direct_position_ids'],direct)
                self.assertEqual(report['round_lip_gain_report']['gain'],1.6)
                self.assertEqual(report['round_lip_gain_report']['jaw_forward_gain'],3.)
                self.assertEqual(report['home_speed'],60)
