"""Read short feedback fields only in the slack between motor commands.

One thread owns the half-duplex bus. A partial sample never updates freshness;
an invalid field discards that sample. The caller validates each complete sample.
"""
import time
import math

from vivis.hardware.feetech.protocol import CorruptResponse, ReadTimeout


class BudgetedFeedback:
    fields=((56,2),(60,2),(62,2),(65,1))

    def __init__(self,bus,ids,timeout_ms=3,priority_ids=(23,32),priority_period_s=.08,max_feedback_age_s=1.,max_requests_per_step=8,
                 confirmation_period_s=.02,axis_feedback_max_age_s=None):
        if not ids or len(set(ids))!=len(ids) or not set(priority_ids)<=set(ids):
            raise ValueError('Invalid feedback axes')
        if not 2<=timeout_ms<=5 or not .05<=priority_period_s<=.2:
            raise ValueError('Invalid feedback timing')
        if type(max_feedback_age_s) not in (int,float) or not 0<max_feedback_age_s<=1:
            raise ValueError('Invalid feedback age deadline')
        if type(max_requests_per_step) is not int or not 1<=max_requests_per_step<=16:
            raise ValueError('Invalid feedback request budget')
        if type(confirmation_period_s) not in (int,float) or not .01<=confirmation_period_s<=.1:
            raise ValueError('Invalid sensor confirmation period')
        individual={} if axis_feedback_max_age_s is None else axis_feedback_max_age_s
        if (not isinstance(individual,dict) or not set(individual)<=set(ids)
                or any(type(sid) is not int or type(age) not in (int,float)
                       or not 0<age<=max_feedback_age_s for sid,age in individual.items())):
            raise ValueError('Invalid per-axis feedback age deadline')
        self.axis_feedback_max_age_s=dict(individual)
        self.confirmation_period=confirmation_period_s
        self.max_requests_per_step=max_requests_per_step
        self.bus=bus;self.ids=list(ids);self.timeout_s=timeout_ms/1000
        self.priority_ids=priority_ids;self.period=priority_period_s
        self.sid=None;self.parts=[];self.started=None;self.packet_bits=0
        self.last_attempt={}
        self.last_failure={}
        self.failure_backoff_s=min(.05,.1*max_feedback_age_s)
        # Reserve the final quarter of the existing freshness window for
        # recovery. This changes service order, never the watchdog deadline.
        self.urgent_age_s=.75*max_feedback_age_s
        self.max_feedback_age_s=max_feedback_age_s

    def age_limit(self,sid):
        return self.axis_feedback_max_age_s.get(sid,self.max_feedback_age_s)

    def urgent_age(self,sid):
        return .75*self.age_limit(sid)

    def command_hold_ids(self,clocks,now,control_period_s):
        # Allow a complete four-field sample, the existing failure backoff and
        # two control ticks before the UNCHANGED valid-feedback deadline.
        def reserve(sid):
            return min(.5*self.age_limit(sid),
                len(self.fields)*self.timeout_s+self.failure_backoff_s+2*control_period_s+.00025)
        held={sid for sid in self.ids if now-clocks[sid]>=self.age_limit(sid)-reserve(sid)}
        # A cluster of old samples needs a cluster of read slots. Reserving
        # time for just ONE four-field sample leaves the tail of a33-axis sweep
        # past its deadline even though each servo is answering correctly.
        # Budget whole read-only ticks using the existing UART timeout and
        # per-tick cap; do not extend any valid-feedback deadline.
        capacity=min(self.max_requests_per_step,max(1,int(
            (control_period_s-.001-.00025)/self.timeout_s)))
        ordered=sorted(self.ids,key=lambda sid:clocks[sid]+self.age_limit(sid))
        prefix=[];requests=0
        for sid in ordered:
            prefix.append(sid)
            requests+=len(self.fields)-(len(self.parts) if sid==self.sid else 0)
            carry=(len(self.fields)-len(self.parts) if self.sid is not None and self.sid not in prefix else 0)
            ticks=math.ceil((requests+carry)/capacity)
            batch_reserve=ticks*control_period_s+self.failure_backoff_s+2*control_period_s+.00025
            if now+batch_reserve>=clocks[sid]+self.age_limit(sid):held.update(prefix)
        return [sid for sid in self.ids if sid in held]

    def step(self,deadline,clocks,on_sample,on_error,should_stop=lambda:False,confirmation_ids=(),critical_ids=()):
        if not set(confirmation_ids)<=set(self.ids):raise ValueError('Unknown sensor confirmation axis')
        if not set(critical_ids)<=set(self.ids):raise ValueError('Unknown critical feedback axis')
        reads=completed=0;selected=[];urgent_selected=[];failed=set()
        # A bounded batch can complete several samples. A timeout consumes its
        # reservation; there is no sleep or immediate retry after that timeout.
        while reads<self.max_requests_per_step and time.monotonic()+self.timeout_s+.00025<=deadline:
            if should_stop():raise RuntimeError('Operator stop during scheduled feedback')
            now=time.monotonic()
            if self.sid is None:
                # Valid feedback and attempted service are separate clocks.
                # A failed priority axis must not monopolize every next tick.
                def serviced(sid):return max(clocks[sid],self.last_attempt.get(sid,clocks[sid]))
                available=[sid for sid in self.ids if sid not in failed]
                if not available:break
                critical=[sid for sid in available if sid in critical_ids]
                urgent=[sid for sid in available if now-clocks[sid]>=self.urgent_age(sid)]
                if critical:
                    # Position broadcasts are held by the caller. Do not let a
                    # 50ms retry cooldown consume the last fresh-feedback slot.
                    # The failed set still forbids retrying this axis in this step.
                    self.sid=min(critical,key=lambda sid:clocks[sid]+self.age_limit(sid));urgent_selected.append(self.sid)
                elif urgent:
                    # Deadlines depend on VALID samples, not attempted reads.
                    # An isolated bad packet must not move the oldest deadline
                    # behind a whole rotation. Briefly defer repeated failures
                    # when other urgent axes can use the slot; never refresh a
                    # valid clock or relax the caller's watchdog.
                    ready=[sid for sid in urgent if now-self.last_failure.get(sid,float('-inf'))>=self.failure_backoff_s]
                    self.sid=min(ready or urgent,key=lambda sid:(clocks[sid],serviced(sid)))
                    urgent_selected.append(self.sid)
                else:
                    confirming=[sid for sid in available if sid in confirmation_ids and now-serviced(sid)>=self.confirmation_period]
                    due=[sid for sid in self.priority_ids if sid in available and now-serviced(sid)>=self.period]
                    self.sid=min(confirming or due or available,key=serviced)
                selected.append(self.sid)
                self.started=now
            sid=self.sid;address,count=self.fields[len(self.parts)]
            reads+=1
            try:data=self.bus.read(sid,address,count)
            except (CorruptResponse,ReadTimeout) as exc:
                self.last_attempt[sid]=time.monotonic()
                self.last_failure[sid]=self.last_attempt[sid]
                self.sid=None;self.parts=[];self.started=None;self.packet_bits=0
                on_error(sid,exc)
                # Never retry this axis within this tick. Other axes may use
                # the remaining bounded slot, rather than lose a whole30Hz tick.
                failed.add(sid)
                continue
            response=getattr(self.bus,'last_sdk_response',None)
            if (isinstance(response,dict) and response.get('id')==sid and response.get('address')==address
                    and response.get('requested_bytes')==count and response.get('communication_result')==0):
                self.packet_bits|=response.get('servo_status',0)
            self.parts.append(data)
            if len(self.parts)==len(self.fields):
                position,load,sensors,status=self.parts
                state=dict(position=int.from_bytes(position,'little'),load_raw=int.from_bytes(load,'little'),
                           voltage_raw=sensors[0],temperature_c=sensors[1],status_register=status[0])
                if self.packet_bits:state['packet_status_bits']=self.packet_bits
                started=self.started
                self.last_attempt[sid]=time.monotonic()
                self.last_failure.pop(sid,None)
                self.sid=None;self.parts=[];self.started=None;self.packet_bits=0
                on_sample(sid,state,started)
                completed+=1
        return dict(reads=reads,completed=completed,partial_id=self.sid,
                    selected_ids=selected,urgent_ids=urgent_selected,failed_ids=sorted(failed))
