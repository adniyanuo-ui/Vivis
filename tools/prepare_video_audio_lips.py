#!/usr/bin/env python3
"""Correct Mojia2 enhanced-video articulation offline; no physical device I/O."""
import argparse
import copy
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import numpy as np
from vivis.paths import ROOT
from vivis.motion.mapping import read_json
from vivis.motion.performance import video_with_audio_mouth
from vivis.motion.stage import compile_stage_neck
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets
from vivis.motion.channel_gain import mouth_channel_gain_targets
from prepare_song_library import source_clip,save
from prepare_reception_works import retarget
from prepare_live_performances import preview


WORK='video_singing_imitation_enhanced'
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def relative(path):return str(Path(path).resolve().relative_to(ROOT))


def prepare(output,build,engine,advance_ms=80,register=False,*,smile_strength=0,reuse_audio=None,smile_source='floor',brow_gain=1):
    output=output.resolve();build=build.resolve()
    if not output.is_relative_to(ROOT/'assets/works/mojia2'):
        raise ValueError('Derived output must belong to Mojia2')
    if not build.is_relative_to(ROOT/'outputs'):raise ValueError('Build directory must be under outputs')
    if output.exists() or build.exists():raise FileExistsError('Refuse to overwrite an existing version/build')
    robot=Robot(ROOT/'configs/robots/mojia2/robot.json');current=robot.work(WORK)
    manifest_path=robot.resolve('works');manifest_hash=sha(manifest_path)
    # Always use the immutable video-enhanced source, even on a later rebuild.
    base_bundle=ROOT/'assets/works/video_495ce81f_enhanced'
    declared=read_json(base_bundle/'performance.json')['works_by_body']['mojia2']
    video_path=ROOT/declared['source_clip']
    original_paths={'video':video_path,'audio':current['audio'],'neck_score':current['neck_score']}
    for key in ('audio','neck_score'):
        if current[key+'_sha256']!=declared[key+'_sha256']:
            raise ValueError('Audio/neck changed since enhanced-video authoring')
    hashes={key:sha(path) for key,path in original_paths.items()}
    if hashes['video']!=declared['source_clip_sha256'] or any(hashes[k]!=current[k+'_sha256'] for k in ('audio','neck_score')):
        raise ValueError('Enhanced-video source hash mismatch')
    if sha(current['targets'])!=current['targets_sha256']:raise ValueError('Current derived targets changed')
    with wave.open(str(current['audio'])) as stream:duration=stream.getnframes()/stream.getframerate()
    with robot.resolve('channels').open() as stream:order=next(csv.reader(stream))[2:]
    video=read_json(video_path)
    if video['fps']!=dict(num=60,den=1):raise ValueError('Expected60FPS video')
    # Validate the requested timing before starting either optional model.
    video_values=np.asarray(video['blendShapes'],float)
    video_with_audio_mouth(video_values,video_values,order,advance_ms=advance_ms,smile_strength=smile_strength,
        smile_source=smile_source,brow_gain=brow_gain)
    build.mkdir(parents=True)
    vocals=build/'vocals.wav';native=build/'native'
    binary=ROOT/'outputs/a2f/build/a2f_chunk_probe';model=ROOT/'outputs/a2f/model_bundle/model.json'
    inference_hashes={key:sha(path) for key,path in [('separator_engine',engine),('a2f_binary',binary),('a2f_model',model)]}
    if reuse_audio is not None:
        previous=read_json(reuse_audio/'production.json');raw=reuse_audio/'audio_mouth_source.json'
        if (previous['audio_sha256']!=hashes['audio'] or previous['original_video_source_sha256']!=hashes['video']
                or previous['audio_mouth_source_sha256']!=sha(raw) or previous['inference_hashes']!=inference_hashes):
            raise ValueError('Cached A2F provenance differs from the selected audio/models')
        vocal_report=previous['vocal_report'];native_report=previous['native_report'];audio_source=read_json(raw)
    else:
        commands=[
            ('separation',[sys.executable,str(ROOT/'tools/separate_song_vocals.py'),'--engine',str(engine),
                           '--audio',str(current['audio']),'--output',str(vocals)]),
            ('a2f',[str(binary),str(model),str(vocals),str(native),str(duration)])]
        for label,command in commands:
            with (build/(label+'.log')).open('w') as log:
                subprocess.run(command,check=True,stdout=log,stderr=subprocess.STDOUT)
        vocal_report=read_json(vocals.with_suffix('.json'));native_report=read_json(native/'report.json')
        if vocal_report['inference_sha256']!=sha(vocals):raise ValueError('Vocal audio SHA mismatch')
        with (native/'frames.ndjson').open() as stream:
            audio_source=source_clip(native_report,(json.loads(line) for line in stream),order,duration)
    if (vocal_report['source_sha256']!=hashes['audio']
            or vocal_report['time_origin']!='sample_zero' or vocal_report['clipped_samples']
            or not native_report.get('completed') or native_report.get('invalid_weights')
            or abs(native_report['audio_duration_seconds']-duration)>1/16000):
        raise ValueError('Invalid or unaligned vocal/A2F result')
    if audio_source['fps']!=dict(num=60,den=1):raise ValueError('Cached A2F frame rate differs')
    values,report=video_with_audio_mouth(video_values,audio_source['blendShapes'],order,advance_ms=advance_ms,smile_strength=smile_strength,
        smile_source=smile_source,brow_gain=brow_gain)
    output.mkdir(parents=True)
    source=output/'source.json';save(source,dict(name='视频演唱模仿增强版·音频口型',blendShapes=values.tolist(),fps=dict(num=60,den=1)))
    # Keep the unshifted audio observation as reviewable provenance, not a
    # second live inference path. Normal playback reads only static assets.
    save(output/'audio_mouth_source.json',audio_source)
    donor=dict(source_clip=source,source_clip_sha256=sha(source),audio=current['audio'],audio_sha256=hashes['audio'])
    entry=retarget(robot,output.name,donor)
    entry.update(name=WORK,title='视频演唱模仿增强版',neck_score=relative(current['neck_score']),
        neck_score_sha256=hashes['neck_score'],neck_status='ready_for_onsite_acceptance')
    resolved={**entry,'targets':ROOT/entry['targets'],'source_clip':source,'audio':current['audio'],'neck_score':current['neck_score']}
    profile=robot.motion_profile();profile.update(targets_sha256=entry['targets_sha256'],audio_sha256=hashes['audio'],diagnostic_command_ids=entry['motor_ids'])
    ids,positions,fps=load_targets(resolved['targets'],profile,current['audio'],robot.calibration)
    gained,gain_report=mouth_channel_gain_targets(robot,resolved,ids,positions,fps,1.6,2.)
    # Calibrated upper-face axes must not be changed by the new mouth owner.
    old=read_json(current['targets']);before=np.asarray(old['positions']);mouth=set(profile['mouth_motion_ids'])
    from vivis.motion.mapping import inputs,compile_trajectory
    _,_,_,shapes=inputs(source,robot.calibration,robot.resolve('channels'),set(robot.axes))
    brow_ids={sid for name in report['brow_channels'] for sid in shapes[name]}
    for col,sid in enumerate(ids):
        if sid not in mouth|brow_ids:np.testing.assert_array_equal(positions[:,col],before[:,old['motor_ids'].index(sid)])
    brow_source=video_values.copy()
    for name in report['brow_channels']:brow_source[:,order.index(name)]*=brow_gain
    brow_order,brow_expected,_=compile_trajectory(brow_source,order,shapes,robot.motion_profile(),'face_eyes')
    for sid in brow_ids:np.testing.assert_array_equal(positions[:,ids.index(sid)],brow_expected[:,brow_order.index(sid)])
    old_gained,_=mouth_channel_gain_targets(robot,current,old['motor_ids'],before,fps,1.6,2.)
    for sid in (29,30,31,35,36):
        if sid in ids:np.testing.assert_array_equal(gained[:,ids.index(sid)],old_gained[:,old['motor_ids'].index(sid)])
    neck,neck_report=compile_stage_neck(robot,resolved,len(values),fps)
    old_neck,_=compile_stage_neck(robot,current,len(values),fps);np.testing.assert_array_equal(neck,old_neck)
    for col,sid in enumerate(ids):
        axis=robot.axes[sid]
        if np.any(gained[:,col]<axis['safe_min']) or np.any(gained[:,col]>axis['safe_max']):
            raise ValueError('Accepted gains exceed command limits')
    report.update(work=WORK,body='mojia2',audio_exactly_preserved=True,audio_sha256=hashes['audio'],
        original_video_source=relative(video_path),original_video_source_sha256=hashes['video'],
        previous_work_entry=robot.works['works'][WORK],source_sha256=sha(source),
        audio_mouth_source_sha256=sha(output/'audio_mouth_source.json'),
        vocal_report=vocal_report,native_report=native_report,inference_hashes=inference_hashes,
        reused_audio_mouth_bundle=None if reuse_audio is None else relative(reuse_audio),
        frames=len(values),fps=fps,duration_s=duration,upper_face_motor_targets_preserved=brow_gain==1,
        nonbrow_upper_face_targets_preserved=True,
        jaw_tongue_and_central_lower_lip_targets_preserved=True,
        neck_targets_preserved=True,neck_report=neck_report,accepted_gain_report=gain_report,
        source_weight_percentiles={name:dict(zip(['median','p95','maximum'],np.percentile(values[:,order.index(name)],[50,95,100]).tolist()))
            for name in ('JawOpen','MouthFunnel','MouthPucker','JawForward')},
        limitation=f'{advance_ms:g}ms is an encoder-informed initial mouth lead, not calibrated silicone-skin timing; source separation/A2F cannot guarantee perfect visemes for operatic singing.')
    save(output/'production.json',report,pretty=True)
    save(output/'performance.json',dict(schema_version='vivis-performance-bundle-1.0',work=WORK,works_by_body={'mojia2':entry}),pretty=True)
    from vivis.vision.parallel_follow import validate
    rig=validate(robot.tracking(reception=True),robot.motion_profile())
    pose=np.asarray([[-(row[0]-2047)*2*np.pi/4096,*rig.forward({33:float(row[1]),34:float(row[2])})] for row in neck])
    preview(output/'preview.html','视频演唱模仿增强版·音频口型',current['audio'],values,pose,order,
        status_note=f'A2F口部提前{advance_ms:g}ms；微笑来源{smile_source}、眉部权重×{brow_gain:g}；颈部保持，发音时让出嘴角。示意不是硅胶脸实测。')
    if hashes!={key:sha(path) for key,path in original_paths.items()} or sha(manifest_path)!=manifest_hash:
        raise ValueError('Source/catalog changed during build; registration cancelled')
    if inference_hashes!={key:sha(path) for key,path in [('separator_engine',engine),('a2f_binary',binary),('a2f_model',model)]}:
        raise ValueError('Inference assets changed during build; registration cancelled')
    if register:
        manifest=copy.deepcopy(robot.works);manifest['works'][WORK]=entry
        save(manifest_path,manifest,pretty=True)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'assets/works/mojia2/live/video_495ce81f_audio_lips_v1')
    parser.add_argument('--build-dir',type=Path,required=True)
    parser.add_argument('--engine',type=Path,default=ROOT/'outputs/song_build/models/vocals_fp16.plan')
    parser.add_argument('--advance-ms',type=float,default=80)
    parser.add_argument('--smile-strength',type=float,default=0)
    parser.add_argument('--smile-source',choices=('floor','video'),default='floor')
    parser.add_argument('--brow-gain',type=float,default=1)
    parser.add_argument('--reuse-audio-from',type=Path,help='Reuse a hash-verified unshifted A2F source bundle')
    parser.add_argument('--register',action='store_true')
    args=parser.parse_args();report=prepare(args.output,args.build_dir,args.engine,args.advance_ms,args.register,
        smile_strength=args.smile_strength,reuse_audio=args.reuse_audio_from,smile_source=args.smile_source,brow_gain=args.brow_gain)
    print(json.dumps({key:report[key] for key in ('body','frames','duration_s','mouth_advance_ms','neck_targets_preserved','source_weight_percentiles')},ensure_ascii=False,indent=2))
