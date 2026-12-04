"""Mature software protection with Mojia2 physical limits and thermal policy."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from test_cold_start import ColdAxis
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.playback import check_feedback,verified_feedback
from vivis.hardware.feetech.protocol import CorruptResponse
from vivis.runtime.trajectory import startup_target
from vivis.runtime.homing import home_check,home_all
from vivis.runtime.show import prepare_round,tongue_at_startup_goal
from vivis.runtime.telemetry import ConfirmedSensorFaultError


class ProtectionReuseTests(unittest.TestCase):
    def setUp(self):
        self.robot=Robot(ROOT/'configs/robots/mojia2/robot.json')
        self.profile=self.robot.motion_profile();self.motors={m['id']:m for m in self.profile['motors']}

    def test_all_active_axis_paths_share_fifty_without_widening_commands(self):
        for sid,m in self.motors.items():
            snapshot=dict(id=sid,model_raw=m['model_raw_expected'],mode=0,torque_enable=1,
                configured_min=m['device_min'],configured_max=m['device_max'],configured_max_temperature=80,
                configured_min_voltage_raw=m['min_voltage_raw'],configured_max_voltage_raw=m['max_voltage_raw'])
            state=dict(temperature_c=35,load_raw=0,status_register=0,voltage_raw=(m['min_voltage_raw']+m['max_voltage_raw'])//2)
            for position in (m['device_min']-50,m['device_max']+50):
                with self.subTest(id=sid,position=position):
                    check_feedback(sid,dict(state,position=position),m)
                    home_check(dict(state,position=position),snapshot,feedback_tolerance_counts=50,telemetry_policy=self.robot.telemetry())
                    target=startup_target(dict(snapshot,position_raw=position),m)
                    self.assertTrue(m['safe_min']<=target<=m['safe_max'])
            for position in (m['device_min']-51,m['device_max']+51,-1,4096):
                with self.subTest(id=sid,position=position),self.assertRaises(RuntimeError):
                    check_feedback(sid,dict(state,position=position),m)
        self.assertEqual(set(self.motors),set(range(2,37))-{9,24})
        self.assertEqual(self.profile['tracking_feedback_range'],'device')
        self.assertTrue(self.profile['confirm_sensor_transients'])
        self.assertEqual(self.robot.axes[7]['device_max'],2167)
        self.assertEqual(self.robot.axes[29]['device_max'],2050)
        self.assertTrue(tongue_at_startup_goal(2067,self.motors[29]))
        self.assertFalse(tongue_at_startup_goal(2068,self.motors[29]))  # Neutral arrival still20, not50.
        self.assertFalse(any('pid_raw' in a or 'deadband_raw' in a for a in self.robot.startup()['axes']))

    def fixture(self,position=2047,enabled=1):
        m=self.motors[7];profile=dict(self.profile,motors=[m],diagnostic_command_ids=[7])
        axis=next(a for a in self.robot.home('eyes-neck')['axes'] if a['id']==7)
        bus=ColdAxis(sid=7,position=position,enabled=enabled,low=m['device_min'],high=m['device_max'],model=521)
        bus.close=Mock();bus.speed=300
        clock=SimpleNamespace(now=10.);clock.monotonic=lambda:clock.now
        clock.sleep=lambda duration:setattr(clock,'now',clock.now+max(duration,.00001))
        return profile,m,axis,bus,clock

    def inspect(self,bus,profile,sid=7):
        axis=next(a for a in self.robot.home('eyes-neck')['axes'] if a['id']==sid)
        home=self.robot.home('eyes-neck');args=SimpleNamespace(usb_volume_times_three=False,home_only=True,
            home_speed=60,authorized_tongue_observation=sid==29,preparation_action='inspect',
            home_sensor_fault_confirmation=home['sensor_fault_confirmation'],home_position_recovery=home['disabled_position_recovery'])
        report={}
        with tempfile.TemporaryDirectory() as directory,redirect_stdout(io.StringIO()),\
             patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus):
            prepare_round(args,profile,[sid],[axis],None,None,self.robot.telemetry(),lambda:None,report,Path(directory),lambda *_:None)
        return report

    def test_startup_transient_voltage_is_confirmed_before_any_write(self):
        profile,_,_,bus,_=self.fixture();snapshot=bus.snapshot
        bus.snapshot=lambda sid:dict(snapshot(sid),voltage_raw=0)
        report=self.inspect(bus,profile)
        self.assertEqual(report['self_check']['state'],'passed')
        record=report['startup_sensor_fault_confirmations'][0]
        self.assertEqual(record['kind'],'voltage');self.assertTrue(record['recovered'])
        self.assertFalse(any(e[0] in ('goal','write') for e in bus.events))

    def test_four_bad_startup_samples_stop_before_any_write(self):
        profile,_,_,bus,_=self.fixture();snapshot=bus.snapshot;feedback=bus.feedback
        bus.snapshot=lambda sid:dict(snapshot(sid),voltage_raw=0)
        bus.feedback=lambda sid:dict(feedback(sid),voltage_raw=0)
        with self.assertRaisesRegex(ConfirmedSensorFaultError,'voltage:4'):self.inspect(bus,profile)
        self.assertFalse(any(e[0] in ('goal','write') for e in bus.events))

    def test_task_entry_reuses_four_sample_confirmation_and_does_not_trust_bad_uart(self):
        motor=self.motors[7]
        healthy=dict(position=2047,temperature_c=35,voltage_raw=60,load_raw=0,status_register=0)
        for fault in (dict(voltage_raw=0),dict(status_register=8),dict(status_register=32)):
            with self.subTest(fault=fault):
                initial={**healthy,**fault};bus=Mock();bus.feedback.return_value=healthy;records=[]
                state=verified_feedback(bus,7,motor,True,records,initial=initial)
                self.assertEqual(state,healthy);self.assertTrue(records[0]['recovered'])
                bus.feedback.return_value=initial;records=[];bus.feedback.reset_mock()
                with self.assertRaises(ConfirmedSensorFaultError):verified_feedback(bus,7,motor,True,records,initial=initial)
                self.assertEqual(bus.feedback.call_count,3)
                self.assertEqual(records[0]['consecutive_fault_samples'],4)
        bus=Mock();bus.feedback.side_effect=CorruptResponse('bad UART')
        with self.assertRaises(CorruptResponse):
            verified_feedback(bus,7,motor,True,[],initial=dict(healthy,voltage_raw=0))
        with self.assertRaisesRegex(RuntimeError,'Operator stop'):
            verified_feedback(bus,7,motor,True,[],should_stop=lambda:True)

    def test_temperature_and_non_sensor_alarm_stay_immediate(self):
        self.assertEqual((self.robot.telemetry()['temperature_warning_c'],self.robot.telemetry()['temperature_stop_c']),(60,70))
        self.assertEqual(self.robot.telemetry()['temperature_stop_consecutive_samples'],1)
        for fault in (dict(temperature_c=71),dict(status_register=16)):
            profile,_,_,bus,_=self.fixture();snapshot=bus.snapshot
            bus.snapshot=lambda sid,snapshot=snapshot:dict(snapshot(sid),**fault)
            with self.subTest(fault=fault),self.assertRaises(RuntimeError):self.inspect(bus,profile)
            self.assertFalse(any(e[0] in ('goal','write') for e in bus.events))

    def test_disabled_tongue_alarm_is_checked_before_any_jaw_or_tongue_motion(self):
        motor=self.motors[29];profile=dict(self.profile,motors=[motor],diagnostic_command_ids=[29])
        bus=ColdAxis(sid=29,position=2047,enabled=0,low=motor['device_min'],high=motor['device_max'])
        bus.close=Mock();snapshot=bus.snapshot
        bus.snapshot=lambda sid:dict(snapshot(sid),status_register=16)
        with self.assertRaises(RuntimeError):self.inspect(bus,profile,29)
        self.assertFalse(any(e[0] in ('goal','write') for e in bus.events))

    def test_disabled_fifty_count_edge_requires_stable_reads_then_bounded_home(self):
        profile,m,axis,bus,clock=self.fixture(position=2217,enabled=0);report={}
        policy=self.robot.home('eyes-neck')['disabled_position_recovery']
        with patch('vivis.runtime.homing.time',clock),redirect_stdout(io.StringIO()):
            home_all(bus,[axis],{7:m},lambda:None,report,60,telemetry_policy=self.robot.telemetry(),
                     position_recovery=policy,sensor_fault_confirmation=True)
        self.assertTrue(report['completed']);self.assertEqual(bus.position,2047)
        record=report['disabled_position_recoveries'][0]
        self.assertTrue(record['confirmed']);self.assertEqual(len(record['samples']),2)
        goals=[e for e in bus.events if e[0]=='goal']
        self.assertEqual(goals[0][1],2167)
        self.assertTrue(all(1947<=e[1]<=2167 and e[2]<=60 for e in goals))

    def test_disabled_fifty_one_or_unstable_position_never_arms(self):
        for position,unstable in ((2218,False),(2217,True)):
            _,m,axis,bus,clock=self.fixture(position=position,enabled=0)
            if unstable:bus.read_positions=iter([2217,2214])
            with patch('vivis.runtime.homing.time',clock),redirect_stdout(io.StringIO()),self.assertRaises(RuntimeError):
                home_all(bus,[axis],{7:m},lambda:None,{},60,telemetry_policy=self.robot.telemetry(),
                    position_recovery=self.robot.home('eyes-neck')['disabled_position_recovery'],sensor_fault_confirmation=True)
            self.assertFalse(any(e[0] in ('goal','write') for e in bus.events))


if __name__=='__main__':unittest.main()
