"""Compile an authored head score for the selected rig, without device I/O."""
import copy
import hashlib
import math

import numpy as np
from scipy.ndimage import gaussian_filter1d

from vivis.paths import ROOT
from vivis.motion.mapping import read_json
from vivis.motion.parallel_neck import RotaryParallelNeck, UnreachablePose
from vivis.motion.performance import edge_envelope


def compile_stage_neck(robot, work, frames, fps):
    path = work.get('neck_score')
    if path is None or hashlib.sha256(path.read_bytes()).hexdigest() != work.get('neck_score_sha256'):
        raise ValueError('Stage neck score missing or changed')
    score = read_json(path)
    if (score.get('schema_version') != 'vivis-neck-score-1.0' or score.get('axes') != ['yaw','pitch','roll']
            or score.get('units') != 'radians' or score.get('frames') != frames or fps != 60
            or score.get('fps') != dict(num=60,den=1) or score.get('audio_sha256') != work['audio_sha256']):
        raise ValueError('Neck score timeline/audio/units mismatch')
    pose = np.asarray(score['head_pose_radians'], dtype=float)
    if pose.shape != (frames,3) or frames < 4 or not np.isfinite(pose).all() or np.max(abs(pose)) >= math.pi/2:
        raise ValueError('Invalid head score matrix')
    ids = [32,33,34]
    motors = {m['id']: m for m in robot.motion_profile()['motors']}
    if any(sid not in motors for sid in ids): raise ValueError('Stage neck axes are excluded or disabled')
    tracking = robot.tracking(device='unused')
    parallel = tracking.get('parallel_neck', {})
    independent = tracking.get('independent_neck', {})
    rig = None
    if 'geometry' in parallel:
        if not all(parallel.get(k) is True for k in ('geometry_confirmed','directions_confirmed','yaw_above_platform')):
            raise ValueError('Stage needs confirmed parallel geometry and directions')
        geometry = copy.deepcopy(parallel['geometry'])
        for branch in geometry['branches']:
            motor = motors[branch['id']]
            branch.update(minimum_count=max(motor['safe_min'],motor['device_min']),
                maximum_count=min(motor['safe_max'],motor['device_max']))
        rig = RotaryParallelNeck(geometry)
        topology = 'rotary_parallel'
    elif independent.get('directions_confirmed') is True:
        topology = 'independent'
    else:
        raise ValueError('Stage neck topology/directions are not confirmed')
    policy = read_json(ROOT/'configs/interaction/stage_performance.json')
    if policy.get('schema_version') != 'vivis-stage-motion-1.0': raise ValueError('Unsupported stage policy')
    profile_name=score.get('execution_profile','default')
    if profile_name!='default':
        profiles=policy.get('profiles',{})
        if not isinstance(profile_name,str) or profile_name not in profiles:raise ValueError('Unknown stage execution profile')
        policy={**policy,**profiles[profile_name]}
    for key in ('max_speed_counts_s','max_acceleration_counts_s2','max_jerk_counts_s3','smoothing_sigma_s','edge_seconds'):
        if type(policy.get(key)) not in (int,float) or not math.isfinite(policy[key]) or policy[key] <= 0:
            raise ValueError('Invalid stage reference limit: '+key)
    requested_peak=np.rad2deg(np.max(abs(pose),axis=0)).tolist()
    pose = gaussian_filter1d(pose, policy['smoothing_sigma_s']*fps, axis=0)
    pose *= edge_envelope(frames,fps,policy['edge_seconds'])[:,None]
    pose[0] = 0.; pose[-1] = 0.
    scale = 1.
    counts_per_rad = 4096/(2*math.pi)
    def solve(amount):
        result = np.empty((frames,3))
        result[:,0] = motors[32]['neutral']-pose[:,0]*amount*counts_per_rad
        if rig is not None:
            for i, (_,pitch,roll) in enumerate(pose*amount):
                pair = rig.inverse(float(pitch),float(roll));result[i,1:] = pair[33],pair[34]
        else:
            # Independent joints use encoder-angle references, not measured skin/head angles.
            result[:,1] = motors[33]['neutral']+pose[:,1]*amount*counts_per_rad*independent['pitch']['sign']
            result[:,2] = motors[34]['neutral']+pose[:,2]*amount*counts_per_rad*independent['roll']['sign']
        return result
    for _ in range(60):
        try: positions = solve(scale)
        except UnreachablePose: scale *= .8;continue
        speed = np.diff(positions,axis=0)*fps
        acceleration = np.diff(speed,axis=0)*fps
        jerk = np.diff(acceleration,axis=0)*fps
        bounded = all(max(motors[s]['safe_min'],motors[s]['device_min']) <= positions[:,j].min()
            <= positions[:,j].max() <= min(motors[s]['safe_max'],motors[s]['device_max']) for j,s in enumerate(ids))
        if (bounded and all(np.max(abs(speed[:,j])) <= min(policy['max_speed_counts_s'],motors[s]['max_speed_counts_s'])
                for j,s in enumerate(ids)) and np.max(abs(acceleration)) <= policy['max_acceleration_counts_s2']
                and np.max(abs(jerk)) <= policy['max_jerk_counts_s3']): break
        scale *= .8
    else: raise ValueError('Cannot fit stage score to canonical limits')
    if scale < .01: raise ValueError('Stage score requires excessive reduction; review choreography')
    return positions, dict(topology=topology, motor_ids=ids, amplitude_scale=scale,
        execution_profile=profile_name,
        requested_peak_degrees=requested_peak,
        fitted_peak_degrees=np.rad2deg(np.max(abs(pose*scale),axis=0)).tolist(),
        trajectory_limits={k:policy[k] for k in ('max_speed_counts_s','max_acceleration_counts_s2',
            'max_jerk_counts_s3','smoothing_sigma_s','edge_seconds')},
        score_sha256=work['neck_score_sha256'], physical_motion_validated=False,
        camera_tracking=False, limits_source=str(robot.resolve('hardware')),
        ranges_counts={str(s):[float(positions[:,j].min()),float(positions[:,j].max())] for j,s in enumerate(ids)},
        max_speed_counts_s=float(np.max(abs(speed))), max_acceleration_counts_s2=float(np.max(abs(acceleration))),
        max_jerk_counts_s3=float(np.max(abs(jerk))),
        angle_basis='CAD head pose' if rig else 'Independent motor encoder-angle reference; physical head amplitude pending onsite acceptance')
