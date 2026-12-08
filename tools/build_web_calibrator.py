#!/usr/bin/env python3
"""Assemble the offline client with pinned programme media and camera model."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile
from calibrator_resources import resources

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'web/calibrator'
VERSION = '0.4.0'


def data():
    with (ROOT / 'configs/schemas/blendshape_channels_61.csv').open() as stream:
        channels = next(csv.reader(stream))[2:54]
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
    return dict(version=VERSION, channels=channels, translations=translations)


def build(destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
    payload = data() | {'commit': commit}
    # Closing script tags in imported labels must not escape the embedded data.
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    html = (SOURCE / 'index.template.html').read_text()
    replacements = {'STYLE': (SOURCE / 'style.css').read_text(), 'DATA': 'globalThis.CALIBRATOR_DATA = ' + encoded + ';'}
    replacements.update({k.upper(): (SOURCE / f'{k}.js').read_text() for k in ('core', 'serial', 'motion', 'verification_math', 'stream', 'animation_math', 'animation_motion', 'app', 'verification', 'animation')})
    embedded = resources()
    replacements['RESOURCES'] = json.dumps(embedded,ensure_ascii=False,separators=(',', ':')).replace('<','\\u003c')
    for key, value in replacements.items():
        html = html.replace(f'/*__{key}__*/', value)
    if '/*__' in html:
        raise ValueError('Unfilled HTML placeholder')
    (destination / '标定工具.html').write_text(html, encoding='utf-8')
    delivered = ['标定工具.html', '使用说明.txt', '启动本机网页.cmd', 'serve.ps1', '第三方许可.txt']
    for name in delivered[1:]:
        raw = (SOURCE / 'delivery' / name).read_text(encoding='utf-8')
        (destination / name).write_bytes((('\ufeff' if name.endswith('.ps1') else '') + raw).replace('\r\n', '\n').replace('\n', '\r\n').encode('utf-8'))
    files = [destination / name for name in delivered]
    manifest = dict(product='翌脑科技灵巧仿生脸标定台', version=VERSION, source_commit=commit, source_worktree_dirty=dirty,
                    windows_onsite_validated=False, hardware_motion_validated=False,
                    dependencies='桌面Chrome或Edge；USB串口驱动；摄像头与串口使用权限', offline_media_and_model_embedded=True, mapping_policy='bounded-weighted-deltas/2047/v1',
                    embedded_programmes=[{k:p[k] for k in ('id','title','frames','fps','duration','sourceHash','audioHash')} for p in embedded['programmes']],
                    camera_assets=json.loads((SOURCE/'vendor.lock.json').read_text()),
                    files=[dict(path=p.relative_to(destination).as_posix(), bytes=p.stat().st_size,
                                sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in files])
    (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    archive = destination.parent / (destination.name + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as out:
        for p in [*files, destination / 'manifest.json']:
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
