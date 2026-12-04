#!/usr/bin/env python3
"""Repeat the complete Mojia song with one bus owner and live eye/neck tracking."""
import argparse
import copy
import json
import os
import signal
import time
import subprocess
import re
from pathlib import Path
import numpy as np

from vivis.runtime.trajectory import load_targets, startup_target, feedback
from vivis.motion.mapping import ROOT, read_json, live_preflight,direct_mouth_ids
from vivis.runtime.playback import play, check_feedback,startup_feedback,position_feedback_tolerance
from vivis.vision.policy import TargetReceiver
from vivis.motion.ownership import tracking_profile, MojiaPlaybackGaze
from vivis.runtime.homing import (home_all,validate_home_axes,home_check,homing_feedback_motor,
                                 write_ram_verified,confirm_home_recoveries,recovery_policy)
from vivis.runtime.startup import startup_plan,restore_startup_settings
from vivis.runtime.telemetry import apply_policy,WarningRecorder,verify_sample,confirm_sensor_sample

MOUTH_IDS=(12,13,27,28,29,31)


def mouth_gain_targets(profile,ids,positions,gain):
    """Scale mouth displacement from each calibrated neutral, retaining limits."""
    if type(gain) not in (int,float) or not np.isfinite(gain) or gain<=0:
        raise ValueError('Mouth gain must be finite and positive')
    result=np.array(positions,dtype=float,copy=True)
    if result.ndim!=2 or result.shape[1]!=len(ids) or not len(result) or not np.isfinite(result).all():
        raise ValueError('Invalid mouth target matrix')
    motors={m['id']:m for m in profile['motors']};report=dict(gain=float(gain),axes=[])
    gain_ids=profile.get('mouth_gain_ids',MOUTH_IDS)
    if not gain_ids or len(set(gain_ids))!=len(gain_ids):
        raise ValueError('Invalid mouth gain axis group')
    for sid in gain_ids:
        if sid not in ids:raise ValueError(f'Missing mouth axis ID{sid}')
        j=ids.index(sid);m=motors[sid];neutral=m['neutral'];before=result[:,j].copy()
        low=max(m['safe_min'],m['device_min']);high=min(m['safe_max'],m['device_max'])
        if not low<=neutral<=high:raise ValueError(f'ID{sid}: neutral outside mouth command limits')
        with np.errstate(over='ignore',invalid='ignore'):
            scaled=neutral+(before-neutral)*gain
        if not np.isfinite(scaled).all():raise ValueError('Mouth gain overflow')
        limited=np.clip(scaled,low,high);result[:,j]=limited
        report['axes'].append(dict(id=sid,neutral=neutral,limits=[low,high],
            original_range=[float(before.min()),float(before.max())],
            requested_range=[float(scaled.min()),float(scaled.max())],
            output_range=[float(limited.min()),float(limited.max())],
            clipped_frames=int(np.count_nonzero(scaled!=limited)),total_frames=len(result)))
    return result,report


def configure_show_volume(device):
    """Three times the recorded original output amplitude, without PCM clipping.

    Fixed reference: USB Speaker step15=-22.5dB. Step23=-10.5dB gives +12dB;
    a 0.7536 digital trim makes the net amplitude factor exactly 3. Repeated
    invocations set the same value rather than multiplying the current volume.
    """
    import sounddevice as sd
    info=sd.query_devices(device,'output')
    match=re.search(r'\(hw:(\d+),\d+\)',info['name'])
    if 'USB Audio Device' not in info['name'] or match is None:
        raise RuntimeError('Expected the reviewed USB Audio Device ALSA output')
    card=match.group(1)
    before=subprocess.run(['amixer','-c',card,'sget','Speaker'],check=True,capture_output=True,text=True).stdout
    if 'Limits: Playback 0 - 30' not in before:
        raise RuntimeError('USB speaker scale changed; review volume before playback')
    after=subprocess.run(['amixer','-c',card,'sset','Speaker','23','unmute'],check=True,capture_output=True,text=True).stdout
    levels=re.findall(r'Playback 23 \[\d+%\] \[(-?[\d.]+)dB\] \[on\]',after)
    if len(levels)!=2 or any(abs(float(v)+10.5)>.01 for v in levels):
        raise RuntimeError('USB speaker volume readback does not match -10.5dB')
    gain=3./10**(12/20)
    return gain,dict(reference_step=15,reference_db=-22.5,speaker_step=23,speaker_db=-10.5,
                     digital_trim=gain,output_amplitude_factor=3.,before=before,after=after)


