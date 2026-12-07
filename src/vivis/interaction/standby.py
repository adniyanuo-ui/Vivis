"""Shared idle/interaction motion: camera-free standby or visual social response."""
import argparse
import copy
import csv
from datetime import datetime
import fcntl
import json
import math
from pathlib import Path
import random
import signal
import time
from types import SimpleNamespace

import numpy as np
from vivis.paths import ROOT
from vivis.interaction.authored_poses import PoseMixer, scaled_mix, validate_mix
from vivis.runtime.robot import Robot
from vivis.runtime.show import prepare,prepare_round,recovery_clearance_plan,unload_tongue,mouth_gain_targets
from vivis.runtime.developer import check_competitors,vision_service
from vivis.runtime.homing import recovery_policy
from vivis.runtime.playback import play
from vivis.runtime.cancellation import operator_cancelled
from vivis.interaction.follow import MonotonicClock
from vivis.interaction.animation import FrameMapper
from vivis.motion.mapping import compile_trajectory,read_json,live_preflight,direct_mouth_ids
from vivis.motion.ownership import MojiaPlaybackGaze,PreviewPublisher
from vivis.vision.pursuit import NeckCommandScheduler
from vivis.motion.upstream import configure as configure_trajectory
from vivis.vision.parallel_follow import configure as configure_parallel
from vivis.vision.independent_follow import configure as configure_independent
from vivis.vision.policy import TargetReceiver,validate_packet,axis_normalized,axis_position
from vivis.interaction.smile import SmileGate,selected_face_allowed
from vivis.interaction.attention import AttentionRhythm


