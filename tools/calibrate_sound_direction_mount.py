#!/usr/bin/env python3
"""Compute a body-specific DOA mount from measured front/left sectors; no motion."""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.interaction.sound_attention import configuration,bearing


def proposal(front,left,right=None):
    for value in (front,left,*(() if right is None else (right,))):
        if type(value) is not int or not 0<=value<12:raise ValueError('方位必须是0～11的整数')
    delta=(left-front+6)%12-6
    allowed=(2,3,4) if right is not None else (3,)
    if abs(delta) not in allowed:raise ValueError('正前方和机器人左侧应相差3格（约90°）；请复测，不写入配置')
    mount=dict(front_sector=front,sector_sign=1 if delta>0 else -1,calibrated=True,allow_provisional=False)
    c=configuration(mount=mount)
    if right is not None and not -120<=bearing(right,c)<=-60:
        raise ValueError('右侧读数与前／左侧不一致；请复测，不写入配置')
    return mount


def apply_mount(path,mount,measurements):
    # Configuration changes cannot race a running reception service. This tool
    # never opens a serial/camera/audio device, restarts P1 or writes registers.
    state=subprocess.run(['systemctl','show','vivis-p1.service','--property=MainPID','--value'],
        capture_output=True,text=True,check=True)
    if state.stdout.strip()!='0':raise RuntimeError('请先停止vivis-p1.service，再保存本体声源标定')
    definition=json.loads(path.read_text());reception=definition.setdefault('reception',{})
    reception['sound_direction_mount']=mount
    reception['sound_direction_mount_evidence']=dict(measured_sectors=measurements,
        recorded_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        basis='Operator supplied quiet human speech at known front/robot-left positions; motor-direction acceptance remains separate')
    original_mode=path.stat().st_mode&0o777
    with tempfile.NamedTemporaryFile('w',dir=path.parent,prefix='.sound-mount-',delete=False) as f:
        temporary=Path(f.name)
        try:
            f.write(json.dumps(definition,ensure_ascii=False,indent=2)+'\n');f.flush();os.fsync(f.fileno())
            os.chmod(temporary,original_mode);os.replace(temporary,path)
        finally:
            if temporary.exists():temporary.unlink()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot',choices=('mojia','mojia2','xiaoshuai'),required=True)
    parser.add_argument('--front-sector',type=int,required=True)
    parser.add_argument('--left-sector',type=int,required=True)
    parser.add_argument('--right-sector',type=int)
    parser.add_argument('--apply',action='store_true',help='Save measured mounting for this body only; P1 must be stopped')
    args=parser.parse_args(argv);robot=Robot(ROOT/'configs/robots'/args.robot/'robot.json')
    mount=proposal(args.front_sector,args.left_sector,args.right_sector)
    previous=configuration(mount=robot.definition.get('reception',{}).get('sound_direction_mount'))['mount']
    measurements=dict(front=args.front_sector,left=args.left_sector,right=args.right_sector)
    if args.apply:apply_mount(robot.path,mount,measurements)
    print(json.dumps(dict(robot=args.robot,previous_mount=previous,proposed_mount=mount,
        measured_sectors=measurements,configuration_saved=args.apply,hardware_opened=False,
        motor_direction_validated=False,service_restarted=False),ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
