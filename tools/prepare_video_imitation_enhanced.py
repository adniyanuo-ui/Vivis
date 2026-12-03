#!/usr/bin/env python3
"""Author a separate, stronger video imitation; never open physical devices."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import numpy as np
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.motion.mapping import read_json
from vivis.motion.performance import video_performance,enhance_video_expressions
from vivis.motion.stage import compile_stage_neck
from prepare_reception_works import retarget
from prepare_live_performances import preview


NAME='video_singing_imitation_enhanced'
TITLE='视频演唱模仿增强版'
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def relative(path):return str(Path(path).resolve().relative_to(ROOT))
def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':'))+'\n')


def prepare(observation,output,register=False):
    output=output.resolve()
    if not output.is_relative_to(ROOT):raise ValueError('Derived output must be inside repository')
    if output.exists():raise FileExistsError('Refuse to overwrite a performance bundle')
    robots=[Robot(ROOT/'configs/robots'/body/'robot.json') for body in ('mojia','mojia2','xiaoshuai')]
    original=robots[1].work('video_singing_imitation')
    for key in ('source_clip','audio','neck_score'):
        if sha(original[key])!=original[key+'_sha256']:raise ValueError('Original changed: '+key)
    if any(NAME in robot.works['works'] for robot in robots):raise ValueError('Enhanced work already registered')
    catalog_path=ROOT/'configs/interaction/programs.json';catalog=read_json(catalog_path)
    if any(p['id']==NAME for p in catalog['programs']):raise ValueError('Enhanced program already registered')
    catalog_hash=sha(catalog_path)
    manifests={robot.path:sha(robot.resolve('works')) for robot in robots}
    metadata=read_json(observation/'metadata.json')
    old_report=read_json(original['source_clip'].parent/'production.json')['video_observation']
    if metadata['source_video_sha256']!=old_report['source_video_sha256']:
        raise ValueError('Observation is from a different video')
    if sha(observation/'observation.npz')!=metadata['observation_sha256'] or metadata['observation_sha256']!=old_report['observation_sha256']:
        raise ValueError('Unverified video observation')
    with np.load(observation/'observation.npz') as loaded:observed={k:loaded[k] for k in loaded.files}
    with robots[1].resolve('channels').open() as stream:order=next(csv.reader(stream))[2:]
    if list(observed['channel_names'])!=order[:52]:raise ValueError('Video channel order differs')
    with wave.open(str(original['audio'])) as stream:duration=stream.getnframes()/stream.getframerate()
    face,pose,report=video_performance(observed,duration,pose_limits_degrees=None)
    before=np.asarray(read_json(original['source_clip'])['blendShapes'],dtype=float)
    np.testing.assert_allclose(face,before[:,:52],atol=1e-12,rtol=0)
    face,face_report=enhance_video_expressions(face,order)
    values=before.copy();values[:,:52]=face
    for j,name in enumerate(('HeadYaw','HeadPitch','HeadRoll')):values[:,order.index(name)]=pose[:,j]
    output.mkdir(parents=True)
    source=output/'source.json';score=output/'neck_score.json'
    save(source,dict(name=TITLE,blendShapes=values.tolist(),fps=dict(num=60,den=1)))
    save(score,dict(schema_version='vivis-neck-score-1.0',name=TITLE,axes=['yaw','pitch','roll'],
        units='radians',head_pose_radians=pose.tolist(),fps=dict(num=60,den=1),frames=len(values),
        audio_sha256=original['audio_sha256'],duration_seconds=duration,execution_profile='video_amplitude',
        physical_motion_validated=False,production=report))
    donor=dict(source_clip=source,source_clip_sha256=sha(source),audio=original['audio'],audio_sha256=original['audio_sha256'])
    entries={};reports={};preview_pose=None
    for robot in robots:
        entry=retarget(robot,NAME,donor)
        entry.update(title=TITLE,neck_score=relative(score),neck_score_sha256=sha(score),neck_status='ready_for_onsite_acceptance')
        work={**entry,'neck_score':score}
        positions,neck_report=compile_stage_neck(robot,work,len(values),60)
        old_positions,old_neck_report=compile_stage_neck(robot,robot.work('video_singing_imitation'),len(values),60)
        neck_report['encoder_travel_ratio_vs_original']=dict(zip(['32','33','34'],
            (np.ptp(positions,axis=0)/np.maximum(np.ptp(old_positions,axis=0),1e-12)).tolist()))
        targets=read_json(ROOT/entry['targets'])
        neck_report['face_clipped_samples_by_id']={k:v for k,v in targets['trajectory_report']['clipped_samples_by_id'].items() if v}
        # The normal calibration mapper intersects each body's canonical
        # envelope. Report that projection; never enlarge a hardware bound.
        if robot.definition['name']=='mojia2' and neck_report['face_clipped_samples_by_id']:
            raise ValueError('Mojia2 enhanced face unexpectedly clips verified calibration')
        body=robot.definition['name'];entries[body]=entry;reports[body]=neck_report
        if body=='mojia2':
            from vivis.vision.parallel_follow import validate
            rig=validate(robot.tracking(reception=True),robot.motion_profile())
            preview_pose=np.asarray([[-(row[0]-2047)*2*np.pi/4096,
                *rig.forward({33:float(row[1]),34:float(row[2])})] for row in positions])
    report.update(source_video_sha256=metadata['source_video_sha256'],observation_sha256=metadata['observation_sha256'],
        face_enhancement=face_report,original_work='video_singing_imitation',
        original_source_sha256=original['source_clip_sha256'],original_neck_score_sha256=original['neck_score_sha256'],
        audio_exactly_preserved=True,audio_sha256=original['audio_sha256'],stage_by_body=reports,
        physical_motion_validated=False,
        limitation='Source head angles are camera-relative estimates. Runtime smoothing and hardware limits prevent exact copying of fast human motion; reported amplitudes are nominal targets, not measured skin motion.')
    save(output/'production.json',report)
    save(output/'performance.json',dict(schema_version='vivis-performance-bundle-1.0',work=NAME,works_by_body=entries))
    preview(output/'preview.html',TITLE,original['audio'],values,preview_pose,order,
        status_note='墨甲2号拟执行轨迹示意；已按硬件限位、速度和运动包络拟合，真实硅胶脸幅度待现场验收。')
    if register:
        if sha(catalog_path)!=catalog_hash or any(sha(r.resolve('works'))!=manifests[r.path] for r in robots):
            raise ValueError('Catalog/manifest changed during authoring; registration cancelled')
        for robot in robots:
            manifest=robot.works;manifest['works'][NAME]=entries[robot.definition['name']]
            robot.resolve('works').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
        catalog['programs'].append(dict(id=NAME,title=TITLE,kind='prerecorded',work=NAME,category='song',
            realtime_response=False,stage_neck=True,aliases=[TITLE,'视频模仿增强版','增强版视频模仿']))
        catalog_path.write_text(json.dumps(catalog,ensure_ascii=False,indent=2)+'\n')
    return reports


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observation',type=Path,default=ROOT/'outputs/video_performance/extracted')
    parser.add_argument('--output',type=Path,default=ROOT/'assets/works/video_495ce81f_enhanced')
    parser.add_argument('--register',action='store_true')
    args=parser.parse_args()
    print(json.dumps(prepare(args.observation,args.output,args.register),ensure_ascii=False,indent=2))