class IdleFrames:
    def __init__(self,mapper,settings,seed=None,tracking=None,perception=None):
        self.mapper,self.c=mapper,settings;self.rng=random.Random(seed)
        self.behavior=settings.get('behavior','standby')
        self.tracking,self.perception=tracking,perception
        self.presence_only=settings.get('presence_only',False)
        self.receiver=self.publisher=None;self.smile=0.;self.last_time=None;self.last_publish=-math.inf
        self.attention=AttentionRhythm(settings.get('attention',{'enabled':False}),seed=seed)
        self.missing_since=None;self.missing_origin=0.
        self.smile_ticks=0;self.smile_peak=0.;self.social_delta_by_id={}
        self.mouth=None
        from vivis.interaction.conversation_expression import ConversationEnvelope,configuration,resting_pose
        from vivis.interaction.expression_intent import configuration as expression_configuration
        cosmetic=configuration()
        self.resting_pose=resting_pose(cosmetic,expression_configuration())
        self.conversation_expression=ConversationEnvelope(None,cosmetic,self.resting_pose)
        if self.resting_pose:mapper.prepare_expression_mapping()
        self.speech_owned_ids=sorted(set(mapper.ids)&{sid for name,axes in mapper.shapes.items()
            if name.startswith(('Mouth','Jaw','Tongue')) for sid in axes})
        self.response=settings.get('social_response',{'enabled':False})
        self.tracking_enabled=settings.get('tracking_enabled',False)
        if type(self.tracking_enabled) is not bool or type(self.response.get('enabled')) is not bool:
            raise ValueError('Invalid standby vision switch')
        if self.response['enabled']:
            SmileGate(self.response['gate'])
            selected_face_allowed(self.response,0)
            tau=self.response['filter_tau_s']
            if type(tau) not in (int,float) or not math.isfinite(tau) or not .01<=tau<=1:
                raise ValueError('Invalid standby response filter')
        self.response_tau=self.response['filter_tau_s'] if self.response['enabled'] else .08
        self.expression_response=None
        response_policy=self.response.get('expression_responses',{'enabled':False})
        if response_policy.get('enabled') and self.response['enabled']:
            if self.behavior!='interaction':raise ValueError('Rich social expressions require interaction mode')
            from vivis.interaction.expression_intent import configuration
            from vivis.interaction.social_expression import SocialExpressionResponse
            expressions=configuration()
            self.expression_response=SocialExpressionResponse(response_policy,expressions['presets'],
                expressions['attack_s'],expressions['release_s'],tracking['transport']['max_age_s'] if tracking else .3)
            mapper.prepare_expression_mapping()
        self.missing_hold=self.response.get('missing_hold_s',0.)
        self.missing_release=self.response.get('missing_release_s',.08)
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (self.missing_hold,self.missing_release))
                or not 0<=self.missing_hold<=1 or not .05<=self.missing_release<=3):
            raise ValueError('Invalid standby missing-smile release')
        self.glance_tau=settings.get('glance_blend_tau_s',.25)
        if type(self.glance_tau) not in (int,float) or not math.isfinite(self.glance_tau) or not .05<=self.glance_tau<=2:
            raise ValueError('Invalid standby glance blend')
        for key in ('blink_interval_s','look_interval_s'):
            values=settings[key]
            if len(values)!=2 or not all(type(v) in (int,float) and math.isfinite(v) for v in values) or not 2<=values[0]<=values[1]<=120:
                raise ValueError('Invalid standby interval')
        if (not .2<=settings['blink_duration_s']<=2 or not 0<=settings['blink_peak']<=1
                or not 2<=settings['look_duration_s']<=10 or not 0<=settings['eye_yaw_span_counts']<=60
                or not 0<=settings['neck_yaw_span_counts']<=32):raise ValueError('Invalid standby motion')
        self.next_blink=self.rng.uniform(*settings['blink_interval_s']);self.blink=None
        self.next_look=self.rng.uniform(*settings['look_interval_s']);self.look=None;self.direction=1
        self.blinks=self.looks=0
        self.time_offset=0.

    @staticmethod
    def smooth(value):return value**3*(10+value*(-15+6*value))

    def sample(self,t,now):
        t+=self.time_offset
        c=self.c;weights=[0.]*52
        if t>=self.next_blink:
            self.blink=t;self.next_blink=t+self.rng.uniform(*c['blink_interval_s']);self.blinks+=1
        if self.blink is not None:
            u=(t-self.blink)/c['blink_duration_s']
            if u<1:
                phase=u/.4 if u<.4 else (1-u)/.6
                value=c['blink_peak']*self.smooth(max(0.,min(1.,phase)))
                for name in ('EyeBlinkLeft','EyeBlinkRight'):weights[self.mapper.order.index(name)]=value
        desired=0.;observed=False;pattern=None
        if self.receiver is not None and self.response['enabled']:
            packet=self.receiver.poll(now)
            try:
                validate_packet(packet,now,self.receiver.max_age)
                pattern=packet.get('social_expression')
                if pattern is not None and pattern.get('timestamp_monotonic')!=packet['timestamp_monotonic']:pattern=None
                event=packet['social_smile'];strength=event['strength'];stamp=event['timestamp_monotonic']
                if (packet['target'] is not None and event.get('schema_version')=='vivis-smile-event-1.0'
                        and event.get('valid') is True and type(strength) in (int,float)
                        and math.isfinite(strength) and 0<=strength<=1
                        and type(stamp) in (int,float) and stamp==packet['timestamp_monotonic']):
                    desired=strength;observed=True
            except (TypeError,ValueError,KeyError,AttributeError):pass
        if observed:self.missing_since=None
        else:
            if self.missing_since is None:self.missing_since=now;self.missing_origin=self.smile
            u=max(0.,min(1.,(now-self.missing_since-self.missing_hold)/self.missing_release))
            desired=self.missing_origin*(1-self.smooth(u))
        dt=1/60 if self.last_time is None else max(0.,min(.1,now-self.last_time));self.last_time=now
        automatic=self.expression_response.step(pattern,now) if self.expression_response else {}
        if self.expression_response and self.expression_response.state in ('concern','listening'):desired=0.
        if getattr(self,'expression_intent',None) is not None:
            desired=self.expression_intent.step(desired,now)
        conversation=getattr(self,'conversation_expression',None)
        explicit=getattr(self,'expression_intent',None)
        active=explicit.active if explicit is not None else None
        command=bool(active and active['source']=='command' and active['expression']!='auto'
            and (now<active['expires_monotonic'] or explicit.blend>.01))
        resting_allowed=not (self.expression_response and self.expression_response.state in ('concern','listening'))
        talking_pose=conversation.step(now,resting_allowed=resting_allowed) if conversation is not None else {}
        if conversation is not None and not command:desired*=conversation.smile_scale
        self.smile+=(desired-self.smile)*(-math.expm1(-dt/self.response_tau))
        speech=self.mouth.sample(now) if self.mouth else None
        if speech is not None:
            for i,name in enumerate(self.mapper.order[:52]):
                if name.startswith(('Mouth','Jaw','Tongue')):
                    gain=self.mapper.profile.get('speech_channel_gains',{}).get(name,1.)
                    weights[i]=min(1.,speech[i]*gain)
        self.mapper.speech_owned_ids=self.speech_owned_ids if speech is not None else []
        target=self.mapper.map_weights(weights,self.smile)
        if speech is not None and self.mapper.profile.get('mouth_motion_gain',1.)!=1.:
            target=mouth_gain_targets(self.mapper.profile,self.mapper.ids,target[None,:],
                self.mapper.profile['mouth_motion_gain'])[0][0]
        envelope=getattr(self,'expression_intent',None)
        blink_axes=set()
        if automatic or envelope is not None or conversation is not None:
            self.mapper.prepare_expression_mapping()
            for name in ('EyeBlinkLeft','EyeBlinkRight'):
                if weights[self.mapper.order.index(name)]>0:blink_axes|=self.mapper.expression_axes[name]
        if automatic:
            # Keep the accepted fast smile and speech articulation untouched.
            # Add brow/eyelid responses through the same calibrated mapper.
            amount=1-(envelope.blend if envelope is not None else 0.)
            expression={name:value*amount for name,value in automatic.items()
                if not name.startswith(('Mouth','Jaw','Tongue')) and name not in self.mapper.social}
            # last_fused already includes channel gains; the shared expression
            # mapper applies them once to its unscaled input.
            base=np.asarray(self.mapper.last_fused)/self.mapper.gains
            target=self.mapper.apply_expression(target,base,expression,1.,'social',protected_ids=blink_axes)
            self.expression_response.diagnostic.update(control_target_only=True,
                target_actuator_ids=list(self.mapper.last_expression_ids),
                speech_owned_ids=list(self.mapper.speech_owned_ids),blink_owned_ids=sorted(blink_axes))
        if envelope is not None:
            mixed_pose=bool(active and active.get('poses'))
            channel_source='social' if mixed_pose else envelope.channel_source
            extra_protected=set()
            if mixed_pose and self.tracking_enabled:extra_protected.update((7,8,22,23))
            if mixed_pose and conversation and conversation.diagnostic.get('phase')=='speaking':
                extra_protected.update(self.speech_owned_ids)
            target=self.mapper.apply_expression(target,weights,envelope.channel_weights,envelope.channel_blend,channel_source,
                protected_ids=blink_axes|extra_protected)
            if envelope.active and envelope.active['weights']:self.mapper.prepare_expression_mapping()
            blocked=(set(self.mapper.speech_owned_ids)|set(self.mapper.profile.get('gaze_owner_ids',[]))|blink_axes) if envelope.channel_source=='social' else set()
            if not (active and active.get('poses')):
                envelope.acknowledge(self.mapper.expression_axes,blocked)
        if conversation is not None and not command and talking_pose:
            base=np.asarray(self.mapper.last_fused)/self.mapper.gains
            if conversation.diagnostic.get('style')=='default_smile':
                # The default is a floor, not a replacement for the user's
                # stronger mirrored smile or the already established blink.
                talking_pose={k:max(v,base[self.mapper.order.index(k)]) for k,v in talking_pose.items()}
            target=self.mapper.conversation_target(target,base,talking_pose,speech,
                conversation.c['shared_mouth'],protected_ids=blink_axes)
            conversation.diagnostic.update(target_actuator_ids=self.mapper.last_conversation_ids,
                shared_mouth_delta_counts=self.mapper.last_conversation_mouth_delta)
        elif conversation is not None:
            conversation.diagnostic.update(target_actuator_ids=[],shared_mouth_delta_counts={},
                suppressed_by_explicit_command=command)
        self.smile_ticks+=int(self.smile>.01);self.smile_peak=max(self.smile_peak,self.smile)
        for sid,delta in zip(self.mapper.ids,self.mapper.last_social_delta):
            self.social_delta_by_id[sid]=max(self.social_delta_by_id.get(sid,0.),abs(float(delta)))
        if t>=self.next_look:
            self.look=t;self.next_look=t+self.rng.uniform(*c['look_interval_s'])
            self.direction=self.rng.choice((-1,1));self.looks+=1
        blend=0.
        if self.look is not None:
            u=(t-self.look)/c['look_duration_s']
            if u<1:blend=self.smooth(2*u if u<.5 else 2*(1-u))*self.direction
        motors={m['id']:m for m in self.mapper.profile['motors']}
        for sid,span in ((8,c['eye_yaw_span_counts']),(23,c['eye_yaw_span_counts']),(32,c['neck_yaw_span_counts'])):
            if sid in self.mapper.ids:
                m=motors[sid];target[self.mapper.ids.index(sid)]=np.clip(m['neutral']+span*blend,m['safe_min'],m['safe_max'])
        mixer=getattr(self,'pose_mixer',None)
        if mixer is not None:
            mix={}
            if command and now<active['expires_monotonic']:
                mix=scaled_mix(active.get('poses',{}),active['intensity'])
            elif not command and conversation and conversation.diagnostic.get('phase')=='speaking':
                candidate=conversation.packet.get('poses',{})
                try:
                    validate_mix(candidate,mixer.poses)
                    mix=candidate
                except ValueError:
                    pass
            blocked=blink_axes | set(self.mapper.speech_owned_ids)
            if conversation and conversation.diagnostic.get('phase')=='speaking':
                blocked.update(self.speech_owned_ids)
            if self.tracking_enabled:blocked.update((7,8,22,23))
            target=mixer.apply(target,mix,dt,envelope.c['attack_s'],envelope.c['release_s'],blocked)
            if active and active.get('poses'):
                owned=set().union(*(mixer.axes_for(n) for n in active['poses'])) & set(self.mapper.ids)
                envelope.acknowledge(self.mapper.expression_axes,blocked,owned)
        if not self.tracking_enabled:self.publish(now,target,dict(state='idle',tracking_active=False))
        return target

    def publish(self,now,target,diagnostic):
        if self.publisher is not None and now-self.last_publish>=.2:
            if self.expression_response:diagnostic=dict(diagnostic,automatic_expression=self.expression_response.diagnostic)
            diagnostic=dict(diagnostic,conversation_expression=dict(self.conversation_expression.diagnostic))
            self.publisher.submit(dict(active=True,program=self.behavior,updated_monotonic=now,
                **diagnostic,command_ids=self.mapper.profile['diagnostic_command_ids'],social_smile_strength=self.smile,
                social_response_ticks=self.smile_ticks,nominal_goals=dict(zip(self.mapper.ids,map(float,target)))))
            self.last_publish=now

    def summary(self):
        return dict(blinks=self.blinks,glances=self.looks,tracking_enabled=self.tracking_enabled,
            attention_enabled=self.attention.enabled,attention_aversion_count=self.attention.count,
            smile_enabled=self.response['enabled'],smile_channel_gain=self.mapper.smile_strength,
            resting_smile_enabled=bool(self.resting_pose and self.conversation_expression.c['resting_smile_intensity']>0),
            resting_smile_intensity=self.conversation_expression.c['resting_smile_intensity'],
            social_response_ticks=self.smile_ticks,social_envelope_peak=self.smile_peak,
            social_target_delta_peak_by_id=self.social_delta_by_id,
            expression_responses_enabled=self.expression_response is not None,
            automatic_expression=self.expression_response.diagnostic if self.expression_response else None)


