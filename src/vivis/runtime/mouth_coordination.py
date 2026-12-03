"""Opt-in prerecorded mouth coordination; never opens a device or changes media.

Full-pose clearance comes from the selected head's calibration. No unmeasured
partial-stroke envelope is inferred. Encoder samples, not loop ticks or goal
packets, grant clearance and confirm withdrawal. Initial commissioning of the
10-count clearance tolerance remains an onsite task; neutral arrival follows
the existing per-axis homing tolerance and device corridor. Defaults off.
"""
from collections import deque
import math

import numpy as np

from vivis.motion.mapping import read_json


def configure(robot,profile,choice=None):
    if choice not in (None,'on','off'):raise ValueError('Invalid mouth coordination switch')
    path=robot.definition.get('mouth_coordination')
    raw=read_json(robot.resolve('mouth_coordination')) if path and choice!='off' else None
    if raw is not None and type(raw.get('enabled')) is not bool:
        raise ValueError('Mouth coordination default must be boolean')
    enabled=choice=='on' or choice is None and raw is not None and raw['enabled']
    if not enabled:
        profile['mouth_coordination']={'enabled':False}
        return
    if raw is None:raise ValueError('This robot has no reviewed mouth coordination configuration')
    if raw.get('schema_version')!='vivis-mouth-coordination-1.0' or raw.get('jaw_open_direction')!='decreasing':
        raise ValueError('Unsupported mouth coordination schema/direction')
    shapes={s['shape']:{p['id']:p['position'] for p in s['positions']}
            for s in read_json(robot.calibration)['blendShapes']}
    rules=[];jaw=raw['jaw_id']
    for rule in raw['rules']:
        names=rule['clearance_shapes'];sid=rule['id']
        if not names or any(name not in shapes or jaw not in shapes[name] or sid not in shapes[name] for name in names):
            raise ValueError('Coordination requires calibrated jaw and dependent compound endpoints')
        rules.append(dict(id=sid,opening_position=min(shapes[name][jaw] for name in names),clearance_shapes=names))
    profile['mouth_coordination']={**raw,'enabled':True,'rules':rules,
        'calibration_sha256':robot.calibration_sha256,'scope':'prerecorded face playback experiment'}


