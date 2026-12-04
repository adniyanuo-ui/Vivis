#!/usr/bin/env python3
"""Select a body and install/restart the same vivis-p1.service."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from vivis.paths import ROOT
from vivis.runtime.p1_service import ROBOTS, robot_path, camera_options, selection_text
from vivis.runtime.robot import Robot
from vivis.runtime.assets import verify_assets


UNIT = Path('/etc/systemd/system/vivis-p1.service')
SELECTION = Path('/etc/vivis/p1.env')


def unit_text(root, user, home):
    # WorkingDirectory/LoadCredential are not shell-quoted fields. As in the
    # existing installer, reject ambiguous paths before changing a live unit.
    for value in (str(root),str(home),user):
        if any(c.isspace() or c in '%\\"\'' for c in value):
            raise ValueError('Use paths/user without spaces, quotes or systemd specifiers')
    python = root/'.venv/bin/python'
    return f'''[Unit]
Description=Vivis robot front-desk voice interaction
Wants=network-online.target
After=network-online.target sound.target dms.service ies.service
Conflicts=dms.service ies.service

[Service]
Type=simple
User={user}
SupplementaryGroups=dialout audio video render
WorkingDirectory={root}
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH={root/'src'}
EnvironmentFile={SELECTION}
LoadCredential=dashscope_api_key:{home/'.config/vivis/dashscope_api_key'}
ExecStartPre={python} -m vivis.runtime.p1_service wait
ExecStart={python} -u -m vivis.runtime.p1_service run
Restart=no
KillMode=mixed
TimeoutStartSec=150
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=multi-user.target
'''


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.'+path.name+'.')
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ROBOTS: group.add_argument('--'+name, dest='robot', action='store_const', const=name)
    parser.add_argument('--check', action='store_true', help='Only validate P1 offline; no sudo, devices or service changes')
    parser.add_argument('--install-only', action='store_true', help='Install selection/unit without starting the service')
    parser.add_argument('--camera',choices=('left','right'),help='Persist the selected eye for this P1 service')
    parser.add_argument('--camera-device',help='Optional explicit /dev/v4l/by-id or by-path camera node')
    args = parser.parse_args(argv)
    camera_args=camera_options(args.camera,args.camera_device)
    robot = Robot(robot_path(args.robot))
    verify_assets(robot)
    # The full shared plan must pass BEFORE stopping or changing a working service.
    result = subprocess.run([str(ROOT/'.venv/bin/python'), '-m', 'vivis.runtime.p1_service',
        'check', '--robot', args.robot,*camera_args], cwd=ROOT,
        env={**{k:v for k,v in os.environ.items() if k not in ('VIVIS_CAMERA','VIVIS_CAMERA_DEVICE','VIVIS_P1_CAMERA','VIVIS_P1_CAMERA_DEVICE')},
             'PYTHONPATH': str(ROOT/'src')},capture_output=True,text=True)
    print(result.stdout,end='')
    if result.stderr:print(result.stderr,end='',file=sys.stderr)
    if result.returncode: return result.returncode
    try:report=json.loads(result.stdout)
    except ValueError:raise RuntimeError('离线检查没有返回有效报告；服务未切换') from None
    if not report.get('offline_valid') or report.get('hardware_opened') is not False or report.get('missing_dependencies'):
        raise RuntimeError('离线检查或运行依赖不完整；服务未切换')
    if args.check: return 0
    owner = pwd.getpwuid(ROOT.stat().st_uid)
    if owner.pw_uid == 0: raise RuntimeError('P1 must run under the non-root repository owner')
    text = unit_text(ROOT, owner.pw_name, Path(owner.pw_dir))
    with tempfile.TemporaryDirectory(prefix='vivis-unit-') as directory:
        candidate=Path(directory)/UNIT.name;candidate.write_text(text)
        subprocess.run(['systemd-analyze','verify',str(candidate)],check=True)
    if os.geteuid() != 0:
        return subprocess.run(['sudo', '--', str(ROOT/'.venv/bin/python'), str(Path(__file__).resolve()),
            '--'+args.robot,*camera_args, *(['--install-only'] if args.install_only else [])], cwd=ROOT).returncode
    with Path('/run/lock/vivis-p1-selection.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.install_only and subprocess.run(['systemctl', 'is-active', '--quiet', UNIT.name]).returncode == 0:
            raise RuntimeError('服务正在运行；请使用正常切换命令，或先停止服务再 --install-only')
        if not args.install_only:
            subprocess.run(['systemctl', 'stop', UNIT.name], check=True)
        for path in (UNIT, SELECTION):
            backup = path.with_name(path.name+'.before-body-selection')
            if path.exists() and not backup.exists(): shutil.copy2(path, backup)
        atomic_write(UNIT, text)
        atomic_write(SELECTION, selection_text(args.robot,args.camera,args.camera_device))
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        if not args.install_only:
            subprocess.run(['systemctl', 'restart', UNIT.name], check=True)
    print('已选择本体：'+args.robot+('；服务未启动。' if args.install_only else '；服务已启动，请查看日志验收。'))
    print("journalctl -u vivis-p1.service --since '10 minutes ago' -f")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
