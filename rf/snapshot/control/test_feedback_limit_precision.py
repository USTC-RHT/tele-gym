"""RF feedback-unit regression tests; analytic kinematics, no device I/O."""
import math
import unittest
from unittest.mock import patch

import numpy as np

from realman_cartesian import CartesianPlanner, JointLimitRecoveryRequired
from realman_joint_limits import (FEEDBACK_QUANTIZATION_RAD, feedback_inside,
                                  inward_mdeg, COMMAND_LIMIT_MARGIN_RAD, command_bounds)
from realman_tracking import CartesianDirectionBlocked


class SingleAxisIK:
    """A chosen joint maps to X, so boundary handling is independent of real IK."""
    def __init__(self, axis=3):
        self.axis = axis
        self.lower = np.array([-3.106]*5+[-6.28])
        self.upper = np.array([3.106, 3.106, 2.5307, 3.106, 3.106, 6.28])
        self.offsets = np.zeros(6)
        self.seeds = []

    def fk(self, q):
        pose = np.eye(4)
        pose[0, 3] = q[self.axis]
        return pose

    def solutions(self, desired, previous):
        self.seeds.append(tuple(previous))
        target = np.array(previous, float)
        target[self.axis] = desired[0, 3]
        yield target


class FeedbackPrecisionTests(unittest.TestCase):
    def setUp(self):
        no_socket = patch('socket.socket', side_effect=AssertionError('network forbidden'))
        no_socket.start()
        self.addCleanup(no_socket.stop)
        self.ik = SingleAxisIK()
        self.visited = []
        self.planner = CartesianPlanner(self.ik, np.eye(4),
            lambda q: self.visited.append(q) or True, clock=lambda: 10.)

    def sample(self, axis=3, degree=177.961):
        q = np.zeros(6)
        q[axis] = math.radians(degree)
        return q

    def step(self, measured, previous=None, direction=-1.):
        seed = self.planner.feedback_seed(measured) if previous is None else previous
        return self.planner.step(measured, seed, (direction*.04, 0., 0., 0., 0., 0.), .02, 11.)

    def test_actual_j4_incident_is_precision_overlap_not_a_recovery_request(self):
        raw = self.sample()
        exact = self.planner.strict_limit_status(raw)
        feedback = self.planner.feedback_limit_status(raw)
        self.assertTrue(exact['recovery_required'])
        self.assertFalse(exact['inside_strict_bounds'])
        self.assertFalse(feedback['inside_strict_bounds'], 'The raw discrepancy must remain visible')
        self.assertTrue(feedback['feedback_within_resolution'])
        self.assertFalse(feedback['recovery_required'])
        self.assertEqual(feedback['joints'], [])
        self.assertEqual([v['joint'] for v in feedback['quantization_only_joints']], ['J4'])
        self.assertAlmostEqual(feedback['quantization_only_joints'][0]['position_deg'], 177.961)
        self.assertAlmostEqual(feedback['quantization_only_joints'][0]['violation_deg'], .0003088323663)
        self.assertAlmostEqual(feedback['feedback_tolerance_deg'], .0005)
        self.assertIsNone(self.planner.feedback_position_blocker(raw))
        self.assertIn('J4', self.planner.strict_position_blocker(raw))

    def test_next_reported_millidegree_still_blocks_and_is_not_hidden_by_seed(self):
        raw = self.sample(degree=177.962)
        before = raw.copy()
        state = self.planner.feedback_limit_status(raw)
        self.assertTrue(state['recovery_required'])
        self.assertFalse(state['feedback_within_resolution'])
        self.assertIn('0.001309', state['reason'])
        with self.assertRaises(JointLimitRecoveryRequired):
            self.planner.feedback_seed(raw)
        with self.assertRaises(JointLimitRecoveryRequired):
            self.step(raw, previous=self.sample(degree=177.960))
        np.testing.assert_array_equal(raw, before)
        self.assertEqual(self.ik.seeds, [])
        self.assertEqual(self.visited, [])

    def test_all_six_axes_and_both_edges_have_the_same_half_unit_rule(self):
        for axis in range(6):
            for direction in (-1, 1):
                with self.subTest(axis=axis, direction=direction):
                    boundary = self.ik.lower[axis] if direction < 0 else self.ik.upper[axis]
                    raw = np.zeros(6)
                    raw[axis] = boundary+direction*FEEDBACK_QUANTIZATION_RAD
                    status = self.planner.feedback_limit_status(raw)
                    self.assertFalse(status['recovery_required'])
                    self.assertFalse(status['inside_strict_bounds'])
                    raw[axis] = boundary+direction*math.radians(.00051)
                    status = self.planner.feedback_limit_status(raw)
                    self.assertTrue(status['recovery_required'])
                    self.assertEqual([v['index'] for v in status['joints']], [axis])
                    self.assertIn('J%d' % (axis+1), status['reason'])

    def test_representable_boundary_feedback_and_inward_encoding_for_all_axes(self):
        for axis in range(6):
            for boundary in (self.ik.lower[axis], self.ik.upper[axis]):
                with self.subTest(axis=axis, boundary=boundary):
                    value = math.radians(round(math.degrees(boundary)*1000.)/1000.)
                    self.assertTrue(feedback_inside(value, self.ik.lower[axis], self.ik.upper[axis]))
                    target = inward_mdeg(value, self.ik.lower[axis], self.ik.upper[axis])
                    self.assertIsInstance(target, int)
                    actual = math.radians(target/1000.)
                    self.assertGreaterEqual(actual, self.ik.lower[axis])
                    self.assertLessEqual(actual, self.ik.upper[axis])
                    self.assertLessEqual(abs(actual-value), math.radians(.001)+1e-12)
        self.assertEqual(inward_mdeg(math.radians(177.961), -3.106, 3.106), 177960)
        self.assertEqual(inward_mdeg(math.radians(-177.961), -3.106, 3.106), -177960)
        with self.assertRaises(ValueError):
            inward_mdeg(math.radians(177.962), -3.106, 3.106)
        for value in (float('nan'), float('inf'), -float('inf')):
            self.assertFalse(feedback_inside(value, -3.106, 3.106))
            with self.assertRaises(ValueError):
                inward_mdeg(value, -3.106, 3.106)

    def test_initial_seed_is_clipped_only_after_precision_check_and_raw_path_survives(self):
        measured = self.sample()
        before = measured.copy()
        result = self.step(measured)
        np.testing.assert_array_equal(measured, before)
        self.assertEqual(self.ik.seeds[0][3], self.ik.upper[3])
        self.assertEqual(self.visited[0], tuple(measured))
        self.assertEqual(self.visited[-1], result.joints)
        self.assertEqual(result.scale, 1.)
        self.assertLess(result.joints[3], self.ik.upper[3])
        self.assertTrue(np.all(np.array(result.joints) >= self.ik.lower))
        self.assertTrue(np.all(np.array(result.joints) <= self.ik.upper))

    def test_previous_actual_target_does_not_receive_feedback_tolerance(self):
        for previous in (self.sample(), self.sample(degree=177.962)):
            with self.subTest(previous=previous[3]):
                with self.assertRaises(JointLimitRecoveryRequired):
                    self.step(self.sample(degree=177.960), previous=previous)
        self.assertEqual(self.ik.seeds, [])

    def test_outside_ik_solution_is_rejected_even_if_within_feedback_precision(self):
        self.ik.solutions = lambda desired, previous: [self.sample()]
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(self.sample(degree=177.960))
        self.assertEqual(self.visited, [])

    def test_fractional_boundary_solution_is_encoded_inward_and_pose_rechecked(self):
        raw = self.sample(degree=177.949)
        solution = raw.copy()
        solution[3] = self.planner.command_upper[3]
        self.ik.solutions = lambda desired, previous: [solution]
        result = self.planner.step(raw, raw, (.0008, 0., 0., 0., 0., 0.), .02, 11.)
        self.assertAlmostEqual(math.degrees(result.joints[3]), 177.950)
        self.assertLessEqual(result.joints[3], self.planner.command_upper[3])
        self.assertEqual(self.visited[-1], result.joints)

    def test_follow_envelope_insets_each_bound_without_changing_feedback_or_seed(self):
        np.testing.assert_allclose(self.planner.command_lower-self.ik.lower,
                                   COMMAND_LIMIT_MARGIN_RAD, rtol=0., atol=1e-15)
        np.testing.assert_allclose(self.ik.upper-self.planner.command_upper,
                                   COMMAND_LIMIT_MARGIN_RAD, rtol=0., atol=1e-15)
        raw = self.sample(degree=177.959)
        self.assertIsNone(self.planner.feedback_position_blocker(raw))
        self.assertGreater(raw[3], self.planner.command_upper[3])
        self.assertEqual(self.planner.feedback_seed(raw), tuple(raw))
        result = self.step(raw)
        self.assertLessEqual(result.joints[3], self.planner.command_upper[3])
        self.assertEqual(result.scale, 1.)
        self.assertEqual(self.visited[0], tuple(raw))

    def test_inset_clipping_cannot_replace_the_requested_pose_with_an_unrelated_move(self):
        raw = self.sample(degree=177.959)
        # At this position, the 0.01-degree inset is farther away than this
        # requested microstep. Clipping would violate Cartesian accuracy.
        with self.assertRaises(CartesianDirectionBlocked):
            self.planner.step(raw, raw, (-.0001, 0., 0., 0., 0., 0.), .02, 11.)
        self.assertEqual(self.visited, [])
        # A larger deliberate inward step reaches the command envelope without
        # silently changing the measured starting pose or reducing speed.
        result = self.step(raw)
        self.assertEqual(result.scale, 1.)
        self.assertEqual(self.visited[0], tuple(raw))

    def test_inset_clipping_still_enforces_rate_and_collision(self):
        raw = self.sample(degree=177.959)
        self.planner.joint_speed = np.full(6, math.radians(.01))
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(raw)
        self.assertEqual(self.visited, [])
        self.planner.joint_speed = np.full(6, 1.)
        self.planner.collision_check = lambda q: False
        with self.assertRaisesRegex(ValueError, 'collision'):
            self.step(raw)

    def test_command_margin_bounds_reject_invalid_or_unrepresentable_ranges(self):
        low, high = command_bounds(-3.106, 3.106)
        self.assertGreater(low, -3.106)
        self.assertLess(high, 3.106)
        for bounds in ((1., -1.), (0., 0.), (0., math.radians(.02)),
                       (math.radians(.0002), math.radians(.0203)), (float('nan'), 1.),
                       (-1., float('inf'))):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                command_bounds(*bounds)

    def test_raw_boundary_collision_rejection_is_not_masked_by_clipping_seed(self):
        raw = self.sample()
        self.planner.collision_check = lambda q: q[3] <= self.ik.upper[3]
        with self.assertRaisesRegex(ValueError, 'collision'):
            self.step(raw)

    def test_legal_near_limit_motion_keeps_original_full_speed_scale_for_every_axis(self):
        for axis in range(6):
            self.ik.axis = axis
            for direction in (-1, 1):
                with self.subTest(axis=axis, direction=direction):
                    boundary = self.ik.lower[axis] if direction < 0 else self.ik.upper[axis]
                    raw = np.zeros(6)
                    raw[axis] = boundary-direction*math.radians(.1)
                    result = self.step(raw, direction=direction)
                    self.assertEqual(result.scale, 1.)
                    self.assertGreater(direction*(result.joints[axis]-raw[axis]), 0.)
                    self.assertTrue(np.all(np.array(result.joints) >= self.planner.command_lower))
                    self.assertTrue(np.all(np.array(result.joints) <= self.planner.command_upper))


if __name__ == '__main__':
    unittest.main(verbosity=2)