class StandbyGaze(MojiaPlaybackGaze):
    """Existing pursuit owns eyes/neck; quiet glances fade in after neutral return.

    Small idle offsets are intents, not synthetic camera/encoder observations.
    They are bounded by the same command envelope and sent by the one runtime.
    """
    def __init__(self,config,profile,ids,receiver,source):
        super().__init__(config,profile,ids,receiver,neck=True)
        self.source=source;self.glance_blend=0.
        self.neutral=source.mapper.neutral
        self.low=np.array([m['safe_min'] for sid in ids for m in profile['motors'] if m['id']==sid])
        self.high=np.array([m['safe_max'] for sid in ids for m in profile['motors'] if m['id']==sid])
        self.acoustic=None;self.acoustic_mailbox=None;self.acoustic_owned=False
        path=getattr(source,'acoustic_path',None)
        if path is not None:
            from vivis.interaction.sound_attention import GlanceMotion,Mailbox,configuration
            c=configuration(mount=config.get('sound_direction_mount'))
            if c['enabled']:
                motors={m['id']:m for m in profile['motors']}
                axes={a['id']:a for a in config['control']['axes']}
                axes.update({sid:{} for sid in (32,33,34) if sid in self.owned})
                self.acoustic=GlanceMotion(c,ids,{s:motors[s]['safe_min'] for s in axes},
                    {s:motors[s]['safe_max'] for s in axes},{s:motors[s]['max_speed_counts_s'] for s in axes},
                    self.neutral,axes,config['neck']['upstream_trajectory'],
                    horizontal_sign=config.get('sound_direction_motion_sign',1))
                self.acoustic_mailbox=Mailbox(path,path.with_name('sound_attention_feedback.json')).start()

    def finish(self,completed,error):
        if self.acoustic_mailbox:self.acoustic_mailbox.close()
        return super().finish(completed,error)

    def reseed_acoustic(self,values,now):
        """Hand actual returned targets back to pursuit, never an old side goal."""
        self.previous=np.asarray(values)[self.controller_columns].copy()
        self.controller.observe_eye(self.previous[self.controller_ids.index(self.camera_eye_id)],now)
        if self.controller.upstream:self.controller.upstream.reset(self.previous[self.controller_ids.index(32)])
        if self.platform:self.platform.reset(dict(zip(self.ids,map(float,values))),now)
        if self.scheduler:
            self.scheduler=NeckCommandScheduler(self.previous[self.controller_ids.index(32)],now,self.speeds[-1],
                adaptive_speed=self.config['neck']['adaptive_speed'],endpoints=self.controller.neck_bounds,
                filter_tau_s=self.config['neck'].get('target_filter_tau_s',0.))

    def apply(self,base,last,dt,now):
        packet=self.receiver.poll(now);visible=False
        try:
            validate_packet(packet,now,self.receiver.max_age);visible=packet['target'] is not None
        except (ValueError,KeyError,TypeError,AttributeError):pass
        if self.acoustic:
            override,status=self.acoustic.step(self.acoustic_mailbox.latest,last,packet,now)
            self.acoustic_mailbox.submit(status)
            if status.get('brake_requested'):
                return super().apply(base,last,dt,now,attention_hold=True)
            if override is not None:
                result=np.array(base,copy=True)
                for sid,value in override.items():result[self.ids.index(sid)]=value
                self.speed_overrides={32:int(self.speeds[-1])}
                self.last_diagnostic=dict(state='acoustic_attention',sound_attention=status)
                self.source.publish(now,result,self.last_diagnostic)
                self.acoustic_owned=True
                if self.acoustic.episode is None:self.reseed_acoustic(result,now)
                return result
            if self.acoustic_owned:
                self.reseed_acoustic(last,now);self.acoustic_owned=False
        attention=self.source.attention.step(visible,now,self.source.smile>.1)
        options={'attention_hold':True} if attention['pause'] else {}
        result=super().apply(base,last,dt,now,**options)
        invalid=~np.isfinite(result)|(result<self.low)|(result>self.high)
        if np.any(invalid):
            details='; '.join(f'ID{self.ids[i]} target={result[i]:.17g} limits=[{self.low[i]:g},{self.high[i]:g}]'
                             for i in np.flatnonzero(invalid))
            raise ValueError('Standby pursuit target exceeds command limits: '+details)
        d=self.last_diagnostic
        if attention['started']:
            axis=next(a for a in self.config['control']['axes'] if a['id']==self.camera_eye_id)
            offset=axis_normalized(axis,float(result[self.ids.index(axis['id'])]))
            if abs(offset)>.7:self.source.attention.direction=-1 if offset>0 else 1
        if not (self.returning or self.platform_returning) and attention['blend']>0:
            for axis in self.config['control']['axes']:
                col=self.ids.index(axis['id']);intent=self.source.attention
                delta=intent.direction*intent.eye_yaw_fraction if axis['coordinate']=='x' else intent.eye_pitch_fraction
                position=axis_normalized(axis,float(result[col]))+delta*attention['blend']
                result[col]=axis_position(axis,max(-1.,min(1.,position)))
        d['attention']=attention
        centered=np.max(abs(result[self.columns]-self.neutral[self.columns]))<1.
        idle=d['state']=='idle' and centered and not self.returning
        self.glance_blend+=(float(idle)-self.glance_blend)*(-math.expm1(-dt/self.source.glance_tau))
        # Only the already bounded horizontal idle intents differ from neutral.
        result[self.columns]+=(np.asarray(base)[self.columns]-self.neutral[self.columns])*self.glance_blend
        result[self.columns]=np.clip(result[self.columns],self.low[self.columns],self.high[self.columns])
        envelope=getattr(self.source,'expression_intent',None)
        if envelope is not None:
            for sid in self.source.mapper.last_expression_eye_ids:
                col=self.ids.index(sid)
                result[col]+=(base[col]-result[col])*envelope.channel_blend
            d['expression_eye_override_ids']=self.source.mapper.last_expression_eye_ids
        d.update(standby_glance_blend=self.glance_blend,tracking_active=d['state'] in ('tracking','holding'))
        if getattr(self.source,'expression_response',None):d['automatic_expression']=dict(self.source.expression_response.diagnostic)
        if getattr(self.source,'conversation_expression',None):d['conversation_expression']=dict(self.source.conversation_expression.diagnostic)
        self.source.publish(now,result,d)
        return result