def prepare(config,profile,ids,positions,authorize_tongue=False,mouth_gain=1.,telemetry_policy=None,mode='eyes-neck',mouth_command_mode=None,audio_required=True):
    if mode not in ('face','eyes','eyes-neck'):
        raise ValueError('Unknown developer mode')
    if mouth_command_mode is None:mouth_command_mode=profile.get('default_mouth_command_mode','limited')
    if mouth_command_mode not in ('limited','lips-direct'):
        raise ValueError('Unknown mouth command mode')
    extra=profile.get('additional_monitor_ids',[32,33,34])
    monitored=list(ids)+list(extra)
    if len(set(monitored))!=len(monitored):raise ValueError('Repeated motor ownership')
    if mode=='face':
        p=copy.deepcopy(profile)
        p['diagnostic_command_ids']=[sid for sid in profile['diagnostic_command_ids']
                                     if sid not in profile.get('held_eye_ids',[7,8,22,23])]
        p.update(gaze_owner_ids=[],held_eye_ids=profile.get('held_eye_ids',[7,8,22,23]),
                 held_neck_ids=profile.get('held_neck_ids',[32,33,34]))
    else:
        p=tracking_profile(config,profile,monitored,neck=mode=='eyes-neck')
    p['developer_mode']=mode
    # Allow UART transmission and servo broadcast parsing to finish before a
    # feedback query. The SDK accounts for wire time in addition to this gap.
    p['post_goal_quiet_ms']=1
    p['scheduled_feedback']=True
    motors={m['id']:m for m in p['motors']}
    if authorize_tongue:
        tongue_tolerance=p.get('tongue_recovery_settle_tolerance_counts',40)
        if type(tongue_tolerance) is not int or not 1<=tongue_tolerance<=40:
            raise ValueError('Invalid configured tongue recovery tolerance')
        # Existing operator authorization for ID29 only; preserve hardware
        # alarms and device temperature ceiling. Never globally disable guards.
        motors[29].update(max_load_raw=1023,max_temperature_c=80,initial_settle_tolerance_counts=tongue_tolerance)
        p['acceptance_exception']=dict(id=29,load_threshold_raw=1023,temperature_ceiling_c=80,
                                      initial_settle_tolerance_counts=tongue_tolerance,
                                      basis='Authorized ID29 observation; measured 36-count startup residual within device feedback range')
    if telemetry_policy is not None:
        apply_policy(p,telemetry_policy)
        if authorize_tongue:
            p['acceptance_exception']=dict(id=29,initial_settle_tolerance_counts=tongue_tolerance,
                basis='Existing authorized startup residual; load/temperature use the common telemetry policy')
        if authorize_tongue and 'tongue_recovery_settle_tolerance_counts' in p:
            p['acceptance_exception']['basis']='Per-robot tongue recovery tolerance; device feedback corridor remains mandatory'
    trajectory=np.column_stack([positions,*[np.full(len(positions),motors[sid]['neutral']) for sid in extra]])
    for sid in p['gaze_owner_ids']:trajectory[:,monitored.index(sid)]=motors[sid]['neutral']
    for sid in p.get('held_eye_ids',[]):
        if sid in monitored:trajectory[:,monitored.index(sid)]=motors[sid]['neutral']
    if p.get('exclude_held_axes_from_session',False):
        held=set(p['held_eye_ids'])|set(p['held_neck_ids'])
        columns=[j for j,sid in enumerate(monitored) if sid not in held]
        monitored=[monitored[j] for j in columns];trajectory=trajectory[:,columns]
        p['motors']=[m for m in p['motors'] if m['id'] in monitored]
        p['diagnostic_command_ids']=[sid for sid in p['diagnostic_command_ids'] if sid in monitored]
    trajectory,p['mouth_gain_report']=mouth_gain_targets(p,monitored,trajectory,mouth_gain)
    p['mouth_motion_gain']=mouth_gain
    direct=direct_mouth_ids(p) if mouth_command_mode=='lips-direct' else []
    if mouth_command_mode=='lips-direct' and (not direct or len(set(direct))!=len(direct)
            or any(type(sid) is not int or sid not in p['diagnostic_command_ids'] for sid in direct)
            or set(direct)&set(p['gaze_owner_ids'])):
        raise ValueError('Direct mouth commands require calibrated, exclusively owned mouth axes')
    p.update(mouth_command_mode=mouth_command_mode,direct_position_ids=direct)
    live_preflight(p,monitored,audio_required=audio_required)
    return p,monitored,trajectory


def tongue_at_startup_goal(position,motor,*,allow_feedback_tolerance=True):
    """Apply the same encoder margin as playback, independently of settling.

    Mechanical clearance and the enabled-axis fast path can request strict
    device bounds; a margin-only arrival still needs two fresh checked reads.
    """
    low=max(motor.get('feedback_min',motor['safe_min']),motor.get('device_min',motor['safe_min']))
    high=min(motor.get('feedback_max',motor['safe_max']),motor.get('device_max',motor['safe_max']))
    margin=position_feedback_tolerance(motor) if allow_feedback_tolerance else 0
    return (max(0,low-margin)<=position<=min(4095,high+margin)
            and abs(position-motor['neutral'])<=motor.get('initial_settle_tolerance_counts',20))


def recover_tongue(bus,motor,guard,events,speed=1000):
    s=bus.snapshot(29)
    if s['model_raw']!=521 or s['mode']!=0 or not 0<=s['position_raw']<=4095:
        raise RuntimeError('ID29 startup hardware mismatch')
    if (s['configured_min'],s['configured_max'])!=(motor['device_min'],motor['device_max']):
        raise RuntimeError('ID29 device limits changed')
    margin=position_feedback_tolerance(motor)
    envelope={**motor,'feedback_min':max(0,min(s['position_raw'],motor['device_min']-margin)),
              'feedback_max':min(4095,max(s['position_raw'],motor['device_max']+margin))}
    warnings=WarningRecorder(events)
    def checked(state):
        fresh,alerts=verify_sample(bus.feedback,29,state,lambda sample:check_feedback(29,sample,envelope),
            motor.get('telemetry_policy'),events,should_stop=lambda:guard() or False)
        warnings.observe(29,fresh,alerts)
        return fresh
    checked(feedback(s))
    if s['torque_enable']==1 and tongue_at_startup_goal(s['position_raw'],motor,allow_feedback_tolerance=False):return
    guard();bus.goals({29:2047},{29:speed})
    if bus.read(29,40,1)==b'\x00':
        events.append(dict(kind='enable',**write_ram_verified(bus,29,40,1)))
    guard();bus.goals({29:2047},{29:speed});deadline=time.monotonic()+10;healthy=0;f=feedback(s)
    while time.monotonic()<deadline:
        guard();f=checked(bus.feedback(29));ready=tongue_at_startup_goal(f['position'],motor)
        events.append({**f,'startup_goal_ready':ready})
        healthy=healthy+1 if ready else 0
        if healthy>=2:
            check_feedback(29,f,motor)
            if not motor['device_min']<=f['position']<=motor['device_max']:
                margin=position_feedback_tolerance(motor)
                events.append(dict(kind='tongue_feedback_tolerance',target=2047,position=f['position'],
                    feedback_tolerance_counts=margin,device_limits=[motor['device_min'],motor['device_max']]))
                print(f'ID29 回中确认：目标2047，反馈{f["position"]}；已核验{margin}计数反馈容差',flush=True)
            return
        time.sleep(.1)
    raise RuntimeError(f'ID29 did not reach its authorized startup corridor: '
        f'target=2047 position={f["position"]} tolerance={motor["initial_settle_tolerance_counts"]} '
        f'device_limits=[{motor["device_min"]},{motor["device_max"]}] '
        f'feedback_tolerance={position_feedback_tolerance(motor)} '
        f'load={f["load_raw"]&1023} temperature={f["temperature_c"]} status={f["status_register"]}')


