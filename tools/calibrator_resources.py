"""Build-time-only offline media/model embedding. Originals are never changed."""
from pathlib import Path
import base64
import hashlib
import json
import struct
import wave

ROOT=Path(__file__).resolve().parents[1]
PROGRAMMES=[('wz2','宇飞剧本'),('0001','白骨夫人'),('li_jian_gei_ni','给你')]

def b64(raw):return base64.b64encode(raw).decode('ascii')
def digest(raw):return hashlib.sha256(raw).hexdigest()

def resources():
    manifest=json.loads((ROOT/'assets/works.json').read_text())['works']
    programmes=[]
    for key,title in PROGRAMMES:
        spec=manifest[key];source=(ROOT/spec['source_clip']).read_bytes();audio=(ROOT/spec['audio']).read_bytes()
        if digest(source)!=spec['source_clip_sha256'] or digest(audio)!=spec['audio_sha256']:raise ValueError(f'{title}: original hash mismatch')
        clip=json.loads(source);frames=clip['blendShapes'];fps=clip['fps']['num']/clip['fps']['den']
        if not frames or any(len(f)!=61 for f in frames):raise ValueError('Need original 61-channel frame rows')
        weights=b''.join(struct.pack('<52d',*f[:52]) for f in frames)
        with wave.open(str(ROOT/spec['audio'])) as wav:
            duration=wav.getnframes()/wav.getframerate()
            if wav.getsampwidth()!=2 or abs(duration-len(frames)/fps)>1/fps:raise ValueError('Invalid programme audio')
        programmes.append(dict(id=key,title=title,fps=fps,frames=len(frames),duration=duration,weights=b64(weights),
                               sourceHash=digest(source),weightsHash=digest(weights),audioHash=digest(audio),audio=b64(audio)))
    vendor=ROOT/'outputs/web_vendor/mediapipe-0.10.21'
    lock=json.loads((ROOT/'web/calibrator/vendor.lock.json').read_text())
    files={}
    for name,expected in lock['files'].items():
        raw=(vendor/name).read_bytes()
        if digest(raw)!=expected['sha256']:raise ValueError(f'Vendor hash mismatch: {name}')
        files[name]=b64(raw)
    return dict(programmes=programmes,camera=dict(version='0.10.21',files=files))
