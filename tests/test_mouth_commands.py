"""Optional song-only direct mouth goals; hardware speed and ownership stay fixed."""
import copy,io,json,tempfile,time,unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from vivis.runtime.robot import Robot
from vivis.runtime.show import prepare
from vivis.runtime.playback import play
import test_runtime


class MouthCommandTests(unittest.TestCase):
    def test_xiaoshuai_default_and_legacy_direct_cli_cover_all_mouth_axes(self):
        from vivis.paths import ROOT
        from vivis.runtime.developer import run_example
        path=ROOT/'configs/robots/xiaoshuai/robot.json'
        expected=[10,11,12,13,15,25,26,27,28,30,31]
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('serial opened')), \
             patch('vivis.runtime.developer.subprocess.Popen',side_effect=AssertionError('camera started')):
            for mode in ('face','eyes','eyes-neck'):
                for options in ([],['--mouth-command-mode','lips-direct'],['--mouth-command-mode','limited']):
                    with redirect_stdout(io.StringIO()) as output:
                        run_example(mode,['--robot',str(path),'--work','0001','--check',*options])
                    report=json.loads(output.getvalue())
                    self.assertEqual(report['direct_position_ids'],[] if options[-1:]==['limited'] else expected)
                    self.assertFalse(set(report['direct_position_ids'])&set(report['gaze_owner_ids']))

    def test_xiaoshuai_song_follow_and_standby_share_direct_group(self):
        from vivis.paths import ROOT
        from vivis.motion.mapping import read_json
        from vivis.interaction.follow import plan as follow
        from vivis.interaction.singing import plan as song
        from vivis.interaction.standby import plan as standby
        robot=Robot(ROOT/'configs/robots/xiaoshuai/robot.json')
        settings=read_json(ROOT/'configs/interaction/expression_follow.json');settings['tracking_enabled']=True
        profiles=[follow(robot,settings,1.)['profile'],
                  song(robot,'0001','eyes-neck',read_json(ROOT/'configs/interaction/p0.json'))['profile'],
                  standby(robot,read_json(ROOT/'configs/interaction/standby.json'),1.)[0]]
        for profile in profiles:
            self.assertEqual(len(profile['direct_position_ids']),11)
            self.assertEqual(profile['direct_position_ids'],profile['mouth_motion_ids'])
            self.assertFalse(set(profile['direct_position_ids'])&set(profile['gaze_owner_ids']))
            self.assertFalse({9,24}&set(profile['diagnostic_command_ids']))

    def test_all_mouth_direct_keeps_initial_approach_and_rejects_partial_group(self):
        profile,bus,clock=self.fixture(True)
        profile.update(direct_mouth_scope='all',round_lip_motion_ids=[])
        trajectory=np.full((9,2),2250.);trajectory[0]=2100.
        with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus), \
             patch('vivis.runtime.playback.AudioClock',return_value=clock):
            result=play(profile,[2,12],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
        self.assertGreater(result['initial_approach_commands'],1)
        for event in result['events']:
            self.assertEqual(event['goals'][12],round(trajectory[event['frame'],1]))
        for invalid in ('partial','scope'):
            p=copy.deepcopy(profile)
            if invalid=='partial':p['mouth_motion_ids']=[2,12]
            else:p['direct_mouth_scope']='unknown'
            with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus') as hardware:
                with self.assertRaises(ValueError):
                    play(p,[2,12],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
                hardware.assert_not_called()

    def test_mode_changes_delivery_only_and_derives_all_mouth_axes_from_calibration(self):
        robot=Robot();config=robot.tracking();profile=robot.profile('wz2');before=copy.deepcopy(profile)
        ids=profile['diagnostic_command_ids'];positions=np.full((3,len(ids)),2047.)
        positions[:,ids.index(31)]=1900.
        limited,monitored,a=prepare(config,profile,ids,positions,True,1.,robot.telemetry(),'face')
        direct,other,b=prepare(config,profile,ids,positions,True,1.,robot.telemetry(),'face','lips-direct')
        self.assertEqual(monitored,other);np.testing.assert_array_equal(a,b)
        self.assertEqual(profile,before)
        self.assertEqual(limited['direct_position_ids'],[])
        self.assertEqual(direct['direct_position_ids'],[10,11,12,13,15,25,26,27,28,30,31])
        self.assertEqual(profile['jaw_open_motion_ids'],[31])
        self.assertEqual(direct['motors'],limited['motors'])
        self.assertTrue(all(m['max_speed_counts_s']==1200 for m in direct['motors'] if m['id'] in direct['direct_position_ids']))
        with self.assertRaises(ValueError):prepare(config,profile,ids,positions,mode='face',mouth_command_mode='invalid')

    def test_cli_offline_checks_propagate_mode_in_all_three_examples(self):
        from vivis.runtime.developer import run_example
        with patch('vivis.hardware.feetech.sdk.OfficialSDKBus',side_effect=AssertionError('serial opened')), \
             patch('vivis.runtime.developer.subprocess.Popen',side_effect=AssertionError('camera started')):
            for mode in ('face','eyes','eyes-neck'):
                with redirect_stdout(io.StringIO()) as output:
                    run_example(mode,['--check','--work','wz2','--mouth-command-mode','lips-direct'])
                report=json.loads(output.getvalue())
                self.assertEqual(report['mouth_command_mode'],'lips-direct')
                self.assertEqual(len(report['direct_position_ids']),11)
                self.assertFalse(set(report['direct_position_ids'])&set(report['gaze_owner_ids']))

    def fixture(self,direct=False):
        profile,bus,clock=test_runtime.PlaybackTests().fixture()
        mouth=copy.deepcopy(profile['motors'][0]);mouth.update(id=12,max_speed_counts_s=1200)
        profile['motors'].append(mouth)
        profile.update(mouth_motion_ids=[12],round_lip_motion_ids=[12],direct_position_ids=[12] if direct else [],
                       mouth_command_mode='lips-direct' if direct else 'limited')
        positions={2:2047,12:2047}
        bus.snapshot.side_effect=lambda sid:dict(model_raw=123,mode=0,torque_enable=1,configured_min=0,
            configured_max=4095,position_raw=positions[sid],temperature_c=25,load_raw=0,status_register=0)
        bus.feedback.side_effect=lambda sid:dict(position=positions[sid],temperature_c=25,load_raw=0,status_register=0)
        bus.goals.side_effect=lambda goals,speeds:positions.update(goals)
        clock.duration=.15
        return profile,bus,clock

    def test_direct_song_goal_is_not_preclipped_and_hardware_speed_stays_1200(self):
        outputs={}
        for direct in (False,True):
            profile,bus,clock=self.fixture(direct)
            trajectory=np.full((9,2),2250.);trajectory[0]=2047.
            # This checks target delivery and speed, not OS scheduling. Advance
            # this playback's clock with the fake audio so a busy test runner
            # cannot masquerade as a blocked device. Real watchdog behavior is
            # covered separately by the injected120ms feedback-rescue test.
            elapsed=[0.]
            def audio_time():
                value=elapsed[0];elapsed[0]+=1/60;return value
            timer=SimpleNamespace(monotonic=lambda:elapsed[0],sleep=lambda seconds:None)
            clock.start.side_effect=None;clock.time.side_effect=audio_time
            with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus), \
                 patch('vivis.runtime.playback.AudioClock',return_value=clock), \
                 patch('vivis.runtime.playback.time',timer):
                result=play(profile,[2,12],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
            self.assertTrue(result['completed'])
            first=next(e for e in result['events'] if e['frame']>0)
            outputs[direct]=first['goals'][12]
            for e in result['events']:
                if direct:self.assertEqual(e['goals'][12],round(trajectory[e['frame'],1]))
            for a,b in zip(result['events'],result['events'][1:]):
                self.assertLessEqual(abs(b['goals'][2]-a['goals'][2]),300*(b['sent_monotonic']-a['sent_monotonic'])+1.)
            for call in bus.goals.call_args_list:self.assertEqual(call.args[1][12],1200)
        self.assertEqual(outputs[True],2250)
        self.assertLess(outputs[False],2250)

    def test_direct_mode_keeps_initial_approach_and_rejects_bad_ownership_or_limits(self):
        profile,bus,clock=self.fixture(True);trajectory=np.full((9,2),2250.);trajectory[0]=2100.
        with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus), \
             patch('vivis.runtime.playback.AudioClock',return_value=clock):
            result=play(profile,[2,12],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
        self.assertGreater(result['initial_approach_commands'],1)
        calls=bus.goals.call_args_list[:result['initial_approach_commands']]
        self.assertTrue(all(call.args[0][12]<=2100 for call in calls))
        for bad in ('ownership','limit','tracked','mode','group'):
            profile,_,_=self.fixture(True);trajectory=np.full((3,2),2047.)
            if bad=='ownership':profile['direct_position_ids']=[2]
            elif bad=='tracked':profile['gaze_owner_ids']=[12]
            elif bad=='mode':profile['mouth_command_mode']='limited'
            elif bad=='group':profile['round_lip_motion_ids']=[2]
            else:trajectory[1,1]=2301.
            with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus') as hardware, \
                 patch('vivis.runtime.playback.AudioClock') as audio:
                with self.assertRaises(ValueError):play(profile,[2,12],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
                hardware.assert_not_called();audio.assert_not_called()

    def test_forward_scope_sends_id35_direct_with_hardware_speed_and_bounded_approach(self):
        profile,bus,clock=self.fixture(True)
        forward=copy.deepcopy(profile['motors'][-1]);forward.update(id=35,max_speed_counts_s=1200)
        profile['motors'].append(forward)
        profile.update(mouth_motion_ids=[12,35],direct_mouth_scope='round-lip-jaw-forward',
                       jaw_forward_motion_ids=[35],direct_position_ids=[12,35])
        snapshot=bus.snapshot.side_effect;feedback=bus.feedback.side_effect;goals=bus.goals.side_effect
        position={35:2047}
        bus.snapshot.side_effect=lambda sid:({**snapshot(12),'position_raw':position[35]} if sid==35 else snapshot(sid))
        bus.feedback.side_effect=lambda sid:({**feedback(12),'position':position[35]} if sid==35 else feedback(sid))
        def send(targets,speeds):
            goals(targets,speeds);position[35]=targets[35]
        bus.goals.side_effect=send
        trajectory=np.full((9,3),2250.);trajectory[0]=[2047,2047,2100]
        with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus), \
             patch('vivis.runtime.playback.AudioClock',return_value=clock):
            result=play(profile,[2,12,35],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
        self.assertTrue(result['completed']);self.assertGreater(result['initial_approach_commands'],1)
        for event in result['events']:
            self.assertEqual(event['goals'][35],round(trajectory[event['frame'],2]))
        initial=bus.goals.call_args_list[:result['initial_approach_commands']]
        self.assertTrue(all(call.args[0][35]<=2100 for call in initial))
        for call in bus.goals.call_args_list:self.assertEqual(call.args[1][35],1200)

    def test_mojia2_direct_scope_does_not_include_tongue_and_old_heads_are_unchanged(self):
        from vivis.paths import ROOT
        from vivis.motion.mapping import direct_mouth_ids
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json');profile=robot.motion_profile()
        self.assertEqual(profile['jaw_forward_motion_ids'],[31,35])
        # The12.3 MouthFunnel calibration adds effective travel on11/26.
        self.assertEqual(direct_mouth_ids(profile),[10,11,12,13,15,25,26,27,28,30,31,35])
        self.assertFalse({29,36}&set(direct_mouth_ids(profile)))
        original=Robot().motion_profile()
        self.assertEqual(original['direct_mouth_scope'],'round-lip-jaw')
        self.assertNotIn(35,direct_mouth_ids(original))

    def test_jaw_song_targets_are_direct_but_initial_approach_and_1500_speed_remain(self):
        profile,bus,clock=self.fixture(True)
        jaw=copy.deepcopy(profile['motors'][-1]);jaw.update(id=31,max_speed_counts_s=1500)
        profile['motors'].append(jaw)
        profile.update(mouth_motion_ids=[12,31],jaw_open_motion_ids=[31],direct_position_ids=[12,31])
        original_snapshot=bus.snapshot.side_effect;original_feedback=bus.feedback.side_effect
        positions={31:2047}
        bus.snapshot.side_effect=lambda sid:({**original_snapshot(12),'position_raw':positions[31]}
                                           if sid==31 else original_snapshot(sid))
        bus.feedback.side_effect=lambda sid:({**original_feedback(12),'position':positions[31]}
                                           if sid==31 else original_feedback(sid))
        original_goals=bus.goals.side_effect
        def goals(targets,speeds):
            original_goals(targets,speeds)
            positions[31]=targets[31]
        bus.goals.side_effect=goals
        trajectory=np.full((9,3),2250.);trajectory[0]=[2047,2047,2100]
        with tempfile.TemporaryDirectory() as directory,patch('vivis.runtime.playback.Bus',return_value=bus), \
             patch('vivis.runtime.playback.AudioClock',return_value=clock):
            result=play(profile,[2,12,31],trajectory,60,'fake',Path(directory)/'log.json',Path(directory)/'STOP')
        self.assertTrue(result['completed']);self.assertGreater(result['initial_approach_commands'],1)
        for event in result['events']:
            self.assertEqual(event['goals'][31],round(trajectory[event['frame'],2]))
        initial=bus.goals.call_args_list[:result['initial_approach_commands']]
        self.assertTrue(all(call.args[0][31]<=2100 for call in initial))
        for call in bus.goals.call_args_list:self.assertEqual(call.args[1][31],1500)
        for a,b in zip(result['events'],result['events'][1:]):
            self.assertLessEqual(abs(b['goals'][2]-a['goals'][2]),300*(b['sent_monotonic']-a['sent_monotonic'])+1.)
