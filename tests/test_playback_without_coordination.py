"""Ordinary targets, cancellation and retired CLI; all devices are mocked."""
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from vivis.paths import ROOT
from vivis.runtime.developer import run_example
from vivis.runtime.playback import play
from vivis.runtime.robot import Robot
from vivis.runtime.show import main as show_main, prepare


class OrdinaryMouthPlaybackTests(unittest.TestCase):
    def test_retired_on_and_off_are_rejected_before_hardware_access(self):
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus', side_effect=AssertionError('hardware opened')):
            for value in ('on', 'off'):
                for entry in (lambda argv: run_example('face', argv), show_main):
                    with self.subTest(value=value, entry=entry), redirect_stderr(io.StringIO()) as error:
                        with self.assertRaises(SystemExit) as stopped:
                            entry(['--mouth-coordination', value, '--check', '--output', str(ROOT/'outputs/unused_removed_option')])
                        self.assertEqual(stopped.exception.code, 2)
                        self.assertIn('unrecognized arguments: --mouth-coordination', error.getvalue())

    def test_default_and_enhanced_checks_keep_ordinary_delivery_and_exclusions(self):
        for gains in ([], ['--round-lip-gain', '1.6', '--jaw-forward-gain', '2']):
            with patch('vivis.hardware.feetech.sdk.OfficialSDKBus', side_effect=AssertionError('hardware opened')), redirect_stdout(io.StringIO()) as output:
                run_example('face', ['--robot', str(ROOT/'configs/robots/mojia2/robot.json'), '--work', '00012', '--check', *gains])
            report = json.loads(output.getvalue())
            self.assertNotIn('mouth_coordination', report)
            self.assertEqual(report['mouth_command_mode'], 'lips-direct')
            self.assertIn(35, report['direct_position_ids'])
            self.assertFalse(set(report['commanded']) & {7, 8, 9, 22, 23, 24, 32, 33, 34})
            self.assertEqual(report['home_speed'], 60)

    def playback(self, cancel=False):
        robot = Robot(ROOT/'configs/robots/mojia2/robot.json')
        profile = robot.profile('00012'); ids = profile['diagnostic_command_ids']
        trajectory = np.full((36, len(ids)), 2047.)
        trajectory[7:24, ids.index(35)] = 2250
        profile, ids, trajectory = prepare(robot.tracking('right', 'unused'), profile, ids, trajectory, mode='face')
        motors = {m['id']: m for m in profile['motors']}
        positions = {sid: 2047 for sid in ids}; now = [0.]; epoch = [0.]; stopped = [False]
        timer = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda dt: advance(dt))
        def advance(dt): now[0] += dt
        event = SimpleNamespace(is_set=lambda: stopped[0], set=lambda: stopped.__setitem__(0, True), wait=advance)
        clock = SimpleNamespace(duration=.6, fault=None, board_reference_stats=None,
            start=lambda: epoch.__setitem__(0, now[0]), time=lambda: now[0]-epoch[0], close=Mock())
        bus = Mock(); bus.last_transmitted_ids = ids
        bus.goal_axes_sent = bus.goal_axes_suppressed = bus.goal_packets_sent = bus.read_requests = 0
        bus.corrupt_responses = []; bus.read_failures = []; bus.servo_status_notifications = []; bus.last_sdk_response = None
        voltage = {sid: (m['min_voltage_raw']+m['max_voltage_raw'])//2 for sid, m in motors.items()}
        def state(sid): return dict(position=positions[sid], temperature_c=25, load_raw=0, status_register=0, voltage_raw=voltage[sid])
        bus.snapshot.side_effect = lambda sid: dict(model_raw=motors[sid]['model_raw_expected'], mode=0, torque_enable=1,
            configured_min=motors[sid]['device_min'], configured_max=motors[sid]['device_max'], position_raw=positions[sid],
            **{k:v for k,v in state(sid).items() if k != 'position'})
        bus.feedback.side_effect = state
        def read(sid, address, count):
            advance(.0001)
            return {56:int(positions[sid]).to_bytes(2,'little'), 60:b'\0\0', 62:bytes([voltage[sid],25]), 65:b'\0'}[address]
        bus.read.side_effect = read
        history = []
        def goals(values, speeds):
            history.append(dict(values)); positions.update(values); advance(.0001)
            if cancel and values[35] > 2057: stopped[0] = True
        bus.goals.side_effect = goals
        with tempfile.TemporaryDirectory() as folder, patch('vivis.runtime.playback.time', timer), \
                patch('vivis.runtime.feedback.time', timer), patch('vivis.runtime.playback.threading', SimpleNamespace(Event=lambda: event)), \
                patch('vivis.hardware.feetech.sdk.OfficialSDKBus', return_value=bus), patch('vivis.runtime.playback.AudioClock', return_value=clock):
            log = Path(folder)/'playback.json'
            if cancel:
                with self.assertRaisesRegex(RuntimeError, 'Operator stop'):
                    play(profile, ids, trajectory, 60, 'mock', log, Path(folder)/'STOP')
                result = json.loads(log.read_text())
            else: result = play(profile, ids, trajectory, 60, 'mock', log, Path(folder)/'STOP')
        return result, history, ids, trajectory

    def test_direct_targets_are_unchanged_without_preopening_or_extra_finish(self):
        result, history, ids, source = self.playback()
        self.assertTrue(result['completed']); self.assertNotIn('mouth_coordination', result)
        self.assertTrue(any(e['goals'][35] == 2250 and e['goals'][31] == 2047 for e in result['events']))
        for event in result['events']:
            for sid in result['direct_position_ids']:
                self.assertEqual(event['goals'][sid], round(source[event['frame'], ids.index(sid)]))
        self.assertLess(result['audio_seconds_at_stop'], .6+1/60)

    def test_operator_stop_keeps_last_goal_without_automatic_withdrawal(self):
        result, history, _, _ = self.playback(cancel=True)
        self.assertTrue(result['operator_cancelled']); self.assertFalse(result['completed'])
        self.assertGreater(history[-1][35], 2057)
        self.assertEqual(history[-1][31], 2047)


if __name__ == '__main__':
    unittest.main()
