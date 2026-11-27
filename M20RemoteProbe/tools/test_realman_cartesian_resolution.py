"""No hardware: quantized boundaries and the restored minimum step scale."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ResolutionTests(unittest.TestCase):
    def test_device_steps_stay_bounded_and_collision_checked(self):
        result = subprocess.run([sys.executable, '-c', r'''
import math
import numpy as np
from realman_cartesian import CartesianPlanner
from realman_tracking import CartesianDirectionBlocked

class IK:
    lower=np.full(6,-3.); upper=np.full(6,3.); offsets=np.zeros(6)
    gain=1.
    def fk(self,q):
        t=np.eye(4); t[0,3]=q[0]/self.gain; return t
    def solutions(self,t,previous):
        q=np.array(previous); q[0]=t[0,3]*self.gain
        return [q]

for sign in (1.,-1.):
    ik=IK(); ik.lower=ik.lower.copy(); ik.upper=ik.upper.copy()
    boundary=math.radians(10.0006)
    if sign>0: ik.upper[0]=boundary
    else: ik.lower[0]=-boundary
    previous=np.zeros(6); previous[0]=sign*(boundary-.001)
    checked=[]
    p=CartesianPlanner(ik,np.eye(4),lambda q: checked.append(q) or True,clock=lambda:10.)
    step=p.step(previous,previous,[sign*.05,0,0,0,0,0],.02,11.)
    assert step.scale==1., step
    assert np.all(np.array(step.joints)>=ik.lower)
    assert np.all(np.array(step.joints)<=ik.upper)
    assert abs(abs(math.degrees(step.joints[0]))-10.)<1e-9
    assert checked

ik=IK(); ik.gain=100.
p=CartesianPlanner(ik,np.eye(4),lambda q:True,clock=lambda:10.)
try: p.step([0.]*6,[0.]*6,[.25,0,0,0,0,0],.02,11.)
except CartesianDirectionBlocked: pass
else: raise AssertionError('smaller-than-original fallback scale remains enabled')
ik.gain=1.
blocked=CartesianPlanner(ik,np.eye(4),lambda q:False,clock=lambda:10.)
try: blocked.step([0.]*6,[0.]*6,[.25,0,0,0,0,0],.02,11.)
except ValueError as e: assert 'collision' in str(e)
else: raise AssertionError('collision guard bypassed')
'''], cwd=str(Path(__file__).parent), env=dict(os.environ, M20_ARM_SPEED_PROFILE='device'),
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
