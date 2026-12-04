"""Offline musical/observed head choreography, separate from commissioned rigs.

Angles are creative scores. Old CAD can illustrate counts but cannot certify a
new head's kinematics. This module never opens hardware or changes rig files.
"""
import copy
import math
import wave

import numpy as np
from scipy.ndimage import gaussian_filter1d,median_filter,minimum_filter1d
from scipy.signal import find_peaks,savgol_filter

from vivis.motion.parallel_neck import RotaryParallelNeck,UnreachablePose


def pcm16(path):
    with wave.open(str(path)) as stream:
        if stream.getsampwidth()!=2:raise ValueError('Need PCM16 audio')
        rate=stream.getframerate();channels=stream.getnchannels()
        data=np.frombuffer(stream.readframes(stream.getnframes()),dtype='<i2').reshape(-1,channels)
    return data.astype(float).mean(axis=1)/32768,rate


def edge_envelope(frames,fps,seconds=1.5):
    n=min(max(1,int(seconds*fps)),max(1,frames//3));x=np.ones(frames)
    u=np.linspace(0,1,n);ramp=10*u**3-15*u**4+6*u**5
    x[:n]=ramp;x[-n:]=ramp[::-1];return x


def rhythm(audio,rate):
    """Spectral-flux onset and tempo-grid estimate; not a labelled beat oracle."""
    step=max(1,int(rate/16000));signal=np.asarray(audio)[::step];fs=rate/step
    size=1024;hop=256
    if len(signal)<size:raise ValueError('Audio too short for rhythm analysis')
    frames=np.lib.stride_tricks.sliding_window_view(signal,size)[::hop]
    spectrum=np.log1p(50*np.abs(np.fft.rfft(frames*np.hanning(size),axis=1)))
    flux=np.r_[0,np.maximum(0,np.diff(spectrum,axis=0)).mean(axis=1)]
    flux=gaussian_filter1d(flux,1);t=(np.arange(len(flux))*hop+size/2)/fs
    centered=flux-flux.mean();ac=np.correlate(centered,centered,'full')[len(flux)-1:]
    low=max(1,int(.333*fs/hop));high=min(len(ac)-1,int(1.2*fs/hop))
    lags=np.arange(low,high+1)
    if not len(lags):raise ValueError('Audio too short for tempo estimation')
    score=ac[lags]/np.maximum(1,len(flux)-lags)
    lag=int(lags[np.argmax(score)]);period=lag*hop/fs
    phase=max(range(lag),key=lambda p:float(np.mean(flux[p::lag])))
    grid=t[0]+np.arange(phase,len(flux),lag)*hop/fs
    peaks,_=find_peaks(flux,distance=max(1,int(.25*fs/hop)),prominence=max(.0001,.3*float(flux.std())))
    beats=[]
    for point in grid:
        near=peaks[np.abs(t[peaks]-point)<period*.2]
        beat=float(t[near[np.argmax(flux[near])]]) if len(near) else float(point)
        if not beats or beat-beats[-1]>.25:beats.append(beat)
    return dict(estimated_bpm=60/period,confidence=float(max(0,ac[lag]/max(ac[0],1e-12))),
                beat_seconds=beats,onset_times=t,onset_strength=flux)


def musical_pose(audio_path,values,order,fps):
    audio,rate=pcm16(audio_path);n=len(values);t=np.arange(n)/fps
    if np.max(np.abs(audio))<1e-5:
        return np.zeros((n,3)),dict(estimated_bpm=None,beat_confidence=0.,beat_seconds=[],nod_accent_seconds=[],recipe='silence: neutral head score')
    analysis=rhythm(audio,rate)
    # RMS and face cues modulate a slow stage sway; nod only on selected beats.
    hop=max(1,int(rate*.02));energy=np.sqrt(np.mean(np.pad(audio,(0,(-len(audio))%hop)).reshape(-1,hop)**2,axis=1))
    energy=np.interp(t,np.arange(len(energy))*.02,energy)
    energy=np.clip(energy/max(float(np.percentile(energy,95)),1e-8),0,1)
    energy=gaussian_filter1d(energy,max(1,fps*.2))
    smile=.5*(values[:,order.index('MouthSmileLeft')]+values[:,order.index('MouthSmileRight')])
    brows=values[:,order.index('BrowInnerUp')]
    mood=gaussian_filter1d(np.clip(smile+brows*.3,0,1),fps*.5)
    pose=np.zeros((n,3))
    pose[:,0]=np.deg2rad(6)*np.sin(2*np.pi*t/11)*(.35+.65*energy)
    pose[:,2]=np.deg2rad(2)*np.sin(2*np.pi*t/7.5)*(.4+.6*mood)
    accents=[];last=-10.
    for beat in analysis['beat_seconds']:
        if beat-last<1.4 or beat<.8 or beat>t[-1]-1.3:continue
        last=beat;accents.append(beat);u=(t-(beat-.2))/1.2
        rise=np.clip(u/.45,0,1);fall=np.clip((1-u)/.55,0,1)
        bump=np.minimum(10*rise**3-15*rise**4+6*rise**5,10*fall**3-15*fall**4+6*fall**5)
        pose[:,1]+=np.deg2rad(2)*bump*(.4+.6*energy)
    pose*=edge_envelope(n,fps)[:,None];pose[0]=0;pose[-1]=0
    return pose,dict(estimated_bpm=analysis['estimated_bpm'],beat_confidence=analysis['confidence'],
        beat_seconds=analysis['beat_seconds'],nod_accent_seconds=accents,
        recipe='spectral onset/tempo estimate; sparse beat nods; slow yaw/roll weighted by energy and existing smile/brow cues',
        timing='source face/audio unchanged; stage angles only',axes=['yaw','pitch','roll'],units='radians')


def video_performance(observation,duration,fps=60,*,pose_limits_degrees=(10,8,5)):
    source_t=observation['times'];valid=observation['valid'].astype(bool)
    if valid.mean()<.8:raise ValueError('Too few valid video face frames for an automatic work')
    if not np.isfinite(source_t).all() or np.any(np.diff(source_t)<=0):raise ValueError('Video timestamps must increase')
    longest_gap=float(np.diff(np.r_[0.,source_t[valid],duration]).max())
    if longest_gap>.5:raise ValueError('Video face gap exceeds0.5s; segment/review it instead of inventing motion')
    n=int(round(duration*fps));t=np.arange(n)/fps
    weights=np.column_stack([np.interp(t,source_t[valid],observation['weights'][valid,j]) for j in range(52)])
    # Tiny pixel fluctuations are smoothed; the unavailable TongueOut stays0.
    weights=np.clip(gaussian_filter1d(weights,.6,axis=0),0,1)
    rotations=observation['rotation'][valid]
    base=rotations.mean(axis=0)
    u,_,v=np.linalg.svd(base);base=u@v
    if np.linalg.det(base)<0:u[:,-1]*=-1;base=u@v
    relative=np.einsum('ij,njk->nik',base.T,rotations)
    angles=np.column_stack([np.arctan2(relative[:,0,2],relative[:,2,2]),
                           np.arcsin(np.clip(-relative[:,1,2],-1,1)),
                           np.arctan2(relative[:,1,0],relative[:,1,1])])
    angles=median_filter(angles,size=(5,1),mode='nearest')
    pose=np.column_stack([np.interp(t,source_t[valid],np.unwrap(angles[:,j])) for j in range(3)])
    proxy=observation.get('screen_roll_rad');correction=False
    if proxy is not None and np.isfinite(proxy).mean()>.6:
        good=np.isfinite(proxy);camera=np.interp(t,source_t[good],proxy[good])
        camera-=np.median(camera);camera=median_filter(camera,size=19,mode='nearest')
        camera=gaussian_filter1d(np.clip(camera,-np.deg2rad(5),np.deg2rad(5)),fps*.15)
        # Camera image axes point down; face-pose canonical Y points up.
        pose[:,2]+=camera;correction=True
    window=min(31,n//2*2-1)
    pose=savgol_filter(pose,window,3,axis=0) if window>=5 else pose
    pose=gaussian_filter1d(pose,fps*.10,axis=0)
    pose-=np.median(pose,axis=0)
    if pose_limits_degrees is None:
        # Retain the source amplitude for a separately fitted stage profile.
        # This is authoring data, never permission to exceed a robot's limits.
        outside=np.zeros(3,dtype=int);scale=1.
    else:
        limits=np.asarray(pose_limits_degrees,dtype=float)
        if limits.shape!=(3,) or not np.isfinite(limits).all() or np.any(limits<=0) or np.any(limits>=90):
            raise ValueError('Invalid video pose design limits')
        limits=np.deg2rad(limits);outside=(np.abs(pose)>limits).sum(axis=0)
        scale=float(min(1.,np.min(limits/np.maximum(np.abs(pose).max(axis=0),1e-12))))
    # A global scale preserves movement shape. Hard clipping creates corners
    # whose jerk would collapse a motor candidate to almost zero amplitude.
    pose=pose*scale*edge_envelope(n,fps)[:,None]
    # Starting/ending at neutral permits ordinary startup and bounded withdrawal.
    face_fade=edge_envelope(n,fps,.2);weights*=face_fade[:,None]
    pose[0]=0;pose[-1]=0
    return weights,pose,dict(valid_ratio=float(valid.mean()),source_frames=len(source_t),frames=n,
        camera_roll_proxy_correction=correction,raw_pose_outside_design_limits_frames=outside.tolist(),
        pose_amplitude_scale=scale,longest_face_gap_s=longest_gap,
        neutral_reference='mean valid rotation; median angle offset removed',
        pose_limits_degrees=None if pose_limits_degrees is None else list(pose_limits_degrees),face_entry_exit_fade_s=.2,
        note='camera-relative approximation; horizontal screen lines estimate roll only; no calibrated world translation')


def enhance_video_expressions(weights,order,gain=1.5):
    """Strengthen expression cues; leave articulation, gaze and blinks intact."""
    if type(gain) not in (int,float) or not math.isfinite(gain) or not 1<=gain<=2:
        raise ValueError('Video expression gain must be1..2')
    channels=['BrowInnerUp','BrowDownLeft','BrowDownRight','BrowOuterUpLeft','BrowOuterUpRight',
        'EyeSquintLeft','EyeSquintRight','CheekPuff','CheekSquintLeft','CheekSquintRight',
        'MouthSmileLeft','MouthSmileRight','MouthFrownLeft','MouthFrownRight',
        'MouthDimpleLeft','MouthDimpleRight','NoseSneerLeft','NoseSneerRight']
    values=np.asarray(weights,dtype=float)
    if values.ndim!=2 or values.shape[1]!=52 or not np.isfinite(values).all() or np.any(values<0) or np.any(values>1):
        raise ValueError('Need bounded52-channel video expressions')
    out=values.copy();columns=[order.index(name) for name in channels]
    out[:,columns]=np.minimum(1.,out[:,columns]*gain)
    return out,dict(gain=gain,channels=channels,
        saturated_samples=int(np.count_nonzero(values[:,columns]*gain>1)),
        articulation_gaze_and_blinks_preserved=True)


def performance_smile(values,order,strength=.65,fps=60,*,authored=None):
    """An authored smile floor yields smoothly to rounded/pressed phonemes."""
    if type(strength) not in (int,float) or not math.isfinite(strength) or not 0<=strength<=1:
        raise ValueError('Smile strength must be0..1')
    out=np.array(values,float,copy=True)
    if (out.ndim!=2 or out.shape[1]!=61 or len(out)<12 or len(order)!=61
            or not np.isfinite(out).all() or np.any(out[:,:52]<0) or np.any(out[:,:52]>1) or fps!=60):
        raise ValueError('Need bounded60FPS61-channel performance')
    if authored is not None:
        authored=np.asarray(authored,dtype=float)
        if (strength!=0 or authored.shape!=out.shape or not np.isfinite(authored).all()
                or np.any(authored[:,:52]<0) or np.any(authored[:,:52]>1)):
            raise ValueError('Authored video smile needs matching bounded source and no fixed floor')
    def channel(name):return out[:,order.index(name)]
    def ramp(value,low,high):
        x=np.clip((value-low)/(high-low),0,1);return x*x*(3-2*x)
    rounded=np.maximum(channel('MouthFunnel'),channel('MouthPucker'))
    closure=np.maximum.reduce([channel('MouthClose'),2*channel('MouthPressLeft'),2*channel('MouthPressRight')])
    allowed=(1-ramp(rounded,.08,.30))*(1-ramp(closure,.30,.55))
    # Anticipate restrictive phonemes by4frames, recover gently afterwards.
    # The final min keeps the smile contribution exactly zero on strongly
    # rounded/pressed frames, even after smoothing the transition.
    allowed=np.minimum(allowed,gaussian_filter1d(minimum_filter1d(allowed,9,mode='nearest'),fps*.035))
    channels=['MouthSmileLeft','MouthSmileRight']
    if authored is None:
        floor=strength*allowed*edge_envelope(len(out),fps,.2)
        for name in channels:
            col=order.index(name);out[:,col]=np.maximum(out[:,col],floor)
    else:
        channels+=['MouthDimpleLeft','MouthDimpleRight']
        for name in channels:
            col=order.index(name);out[:,col]+=(authored[:,col]-out[:,col])*allowed
    return out,dict(strength=float(strength),source='fixed_floor' if authored is None else 'original_enhanced_video',channels=channels,
        round_yield_range=[.08,.30],closure_yield_range=[.30,.55],
        changed_frames=int(np.count_nonzero(np.any(out!=values,axis=1))),
        strong_articulation_receives_no_extra_smile=True)


def video_with_audio_mouth(video,audio,order,fps=60,advance_ms=80,smile_strength=0,smile_source='floor',brow_gain=1):
    """Use one audio-derived mouth owner; advance only its source timeline.

    This is offline authoring, not a global actuator latency override. Gaze
    and head timing stay exact; an explicit brow gain only attenuates amplitude.
    """
    if (type(fps) not in (int,float) or not math.isfinite(fps) or fps!=60
            or type(advance_ms) not in (int,float) or not math.isfinite(advance_ms)
            or not 0<=advance_ms<=200):
        raise ValueError('Need60FPS and bounded0..200ms mouth advance')
    if (smile_source not in ('floor','video') or type(brow_gain) not in (int,float)
            or not math.isfinite(brow_gain) or not 0<=brow_gain<=1):
        raise ValueError('Need floor/video smile and bounded0..1 brow gain')
    order=list(order)
    if len(order)!=61 or len(set(order))!=61:raise ValueError('Need unique61-channel order')
    video=np.asarray(video,dtype=float);audio=np.asarray(audio,dtype=float)
    for values in (video,audio):
        if (values.ndim!=2 or values.shape[1]!=61 or len(values)<12
                or not np.isfinite(values).all() or np.any(values[:,:52]<0) or np.any(values[:,:52]>1)):
            raise ValueError('Need bounded61-channel source matrices')
    # Video uses round(duration*fps); the audio builder uses ceil. Reject a
    # truncated/different clip instead of extending its last mouth indefinitely.
    if not len(video)<=len(audio)<=len(video)+1:raise ValueError('Audio/video coverage differs')
    channels=[name for name in order[:52] if name.startswith(('Mouth','Jaw','Tongue'))]
    if not {'JawOpen','MouthFunnel','MouthPucker'}<=set(channels):raise ValueError('Missing articulation channels')
    out=video.copy();query=np.arange(len(video))/fps+advance_ms/1000
    source=np.arange(len(audio))/fps;fade=edge_envelope(len(video),fps,.2)
    for name in channels:
        col=order.index(name)
        out[:,col]=np.interp(query,source,audio[:,col],right=0)*fade
    out,smile_report=performance_smile(out,order,smile_strength,fps,authored=video if smile_source=='video' else None)
    brows=[name for name in order[:52] if name.startswith('Brow')]
    for name in brows:out[:,order.index(name)]*=brow_gain
    return out,dict(mouth_owner='audio_A2F',mouth_channels=channels,
        mouth_advance_ms=float(advance_ms),advance_scope='mouth channels only; no audio/head/upper-face shift',
        mouth_entry_exit_fade_s=.2,video_nonmouth_channels_preserved=brow_gain==1,
        video_mouth_expression_removed=smile_source!='video',smile_base=smile_report,
        brow_gain=float(brow_gain),brow_channels=brows,physical_motion_validated=False)


def reference_neck_candidate(pose,robot,reference_plan,reference_sha256,dt=1/60):
    """Old-CAD count illustration only; deliberately NOT a playback schema."""
    geometry=copy.deepcopy(reference_plan['geometry'])
    for branch in geometry['branches']:
        motor=robot.axes[branch['id']]
        branch.update(minimum_count=motor['device_min'],maximum_count=motor['device_max'])
    rig=RotaryParallelNeck(geometry);scale=1.
    sigma=reference_plan['control']['filter_tau_s']
    pose=gaussian_filter1d(pose,sigma/dt,axis=0)*edge_envelope(len(pose),1/dt)[:,None]
    pose[0]=0;pose[-1]=0
    motion=reference_plan['motion']
    def solve(amplitude):
        rows=[]
        for yaw,pitch,roll in pose*amplitude:
            pair=rig.inverse(float(pitch),float(roll))
            rows.append([2047-float(yaw)*4096/(2*math.pi),pair[33],pair[34]])
        return np.asarray(rows)
    for attempt in range(100):
        try:positions=solve(scale)
        except UnreachablePose:scale*=.8;continue
        d1=np.diff(positions,axis=0)/dt;d2=np.diff(d1,axis=0)/dt;d3=np.diff(d2,axis=0)/dt
        bounded=all(robot.axes[s]['device_min']<=positions[:,j].min()<=positions[:,j].max()<=robot.axes[s]['device_max'] for j,s in enumerate([32,33,34]))
        # Reference tracking envelope; not newly commissioned head2 tuning.
        if (bounded and np.max(np.abs(d1))<=motion['max_speed_counts_s'] and
                np.max(np.abs(d2))<=motion['max_acceleration_counts_s2'] and
                np.max(np.abs(d3))<=motion['max_jerk_counts_s3']):break
        scale*=.8
    else:raise ValueError('Cannot produce a bounded reference-geometry illustration')
    return dict(schema_version='vivis-unverified-neck-candidate-1.0',motor_ids=[32,33,34],positions=positions.tolist(),
        fps={'num':60,'den':1},reference_geometry_sha256=reference_sha256,amplitude_scale=scale,
        reference_pose_smoothing_sigma_s=sigma,
        maximum_speed_counts_s=float(abs(d1).max()),maximum_acceleration_counts_s2=float(abs(d2).max()),
        maximum_jerk_counts_s3=float(abs(d3).max()),device_limits_applied=False,
        physical_motion_validated=False,playback_allowed=False,
        encoder_ranges_checked_against_readback=True,
        reason='Old Mojia CAD illustrates the score; Mojia2 geometry/directions require confirmation. This is not a motor-target playback file.')
