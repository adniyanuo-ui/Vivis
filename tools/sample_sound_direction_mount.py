#!/usr/bin/env python3
"""Enter-guided front/left/right human DOA evidence; no audio or robot motion."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import select
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.hardware.haokai import DirectionParser,open_receiver,select_port
from vivis.speech.sound_direction import configuration,Evidence
from calibrate_sound_direction_mount import proposal


PHASES=(('front','正前方','我在前方'),('left','机器人自己的左侧','我在左方'),('right','机器人自己的右侧','我在右方'))


def summarize_phase(name,events,start,end):
    counts=Counter(e['sector'] for e in events);weights=Counter()
    for i,event in enumerate(events):
        stop=events[i+1]['received_monotonic'] if i+1<len(events) else end
        weights[event['sector']]+=max(0.,stop-event['received_monotonic'])
    covered=sum(weights.values());winner=max(weights,key=weights.get) if covered else None
    confidence=weights[winner]/covered if covered else 0.
    coverage=covered/max(end-start,1e-9)
    return dict(phase=name,started_monotonic=start,ended_monotonic=end,seconds=end-start,new_frames=len(events),candidate_sector=winner,
        fresh_frame_counts=dict(counts),held_seconds_by_sector=dict(weights),dominance=confidence,coverage=coverage,
        usable=winner is not None and confidence>=.6 and coverage>=.4,
        requested_phrases=3,phrases_automatically_verified=False)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot',choices=('mojia','mojia2','xiaoshuai'),default='mojia2')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args(argv);robot=Robot(ROOT/'configs/robots'/args.robot/'robot.json');c=configuration()
    if args.check:
        print('分步声源采样入口检查通过；不打开串口、相机、音箱或舵机。');return 0
    if not sys.stdin.isatty():raise RuntimeError('请在Orin终端直接运行，以回车标记每组采样的开始与结束')
    state=subprocess.run(['systemctl','show','vivis-p1.service','--property=MainPID','--value'],capture_output=True,text=True,check=True)
    if state.stdout.strip()!='0':raise RuntimeError('请先停止vivis-p1.service，避免占用声源串口')
    from serial.tools.list_ports import comports
    port=select_port(list(comports()),c['serial'],robot.hardware['runtime']['port'])
    directory=args.output or ROOT/'outputs/sound_direction_mount'/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    evidence=Evidence(directory,c['monitor']);receiver=None;reports=[];outcome='complete';error=None
    print('只读声源串口：'+port+'；机头保持不动，不采录音、不播放、不联网。',flush=True)
    print('证据目录：'+str(directory),flush=True)
    print('请保持音箱与旁人安静；每组说三遍，开始和结束都由您按回车，不用抄坐标。',flush=True)
    decoder=DirectionParser(c.get('verify_checksum',True))
    try:
        receiver=open_receiver(port,c['serial'])
        for name,label,words in PHASES:
            input('\n请站到'+label+'，准备好后按回车开始：')
            # Preserve and decode waiting bytes as BETWEEN-group evidence;
            # never relabel a previously held direction as this group's speech.
            for _ in range(16):
                if not receiver.in_waiting:break
                data=receiver.read(min(4096,receiver.in_waiting));evidence.raw_bytes(data)
                for frame in decoder.feed(data):evidence.event(dict(phase='between',sector=frame.sector,received_monotonic=time.monotonic()))
            start=time.monotonic();events=[]
            print('现在请自然说“'+words+'”三遍，说完后按回车结束这一组。',flush=True)
            while time.monotonic()-start<45:
                if select.select([sys.stdin],[],[],0)[0]:sys.stdin.readline();break
                data=receiver.read(min(4096,max(1,receiver.in_waiting)));now=time.monotonic()
                if data:evidence.raw_bytes(data)
                for frame in decoder.feed(data):
                    event=dict(phase=name,sector=frame.sector,received_monotonic=now)
                    events.append(event);evidence.event(event)
                    print('  收到新坐标%02d（自动记录）'%frame.sector,flush=True)
            result=summarize_phase(name,events,start,time.monotonic());reports.append(result)
            print('本组新坐标%d帧；参考值%s；%s。'%(result['new_frames'],result['candidate_sector'],
                '已保存' if result['usable'] else '证据不足或不稳定，稍后核对'),flush=True)
    except (KeyboardInterrupt,EOFError):outcome='cancelled'
    except Exception as exc:outcome='error';error=str(exc)
    finally:
        if receiver is not None:
            try:receiver.close()
            except OSError as exc:outcome='error';error=error or str(exc)
        summary=dict(robot=args.robot,port=port,outcome=outcome,error=error,phases=reports,
            statistics=decoder.statistics(),hardware_motion=False,audio_opened=False,configuration_saved=False)
        if len(reports)==3 and all(p['usable'] for p in reports):
            try:summary['proposed_mount']=proposal(*(p['candidate_sector'] for p in reports))
            except ValueError as exc:summary['calibration_review_reason']=str(exc)
        evidence.finish(summary)
    print('\n采样结束。无需手抄坐标；告诉开发者“完成了”，即可读取本目录的summary.json。',flush=True)
    print('配置未自动修改；报告：'+str(directory/'summary.json'),flush=True)
    return 0 if outcome=='complete' else 1


if __name__=='__main__':raise SystemExit(main())