def recovery_clearance_plan(inventory,motors):
    """Machine-specific coupling is configured with the homing inventory."""
    c=inventory.get('recovery_clearance')
    if c is None:return None
    sid=c['moving_id'];recovering=c['recovering_id']
    if sid==recovering or sid not in motors or recovering not in motors:
        raise ValueError('Invalid recovery clearance ownership')
    position=c['position'];speed=c['max_speed_counts_s'];tolerance=c['settle_tolerance_counts']
    m=motors[sid]
    if (type(position) is not int or not max(m['safe_min'],m['device_min'])<=position<=min(m['safe_max'],m['device_max'])
            or type(speed) is not int or not 1<=speed<=m['max_speed_counts_s']
            or type(tolerance) is not int or not 1<=tolerance<=40):
        raise ValueError('Recovery clearance exceeds reviewed position/speed/tolerance limits')
    axis=dict(id=sid,neutral=position,neutral_confirmed=True,model_raw_expected=m['model_raw_expected'])
    return c,axis,{**m,'neutral':position,'initial_settle_tolerance_counts':tolerance}


def prepare_recovery_clearance(bus,plan,snapshots,motors,guard,report,home_speed,position_recovery=None):
    if plan is None:return
    c,axis,motor=plan;states={s['id']:s for s in snapshots}
    recovering=states[c['recovering_id']];m=motors[c['recovering_id']]
    if tongue_at_startup_goal(recovering['position_raw'],m,allow_feedback_tolerance=False):
        report.update(required=False)
        return
    report.update(required=True,reason='Off-center recovery axis requires the configured mechanical clearance')
    print(f'RECOVERY CLEARANCE ID{axis["id"]} -> {axis["neutral"]} before ID{c["recovering_id"]} recovery',flush=True)
    home_all(bus,[axis],{axis['id']:motor},guard,report,min(home_speed,c['max_speed_counts_s']),
             keep_enabled=[axis['id']],telemetry_policy=motor.get('telemetry_policy'),position_recovery=position_recovery)


