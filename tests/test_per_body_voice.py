"""A body's gender, live voice and fixed cache agree without changing others."""
import json
from types import SimpleNamespace
import unittest

from vivis.paths import ROOT
from vivis.speech.realtime import configuration
from vivis.speech.managed import voice_configuration
from vivis.speech.prepare_fixed_replies import context
from vivis.speech.fixed_replies import FixedReplyCache,REPLIES
from vivis.interaction.speech_dialect import SpeechDialect,configuration as dialect_configuration
from vivis.interaction.intents import IntentRouter
from vivis.interaction.knowledge import Knowledge
from vivis.interaction.conversation import ConversationRouter
from vivis.speech.explicit_wake import addressed_wake
from vivis.speech.invalid_question import explicit_expression_request


def arguments(body,**overrides):
    options=dict(config=ROOT/'configs/perception/realtime_voice.json',region=None,
        robot=ROOT/f'configs/robots/{body}/robot.json',voice=None,model=None,seconds=10,
        workspace_id=None,speaker=None,mic=None)
    return SimpleNamespace(**dict(options,**overrides))


class PerBodyVoiceTests(unittest.TestCase):
    def test_mojia2_uses_realtime_model_with_requested_female_voice_and_persona(self):
        config,_,_,url,session=configuration(arguments('mojia2'))
        self.assertEqual(config['model'],'qwen-audio-3.1-realtime-plus')
        self.assertIn('model=qwen-audio-3.1-realtime-plus',url)
        self.assertEqual(session['voice'],'longanlingxin_v3.1')
        self.assertIn('"gender": "female"',session['instructions'])
        self.assertIn('北京大姑娘',session['instructions'])
        self.assertNotIn('地道的北京大男孩',session['instructions'])

    def test_other_bodies_keep_original_male_voice_and_config(self):
        path=ROOT/'configs/perception/realtime_voice.json';before=path.read_bytes()
        for body in ('mojia','xiaoshuai'):
            config,_,_,_,session=configuration(arguments(body))
            self.assertEqual(config['voice'],'longanyang_v3.1')
            self.assertIn('"gender": "male"',session['instructions'])
            self.assertIn('地道的北京大男孩',session['instructions'])
        self.assertEqual(path.read_bytes(),before)

    def test_current_persona_reaches_managed_text_wake_and_named_expression_paths(self):
        robot=ROOT/'configs/robots/mojia2/robot.json';definition=json.loads(robot.read_text())
        identity=definition['identity'];self.assertEqual(identity['display_name'],'小翌')
        self.assertEqual(identity['age_years'],25);self.assertEqual(identity['gender'],'female')
        self.assertEqual(identity['home_city'],'北京')
        speech=json.loads((ROOT/'configs/perception/speech.json').read_text())
        speech['managed_voice']=json.loads((ROOT/'configs/interaction/p1.json').read_text())['realtime_voice']
        _,_,_,session=voice_configuration(speech,robot)
        self.assertIn('你代表真实机器人小翌',session['instructions'])
        self.assertIn('配置的唤醒词是["小翌"]',session['instructions'])
        self.assertIn('25岁',session['instructions']);self.assertIn('阳光开朗',session['instructions'])
        for stale in ('小帅','20岁','二十岁','北京男孩','大男孩'):
            self.assertNotIn(stale,session['instructions'])
        catalog=json.loads((ROOT/'configs/interaction/programs.json').read_text())
        chat=json.loads((ROOT/'configs/interaction/conversation.json').read_text())
        text=ConversationRouter(chat,catalog,identity,Knowledge(robot)).payload('介绍一下自己')['messages'][0]['content']
        self.assertIn('小翌',text);self.assertIn('25岁',text)
        self.assertNotIn('小帅',Knowledge(robot).persona)
        wake=speech.get('wake_words') or identity.get('wake_words') or [identity['display_name']]
        router=IntentRouter(catalog,wake_words=wake)
        self.assertEqual(router.parse('小翌。',state='standby'),dict(kind='wake'))
        self.assertEqual(router.parse('小帅。',state='standby'),dict(kind='ignore'))
        self.assertEqual(router.parse('小翌，播放白骨夫人',state='standby')['kind'],'wake')
        self.assertTrue(addressed_wake('小翌，你好！',wake))
        self.assertFalse(addressed_wake('小帅，你好！',wake))
        self.assertTrue(explicit_expression_request('小翌，微笑一下。',wake))
        self.assertFalse(explicit_expression_request('小翌，不要笑。',wake))
        self.assertFalse(explicit_expression_request('小帅，微笑一下。',wake))
        for body in ('mojia','xiaoshuai'):
            other=json.loads((ROOT/f'configs/robots/{body}/robot.json').read_text())['identity']
            self.assertEqual(other['display_name'],'小帅');self.assertEqual(other['age_years'],20)
        # These verified generic clips remain valid across a persona rename.
        self.assertFalse(any('小帅' in words or '20岁' in words for words in REPLIES.values()))

    def test_explicit_voice_override_keeps_existing_cli_precedence(self):
        config,*_=configuration(arguments('mojia2',voice='longanhuan_v3.1'))
        self.assertEqual(config['voice'],'longanhuan_v3.1')

    def test_live_and_preparation_resolve_same_body_specific_cache(self):
        speech=json.loads((ROOT/'configs/perception/speech.json').read_text())
        speech['managed_voice']=json.loads((ROOT/'configs/interaction/p1.json').read_text())['realtime_voice']
        before=json.dumps(speech,sort_keys=True)
        robot=ROOT/'configs/robots/mojia2/robot.json'
        config,_,_,session=voice_configuration(speech,robot)
        settings,prepared,_,prepared_session,order=context(ROOT/'configs/interaction/p1.json',robot)
        self.assertEqual(config['fixed_replies'],'assets/speech/fixed_replies_mojia2')
        self.assertEqual(settings['realtime_voice']['fixed_replies'],config['fixed_replies'])
        self.assertEqual(prepared['voice'],session['voice'])
        self.assertEqual(prepared_session['voice'],session['voice'])
        self.assertEqual(json.dumps(speech,sort_keys=True),before)
        male=voice_configuration(speech,ROOT/'configs/robots/xiaoshuai/robot.json')[0]
        self.assertEqual(male['fixed_replies'],'assets/speech/fixed_replies')

    def test_female_session_never_uses_existing_male_fixed_audio(self):
        settings,voice,_,session,order=context(ROOT/'configs/interaction/p1.json',ROOT/'configs/robots/mojia2/robot.json')
        cache=FixedReplyCache(ROOT/'assets/speech/fixed_replies')
        self.assertIsNone(cache.get(REPLIES['song_preparation'],session,order))

    def test_dialect_preserves_female_voice_without_mutating_global_male_policy(self):
        preference=SpeechDialect(dialect_voice='longanlingxin_v3.1')
        for name in ('普通话','上海话','广东话','四川话'):
            preference.name=preference.requested({'dialect':name})
            self.assertEqual(preference.voice('longanlingxin_v3.1'),'longanlingxin_v3.1')
            self.assertNotIn('男声',preference.instructions())
        self.assertEqual(dialect_configuration()['dialect_voice'],'xunanchuan_v3.1')
        original=SpeechDialect();original.name='广东话'
        self.assertEqual(original.voice('longanyang_v3.1'),'xunanchuan_v3.1')
        for invalid in ('','bad\nvoice',False):
            with self.assertRaises(ValueError):SpeechDialect(dialect_voice=invalid)


if __name__=='__main__':unittest.main()
