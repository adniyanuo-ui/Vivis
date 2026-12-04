"""Replay encoder-edge startup feedback with bounded goals and checked arrival."""
import itertools,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.show import recover_tongue,tongue_at_startup_goal,prepare_recovery_clearance,recovery_clearance_plan


class TongueArrivalTests(unittest.TestCase):
    def fixture(self,samples,*,mojia2=False,initial_position=2055,initial_torque=0):
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json') if mojia2 else Robot()
        motors={m['id']:m for m in robot.motion_profile()['motors']}
        motor=motors[29];motor['initial_settle_tolerance_counts']=20 if mojia2 else 40
        def state(position):
            return dict(position=position,load_raw=64,voltage_raw=63,temperature_c=35,status_register=0)
        snapshot=dict(id=29,model_raw=521,mode=0,torque_enable=initial_torque,
                      configured_min=motor['device_min'],configured_max=motor['device_max'],
                      position_raw=initial_position,**{k:v for k,v in state(initial_position).items() if k!='position'})
        bus=Mock();bus.snapshot.return_value=snapshot;enabled=[bool(initial_torque)]
        bus.read.side_effect=lambda sid,a,n:bytes([enabled[0]])
        def enable(*args):enabled[0]=True;return 0,0
        bus.sdk.write1ByteTxRx.side_effect=enable
        values=itertools.chain(samples,itertools.repeat(samples[-1]))
        bus.feedback.side_effect=lambda sid:state(next(values))
        now=[1.];clock=SimpleNamespace(monotonic=lambda:now[0],sleep=lambda duration:now.__setitem__(0,now[0]+duration))
        return robot,motors,motor,snapshot,bus,clock

    def test_settle_tolerance_and_device_feedback_margin_are_separate(self):
        _,_,motor,*_=self.fixture([2047])
        for position in (2056,2087,1400,-1,4096):self.assertFalse(tongue_at_startup_goal(position,motor))
        for position in (2047,2049,2050,2052,2055):self.assertTrue(tongue_at_startup_goal(position,motor))
        self.assertFalse(tongue_at_startup_goal(2052,{**motor,'feedback_max':2087}))
        self.assertFalse(tongue_at_startup_goal(2052,motor,allow_feedback_tolerance=False))
        self.assertFalse(tongue_at_startup_goal(2052,{**motor,'position_feedback_tolerance_counts':0}))
        self.assertFalse(tongue_at_startup_goal(2049,{**motor,'feedback_max':2047}))
        _,_,mojia2,*_=self.fixture([2047],mojia2=True)
        self.assertFalse(tongue_at_startup_goal(2026,mojia2))

    def test_near_neutral_but_outside_range_still_opens_jaw_before_recovery(self):
        robot,motors,motor,snapshot,bus,clock=self.fixture([2047])
        plan=recovery_clearance_plan(robot.home(),motors);report={}
        with patch('vivis.runtime.show.home_all') as home:
            prepare_recovery_clearance(bus,plan,[snapshot],motors,lambda:None,report,60)
        self.assertTrue(report['required']);self.assertEqual(home.call_args.args[1][0]['neutral'],1900)
        self.assertEqual(home.call_args.args[5],60)

    def test_margin_arrival_needs_two_consecutive_fresh_samples(self):
        _,_,motor,_,bus,clock=self.fixture([2056,2052,2056,2052,2052],initial_position=2058);events=[]
        with patch('vivis.runtime.show.time',clock):recover_tongue(bus,motor,lambda:None,events,speed=60)
        samples=[s for s in events if 'startup_goal_ready' in s]
        self.assertEqual(bus.feedback.call_count,5)
        self.assertEqual([s['position'] for s in samples],[2056,2052,2056,2052,2052])
        self.assertEqual([s['startup_goal_ready'] for s in samples],[False,True,False,True,True])
        for call in bus.goals.call_args_list:self.assertEqual(call.args,({29:2047},{29:60}))
        self.assertEqual(motor['feedback_max'],2050)

    def test_persistent_outside_range_times_out_without_expanding_limits(self):
        _,_,motor,_,bus,clock=self.fixture([2056],initial_position=2058)
        with patch('vivis.runtime.show.time',clock),self.assertRaisesRegex(RuntimeError,'did not reach its authorized startup corridor'):
            recover_tongue(bus,motor,lambda:None,[],speed=60)
        self.assertGreater(bus.feedback.call_count,2);self.assertEqual(motor['feedback_max'],2050)
        self.assertEqual(bus.goals.call_count,2)

    def test_recorded_mojia2_2052_deadband_residual_arrives_without_hardware_tuning(self):
        _,_,motor,_,bus,clock=self.fixture([2052],mojia2=True,initial_position=2052);events=[]
        before=motor.copy()
        with patch('vivis.runtime.show.time',clock):recover_tongue(bus,motor,lambda:None,events,speed=60)
        self.assertEqual(bus.feedback.call_count,2)
        self.assertEqual(motor,before)
        self.assertEqual([s['startup_goal_ready'] for s in events if 'startup_goal_ready' in s],[True,True])
        self.assertTrue(any(e.get('kind')=='tongue_feedback_tolerance' and e['feedback_tolerance_counts']==50 for e in events))
        for call in bus.goals.call_args_list:self.assertEqual(call.args,({29:2047},{29:60}))
        for call in bus.sdk.write1ByteTxRx.call_args_list:self.assertEqual(call.args,(29,40,1))

    def test_enabled_axis_outside_device_still_verifies_two_samples(self):
        _,_,motor,_,bus,clock=self.fixture([2052],mojia2=True,initial_position=2052,initial_torque=1)
        with patch('vivis.runtime.show.time',clock):recover_tongue(bus,motor,lambda:None,[],speed=60)
        self.assertEqual(bus.feedback.call_count,2)
        bus.sdk.write1ByteTxRx.assert_not_called()

    def test_recovery_feedback_margin_is_applied_once_at_the_boundary(self):
        _,_,motor,_,bus,clock=self.fixture([2067],mojia2=True,initial_position=2052)
        with patch('vivis.runtime.show.time',clock):recover_tongue(bus,motor,lambda:None,[],speed=60)
        self.assertEqual(bus.feedback.call_count,2)
        _,_,motor,_,bus,clock=self.fixture([2101],mojia2=True,initial_position=2052)
        with patch('vivis.runtime.show.time',clock),self.assertRaisesRegex(RuntimeError,'outside safe range'):
            recover_tongue(bus,motor,lambda:None,[],speed=60)

    def test_zero_feedback_margin_still_rejects_recorded2052(self):
        _,_,motor,_,bus,clock=self.fixture([2052],mojia2=True)
        motor['position_feedback_tolerance_counts']=0
        with patch('vivis.runtime.show.time',clock),self.assertRaisesRegex(RuntimeError,'feedback_tolerance=0'):
            recover_tongue(bus,motor,lambda:None,[],speed=60)

    def test_margin_arrival_does_not_hide_temperature_or_servo_alarms(self):
        for fault in ({'temperature_c':90},{'status_register':4}):
            with self.subTest(fault=fault):
                _,_,motor,_,bus,clock=self.fixture([2052],mojia2=True)
                original=bus.feedback.side_effect
                bus.feedback.side_effect=lambda sid:{**original(sid),**fault}
                with patch('vivis.runtime.show.time',clock),self.assertRaises(RuntimeError):
                    recover_tongue(bus,motor,lambda:None,[],speed=60)

    def test_margin_arrival_keeps_existing_load_warning_policy(self):
        _,_,motor,_,bus,clock=self.fixture([2052],mojia2=True);events=[]
        original=bus.feedback.side_effect
        bus.feedback.side_effect=lambda sid:{**original(sid),'load_raw':1023}
        with patch('vivis.runtime.show.time',clock):recover_tongue(bus,motor,lambda:None,events,speed=60)
        self.assertTrue(any(e.get('kind')=='load' and e['threshold']==800 for e in events))
