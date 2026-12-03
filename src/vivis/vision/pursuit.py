"""Shared bounded eye/yaw pursuit, with eye-mounted or head-fixed vision.

No serial I/O. Neck motion is closed through the camera image, never subtracted
from eye commands as if commanded head rotation were measured rotation.
Historical public names remain import-compatible; configuration selects the
reviewed hardware family, and independent pitch/roll lives in its own backend.
"""
import hashlib
import math
import numpy as np

from vivis.vision.policy import GazePolicy, axis_normalized, axis_position, finite, validate_config
from vivis.motion.mapping import limit_step,read_json,calibrated_eye_endpoints
from vivis.motion.upstream import settings as upstream_settings,require_engine,UpstreamTrajectory


def camera_axes(config):
    """Select the moving camera's encoder reference from its physical mount."""
    c=config['control'];side=c.get('reference_eye') or c.get('camera_eye') or 'right'
    if side not in ('left','right'):raise ValueError('Unknown camera eye')
    axes={a['name']:a for a in c['axes']}
    if side+'_yaw' not in axes:raise ValueError('Missing camera eye yaw axis')
    return axes[side+'_yaw'],axes.get(side+'_pitch')


def neck_command_limits(config,profile=None):
    n=config['neck'];mode=n.get('range_mode','offset')
    if mode in ('device','configured'):
        if profile is None:raise ValueError('Configured/device neck range requires the hardware profile')
        motor=next(m for m in profile['motors'] if m['id']==n['id'])
        if mode=='configured':
            if any(type(motor.get(key)) is not int for key in ('tracking_min','tracking_max')):
                raise ValueError('Configured neck range requires integer tracking_min/tracking_max')
            return motor['tracking_min'],motor['tracking_max']
        return motor['device_min'],motor['device_max']
    if mode!='offset':raise ValueError('Unknown neck range mode')
    return 2047-n['offset_counts'],2047+n['offset_counts']


