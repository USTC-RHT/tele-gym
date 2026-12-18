"""Run explicitly on the mini PC: python3 check_realman_cartesian.py.

Requires its installed NumPy/SciPy; these tests never open sockets or run ROS.
"""
import time
import unittest
import numpy as np
from scipy.spatial.transform import Rotation

from realman_cartesian import CartesianPlanner, rotation_matrix
from realman_tracking import CartesianDirectionBlocked


class AnalyticTestIK:
    lower = np.full(6, -4.)
    upper = np.full(6, 4.)
    offsets = np.zeros(6)
    def fk(self, q):
        matrix = np.eye(4)
        matrix[:3, 3] = q[:3]
        matrix[:3, :3] = rotation_matrix(q[3:])
        return matrix
    def solutions(self, desired, seed):
        make = getattr(Rotation, "from_matrix", None) or Rotation.from_dcm
        yield np.r_[desired[:3, 3], make(desired[:3, :3]).as_rotvec()]


class CartesianTests(unittest.TestCase):
    def setUp(self):
        self.tcp = np.eye(4)
        self.tcp[:3, 3] = [.1, .05, .2]
        self.visited = []
        def collision(q):
            self.visited.append(q)
            return True
        self.p = CartesianPlanner(AnalyticTestIK(), self.tcp, collision)

    def step(self, twist):
        return self.p.step([0.]*6, [0.]*6, twist, .02, time.monotonic()+.2)

    def test_rotation_keeps_tool_centre_fixed_not_flange(self):
        step = self.step([0., 0., 0., 0., 0., .1])
        result = np.asarray(step.tcp)
        self.assertLess(np.linalg.norm(result[:3, 3]-self.tcp[:3, 3]), .000025)
        self.assertGreater(np.linalg.norm(np.asarray(step.joints)[:3]), .0001)

    def test_simultaneous_translation_and_rotation(self):
        step = self.step([.01, 0., 0., 0., 0., .1])
        self.assertAlmostEqual(np.asarray(step.tcp)[0, 3], .1002, delta=.000025)
        self.assertGreater(abs(step.joints[5]), .001)
        self.assertTrue(self.visited)

    def test_collision_is_not_bypassed_by_valid_ik(self):
        self.p.collision_check = lambda q: False
        with self.assertRaisesRegex(ValueError, "collision"):
            self.step([.01, 0., 0., 0., 0., 0.])

    def test_position_preflight_identifies_joint_and_clears_when_in_range(self):
        q = [0., 0., -4.02, 0., 0., 0.]
        self.assertIn('J3', self.p.position_blocker(q))
        with self.assertRaisesRegex(ValueError, 'J3'):
            self.p.step(q, q, [.01, 0., 0., 0., 0., 0.], .02, time.monotonic()+.2)
        q[2] = -3.99
        self.assertIsNone(self.p.position_blocker(q))

    def test_one_degree_feedback_tolerance_does_not_expand_command_bounds(self):
        for index in range(6):
            for sign in (-1, 1):
                q = [0.]*6
                q[index] = sign*(4.+np.radians(1.))
                self.assertIsNone(self.p.position_blocker(q))
                q[index] += sign*np.radians(.001)
                self.assertIsNotNone(self.p.position_blocker(q))
        # Slightly out-of-range feedback is a valid seed, not a clamped pose.
        q = [-4.0002, 0., 0., 0., 0., 0.]
        step = self.p.step(q, q, [.02, 0., 0., 0., 0., 0.], .02, time.monotonic()+.2)
        self.assertGreaterEqual(step.joints[0], -4.)
        self.assertAlmostEqual(self.visited[0][0], q[0])
        self.visited.clear()
        # Outward motion cannot use that tolerance to generate an outside target.
        with self.assertRaises(CartesianDirectionBlocked):
            self.p.step(q, q, [-.02, 0., 0., 0., 0., 0.], .02, time.monotonic()+.2)
        self.assertFalse(self.visited)

    def test_late_collision_result_is_discarded(self):
        clock = [10.]
        self.p.clock = lambda: clock[0]
        def collision(q):
            clock[0] += .1
            return True
        self.p.collision_check = collision
        with self.assertRaises(TimeoutError):
            self.p.step([0.]*6, [0.]*6, [.01, 0., 0., 0., 0., 0.], .02, 10.05)

    def test_measured_to_target_path_checked(self):
        step = self.p.step([0.]*6, [.02, 0., 0., 0., 0., 0.],
                           [.01, 0., 0., 0., 0., 0.], .02, time.monotonic()+.2)
        count = int(np.ceil(max(abs(v) for v in step.joints)/.003))
        self.assertEqual(len(self.visited), count+1)
        self.assertLessEqual(max(np.max(abs(np.asarray(b)-a))
                                 for a, b in zip(self.visited, self.visited[1:])), .003)
        self.assertEqual(self.visited[0], (0.,)*6)
        self.assertAlmostEqual(self.visited[-1][0], step.joints[0])

    def test_excessive_target_lead_and_nonfinite_inputs_rejected(self):
        for previous in ([.026]*6, [float("nan")]*6):
            with self.assertRaises(ValueError):
                self.p.step([0.]*6, previous, [.01, 0., 0., 0., 0., 0.], .02, time.monotonic()+.2)

    def test_shadow_lead_exhaustion_distinguished_from_unreachable_ik(self):
        previous = [float(np.radians(1432/1000)), 0., 0., 0., 0., 0.]
        twist = [.05, 0., 0., 0., 0., 0.]
        with self.assertRaisesRegex(ValueError, "target lead limit"):
            self.p.step([0.]*6, previous, twist, .02, time.monotonic()+.2)
        # The same geometric step is possible if feedback actually follows.
        step = self.p.step(previous, previous, twist, .02, time.monotonic()+.2)
        self.assertGreater(step.joints[0], previous[0])


if __name__ == "__main__":
    unittest.main()
