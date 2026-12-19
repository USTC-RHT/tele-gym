"""RF v200: all-joint diagnostics and removal of proactive edge slowing.

Only analytic kinematics are used; opening a network socket is forbidden.
"""
import math
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation

from realman_cartesian import (CartesianPlanner, JointLimitRecoveryRequired,
    STEP_SCALES, MAX_IK_CANDIDATES_PER_SCALE, rotation_matrix)
from realman_tracking import CartesianDirectionBlocked, PlanningDeadlineExpired


class AnalyticIK:
    def __init__(self):
        self.lower, self.upper = np.full(6, math.radians(-20)), np.full(6, math.radians(20))
        self.offsets = np.zeros(6)
        self.calls = 0
        self.generated = 0

    def fk(self, q):
        pose = np.eye(4)
        pose[:3, 3] = q[:3]
        pose[:3, :3] = rotation_matrix(q[3:])
        return pose

    def solutions(self, desired, previous):
        self.calls += 1
        make = getattr(Rotation, 'from_matrix', None) or Rotation.from_dcm
        self.generated += 1
        yield np.r_[desired[:3, 3], make(desired[:3, :3]).as_rotvec()]


class LimitSlowdownRollbackTests(unittest.TestCase):
    def setUp(self):
        network = patch('socket.socket', side_effect=AssertionError('network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.ik, self.visited, self.now = AnalyticIK(), [], 10.
        self.planner = CartesianPlanner(self.ik, np.eye(4),
            lambda q: self.visited.append(q) or True, clock=lambda: self.now)

    def at_edge(self, axis, sign, clearance):
        q = np.zeros(6)
        q[axis] = sign*math.radians(20-clearance)
        return q

    def step(self, q, axis=0, direction=1.):
        twist = np.zeros(6)
        twist[axis] = direction*.04
        return self.planner.step(q, q, twist, .02, 11.)

    def test_all_six_joints_report_both_low_and_high_violations(self):
        for axis in range(6):
            for sign in (-1, 1):
                with self.subTest(joint=axis+1, sign=sign):
                    q = self.at_edge(axis, sign, -.2)
                    state = self.planner.strict_limit_status(q)
                    self.assertTrue(state['recovery_required'])
                    self.assertFalse(state['inside_strict_bounds'])
                    self.assertEqual([v['index'] for v in state['joints']], [axis])
                    violation = state['joints'][0]
                    self.assertAlmostEqual(violation['violation_deg'], .2)
                    self.assertEqual(violation['direction'], 'increase' if sign < 0 else 'decrease')
                    self.assertIn('J%d' % (axis+1), state['reason'])
                    self.assertIn('超限恢复', state['reason'])

    def test_multiple_violations_are_all_present_in_reason_and_fields(self):
        q = np.radians([-20.2, 20.3, -20.4, 20.5, -20.6, 20.7])
        state = self.planner.strict_limit_status(q)
        self.assertEqual([v['index'] for v in state['joints']], list(range(6)))
        for axis in range(6):
            self.assertIn('J%d ' % (axis+1), state['reason'])
        self.assertEqual(state['reason'].count('当前'), 6)
        with self.assertRaises(JointLimitRecoveryRequired) as raised:
            self.step(q)
        for axis in range(6):
            self.assertIn('J%d ' % (axis+1), str(raised.exception))
        self.assertEqual(self.ik.calls, 0)

    def test_large_feedback_violations_also_name_all_joints(self):
        q = np.radians([-21.2, 0, 0, 21.3, 0, -21.4])
        reason = self.planner.position_blocker(q)
        for name in ('J1', 'J4', 'J6'):
            self.assertIn(name, reason)
        self.assertNotIn('J2', reason)
        q = np.radians([-20.2, 0, 0, 20.3, 0, -20.4])
        self.assertIsNone(self.planner.position_blocker(q), 'Feedback tolerance remains one degree')

    def test_outward_legal_steps_keep_full_scale_near_every_joint_edge(self):
        for axis in range(6):
            for sign in (-1, 1):
                for clearance in (.1, .25, .5, 1.25):
                    with self.subTest(joint=axis+1, sign=sign, clearance=clearance):
                        q = self.at_edge(axis, sign, clearance)
                        start_calls = self.ik.calls
                        result = self.step(q, axis, sign)
                        self.assertEqual(result.scale, 1.)
                        self.assertEqual(self.ik.calls-start_calls, 1)
                        self.assertGreater(sign*(result.joints[axis]-q[axis]), 0)
                        self.assertAlmostEqual(sign*(result.joints[axis]-q[axis]), .04*.02, delta=math.radians(.00051))
                        self.assertTrue(np.all(result.joints >= self.ik.lower))
                        self.assertTrue(np.all(result.joints <= self.ik.upper))

    def test_inward_and_tangential_steps_remain_full_scale(self):
        for sign in (-1, 1):
            q = self.at_edge(0, sign, .1)
            self.assertEqual(self.step(q, 0, -sign).scale, 1.)
            tangent = self.step(q, 1, 1.)
            self.assertEqual(tangent.scale, 1.)
            self.assertAlmostEqual(tangent.joints[0], q[0])

    def test_hard_edges_block_outward_but_allow_inward_motion(self):
        for axis in range(6):
            for sign in (-1, 1):
                with self.subTest(joint=axis+1, sign=sign):
                    q = self.at_edge(axis, sign, 0.)
                    self.assertIsNone(self.planner.strict_position_blocker(q))
                    self.assertEqual(self.step(q, axis, -sign).scale, 1.)
                    with self.assertRaises(CartesianDirectionBlocked):
                        self.step(q, axis, sign)

    def test_original_fallback_scale_and_wire_quantization_keep_fractional_limit(self):
        self.ik.upper[0] = math.radians(20.0006)
        q = self.at_edge(0, 1, .01)
        result = self.step(q)
        self.assertIn(result.scale, STEP_SCALES)
        self.assertLess(result.scale, 1., 'Only an actually infeasible full target needs fallback')
        self.assertLessEqual(result.joints[0], self.ik.upper[0])
        self.assertGreater(result.joints[0], q[0])
        wire = np.degrees(result.joints)*1000
        np.testing.assert_allclose(wire, np.rint(wire), atol=1e-8)
        desired = self.ik.fk(q)
        desired[0, 3] += .04*.02*result.scale
        np.testing.assert_allclose(np.asarray(result.tcp)[:3, 3], desired[:3, 3], atol=.000025)
        self.assertEqual(self.visited[0], tuple(q))
        self.assertEqual(self.visited[-1], result.joints)

    def test_collision_and_accuracy_checks_remain_active_near_limit(self):
        q = self.at_edge(0, 1, .1)
        self.planner.collision_check = lambda state: False
        with self.assertRaisesRegex(ValueError, 'collision'):
            self.step(q)
        self.planner.collision_check = lambda state: True
        original = self.ik.solutions
        def inaccurate(desired, previous):
            for solution in original(desired, previous):
                solution[1] += .0001
                yield solution
        self.ik.solutions = inaccurate
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(q)

    def test_search_retains_candidate_bound_and_deadline(self):
        def never_valid(desired, previous):
            while True:
                self.ik.generated += 1
                yield np.full(6, 100.)
        self.ik.solutions = never_valid
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(self.at_edge(0, 1, .1))
        self.assertLessEqual(self.ik.generated, len(STEP_SCALES)*MAX_IK_CANDIDATES_PER_SCALE)
        def expired(desired, previous):
            self.now = 11.
            yield previous
        self.ik.solutions = expired
        with self.assertRaises(PlanningDeadlineExpired):
            self.step(self.at_edge(0, 1, .1))


if __name__ == '__main__':
    unittest.main(verbosity=2)
