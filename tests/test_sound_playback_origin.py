"""Speaker DAC provenance, missing loopback and body-specific acoustic motion."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import numpy as np

from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.interaction.sound_attention import PlaybackDirectionGuard,configuration,bearing,SideSpeechGate,NoFaceSpeechGate
from vivis.interaction.standby import StandbyGaze,plan
from vivis.speech.realtime_audio import VoiceBuffer


class LocalPlaybackTests(unittest.TestCase):
    def packet(self,stamp=10.,sequence=1):
        return dict(updated_monotonic=stamp,frame_valid=True,sector=6,sequence=sequence,generation=1)

    def test_queued_finished_or_mouth_buffered_audio_is_not_yet_playing(self):
        player=VoiceBuffer();player.add('answer',np.full(480,2000,dtype='<i2').tobytes());player.finish('answer')
        self.assertEqual(player.playback_intervals(),())
        player.mouth=Mock();player.mouth.ready.return_value=False
        self.assertFalse(player.render(960,10.).any());self.assertEqual(player.playback_intervals(),())
        player.mouth.ready.return_value=True
        self.assertTrue(player.render(960,11.).any())
        np.testing.assert_allclose(player.playback_intervals(),[(11.,11.02)])
        player.render(960,12.)
        self.assertEqual(len(player.playback_intervals()),1)  # An idle callback isn't speech.

    def test_paused_audio_does_not_keep_playing_and_history_is_bounded(self):
        player=VoiceBuffer(fade_ms=0)
        for i in range(40):
            player.add('answer',np.full(480,2000,dtype='<i2').tobytes());player.render(960,float(i))
        self.assertEqual(len(player.playback_intervals()),32)
        player.add('answer',np.full(480,2000,dtype='<i2').tobytes());player.pause('answer')
        before=player.playback_intervals();self.assertFalse(player.render(960,50.).any())
        self.assertEqual(player.playback_intervals(),before)

    def test_local_dac_blocks_speaker06_with_zero_loopback_then_allows_new_human06(self):
        guard=PlaybackDirectionGuard(.001);packet=self.packet();spans=((10.,10.5),)
        self.assertIsNone(guard.filter(packet,dict(reference_rms=0.),10.1,playback_intervals=spans))
        self.assertTrue(guard.last_playback_active)
        self.assertIsNone(guard.filter(packet,dict(reference_rms=0.),12.,playback_intervals=spans))
        self.assertFalse(guard.last_playback_active)
        human=self.packet(12.,2)
        self.assertIs(guard.filter(human,dict(reference_rms=0.),12.,playback_intervals=spans),human)

    def test_delayed_packet_and_delayed_microphone_use_actual_dac_time(self):
        spans=((10.,10.5),);guard=PlaybackDirectionGuard(.001)
        self.assertIsNone(guard.filter(self.packet(10.2),dict(reference_rms=0.),11.,playback_intervals=spans))
        self.assertFalse(guard.last_playback_active)
        guard.filter(None,dict(reference_rms=0.),11.,playback_intervals=spans,capture_stamp=10.3)
        self.assertTrue(guard.last_playback_active)
        human=self.packet(11.,3)
        self.assertIs(guard.filter(human,dict(reference_rms=0.),11.,playback_intervals=spans),human)

    def test_old_clean_direction_cannot_start_motion_while_local_output_is_active(self):
        c=configuration();side=SideSpeechGate(c,lambda _:True);seek=NoFaceSpeechGate(c,lambda _:True)
        guard=PlaybackDirectionGuard(.001);packet=self.packet(9.)
        self.assertIs(guard.filter(packet,dict(reference_rms=0.),9.),packet)
        for i in range(6):
            now=10.+i*.02
            self.assertIs(guard.filter(packet,dict(reference_rms=0.),now,playback_intervals=((10.,10.5),)),packet)
            metrics=dict(reference_rms=0.,clean_rms=.02,local_playback_active=guard.last_playback_active)
            direction=dict(packet,updated_monotonic=now)
            feedback=dict(updated_monotonic=now,phase='idle',single_face=True,settled=True,owner='owner',main_bearing_deg=0.)
            self.assertEqual(side.observe(now,b'voice',metrics,direction,feedback,available=True,now=now),(False,None))
            feedback.update(visual_fresh=True,face_count=0)
            self.assertIsNone(seek.observe(now,b'voice',metrics,direction,feedback,available=True,now=now))
        self.assertEqual(seek.diagnostic['reason'],'robot_playback_overlap')


class AcousticMotionSignTests(unittest.TestCase):
    def gaze(self,body):
        robot=Robot(ROOT/f'configs/robots/{body}/robot.json')
        profile,ids,_,mapper,source,trajectory=plan(robot,json.loads((ROOT/'configs/interaction/interaction.json').read_text()),1.)
        source.acoustic_path=Path('/unused/sound_attention.json')
        receiver=SimpleNamespace(max_age=.3,event=None,poll=lambda now:receiver.event)
        mailbox=SimpleNamespace(latest=None,start=lambda:mailbox,submit=Mock(),close=lambda:None)
        with patch('vivis.interaction.sound_attention.Mailbox',return_value=mailbox):
            gaze=StandbyGaze(source.tracking,profile,ids,receiver,source)
        self.addCleanup(gaze.finish,True,None)
        return robot,gaze.acoustic,mapper,ids

    def test_mojia2_turns_both_ways_without_relabeling_measured_sectors(self):
        robot,motion,mapper,ids=self.gaze('mojia2')
        c=configuration(mount=robot.definition['reception']['sound_direction_mount'])
        self.assertEqual(bearing(0,c),90);self.assertEqual(bearing(6,c),-90)
        self.assertEqual(motion.horizontal_sign,-1)
        for sector,sign in ((0,-1),(6,1)):
            with self.subTest(sector=sector):
                motion.start(dict(id=str(sector),action='seek',bearing_deg=bearing(sector,c),heard_monotonic=10.),mapper.neutral,10.)
                self.assertEqual(np.sign(motion.goal[32]-2047),sign)
                for sid,axis in motion.axes.items():
                    if axis.get('coordinate')=='x':
                        endpoint=axis['positive'] if sign>0 else axis['negative']
                        self.assertEqual(np.sign(motion.goal[sid]-axis['neutral']),np.sign(endpoint-axis['neutral']))
                    elif sid!=32:self.assertEqual(motion.goal[sid],mapper.neutral[ids.index(sid)])

    def test_motor_feedback_uses_inverse_mapping_and_other_bodies_keep_direction(self):
        _,motion,mapper,ids=self.gaze('mojia2');current=mapper.neutral.copy()
        current[ids.index(32)]=motion.yaw_goal(10.)
        _,status=motion.step(None,current,dict(timestamp_monotonic=10.,target=dict(x=0.,y=0.)),10.)
        self.assertAlmostEqual(status['main_bearing_deg'],10.)
        _,status=motion.step(None,current,dict(timestamp_monotonic=10.1,target=dict(x=.5,y=0.)),10.1)
        self.assertAlmostEqual(status['main_bearing_deg'],10.-.5*motion.c['camera_half_fov_deg'])
        for body in ('xiaoshuai','mojia'):
            _,other,_,_=self.gaze(body)
            self.assertEqual(other.horizontal_sign,1);self.assertGreater(other.yaw_goal(10.),2047)


if __name__=='__main__':unittest.main()