def prepare_round(args,profile,ids,home_axes,hardware_preset,clearance_plan,telemetry_policy,guard,report,directory,publish):
    """Report read-only self-check separately from tuning writes and homing."""
    action=getattr(args,'preparation_action','startup')
    session=getattr(args,'motion_session',None)
    if session is not None:session.read(check_port=False)
    if action=='resume':
        if session is None:raise RuntimeError('Managed resume requires startup evidence')
        guard();session.read(require_ready=True)
        if args.authorized_tongue_observation:
            # Mojia's established tongue unload needs its physical jaw-clearance
            # interlock on reacquisition. Reuse it without centering the head.
            from vivis.hardware.feetech.sdk import OfficialSDKBus
            bus=OfficialSDKBus(profile['port'],profile['baud'],transaction_timeout_ms=20,
                               snapshot_chunk_bytes=profile.get('snapshot_chunk_bytes'))
            try:
                motors={m['id']:m for m in profile['motors']}
                snapshots=[bus.snapshot(sid) for sid in (29,31)]
                for snapshot in snapshots:session.validate_snapshot(snapshot)
                report['tongue_cleanup_required']=True
                tongue=snapshots[0];motor=motors[29]
                if (not tongue['torque_enable'] or abs(tongue['position_raw']-motor['neutral'])>motor.get('initial_settle_tolerance_counts',20)
                        or not motor['device_min']<=tongue['position_raw']<=motor['device_max']):
                    prepare_recovery_clearance(bus,clearance_plan,snapshots,motors,guard,
                        report.setdefault('recovery_clearance',{}),args.home_speed,getattr(args,'home_position_recovery',None))
                    recover_tongue(bus,motor,guard,report.setdefault('startup_events',[]),speed=min(args.home_speed,motor['max_speed_counts_s']))
                    jaw=next(a for a in home_axes if a['id']==31)
                    home_all(bus,[jaw],{31:motors[31]},guard,report.setdefault('jaw_recovery',{}),args.home_speed,
                        {31:motors[31]['max_speed_counts_s']},keep_enabled=[31],telemetry_policy=telemetry_policy)
            finally:bus.close()
        report.update(self_check=dict(state='reused',performed=False),homing=dict(completed=False,required=False),
                      preparation_phase='ready',preparation_completed=True)
        print('RESUME READY 已复用本次启动自检；不重复回中，实时反馈保护继续',flush=True)
        return
    if action not in ('startup','standby','inspect'):raise ValueError('Invalid preparation action')
    prefix='HOME GUARD' if action=='standby' else 'SELF-CHECK'
    check=dict(state='running',axis_ids=[a['id'] for a in home_axes],
               excluded_ids=list(profile.get('excluded_actuator_ids',[])),checked_ids=[])
    report.update(self_check=check,preparation_phase='self_check',preparation_completed=False,active_ids=list(ids))
    print(f'{prefix} START 舵机状态核验：{len(home_axes)}轴；排除{check["excluded_ids"]}（不检查、不发送指令）',flush=True)
    try:
        if set(check['axis_ids'])&set(check['excluded_ids']) or set(ids)&set(check['excluded_ids']):
            raise ValueError('Excluded actuator entered preparation inventory')
        publish('self_check')
        _prepare_round(args,profile,ids,home_axes,hardware_preset,clearance_plan,telemetry_policy,guard,report,directory,publish)
        if action=='startup' and session is not None:session.initialized(report)
        report.update(preparation_phase='ready',preparation_completed=True,preparation_action=action)
        print('INSPECTION COMPLETE 只读巡检通过' if action=='inspect' else
              'PREPARE COMPLETE 回中核验完成' if action=='standby' else
              'PREPARE COMPLETE 自检通过，参数核验及回中完成',flush=True)
    except BaseException as exc:
        from vivis.runtime.cancellation import operator_cancelled
        cancelled=operator_cancelled(exc)
        if check['state']=='running':
            check.update(state='cancelled' if cancelled else 'failed',error=str(exc))
            found=re.search(r'(?:ID|Servo\s+|^)(\d+)(?::|\b)',str(exc))
            if found:check['failed_axis']=int(found.group(1))
            print((prefix+' CANCELLED 自检取消：' if cancelled else prefix+' FAIL 自检失败：')+str(exc),flush=True)
        report['preparation_error']=str(exc)
        report['preparation_completed']=False
        print(f'PREPARE {"CANCELLED" if cancelled else "FAILED"} 准备阶段{report["preparation_phase"]}：{exc}',flush=True)
        raise


