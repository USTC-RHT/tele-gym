"""Exercise each immutable startup profile in a fresh interpreter, no hardware."""
import os
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest


class SpeedProfileTests(unittest.TestCase):
    def run_profile(self, name, code):
        env = dict(os.environ, M20_ARM_SPEED_PROFILE=name)
        return subprocess.run([sys.executable, '-c', code], cwd=str(Path(__file__).parent),
                              env=env, capture_output=True, text=True, timeout=15)

    def test_device_mapping_planning_gate_and_wire_agree(self):
        if importlib.util.find_spec('numpy') is None or importlib.util.find_spec('scipy') is None:
            self.skipTest('planner dependencies required; run on mini PC with NumPy/SciPy')
        result = self.run_profile('device', r'''
import math
import numpy as np
from scipy.spatial.transform import Rotation
from realman_speed import SPEED
from realman_teleop import ArmTeleop
from realman_cartesian import CartesianPlanner, rotation_matrix
from realman_command_gate import ArmCommandGate
from realman_state import ArmFeedback, joint_frame
assert (SPEED.linear,SPEED.angular,SPEED.joint)==(.25,.6,1.)
a=ArmTeleop(); now=10.
def feed(axes):
 global now
 now+=.05
 a.receive(dict(valid=True,sample_age_ms=0,axes=axes,pressed=[]),now,now)
 return a.tick(now)
feed([0.]*4);a.start(now)
for _ in range(15): v=feed([1.]*4)
assert abs(np.linalg.norm(v[:3])-.25)<1e-8 and abs(v[5]-.6)<1e-8
assert feed([0.]*4)==(0.,)*6
assert a.phase=='ACTIVE'
assert a.tick(now+.4)==(0.,)*6 and a.phase=='STOPPING'
class IK:
 lower=np.full(6,-3.);upper=np.full(6,3.);offsets=np.zeros(6)
 def fk(self,q):
  out=np.eye(4);out[:3,3]=q[:3];out[:3,:3]=rotation_matrix(q[3:]);return out
 def solutions(self,t,previous):
  maker=getattr(Rotation,'from_matrix',None) or Rotation.from_dcm
  return [np.r_[t[:3,3],maker(t[:3,:3]).as_rotvec()]]
p=CartesianPlanner(IK(),np.eye(4),lambda q:True,[1.]*6,clock=lambda:10.)
step=p.step([0.]*6,[0.]*6,[.25,0,0,0,0,.6],.02,10.05)
assert step.scale==1. and max(abs(q) for q in step.joints)>.003
assert np.all(p.joint_speed==1.)
limited=CartesianPlanner(IK(),np.eye(4),lambda q:True,[.1]*6)
assert np.all(limited.joint_speed==.1)
g=ArmCommandGate(True);g.connected=True
g.receive_feedback(ArmFeedback(10.,(0.,)*6,(True,)*6,(0,)*6,(0,)))
assert g.submit((.25,0,0,0,0,.6),10.15,10.)
job=g.plan_job(10.);assert g.accept_plan(job,step.joints,10.001)
frames=[]
assert g.transmit(10.002,lambda b:frames.append(b) or len(b))=='motion'
assert len(frames)==1
for target in ((.021,)*6,(.03,)*6):
 try: joint_frame(target,(0.,)*6,(0.,)*6,.02)
 except ValueError: pass
 else: raise AssertionError('joint rate / lead limit removed')
joint_frame((.015,)*6,(0.,)*6,(0.,)*6,.02)
assert not g.submit((.251,0,0,0,0,0),10.16,10.01)
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_device_rejects_lower_or_malformed_controller_limits(self):
        result=self.run_profile('device', r'''
from copy import deepcopy
from realman_speed import validate_device_limits
r={'get_arm_max_line_speed':{'arm_line_speed':250},
   'get_arm_max_angular_speed':{'arm_angular_speed':600},
   'get_joint_max_speed':{'joint_speed':[30000]*6}}
validate_device_limits(r)
for cmd,key,value in [('get_arm_max_line_speed','arm_line_speed',249),
 ('get_arm_max_angular_speed','arm_angular_speed',599),
 ('get_joint_max_speed','joint_speed',[1000]*6),
 ('get_joint_max_speed','joint_speed',[True]*6)]:
 bad=deepcopy(r);bad[cmd][key]=value
 try: validate_device_limits(bad)
 except ValueError: pass
 else: raise AssertionError('invalid controller limits accepted')
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_slow_profile_still_preserves_original_wire_limit(self):
        result=self.run_profile('slow', r'''
from realman_teleop import ArmTeleop
from realman_state import joint_frame
assert ArmTeleop().linear_speed==.03
try: joint_frame((.015,)*6,(0.,)*6,(0.,)*6,.02)
except ValueError: pass
else: raise AssertionError('slow profile unexpectedly raised')
''')
        self.assertEqual(result.returncode,0,result.stderr)

    def test_unknown_profile_fails_closed(self):
        self.assertNotEqual(self.run_profile('unlimited','import realman_speed').returncode,0)
