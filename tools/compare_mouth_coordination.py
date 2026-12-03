#!/usr/bin/env python3
"""Offline Baigufuren A/B with a bounded-speed virtual plant; no hardware/audio."""
import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import numpy as np

from vivis.motion.mapping import direct_mouth_ids,limit_step
from vivis.motion.channel_gain import mouth_channel_gain_targets
from vivis.runtime.robot import Robot
from vivis.runtime.trajectory import load_targets
from vivis.runtime.mouth_coordination import configure,MouthCoordination


def simulate(profile,ids,trajectory,fps,enabled):
    """Assume instantaneous velocity changes and50ms complete encoder batches.

    This is deliberately a stated ideal plant, not encoder evidence or a
    prediction of silicone deformation. The same runtime coordinator is used.
    """
    contract=MouthCoordination(profile,ids,trajectory,fps)
    controller=contract if enabled else None
    motors={m['id']:m for m in profile['motors']};columns={sid:j for j,sid in enumerate(ids)}
    speed=np.array([motors[sid]['max_speed_counts_s'] for sid in ids],float)
    last=np.array([motors[sid]['neutral'] for sid in ids],float);physical=last.copy()
    direct=[columns[s] for s in direct_mouth_ids(profile)]
    rules=profile['mouth_coordination']['rules'];jaw=profile['mouth_coordination']['jaw_id']
    tol=profile['mouth_coordination']['position_tolerance_counts'];rows=[];violations=0;closure=0
    if controller:
        for stamp in (-.1,-.05):
            for sid in controller.owned:controller.observe(sid,physical[columns[sid]],stamp)
        controller.validate_start()
    extra=int(np.ceil(profile['mouth_coordination']['finish_timeout_s']*fps))
    for tick in range(len(trajectory)+(extra if enabled else 0)):
        now=tick/fps;finishing=tick>=len(trajectory);index=min(tick,len(trajectory)-1)
        if controller and tick%3==0:
            for sid in controller.owned:controller.observe(sid,physical[columns[sid]],now)
        if finishing and controller.finished(now):break
        target=trajectory[index]
        adjusted=controller.apply(target,index,now,finishing) if controller else target
        last=limit_step(last,adjusted,speed,1/fps);last[direct]=adjusted[direct]
        last=np.rint(last)
        for rule in rules:
            sid=rule['id'];required=rule['opening_position']
            violations+=int(abs(last[columns[sid]]-motors[sid]['neutral'])>tol and physical[columns[jaw]]>required+tol)
            closure+=int(not contract.at_neutral(sid,physical[columns[sid]]) and last[columns[jaw]]>required+tol)
        if controller:controller.sent({s:int(last[j]) for j,s in enumerate(ids)})
        row=dict(time_s=now,frame=index,finishing=finishing,phase=controller.diagnostic['phase'] if controller else 'off')
        for sid in (29,31,35,36):
            row.update({f'source_{sid}':float(target[columns[sid]]),f'goal_{sid}':float(last[columns[sid]]),
                        f'virtual_encoder_{sid}':float(physical[columns[sid]])})
        rows.append(row)
        physical+=np.clip(last-physical,-speed/fps,speed/fps)
    else:
        if enabled:raise RuntimeError('Virtual plant did not finish withdrawal')
    return rows,dict(enabled=enabled,audio_duration_s=len(trajectory)/fps,
        mechanical_finish_extra_s=max(0.,len(rows)/fps-len(trajectory)/fps),
        aux_goal_before_clearance_ticks=violations,closure_goal_before_withdrawal_ticks=closure,
        coordination=controller.report() if controller else {'enabled':False})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot',type=Path,default=Path('configs/robots/mojia2/robot.json'))
    parser.add_argument('--work',default='00012')
    parser.add_argument('--round-lip-gain',type=float,default=1.6)
    parser.add_argument('--jaw-forward-gain',type=float,default=3.)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();robot=Robot(args.robot);work=robot.work(args.work);profile=robot.profile(args.work)
    ids,a,fps=load_targets(work['targets'],profile,work['audio'],robot.calibration)
    a,gain=mouth_channel_gain_targets(robot,work,ids,a,fps,args.round_lip_gain,args.jaw_forward_gain)
    configure(robot,profile,'on');args.output.mkdir(parents=True,exist_ok=False)
    results={}
    for mode in ('off','on'):
        rows,report=simulate(profile,ids,a,fps,mode=='on');results[mode]=report
        with (args.output/f'{mode}.csv').open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    summary=dict(offline_simulation_only=True,no_hardware_or_audio_opened=True,
        assumptions='1200counts/s mouth speed caps; zero acceleration time; encoder batches every50ms; no load/backlash/skin model',
        calibration_sha256=robot.calibration_sha256,audio_sha256=work['audio_sha256'],
        targets_sha256=work['targets_sha256'],gain=gain,comparison=results)
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({mode:{k:v for k,v in report.items() if k!='coordination'}
                      for mode,report in results.items()},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