def validate_mojia(config, profile, calibration, neck=False, trial=False):
    validate_config(config)
    legacy=profile.get('schema_version')=='mojia-playback-0.1'
    generic=(profile.get('schema_version')=='vivis-feetech-playback-1.0'
             and config.get('neck_topology')=='independent')
    if (not (legacy and config.get('schema_version')=='mojia-person-gaze-1.0')
            and not (generic and config.get('schema_version')=='vivis-person-gaze-1.0')):
        raise ValueError('Need Mojia configuration and profile')
    digest = hashlib.sha256(calibration.read_bytes()).hexdigest()
    if config.get('calibration_sha256') != digest or profile.get('calibration_sha256') != digest:
        raise ValueError('Mojia calibration changed')
    c = config['control']
    eye_speed=c.get('speed_counts_s',60)
    if not finite(eye_speed) or not 0 < eye_speed <= 1000:
        raise ValueError('Invalid eye speed for commissioning stage')
    if not c.get('mount_confirmed') or c['camera_mount'] not in ('fixed', 'eye'):
        raise ValueError('Confirm camera mounting before motion')
    if c['camera_mount'] == 'eye' and c.get('camera_eye') not in ('left','right'):
        raise ValueError('Confirm which eye carries the camera')
    if not trial and not c.get('calibration_confirmed'):
        raise ValueError('Confirm eye direction before normal tracking')
    if neck and not trial and not config['neck']['direction_confirmed']:
        raise ValueError('Confirm ID32 direction before normal neck following')
    axes = c['axes']
    # The endpoint proof is independent of parallel versus independent necks.
    # Legacy configured trials retain their small spans; a named calibration
    # endpoint is checked against this body's verified device envelope below.
    calibrated_range=c.get('endpoint_source')=='calibration_device_clipped'
    if calibrated_range:
        shapes={s['shape']:{p['id']:p['position'] for p in s['positions']} for s in read_json(calibration)['blendShapes']}
    expected=[('left_yaw',8,'x'),('right_yaw',23,'x')]
    if c.get('vertical_enabled') is True:
        expected += [('left_pitch',7,'y'),('right_pitch',22,'y')]
        if not trial and not c.get('vertical_direction_confirmed'):
            raise ValueError('Confirm vertical eye directions before normal tracking')
    if [(a['name'], a['id'], a['coordinate']) for a in axes] != expected:
        raise ValueError('Mojia eye axes must match IDs8/23 and optional7/22')
    motors = {m['id']: m for m in profile['motors']}
    for a in axes:
        axis_speed=a.get('speed_counts_s',eye_speed)
        if not finite(axis_speed) or not 0 < axis_speed <= 1000:
            raise ValueError('Invalid per-axis eye speed')
        values = [a[k] for k in ('negative', 'neutral', 'positive')]
        m = motors[a['id']]
        if calibrated_range:
            endpoints=calibrated_eye_endpoints(a,shapes,m)
            if any(a[key]!=endpoints[key] for key in ('negative','neutral','positive')):
                raise ValueError('Eye endpoints differ from calibration/device clipping')
        if (any(not finite(v) for v in values) or values[1] != 2047
                or not (values[0] < values[1] < values[2] or values[2] < values[1] < values[0])
                or min(values) < m['safe_min'] or max(values) > m['safe_max']
                or m['model_raw_expected'] != 521):
            raise ValueError('Eye endpoints exceed reviewed Mojia limits')
        cap=30 if a['coordinate']=='y' else 60
        if trial and not calibrated_range and max(abs(v-2047) for v in values) > cap:
            raise ValueError('Eye trial exceeds coordinate-specific limits')
    n = config['neck']
    plan=upstream_settings(n)
    if neck and plan['enabled']:require_engine()
    mode=n.get('coordination_mode')
    if (mode not in ('visual_error_assist','fixed_camera_eye_offset') or 'eye_lead_s' in n
            or mode=='fixed_camera_eye_offset' and (not generic or c['camera_mount']!='fixed')):
        raise ValueError('Mojia neck requires visual_error_assist without a fixed eye delay')
    if type(config['camera']['width']) is not int or config['camera']['width'] <= 0:
        raise ValueError('Need positive camera width for image growth threshold')
    if type(n.get('adaptive_speed',True)) is not bool:
        raise ValueError('Invalid neck adaptive speed flag')
    for key,default,minimum,maximum in [('target_filter_tau_s',0.,0.,1.),('return_duration_s',3.,.5,10.),
                                      ('eye_assist_ratio',.25,.1,1.)]:
        value=n.get(key,default)
        if not finite(value) or not minimum<=value<=maximum:
            raise ValueError('Invalid neck target parameter: '+key)
    low,high=neck_command_limits(config,profile)
    if n.get('range_mode','offset')=='offset' and (
            not finite(n['offset_counts']) or not 1<=n['offset_counts']<=(80 if trial else 160)):
        raise ValueError('Invalid bounded Mojia neck setup')
    if (n['id'] != 32 or n['sign'] not in (-1, 1) or type(n['sign']) is not int
            or not finite(n['speed_counts_s']) or not 0 < n['speed_counts_s'] <= 1000
            or motors[32]['model_raw_expected'] != (10760 if legacy else 11272)
            or not finite(low) or not finite(high)
            or not motors[32]['device_min']<=low<2047<high<=motors[32]['device_max']):
        raise ValueError('Invalid bounded Mojia neck setup')
    for key,default,low,high in [('gain_counts_s',n['speed_counts_s'],1,n['speed_counts_s'] if generic else 180),
                                ('deadband',.18,.05,.5),
                                ('stop_deadband',.08,0,.3),('filter_tau_s',.12,.01,1)]:
        value=n.get(key,default)
        if not finite(value) or not low <= value <= high:
            raise ValueError('Invalid neck coordination parameter: '+key)
    if n.get('stop_deadband',.08)>=n.get('deadband',.18):
        raise ValueError('Neck hysteresis thresholds must be ordered')


