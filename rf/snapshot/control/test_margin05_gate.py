"""0.5-degree follow margin through helper/gate/backend; memory I/O only."""
import json
import math
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *a: None))

import numpy as np

from realman_cartesian import CartesianPlanner
from realman_command_gate import ArmCommandGate
from realman_joint_limits import FollowMarginBlocked, validate_follow_target
from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback
from realman_tracking import TrackingLeadLimited


ZERO = (0.,)*6
TWIST = (math.radians(-.003)/.02, 0., 0., 0., 0., 0.)


class LinearIK:
    def __init__(self):
        self.lower = np.array([-3.106]*5+[-6.28])
        self.upper = np.array([3.106, 3.106, 2.5307, 3.106, 3.106, 6.28])
        self.offsets = np.zeros(6)
        self.after_solution = None

    def fk(self, q):
        pose = np.eye(4)
        pose[0, 3] = q[3]
        return pose

    def solutions(self, desired, previous):
        target = np.array(previous, float)
        target[3] = desired[0, 3]
        if self.after_solution is not None:
            self.after_solution()
        yield target


class Margin05GateTests(unittest.TestCase):
    def setUp(self):
        self.now, self.frames = 10., []
        for context in (
                patch('socket.socket', side_effect=AssertionError('device I/O forbidden')),
                patch('realman_motion_backend.time.monotonic', lambda: self.now),
                patch('realman_motion_backend.STREAM_COMMAND', 'movej_follow'),
                patch('realman_speed.STREAM_COMMAND', 'movej_follow'),
                patch('realman_motion_backend.StowConfig.from_environment', return_value=(None, 'test')),
                patch('realman_motion_backend.emit'),
                patch('realman_command_gate.emit'),
                patch('builtins.print')):
            context.start()
            self.addCleanup(context.stop)
        self.ik = LinearIK()
        self.planner = CartesianPlanner(self.ik, np.eye(4), lambda q: True, clock=lambda: self.now)
        self.backend = RealmanMotionBackend(self.planner, allow_motion=True,
            calibration_verified=True, gripper_disabled=True, feedback=SimpleNamespace())
        self.gate = self.backend.gate
        self.gate.connected = True
        self.backend._last_io = self.now
        self.backend._send = self.send
        self.backend._feedback = Mock()
        self.backend._read_replies = Mock()
        self.backend._gripper_io = Mock(return_value=None)
        self.backend._recover_stow_stop = Mock()
        self.backend.request_reconnect = Mock()
        self.backend._limit_reported_phase = self.backend.limit_recovery.phase
        self.backend._stow_reported_phase = self.backend.stow.phase
        self.backend._metrics_at = self.now
        self.backend._stop.wait = lambda delay: self.backend._stop.set()
        self.feed(ZERO)

    def feed(self, radians):
        q = tuple(float(v) for v in radians)
        self.gate.receive_feedback(ArmFeedback(self.now, q, (True,)*6, (0,)*6, (0,),
            joint_speed_deg_s=(0.,)*6))

    def q_at_band(self, axis=3, side=1, offset=.2):
        boundary = self.gate.joint_bounds[0 if side < 0 else 1][axis]
        units = math.ceil(math.degrees(boundary)*1000.) if side < 0 else math.floor(math.degrees(boundary)*1000.)
        q = [0.]*6
        q[axis] = math.radians(units/1000.+side*offset)
        return tuple(q)

    @staticmethod
    def change(q, axis, degrees):
        result = list(q)
        result[axis] += math.radians(degrees)
        return tuple(result)

    def validate(self, target, measured, previous):
        return validate_follow_target(target, measured, previous,
            *self.gate.joint_model_bounds, *self.gate.joint_bounds)

    def submit(self):
        self.assertTrue(self.gate.submit(TWIST, self.now+.15, self.now))

    def send(self, frame):
        self.frames.append(json.loads(frame))
        return len(frame)

    def run_io_once(self):
        self.backend._stop.clear()
        self.backend._io_loop()

    def run_plan_once(self):
        self.backend._stop.clear()
        self.backend._plan_loop()

    def start_motion_and_pending(self):
        raw = self.q_at_band()
        self.feed(raw)
        self.submit()
        first = self.change(raw, 3, -.003)
        job = self.gate.plan_job(self.now)
        self.assertTrue(self.gate.accept_plan(job, first, self.now))
        self.assertEqual(self.gate.transmit(self.now, self.send), 'motion')
        self.now += .025
        self.feed(self.change(raw, 3, -.002))
        self.submit()
        second = self.change(raw, 3, -.006)
        job = self.gate.plan_job(self.now)
        self.assertTrue(self.gate.accept_plan(job, second, self.now))
        return raw, first, second

    def test_all_six_axes_allow_true_inward_exit_and_reject_outward_or_equal(self):
        for axis in range(6):
            for side in (-1, 1):
                with self.subTest(axis=axis, side=side):
                    raw = self.q_at_band(axis, side)
                    inward = self.change(raw, axis, -side*.003)
                    self.assertIsNone(self.validate(inward, raw, raw))
                    frame = json.loads(self.gate.frame(inward, raw, raw, .02))
                    self.assertEqual(frame['command'], 'movej_follow')
                    self.assertEqual(frame['joint'][axis], round(math.degrees(inward[axis])*1000))
                    for target in (raw, self.change(raw, axis, side*.003)):
                        with self.assertRaises(FollowMarginBlocked):
                            self.validate(target, raw, raw)
                        with self.assertRaises(FollowMarginBlocked):
                            self.gate.frame(target, raw, raw, .02)

    def test_float_inward_that_encodes_to_same_millidegree_is_not_progress(self):
        for axis in range(6):
            for side in (-1, 1):
                with self.subTest(axis=axis, side=side):
                    raw = self.q_at_band(axis, side)
                    target = self.change(raw, axis, -side*.0001)
                    self.assertGreater(-side*(target[axis]-raw[axis]), 0.)
                    self.assertEqual(round(math.degrees(target[axis])*1000),
                                     round(math.degrees(raw[axis])*1000))
                    with self.assertRaises(FollowMarginBlocked):
                        self.validate(target, raw, raw)
                    with self.assertRaises(FollowMarginBlocked):
                        self.gate.frame(target, raw, raw, .02)

    def test_measurement_or_previous_inside_prevents_return_to_outer_band(self):
        for axis in range(6):
            for side in (-1, 1):
                outer = self.q_at_band(axis, side)
                inner = self.q_at_band(axis, side, -.02)
                target = self.change(outer, axis, -side*.003)
                for measured, previous in ((inner, outer), (outer, inner)):
                    with self.subTest(axis=axis, side=side, measured=measured[axis]):
                        with self.assertRaises(FollowMarginBlocked):
                            self.validate(target, measured, previous)
                        with self.assertRaises(FollowMarginBlocked):
                            self.gate.frame(target, measured, previous, .02)

    def test_target_must_be_inward_from_newer_measurement_and_previous(self):
        for axis in range(6):
            for side in (-1, 1):
                with self.subTest(axis=axis, side=side):
                    previous = self.q_at_band(axis, side)
                    measured = self.change(previous, axis, -side*.006)
                    reversing = self.change(previous, axis, -side*.003)
                    with self.assertRaises(FollowMarginBlocked):
                        self.gate.frame(reversing, measured, previous, .02)
                    forward = self.change(previous, axis, -side*.009)
                    self.assertEqual(json.loads(self.gate.frame(forward, measured, previous, .02))['command'],
                                     'movej_follow')

    def test_true_hard_model_target_or_feedback_excess_remains_a_hard_error(self):
        for axis in range(6):
            for side in (-1, 1):
                with self.subTest(axis=axis, side=side):
                    boundary = self.gate.joint_model_bounds[0 if side < 0 else 1][axis]
                    raw = self.q_at_band(axis, side)
                    outside = list(raw)
                    outside[axis] = boundary+side*math.radians(.002)
                    outside = tuple(outside)
                    for target, measured, previous in ((outside, raw, raw),
                            (self.change(raw, axis, -side*.003), outside, raw),
                            (self.change(raw, axis, -side*.003), raw, outside)):
                        with self.assertRaises(ValueError) as caught:
                            self.gate.frame(target, measured, previous, .02)
                        self.assertNotIsInstance(caught.exception, FollowMarginBlocked)

    def test_model_valid_raw_target_that_encodes_outside_model_is_rejected(self):
        previous = list(ZERO)
        previous[3] = self.gate.joint_model_bounds[1][3]
        target = list(previous)
        target[3] -= math.radians(.00001)
        self.assertLess(target[3], previous[3])
        self.assertGreater(math.radians(round(math.degrees(target[3])*1000)/1000.), previous[3])
        with self.assertRaises(ValueError) as caught:
            self.gate.frame(tuple(target), tuple(previous), tuple(previous), .02)
        self.assertNotIsInstance(caught.exception, FollowMarginBlocked)

    def test_pending_invalidated_by_new_feedback_stops_without_fault_then_requires_neutral(self):
        raw, _, _ = self.start_motion_and_pending()
        self.now += .001
        latest = self.change(raw, 3, -.009)
        self.feed(latest)
        self.run_io_once()
        self.assertEqual([f['command'] for f in self.frames], ['movej_follow'])
        self.assertIsNone(self.gate.pending)
        self.assertIsNone(self.gate.fault)
        self.assertTrue(self.gate.connected)
        self.assertTrue(self.gate.need_stop)
        self.assertIn('向内', self.gate.motion_blocked)
        self.assertEqual(self.gate.command_count, 1)
        # A neutral packet before STOP confirmation cannot clear this latch.
        self.gate.submit(ZERO, self.now+.15, self.now)
        self.assertIsNotNone(self.gate.motion_blocked)
        self.now += .001
        self.run_io_once()
        self.assertEqual([f['command'] for f in self.frames], ['movej_follow', 'set_arm_stop'])
        self.assertIsNotNone(self.gate.stop_sent_at)
        self.assertIsNone(self.gate.fault)
        self.now += .005
        self.assertTrue(self.gate.receive_stop_reply({'command': 'set_arm_stop', 'arm_stop': True}, self.now))
        # An ACK by itself is insufficient: feedback must be fresh after ACK.
        self.gate.submit(ZERO, self.now+.15, self.now)
        self.assertIsNotNone(self.gate.motion_blocked)
        self.now += .001
        self.feed(latest)
        self.assertTrue(self.backend._normal_limit_guard(self.now))
        for _ in range(3):
            self.assertFalse(self.gate.submit(TWIST, self.now+.15, self.now))
            self.gate.poll(self.now)
            self.assertIsNone(self.gate.plan_job(self.now))
            self.assertIsNotNone(self.gate.motion_blocked)
        self.assertEqual(self.gate.command_count, 1)
        self.assertTrue(self.gate.submit(ZERO, self.now+.15, self.now))
        self.assertIsNone(self.gate.motion_blocked)
        self.submit()
        job = self.gate.plan_job(self.now)
        self.assertEqual(job.previous, latest)
        target = self.change(latest, 3, -.003)
        self.assertTrue(self.gate.accept_plan(job, target, self.now))
        self.assertEqual(self.gate.transmit(self.now, self.send), 'motion')
        self.assertEqual(self.gate.command_count, 2)
        self.assertEqual([f['command'] for f in self.frames], ['movej_follow', 'set_arm_stop', 'movej_follow'])
        self.assertIsNone(self.gate.fault)

    def test_feedback_advancing_during_actual_backend_plan_is_direction_pause(self):
        raw = self.q_at_band()
        self.feed(raw)
        self.submit()
        self.ik.after_solution = lambda: self.feed(self.change(raw, 3, -.006))
        self.run_plan_once()
        self.assertIsNone(self.gate.pending)
        self.assertIsNone(self.gate.fault)
        self.assertIn('向内', self.gate.motion_blocked)
        self.assertFalse(self.gate.need_stop, 'No previous command was sent')
        self.assertEqual(self.gate.command_count, 0)
        self.assertEqual(self.frames, [])
        self.assertFalse(self.gate.submit(TWIST, self.now+.15, self.now))

    def test_hard_invalid_pending_is_not_misclassified_as_only_margin_pause(self):
        raw = self.q_at_band()
        self.feed(raw)
        self.submit()
        job = self.gate.plan_job(self.now)
        valid = self.change(raw, 3, -.003)
        self.assertTrue(self.gate.accept_plan(job, valid, self.now))
        bad = list(valid)
        bad[3] = self.gate.joint_model_bounds[1][3]+math.radians(.001)
        self.gate.pending = (job, tuple(bad))
        self.assertIsNone(self.gate.transmit(self.now, self.send))
        self.assertIn('strict model limits', self.gate.fault)
        self.assertEqual(self.frames, [])
        self.assertEqual(self.gate.command_count, 0)

    def test_backend_hard_feedback_guard_and_status_still_stop_active_motion(self):
        raw, _, _ = self.start_motion_and_pending()
        bad = list(raw)
        bad[3] = math.radians(177.963)
        self.now += .001
        self.feed(bad)
        self.run_io_once()
        self.assertEqual([f['command'] for f in self.frames], ['movej_follow', 'set_arm_stop'])
        self.assertIsNone(self.gate.pending)
        self.assertIn('J4', self.gate.motion_blocked)
        status = self.backend.snapshot(self.now)
        self.assertIn('J4', status['position_blocker'])
        self.assertTrue(status['joint_limit_status']['recovery_required'])
        self.assertEqual(self.gate.feedback.joints, tuple(bad))
        self.assertEqual(self.gate.command_count, 1)

    def test_bounds_are_frozen_and_malformed_bounds_fail_closed(self):
        model = self.gate.joint_model_bounds
        soft = self.gate.joint_bounds
        raw = self.q_at_band()
        self.ik.upper[3] = math.pi
        self.planner.command_upper[3] = math.pi
        self.assertEqual(self.gate.joint_model_bounds, model)
        self.assertEqual(self.gate.joint_bounds, soft)
        with self.assertRaises(FollowMarginBlocked):
            self.gate.frame(raw, raw, raw, .02)
        bad = list(raw)
        bad[3] = model[1][3]+math.radians(.001)
        with self.assertRaises(ValueError) as caught:
            self.gate.frame(tuple(bad), raw, raw, .02)
        self.assertNotIsInstance(caught.exception, FollowMarginBlocked)
        for bounds, models in (([[-1.]*6, [float('nan')]*6], model),
                                ([[-1.]*5, [1.]*5], model),
                                ([[-4.]*6, [4.]*6], model)):
            with self.assertRaises(ValueError):
                ArmCommandGate(joint_bounds=bounds, joint_model_bounds=models)

    def test_rate_lead_and_interval_guards_remain_independent(self):
        rate_target = (.03, 0., 0., 0., 0., 0.)
        with self.assertRaisesRegex(ValueError, 'rate exceeded'):
            self.gate.frame(rate_target, ZERO, ZERO, .02)
        lead_target = (.13, 0., 0., 0., 0., 0.)
        with self.assertRaises(TrackingLeadLimited):
            self.gate.frame(lead_target, ZERO, lead_target, .02)
        with self.assertRaisesRegex(ValueError, 'command interval'):
            self.gate.frame(ZERO, ZERO, ZERO, 0.)


if __name__ == '__main__':
    unittest.main(verbosity=2)
