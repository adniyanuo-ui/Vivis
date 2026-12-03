"""Near-deadline read-only slots recover feedback without extending protection."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import numpy as np

from vivis.runtime.feedback import BudgetedFeedback
from vivis.hardware.feetech.protocol import CorruptResponse,ReadTimeout,ServoStatusError


class FeedbackRescueTests(unittest.TestCase):
    def replay33(self,legacy=False,case=0,missing=None):
        """Captured33-axis first-sweep budgets, with virtual UART and clocks."""
        slots=(
            [0,3,3,3,3,4,4,6,1,2,2,0,1,3,2,1,5,2,6,4,2,2,2,1,2,0,3,1,2,3,3,1,3,1,2,1,3,1,2,1,1,0,2,6,4,4,8,5,6],
            [0,4,3,3,3,3,5,6,4,3,4,2,4,4,3,1,3,2,2,2,0,4,3,2,2,2,2,0,4,2,0,2,1,4,1,1,5,1,1,2,1,3,2,5,6,5,4,2,3])[case]
        ages=(
            [.126030,.124153,.122444,.120834,.108578,.106931,.105315,.103692,.101973,.100081,.098450,.096805,.094907,.093191,.091412,.089435,.087578,.085811,.084118,.082358,.080777,.078181,.076470,.074540,.072450,.070634,.068876,.065504,.061790,.059948,.055653,.052270,.049021],
            [.119963,.118132,.115202,.113448,.109986,.108162,.106104,.103986,.101424,.099519,.097511,.095658,.093291,.091437,.089260,.087595,.085028,.083443,.081774,.079880,.078020,.076273,.074646,.072869,.071250,.069665,.067998,.064576,.061145,.059528,.056283,.053055,.049793])[case]
        ids=[sid for sid in range(2,37) if sid not in (9,24,32,33,34)]+[32,33,34]
        now=[0.];clocks={sid:-age for sid,age in zip(ids,ages)};completed=[];held=[];faults=[]
        bus=Mock();reader=BudgetedFeedback(bus,ids,priority_ids=(8,32,33,34))
        fields={56:b'\xff\x07',60:b'\x20\x00',62:b'\x3d\x1c',65:b'\x00'}
        bad=[False]
        def read(sid,address,count):
            if sid==missing or sid==12 and not bad[0]:
                bad[0]=True;now[0]+=.003
                raise ReadTimeout('missing axis') if sid==missing else CorruptResponse('captured bad packet')
            now[0]+=.0006
            return fields[address]
        bus.read.side_effect=read
        def sample(sid,state,started):clocks[sid]=started;completed.append((sid,started))
        def old_hold(stamp):
            reserve=min(.5,4*.003+.05+2/60+.00025)
            return [sid for sid in ids if stamp-clocks[sid]>=1-reserve]
        stale=[]
        with patch('vivis.runtime.feedback.time',SimpleNamespace(monotonic=lambda:now[0])):
            for tick in range(300):
                now[0]=tick/60
                stale=[sid for sid in ids if now[0]-clocks[sid]>1.]
                if stale:break
                critical=old_hold(now[0]) if legacy else reader.command_hold_ids(clocks,now[0],1/60)
                deadline=(tick+1)/60-.001
                if critical:held.append(tick)
                else:
                    count=slots[tick%len(slots)]
                    budget=.00325+(count-.5)*.0006 if count else .003
                    now[0]=deadline-budget
                reader.step(deadline,clocks,sample,lambda *e:faults.append(e),critical_ids=critical)
        return dict(stale=stale,completed=completed,held=held,faults=faults,clocks=clocks,ended=now[0])

    def test_both_captured33_axis_backlogs_refresh_before_unchanged_one_second_deadline(self):
        for case in (0,1):
            with self.subTest(case=case):
                before=self.replay33(legacy=True,case=case)
                self.assertTrue(before['stale'])
                after=self.replay33(case=case)
                self.assertFalse(after['stale'])
                self.assertEqual({sid for sid,_ in after['completed']},set(range(2,37))-{9,24})
                self.assertTrue(after['held']);self.assertTrue(after['faults'])

    def test_33_axis_rescue_still_expires_an_actually_missing_motor(self):
        result=self.replay33(missing=36)
        self.assertIn(36,result['stale'])
        self.assertLess(result['ended'],1.05)
        self.assertFalse(any(sid==36 for sid,_ in result['completed']))

    def test_batch_pressure_can_reserve_reads_before_single_axis_urgency(self):
        ids=list(range(2,35));reader=BudgetedFeedback(Mock(),ids,priority_ids=(8,32,33,34))
        clocks={sid:0. for sid in ids};before=dict(clocks)
        critical=reader.command_hold_ids(clocks,.6,1/60)
        self.assertTrue(critical);self.assertEqual(clocks,before)
        self.assertLess(.6,reader.urgent_age_s)

    def fixture(self):
        now=[.94];bus=Mock();samples=[];errors=[];clocks={21:0.,22:.01}
        fields={56:b'\xff\x07',60:b'\x20\x00',62:b'\x3d\x1c',65:b'\x00'}
        def read(sid,address,count):now[0]+=.0006;return fields[address]
        bus.read.side_effect=read
        reader=BudgetedFeedback(bus,[21,22],priority_ids=())
        def sample(sid,state,started):clocks[sid]=started;samples.append((sid,state))
        return now,bus,reader,clocks,sample,samples,errors,SimpleNamespace(monotonic=lambda:now[0])

    def test_hold_reserve_uses_existing_period_timeout_backoff_and_does_not_refresh_clocks(self):
        now,bus,reader,clocks,*_=self.fixture();before=dict(clocks)
        self.assertFalse(reader.command_hold_ids(clocks,.8,1/60))
        self.assertIn(21,reader.command_hold_ids(clocks,.94,1/60))
        self.assertEqual(clocks,before);bus.read.assert_not_called()
        self.assertEqual(reader.max_feedback_age_s,1.)

    def test_two_bad_packets_recover_in_held_ticks_before_same_one_second_deadline(self):
        now,bus,reader,clocks,sample,samples,errors,clock=self.fixture()
        read=bus.read.side_effect;remaining=[2]
        def corrupt(sid,address,count):
            if sid==21 and remaining[0]:
                remaining[0]-=1;now[0]+=.003;raise CorruptResponse('captured two-bad-packet pattern')
            return read(sid,address,count)
        bus.read.side_effect=corrupt
        reader.last_failure[21]=.935
        with patch('vivis.runtime.feedback.time',clock):
            for tick in range(3):
                now[0]=.94+tick/60
                result=reader.step(min(now[0]+1/60-.001,1.),clocks,sample,lambda *e:errors.append(e),critical_ids=[21])
                self.assertLessEqual(result['reads'],8)
                if tick<2:self.assertEqual(sum(c.args[0]==21 for c in bus.read.call_args_list),tick+1)
                if tick<2:self.assertEqual(clocks[21],0.)
        self.assertEqual(len(errors),2);self.assertGreater(clocks[21],.97)
        self.assertLess(now[0],1.)
        self.assertEqual(next(state['temperature_c'] for sid,state in samples if sid==21),28)

    def test_partial_three_fields_cannot_refresh_age_but_read_only_slack_completes_fourth(self):
        now,bus,reader,clocks,sample,samples,errors,clock=self.fixture()
        clocks[22]=.94
        with patch('vivis.runtime.feedback.time',clock):
            first=reader.step(.9445,clocks,sample,lambda *e:errors.append(e),critical_ids=[21])
            self.assertEqual(first['reads'],3);self.assertEqual(reader.sid,21)
            self.assertEqual(clocks[21],0.)
            second=reader.step(.955,clocks,sample,lambda *e:errors.append(e),critical_ids=[21])
        self.assertIn(21,[sid for sid,_ in samples]);self.assertGreater(clocks[21],0.)
        self.assertEqual([c.args[1] for c in bus.read.call_args_list[:4]],[56,60,62,65])

    def test_actual_servo_alarm_is_not_swallowed_by_rescue(self):
        now,bus,reader,clocks,sample,samples,errors,clock=self.fixture()
        bus.read.side_effect=ServoStatusError(21,0x10)
        with patch('vivis.runtime.feedback.time',clock),self.assertRaises(ServoStatusError):
            reader.step(.955,clocks,sample,lambda *e:errors.append(e),critical_ids=[21])
        self.assertEqual(clocks[21],0.);self.assertFalse(samples)

    def test_short_axis_deadline_reserves_real_reads_before_other_axes_global_deadline(self):
        now,bus,_,clocks,sample,samples,errors,clock=self.fixture()
        now[0]=.13;clocks.update({21:0.,22:-.7})
        reader=BudgetedFeedback(bus,[21,22],priority_ids=(),axis_feedback_max_age_s={21:.2})
        self.assertEqual(reader.command_hold_ids(clocks,now[0],1/60),[21])
        self.assertEqual(reader.age_limit(21),.2);self.assertEqual(reader.age_limit(22),1.)
        with patch('vivis.runtime.feedback.time',clock):
            result=reader.step(.14,clocks,sample,lambda *e:errors.append(e),critical_ids=[21])
        self.assertEqual(result['selected_ids'][0],21)
        self.assertGreaterEqual(clocks[21],.13)
        self.assertFalse(errors)

    def test_axis_deadlines_may_only_tighten_known_axes_and_never_accept_invalid_values(self):
        for values in ({23:.2},{21:0},{21:1.1},{21:float('nan')},{21:True}):
            with self.subTest(values=values),self.assertRaises(ValueError):
                BudgetedFeedback(Mock(),[21,22],priority_ids=(),axis_feedback_max_age_s=values)

    def test_playback_holds_one_command_tick_and_keeps_feedback_in_separate_log(self):
        from test_runtime import PlaybackTests
        from vivis.runtime.playback import play
        from vivis.interaction.follow import MonotonicClock
        profile,bus=PlaybackTests().continuous_fixture();source=Mock();source.sample.return_value=np.array([2047.])
        selected=[False]
        def critical(self,clocks,now,period):
            if selected[0]:return []
            selected[0]=True;return [2]
        with tempfile.TemporaryDirectory() as tmp,patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus), \
             patch.object(BudgetedFeedback,'command_hold_ids',critical):
            result=play(profile,[2],np.full((1,1),2047.),60,None,Path(tmp)/'log.json',Path(tmp)/'STOP',
                max_seconds=.1,frame_source=source,clock_factory=lambda:MonotonicClock(None))
        self.assertTrue(result['completed']);self.assertEqual(result['feedback_command_holds'],1)
        rescue=result['feedback_rescue_events'][0]
        self.assertFalse(rescue['command_sent']);self.assertGreater(rescue['feedback_schedule']['completed'],0)
        self.assertEqual(len(result['events']),result['sent_frames'])
        self.assertNotIn('goals',rescue)

    def test_persistent_missing_feedback_still_stops_at_original_watchdog(self):
        from test_runtime import PlaybackTests
        from vivis.runtime.playback import play
        from vivis.interaction.follow import MonotonicClock
        profile,bus=PlaybackTests().continuous_fixture();source=Mock();source.sample.return_value=np.array([2047.])
        bus.read.side_effect=ReadTimeout('persistent disconnection')
        with tempfile.TemporaryDirectory() as tmp,patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus):
            log=Path(tmp)/'log.json'
            with self.assertRaisesRegex(RuntimeError,'Feedback watchdog'):
                play(profile,[2],np.full((1,1),2047.),60,None,log,Path(tmp)/'STOP',
                    max_seconds=2,frame_source=source,clock_factory=lambda:MonotonicClock(None))
            result=json.loads(log.read_text())
        self.assertFalse(result['completed']);self.assertGreater(result.get('feedback_command_holds',0),0)
        self.assertEqual(profile['feedback_max_age_s'],1.)
        self.assertTrue(all(not r['command_sent'] for r in result['feedback_rescue_events']))
        bus.close.assert_called_once()

    def scheduled_playback(self,hold_ticks=(),blocked_rescue=False):
        """Advance a virtual clock through real loop/read scheduling, with no devices."""
        from test_runtime import PlaybackTests
        from vivis.runtime.playback import play
        profile,bus=PlaybackTests().continuous_fixture()
        now=[0.];epoch=[0.];tick=[0];commands=[]
        def advance(seconds):now[0]+=seconds
        timer=SimpleNamespace(monotonic=lambda:now[0],sleep=advance)
        stopped=[False]
        event=SimpleNamespace(is_set=lambda:stopped[0],set=lambda:stopped.__setitem__(0,True),wait=advance)
        clock=SimpleNamespace(duration=None,continuous=True,fault=None,start=lambda:epoch.__setitem__(0,now[0]),
            time=lambda:now[0]-epoch[0],close=Mock())
        original_read=bus.read.side_effect
        def read(*args):
            advance(.12 if blocked_rescue and tick[0] in hold_ticks else .0006)
            return original_read(*args)
        bus.read.side_effect=read
        original_goals=bus.goals.side_effect
        def goals(*args):
            commands.append((now[0],dict(args[0])));advance(.001);original_goals(*args)
        bus.goals.side_effect=goals
        def hold(self,clocks,stamp,period):
            tick[0]+=1
            return [2] if tick[0] in hold_ticks else []
        source=SimpleNamespace(sample=lambda t,stamp:np.array([2047. if t<.02 else 2200.]))
        with tempfile.TemporaryDirectory() as tmp,patch('vivis.runtime.playback.time',timer), \
                patch('vivis.runtime.feedback.time',timer),patch('vivis.runtime.playback.threading.Event',return_value=event), \
                patch('vivis.hardware.feetech.sdk.OfficialSDKBus',return_value=bus), \
                patch.object(BudgetedFeedback,'command_hold_ids',hold):
            path=Path(tmp)/'playback.json'
            error=None
            try:
                result=play(profile,[2],np.full((1,1),2047.),60,None,path,Path(tmp)/'STOP',
                    max_seconds=.3,frame_source=source,clock_factory=lambda:clock)
            except RuntimeError as exc:error=exc;result=json.loads(path.read_text())
        return result,error,commands

    def test_responsive_rescue_beyond_100ms_resumes_with_one_bounded_motion_step(self):
        result,error,commands=self.scheduled_playback(hold_ticks=range(3,11))
        self.assertIsNone(error);self.assertTrue(result['completed'])
        self.assertEqual(result['feedback_command_holds'],8)
        gaps=[(b[0]-a[0],b[1][2]-a[1][2]) for a,b in zip(commands,commands[1:])]
        longest,delta=max(gaps)
        self.assertGreater(longest,.1)
        # Never accumulate the held time into a large catch-up goal.
        self.assertLessEqual(abs(delta),6)

    def test_actual_120ms_block_during_rescue_still_trips_control_watchdog(self):
        for tick in (1,2):
            result,error,_=self.scheduled_playback(hold_ticks=[tick],blocked_rescue=True)
            self.assertIsNotNone(error);self.assertIn('Playback watchdog',str(error))
            self.assertGreaterEqual(result['watchdog_interval_s'],.12)


if __name__=='__main__':unittest.main()
