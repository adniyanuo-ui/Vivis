#!/usr/bin/env python3
"""Retarget shared reception media to each body; no inference or device I/O."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import numpy as np
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.motion.mapping import inputs, compile_trajectory, read_json


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def relative(path): return str(Path(path).resolve().relative_to(ROOT))
def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'))+'\n')


def retarget(robot, name, source_work):
    for key in ('audio', 'source_clip'):
        if sha(source_work[key]) != source_work[key+'_sha256']:
            raise ValueError('Source work hash mismatch: '+key)
    values, fps, order, shapes = inputs(source_work['source_clip'], robot.calibration,
        robot.resolve('channels'), set(robot.axes))
    if fps == 30: values = np.repeat(values, 2, axis=0)
    elif fps != 60: raise ValueError('Only reviewed 30/60FPS inputs are supported')
    ids, positions, report = compile_trajectory(values, order, shapes, robot.motion_profile(), 'face_eyes')
    target = ROOT/'assets/works'/robot.definition['name']/'reception'/name/'targets.json'
    payload = dict(schema_version='mojia-motor-targets-0.1', device_limits_applied=True,
        robot=robot.definition['name'], calibration_sha256=robot.calibration_sha256,
        audio_sha256=source_work['audio_sha256'], source_clip_sha256=source_work['source_clip_sha256'],
        source_fps=fps, fps=dict(num=60, den=1), frames=len(values), motor_ids=ids,
        positions=positions.tolist(), trajectory_report=report, physical_motion_validated=False,
        limits_source=relative(robot.resolve('hardware')))
    if target.exists() and read_json(target) != payload:
        raise ValueError('Refuse to replace different derived work: '+str(target))
    if not target.exists(): save(target, payload)
    entry = dict(name=name, calibration_sha256=robot.calibration_sha256, fps=60,
        frames=len(values), motor_ids=ids, targets=relative(target), targets_sha256=sha(target))
    for key in ('audio', 'source_clip'):
        entry[key] = relative(source_work[key]); entry[key+'_sha256'] = source_work[key+'_sha256']
    return entry


def prepare():
    donor = Robot(ROOT/'configs/robots/xiaoshuai/robot.json')
    catalog = read_json(ROOT/'configs/interaction/programs.json')
    live = Robot(ROOT/'configs/robots/mojia2/robot.json')
    additions = [('baigufuren_live', live.work('00012_live')),
                 ('video_singing_imitation', live.work('video_495ce81f'))]
    for body in ('mojia', 'mojia2', 'xiaoshuai'):
        robot = Robot(ROOT/'configs/robots'/body/'robot.json')
        manifest = copy.deepcopy(robot.works)
        if body == 'mojia2':
            manifest['works']['0001'] = copy.deepcopy(manifest['works']['00012'])
            manifest['works']['0001']['name'] = '0001'
        for program in catalog['programs']:
            name = program.get('work')
            if name and name not in manifest['works'] and name in donor.works['works']:
                manifest['works'][name] = retarget(robot, name, donor.work(name))
        for name, original in additions:
            if name not in manifest['works']:
                if body == 'mojia2' and name == 'baigufuren_live':
                    old_name = '00012_live' if name == 'baigufuren_live' else 'video_495ce81f'
                    entry = copy.deepcopy(manifest['works'][old_name])
                    entry['name'] = name
                else:
                    entry = retarget(robot, name, original)
                entry.update(neck_score=relative(original['neck_score']),
                    neck_score_sha256=original['neck_score_sha256'], neck_status='ready_for_onsite_acceptance')
                manifest['works'][name] = entry
        robot.resolve('works').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
        print(body+': '+str(len(manifest['works']))+' works registered')


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    prepare()