def plan(robot,settings,seconds):
    if (settings.get('schema_version')!='vivis-standby-1.0' or type(seconds) not in (int,float)
            or not math.isfinite(seconds) or not 1<=seconds<=3600):raise ValueError('Invalid standby configuration/duration')
    behavior=settings.get('behavior','standby')
    if behavior not in ('standby','interaction'):raise ValueError('Unknown idle behavior')
    if behavior=='standby' and (settings.get('tracking_enabled') or settings.get('social_response',{}).get('enabled')):
        raise ValueError('Standby must keep camera off; use the interaction behavior')
    profile=robot.motion_profile()
    with robot.resolve('channels').open(encoding='utf-8-sig',newline='') as f:order=next(csv.reader(f))[2:]
    shapes={s['shape']:{p['id']:p['position'] for p in s['positions']} for s in read_json(robot.calibration)['blendShapes']}
    tracking_enabled=settings.get('tracking_enabled',False)
    response=settings.get('social_response',{'enabled':False})
    if (type(tracking_enabled) is not bool or not isinstance(response,dict)
            or type(response.get('enabled')) is not bool):raise ValueError('Invalid standby vision switch')
    presence_only=settings.get('presence_only',False)
    if type(presence_only) is not bool:raise ValueError('Invalid presence-only setting')
    needs_camera=tracking_enabled or response.get('enabled',False) or presence_only
    config=robot.tracking(device=None if needs_camera else 'unused',reception=True) if needs_camera else None
    perception=None
    if config is not None:
        if robot.definition['defaults'].get('hold_vertical_eyes'):
            held={a['id'] for a in config['control']['axes'] if a['coordinate']=='y'}
            config['control'].update(vertical_enabled=False,held_eye_ids=sorted(held))
            config['control']['axes']=[a for a in config['control']['axes'] if a['id'] not in held]
        config['social_smile']={'enabled':False};config['face_expression']={'enabled':False}
        if behavior=='interaction' or presence_only:
            from vivis.interaction.knowledge import Knowledge
            knowledge=Knowledge(robot.path)
            if knowledge.recognition:config['familiar_faces']=knowledge.recognition
        if response.get('enabled'):
            perception=read_json(ROOT/response['perception'])
            config['social_smile']=dict(enabled=True,gate=copy.deepcopy(response['gate']),face_selection=response.get('face_selection','single'),
                **{k:perception[k] for k in ('model','sha256')})
        mode='eyes-neck' if tracking_enabled else 'face'
        configure_trajectory(config,mode);configure_parallel(config,mode);configure_independent(config,mode)
    face,zero,_=compile_trajectory(np.zeros((1,61)),order,shapes,profile,scope='face_eyes' if tracking_enabled else 'face')
    eligible=set(face)|{7,8,22,23,32,33,34};home=robot.home('eyes-neck')
    home['axes']=[a for a in home['axes'] if a['id'] in eligible]
    ids=sorted(a['id'] for a in home['axes']);profile['motors']=[m for m in profile['motors'] if m['id'] in ids]
    if set(ids)!={m['id'] for m in profile['motors']}:raise ValueError('Standby ownership mismatch')
    speed=settings['home_speed_counts_s']
    if type(speed) is not int or not 1<=speed<=min(m['max_speed_counts_s'] for m in profile['motors']):
        raise ValueError('Standby home speed exceeds canonical motor caps')
    profile.update(diagnostic_command_ids=ids,held_eye_ids=[],held_neck_ids=[],gaze_owner_ids=[],
        developer_mode='face',scheduled_feedback=True,post_goal_quiet_ms=1,snapshot_chunk_bytes=2,
        face_update_hz=60,control_hz=60,capture_serial_trace=False,retain_event_limit=600)
    profile['mouth_command_mode']=profile.get('default_mouth_command_mode','limited')
    profile['direct_position_ids']=direct_mouth_ids(profile) if profile['mouth_command_mode']=='lips-direct' else []
    if tracking_enabled:
        profile['diagnostic_command_ids']=face
        profile,ids,_=prepare(config,profile,face,zero,False,1.,robot.telemetry(),'eyes-neck',
            profile['mouth_command_mode'],audio_required=False)
        home['axes']=[a for a in home['axes'] if a['id'] in ids]
    if set(ids)!={a['id'] for a in home['axes']}:raise ValueError('Standby home ownership mismatch')
    live_preflight(profile,ids,audio_required=False)
    profile['mouth_motion_gain']=robot.definition.get('defaults',{}).get('mouth_gain',1.)
    articulation=robot.definition.get('speech_articulation',{})
    gains={name:articulation.get(key,1.) for name,key in (
        ('MouthFunnel','round_lip_gain'),('MouthPucker','round_lip_gain'),('JawForward','jaw_forward_gain'))}
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in gains.values()):
        raise ValueError('Invalid per-body speech articulation gain')
    profile['speech_channel_gains']=gains
    mapper=FrameMapper(order,shapes,profile,ids,smile_strength=response.get('strength',0.) if response.get('enabled') else 0.,
        social_channels=response.get('channels'),scope='face',reserve_speech_resources=False)
    # Validate before opening hardware; gain affects speech, never startup or idle poses.
    mouth_gain_targets(profile,ids,mapper.neutral[None,:],profile['mouth_motion_gain'])
    source=IdleFrames(mapper,settings,tracking=config,perception=perception)
    neutral=np.repeat(mapper.neutral[None,:],math.ceil(seconds*60),axis=0)
    return profile,ids,home,mapper,source,neutral


