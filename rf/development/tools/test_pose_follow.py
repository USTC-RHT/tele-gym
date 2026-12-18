"""Pure pose integration/encoding tests, without sockets, ROS, NumPy or IK."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest

import realman_pose_follow as pose
from realman_speed import SPEED
from realman_tracking import TrackingLeadLimited, PlanningDeadlineExpired


def rz(angle):
    return math.cos(angle/2), 0., 0., math.sin(angle/2)


ZERO = (0.,)*6
ORIGIN = pose.encode_pose((0.,)*3, (1., 0., 0., 0.))


class FKOnly:
    def __init__(self):
        self.calls = []

    def fk(self, joints):
        self.calls.append(joints)
        return pose.encode_pose(joints[:3], rz(joints[5])).matrix

    def solutions(self, *args):
        raise AssertionError("controller-follow experiment must not call IK")


class RepresentationTests(unittest.TestCase):
    def test_exact_wxyz_microunits_and_roundtrip_frame(self):
        target = pose.encode_pose((.000001, -.000002, .000003), (0., 0., 0., 1.))
        self.assertEqual(target.encoded, (1, -2, 3, 0, 0, 0, 1000000))
        self.assertEqual(target.pose_quat, target.encoded)
        frame = pose.pose_frame(target, target, target, .02)
        self.assertEqual(frame, b'{"command":"movep_follow","pose_quat":[1,-2,3,0,0,0,1000000]}\r\n')

    def test_normalization_and_reference_hemisphere(self):
        target = pose.encode_pose((0, 0, 0), (-2, 0, 0, 0))
        self.assertEqual(target, ORIGIN)
        other = pose.PoseTarget((0, 0, 0, -1000000, 0, 0, 0))
        self.assertEqual(pose.encode_pose((0, 0, 0), (1, 0, 0, 0), other), other)
        self.assertEqual(pose.pose_error(target, other), (0., 0.))
        with self.assertRaises(ValueError):pose.pose_frame(other, ORIGIN, ORIGIN, .02)

    def test_invalid_encoded_pose_rejected(self):
        for encoded in ([0, 0, 0, 1000000, 0, 0, 0], (0,)*7,
                        (True, 0, 0, 1000000, 0, 0, 0),
                        (0, 0, 0, 400000, 500000, 600000, 700000),
                        (0, 0, 0, 1000001, 0, 0, 0),
                        (2147483648, 0, 0, 1000000, 0, 0, 0)):
            with self.subTest(encoded=encoded), self.assertRaises(ValueError):pose.PoseTarget(encoded)

    def test_invalid_floating_pose_rejected(self):
        for position, quaternion in (((math.nan, 0, 0), (1, 0, 0, 0)),
                                     ((1e308, 0, 0), (1, 0, 0, 0)),
                                     ((0, 0, 0), (0, 0, 0, 0)),
                                     ((0, 0, 0), (math.inf, 0, 0, 0)),
                                     ((True, 0, 0), (1, 0, 0, 0))):
            with self.assertRaises(ValueError):pose.encode_pose(position, quaternion)

    def test_matrix_roundtrip_at_half_turns_and_general_rotation(self):
        for q in ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1), (.1, -.2, .3, -.4)):
            source = pose.encode_pose((.12, -.23, .34), q)
            actual = pose.pose_from_matrix(source.matrix)
            linear, angular = pose.pose_error(source, actual)
            self.assertLessEqual(linear, 1e-6)
            self.assertLessEqual(angular, 3e-6)

    def test_fk_only_and_invalid_transform_validation(self):
        model = FKOnly()
        target = pose.pose_from_fk(model.fk, (.1, .2, .3, 0, 0, .4))
        self.assertEqual(target.position, (.1, .2, .3))
        self.assertEqual(len(model.calls), 1)
        for bad in (((1, 0), (0, 1)),
                    ((-1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)),
                    ((2, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)),
                    ((1, 0, 0, math.nan), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))):
            with self.assertRaises(ValueError):pose.pose_from_matrix(bad)
        with self.assertRaises(ValueError):pose.pose_from_fk(model.fk, (math.inf,)*6)
        with self.assertRaises(ValueError):pose.pose_from_fk(model.fk, (7.,)*6)
        with self.assertRaises(ValueError):pose.pose_from_fk(model.fk, (0.,)*5)

    def test_wrap_crossing_uses_short_so3_angle(self):
        before = pose.encode_pose((0, 0, 0), rz(math.pi-.0005))
        after = pose.encode_pose((0, 0, 0), rz(-math.pi+.0005), before)
        self.assertLess(abs(pose.pose_error(before, after)[1]-.001), 3e-6)
        pose.pose_frame(after, before, before, .02)


class GuardTests(unittest.TestCase):
    def test_pose_and_joint_types_cannot_be_confused(self):
        with self.assertRaises(ValueError):pose.pose_error(ZERO, ORIGIN)
        with self.assertRaises(ValueError):pose.pose_frame(ZERO, ORIGIN, ORIGIN, .02)

    def test_translation_and_rotation_lead_are_independent(self):
        beyond_p = pose.encode_pose((pose.POSITION_LEAD+.00001, 0, 0), (1, 0, 0, 0))
        beyond_r = pose.encode_pose((0, 0, 0), rz(pose.ROTATION_LEAD+.00001))
        for target in (beyond_p, beyond_r):
            with self.assertRaises(TrackingLeadLimited):pose.pose_frame(target, ORIGIN, target, .02)
        inside = pose.encode_pose((pose.POSITION_LEAD-.00001, 0, 0), rz(pose.ROTATION_LEAD-.00001))
        pose.pose_frame(inside, ORIGIN, inside, .02)

    def test_quantized_speed_checked_without_added_tolerance(self):
        p = pose.encode_pose((SPEED.linear*.02+.000001, 0, 0), (1, 0, 0, 0))
        r = pose.encode_pose((0, 0, 0), rz(SPEED.angular*.02+.00001))
        for target in (p, r):
            with self.assertRaises(ValueError):pose.pose_frame(target, ORIGIN, ORIGIN, .02)

    def test_invalid_intervals_and_no_late_catchup(self):
        for dt in (0, -.1, .05001, math.nan, math.inf, True):
            with self.assertRaises(ValueError):pose.pose_frame(ORIGIN, ORIGIN, ORIGIN, dt)
        target = pose.encode_pose((SPEED.linear*.03, 0, 0), (1, 0, 0, 0))
        with self.assertRaises(ValueError):pose.pose_frame(target, ORIGIN, ORIGIN, .05)

    def test_latest_feedback_rechecked_at_actual_write(self):
        target = pose.encode_pose((SPEED.linear*.02, 0, 0), (1, 0, 0, 0))
        pose.pose_frame(target, ORIGIN, ORIGIN, .02)
        moved_away = pose.encode_pose((-pose.POSITION_LEAD, 0, 0), (1, 0, 0, 0))
        with self.assertRaises(TrackingLeadLimited):pose.pose_frame(target, moved_away, ORIGIN, .02)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.model = FKOnly()
        self.planner = pose.PoseFollowPlanner(self.model.fk, clock=lambda: 10.)

    def test_full_speed_targets_pass_exact_wire_guards(self):
        previous = ORIGIN
        joints = ZERO
        v = SPEED.linear/math.sqrt(3)
        w = SPEED.angular/math.sqrt(3)
        for _ in range(100):
            # The moving feedback uses the previous exact target transform.
            self.planner.fk = lambda q, matrix=previous.matrix: matrix
            step = self.planner.step(joints, previous, (v, v, v, w, w, w), .02, 10.1)
            self.assertGreater(step.scale, .99)
            self.assertLessEqual(step.scale, 1.)
            frame = pose.pose_frame(step.target, previous, previous, .02)
            self.assertEqual(set(json.loads(frame)), {'command', 'pose_quat'})
            linear, angular = pose.pose_error(step.target, previous)
            self.assertLessEqual(linear, SPEED.linear*.02+1e-12)
            self.assertLessEqual(angular, SPEED.angular*.02+1e-12)
            previous = step.target

    def test_twist_is_base_frame_and_rotation_is_not_euler_addition(self):
        start = pose.encode_pose((0, 0, 0), (math.sqrt(.5), math.sqrt(.5), 0, 0))
        self.planner.fk = lambda q: start.matrix
        step = self.planner.step(ZERO, None, (0, 0, 0, 0, 0, SPEED.angular), .02, 10.1)
        self.assertGreater(step.tcp[0][2], SPEED.angular*.02*.99)
        self.assertLess(abs(step.tcp[2][0]), 3e-6)

    def test_stopped_feedback_eventually_blocks_without_accumulation(self):
        previous = None
        sent = []
        blocked = 0
        for _ in range(200):
            try:
                step = self.planner.step(ZERO, previous, (SPEED.linear, 0, 0, 0, 0, 0), .02, 10.1)
            except TrackingLeadLimited:
                blocked += 1
            else:
                previous = step.target
                sent.append(previous)
        self.assertGreater(blocked, 150)
        self.assertLessEqual(max(p.position[0] for p in sent), pose.POSITION_LEAD)
        repeated = len(set(p.encoded for p in sent))
        self.assertEqual(repeated, len(sent))
        self.assertFalse(hasattr(self.planner, 'previous'))

    def test_restart_seeds_actual_feedback_not_old_requested_goal(self):
        twist = (SPEED.linear, 0, 0, 0, 0, 0)
        a = self.planner.step(ZERO, None, twist, .02, 10.1)
        b = self.planner.step(ZERO, None, twist, .02, 10.1)
        self.assertEqual(a.target, b.target)
        shifted = (.2, 0, 0, 0, 0, 0)
        c = self.planner.step(shifted, None, twist, .02, 10.1)
        self.assertAlmostEqual(c.target.position[0]-.2, a.target.position[0], places=6)

    def test_delayed_tick_never_integrates_missing_motion(self):
        twist = (SPEED.linear, 0, 0, 0, 0, 0)
        a = self.planner.step(ZERO, None, twist, .02, 10.1)
        b = self.planner.step(ZERO, None, twist, .05, 10.1)
        self.assertEqual(a.target, b.target)

    def test_divergence_fault_distinguished_from_full_lead_budget(self):
        for distance, error in ((pose.POSITION_LEAD*1.1, TrackingLeadLimited),
                                (pose.POSITION_DIVERGENCE*1.1, ValueError)):
            previous = pose.encode_pose((distance, 0, 0), (1, 0, 0, 0))
            with self.assertRaises(error):self.planner.step(ZERO, previous, (SPEED.linear, 0, 0, 0, 0, 0), .02, 10.1)

    def test_deadline_before_and_after_fk(self):
        with self.assertRaises(PlanningDeadlineExpired):self.planner.step(ZERO, None, (SPEED.linear, 0, 0, 0, 0, 0), .02, 10.)
        self.assertEqual(self.model.calls, [])
        clock = [10.]
        def slow_fk(joints):
            clock[0] = 10.2
            return ORIGIN.matrix
        planner = pose.PoseFollowPlanner(slow_fk, clock=lambda: clock[0])
        with self.assertRaises(PlanningDeadlineExpired):planner.step(ZERO, None, (SPEED.linear, 0, 0, 0, 0, 0), .02, 10.1)

    def test_neutral_and_invalid_twist_are_not_motion(self):
        for twist in (ZERO, (math.nan,)*6, (True,)*6,
                      (SPEED.linear+.000001, 0, 0, 0, 0, 0),
                      (0, 0, 0, SPEED.angular+.000001, 0, 0)):
            with self.assertRaises(ValueError):self.planner.step(ZERO, None, twist, .02, 10.1)

    def test_profile_caps_are_frozen_and_device_caps_are_retained(self):
        code = '''
from realman_speed import SPEED
from realman_pose_follow import *
assert (SPEED.linear,SPEED.angular)==(.25,.6)
assert abs(POSITION_LEAD-.025)<1e-12 and abs(ROTATION_LEAD-.06)<1e-12
assert abs(POSITION_DIVERGENCE-.0375)<1e-12 and abs(ROTATION_DIVERGENCE-.09)<1e-12
p=PoseFollowPlanner(lambda q:encode_pose((0,0,0),(1,0,0,0)).matrix,lambda:10.)
s=p.step((0,)*6,None,(.25,0,0,0,0,.6),.02,10.1)
assert s.scale>.99
assert s.target.position[0]>.0049
'''
        env = dict(os.environ, M20_ARM_SPEED_PROFILE='device', M20_ARM_STREAM_COMMAND='movej_follow')
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parent,
                                env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
