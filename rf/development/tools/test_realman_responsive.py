"""Targeted responsive-profile checks; fake feedback and writes, no hardware."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


GATE_SETUP = r'''
import json, math
from realman_command_gate import ArmCommandGate, STOP_FRAME
from realman_state import ArmFeedback, joint_frame
from realman_tracking import TARGET_LEAD, TRACKING_DIVERGENCE, TrackingLeadLimited
from realman_teleop import ZERO
def q(value): return (value, 0., 0., 0., 0., 0.)
g=ArmCommandGate(calibration_verified=True); g.connected=True
sent=[]
def send(frame): sent.append(frame); return len(frame)
def feedback(at, value=0.):
 g.receive_feedback(ArmFeedback(at,q(value),(True,)*6,(0,)*6,(0,)))
def job(at):
 feedback(at)
 assert g.submit((.25,0.,0.,0.,0.,0.),at+.15,at)
 result=g.plan_job(at); assert result is not None
 return result
def fill(targets=(.015,.030,.045,.060,.075,.090,.105,.119)):
 for index,target in enumerate(targets):
  at=10.+index*.025
  current=job(at)
  assert g.accept_plan(current,q(target),at+.001)
  assert g.transmit(at+.002,send)=='motion'
 return at
'''


class ResponsiveProfileTests(unittest.TestCase):
    def run_profile(self, name, code):
        result = subprocess.run(
            [sys.executable, '-c', code], cwd=str(Path(__file__).parent),
            env=dict(os.environ, M20_ARM_SPEED_PROFILE=name),
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_device_accepts_bounded_lead_without_relaxing_single_step_rate(self):
        self.run_profile('device', GATE_SETUP+r'''
assert TARGET_LEAD==.12 and TRACKING_DIVERGENCE==.16
at=fill()
assert len(sent)==8
assert .118<math.radians(json.loads(sent[-1])['joint'][0]/1000)<.12
outside=job(at+.025)
assert not g.accept_plan(outside,q(.121),at+.026)
assert g.fault is None and g.tracking_since is not None
assert g.transmit(at+.027,send) is None and len(sent)==8
try: joint_frame(q(.021),q(0.),q(0.),.02)
except ValueError: pass
else: raise AssertionError('1 rad/s joint-rate limit was relaxed')
''')

    def test_device_rechecks_latest_feedback_before_final_write(self):
        self.run_profile('device', GATE_SETUP+r'''
for drift,should_fault in ((-.010,False),(-.070,True)):
 g=ArmCommandGate(calibration_verified=True);g.connected=True;sent.clear()
 at=fill((.015,.030,.045,.060,.075,.090,.105))
 pending=job(at+.005)
 assert g.accept_plan(pending,q(.119),at+.006)
 feedback(at+.025,drift)
 assert g.transmit(at+.026,send) is None
 assert len(sent)==7 and g.pending is None
 assert bool(g.fault)==should_fault
 if should_fault:
  assert g.transmit(at+.027,send)=='stop' and sent[-1]==STOP_FRAME
 else:
  assert g.tracking_since is not None
''')

    def test_device_filled_window_stop_and_lease_drop_motion_and_need_ack(self):
        self.run_profile('device', GATE_SETUP+r'''
for expire in (False,True):
 g=ArmCommandGate(calibration_verified=True);g.connected=True;sent.clear()
 at=fill()
 pending=job(at+.005)
 assert g.accept_plan(pending,q(.1195),at+.006)
 if expire:
  # Keep I/O and feedback healthy without extending the last input lease.
  for t in (at+.050,at+.100):
   feedback(t);g.poll(t)
  stop_at=at+.156
  feedback(stop_at)
 else:
  stop_at=at+.007
  assert g.submit(ZERO,stop_at+.14,stop_at)
 assert g.transmit(stop_at,send)=='stop'
 assert len(sent)==9 and sent[-1]==STOP_FRAME
 assert g.pending is None and g.fault is None
 assert not g.accept_plan(pending,q(.1195),stop_at+.001)
 assert g.receive_stop_reply({'command':'set_arm_stop','arm_stop':True},stop_at+.002)
 assert not g.stop_complete(stop_at+.003)
 feedback(stop_at+.004)
 assert g.stop_complete(stop_at+.004)
 assert g.plan_job(stop_at+.004) is None
''')

    def test_device_stall_stops_then_recovers_only_after_ack_feedback_and_neutral(self):
        self.run_profile('device', GATE_SETUP+r'''
at=fill()
blocked=job(at+.025)
assert not g.accept_plan(blocked,q(.121),at+.026)
for index in range(1,24):
 t=at+.025+index*.05
 feedback(t)
 if g.motion_blocked: break
 assert g.submit((.25,0.,0.,0.,0.,0.),t+.14,t)
 g.poll(t)
 if g.motion_blocked: break
 pending=g.plan_job(t)
 if pending is not None: g.defer_tracking(pending,t+.001)
assert g.fault is None and '跟随暂停' in g.motion_blocked
assert g.tracking_stall_count==1
assert g.last_tracking_stall['lead_rad']>.118
assert g.last_tracking_stall['no_progress_s']>1.
assert g.command_count==8 and g.pending is None and not any(g.twist)
assert g.transmit(t,send)=='stop' and sent[-1]==STOP_FRAME
# A held stick and a pre-ACK neutral cannot resume or erase the pause.
assert not g.submit((.25,0.,0.,0.,0.,0.),t+.14,t+.001)
assert g.submit(ZERO,t+.14,t+.002) and g.motion_blocked
assert not g.accept_plan(blocked,q(.121),t+.003)
assert g.receive_stop_reply({'command':'set_arm_stop','arm_stop':True},t+.004)
assert g.submit(ZERO,t+.14,t+.0045) and g.motion_blocked
feedback(t+.005)
assert not g.submit((.25,0.,0.,0.,0.,0.),t+.14,t+.006)
assert g.submit(ZERO,t+.14,t+.007) and g.motion_blocked is None
assert g.submit((-.25,0.,0.,0.,0.,0.),t+.14,t+.008)
fresh=g.plan_job(t+.009)
assert fresh.previous==q(0.) and fresh.dt==.02
assert g.accept_plan(fresh,q(-.01),t+.010)
assert g.transmit(t+.011,send)=='motion'
assert g.command_count==9 and g.fault is None
''')

    def test_device_linear_half_stick_quarter_second_ramp_and_release(self):
        self.run_profile('device', r'''
import math
from realman_teleop import ArmTeleop,ZERO
a=ArmTeleop();now=10.
def feed(axes):
 global now
 now+=.05
 assert a.receive(dict(valid=True,sample_age_ms=0,axes=axes,pressed=[]),now,now)
 return a.tick(now)
feed([0.]*4);a.start(now)
assert feed([0.,.12,0.,0.])==ZERO
for _ in range(5):half=feed([0.,.5,0.,0.])
assert abs(half[0]-.25*(.5-.12)/.88)<1e-10
assert feed([0.]*4)==ZERO and a.phase=='ACTIVE'
for index in range(5):
 v=feed([0.,1.,0.,0.])
 assert abs(v[0]-.25*(index+1)/5)<1e-10
assert feed([0.,-1.,0.,0.])==ZERO
feed([0.]*4)
for _ in range(5):v=feed([1.]*4)
assert math.sqrt(sum(x*x for x in v[:3]))<=.25+1e-10
assert abs(v[5])<=.6+1e-10
assert feed([0.]*4)==ZERO
''')

    def test_slow_retains_original_window_squared_mapping_and_half_second_ramp(self):
        self.run_profile('slow', r'''
from realman_tracking import TARGET_LEAD,TRACKING_DIVERGENCE
from realman_teleop import ArmTeleop,ZERO
assert TARGET_LEAD==.025 and TRACKING_DIVERGENCE==.05
a=ArmTeleop();now=10.
def feed(axes):
 global now
 now+=.05
 assert a.receive(dict(valid=True,sample_age_ms=0,axes=axes,pressed=[]),now,now)
 return a.tick(now)
feed([0.]*4);a.start(now)
for _ in range(10):v=feed([0.,.5,0.,0.])
assert abs(v[0]-.03*((.5-.12)/.88)**2)<1e-10
assert feed([0.]*4)==ZERO
for index in range(10):
 v=feed([0.,1.,0.,0.])
 assert abs(v[0]-.03*(index+1)/10)<1e-10
''')

    def test_delayed_device_plan_uses_elapsed_time_with_bounded_rate(self):
        self.run_profile('device', GATE_SETUP+r'''
first=job(10.)
assert first.dt==.02
assert g.accept_plan(first,q(.015),10.001)
assert g.transmit(10.002,send)=='motion'
ahead=job(10.003)
assert ahead.dt==.02
delayed=job(10.037)
assert abs(delayed.dt-.035)<1e-10
assert not g.accept_plan(ahead,q(.025),10.038)
assert g.accept_plan(delayed,q(.045),10.038)
assert g.transmit(10.039,send)=='motion'
assert g.fault is None
# A 100 ms gap never accumulates 100 ms worth of motion.
capped=job(10.139)
assert capped.dt==.05
''')

    def test_device_restart_does_not_catch_up_previous_stop_time(self):
        self.run_profile('device', GATE_SETUP+r'''
at=fill((.015,))
assert g.submit(ZERO,10.15,10.01)
assert g.transmit(10.011,send)=='stop'
assert g.receive_stop_reply({'command':'set_arm_stop','arm_stop':True},10.012)
feedback(10.02)
assert g.stop_complete(10.02)
restart=job(10.11)
assert restart.dt==.02
''')


if __name__ == '__main__':
    unittest.main()
