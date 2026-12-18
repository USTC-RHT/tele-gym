"""RF quantized feedback / strict wire boundary integration; no device I/O."""
import json
import math
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *a: None))

import numpy as np
from realman_cartesian import CartesianPlanner
from realman_command_gate import ArmCommandGate
from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback


class FeedbackPrecisionGateTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        for context in (
                patch('socket.socket', side_effect=AssertionError('device I/O forbidden')),
                patch('realman_motion_backend.time.monotonic', lambda: self.now),
                patch('realman_motion_backend.STREAM_COMMAND', 'movej_follow'),
                patch('realman_speed.STREAM_COMMAND', 'movej_follow'),
                patch('realman_motion_backend.StowConfig.from_environment', return_value=(None, 'test'))):
            context.start()
            self.addCleanup(context.stop)
        self.ik = SimpleNamespace(lower=np.array([-3.106]*5+[-6.28]),
            upper=np.array([3.106, 3.106, 2.5307, 3.106, 3.106, 6.28]), offsets=np.zeros(6))
        self.planner = CartesianPlanner(self.ik, np.eye(4), lambda q: True, clock=lambda: self.now)
        self.backend = RealmanMotionBackend(self.planner, allow_motion=True,
            calibration_verified=True, gripper_disabled=True, feedback=SimpleNamespace())
        self.gate = self.backend.gate
        self.gate.connected = True
        self.backend._last_io = self.now
        self.feed([0.]*6)

    def feed(self, degrees):
        self.q = tuple(math.radians(v) for v in degrees)
        self.gate.receive_feedback(ArmFeedback(self.now, self.q, (True,)*6, (0,)*6, (0,),
            joint_speed_deg_s=(0.,)*6))

    def submit(self):
        self.assertTrue(self.gate.submit((.001, 0., 0., 0., 0., 0.), self.now+.15, self.now))

    def test_j4_observed_jitter_no_longer_blocks_guard_or_status(self):
        for angle in (177.959, 177.960, 177.961, 177.959, 177.961):
            with self.subTest(angle=angle):
                self.feed([0., 0., 0., angle, 0., 0.])
                self.assertTrue(self.backend._normal_limit_guard(self.now))
                self.assertIsNone(self.gate.motion_blocked)
                status = self.backend.snapshot(self.now)
                self.assertIsNone(status['position_blocker'])
                self.assertFalse(status['joint_limit_status']['recovery_required'])
                self.assertEqual(self.gate.feedback.joints, self.q)

    def test_initial_feedback_seed_is_bounded_but_raw_measurement_is_retained(self):
        self.feed([0., 0., 0., 177.961, 0., 0.])
        self.submit()
        job = self.gate.plan_job(self.now)
        self.assertIsNotNone(job)
        self.assertEqual(job.measured, self.q)
        self.assertEqual(job.previous[3], self.ik.upper[3])
        target = list(job.previous)
        target[3] = math.radians(177.950)
        target[0] = math.radians(.001)
        self.assertTrue(self.gate.accept_plan(job, tuple(target), self.now))
        frames = []
        self.gate.transmit(self.now, lambda frame: frames.append(json.loads(frame)) or len(frame))
        self.assertEqual(frames[0]['joint'][3], 177950)
        self.assertEqual(self.gate.feedback.joints, self.q)

    def test_next_j4_feedback_unit_is_still_blocked_without_worker_exception(self):
        self.feed([0., 0., 0., 177.962, 0., 0.])
        self.submit()
        self.assertIsNone(self.gate.plan_job(self.now))
        self.assertIn('J4', self.gate.motion_blocked)
        self.assertFalse(self.backend._normal_limit_guard(self.now))
        self.assertIn('J4', self.backend.snapshot(self.now)['position_blocker'])
        self.assertEqual(self.gate.command_count, 0)

    def test_every_joint_raw_or_encoded_out_of_bounds_target_is_rejected(self):
        for axis in range(6):
            for sign in (-1, 1):
                bound = self.ik.lower[axis] if sign < 0 else self.ik.upper[axis]
                for delta in (math.radians(.0001), math.radians(.001)):
                    with self.subTest(axis=axis, sign=sign, delta=delta):
                        target = [0.]*6
                        target[axis] = float(bound+sign*delta)
                        with self.assertRaisesRegex(ValueError, 'strict model limits'):
                            self.gate.frame(tuple(target), tuple(target), tuple(target), .02)
        # A legal command float that rounds across the reserve is also rejected.
        target = (0., 0., 0., math.radians(177.9506), 0., 0.)
        self.assertLess(target[3], self.planner.command_upper[3])
        with self.assertRaisesRegex(ValueError, 'strict model limits'):
            self.gate.frame(target, target, target, .02)

    def test_illegal_pending_target_is_rechecked_at_actual_transmit(self):
        self.feed([0., 0., 0., 177.950, 0., 0.])
        self.submit()
        job = self.gate.plan_job(self.now)
        target = list(self.q)
        target[0] = math.radians(.001)
        self.assertTrue(self.gate.accept_plan(job, tuple(target), self.now))
        target[3] = math.radians(177.961)
        self.gate.pending = (job, tuple(target))
        frames = []
        self.gate.transmit(self.now, lambda frame: frames.append(json.loads(frame)) or len(frame))
        self.assertEqual(frames, [])
        self.assertEqual(self.gate.command_count, 0)
        self.assertIn('strict model limits', self.gate.fault)

    def test_command_bounds_are_a_frozen_copy_and_malformed_bounds_fail(self):
        self.ik.upper[3] = math.pi
        target = (0., 0., 0., math.radians(177.961), 0., 0.)
        with self.assertRaisesRegex(ValueError, 'strict model limits'):
            self.gate.frame(target, target, target, .02)
        with self.assertRaises(ValueError):
            ArmCommandGate(joint_bounds=([0.]*6, [float('nan')]*6))

    def test_idle_feedback_excursion_does_not_latch_a_movement_lock(self):
        for angle, allowed in ((177.959, True), (177.963, False), (177.959, True)):
            self.feed([0., 0., 0., angle, 0., 0.])
            self.assertEqual(self.backend._normal_limit_guard(self.now), allowed)
            self.assertIsNone(self.gate.motion_blocked)
            self.assertEqual(self.backend.snapshot(self.now)['position_blocker'] is None, allowed)
            self.assertEqual(self.gate.command_count, 0)

    def test_active_excursion_remains_latched_after_feedback_returns_inside(self):
        self.feed([0., 0., 0., 177.950, 0., 0.])
        self.submit()
        self.gate.moving = True
        self.feed([0., 0., 0., 177.963, 0., 0.])
        self.assertFalse(self.backend._normal_limit_guard(self.now))
        reason = self.gate.motion_blocked
        self.assertIn('J4', reason)
        self.assertTrue(self.gate.need_stop)
        self.feed([0., 0., 0., 177.950, 0., 0.])
        self.assertTrue(self.backend._normal_limit_guard(self.now))
        self.assertEqual(self.gate.motion_blocked, reason)
        self.assertFalse(self.gate.submit((.001, 0., 0., 0., 0., 0.), self.now+.15, self.now))
        self.assertEqual(self.gate.command_count, 0)

    def test_other_motion_locks_are_not_erased_by_inside_feedback(self):
        self.gate.motion_blocked = 'following stalled'
        self.assertTrue(self.backend._normal_limit_guard(self.now))
        self.assertEqual(self.gate.motion_blocked, 'following stalled')

    def test_legal_model_target_in_reserve_is_still_rejected_at_send(self):
        target = (0., 0., 0., math.radians(177.960), 0., 0.)
        self.assertIsNone(self.planner.strict_position_blocker(target))
        with self.assertRaisesRegex(ValueError, 'strict model limits'):
            self.gate.frame(target, target, target, .02)


if __name__ == '__main__':
    unittest.main()