def _prepare_round(args,profile,ids,home_axes,hardware_preset,clearance_plan,telemetry_policy,guard,report,directory,publish):
    """Fresh full-inventory checks, tuning restoration and homing for one round."""
    home_ids=[a['id'] for a in home_axes];home_neutrals={a['id']:a['neutral'] for a in home_axes}
    motors={m['id']:m for m in profile['motors']}
    action=getattr(args,'preparation_action','startup');session=getattr(args,'motion_session',None)
    report.update(startup_events=[],homing={})
    warning_recorder=WarningRecorder(report.setdefault('telemetry_warnings',[]))
    bus=None
    try:
        guard()
        print(f'TELEMETRY load>{telemetry_policy["load_warning_raw"]}: warning; '
              f'temperature>{telemetry_policy["temperature_warning_c"]}C: warning; '
              f'temperature>{telemetry_policy["temperature_stop_c"]}C: stop after '
              f'{telemetry_policy.get("temperature_stop_consecutive_samples",1)} consecutive samples; hardware protection preserved',flush=True)
        if args.usb_volume_times_three and not args.home_only:
            profile['audio_gain'],report['audio_volume']=configure_show_volume(profile['audio_device'])
            (directory/'profile.json').write_text(json.dumps(profile,ensure_ascii=False,indent=2)+'\n')
        from vivis.hardware.feetech.sdk import OfficialSDKBus
        bus=OfficialSDKBus(profile['port'],profile['baud'],transaction_timeout_ms=20,
                           feedback_mode=profile.get('feedback_mode','block'),
                           post_goal_quiet_ms=profile.get('post_goal_quiet_ms',0),
                           trace_path=directory/'homing_serial_trace.json',
                           snapshot_chunk_bytes=profile.get('snapshot_chunk_bytes'))
        snapshot_deadline=time.monotonic()+10
        snapshots=[];report['startup_snapshots']=snapshots
        for sid in home_ids:
            snapshots.append(startup_feedback(bus.snapshot,sid,snapshot_deadline,
                report.setdefault('startup_communication_recoveries',[]),should_stop=lambda:guard() or False))
        validate_home_axes(home_axes,snapshots)
        original_speeds={s['id']:int.from_bytes(bytes.fromhex(s['state_40_70_hex'])[6:8],'little') for s in snapshots}
        report['startup_snapshots']=snapshots
        position_policy=getattr(args,'home_position_recovery',None)
        position_plans,confirmed=confirm_home_recoveries(bus,snapshots,position_policy,guard,
            report.setdefault('disabled_position_recoveries',[]),telemetry_policy)
        def check_startup_sample(sid,snapshot,validate):
            initial=confirmed.get(sid,feedback(snapshot))
            if getattr(args,'home_sensor_fault_confirmation',False):
                limits=dict(min_voltage_raw=snapshot['configured_min_voltage_raw'],max_voltage_raw=snapshot['configured_max_voltage_raw'])
                return confirm_sensor_sample(bus.feedback,sid,initial,lambda sample:validate(sample,True),
                    telemetry_policy,limits,report.setdefault('startup_sensor_fault_confirmations',[]),
                    should_stop=lambda:guard() or False)
            return verify_sample(bus.feedback,sid,initial,lambda sample:validate(sample,False),telemetry_policy,
                report.setdefault('sensor_confirmations',[]),should_stop=lambda:guard() or False)
        # Review every axis before making any startup write.
        for s in snapshots:
            sid=s['id']
            if sid not in motors:
                fresh,alerts=check_startup_sample(sid,s,
                    lambda sample,defer:home_check(sample,s,home_neutrals[sid],20,telemetry_policy,
                                                  position_plans.get(sid),defer_sensor_faults=defer))
                warning_recorder.observe(sid,fresh,alerts)
                report['self_check']['checked_ids'].append(sid)
                continue
            m=motors[sid]
            recovery=sid==29 and s['torque_enable']==0 and args.authorized_tongue_observation
            if (s['configured_min'],s['configured_max'])!=(m['device_min'],m['device_max']):
                raise RuntimeError(f'ID{sid}: device limits changed; '
                    f'actual=[{s["configured_min"]},{s["configured_max"]}] '
                    f'expected=[{m["device_min"]},{m["device_max"]}]; review home/task configuration')
            if recovery:
                startup_target(s,m,False,True)
                # Disabled tongue recovery deliberately permits its existing
                # passive position corridor, but not an unchecked sensor or
                # servo alarm before the jaw-clearance command is issued.
                health_motor={**m,'feedback_min':0,'feedback_max':4095}
                fresh,alerts=check_startup_sample(sid,s,
                    lambda sample,defer:check_feedback(sid,sample,health_motor,defer_sensor_faults=defer))
                warning_recorder.observe(sid,fresh,alerts)
            if not recovery:
                # The explicitly requested all-axis home primes disabled axes
                # at measured positions before enabling; playback still requires torque.
                def validate(sample,defer):
                    home_check(sample,s,m['neutral'],m.get('initial_settle_tolerance_counts',20),telemetry_policy,position_plans.get(sid),
                        feedback_tolerance_counts=m.get('position_feedback_tolerance_counts',0),defer_sensor_faults=defer)
                    return check_feedback(sid,sample,homing_feedback_motor(m,s,position_plans.get(sid)),defer_sensor_faults=defer)
                fresh,alerts=check_startup_sample(sid,s,validate)
                warning_recorder.observe(sid,fresh,alerts)
            report['self_check']['checked_ids'].append(sid)
        if hardware_preset is not None:
            # Validate the complete inventory before the first parameter write.
            startup_plan(hardware_preset,snapshots,args.home_speed)
        if action=='inspect':
            if session is not None and session.read(check_port=False).get('ready'):
                for snapshot in snapshots:session.validate_snapshot(snapshot)
        if action=='standby':
            if session is None:raise RuntimeError('Managed return requires startup evidence')
            for snapshot in snapshots:session.validate_snapshot(snapshot)
            original_speeds.update({a['id']:a['speed_raw'] for a in hardware_preset['axes']})
        report['self_check']['state']='passed'
        print(f'{"HOME GUARD" if action=="standby" else "SELF-CHECK"} PASS '+
              ('回中前状态核验通过：' if action=='standby' else '舵机自检通过：')+
              f'{len(home_ids)}/{len(home_ids)}轴；排除轴不计入通过数',flush=True)
        if action=='inspect':return
        report['preparation_phase']='hardware_setup'
        if hardware_preset is not None and action=='startup':
            original_speeds=restore_startup_settings(bus,hardware_preset,snapshots,args.home_speed,
                guard,report.setdefault('hardware_restore',{}))
            print('STARTUP hardware tuning restored and verified; homing speed remains capped',flush=True)
        report['preparation_phase']='homing'
        if args.authorized_tongue_observation:
            report['tongue_cleanup_required']=True
            prepare_recovery_clearance(bus,clearance_plan,snapshots,motors,guard,
                report.setdefault('recovery_clearance',{}),args.home_speed,position_policy)
            recover_tongue(bus,motors[29],guard,report['startup_events'],speed=min(args.home_speed,motors[29]['max_speed_counts_s']))
        publish('homing')
        print(f'HOME {len(home_axes)} AXES START speed_cap={args.home_speed}',flush=True)
        home_all(bus,home_axes,motors,guard,report['homing'],args.home_speed,original_speeds,keep_enabled=ids,
                 telemetry_policy=telemetry_policy,position_recovery=position_policy,
                 sensor_fault_confirmation=getattr(args,'home_sensor_fault_confirmation',False))
        if report['homing'].get('trajectory_skipped'):
            print('HOME ALREADY SETTLED; neutral goals and two feedback passes verified; no empty trajectory',flush=True)
        print('HOME COMPLETE; original speed settings restored',flush=True)
        bus.close();bus=None
    finally:
        if bus is not None:bus.close()


def unload_tongue(profile,report):
    """Established per-run ending: unload ID29, retain the neck's holding torque."""
    from vivis.hardware.feetech.sdk import OfficialSDKBus
    bus=OfficialSDKBus(profile['port'],profile['baud'],transaction_timeout_ms=20)
    try:
        result,status=bus.sdk.write1ByteTxRx(29,40,0)
        report['tongue_disabled_after']=bus.read(29,40,1)==b'\x00'
        report['tongue_disable_result']=[result,status]
        if not report['tongue_disabled_after'] or status:
            raise RuntimeError('ID29 end-of-round unload could not be verified')
    finally:bus.close()


