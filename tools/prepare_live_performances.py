#!/usr/bin/env python3
"""Build separate face previews and uncommissioned neck scores; never move a rig."""
import argparse
import copy
import csv
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sys
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import numpy as np
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.motion.mapping import read_json,CompiledFaceMapping
from vivis.motion.performance import musical_pose,video_performance,reference_neck_candidate


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':'))+'\n')
    return sha(path)
def relative(path):return str(path.resolve().relative_to(ROOT))
def duration(path):
    with wave.open(str(path)) as stream:return stream.getnframes()/stream.getframerate()


def preview(path,title,audio,values,pose,order,*,status_note='2号颈部尚待标定。'):
    selected=['JawOpen','MouthFunnel','MouthPucker','MouthSmileLeft','MouthSmileRight','EyeBlinkLeft','EyeBlinkRight','BrowInnerUp']
    data=dict(title=title,fps=60,head=np.round(pose,5).tolist(),face=np.round(values[:,[order.index(n) for n in selected]],4).tolist())
    encoded=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
    page='''<!doctype html><html lang="zh"><meta charset="utf-8"><title>节目动作预览</title>
<style>body{background:#131b2b;color:#e5edf6;font:18px sans-serif;max-width:880px;margin:32px auto;padding:16px}canvas{width:100%;background:#1d2940;border-radius:16px}audio{width:100%;margin:18px 0}.note{color:#a9bbcf;font-size:15px}button{padding:8px 18px}</style>
<h1 id="title"></h1><p class="note">离线动作示意：音频与表情、转头、点头、侧倾同步。不是硅胶脸或真实机构仿真。2号颈部尚待标定。</p>
<canvas id="view" width="860" height="520"></canvas><audio id="audio" controls src="AUDIO"></audio><p id="status"></p>
<script>const d=DATA,a=document.querySelector('#audio'),c=document.querySelector('#view'),g=c.getContext('2d');document.querySelector('#title').textContent=d.title;
function draw(){let i=Math.min(d.face.length-1,Math.max(0,Math.floor(a.currentTime*d.fps))),f=d.face[i],h=d.head[i];g.clearRect(0,0,860,520);g.save();g.translate(430,245);g.rotate(h[2]);g.scale(Math.cos(h[0]),1);g.translate(h[0]*170,h[1]*100);
g.strokeStyle='#a1c8ed';g.fillStyle='#e5d4c5';g.lineWidth=4;g.beginPath();g.ellipse(0,0,138,177,0,0,Math.PI*2);g.fill();g.stroke();g.fillStyle='#17263b';
for(let s of [-1,1]){let blink=s<0?f[5]:f[6];g.beginPath();g.ellipse(s*53,-32,24,Math.max(1,10*(1-blink)),0,0,Math.PI*2);g.fill();g.beginPath();g.moveTo(s*53-26,-66-f[7]*18);g.lineTo(s*53+26,-66-f[7]*18);g.stroke();}
g.strokeStyle='#9c5050';g.fillStyle='#44242b';g.beginPath();g.ellipse(0,74,Math.max(7,42*(1-.6*f[1]-.4*f[2])),Math.max(2,5+43*f[0]),0,0,Math.PI*2);g.fill();g.stroke();g.restore();
g.fillStyle='#b8cce0';g.font='20px sans-serif';g.fillText('yaw '+(h[0]*180/Math.PI).toFixed(1)+'°  pitch '+(h[1]*180/Math.PI).toFixed(1)+'°  roll '+(h[2]*180/Math.PI).toFixed(1)+'°',190,478);document.querySelector('#status').textContent=a.currentTime.toFixed(2)+' 秒 / 第 '+i+' 帧';requestAnimationFrame(draw);}draw();</script></html>'''
    import html
    page=page.replace('2号颈部尚待标定。',html.escape(status_note))
    page=page.replace('AUDIO',os.path.relpath(audio,path.parent)).replace('DATA',encoded)
    path.write_text(page)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video-observation',type=Path,required=True)
    parser.add_argument('--video-audio',type=Path,required=True)
    parser.add_argument('--output-root',type=Path,default=ROOT/'assets/works/mojia2/live')
    parser.add_argument('--register',action='store_true')
    parser.add_argument('--live-name',default='00012_live')
    parser.add_argument('--video-name',default='video_495ce81f')
    args=parser.parse_args();robot=Robot(ROOT/'configs/robots/mojia2/robot.json');base=robot.work('00012')
    names=[args.live_name,args.video_name]
    if len(set(names))!=2 or any(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',name) is None for name in names):
        raise ValueError('Need two distinct safe work names')
    manifest=read_json(robot.resolve('works'))
    if args.register and any(name in manifest['works'] for name in names):raise ValueError('Refuse to replace existing work registrations')
    for kind in ('audio','targets','source_clip'):
        if sha(base[kind])!=base[kind+'_sha256']:raise ValueError('Original work asset changed: '+kind)
    output=args.output_root.resolve()
    if not output.is_relative_to(ROOT):raise ValueError('Work output must be inside this repository')
    if output.exists():raise FileExistsError('Refuse to replace existing performance output')
    with robot.resolve('channels').open() as stream:order=next(csv.reader(stream))[2:]
    calibration=read_json(robot.calibration);shapes={s['shape']:{p['id']:p['position'] for p in s['positions']} for s in calibration['blendShapes']}
    original=read_json(base['source_clip']);a=np.asarray(original['blendShapes'],float)
    live_pose,live_report=musical_pose(base['audio'],a,order,60)
    observation_meta=read_json(args.video_observation/'metadata.json')
    if observation_meta.get('observation_sha256')!=sha(args.video_observation/'observation.npz'):
        raise ValueError('Video observation SHA256 mismatch')
    loaded=np.load(args.video_observation/'observation.npz');observed={k:loaded[k] for k in loaded.files}
    if len(observed['times'])!=observation_meta['frames']:raise ValueError('Video observation frame count mismatch')
    if list(observed['channel_names'])!=order[:52]:raise ValueError('Video observation channel order mismatch')
    original_video=Path(observation_meta['source_video'])
    if original_video.is_file() and sha(original_video)!=observation_meta['source_video_sha256']:
        raise ValueError('Source video changed since extraction')
    weights,video_pose,video_report=video_performance(observed,duration(args.video_audio))
    b=np.zeros((len(weights),61));b[:,:52]=weights
    reference=ROOT/'configs/robots/mojia/parallel_neck.json';reference_plan=read_json(reference)
    output.mkdir(parents=True,exist_ok=False)
    entries={};summaries={}
    for is_live,name,title,values,pose,report,audio_source in [
            (True,args.live_name,'白骨夫人 Live',a,live_pose,live_report,base['audio']),
            (False,args.video_name,'视频演唱模仿495ce81f',b,video_pose,video_report,args.video_audio)]:
        directory=output/name;directory.mkdir();values=values.copy()
        for j,channel in enumerate(['HeadYaw','HeadPitch','HeadRoll']):values[:,order.index(channel)]=pose[:,j]
        audio=directory/'audio.wav';shutil.copyfile(audio_source,audio)
        source=directory/'source.json';write(source,dict(name=title,blendShapes=values.tolist(),fps={'num':60,'den':1}))
        if is_live:
            target=read_json(base['targets']);before=np.asarray(target['positions'])
            assert np.array_equal(values[:,:52],a[:,:52])
            target=copy.deepcopy(target);target.update(name=name,source_clip=relative(source),source_clip_sha256=sha(source),
                audio=relative(audio),audio_sha256=sha(audio),baseline_basis='User confirmed Mojia2 mapping neutral2047',
                pending_review=['Neck geometry and onsite combined-motion acceptance'],
                position_semantics='Original face/eye nominal targets retained exactly; neck score is a separate uncommissioned track.')
            assert np.array_equal(np.asarray(target['positions']),before)
            report.update(face_targets_exactly_preserved=True,face_source52_exactly_preserved=True,audio_exactly_preserved=sha(audio)==sha(base['audio']))
        else:
            mapper=CompiledFaceMapping(order,shapes,robot.motion_profile(),scope='face',eye_input='blendshapes')
            positions,raw=mapper.map(values)
            if np.max(np.abs(positions-raw))>1e-6:raise ValueError('Video face trajectory clips physical endpoints')
            target=dict(schema_version='mojia-motor-targets-0.1',name=name,robot='mojia2',
                device_limits_applied=True,calibration_sha256=robot.calibration_sha256,
                source_clip=relative(source),source_clip_sha256=sha(source),audio=relative(audio),audio_sha256=sha(audio),
                fps={'num':60,'den':1},frames=len(values),duration_seconds=duration(audio),motor_ids=mapper.active,
                positions=positions.tolist(),baseline=2047,mixing=robot.motion_profile()['mixing'],
                physical_motion_validated=False,source_kind='video blendshapes; no webcam or identity registration',
                pending_review=['Face articulation and mechanical clearance acceptance','Neck geometry confirmation'])
            report['zero_position_clipping']=True
        targets=directory/'face_targets.json';write(targets,target)
        neck=directory/'neck_score.json';write(neck,dict(schema_version='vivis-neck-score-1.0',name=title,
            fps={'num':60,'den':1},frames=len(values),duration_seconds=duration(audio),
            axes=['yaw','pitch','roll'],units='radians',head_pose_radians=pose.tolist(),
            audio_sha256=sha(audio),robot_geometry_applied=False,physical_motion_validated=False,production=report))
        candidate=reference_neck_candidate(pose,robot,reference_plan,sha(reference))
        candidate.update(robot='mojia2',hardware_sha256=sha(robot.resolve('hardware')),
                         limits_source='configs/robots/mojia2/eeprom_readback.json',
                         limits_source_sha256=sha(robot.directory/'eeprom_readback.json'))
        write(directory/'neck_motor_candidate.json',candidate)
        entry=dict(name=name,title=title+'（面部预览；2号颈部待标定）',audio=relative(audio),audio_sha256=sha(audio),
            source_clip=relative(source),source_clip_sha256=sha(source),targets=relative(targets),targets_sha256=sha(targets),
            neck_score=relative(neck),neck_score_sha256=sha(neck),neck_status='requires_mojia2_geometry_confirmation',
            calibration_sha256=robot.calibration_sha256,fps=60,frames=len(values),motor_ids=target['motor_ids'])
        write(directory/'performance.json',dict(schema_version='vivis-performance-bundle-1.0',**entry,
            neck_candidate_geometry=relative(reference),neck_candidate_geometry_sha256=sha(reference),
            neck_candidate=relative(directory/'neck_motor_candidate.json'),neck_candidate_sha256=sha(directory/'neck_motor_candidate.json'),
            neck_playback_allowed=False,face_preview_work=name))
        production=dict(report,neck_candidate_scale=candidate['amplitude_scale'],
            neck_candidate_speed_counts_s=candidate['maximum_speed_counts_s'],
            neck_candidate_acceleration_counts_s2=candidate['maximum_acceleration_counts_s2'],
            neck_candidate_jerk_counts_s3=candidate['maximum_jerk_counts_s3'])
        if not is_live:production['video_observation']=observation_meta
        write(directory/'production.json',production);preview(directory/'preview.html',title,audio,values,pose,order)
        entries[name]=entry;summaries[name]=dict(frames=len(values),audio_seconds=duration(audio),path=relative(directory),production=production)
        print(json.dumps({name:{k:v for k,v in summaries[name].items() if k!='production'}},ensure_ascii=False),flush=True)
    if args.register:
        current_manifest=read_json(robot.resolve('works'))
        if current_manifest!=manifest:raise ValueError('Work manifest changed during build; registration not performed')
        manifest['works'].update(entries)
        robot.resolve('works').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    write(output/'production_summary.json',summaries)


if __name__=='__main__':main()
