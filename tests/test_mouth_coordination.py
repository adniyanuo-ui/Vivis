"""Real encoder admission, ordered withdrawal and default-off playback tests."""
import copy
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock,patch

import numpy as np

from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.runtime.show import prepare
from vivis.runtime.mouth_coordination import configure,MouthCoordination


class MouthCoordinationTests(unittest.TestCase):
    def fixture(self,frames=60):
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json');profile=robot.profile('00012')
        ids=profile['diagnostic_command_ids'];a=np.full((frames,len(ids)),2047.)
        profile,ids,a=prepare(robot.tracking('right','unused'),profile,ids,a,mode='face')
        configure(robot,profile,'on')
        return robot,profile,ids,a

    def coordinator(self):
        _,p,ids,a=self.fixture();return MouthCoordination(p,ids,a,60),ids,a

    def sample(self,c,stamp,jaw=2047,forward=2047,tongue=2047,lateral=2047):
        for sid,value in {31:jaw,35:forward,29:tongue,36:lateral}.items():c.observe(sid,value,stamp)

    def send(self,c,target,ids,index,now,finishing=False):
        out=c.apply(target,index,now,finishing)
        c.sent({sid:int(round(out[j])) for j,sid in enumerate(ids)})
        return out

    def test_clearance_requires_two_distinct_actual_samples_not_elapsed_time_or_commands(self):
        c,ids,a=self.coordinator();self.sample(c,0);self.sample(c,.01)
        target=a[0].copy();target[ids.index(35)]=2250
        out=self.send(c,target,ids,0,.02)
        self.assertEqual(out[ids.index(35)],2047);self.assertEqual(out[ids.index(31)],1648)
        self.sample(c,.03,jaw=1648)
        for tick in (.04,.05,.06):
            # Reusing a timestamp is not a second encoder observation.
            self.sample(c,.03,jaw=1648)
            self.assertEqual(self.send(c,target,ids,0,tick)[ids.index(35)],2047)
        self.sample(c,.07,jaw=1648)
        self.assertEqual(self.send(c,target,ids,0,.08)[ids.index(35)],2250)

    def test_withdrawal_is_confirmed_after_neutral_command_before_jaw_closure(self):
        c,ids,a=self.coordinator();self.sample(c,0,jaw=1648);self.sample(c,.01,jaw=1648)
        target=a[0].copy();target[ids.index(35)]=2250
        self.send(c,target,ids,0,.02);self.sample(c,.03,jaw=1648,forward=2250)
        out=self.send(c,a[0],ids,0,.04)
        self.assertEqual(out[ids.index(35)],2047);self.assertEqual(out[ids.index(31)],1648)
        # Old neutral observations cannot clear an outstanding movement.
        self.assertEqual(self.send(c,a[0],ids,0,.05)[ids.index(31)],1648)
        self.sample(c,.06,jaw=1648)
        self.assertEqual(self.send(c,a[0],ids,0,.07)[ids.index(31)],1648)
        self.sample(c,.08,jaw=1648)
        self.assertEqual(self.send(c,a[0],ids,0,.09)[ids.index(31)],2047)

    def test_full_tongue_and_lateral_require_their_own_opening_and_shared_jaw_uses_max(self):
        c,ids,a=self.coordinator();self.sample(c,0,jaw=1648);self.sample(c,.01,jaw=1648)
        target=a[0].copy();target[ids.index(29)]=1147;target[ids.index(36)]=2267
        out=self.send(c,target,ids,0,.02)
        self.assertEqual(out[ids.index(31)],1547)
        self.assertEqual(out[ids.index(29)],2047)
        self.assertEqual(out[ids.index(36)],2267)
        self.sample(c,.03,jaw=1547);self.sample(c,.04,jaw=1547)
        self.assertEqual(self.send(c,target,ids,0,.05)[ids.index(29)],1147)

    def test_stale_feedback_and_verified_clearance_loss_stop_instead_of_advancing(self):
        c,ids,a=self.coordinator();self.sample(c,0)
        with self.assertRaisesRegex(RuntimeError,'stale encoder'):c.apply(a[0],0,.21)
        c,ids,a=self.coordinator();self.sample(c,0,jaw=1648);self.sample(c,.01,jaw=1648)
        target=a[0].copy();target[ids.index(35)]=2250;self.send(c,target,ids,0,.02)
        self.sample(c,.03,jaw=1800,forward=2250)
        with self.assertRaisesRegex(RuntimeError,'clearance lost'):c.apply(target,0,.04)

    def test_stuck_opening_times_out_despite_fresh_communication(self):
        c,ids,a=self.coordinator();target=a[0].copy();target[ids.index(35)]=2250
        with self.assertRaisesRegex(RuntimeError,'opening timeout'):
            for tick in range(40):
                now=tick/10;self.sample(c,now);self.send(c,target,ids,0,now)
        _,p,ids,a=self.fixture();a[10:20,ids.index(35)]=2250
        c=MouthCoordination(p,ids,a,60)
        with self.assertRaisesRegex(RuntimeError,'opening timeout'):
            for tick in range(40):
                now=tick/10;self.sample(c,now);self.send(c,a[0],ids,0,now)

    def test_lookahead_matches_independent_window_minimum_and_other_columns_stay_exact(self):
        _,p,ids,a=self.fixture();a[30:40,ids.index(35)]=2250
        a[45:50,ids.index(29)]=1147;c=MouthCoordination(p,ids,a,60)
        for index in range(len(a)):
            needed=[]
            for j in range(max(0,index-9),min(len(a),index+28)):
                for rule in c.rules:
                    if abs(a[j,ids.index(rule['id'])]-2047)>10:needed.append(rule['opening_position'])
            self.assertEqual(c.required[index],min(needed,default=np.inf))
        self.sample(c,0);self.sample(c,.01)
        target=a[0].copy();target[ids.index(12)]=2200;before=target.copy()
        out=c.apply(target,3,.02)
        for j,sid in enumerate(ids):
            if sid not in c.owned:self.assertEqual(out[j],target[j])
        np.testing.assert_array_equal(target,before)

    def test_default_off_explicit_off_and_unsupported_robot_fail_before_device_open(self):
        from vivis.runtime.developer import run_example
        path=ROOT/'configs/robots/mojia2/robot.json'
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('hardware opened')):
            for options,enabled in [([],False),(['--mouth-coordination','off'],False),(['--mouth-coordination','on'],True)]:
                with redirect_stdout(io.StringIO()) as output:
                    run_example('face',['--robot',str(path),'--work','00012','--check',*options])
                self.assertEqual(json.loads(output.getvalue())['mouth_coordination']['enabled'],enabled)
            with self.assertRaisesRegex(ValueError,'no reviewed'):
                with redirect_stdout(io.StringIO()):run_example('face',['--work','0001','--mouth-coordination','on','--check'])

    def test_invalid_inventory_clearance_and_nonretracted_first_frame_are_rejected(self):
        _,p,ids,a=self.fixture()
        for error in ('ownership','clearance','start','provenance'):
            profile=copy.deepcopy(p);values=a.copy()
            if error=='ownership':profile['gaze_owner_ids']=[35]
            elif error=='clearance':profile['mouth_coordination']['rules'][0]['opening_position']=1000
            elif error=='provenance':profile['mouth_coordination']['calibration_sha256']='another-head'
            else:values[0,ids.index(35)]=2200
            with self.assertRaises(ValueError):MouthCoordination(profile,ids,values,60)

    def test_finish_requires_actual_jaw_settle_and_late_samples_cannot_reopen_a_gate(self):
        c,ids,a=self.coordinator();self.sample(c,0,jaw=1648);self.sample(c,.01,jaw=1648)
        self.send(c,a[0],ids,0,.02,True)
        self.assertFalse(c.finished(.03))
        self.sample(c,.04);self.assertFalse(c.finished(.05))
        self.sample(c,.06);self.assertTrue(c.finished(.07))
        self.sample(c,.02,jaw=1648,forward=2250)
        self.assertEqual(c.samples[31][0],2047);self.assertTrue(c.finished(.08))

    def test_neutral_start_accepts_logged11_count_residual_but_rejects_outside_arrival_or_device_corridor(self):
        c,ids,a=self.coordinator();self.sample(c,0,forward=2058,lateral=2048)
        c.validate_start()
        self.assertEqual(c.report()['neutral_arrival_tolerance_counts']['35'],20)
        self.assertEqual(c.report()['jaw_clearance_tolerance_counts'],10)
        self.sample(c,.01,forward=2068)
        with self.assertRaisesRegex(RuntimeError,'ID35: position=2068.*arrival_tolerance=20'):c.validate_start()
        # Tongue2051 is within20of2047 but OUTSIDE its actual upper limit2050.
        self.sample(c,.02,forward=2047,tongue=2051)
        with self.assertRaisesRegex(RuntimeError,'ID29'):c.validate_start()

    def test_neutral_tolerance_does_not_relax_active_jaw_clearance_or_two_sample_admission(self):
        c,ids,a=self.coordinator();self.sample(c,0,forward=2058);c.validate_start()
        target=a[0].copy();target[ids.index(35)]=2250
        self.sample(c,.01,jaw=1663);self.sample(c,.02,jaw=1663)
        self.assertEqual(self.send(c,target,ids,0,.03)[ids.index(35)],2047)
        self.sample(c,.04,jaw=1658)
        self.assertEqual(self.send(c,target,ids,0,.05)[ids.index(35)],2047)
        self.sample(c,.06,jaw=1658)
        self.assertEqual(self.send(c,target,ids,0,.07)[ids.index(35)],2250)

    def test_return_with_logged_residual_still_requires_two_new_neutral_observations(self):
        c,ids,a=self.coordinator();self.sample(c,0,jaw=1648);self.sample(c,.01,jaw=1648)
        target=a[0].copy();target[ids.index(35)]=2250;self.send(c,target,ids,0,.02)
        self.sample(c,.03,jaw=1648,forward=2250)
        self.send(c,a[0],ids,0,.04,True)
        self.sample(c,.05,jaw=1648,forward=2058)
        self.assertEqual(self.send(c,a[0],ids,0,.06,True)[ids.index(31)],1648)
        self.sample(c,.07,jaw=1648,forward=2058)
        self.assertEqual(self.send(c,a[0],ids,0,.08,True)[ids.index(31)],2047)
        self.sample(c,.09,forward=2058);self.assertFalse(c.finished(.10))
        self.sample(c,.11,forward=2058);self.assertTrue(c.finished(.12))

    def playback(self,enabled=True,stop_on_forward=False,stuck_finish=False,neutral_residual=0):
        from vivis.runtime.playback import play
        _,p,ids,a=self.fixture(36);p['mouth_coordination']['enabled']=enabled
        a[7:24,ids.index(35)]=2250
        if stuck_finish:p['mouth_coordination']['finish_timeout_s']=.1
        motors={m['id']:m for m in p['motors']};position={sid:2047 for sid in ids}
        position[35]+=neutral_residual
        voltage={sid:(m['min_voltage_raw']+m['max_voltage_raw'])//2 for sid,m in motors.items()}
        bus=Mock();history=[];extended=[False];clock=Mock();clock.fault=None;clock.duration=.6;clock.board_reference_stats=None;epoch=[0.]
        bus.last_transmitted_ids=ids;bus.goal_axes_sent=0;bus.goal_axes_suppressed=0;bus.goal_packets_sent=0
        bus.read_requests=0;bus.corrupt_responses=[];bus.read_failures=[];bus.servo_status_notifications=[];bus.last_sdk_response=None
        clock.start.side_effect=lambda:epoch.__setitem__(0,time.monotonic())
        clock.time.side_effect=lambda:time.monotonic()-epoch[0]
        bus.snapshot.side_effect=lambda sid:dict(id=sid,model_raw=motors[sid]['model_raw_expected'],mode=0,torque_enable=1,
            configured_min=motors[sid]['device_min'],configured_max=motors[sid]['device_max'],
            position_raw=position[sid],temperature_c=25,load_raw=0,status_register=0,voltage_raw=voltage[sid])
        bus.feedback.side_effect=lambda sid:dict(position=position[sid],temperature_c=25,load_raw=0,status_register=0,voltage_raw=voltage[sid])
        def read(sid,address,count):
            return {56:int(position[sid]).to_bytes(2,'little'),60:b'\0\0',62:bytes([voltage[sid],25]),65:b'\0'}[address]
        bus.read.side_effect=read
        with tempfile.TemporaryDirectory() as folder:
            stop=Path(folder)/'STOP';log=Path(folder)/'log.json'
            def goals(values,speeds):
                history.append(dict(values))
                old_jaw=position[31];position.update(values)
                if values[35]==2047:position[35]+=neutral_residual
                if values[35]>2057:extended[0]=True
                if stuck_finish and extended[0] and values[31]>1658:position[31]=old_jaw
                if stop_on_forward and values[35]>2057:stop.touch()
            bus.goals.side_effect=goals
            with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus),\
                    patch('vivis.runtime.playback.AudioClock',return_value=clock):
                if stop_on_forward or stuck_finish:
                    with self.assertRaisesRegex(RuntimeError,'Operator stop' if stop_on_forward else 'finish timeout'):
                        play(p,ids,a,60,'fake',log,stop)
                    result=json.loads(log.read_text())
                else:result=play(p,ids,a,60,'fake',log,stop)
        return result,history

    def test_actual_playback_accepts11_count_neutral_residual_at_start_and_finish(self):
        result,history=self.playback(neutral_residual=11)
        self.assertTrue(result['completed'])
        self.assertEqual(next(s for s in result['preflight_snapshots'] if s['id']==35)['position_raw'],2058)
        self.assertEqual(history[-1][35],2047)
        self.assertEqual(result['mouth_coordination']['neutral_arrival_tolerance_counts']['35'],20)
        self.assertEqual(result['mouth_coordination']['jaw_clearance_tolerance_counts'],10)

    def test_real_playback_direct_group_obeys_gate_and_finishes_without_extending_audio(self):
        result,history=self.playback()
        self.assertTrue(result['completed']);self.assertTrue(result['mouth_coordination']['enabled'])
        self.assertEqual(history[-1][31],2047);self.assertEqual(history[-1][35],2047)
        self.assertIn(35,result['direct_position_ids'])
        self.assertEqual(result['audio_seconds_at_stop'],.6)
        for event in result['events']:
            if event['goals'][35]>2057:
                self.assertLessEqual(event['mouth_coordination']['jaw_feedback'],1658)

    def test_off_preserves_direct_targets_and_stop_never_runs_automatic_withdrawal(self):
        result,_=self.playback(False)
        self.assertNotIn('mouth_coordination',result)
        self.assertTrue(any(e['goals'][35]==2250 and e['goals'][31]==2047 for e in result['events']))
        result,history=self.playback(stop_on_forward=True)
        self.assertFalse(result['completed']);self.assertTrue(result['operator_cancelled'])
        self.assertGreater(history[-1][35],2057)
        self.assertLessEqual(history[-1][31],1658)

    def test_unfinished_mechanical_settle_fails_in_bounded_time(self):
        result,_=self.playback(stuck_finish=True)
        self.assertFalse(result['completed']);self.assertIn('finish timeout',result['error'])


if __name__=='__main__':unittest.main()
