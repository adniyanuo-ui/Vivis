"""Replay the ID7=2173 handoff without opening hardware or changing goals."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import test_runtime
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.playback import check_feedback,play
from vivis.runtime.trajectory import startup_target
from vivis.interaction.standby import plan
from vivis.interaction.failure_report import describe_failure


class Mojia2EyeFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.robot=Robot(ROOT/'configs/robots/mojia2/robot.json')
        config=json.loads((ROOT/'configs/interaction/interaction.json').read_text())
        self.profile=plan(self.robot,config,1.)[0]
        self.motors={m['id']:m for m in self.profile['motors']}
        self.state=dict(position=2173,temperature_c=43,voltage_raw=58,load_raw=40,status_register=0)

    def test_capture_reproduces_old_failure_then_passes_with_goals_still_bounded(self):
        motor=self.motors[7]
        self.assertEqual((motor['device_min'],motor['device_max']),(1947,2167))
        with self.assertRaisesRegex(RuntimeError,r'\[1947,2167\].*tolerance=5'):
            check_feedback(7,self.state,dict(motor,position_feedback_tolerance_counts=5))
        check_feedback(7,self.state,motor)
        snapshot=dict(model_raw=521,mode=0,torque_enable=1,configured_min=1947,configured_max=2167,position_raw=2173)
        self.assertEqual(startup_target(snapshot,motor),2167)
        self.assertEqual(self.robot.axes[29]['position_feedback_tolerance_counts'],5)
        self.assertEqual({a['id'] for a in self.robot.axes.values() if a['position_feedback_tolerance_counts']==10},{7,22})

    def test_both_vertical_eyes_accept_ten_but_reject_eleven_and_all_alarms(self):
        for sid in (7,22):
            motor=self.motors[sid]
            for position in (motor['device_min']-10,motor['device_max']+10):
                with self.subTest(id=sid,position=position):check_feedback(sid,dict(self.state,position=position),motor)
            for position in (motor['device_min']-11,motor['device_max']+11,-1,4096):
                with self.subTest(id=sid,position=position),self.assertRaises(RuntimeError):
                    check_feedback(sid,dict(self.state,position=position),motor)
            for fault in (dict(status_register=2),dict(temperature_c=100),dict(voltage_raw=0)):
                with self.subTest(id=sid,fault=fault),self.assertRaises(RuntimeError):
                    check_feedback(sid,{**self.state,'position':motor['neutral'],**fault},motor)
            narrow=dict(motor,feedback_min=2000,feedback_max=2100)
            with self.assertRaises(RuntimeError):check_feedback(sid,dict(self.state,position=2101),narrow)

    def test_preflight_accepts_captured_position_and_transmits_only_in_range(self):
        profile,bus,clock=test_runtime.PlaybackTests().fixture()
        motor=copy.deepcopy(self.motors[7]);profile['motors']=[motor]
        snapshot=dict(id=7,model_raw=521,mode=0,torque_enable=1,configured_min=1947,configured_max=2167,
                      configured_max_temperature=80,position_raw=2173,
                      **{k:v for k,v in self.state.items() if k!='position'})
        bus.snapshot.return_value=snapshot;position=[2173]
        bus.feedback.side_effect=lambda sid:dict(self.state,position=position[0])
        bus.goals.side_effect=lambda goals,speeds:position.__setitem__(0,goals[7])
        with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus),\
             patch('vivis.runtime.playback.AudioClock',return_value=clock):
            result=play(profile,[7],np.full((3,1),2167.),60,'fake.wav',Path(directory)/'log.json',Path(directory)/'STOP')
        self.assertTrue(result['completed']);self.assertEqual(result['preflight_snapshots'][0]['position_raw'],2173)
        self.assertTrue(bus.goals.called)
        self.assertTrue(all(1947<=call.args[0][7]<=2167 for call in bus.goals.call_args_list))
        self.assertEqual(result['position_tolerance_samples'][0]['tolerance_counts'],10)
        bus.close.assert_called_once()

    def test_position_error_is_reported_as_feedback_range_not_program_exception(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'interaction';path.mkdir()
            error='7: measured position 2178 outside safe range [1947,2167]; feedback tolerance=10 counts'
            (path/'playback_log.json').write_text(json.dumps(dict(error=error)))
            report=describe_failure(path,1,'interaction')
            self.assertEqual(report['code'],'FEEDBACK_POSITION_LIMIT')
            self.assertIn('位置反馈',report['message']);self.assertEqual(report['raw_error'],error)


if __name__=='__main__':unittest.main()
