"""Offline commissioning checks never actuate the newly connected head."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import numpy as np

from vivis.paths import ROOT
from vivis.motion.mapping import inputs
from vivis.runtime.robot import Robot
from vivis.runtime.show import prepare
from vivis.runtime.startup import startup_plan
from vivis.runtime.trajectory import load_targets


class Mojia2RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.robot=Robot(ROOT/'configs/robots/mojia2/robot.json')
        self.expected_excluded={7,8,9,22,23,24,32,33,34}

    def prepared(self,work='00012',tolerance=None,authorize=True):
        robot=self.robot;entry=robot.work(work);profile=robot.profile(work)
        if tolerance is not None:profile['tongue_recovery_settle_tolerance_counts']=tolerance
        ids,positions,_=load_targets(entry['targets'],profile,entry['audio'],robot.calibration)
        return prepare(robot.tracking('right','unused'),profile,ids,positions,
                       authorize_tongue=authorize,telemetry_policy=robot.telemetry(),mode='face')

    def test_face_inventory_stays_separate_from_new_eye_neck_modes(self):
        self.assertEqual(set(self.robot.axes),set(range(2,37)))
        self.assertEqual(self.robot.excluded_actuator_ids,{9,24})
        profile,ids,_=self.prepared()
        active=set(range(2,37))-self.expected_excluded
        self.assertEqual(set(ids),active)
        self.assertEqual(set(profile['diagnostic_command_ids']),active)
        self.assertEqual({a['id'] for a in self.robot.home('face')['axes']},active)
        self.assertEqual(len(ids),26)
        self.robot.require_mode('eyes-neck')
        self.assertEqual({a['id'] for a in self.robot.home('eyes-neck')['axes']},set(range(2,37))-{9,24})

    def test_startup_only_proposes_bounded_speed_ram_writes(self):
        scan=json.loads(self.robot.directory.joinpath('eeprom_readback.json').read_text())
        active={a['id'] for a in self.robot.home('face')['axes']}
        snapshots=[s for s in scan['axes'] if s['id'] in active]
        limits=json.loads((self.robot.directory/self.robot.hardware['limits_readback_source']).read_text())
        measured={r['id']:r['reads'][0] for r in limits['axes']}
        for snapshot in snapshots:
            snapshot['configured_min'],snapshot['configured_max']=measured[snapshot['id']]
        speeds,plan=startup_plan(self.robot.startup(active_ids=active,inventory_ids=active),snapshots,60)
        mouth={10,11,12,13,15,25,26,27,28,29,30,31,35,36}
        self.assertEqual(speeds,{sid:1200 if sid in mouth else 1000 for sid in active})
        self.assertNotIn(300,speeds.values())
        self.assertTrue(plan)
        self.assertTrue(all(p['address']==46 and p['width']==2 and p['target']==60 for p in plan))
        self.assertFalse(any('pid_raw' in a or 'deadband_raw' in a for a in self.robot.startup(active_ids=active,inventory_ids=active)['axes']))

    def test_tongue_uses_standard20_count_tolerance_and_strict_sensor_policy(self):
        profile,_,_=self.prepared()
        tongue=next(a for a in profile['motors'] if a['id']==29)
        self.assertEqual(tongue['initial_settle_tolerance_counts'],20)
        self.assertEqual(tongue['feedback_max'],2050)
        self.assertEqual(tongue['max_temperature_c'],70)
        self.assertEqual(tongue['max_load_raw'],800)
        self.assertTrue(profile['telemetry_policy']['sensor_fault_confirmation'])
        self.assertEqual(profile['telemetry_policy']['temperature_stop_consecutive_samples'],1)
        with self.assertRaisesRegex(ValueError,'tongue recovery tolerance'):self.prepared(tolerance=41)

    def test_legacy_tongue_default_is_preserved(self):
        robot=Robot();entry=robot.work('0001');profile=robot.profile('0001')
        ids,positions,_=load_targets(entry['targets'],profile,entry['audio'],robot.calibration)
        actual,_,_=prepare(robot.tracking('right','unused'),profile,ids,positions,
            authorize_tongue=True,telemetry_policy=robot.telemetry(),mode='face')
        self.assertEqual(next(m for m in actual['motors'] if m['id']==29)['initial_settle_tolerance_counts'],40)

    def test_configured_tolerance_without_recovery_does_not_create_an_exception(self):
        profile,_,_=self.prepared(authorize=False)
        self.assertNotIn('acceptance_exception',profile)
        self.assertEqual(next(m for m in profile['motors'] if m['id']==29)['initial_settle_tolerance_counts'],20)

    def test_pose_check_is_small_bounded_and_returns_to_neutral(self):
        entry=self.robot.work('pose_check')
        values,_,order,_=inputs(entry['source_clip'],self.robot.calibration,self.robot.resolve('channels'))
        limits={'EyeBlinkLeft':.35,'EyeBlinkRight':.35,'JawOpen':.25,'BrowInnerUp':.30,
                'MouthSmileLeft':.25,'MouthSmileRight':.25}
        for column,name in enumerate(order):
            self.assertLessEqual(values[:,column].max(),limits.get(name,0))
        profile,ids,positions=self.prepared('pose_check')
        np.testing.assert_array_equal(positions[0],np.full(26,2047))
        np.testing.assert_array_equal(positions[-1],np.full(26,2047))
        self.assertEqual(len(positions),840)
        motors={m['id']:m for m in profile['motors']}
        for j,sid in enumerate(ids):
            m=motors[sid]
            self.assertGreaterEqual(positions[:,j].min(),m['safe_min'])
            self.assertLessEqual(positions[:,j].max(),m['safe_max'])

    def test_launchers_offline_check_never_opens_bus_or_camera(self):
        from vivis.runtime.developer import run_example
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('hardware opened')) as bus:
            for work,extra in [('00012',['--home-only']),('pose_check',[]),('00012',[])]:
                output=io.StringIO()
                with contextlib.redirect_stdout(output):
                    run_example('face',['--robot',str(self.robot.path),'--work',work,'--check']+extra)
                data=json.loads(output.getvalue())
                self.assertTrue(data['offline_valid'])
                self.assertFalse(data['camera_required'])
                self.assertEqual(set(data['commanded']),set(range(2,37))-self.expected_excluded)
            bus.assert_not_called()


if __name__=='__main__':unittest.main()
