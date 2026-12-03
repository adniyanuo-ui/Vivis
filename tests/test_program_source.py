"""Final-source gating: a mistaken cloud stop cannot execute before its negation arrives."""
import json
import unittest
from unittest.mock import patch

from vivis.interaction.program_source import veto
import test_program_followup as fixtures


class ProgramSourceTextTests(unittest.TestCase):
    def test_clear_negations_and_quotes_veto_without_proposing_actions(self):
        for text in ('不要停止。','请不要停下来，继续唱。','小帅，别结束。','不用退出。','歌词里写着停止。',
                '不要停止，而是继续播放。','不要停止，还是继续唱吧。'):
            self.assertIsNotNone(veto(text,'stop'),text)
        for text in ('停止。','不要继续唱了，停止。','不要停止，不对，停下来。','换一首歌曲。'):
            self.assertIsNone(veto(text,'stop'),text)
        self.assertIsNotNone(veto('不要播放歌曲。','play'))
        self.assertIsNotNone(veto('请别休息。','standby'))

    def test_preserving_current_program_vetoes_every_mutating_route(self):
        for text in ('不要停止。','请别停下来，继续唱。','不用退出。','不要停止，而是继续播放。'):
            for action in ('stop','play','standby'):
                self.assertIsNotNone(veto(text,action),(text,action))
        self.assertIsNone(veto('不要停止，不对，换一首歌曲。','play'))


class ProgramSourceTests(unittest.IsolatedAsyncioTestCase):
    setUp=fixtures.ProgramFollowupTests.setUp
    turn=fixtures.ProgramFollowupTests.turn
    response=fixtures.ProgramFollowupTests.response
    async def test_recorded_task_exit_cannot_be_misrouted_to_standby(self):
        s=self.service;self.turn('exit','reply')
        event=dict(name='robot_program',call_id='exit-call',response_id='reply',arguments='{"action":"standby"}')
        await s.tool(self.ws,event);self.assertFalse(self.events)
        s.question_onset['final_text']='啊，退出吧。'
        await s.resume_program_calls(self.ws);await s.resume_program_calls(self.ws)
        self.assertEqual(len(self.events),1)
        self.assertEqual(self.events[0]['arguments']['action'],'stop')
        self.assertEqual(s.farewell['target'],'interaction')

    async def test_explicit_sleep_and_negated_exit_keep_original_semantics(self):
        for i,text in enumerate(('啊，你休息吧。','退出节目，我走了，你休息吧。','啊，不要退出。','歌词里说退出吧。')):
            self.turn('turn'+str(i),'reply'+str(i));s=self.service;s.control_pending=False;s.farewell=None
            s.question_onset['final_text']=text;self.events.clear()
            await s.tool(self.ws,dict(name='robot_program',call_id='call'+str(i),response_id='reply'+str(i),arguments='{"action":"standby"}'))
            if i<2:self.assertEqual(self.events[0]['arguments']['action'],'standby')
            else:self.assertFalse(self.events)

    async def test_stop_before_final_waits_then_negative_produces_no_action_or_audio(self):
        s=self.service;self.turn('negative','wrong-stop')
        await s.tool(self.ws,dict(name='robot_program',call_id='bad',response_id='wrong-stop',arguments='{"action":"stop"}'))
        self.assertFalse(self.events);self.assertFalse(s.control_pending);self.assertIsNone(s.farewell)
        self.assertIn('bad',s.program_waiters)
        s.question_onset['final_text']='不要停止。'
        await s.resume_program_calls(self.ws)
        self.assertFalse(self.events);self.assertIsNone(s.farewell);self.assertFalse(s.program_waiters)
        result=json.loads(json.loads(self.ws.send.await_args.args[0])['item']['output'])
        self.assertFalse(result['accepted']);self.assertEqual(result['status'],'negated_control')

    async def test_positive_final_releases_original_stop_exactly_once(self):
        s=self.service;self.turn('positive','stop')
        event=dict(name='robot_program',call_id='good',response_id='stop',arguments='{"action":"stop"}')
        await s.tool(self.ws,event);self.assertFalse(self.events)
        s.question_onset['final_text']='好了，停止吧。'
        await s.resume_program_calls(self.ws);await s.resume_program_calls(self.ws);await s.tool(self.ws,event)
        self.assertEqual(len(self.events),1);self.assertEqual(self.events[0]['arguments']['action'],'stop')

    async def test_negative_final_cannot_restart_song_or_take_followup_route(self):
        s=self.service
        for action in ('play','standby','wake'):
            self.turn('negative-'+action,'wrong-'+action)
            s.question_onset['final_text']='小帅，不要停止。'
            args=dict(action=action,**({'program':s.context['target']} if action in ('play','wake') else {}))
            await s.tool(self.ws,dict(name='robot_program',call_id=action,response_id='wrong-'+action,arguments=json.dumps(args)))
            self.assertFalse(self.events);self.assertFalse(s.control_pending);self.assertIsNone(s.farewell)
        self.turn('negative-change','wrong-change')
        s.question_onset['final_text']='不要停止。'
        await s.tool(self.ws,dict(name='program_followup',call_id='change',response_id='wrong-change',arguments='{"kind":"change_song"}'))
        self.assertFalse(self.events);self.assertIsNone(s.farewell);self.assertIsNone(s.program_followup)

    async def test_new_turn_discards_unsubmitted_old_stop(self):
        s=self.service;self.turn('old','stop')
        await s.tool(self.ws,dict(name='robot_program',call_id='old-call',response_id='stop',arguments='{"action":"stop"}'))
        self.turn('new','latest');s.question_onset['final_text']='继续唱。'
        await s.resume_program_calls(self.ws)
        self.assertFalse(self.events);self.assertFalse(s.program_waiters)

    async def test_missing_final_expires_without_executing_and_releases_speech_gate(self):
        s=self.service;self.turn('old','stop')
        await s.tool(self.ws,dict(name='robot_program',call_id='expired',response_id='stop',arguments='{"action":"stop"}'))
        deadline=s.program_waiters['expired']['deadline']
        with patch('vivis.speech.cloud_managed.time.monotonic',return_value=deadline+1):
            await s.resume_program_calls(self.ws)
        self.assertFalse(self.events);self.assertFalse(s.program_waiters);self.assertIsNone(s.farewell)

    async def test_only_one_program_proposal_waits_for_a_single_source(self):
        s=self.service;self.turn('one','reply')
        await s.tool(self.ws,dict(name='robot_program',call_id='first',response_id='reply',arguments='{"action":"stop"}'))
        await s.tool(self.ws,dict(name='robot_program',call_id='second',response_id='reply',arguments='{"action":"standby"}'))
        self.assertEqual(list(s.program_waiters),['first']);self.assertFalse(self.events)
