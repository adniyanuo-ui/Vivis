#!/usr/bin/env python3
"""Assemble the standalone client; no hardware, server or model dependencies."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'web/calibrator'
VERSION = '0.1.1'


def data():
    with (ROOT / 'configs/schemas/blendshape_channels_61.csv').open() as stream:
        channels = next(csv.reader(stream))[2:54]
    afs = json.loads((SOURCE / 'examples/标准头小翌11.18.afs').read_text())
    runtime = json.loads((SOURCE / 'examples/墨甲2号原始标定.json').read_text())
    updated_runtime = json.loads((SOURCE / 'examples/标准头小翌12.2.json').read_text())
    formal_runtime = json.loads((SOURCE / 'examples/标准头小翌12.2_过滤±5.json').read_text())
    hardware = json.loads((ROOT / 'configs/robots/mojia/hardware.json').read_text())
    translations = {
        'BrowDownLeft': '左眉下压', 'BrowDownRight': '右眉下压', 'BrowInnerUp': '眉心抬起',
        'BrowOuterUpLeft': '左眉外抬', 'BrowOuterUpRight': '右眉外抬',
        'EyeBlinkLeft': '左眼闭合', 'EyeBlinkRight': '右眼闭合', 'JawOpen': '张口',
        'MouthSmileLeft': '左嘴角微笑', 'MouthSmileRight': '右嘴角微笑',
        'TongueOut': '伸舌', 'CheekPuff': '鼓腮', 'JawLeft': '下颌左移', 'JawRight': '下颌右移',
        'JawForward': '下颌前伸', 'MouthClose': '闭唇', 'MouthFunnel': '漏斗嘴', 'MouthPucker': '噘嘴',
        'MouthRight': '嘴部右移', 'MouthLeft': '嘴部左移', 'MouthRollLower': '下唇内卷',
        'MouthRollUpper': '上唇内卷', 'MouthShrugLower': '下唇抬起', 'MouthShrugUpper': '上唇抬起',
    }
    for suffix, side in [('Left', '左'), ('Right', '右')]:
        for key, name in [('EyeLookDown', '眼向下看'), ('EyeLookUp', '眼向上看'), ('EyeLookIn', '眼向内看'),
                          ('EyeLookOut', '眼向外看'), ('EyeSquint', '眼眯起'), ('EyeWide', '眼睁大'),
                          ('MouthFrown', '嘴角下压'), ('MouthDimple', '嘴角收紧'), ('MouthStretch', '嘴角拉伸'),
                          ('MouthPress', '唇压紧'), ('MouthLowerDown', '下唇下拉'), ('MouthUpperUp', '上唇上提'),
                          ('CheekSquint', '面颊抬起'), ('NoseSneer', '鼻翼提起')]:
            translations[key + suffix] = side + name
    return dict(version=VERSION, channels=channels, translations=translations,
                roles=[dict(id=a['id'], name=a['role']) for a in hardware['axes']],
                afs=afs, runtime=runtime, updatedRuntime=updated_runtime, formalRuntime=formal_runtime,
                demo=json.loads((SOURCE / 'examples/模拟设备范围.json').read_text())['axes'])


def build(destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
    payload = data() | {'commit': commit}
    # Closing script tags in imported labels must not escape the embedded data.
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    html = (SOURCE / 'index.template.html').read_text()
    replacements = {'STYLE': (SOURCE / 'style.css').read_text(), 'DATA': 'globalThis.CALIBRATOR_DATA = ' + encoded + ';'}
    replacements.update({k.upper(): (SOURCE / f'{k}.js').read_text() for k in ('core', 'serial', 'demo', 'motion', 'app')})
    for key, value in replacements.items():
        html = html.replace(f'/*__{key}__*/', value)
    if '/*__' in html:
        raise ValueError('Unfilled HTML placeholder')
    (destination / '标定工具.html').write_text(html, encoding='utf-8')
    for name in ('使用说明.txt', '验收步骤.txt', '启动本机网页.cmd', 'serve.ps1'):
        raw = (SOURCE / 'delivery' / name).read_text(encoding='utf-8')
        (destination / name).write_bytes((('\ufeff' if name.endswith('.ps1') else '') + raw).replace('\r\n', '\n').replace('\n', '\r\n').encode('utf-8'))
    shutil.copytree(SOURCE / 'examples', destination / '示例', dirs_exist_ok=True)
    files = sorted(p for p in destination.rglob('*') if p.is_file() and p.name != 'manifest.json')
    manifest = dict(product='翌脑科技灵巧仿生脸标定台', version=VERSION, source_commit=commit, source_worktree_dirty=dirty,
                    windows_onsite_validated=False, hardware_motion_validated=False,
                    dependencies='Windows桌面Chrome或Edge；USB驱动；不需要Orin/Python/云服务',
                    files=[dict(path=p.relative_to(destination).as_posix(), bytes=p.stat().st_size,
                                sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in files])
    (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    archive = destination.parent / (destination.name + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as out:
        for p in sorted(destination.rglob('*')):
            if p.is_file():
                item = zipfile.ZipInfo(f'{destination.name}/{p.relative_to(destination).as_posix()}', date_time=(2026, 12, 2, 0, 0, 0))
                item.compress_type = zipfile.ZIP_DEFLATED
                out.writestr(item, p.read_bytes())
    print(json.dumps(dict(html=str(destination / '标定工具.html'), zip=str(archive),
                          sha256=hashlib.sha256(archive.read_bytes()).hexdigest()), ensure_ascii=False))
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / f'outputs/releases/yinao-calibrator-{VERSION}')
    args = parser.parse_args()
    build(args.output.resolve())


if __name__ == '__main__':
    main()
