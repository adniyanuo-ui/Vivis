"""Mojia2 retargeting uses its own readback without altering accepted media."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from vivis.motion.mapping import inputs
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets

spec = importlib.util.spec_from_file_location('prepare_mojia2_candidate', ROOT/'tools/prepare_mojia2_candidate.py')
candidate_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate_tool)


class Mojia2CandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot = Robot()
        cls.work = cls.robot.work('0001')
        cls.accepted = json.loads(cls.work['targets'].read_text())
        cls.calibration = ROOT/'configs/robots/mojia2/calibration.json'
        cls.directory = ROOT/'assets/works/mojia2/0001'
        cls.target_path = cls.directory/'targets2.json'
        cls.target = json.loads(cls.target_path.read_text())
        cls.audit = json.loads((cls.directory/'calibration_review.json').read_text())

    def test_formal_calibration_keeps_filtered_source_bytes_and_provenance(self):
        source = json.loads((self.calibration.parent/self.audit['source_calibration_name']).read_text())
        expected = copy.deepcopy(source)
        changed = []
        for shape in expected['blendShapes']:
            if shape['posSize'] != len(shape['positions']):
                changed.append(shape['shape'])
                shape['posSize'] = len(shape['positions'])
        self.assertEqual(changed, [])
        self.assertEqual(json.loads(self.calibration.read_text()), expected)
        self.assertEqual(self.calibration.read_bytes(),(self.calibration.parent/self.audit['source_calibration_name']).read_bytes())
        self.assertEqual(sum(len(s['positions']) for s in expected['blendShapes']),132)
        self.assertTrue(all(abs(p['position']-2047)>5 for s in expected['blendShapes'] for p in s['positions']))
        self.assertEqual(candidate_tool.digest(self.calibration), self.target['calibration_sha256'])
        self.assertEqual(candidate_tool.digest(self.calibration.parent/self.audit['source_calibration_name']),
                         self.audit['source_calibration_sha256'])

    def test_accepted_blink_recipe_reproduces_every_original_position(self):
        values, fps, order, shapes = inputs(self.work['source_clip'],self.robot.calibration,self.robot.resolve('channels'))
        ids, positions, _ = candidate_tool.replay_blinks(values,order,shapes,self.robot.motion_profile(),
                                                       self.accepted['blink_adjustment'])
        self.assertEqual(ids,self.accepted['motor_ids'])
        np.testing.assert_array_equal(positions,np.asarray(self.accepted['positions']))
        self.assertEqual(fps,60)

    def verified_profile(self):
        profile=self.robot.motion_profile()
        scan=json.loads((self.calibration.parent/'eeprom_readback.json').read_text())
        limits={s['id']:(s['configured_min'],s['configured_max']) for s in scan['axes']}
        profile['motors']=[dict(id=sid,neutral=2047,safe_min=lo,safe_max=hi) for sid,(lo,hi) in limits.items()]
        return profile

    def test_new_endpoints_reproduce_song_with_actual_mojia2_bounds(self):
        values, fps, order, shapes = inputs(self.work['source_clip'],self.calibration,self.robot.resolve('channels'))
        profile = self.verified_profile()
        ids, positions, report = candidate_tool.replay_blinks(values,order,shapes,profile,
                                                            self.accepted['blink_adjustment'])
        self.assertEqual(ids,self.target['motor_ids'])
        self.assertEqual(set(ids),set(self.accepted['motor_ids']))
        self.assertEqual(len(ids),30)
        self.assertTrue(set(ids).isdisjoint({9,24}))
        self.assertTrue(set(ids).isdisjoint({32,33,34}))
        np.testing.assert_array_equal(positions,np.asarray(self.target['positions']))
        self.assertFalse(any(report['clipped_samples_by_id'].values()))
        for side in ('Left','Right'):
            for event in self.accepted['blink_adjustment']['events']:
                if event['side'] == side:
                    for sid,endpoint in shapes['EyeBlink'+side].items():
                        self.assertEqual(positions[event['closed_start_frame'],ids.index(sid)],endpoint)

    def test_same_audio_source_fps_and_gain(self):
        for key in ('audio','source_clip'):
            self.assertEqual(ROOT/self.target[key],self.work[key])
            self.assertEqual(candidate_tool.digest(self.work[key]),self.target[key+'_sha256'])
        self.assertEqual(self.target['fps'],self.accepted['fps'])
        self.assertEqual(self.target['frames'],6774)
        self.assertEqual(self.target['motion_gain'],1.)
        self.assertEqual(candidate_tool.digest(self.target_path),self.audit['targets_sha256'])
        manifest=json.loads((self.directory.parent/'works.json').read_text())['works']['00012']
        self.assertEqual(manifest['targets_sha256'],self.audit['targets_sha256'])
        source=json.loads((self.calibration.parent/'calibration_source.json').read_text())
        self.assertEqual(source['calibration_sha256'],self.target['calibration_sha256'])

    def test_unverified_mode_cannot_replace_a_formal_calibration(self):
        before=candidate_tool.digest(self.calibration)
        with self.assertRaisesRegex(ValueError,'Formal calibration updates require'):
            candidate_tool.prepare(self.calibration.parent/self.audit['source_calibration_name'],
                                   self.calibration.parent,self.directory,replace=True)
        self.assertEqual(candidate_tool.digest(self.calibration),before)

    def test_verified_trajectory_loads_and_unverified_copy_is_still_rejected(self):
        profile = self.verified_profile()
        profile.update(targets_sha256=candidate_tool.digest(self.target_path),
                       calibration_sha256=candidate_tool.digest(self.calibration),audio_sha256=self.work['audio_sha256'])
        self.assertTrue(self.target['device_limits_applied'])
        self.assertFalse(self.target['trajectory_report']['draft_only'])
        self.assertFalse(self.target['physical_motion_validated'])
        ids,positions,fps=load_targets(self.target_path,profile,self.work['audio'],self.calibration)
        self.assertEqual(ids,self.target['motor_ids'])
        self.assertEqual(fps,60)
        self.assertEqual(len(positions),6774)
        unverified=copy.deepcopy(self.target);unverified['device_limits_applied']=False
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'unverified.json';path.write_text(json.dumps(unverified))
            profile['targets_sha256']=candidate_tool.digest(path)
            with self.assertRaisesRegex(ValueError,'complete Mojia hardware scan'):
                load_targets(path,profile,self.work['audio'],self.calibration)


if __name__ == '__main__':
    unittest.main()