def main(argv=None,vision_readiness=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot',type=Path,help='Developer robot definition; resolves canonical hardware and work assets')
    parser.add_argument('--work',default='wz2')
    parser.add_argument('--mode',choices=('face','eyes','eyes-neck'),default='eyes-neck')
    parser.add_argument('--camera',choices=('left','right'),help='Default from the selected robot')
    parser.add_argument('--camera-device',help='Explicit video capture node, required for an unconfigured camera')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--repeat',type=int,default=3)
    parser.add_argument('--mouth-gain',type=float,default=1.,help='Mouth displacement multiplier, clipped to existing command limits')
    parser.add_argument('--round-lip-gain',type=float,default=1.,help='Runtime MouthFunnel/MouthPucker channel multiplier')
    parser.add_argument('--jaw-forward-gain',type=float,default=1.,help='Runtime JawForward channel multiplier')
    parser.add_argument('--mouth-speed',type=int,help='Task RAM speed preset for calibrated mouth axes')
    parser.add_argument('--mouth-command-mode',choices=('limited','lips-direct'),
                        help='Default from robot; lips-direct uses its calibrated direct group, keeping hardware speed and homing')
    parser.add_argument('--home-speed',type=int,default=60,help='Temporary neutral homing speed cap in counts/s')
    parser.add_argument('--home-only',action='store_true',help='Home all inventory axes; no camera, audio or task execution')
    parser.add_argument('--face-fps',type=int,choices=(30,60),default=60,
                        help='Facial song sampling; eye/neck control remains at the source 60 Hz')
    parser.add_argument('--control-fps',type=int,choices=(30,60),default=60,
                        help='Actual combined control rate; source timing and audio stay unchanged')
    parser.add_argument('--baud',type=int,choices=(250000,500000,1000000),
                        help='Host baud; all servos must already be verified at this baud')
    parser.add_argument('--upstream-trajectory',choices=('on','off'),help='Optional ID32 upstream trajectory planning')
    parser.add_argument('--parallel-neck',choices=('on','off'),help='ID33/34 coupled pitch and light roll')
    parser.add_argument('--stage-neck',action='store_true',help='Play the verified authored neck score, with one actuator owner')
    parser.add_argument('--authorized-tongue-observation',action='store_true')
    parser.add_argument('--usb-volume-times-three',action='store_true',help='Use the saved original USB volume reference, never cumulative gain')
    parser.add_argument('--hold-vertical-eyes',action='store_true',help='Hold ID7/22: neither song nor tracking may send them position commands')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--session-stop-file',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--audio-reference-port',type=int,help=argparse.SUPPRESS)
    parser.add_argument('--board-reference-device',help=argparse.SUPPRESS)
    parser.add_argument('--session-id',help=argparse.SUPPRESS)
    parser.add_argument('--soft-audio-cancel-ms',type=int,default=0,help=argparse.SUPPRESS)
    parser.add_argument('--compact-logs',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    if args.stage_neck and (args.mode!='face' or args.home_only):
        parser.error('Authored stage neck requires face mode and a complete work')
    if not 1<=args.repeat<=20:parser.error('Repeat must be 1..20')
    if not 1<=args.home_speed<=32767:parser.error('Home speed must be within 1..32767')
    from vivis.runtime.robot import Robot
    robot=Robot(args.robot)
    from vivis.runtime.motion_session import preparation_action
    args.motion_session,args.preparation_action=preparation_action(robot)
    robot.require_mode(args.mode)
    if args.mouth_speed is not None:robot.set_mouth_speed(args.mouth_speed)
    work=robot.work(args.work)
    args.targets,args.audio=work['targets'],work['audio']
    original=robot.profile(args.work)
    managed=os.environ.get('VIVIS_MANAGED_SESSION')=='1'
    if managed:original['exclude_held_axes_from_session']=True
    if args.stage_neck:
        # The same position loop owns face + neck. Gaze never owns these axes.
        original['additional_monitor_ids']=[32,33,34]
        original['held_neck_ids']=[]
        original['exclude_held_axes_from_session']=True
    config=robot.tracking(args.camera,args.camera_device or ('unused' if args.mode=='face' else None))
    from vivis.motion.upstream import configure
    trajectory_settings=configure(config,args.mode,args.upstream_trajectory,args.home_only)
    from vivis.vision.parallel_follow import configure as configure_parallel
    parallel_settings=configure_parallel(config,args.mode,args.parallel_neck,args.home_only)
    from vivis.vision.independent_follow import configure as configure_independent
    independent_settings=configure_independent(config,args.mode,args.home_only)
    telemetry_policy=robot.telemetry()
    calibration=robot.calibration
    if args.hold_vertical_eyes:
        config['control']['vertical_enabled']=False
        config['control']['axes']=[a for a in config['control']['axes'] if a['id'] not in (7,22)]
        config['control']['held_eye_ids']=[7,22]
    ids,positions,fps=load_targets(args.targets,original,args.audio,calibration)
    from vivis.motion.channel_gain import mouth_channel_gain_targets
    positions,channel_gain_report=mouth_channel_gain_targets(robot,work,ids,positions,fps,
                                                           args.round_lip_gain,args.jaw_forward_gain)
    original['round_lip_gain_report']=channel_gain_report
    profile,ids,trajectory=prepare(config,original,ids,positions,args.authorized_tongue_observation,args.mouth_gain,telemetry_policy,args.mode,args.mouth_command_mode)
    stage_report=None
    if args.stage_neck:
        from vivis.motion.stage import compile_stage_neck
        neck_positions,stage_report=compile_stage_neck(robot,work,len(trajectory),fps)
        if set((32,33,34))&set(profile['gaze_owner_ids']):raise ValueError('Stage neck conflicts with gaze owner')
        for column,sid in enumerate((32,33,34)):
            trajectory[:,ids.index(sid)]=neck_positions[:,column]
        profile['diagnostic_command_ids']=list(ids)
        profile['stage_neck_report']=stage_report
        if stage_report['topology']=='rotary_parallel':profile['coordinated_goal_ids']=[33,34]
        live_preflight(profile,ids)
    if fps!=60:parser.error('The reviewed combined controller requires the 60 FPS source')
    profile['face_update_hz']=min(args.face_fps,args.control_fps)
    profile['control_hz']=args.control_fps
    profile['snapshot_chunk_bytes']=2
    if not 0<=args.soft_audio_cancel_ms<=100:parser.error('Invalid audio cancellation fade')
    if args.soft_audio_cancel_ms:profile['soft_audio_cancel_ms']=args.soft_audio_cancel_ms
    if args.compact_logs:profile.update(retain_event_limit=600,capture_serial_trace=False)
    if args.session_stop_file is not None:profile['session_stop_file']=str(args.session_stop_file.resolve())
    if args.audio_reference_port is not None:
        if not 1024<=args.audio_reference_port<=65535 or not args.session_id:parser.error('Invalid audio reference session')
        profile['audio_reference']=dict(host='127.0.0.1',port=args.audio_reference_port,session_id=args.session_id)
    if args.board_reference_device is not None:profile['board_reference_device']=args.board_reference_device
    if args.baud is not None:profile['baud']=args.baud
    home_inventory=robot.home(args.mode)
    if args.stage_neck:
        existing={a['id'] for a in home_inventory['axes']}
        home_inventory['axes'] += [a for a in robot.home('eyes-neck')['axes'] if a['id'] in (32,33,34) and a['id'] not in existing]
    if args.stage_neck or managed:
        home_inventory['axes']=[a for a in home_inventory['axes'] if a['id'] in ids]
    if profile.get('exclude_held_axes_from_session') and not args.home_only:
        held=set(profile.get('held_eye_ids',[]))|set(profile.get('held_neck_ids',[]))
        home_inventory['axes']=[a for a in home_inventory['axes'] if a['id'] not in held]
    args.home_position_recovery=recovery_policy(home_inventory.get('disabled_position_recovery'))
    args.home_sensor_fault_confirmation=home_inventory.get('sensor_fault_confirmation',False)
    if args.home_sensor_fault_confirmation and not telemetry_policy.get('sensor_fault_confirmation'):
        parser.error('Homing sensor confirmation requires the shared telemetry confirmation policy')
    home_axes=home_inventory['axes'];home_ids=[a['id'] for a in home_axes]
    if (len(set(home_ids))!=len(home_ids) or not set(ids)<=set(home_ids)
            or any(type(a.get('neutral')) is not int or a.get('neutral_confirmed') is not True for a in home_axes)):
        parser.error('Home inventory must cover every task axis with confirmed neutrals')
    motors={m['id']:m for m in profile['motors']}
    clearance_plan=recovery_clearance_plan(home_inventory,motors)
    if profile.get('exclude_held_axes_from_session') and not args.home_only and set(home_ids)!=set(ids):
        parser.error('Home inventory must match session axes; held axes must remain untouched')
    hardware_preset=robot.startup(active_ids=motors,inventory_ids=home_ids) if not args.home_only else None
    if hardware_preset is not None:
        expected={a['id']:a for a in hardware_preset['axes']}
        if set(expected)!=set(motors) or any(expected[sid]['speed_raw']!=m['max_speed_counts_s'] for sid,m in motors.items()):
            parser.error('Startup hardware inventory/speeds differ from task profile')
    if any(a['neutral']!=motors[a['id']]['neutral'] for a in home_axes if a['id'] in motors):
        parser.error('Home inventory and task neutrals differ')
    if args.check:
        print(json.dumps(dict(offline_valid=True,monitored=ids,commanded=profile['diagnostic_command_ids'],
                             gaze_owner_ids=profile['gaze_owner_ids'],fps=fps,repeat=args.repeat,
                             face_fps=profile['face_update_hz'],control_fps=args.control_fps,baud=profile['baud'],
                             snapshot_chunk_bytes=profile['snapshot_chunk_bytes'],
                             scheduled_feedback=profile['scheduled_feedback'],
                             home_ids=home_ids,home_speed=args.home_speed,home_only=args.home_only,
                             disabled_position_recovery=args.home_position_recovery,
                             home_sensor_fault_confirmation=args.home_sensor_fault_confirmation,
                             hardware_preset=str(robot.resolve('hardware')) if hardware_preset is not None else None,
                             telemetry_policy=telemetry_policy,
                             repeat_mode='independent_full_cycle',preparation_each_round=True,
                             developer_mode=args.mode,camera_required=args.mode!='face' and not args.home_only,
                             mouth_gain_report=profile['mouth_gain_report'],
                             round_lip_gain_report=profile['round_lip_gain_report'],
                             mouth_speed_override=profile.get('mouth_speed_override'),
                             mouth_command_mode=profile['mouth_command_mode'],direct_position_ids=profile['direct_position_ids'],
                             work_neck_status=work.get('neck_status'),neck_score_applied=args.stage_neck,stage_neck=stage_report,
                             acceleration_control='servo_register_41',
                             upstream_trajectory=trajectory_settings,
                             parallel_neck=parallel_settings['enabled'],
                             independent_neck=independent_settings['enabled'],
                             volume_times_three=args.usb_volume_times_three and not args.home_only)))
        return
    args.output.mkdir(parents=True,exist_ok=False)
    for name,data in [('config',config),('profile',profile),('home_inventory',home_inventory)]:
        (args.output/f'{name}.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    if hardware_preset is not None:
        (args.output/'hardware_preset.json').write_text(json.dumps(hardware_preset,ensure_ascii=False,indent=2)+'\n')
    (args.output/'mouth_gain_report.json').write_text(json.dumps(profile['mouth_gain_report'],indent=2)+'\n')
    stop_file=ROOT/'outputs/STOP';stopped=False
    def stop(*_):
        nonlocal stopped
        stopped=True
    handlers={sig:signal.signal(sig,stop) for sig in (signal.SIGINT,signal.SIGTERM)}
    def guard():
        if stopped or stop_file.exists() or args.session_stop_file is not None and args.session_stop_file.exists():
            raise RuntimeError('Operator stop')
        if vision_readiness is not None:vision_readiness.check()
    summary=dict(completed=False,rounds=[],error=None,startup_events=[],tongue_disabled_after=False,mouth_motion_gain=args.mouth_gain)
    summary.update(repeat_mode='independent_full_cycle',requested_rounds=args.repeat,cleanup_attempted=False,
                   control_hz=args.control_fps,baud=profile['baud'],source_fps=fps,developer_mode=args.mode,
                   upstream_trajectory=trajectory_settings)
    summary['parallel_neck_enabled']=parallel_settings['enabled']
    summary['mouth_command_mode']=profile['mouth_command_mode']
    summary['work_neck_status']=work.get('neck_status')
    summary['stage_neck']=stage_report
    summary['round_lip_gain_report']=profile['round_lip_gain_report']
    summary['mouth_speed_override']=profile.get('mouth_speed_override')
    summary['homing']={}
    status_path=ROOT/'outputs/runtime/control_status.json'
    status_path.parent.mkdir(parents=True,exist_ok=True)
    def publish(state, error=None):
        temporary=status_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(dict(updated_monotonic=time.monotonic(),active=False,
            state=state,error=error,command_ids=profile['diagnostic_command_ids']))+'\n')
        temporary.replace(status_path)
    publish('starting')
    receiver=None
    try:
        if args.home_only:
            prepare_round(args,profile,ids,home_axes,hardware_preset,clearance_plan,telemetry_policy,
                          guard,summary,args.output,publish)
            summary['completed']=True
            return
        for lap in range(1,args.repeat+1):
            guard();directory=args.output/f'round_{lap}';directory.mkdir()
            startup=dict(completed=False,error=None,tongue_disabled_after=False)
            summary['active_round']=lap
            summary['tongue_disabled_after']=False;summary['cleanup_attempted']=False
            publish('preparing')
            print(f'ROUND {lap}/{args.repeat} PREPARE',flush=True)
            try:
                prepare_round(args,profile,ids,home_axes,hardware_preset,clearance_plan,telemetry_policy,
                              guard,startup,directory,publish)
                # Preserve top-level startup diagnostics for existing consumers.
                summary['homing']=startup['homing']
                guard();override=None
                if args.mode!='face':
                    if vision_readiness is not None:vision_readiness.wait_ready(guard)
                    receiver=TargetReceiver(config);receiver.wait_ready()
                    override=MojiaPlaybackGaze(config,profile,ids,receiver,
                        ROOT/'outputs/runtime/control_status.json',lap,args.repeat,
                        neck=args.mode=='eyes-neck')
                guard();print(f'ROUND {lap}/{args.repeat} START',flush=True)
                result=play(profile,ids,trajectory,fps,args.audio,directory/'playback_log.json',stop_file,gaze_override=override)
                if not result['completed'] or not result['full_clip_requested']:
                    raise RuntimeError('Independent round did not complete the full clip')
                round_result=dict(round=lap,completed=result['completed'],
                    full_clip_requested=result['full_clip_requested'],audio_seconds_at_stop=result['audio_seconds_at_stop'],
                    sent_frames=result['sent_frames'],skipped_source_frames=result['skipped_source_frames'],
                    preparation=str(directory/'preparation.json'))
                startup['playback_completed']=True
                del result
            except BaseException as exc:
                startup['error']=str(exc)
                raise
            finally:
                if receiver is not None:
                    try:receiver.close()
                    except Exception as exc:startup['cleanup_error']='Vision receiver: '+str(exc)
                    finally:receiver=None
                if args.authorized_tongue_observation:
                    summary['cleanup_attempted']=True
                    try:unload_tongue(profile,startup)
                    except Exception as exc:
                        startup['cleanup_error']=str(exc)
                summary['tongue_disabled_after']=startup['tongue_disabled_after']
                startup['completed']=startup.get('playback_completed',False) and not startup.get('error') and not startup.get('cleanup_error')
                (directory/'preparation.json').write_text(json.dumps(startup,ensure_ascii=False,indent=2)+'\n')
            if startup.get('cleanup_error'):raise RuntimeError(startup['cleanup_error'])
            summary['rounds'].append(round_result)
            (args.output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
            print(f'ROUND {lap}/{args.repeat} COMPLETE',flush=True)
        summary['completed']=True
    except BaseException as exc:
        summary['error']=str(exc)
        raise
    finally:
        if receiver is not None:receiver.close()
        # Established tongue stop policy: unload only ID29 after the show;
        # preserve the supported neck's torque and its final bounded goal.
        if args.authorized_tongue_observation and not summary.get('cleanup_attempted'):
            try:unload_tongue(profile,summary)
            except Exception as exc:summary['cleanup_error']=str(exc)
        for sig,handler in handlers.items():signal.signal(sig,handler)
        (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
        publish('completed' if summary['completed'] else 'stopped',summary['error'])


if __name__=='__main__':main()
