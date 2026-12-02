"""Opt-in named channel scaling before the existing calibration mapper."""
import hashlib
import numpy as np

from vivis.motion.mapping import inputs,compile_trajectory


def round_lip_gain_targets(robot,work,ids,positions,fps,gain=1.):
    """Compatibility entry for the original two-channel gain."""
    return mouth_channel_gain_targets(robot,work,ids,positions,fps,gain)


def mouth_channel_gain_targets(robot,work,ids,positions,fps,round_lip_gain=1.,jaw_forward_gain=1.):
    """Scale named source channels together using the unchanged shared mapper.

    Forward and round-lip channels can share actuators. Recompile their union
    once, rather than independently replacing columns and losing one effect.
    All unrelated accepted columns (including authored blinks) remain exact.
    """
    for label,gain in [('Round-lip',round_lip_gain),('Jaw-forward',jaw_forward_gain)]:
        if type(gain) not in (int,float) or not np.isfinite(gain) or gain<=0:
            raise ValueError(label+' channel gain must be finite and positive')
    gains={'MouthFunnel':round_lip_gain,'MouthPucker':round_lip_gain,'JawForward':jaw_forward_gain}
    channels=[name for name,gain in gains.items() if gain!=1.]
    result=np.array(positions,dtype=float,copy=True)
    report=dict(gain=float(round_lip_gain),jaw_forward_gain=float(jaw_forward_gain),
                channels=channels or ['MouthFunnel','MouthPucker'],affected_ids=[],changed_ids=[])
    if not channels:return result,report
    source=work.get('source_clip')
    if source is None or not work.get('source_clip_sha256'):
        raise ValueError('This work has no verified source clip for runtime channel gain')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    if digest!=work['source_clip_sha256']:raise ValueError('Channel gain source SHA256 mismatch')
    values,source_fps,order,shapes=inputs(source,robot.calibration,robot.resolve('channels'),set(robot.axes))
    if source_fps==30 and fps==60:values=np.repeat(values,2,axis=0)
    elif source_fps!=fps:raise ValueError('Channel gain requires matching FPS or30-to60 held samples')
    if result.shape!=(len(values),len(ids)):raise ValueError('Channel gain source timing/shape mismatch')
    profile=robot.motion_profile()
    mapped_ids,baseline,_=compile_trajectory(values,order,shapes,profile,'face_eyes')
    if mapped_ids!=ids:raise ValueError('Channel gain source motor group differs from playback')
    affected=sorted({sid for name in report['channels'] for sid in shapes[name] if sid in ids})
    if not affected:raise ValueError('No calibrated playback axes for the requested channel gain')
    columns=[ids.index(sid) for sid in affected]
    error=float(np.max(np.abs(baseline[:,columns]-result[:,columns])))
    if error>1e-6:
        raise ValueError('Channel gain source does not reproduce accepted lip targets; review provenance')
    report.update(source_sha256=digest,source_fps=source_fps,playback_fps=fps,
                  affected_ids=affected,baseline_reproduction_max_error_counts=error,coefficients={})
    for name in report['channels']:
        column=order.index(name);before=values[:,column].copy();scaled=before*gains[name]
        if not np.isfinite(scaled).all():raise ValueError('Mouth channel gain overflow')
        values[:,column]=np.clip(scaled,0,1)
        report['coefficients'][name]=dict(peak_before=float(before.max()),peak_after=float(values[:,column].max()),
                                        saturated_frames=int(np.count_nonzero(scaled>1)))
    _,mapped,mapping_report=compile_trajectory(values,order,shapes,profile,'face_eyes')
    result[:,columns]=mapped[:,columns]
    report['changed_ids']=[sid for sid,j in zip(ids,range(len(ids))) if np.any(result[:,j]!=positions[:,j])]
    report['position_clipped_frames_by_id']={sid:mapping_report['clipped_samples_by_id'][str(sid)] for sid in affected}
    return result,report
