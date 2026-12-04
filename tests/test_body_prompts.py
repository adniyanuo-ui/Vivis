"""Per-body cached legacy prompts never fall through to another body's voice."""
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock,Mock,patch

import numpy as np

from vivis.paths import ROOT
from vivis.speech.body_prompts import configuration,RealtimePromptEngine
from vivis.speech.prompts import RUNTIME_PROMPTS,expected_texts,prepare,prompt_cache_ready,spoken_age
from vivis.interaction.dialogue import dependencies,PromptPlayer
from vivis.runtime.robot import Robot


class BodyPromptTests(unittest.TestCase):
    def setUp(self):
        self.base=json.loads((ROOT/'configs/perception/speech.json').read_text())
        self.path=ROOT/'configs/robots/mojia2/robot.json'
        self.config=configuration(self.base,self.path)

    def test_text_and_voice_follow_canonical_identity_without_mutating_shared_speech(self):
        original=json.loads((ROOT/'configs/perception/speech.json').read_text())
        self.assertEqual(self.base,original)
        self.assertEqual(self.config['tts']['voice'],'longanlingxin_v3.1')
        self.assertEqual(self.config['tts']['model'],'qwen-audio-3.1-realtime-plus')
        texts=expected_texts(self.config)
        self.assertIn('小翌，二十五岁',texts['identity']);self.assertIn('北京大姑娘',texts['identity'])
        self.assertEqual(texts['test_wake'],'小翌。')
        self.assertFalse(any('小帅' in texts[name] or '男孩' in texts[name] for name in RUNTIME_PROMPTS))
        self.assertNotIn('instructions',self.config['tts']['session'])
        for body in ('mojia','xiaoshuai'):
            self.assertEqual(configuration(self.base,ROOT/f'configs/robots/{body}/robot.json'),original)
        for number,text in ((0,'零'),(10,'十'),(25,'二十五'),(100,'一百'),(101,'一百零一'),(110,'一百一十'),(120,'一百二十')):
            self.assertEqual(spoken_age(number),text)

    def test_cache_preparation_verifies_all_seven_hashes_and_invalidates_wrong_voice(self):
        engine=SimpleNamespace(num_speakers=1,generate=Mock(return_value=SimpleNamespace(
            samples=np.full(6000,.2,dtype=np.float32),sample_rate=24000)))
        with tempfile.TemporaryDirectory() as directory,redirect_stdout(io.StringIO()):
            config=copy.deepcopy(self.config);config['prompts']=directory;config.pop('prompt_level',None)
            with patch('vivis.speech.body_prompts.RealtimePromptEngine',return_value=engine):prepare(config)
            self.assertEqual(engine.generate.call_count,7);self.assertTrue(prompt_cache_ready(config))
            with patch('vivis.speech.body_prompts.RealtimePromptEngine',side_effect=AssertionError('unnecessary synthesis')):prepare(config)
            wrong=copy.deepcopy(config);wrong['tts']['voice']='longanyang_v3.1'
            self.assertFalse(prompt_cache_ready(wrong))
            path=Path(directory)/'identity.wav';path.write_bytes(path.read_bytes()+b'changed')
            self.assertFalse(prompt_cache_ready(config))

    def test_prompt_player_and_dependencies_resolve_the_same_body_without_network(self):
        settings=json.loads((ROOT/'configs/interaction/p1.json').read_text());settings['realtime_voice']['enabled']=False
        robot=Robot(self.path)
        with patch('vivis.speech.prompts.create_engine',side_effect=AssertionError('runtime synthesis')):
            speech,_=dependencies(settings,robot=robot)
        self.assertEqual(speech['prompts'],self.config['prompts'])
        clock=Mock()
        with patch('vivis.runtime.playback.AudioClock',return_value=clock) as opened:
            player=PromptPlayer(robot,speech);player.play('identity');player.stop()
        self.assertEqual(opened.call_args.args[0],ROOT/self.config['prompts']/'identity.wav')
        clock.start.assert_called_once()

    def test_reader_is_isolated_and_generated_audio_is_returned_without_playback(self):
        result=SimpleNamespace(samples=np.ones(500),sample_rate=24000)
        reader=Mock(generate=AsyncMock(return_value=result));journal=Mock()
        with patch('vivis.speech.credentials.load_key',return_value='unit-test-secret'),\
             patch('vivis.speech.trusted_reading.RealtimeReader',return_value=reader) as factory,\
             patch('vivis.speech.realtime.Journal',return_value=journal),tempfile.TemporaryDirectory() as directory,\
             patch('vivis.speech.body_prompts.ROOT',Path(directory)):
            engine=RealtimePromptEngine(self.config['tts'])
            self.assertIs(engine.generate('我是小翌。'),result)
        reader.generate.assert_awaited_once_with('我是小翌。');journal.close.assert_called_once()
        self.assertEqual(factory.call_args.args[2]['voice'],'longanlingxin_v3.1')
        self.assertNotIn('unit-test-secret',json.dumps(engine.execution_info))


if __name__=='__main__':unittest.main()
