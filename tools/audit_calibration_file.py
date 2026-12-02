#!/usr/bin/env python3
"""Offline Mojia calibration filtering and comparison with an attributed readback."""
import argparse
import copy
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from vivis.motion.mapping import read_json


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def audit(calibration, eeprom, neutral=2047, tolerance=5):
    if type(neutral) is not int or not 0 <= neutral <= 4095:
        raise ValueError('Invalid neutral')
    if type(tolerance) is not int or not 0 <= tolerance <= 20:
        raise ValueError('Invalid near-neutral tolerance')
    source, scan = read_json(calibration), read_json(eeprom)
    if (scan.get('register_writes') != 0 or scan.get('motion_commands') != 0
            or scan.get('read_failures') or scan.get('corrupt_responses')
            or scan.get('servo_status_notifications')):
        raise ValueError('Need an error-free read-only EEPROM audit')
    axes = scan.get('axes', [])
    if len(axes) != 35 or {a.get('id') for a in axes} != set(range(2, 37)):
        raise ValueError('Need all35 unique Mojia axes')
    limits = {}
    for a in axes:
        sid = a['id']
        lo, hi = a.get('configured_min'), a.get('configured_max')
        if (type(sid) is not int or type(lo) is not int or type(hi) is not int
                or not 0 <= lo < hi <= 4095 or not lo <= neutral <= hi
                or a.get('model_raw') != (10760 if 31 <= sid <= 35 else 521)
                or a.get('mode') != 0 or a.get('status_register') != 0 or 'error' in a):
            raise ValueError('Invalid model/mode/limits/status for ID'+str(sid))
        limits[sid] = (lo, hi)
    with (ROOT/'configs/schemas/blendshape_channels_61.csv').open(encoding='utf-8-sig') as f:
        expected = set(next(csv.reader(f))[2:54])
    shapes = source.get('blendShapes', [])
    if (source.get('shapeSize') != 52 or len(shapes) != 52
            or {s.get('shape') for s in shapes} != expected):
        raise ValueError('Need52 unique supported shape names')
    filtered = copy.deepcopy(source)
    removed, violations = [], []
    for before, after in zip(shapes, filtered['blendShapes']):
        positions = before.get('positions')
        if not isinstance(positions, list) or type(before.get('posSize')) is not int or before['posSize'] != len(positions):
            raise ValueError('posSize mismatch: '+before['shape'])
        seen, keep = set(), []
        for p in positions:
            sid, pos = p.get('id'), p.get('position')
            if (type(sid) is not int or sid not in limits or sid in seen
                    or type(pos) is not int or not 0 <= pos <= 4095):
                raise ValueError('Invalid/duplicate endpoint: '+before['shape'])
            seen.add(sid)
            lo, hi = limits[sid]
            if not lo <= pos <= hi:
                violations.append(dict(shape=before['shape'], id=sid, position=pos, minimum=lo, maximum=hi))
            if abs(pos-neutral) <= tolerance:
                removed.append(dict(shape=before['shape'], id=sid, position=pos, delta=pos-neutral))
            else:
                keep.append(copy.deepcopy(p))
        after['positions'], after['posSize'] = keep, len(keep)
    if violations:
        raise ValueError('Calibration endpoints exceed EEPROM limits: '+json.dumps(violations, ensure_ascii=False))
    before_ids = {p['id'] for s in shapes for p in s['positions']}
    after_ids = {p['id'] for s in filtered['blendShapes'] for p in s['positions']}
    report = dict(schema_version='vivis-calibration-audit-1.0',
        source_sha256=digest(calibration), eeprom_sha256=digest(eeprom),
        eeprom_timestamp=scan.get('timestamp'), neutral=neutral, tolerance_counts=tolerance,
        inclusive=True, shape_count=52, source_entries=sum(len(s['positions']) for s in shapes),
        filtered_entries=sum(len(s['positions']) for s in filtered['blendShapes']),
        removed=removed, mapped_ids=sorted(after_ids), removed_axis_ids=sorted(before_ids-after_ids),
        newly_empty_shapes=[a['shape'] for a,b in zip(shapes,filtered['blendShapes']) if a['positions'] and not b['positions']],
        endpoint_violations=[], device_limits_verified=True, physical_motion_validated=False)
    return filtered, report, limits


def save_new(path, data):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Preserve existing file: '+str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--calibration', type=Path, required=True)
    parser.add_argument('--eeprom', type=Path, required=True)
    parser.add_argument('--neutral', type=int, default=2047)
    parser.add_argument('--tolerance', type=int, default=5)
    parser.add_argument('--filtered-output', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    destinations = [p.resolve() for p in (args.filtered_output,args.report) if p is not None]
    sources = {args.calibration.resolve(), args.eeprom.resolve()}
    if len(set(destinations)) != len(destinations) or set(destinations) & sources or any(p.exists() for p in destinations):
        raise ValueError('Output must be new and distinct from inputs/other outputs')
    filtered, report, _ = audit(args.calibration, args.eeprom, args.neutral, args.tolerance)
    if args.filtered_output:
        payload = (json.dumps(filtered,ensure_ascii=False,indent=4)+'\n').encode()
        report['filtered_sha256'] = hashlib.sha256(payload).hexdigest()
        save_new(args.filtered_output,payload)
    if args.report:
        save_new(args.report,(json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode())
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