class VisualNeckAssist:
    """Recruit the neck from fresh image-error growth, never an eye-position timer.

    The existing neck hysteresis now applies to normalized image error. Two
    image pixels of accumulated growth reject subpixel trend noise. Fresh eye
    feedback also recruits the neck when remaining eye travel is being consumed,
    even if the moving camera reduces image error. Command evidence is only an
    explicit offline simulation fallback. No command is measured head motion.
    """
    def __init__(self, config):
        self.config = config
        self.reset()

    def reset(self):
        self.stamp = None
        self.raw = self.filtered = self.growth = 0.
        self.direction = 0
        self.reason = 'eyes_only'

    def step(self, packet, state, eye, eye_motion, eye_span,eye_fresh=True):
        n = self.config['neck']
        if state != 'tracking':
            self.reset()
            self.reason = 'no_fresh_face'
            return 0.
        if not eye_fresh:
            self.reset();self.reason='eye_feedback_stale'
            return 0.
        stamp = packet['timestamp_monotonic']
        if self.stamp is None or stamp > self.stamp:
            raw = float(packet['target']['x'])
            increasing = self.stamp is not None and raw*self.raw > 0 and abs(raw) > abs(self.raw)
            if self.stamp is None:
                self.filtered, self.growth = raw, 0.
                self.reason='eyes_only'
            else:
                frame_dt = stamp-self.stamp
                same_side = raw*self.raw > 0
                self.growth = (max(0., self.growth+abs(raw)-abs(self.raw))
                               if same_side else 0.)
                if not same_side:
                    # A confident new side must not wait for the old side's
                    # error to decay through zero. Target smoothing is retained.
                    self.filtered=raw
                else:
                    self.filtered += -math.expm1(-frame_dt/n['filter_tau_s'])*(raw-self.filtered)
            self.raw, self.stamp = raw, stamp
            sign = int(np.sign(raw))
            # A reversal must first brake the old request. It does not wait for
            # the eye to cross its mechanical centre, even at a neck endpoint.
            if self.direction and (sign != self.direction or abs(raw) <= n['stop_deadband']):
                self.direction = 0
                self.growth = 0.
                self.reason = 'braking'
            saturated = eye*sign >= 1.-1./eye_span
            growing = increasing and self.growth >= 4./self.config['camera']['width']
            if not self.direction:
                if abs(raw) >= n['deadband'] and growing and eye_motion*sign > 0:
                    self.direction, self.reason = sign, 'growing_error'
                elif (abs(raw)>=n['deadband'] and eye_motion*sign>0
                      and eye*sign>=n.get('eye_assist_ratio',.25)):
                    # The eye-mounted camera can reduce image error while
                    # eye travel is being consumed. Do not wait for saturation.
                    self.direction,self.reason=sign,'eye_reserve'
                elif (n.get('coordination_mode')=='fixed_camera_eye_offset'
                      and abs(raw)>=n['deadband'] and eye*sign>=n.get('eye_assist_ratio',.25)):
                    # A fixed camera is unaffected by eye rotation. Once the
                    # measured eye has settled on an off-centre face, the neck
                    # must still assist; renewed eye motion is not required.
                    self.direction,self.reason=sign,'fixed_camera_eye_offset'
                elif abs(raw) > n['stop_deadband'] and saturated:
                    self.direction, self.reason = sign, 'eye_limit'
            if self.direction:
                self.reason = 'assisting' if self.reason == 'eyes_only' else self.reason
        if not self.direction:
            return 0.
        # Filtering cannot request motion in the old direction after a reversal.
        error = self.direction*max(0., self.direction*self.filtered-n['stop_deadband'])
        return n['sign']*n['gain_counts_s']*error


