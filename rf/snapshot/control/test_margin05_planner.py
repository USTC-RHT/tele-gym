"""RF 0.5-degree margin and genuine inward IK escape; no device I/O."""
import math
import unittest
from unittest.mock import patch

import numpy as np

from realman_cartesian import CartesianPlanner, JointLimitRecoveryRequired
from realman_joint_limits import COMMAND_LIMIT_MARGIN_RAD
from realman_tracking import CartesianDirectionBlocked


class AxisIK:
    """Two analytic translations let any chosen joint exercise the same policy."""
    def __init__(self):
        self.axis = 0
        self.lower = np.array([-3.106]*5+[-6.28])
        self.upper = np.array([3.106, 3.106, 2.5307, 3.106, 3.106, 6.28])
        self.offsets = np.zeros(6)
        self.seeds = []

    def fk(self, q):
        pose = np.eye(4)
        pose[:2, 3] = (q[self.axis], q[(self.axis+1) % 6])
        return pose

    def solutions(self, desired, previous):
        self.seeds.append(tuple(previous))
        target = np.array(previous, float)
        target[self.axis], target[(self.axis+1) % 6] = desired[:2, 3]
        yield target


class Margin05PlannerTests(unittest.TestCase):
    def setUp(self):
        no_socket = patch('socket.socket', side_effect=AssertionError('device I/O forbidden'))
        no_socket.start()
        self.addCleanup(no_socket.stop)
        self.ik, self.visited = AxisIK(), []
        self.planner = CartesianPlanner(self.ik, np.eye(4),
            lambda q: self.visited.append(q) or True, clock=lambda: 10.)

    def q_at(self, axis, side, offset_deg=0., hard=False):
        low = self.ik.lower if hard else self.planner.command_lower
        high = self.ik.upper if hard else self.planner.command_upper
        bound = low[axis] if side < 0 else high[axis]
        # An exactly representable point at or inside the chosen boundary.
        units = math.ceil(math.degrees(bound)*1000.) if side < 0 else math.floor(math.degrees(bound)*1000.)
        q = np.zeros(6)
        q[axis] = math.radians(units/1000.+side*offset_deg)
        return q

    def step(self, measured, previous=None, degrees=-.003, tangent=False):
        previous = self.planner.feedback_seed(measured) if previous is None else previous
        twist = np.zeros(6)
        twist[1 if tangent else 0] = math.radians(degrees)/.02
        return self.planner.step(measured, previous, twist, .02, 11.)

    def each_edge(self):
        for axis in range(6):
            self.ik.axis = axis
            for side in (-1, 1):
                yield axis, side

    def assert_raw_path(self, raw, result):
        self.assertEqual(self.visited[0], tuple(raw))
        self.assertEqual(self.visited[-1], result.joints)

    def test_half_degree_envelope_does_not_change_model_or_feedback_seed(self):
        self.assertAlmostEqual(math.degrees(COMMAND_LIMIT_MARGIN_RAD), .5)
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                model = self.ik.lower[axis] if side < 0 else self.ik.upper[axis]
                soft = self.planner.command_lower[axis] if side < 0 else self.planner.command_upper[axis]
                self.assertAlmostEqual(math.degrees(abs(model-soft)), .5)
                raw = self.q_at(axis, side, .2)
                self.assertIsNone(self.planner.feedback_position_blocker(raw))
                self.assertEqual(self.planner.feedback_seed(raw), tuple(raw))

    def test_inside_envelope_preserves_full_scale_near_all_six_edges(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                raw = self.q_at(axis, side, -.1)
                result = self.step(raw, degrees=side*.02)
                self.assertEqual(result.scale, 1.)
                self.assertAlmostEqual(math.degrees(result.joints[axis]-raw[axis]), side*.02, places=6)
                self.assertTrue(np.all(result.joints >= self.planner.command_lower))
                self.assertTrue(np.all(result.joints <= self.planner.command_upper))

    def test_exact_soft_edges_stop_outward_but_allow_normal_inward_steps(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                raw = self.q_at(axis, side)
                with self.assertRaises(CartesianDirectionBlocked):
                    self.step(raw, degrees=side*.02)
                result = self.step(raw, degrees=-side*.003)
                self.assertEqual(result.scale, 1.)
                self.assertGreater(-side*(result.joints[axis]-raw[axis]), 0.)

    def test_band_points_leave_by_small_true_ik_steps_without_half_degree_jump(self):
        for axis, side in self.each_edge():
            for offset in (.02, .2):
                with self.subTest(axis=axis, side=side, offset=offset):
                    self.visited.clear()
                    raw = self.q_at(axis, side, offset)
                    before = raw.copy()
                    result = self.step(raw, degrees=-side*.003)
                    self.assertEqual(result.scale, 1.)
                    self.assertAlmostEqual(math.degrees(result.joints[axis]-raw[axis]), -side*.003, places=6)
                    self.assertGreater(side*(result.joints[axis] -
                        (self.planner.command_upper[axis] if side > 0 else self.planner.command_lower[axis])), 0.)
                    self.assertEqual(self.ik.seeds[-1], tuple(raw))
                    np.testing.assert_array_equal(raw, before)
                    self.assert_raw_path(raw, result)

    def test_hard_model_edge_can_step_inward_without_clipping_to_soft_edge(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                raw = self.q_at(axis, side, hard=True)
                result = self.step(raw, degrees=-side*.003)
                self.assertEqual(result.scale, 1.)
                self.assertAlmostEqual(math.degrees(result.joints[axis]-raw[axis]), -side*.003, places=6)
                self.assertTrue(np.all(result.joints >= self.ik.lower))
                self.assertTrue(np.all(result.joints <= self.ik.upper))
                self.assertGreater(side*(result.joints[axis] -
                    (self.planner.command_upper[axis] if side > 0 else self.planner.command_lower[axis])), 0.)

    def test_band_points_reject_outward_and_tangential_nonretreating_candidates(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                raw = self.q_at(axis, side, .2)
                with self.assertRaises(CartesianDirectionBlocked):
                    self.step(raw, degrees=side*.003)
                with self.assertRaises(CartesianDirectionBlocked):
                    self.step(raw, degrees=.02, tangent=True)

    def test_target_must_retreat_beyond_both_measured_and_previous(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                previous = self.q_at(axis, side, .2)
                measured = self.q_at(axis, side, .18)
                # This candidate retreats from the command but reverses from
                # the newer measurement, so it cannot keep moving in the band.
                with self.assertRaises(CartesianDirectionBlocked):
                    self.step(measured, previous, degrees=-side*.003)
                result = self.step(measured, previous, degrees=-side*.03)
                self.assertEqual(result.scale, 1.)
                self.assertGreater(-side*(result.joints[axis]-measured[axis]), 0.)
                self.assertGreater(-side*(result.joints[axis]-previous[axis]), 0.)

    def test_once_measurement_or_previous_is_inside_no_new_target_may_return_outside(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                outside, inside = self.q_at(axis, side, .02), self.q_at(axis, side, -.02)
                # Snapping a still-outer goal to the boundary would change FK
                # too far. Reject instead of pretending the escape is valid.
                with self.assertRaises(CartesianDirectionBlocked):
                    self.step(inside, outside, degrees=-side*.003)
                # A previous inner target plus outer lagging feedback remains
                # an inner goal; it cannot revive an outer target.
                result = self.step(outside, inside, degrees=side*.03)
                self.assertGreaterEqual(result.joints[axis], self.planner.command_lower[axis])
                self.assertLessEqual(result.joints[axis], self.planner.command_upper[axis])

    def test_real_hard_excess_and_outside_raw_ik_solution_are_still_rejected(self):
        for axis, side in self.each_edge():
            with self.subTest(axis=axis, side=side):
                hard = self.ik.lower[axis] if side < 0 else self.ik.upper[axis]
                measured = np.zeros(6)
                measured[axis] = hard+side*math.radians(.002)
                with self.assertRaises(JointLimitRecoveryRequired):
                    self.step(measured, degrees=-side*.003)
                raw = self.q_at(axis, side, .2)
                original = self.ik.solutions
                self.ik.solutions = lambda desired, seed, q=measured: [q]
                try:
                    with self.assertRaises(CartesianDirectionBlocked):
                        self.step(raw, degrees=-side*.003)
                finally:
                    self.ik.solutions = original

    def test_remaining_outer_joint_without_inward_ik_progress_cannot_be_hidden(self):
        self.ik.axis = 0
        raw = self.q_at(0, 1, .2)
        raw[1] = self.q_at(1, -1, .2)[1]
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(raw, degrees=-.003)
        # Both outer joints move inward in this genuine two-axis target.
        twist = (math.radians(-.003)/.02, math.radians(.003)/.02, 0., 0., 0., 0.)
        result = self.planner.step(raw, raw, twist, .02, 11.)
        self.assertEqual(result.scale, 1.)
        self.assertLess(result.joints[0], raw[0])
        self.assertGreater(result.joints[1], raw[1])

    def test_fk_accuracy_still_rejects_inward_but_unrelated_candidates(self):
        raw = self.q_at(0, 1, .2)
        wrong = raw.copy()
        wrong[0] -= math.radians(.05)
        self.ik.solutions = lambda desired, previous: [wrong]
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(raw, degrees=-.003)
        self.assertEqual(self.visited, [])

    def test_joint_rate_and_raw_collision_checks_still_apply_to_band_escape(self):
        raw = self.q_at(0, 1, .2)
        self.planner.joint_speed = np.full(6, math.radians(.0001))
        with self.assertRaises(CartesianDirectionBlocked):
            self.step(raw, degrees=-.003)
        self.assertEqual(self.visited, [])
        self.planner.joint_speed = np.full(6, 1.)
        self.planner.collision_check = lambda q: q[0] < raw[0]
        with self.assertRaisesRegex(ValueError, 'collision'):
            self.step(raw, degrees=-.003)


if __name__ == '__main__':
    unittest.main(verbosity=2)
