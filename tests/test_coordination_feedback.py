"""Coordination keeps real feedback fresh across preparation and DAC preroll."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from vivis.hardware.feetech.protocol import ReadTimeout
from vivis.runtime.playback import play
import test_mouth_coordination


class CoordinationFeedbackTests(unittest.TestCase):
    def playback(self,preroll=.24,gc_delay=.35,read_cost=.0006,missing_jaw=False,cancel=False,start_delay=0):
        _,profile,ids,trajectory=test_mouth_coordination.MouthCoordinationTests().fixture(36)
        trajectory[9:24,ids.index(35)]=2250
        motors={m['id']:m for m in profile['motors']}
        position={sid:2047 for sid in ids};now=[0.];epoch=[None];commands=[];reads=[]
        voltage={sid:(motors[sid]['min_voltage_raw']+motors[sid]['max_voltage_raw'])//2 for sid in ids}
        def advance(seconds):now[0]+=seconds
        def stopped():return cancel and epoch[0] is not None and now[0]>=epoch[0]-.12
        event=SimpleNamespace(is_set=stopped,set=lambda:None,wait=advance)
        timer=SimpleNamespace(monotonic=lambda:now[0],sleep=advance)
        def audio_start():epoch[0]=now[0]+preroll;advance(start_delay)
        clock=SimpleNamespace(duration=.6,fault=None,board_reference_stats=None,
            start=audio_start,time=lambda:now[0]-epoch[0],close=Mock())
        bus=Mock();bus.last_transmitted_ids=ids;bus.goal_axes_sent=0;bus.goal_axes_suppressed=0;bus.goal_packets_sent=0
        bus.read_requests=0;bus.corrupt_responses=[];bus.read_failures=[];bus.servo_status_notifications=[];bus.last_sdk_response=None
        def state(sid):
            return dict(position=position[sid],temperature_c=25,load_raw=0,status_register=0,voltage_raw=voltage[sid])
        def snapshot(sid):
            advance(.004)
            return dict(id=sid,model_raw=motors[sid]['model_raw_expected'],mode=0,torque_enable=1,
                configured_min=motors[sid]['device_min'],configured_max=motors[sid]['device_max'],
                position_raw=position[sid],**{k:v for k,v in state(sid).items() if k!='position'})
        def feedback(sid):advance(read_cost*4);return state(sid)
        def read(sid,address,count):
            advance(read_cost);reads.append((now[0],sid,address))
            if missing_jaw and sid==31 and epoch[0] is not None and now[0]-epoch[0]>=.1:
                advance(.003);raise ReadTimeout('injected missing jaw feedback')
            return {56:int(position[sid]).to_bytes(2,'little'),60:b'\0\0',62:bytes([voltage[sid],25]),65:b'\0'}[address]
        def goals(values,speeds):
            commands.append((now[0],dict(values)));position.update(values);advance(.001)
        bus.snapshot.side_effect=snapshot;bus.feedback.side_effect=feedback;bus.read.side_effect=read;bus.goals.side_effect=goals
        collector=SimpleNamespace(isenabled=lambda:True,collect=lambda:advance(gc_delay),disable=lambda:None,enable=lambda:None)
        with tempfile.TemporaryDirectory() as folder,patch('vivis.runtime.playback.time',timer),\
                patch('vivis.runtime.feedback.time',timer),patch('vivis.runtime.playback.gc',collector),\
                patch('vivis.runtime.playback.threading',SimpleNamespace(Event=lambda:event)),\
                patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus),\
                patch('vivis.runtime.playback.AudioClock',return_value=clock):
            path=Path(folder)/'playback.json';error=None
            try:result=play(profile,ids,trajectory,60,'fake',path,Path(folder)/'STOP')
            except RuntimeError as exc:error=exc;result=json.loads(path.read_text())
        return result,error,commands,reads

    def test_slow_preparation_and_240ms_dac_preroll_refresh_actual_feedback(self):
        result,error,commands,reads=self.playback()
        self.assertIsNone(error)
        self.assertTrue(result['completed'])
        self.assertGreaterEqual(result['coordination_startup_feedback']['completed_samples'],26)
        self.assertGreater(result['preroll_feedback_samples'],0)
        self.assertLessEqual(max(result['first_coordination_feedback_ages_s'].values()),.2)
        self.assertTrue(commands);self.assertTrue(reads)
        self.assertEqual(result['mouth_coordination']['ticks'],len(result['events']))

    def test_no_dac_preroll_still_refreshes_after_slow_preparation(self):
        result,error,_,_=self.playback(preroll=0)
        self.assertIsNone(error);self.assertTrue(result['completed'])
        self.assertLessEqual(max(result['first_coordination_feedback_ages_s'].values()),.2)

    def test_blocking_audio_start_gets_real_samples_before_first_song_command(self):
        result,error,commands,_=self.playback(preroll=0,start_delay=.24)
        self.assertIsNone(error);self.assertTrue(result['completed'])
        self.assertGreaterEqual(result['audio_start_duration_s'],.24)
        self.assertGreaterEqual(result['coordination_audio_start_feedback']['completed_samples'],4)
        self.assertLessEqual(max(result['first_coordination_feedback_ages_s'].values()),.2)
        self.assertTrue(commands)

    def test_slow_split_reads_keep_every_coordination_axis_inside_unchanged_deadline(self):
        result,error,_,_=self.playback(read_cost=.0025)
        self.assertIsNone(error);self.assertTrue(result['completed'])
        self.assertEqual(result['runtime_feedback_schedule']['axis_feedback_max_age_s'],
                         {'29':.2,'31':.2,'35':.2,'36':.2})
        self.assertEqual(result['mouth_coordination']['feedback_max_age_s'],.2)

    def test_missing_jaw_still_expires_at_200ms_without_sending_new_targets(self):
        result,error,commands,_=self.playback(missing_jaw=True)
        self.assertIsNotNone(error);self.assertIn('stale encoder feedback',str(error))
        failure=result['mouth_coordination']['feedback_expiry']
        self.assertGreater(failure['ages_s']['31'],.2)
        self.assertLess(failure['ages_s']['31'],.3)
        self.assertGreater(result.get('feedback_command_holds',0),0)
        self.assertLessEqual(commands[-1][0],failure['checked_monotonic'])
        self.assertFalse(result['completed'])

    def test_operator_cancel_during_preroll_does_not_start_song_motion(self):
        result,error,commands,_=self.playback(cancel=True)
        self.assertIsNotNone(error);self.assertIn('Operator stop',str(error))
        self.assertTrue(result['operator_cancelled']);self.assertFalse(result['events'])
        self.assertFalse(commands)


if __name__=='__main__':unittest.main()