class MojiaPursuit:
    def __init__(self, config, ids, speeds, neck=False,neck_bounds=None):
        self.config, self.ids, self.speeds, self.neck = config, ids, np.asarray(speeds), neck
        self.camera_yaw,self.camera_pitch=camera_axes(config)
        self.camera_eye_id=self.camera_yaw['id']
        if neck:
            if neck_bounds is None:neck_bounds=neck_command_limits(config)
            self.neck_bounds=tuple(neck_bounds)
        self.policy = GazePolicy(config)
        self.velocity = 0.
        self.assist = VisualNeckAssist(config)
        self.eye_observation = None
        self.eye_observed_at=-math.inf
        self.eye_motion = 0.
        self.eye_motion_at = -math.inf
        self.measured_eye = False
        self.return_started=None;self.return_origin=None;self.return_duration=None
        plan=upstream_settings(config['neck'])
        self.upstream=(UpstreamTrajectory(*self.neck_bounds,
            min(config['neck']['speed_counts_s'],self.speeds[self.ids.index(32)]),plan,
            config['neck'].get('return_duration_s',3.)) if neck and plan['enabled'] else None)

    def return_window(self,position):
        if not self.neck:return 5.
        if self.upstream is not None:return self.upstream.return_window(position)
        n=self.config['neck'];speed=min(n['speed_counts_s'],self.speeds[self.ids.index(n['id'])])
        distance=abs(position-2047)
        duration=max(n.get('return_duration_s',3.),1.875*distance/speed)
        tail=n.get('target_filter_tau_s',0.)*math.log(max(1.,distance/.25))
        return max(5.,duration+tail+1.)

    def observe_eye(self, position, now, measured=True):
        """Record the camera eye's feedback without adding serial reads."""
        if not math.isfinite(position) or not math.isfinite(now):
            raise ValueError('Invalid eye observation')
        if measured and not self.measured_eye:
            self.eye_observation = None
            self.eye_motion = 0.
        self.measured_eye = self.measured_eye or measured
        self.eye_observed_at=now
        if self.eye_observation is None:
            self.eye_observation = float(position)
        delta = position-self.eye_observation
        if abs(delta) >= 1.:
            self.eye_motion, self.eye_motion_at = float(np.sign(delta)), now
            self.eye_observation = float(position)

    def step(self, packet, previous, dt, now, returning=False, applied_neck=None,attention_hold=False):
        c, n = self.config['control'], self.config['neck']
        anchor,vertical=self.camera_yaw,self.camera_pitch
        applied = [axis_normalized(anchor, previous[self.ids.index(anchor['id'])]),
                   axis_normalized(vertical,previous[self.ids.index(vertical['id'])]) if vertical else 0.]
        options={'attention_hold':True} if attention_hold else {}
        xy, weight, state = self.policy.step(packet, now, dt, applied,**options)
        lost_return=state in ('releasing','idle')
        return_center=returning or lost_return
        if not self.measured_eye:
            self.observe_eye(previous[self.ids.index(self.camera_eye_id)], now, measured=False)
        eye_motion = self.eye_motion if now-self.eye_motion_at <= self.config['transport']['max_age_s'] else 0.
        if anchor['positive'] < anchor['neutral']:
            eye_motion = -eye_motion
        eye_fresh=not self.measured_eye or 0<=now-self.eye_observed_at<=self.config['transport']['max_age_s']
        eye_offset=axis_normalized(anchor,self.eye_observation) if self.measured_eye else applied[0]
        result = np.full(len(previous), 2047.)
        step_base=previous
        for a in c['axes']:
            coordinate=0 if a['coordinate']=='x' else 1
            result[self.ids.index(a['id'])] = 2047. if returning else 2047*(1-weight)+weight*axis_position(a, xy[coordinate])
            if attention_hold and not return_center:result[self.ids.index(a['id'])]=previous[self.ids.index(a['id'])]
        if self.neck:
            col = self.ids.index(32);position = previous[col]
            eye = eye_offset
            desired = 0.
            if self.upstream is not None:
                if self.upstream.position is None:self.upstream.reset(position)
                if return_center or attention_hold:self.assist.reset()
                else:
                    span=abs(anchor['positive' if eye>=0 else 'negative']-anchor['neutral'])
                    desired=self.assist.step(packet,state,eye,eye_motion,span,eye_fresh)
                goal=self.upstream.step(desired,dt,returning=return_center)
                self.velocity=self.upstream.velocity
                self.return_duration=self.upstream.last_diagnostic['return_duration_s']
            elif return_center:
                self.assist.reset()
                if self.return_started is None:
                    origin=position if applied_neck is None else applied_neck
                    if not math.isfinite(origin) or not self.neck_bounds[0]<=origin<=self.neck_bounds[1]:
                        raise ValueError('Invalid applied neck position for neutral return')
                    self.return_started=now;self.return_origin=float(origin)
                    speed=min(n['speed_counts_s'],self.speeds[col])
                    self.return_duration=max(n.get('return_duration_s',3.),1.875*abs(origin-2047)/speed)
                    step_base=np.array(previous,copy=True);step_base[col]=origin
                u=float(np.clip((now-self.return_started)/self.return_duration,0.,1.))
                blend=u*u*u*(10+u*(-15+6*u))
                goal=self.return_origin+(2047-self.return_origin)*blend
                desired=(2047-self.return_origin)*30*u*u*(1-u)*(1-u)/self.return_duration
            elif attention_hold:
                self.assist.reset();goal=position
            else:
                self.return_started=self.return_origin=self.return_duration=None
                span = abs(anchor['positive' if eye >= 0 else 'negative']-anchor['neutral'])
                desired = self.assist.step(packet,state,eye,eye_motion,span,eye_fresh)
                desired=float(np.clip(desired,-n['speed_counts_s'],n['speed_counts_s']))
                goal=position+desired*dt
            low, high = self.neck_bounds
            goal=float(np.clip(goal,low,high))
            if self.upstream is None:self.velocity=(goal-step_base[col])/dt
            result[col] = goal
        return limit_step(step_base, result, self.speeds, dt), dict(
            state=state, weight=weight, eye_error_x=float(xy[0]), neck_velocity=self.velocity,
            image_error_x=self.assist.raw, filtered_image_error_x=self.assist.filtered,
            image_error_growth=self.assist.growth, camera_timestamp=self.assist.stamp,
            eye_motion_direction=eye_motion, eye_motion_source='encoder' if self.measured_eye else 'command_simulation',
            eye_offset_command=float(applied[0]),eye_offset_measured=float(eye_offset) if self.measured_eye else None,
            eye_feedback_age_s=now-self.eye_observed_at if self.measured_eye else None,
            camera_eye=c.get('camera_eye'),camera_eye_id=self.camera_eye_id,
            returning_to_center=return_center,
            neck_assist_reason='returning' if returning else 'lost_face_return' if lost_return else 'attention_pause' if attention_hold else self.assist.reason,
            neck_requested_velocity=desired if self.neck else 0.,
            neck_return_duration_s=self.return_duration if self.neck and return_center else None,
            upstream_trajectory=(dict(self.upstream.last_diagnostic) if self.upstream is not None else {'enabled':False}),
            neck_at_limit=bool(self.neck and (result[self.ids.index(32)]<=low or result[self.ids.index(32)]>=high)))


