"""One P1 service, with an explicit allowlisted physical robot selection."""
import argparse
import os
from pathlib import Path
import re
import sys

from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.motion.mapping import read_json


ROBOTS = ('xiaoshuai', 'mojia', 'mojia2')


def camera_options(camera=None,device=None):
    if camera is not None and camera not in ('left','right'):raise ValueError('Unknown camera side')
    if device is not None and (not isinstance(device,str) or not re.fullmatch(r'/dev/[A-Za-z0-9_./:+-]{1,500}',device)
            or '..' in Path(device).parts):
        raise ValueError('Camera device must be an absolute /dev path without whitespace or shell/systemd substitutions')
    return [*(('--camera',camera) if camera else ()),*(('--camera-device',device) if device else ())]


def selection_text(name,camera=None,device=None):
    robot_path(name);camera_options(camera,device)
    return 'VIVIS_ROBOT='+name+'\n'+('VIVIS_CAMERA='+camera+'\n' if camera else '')+('VIVIS_CAMERA_DEVICE='+device+'\n' if device else '')


def robot_path(name):
    if name not in ROBOTS:
        raise ValueError('Unknown P1 body: '+str(name))
    return ROOT/'configs/robots'/name/'robot.json'


def command(action, name):
    path = robot_path(name)
    if action == 'wait':
        return [sys.executable, str(ROOT/'tools/wait_p1_devices.py'), '--robot', str(path), '--timeout', '120']
    if action in ('run','check'):
        return [sys.executable, '-u', '-m', 'vivis.interaction.programs', 'dialogue', '--robot', str(path),
                *(['--check'] if action=='check' else [])]
    raise ValueError('Unknown service action')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('wait', 'run', 'check'))
    parser.add_argument('--robot', choices=ROBOTS, default=os.environ.get('VIVIS_ROBOT', 'xiaoshuai'))
    parser.add_argument('--camera',choices=('left','right'),default=os.environ.get('VIVIS_CAMERA') or None)
    parser.add_argument('--camera-device',default=os.environ.get('VIVIS_CAMERA_DEVICE') or None)
    args = parser.parse_args(argv)
    camera_options(args.camera,args.camera_device)
    for key,value in [('VIVIS_P1_CAMERA',args.camera),('VIVIS_P1_CAMERA_DEVICE',args.camera_device)]:
        if value is None:os.environ.pop(key,None)
        else:os.environ[key]=value
    speaker=read_json(ROOT/'configs/interaction/p1.json')['peripherals']['speaker']
    if not isinstance(speaker,str) or not 1<=len(speaker)<=200 or any(ord(c)<32 for c in speaker):
        raise ValueError('Invalid shared P1 speaker')
    os.environ['VIVIS_P1_AUDIO_DEVICE']=speaker
    path = robot_path(args.robot)
    robot = Robot(path)
    tracking=robot.tracking()
    if args.action!='check':
        print('P1本体：'+args.robot+'；标定：'+robot.calibration_sha256[:12]+'；音箱：'+speaker+'；配置：'+str(path), flush=True)
        print('P1相机：'+(tracking['control']['camera_eye'] or 'fixed')+'；设备：'+str(tracking['camera']['device']),flush=True)
    os.execv(sys.executable, command(args.action, args.robot))


if __name__ == '__main__':
    main()