class MouthCoordination:
    """Single owner of jaw/forward/lateral/tongue target constraints."""
    def __init__(self,profile,ids,trajectory,fps):
        self.c=profile['mouth_coordination'];self.ids=list(ids);self.trajectory=np.asarray(trajectory,float)
        if self.c.get('calibration_sha256')!=profile.get('calibration_sha256'):
            raise ValueError('Mouth coordination calibration provenance mismatch')
        self.jaw=self.c.get('jaw_id');self.rules=self.c.get('rules',[])
        self.motors={m['id']:m for m in profile['motors']}
        self.owned=[self.jaw]+[r['id'] for r in self.rules]
        if type(fps) not in (int,float) or not math.isfinite(fps) or not 1<=fps<=120:
            raise ValueError('Invalid coordination frame rate')
        if (not self.rules or len(set(self.owned))!=len(self.owned) or
                any(type(s) is not int or s not in ids or s not in profile.get('diagnostic_command_ids',ids)
                    or s not in self.motors for s in self.owned) or
                not set(self.owned)<=set(profile.get('mouth_motion_ids',[])) or
                set(self.owned)&set(profile.get('gaze_owner_ids',[]))):
            raise ValueError('Invalid mouth coordination actuator ownership')
        for key,low,high in [('lookahead_s',0,1),('release_hold_s',0,1),('feedback_max_age_s',.02,.5),
                             ('phase_timeout_s',.1,10),('finish_timeout_s',.1,10)]:
            value=self.c.get(key)
            if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
                raise ValueError('Invalid mouth coordination '+key)
        self.tol=self.c.get('position_tolerance_counts');self.confirm=self.c.get('confirmation_samples')
        if type(self.tol) is not int or not 1<=self.tol<=20 or type(self.confirm) is not int or not 2<=self.confirm<=4:
            raise ValueError('Invalid mouth coordination feedback tolerance/confirmation')
        self.columns={sid:self.ids.index(sid) for sid in self.owned}
        self.neutral={sid:self.motors[sid]['neutral'] for sid in self.owned}
        # Returning to neutral has the same per-axis arrival contract as
        # homing. Clearance while extended remains governed by self.tol.
        self.neutral_tolerances={sid:self.motors[sid].get('initial_settle_tolerance_counts',20)
                                 for sid in self.owned}
        if any(type(value) is not int or not 1<=value<=40 for value in self.neutral_tolerances.values()):
            raise ValueError('Invalid mouth coordination neutral arrival tolerance')
        for rule in self.rules:
            position=rule['opening_position'];m=self.motors[self.jaw]
            if type(position) is not int or not m['safe_min']<=position<self.neutral[self.jaw]-self.tol:
                raise ValueError('Invalid calibrated jaw clearance')
        if self.trajectory.ndim!=2 or self.trajectory.shape[1]!=len(ids) or not len(self.trajectory) or not np.isfinite(self.trajectory).all():
            raise ValueError('Invalid coordination trajectory')
        if any(abs(self.trajectory[0,self.columns[r['id']]]-self.neutral[r['id']])>self.tol for r in self.rules):
            raise ValueError('Coordinated song must start with dependent axes retracted')
        immediate=np.full(len(self.trajectory),np.inf)
        for rule in self.rules:
            active=np.abs(self.trajectory[:,self.columns[rule['id']]]-self.neutral[rule['id']])>self.tol
            immediate[active]=np.minimum(immediate[active],rule['opening_position'])
        # Forward minimum in O(frames), not repeated look-ahead scans at60Hz.
        ahead=int(math.ceil(self.c['lookahead_s']*fps));window=deque();self.required=np.empty(len(immediate))
        for i in range(len(immediate)-1,-1,-1):
            while window and window[0]>i+ahead:window.popleft()
            while window and immediate[window[-1]]>=immediate[i]:window.pop()
            window.append(i);self.required[i]=immediate[window[0]]
        # Do not close/reopen the jaw for a one-frame gap between syllables.
        # This phrasing hold supplements, never replaces, encoder withdrawal.
        hold=int(math.ceil(self.c['release_hold_s']*fps));forward=self.required.copy();window.clear()
        for i in range(len(forward)):
            while window and window[0]<i-hold:window.popleft()
            while window and forward[window[-1]]>=forward[i]:window.pop()
            window.append(i);self.required[i]=forward[window[0]]
        self.samples={};self.commands=self.neutral.copy()
        self.settled={sid:0 for sid in self.owned};self.open_counts={r['id']:0 for r in self.rules}
        self.neutral_counts={r['id']:0 for r in self.rules};self.outstanding={r['id']:False for r in self.rules}
        self.wait_since={};self.last_phase=None;self.transitions=deque(maxlen=200)
        self.stats=dict(enabled=True,ticks=0,blocked_ticks=0,return_hold_ticks=0,
                        clearance_shapes={str(r['id']):r['clearance_shapes'] for r in self.rules})
        self.diagnostic={}

    def at_neutral(self,sid,position):
        motor=self.motors[sid]
        low=max(motor.get('device_min',motor['safe_min']),motor.get('feedback_min',motor['safe_min']))
        high=min(motor.get('device_max',motor['safe_max']),motor.get('feedback_max',motor['safe_max']))
        return low<=position<=high and abs(position-self.neutral[sid])<=self.neutral_tolerances[sid]

    def observe(self,sid,position,stamp):
        if sid not in self.owned:return
        if not math.isfinite(position) or not math.isfinite(stamp):raise ValueError('Invalid coordination feedback')
        previous=self.samples.get(sid)
        if previous is not None and stamp<=previous[1]:return
        self.samples[sid]=(position,stamp)
        arrived=(self.at_neutral(sid,position) if abs(self.commands[sid]-self.neutral[sid])<.5
                 else abs(position-self.commands[sid])<=self.tol)
        self.settled[sid]=min(self.confirm,self.settled[sid]+1) if arrived else 0
        if sid==self.jaw:
            for rule in self.rules:
                d=rule['id']
                self.open_counts[d]=min(self.confirm,self.open_counts[d]+1) if position<=rule['opening_position']+self.tol else 0
        else:
            neutral=(self.at_neutral(sid,position) and abs(self.commands[sid]-self.neutral[sid])<.5)
            self.neutral_counts[sid]=min(self.confirm,self.neutral_counts[sid]+1) if neutral else 0
            if self.neutral_counts[sid]>=self.confirm:self.outstanding[sid]=False

    def validate_start(self):
        invalid=[]
        for rule in self.rules:
            sid=rule['id'];sample=self.samples.get(sid)
            if sample is None or not self.at_neutral(sid,sample[0]):
                invalid.append(f'ID{sid}: position={None if sample is None else sample[0]}, '
                               f'neutral={self.neutral[sid]}, arrival_tolerance={self.neutral_tolerances[sid]}')
        if invalid:
            raise RuntimeError('Mouth coordination requires dependent axes retracted after startup recovery; '+'; '.join(invalid))

    def fresh(self,now):
        ages={sid:None if sid not in self.samples else now-self.samples[sid][1] for sid in self.owned}
        stale=[sid for sid,age in ages.items() if age is None or not 0<=age<=self.c['feedback_max_age_s']]
        if stale:
            self.stats['feedback_expiry']=dict(checked_monotonic=now,maximum_age_s=self.c['feedback_max_age_s'],
                                              ages_s={str(sid):age for sid,age in ages.items()})
            raise RuntimeError('Mouth coordination: missing/stale encoder feedback for '+str(stale))

    def apply(self,target,index,now,finishing=False):
        self.fresh(now);out=np.array(target,float,copy=True)
        required=np.inf if finishing else self.required[index]
        blocked=[];returning=[];active=[]
        for rule in self.rules:
            sid=rule['id'];j=self.columns[sid];neutral=self.neutral[sid]
            want=not finishing and abs(target[j]-neutral)>self.tol
            pending=self.outstanding[sid]
            if pending and not self.at_neutral(sid,self.samples[sid][0]) and self.samples[self.jaw][0]>rule['opening_position']+self.tol:
                raise RuntimeError('Mouth coordination: jaw clearance lost while dependent axis is extended: '+str(sid))
            if want or pending:required=min(required,rule['opening_position'])
            if want and self.open_counts[sid]>=self.confirm:
                active.append(sid)
            elif want:
                out[j]=neutral;blocked.append(sid)
            else:
                out[j]=neutral
                if pending:returning.append(sid)
            waiting='opening' if sid in blocked else 'retracting' if sid in returning else None
            key=(sid,waiting)
            for old in [k for k in self.wait_since if k[0]==sid and k!=key]:self.wait_since.pop(old)
            if waiting:
                self.wait_since.setdefault(key,now)
                if now-self.wait_since[key]>self.c['phase_timeout_s']:
                    raise RuntimeError('Mouth coordination '+waiting+' timeout: '+str(sid))
        out[self.columns[self.jaw]]=min(self.neutral[self.jaw] if finishing else out[self.columns[self.jaw]],required)
        # Include preparation for short upcoming syllables: repeated short
        # requests must not hide a jaw that never reaches its opening target.
        jaw_wait=(self.jaw,'opening')
        if math.isfinite(required) and self.samples[self.jaw][0]>required+self.tol:
            self.wait_since.setdefault(jaw_wait,now)
            if now-self.wait_since[jaw_wait]>self.c['phase_timeout_s']:
                raise RuntimeError('Mouth coordination opening timeout: jaw '+str(self.jaw))
        else:self.wait_since.pop(jaw_wait,None)
        phase=('opening' if blocked else 'active' if active else 'retracting' if returning else
               'preparing' if math.isfinite(required) else 'finishing' if finishing else 'normal')
        self.diagnostic=dict(phase=phase,required_jaw=None if not math.isfinite(required) else required,
                             blocked_ids=blocked,return_hold_ids=returning,
                             jaw_feedback=self.samples[self.jaw][0])
        if phase!=self.last_phase:
            self.transitions.append(dict(monotonic=now,frame=index,**self.diagnostic));self.last_phase=phase
        self.stats['ticks']+=1;self.stats['blocked_ticks']+=bool(blocked);self.stats['return_hold_ticks']+=bool(returning)
        return out

    def sent(self,goals):
        for sid in self.owned:
            value=goals[sid]
            if value!=self.commands[sid]:self.settled[sid]=0
            if sid!=self.jaw:
                if abs(value-self.neutral[sid])>self.tol:
                    self.outstanding[sid]=True;self.neutral_counts[sid]=0
                elif abs(self.commands[sid]-self.neutral[sid])>self.tol:self.neutral_counts[sid]=0
            self.commands[sid]=value

    def finished(self,now):
        self.fresh(now)
        return all(abs(self.commands[sid]-self.neutral[sid])<.5 and
                   self.settled[sid]>=self.confirm for sid in self.owned) and not any(self.outstanding.values())

    def report(self):
        return dict(self.stats,transitions=list(self.transitions),last_state=self.diagnostic,
                    actual_motion_validated=False,feedback_tolerance_counts=self.tol,
                    feedback_max_age_s=self.c['feedback_max_age_s'],
                    jaw_clearance_tolerance_counts=self.tol,
                    neutral_arrival_tolerance_counts={str(sid):value for sid,value in self.neutral_tolerances.items()})
