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
        self.assertIn('北京女生',session['instructions'])
        self.assertNotIn('地道的北京大男孩',session['instructions'])

    def test_other_bodies_keep_original_male_voice_and_config(self):
        path=ROOT/'configs/perception/realtime_voice.json';before=path.read_bytes()
        for body in ('mojia','xiaoshuai'):
            config,_,_,_,session=configuration(arguments(body))
            self.assertEqual(config['voice'],'longanyang_v3.1')
            self.assertIn('"gender": "male"',session['instructions'])
            self.assertIn('地道的北京大男孩',session['instructions'])
        self.assertEqual(path.read_bytes(),before)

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