def main(argv=None,default_config=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot',type=Path,default=ROOT/'configs/robots/xiaoshuai/robot.json')
    parser.add_argument('--config',type=Path,default=default_config or ROOT/'configs/interaction/standby.json')
    parser.add_argument('--seconds',type=float,default=600);parser.add_argument('--session-stop-file',type=Path)
    parser.add_argument('--tracking',choices=('on','off'),help='交互态可对照关闭跟随；真正待机固定关闭')
    parser.add_argument('--expression-responses',choices=('on','off'),help='交互态丰富表情回应开关；不改变原微笑参数')
    parser.add_argument('--smile',choices=('on','off'),help='交互态视觉微笑回应开关；默认微笑底态另由表情编排配置控制')
    parser.add_argument('--smile-strength',type=float,help='单次微笑增量0..0.5，不保存配置')
    parser.add_argument('--overlap-warmup',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--home-speed',type=int,help='Single-session homing cap in counts/s; saved parameters unchanged')
    parser.add_argument('--output',type=Path);parser.add_argument('--check',action='store_true')
    parser.add_argument('--continuous',action='store_true',help='持续接待/交互，不定时重启相机或重新回中')
    parser.add_argument('--speech-animation',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--expression-intent',type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args(argv);robot=Robot(args.robot);settings=read_json(args.config)
    if args.home_speed is not None:
        if not 1<=args.home_speed<=32767:parser.error('Invalid home speed')
        settings['home_speed_counts_s']=args.home_speed
    if args.smile_strength is not None and (not math.isfinite(args.smile_strength) or not 0<=args.smile_strength<=.5):
        parser.error('微笑增量须为有限数0..0.5')
    if args.tracking is not None:settings['tracking_enabled']=args.tracking=='on'
    if args.expression_responses is not None:
        response=settings.get('social_response',{})
        if settings.get('behavior')!='interaction' or 'expression_responses' not in response:
            parser.error('Rich expression responses require the interaction configuration')
        response['expression_responses']['enabled']=args.expression_responses=='on'
    if args.smile is not None:settings.setdefault('social_response',{})['enabled']=args.smile=='on'
    if args.smile_strength is not None:settings.setdefault('social_response',{})['strength']=args.smile_strength
    profile,ids,home,mapper,source,neutral=plan(robot,settings,1. if args.continuous else args.seconds)
    behavior=source.behavior
    if args.speech_animation is not None:
        if behavior!='interaction':parser.error('Speech animation is only owned by interaction')
        from vivis.speech.mouth import MouthReceiver
        source.mouth=MouthReceiver(args.speech_animation,mapper.order)
        if 'eyes-neck' in robot.definition.get('supported_modes',['face','eyes','eyes-neck']):
            source.acoustic_path=args.speech_animation.with_name('sound_attention.json')
    if args.expression_intent is not None:
        if behavior!='interaction':parser.error('Expression intents are only owned by interaction')
        from vivis.interaction.expression_intent import IntentEnvelope,configuration
        expression_config=configuration(robot=robot)
        source.expression_intent=IntentEnvelope(args.expression_intent,expression_config)
        if expression_config['authored']:
            source.pose_mixer=PoseMixer(expression_config['authored'],mapper.ids,mapper.neutral)
        from vivis.interaction.conversation_expression import ConversationEnvelope,configuration as conversation_configuration
        source.conversation_expression=ConversationEnvelope(args.expression_intent.with_name('conversation_expression.json'),
            conversation_configuration(),source.resting_pose)
        mapper.prepare_expression_mapping()
    needs_camera=source.tracking_enabled or source.response['enabled'] or source.presence_only
    required=[ROOT/source.perception[k] for k in ('python','model')] if source.perception else []
    if args.session_stop_file is not None:profile['session_stop_file']=str(args.session_stop_file.resolve())
    if args.check:
        print(json.dumps(dict(offline_valid=True,program=behavior,ids=ids,camera_opened=False,hardware_opened=False,
            continuous=args.continuous,tracking_enabled=source.tracking_enabled,smile_enabled=source.response['enabled'],
            smile_channel_gain=mapper.smile_strength,a2f_used=False,audio_opened=False,
            resting_smile_enabled=source.summary()['resting_smile_enabled'],
            resting_smile_intensity=source.summary()['resting_smile_intensity'],
            missing_dependencies=[str(x) for x in required if not x.is_file()]),ensure_ascii=False));return 0
    for path in required:
        if not path.is_file():parser.error('缺少待机视觉依赖：'+str(path)+'；运行python3 tools/setup_face_landmarker.py')
    check_competitors(needs_camera)
    output=args.output or ROOT/'outputs'/behavior/datetime.now().strftime('%Y%m%d_%H%M%S_%f');output.mkdir(parents=True,exist_ok=False)
    for name,data in [('settings',settings),('tracking',source.tracking),('profile',profile),('home',home)]:
        (output/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    stopped=False;stop_file=ROOT/'outputs/STOP'
    def stop(*_):
        nonlocal stopped
        stopped=True
    def guard():
        if stopped or stop_file.exists() or args.session_stop_file is not None and args.session_stop_file.exists():raise RuntimeError('Operator stop')
    handlers={sig:signal.signal(sig,stop) for sig in (signal.SIGTERM,signal.SIGINT)}
    motors={m['id']:m for m in profile['motors']};authorize=robot.definition['defaults'].get('authorized_tongue_observation',False)
    startup=robot.startup(active_ids=motors,inventory_ids=ids)
    home_args=SimpleNamespace(home_speed=settings['home_speed_counts_s'],home_only=True,usb_volume_times_three=False,
        authorized_tongue_observation=authorize,home_position_recovery=recovery_policy(home.get('disabled_position_recovery')),
        home_sensor_fault_confirmation=home.get('sensor_fault_confirmation',False))
    from vivis.runtime.motion_session import preparation_action
    home_args.motion_session,home_args.preparation_action=preparation_action(robot)
    report={};result=dict(completed=False,camera_opened=False,program=behavior,audio_opened=False,a2f_used=False)
    receiver=publisher=None
    lock_path=ROOT/'outputs/developer/control.lock';lock_path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with lock_path.open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            status=ROOT/'outputs/runtime/control_status.json';status.parent.mkdir(parents=True,exist_ok=True)
            publisher=PreviewPublisher(status);source.publisher=publisher
            try:
                options={'wait_ready':False} if args.overlap_warmup else {}
                python=str(ROOT/source.perception['python']) if source.perception else None
                with vision_service(output/'tracking.json',output,needs_camera,python=python,**options) as vision:
                    if needs_camera:
                        receiver=TargetReceiver(source.tracking);source.receiver=receiver
                        result['camera_opened']=True
                    def preparing_guard():
                        guard()
                        if vision is not None:vision.check()
                    if receiver is not None and not args.overlap_warmup:receiver.wait_ready()
                    preparation_number=0
                    def prepare_action(action):
                        nonlocal preparation_number
                        tongue_cleanup=report.get('tongue_cleanup_required',False) or authorize and 'hardware_restore' in report
                        preparation_number+=1;report.clear()
                        if tongue_cleanup:report['tongue_cleanup_required']=True
                        home_args.preparation_action=action
                        try:
                            prepare_round(home_args,profile,ids,home['axes'],startup,recovery_clearance_plan(home,motors),robot.telemetry(),
                                preparing_guard,report,output,lambda *_:None)
                        finally:
                            folder=output/'preparations';folder.mkdir(exist_ok=True)
                            (folder/f'{preparation_number:04d}_{action}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
                    idle_started=None
                    def play_segment(duration=None,number=1):
                        nonlocal idle_started
                        if receiver is not None and args.overlap_warmup:
                            if vision is not None:vision.wait_ready(guard)
                            receiver.wait_ready();guard()
                        gaze=StandbyGaze(source.tracking,profile,ids,receiver,source) if source.tracking_enabled else None
                        guard();print(f'{behavior.upper()} START: tracking={source.tracking_enabled}, smile={source.response["enabled"]}, gain={mapper.smile_strength:g}',flush=True)
                        if idle_started is None:idle_started=time.monotonic()
                        source.time_offset=max(0.,time.monotonic()-idle_started)
                        filename='playback_log.json' if number==1 else f'playback_{number:04d}.json'
                        playback=play(profile,ids,neutral,60,None,output/filename,stop_file,max_seconds=duration,
                            frame_source=source,gaze_override=gaze,clock_factory=lambda:MonotonicClock(None if args.continuous else args.seconds))
                        result['completed']=playback['completed']
                        return playback
                    if behavior=='standby' and args.continuous and home_args.motion_session is not None:
                        from vivis.runtime.motion_session import maintain_standby
                        maintain_standby(home_args.motion_session,home_args.preparation_action,prepare_action,play_segment,guard)
                    else:
                        prepare_action(home_args.preparation_action);play_segment()
            finally:
                if receiver is not None:receiver.close()
                if authorize and ('hardware_restore' in report or report.get('tongue_cleanup_required')):unload_tongue(profile,report)
                error=publisher.finish(dict(active=False,program=behavior,state='stopped',updated_monotonic=time.monotonic()))
                if error:result['preview_error']=error
    except Exception as exc:
        result['error']=str(exc)
        if operator_cancelled(exc):return 130
        raise
    finally:
        for sig,h in handlers.items():signal.signal(sig,h)
        result.update(source.summary())
        result['speech_mouth_active_ticks']=source.mouth.active_ticks if source.mouth else 0
        result['a2f_used']=result['speech_mouth_active_ticks']>0
        (output/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        (output/'preparation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return 0


if __name__=='__main__':raise SystemExit(main())