class NeckCommandScheduler:
    """Filter neck targets and match servo speed to average trajectory rate.

    Filtered integer changes are sent each control tick. Unfiltered inputs
    retain tiny-target coalescing. Eye targets and speed ceilings are unchanged.
    """
    def __init__(self, position, now, maximum_speed, adaptive_speed=True,endpoints=(),filter_tau_s=0.):
        if not math.isfinite(filter_tau_s) or not 0<=filter_tau_s<=1:
            raise ValueError('Invalid neck target filter time constant')
        self.goal=int(round(position))
        self.filtered_position=float(position);self.updated_at=now;self.filter_tau_s=filter_tau_s
        self.sent_at=now
        self.maximum_speed=int(maximum_speed)
        self.adaptive_speed=adaptive_speed
        self.endpoints=set(endpoints)
        self.speed=min(50,self.maximum_speed) if adaptive_speed else self.maximum_speed

    def step(self, planned, now, returning=False):
        dt=now-self.sent_at
        filter_dt=now-self.updated_at
        if dt<=0 or filter_dt<=0 or not math.isfinite(planned) or not math.isfinite(now):
            raise ValueError('Invalid neck scheduler sample')
        alpha=-math.expm1(-filter_dt/self.filter_tau_s) if self.filter_tau_s else 1.
        self.filtered_position+=alpha*(planned-self.filtered_position);self.updated_at=now
        goal=int(round(self.filtered_position))
        delta=abs(goal-self.goal)
        final_home=returning and goal==2047
        endpoint=goal in self.endpoints
        if self.filter_tau_s and abs(self.filtered_position-self.goal)<1. and not (final_home or endpoint):
            return self.goal,self.speed
        # Re-coalescing a filtered curve every40ms recreates large position
        # stairs. With smoothing enabled, transmit each changed integer goal.
        ready=self.filter_tau_s>0 or (dt>=.04 and (delta>=2 or final_home or goal in self.endpoints))
        if delta and ready:
            # SMS fine speed units retain approximately 50-count/s precision.
            speed=math.ceil((delta/dt)/50)*50
            self.speed=min(self.maximum_speed,max(1,speed)) if self.adaptive_speed else self.maximum_speed
            self.goal,self.sent_at=goal,now
        return self.goal,self.speed
