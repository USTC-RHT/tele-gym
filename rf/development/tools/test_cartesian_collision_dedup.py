"""Pure analytic IK/fake collision checks; no ROS, sockets or device access."""
import math
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from realman_cartesian import CartesianPlanner, rotation_matrix
from realman_tracking import PlanningDeadlineExpired


class AnalyticIK:
    def __init__(self, offsets):
        self.lower = np.full(6, -4.)
        self.upper = np.full(6, 4.)
        self.offsets = np.asarray(offsets, dtype=float)

    def fk(self, q):
        matrix = np.eye(4)
        matrix[:3, 3] = q[:3]
        matrix[:3, :3] = rotation_matrix(q[3:])
        return matrix

    def solutions(self, desired, previous):
        make = getattr(Rotation, 'from_matrix', None) or Rotation.from_dcm
        yield np.r_[desired[:3, 3], make(desired[:3, :3]).as_rotvec()]


class CollisionDedupTests(unittest.TestCase):
    def planner(self, offsets, result=None, latency=0.):
        now, visited = [10.], []

        def collision(state):
            visited.append(state)
            now[0] += latency
            return True if result is None else result(state, len(visited), now)

        planner = CartesianPlanner(AnalyticIK(offsets), np.eye(4), collision,
                                   [1.]*6, clock=lambda: now[0])
        return planner, visited, now

    @staticmethod
    def invoke(planner, operation, deadline=10.05):
        if operation == 'stationary':
            return planner.check_stationary_arm([0.]*6, deadline)
        return planner.step([0.]*6, [.02, 0, 0, 0, 0, 0],
                            [.01, 0, 0, 0, 0, 0], .02, deadline)

    def test_zero_offsets_halve_queries_without_changing_target_or_path_density(self):
        plain, original, _ = self.planner([0.]*6, latency=.001)
        calibrated, doubled, _ = self.planner([1e-12]*6, latency=.001)
        first = self.invoke(plain, 'step')
        second = self.invoke(calibrated, 'step')
        self.assertEqual(first.joints, second.joints)
        self.assertEqual(first.tcp, second.tcp)
        self.assertEqual(first.scale, second.scale)
        count = max(1, math.ceil(max(abs(q) for q in first.joints)/.003))
        self.assertGreater(count, 1)
        self.assertEqual(len(original), count+1)
        self.assertEqual(len(doubled), 2*(count+1))
        self.assertAlmostEqual(second.elapsed_s, 2*first.elapsed_s)
        self.assertEqual(original[0], (0.,)*6)
        self.assertEqual(original[-1], first.joints)
        for a, b in zip(original, original[1:]):
            self.assertLessEqual(max(abs(x-y) for x, y in zip(a, b)), .003+1e-12)
        for index, state in enumerate(original):
            np.testing.assert_array_equal(doubled[2*index], state)
            np.testing.assert_array_equal(doubled[2*index+1], np.asarray(state)+1e-12)

    def test_stationary_zero_offsets_make_one_fresh_query_per_invocation(self):
        planner, visited, _ = self.planner([0., -0., 0., 0., 0., 0.])
        self.assertTrue(self.invoke(planner, 'stationary'))
        self.assertTrue(self.invoke(planner, 'stationary'))
        self.assertEqual(len(visited), 2)  # No result is cached between checks.
        planner.ik.offsets[5] = 1e-12
        self.assertTrue(self.invoke(planner, 'stationary'))
        self.assertEqual(len(visited), 4)  # No cached zero-offset classification.

    def test_tiny_nonzero_calibration_still_checks_both_even_if_addition_rounds_equal(self):
        planner, visited, _ = self.planner([1e-300]*6)
        self.assertTrue(planner.check_stationary_arm([1.]*6, 10.05))
        self.assertEqual(len(visited), 2)
        np.testing.assert_array_equal(visited[0], visited[1])

    def test_original_and_corrected_collisions_both_reject(self):
        for operation in ('step', 'stationary'):
            for failed_state in (0., .01):
                with self.subTest(operation=operation, failed_state=failed_state):
                    planner, visited, _ = self.planner([0, 0, 0, 0, 0, .01],
                        result=lambda state, count, now: state[5] != failed_state)
                    with self.assertRaisesRegex(ValueError, 'collision|collides'):
                        self.invoke(planner, operation)
                    self.assertEqual(len(visited), 1 if failed_state == 0. else 2)

    def test_zero_offset_collision_rejection_is_not_skipped(self):
        for operation in ('step', 'stationary'):
            planner, visited, _ = self.planner([0.]*6, result=lambda *args: False)
            with self.assertRaisesRegex(ValueError, 'collision|collides'):
                self.invoke(planner, operation)
            self.assertEqual(len(visited), 1)

    def test_rpc_exception_propagates_without_an_accepted_plan(self):
        error = RuntimeError('collision RPC unavailable')

        def broken(*args):
            raise error

        for operation in ('step', 'stationary'):
            planner, visited, _ = self.planner([0.]*6, result=broken)
            with self.assertRaises(RuntimeError) as raised:
                self.invoke(planner, operation)
            self.assertIs(raised.exception, error)
            self.assertEqual(len(visited), 1)

    def test_expired_deadline_prevents_collision_rpc(self):
        for operation in ('step', 'stationary'):
            planner, visited, _ = self.planner([0.]*6)
            with self.assertRaises(PlanningDeadlineExpired):
                self.invoke(planner, operation, deadline=10.)
            self.assertEqual(visited, [])

    def test_late_original_or_corrected_rpc_is_rejected_at_the_same_deadline(self):
        for operation in ('step', 'stationary'):
            for offsets, delayed_call in (([0.]*6, 1), ([1e-12]*6, 1), ([1e-12]*6, 2)):
                with self.subTest(operation=operation, delayed_call=delayed_call, offsets=offsets):
                    def result(state, count, now):
                        if count == delayed_call:
                            now[0] = 10.05
                        return True
                    planner, visited, _ = self.planner(offsets, result=result)
                    with self.assertRaises(PlanningDeadlineExpired):
                        self.invoke(planner, operation)
                    self.assertEqual(len(visited), delayed_call)


if __name__ == '__main__':
    unittest.main()
