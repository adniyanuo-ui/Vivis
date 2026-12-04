"""Body-specific optional prompt caches, using the body's existing Qwen voice."""
import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

from vivis.paths import ROOT


def configuration(speech,robot_path):
    result=copy.deepcopy(speech);path=Path(robot_path)
    body=json.loads(path.read_text());entry=body.get('speech_prompts')
    if entry is None:return result
    if not isinstance(entry,dict) or set(entry)!={'directory'} or not isinstance(entry['directory'],str):
        raise ValueError('Invalid per-body prompt cache')
    directory=(ROOT/entry['directory']).resolve()
    if (not directory.is_relative_to((ROOT/'assets/speech').resolve())
            or directory==(ROOT/speech['prompts']).resolve()):
        raise ValueError('Per-body prompts require a separate repository speech directory')
    from vivis.speech.realtime import configuration as voice_configuration
    options=json.loads((ROOT/'configs/interaction/p1.json').read_text())['realtime_voice']
    args=SimpleNamespace(config=ROOT/options['config'],region=options.get('region'),robot=path,
        workspace_id=None,voice=None,model=None,seconds=None,speaker=None,mic=None,managed=True,include_people=False)
    voice,_,_,url,session=voice_configuration(args)
    allowed=('voice','speech_rate','enable_speech_emotion','input_audio_format','output_audio_format','output_audio','turn_detection')
    result.update(prompts=str(directory.relative_to(ROOT)),prompt_identity=copy.deepcopy(body['identity']),
        tts=dict(engine='qwen_realtime',model=voice['model'],voice=session['voice'],endpoint=url,
                 session={key:session[key] for key in allowed if key in session},
                 api_key_env=voice['api_key_env'],speed=session['speech_rate']))
    return result


class RealtimePromptEngine:
    """Preparation only; verified reading, no audio device or task tool access."""
    num_speakers=1

    def __init__(self,settings,secret=None):
        from vivis.speech.credentials import load_key,validate
        self.settings=settings;self.secret=validate(secret) if secret is not None else load_key(settings['api_key_env'])
        if not self.secret:raise ValueError('请先配置本机百炼API Key，再准备备用提示音')
        self.execution_info=dict(provider='Qwen verified realtime reading',model=settings['model'],voice=settings['voice'])

    def generate(self,text,sid=0,speed=1.):
        if sid!=0 or not .5<=speed<=2:raise ValueError('Invalid body prompt speaker or speed')
        from vivis.speech.realtime import Journal
        from vivis.speech.trusted_reading import RealtimeReader
        directory=ROOT/'outputs/speech/body_prompt_sources';directory.mkdir(parents=True,exist_ok=True)
        async def generate():
            log=Journal(directory/(uuid.uuid4().hex+'.jsonl'),self.secret)
            try:
                session=dict(self.settings['session'],speech_rate=speed)
                return await RealtimeReader(self.settings['endpoint'],self.secret,session,log).generate(text)
            finally:log.close()
        return asyncio.run(generate())
