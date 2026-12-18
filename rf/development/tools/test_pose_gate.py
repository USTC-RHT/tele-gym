"""Typed pose targets through the actual lease/STOP gate; no device I/O.

The synthetic FK intentionally has a nonzero origin and a scale different from
joint radians, so accidentally reusing joint subtraction cannot pass silently.
"""
import json
import math
import sys
import types
import unittest

if sys.platform == 'win32':
    sys.modules.setdefault('fcntl', types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None))
    sys.modules.setdefault('termios', types.SimpleNamespace())

from realman_command_gate import ArmCommandGate, STOP_FRAME
from realman_pose_gate import PoseCommandGate
from realman_pose_follow import PoseTarget, encode_pose, POSITION_LEAD
from realman_speed import SPEED
from realman_state import ArmFeedback
from realman_teleop import ZERO


def fk(joints):
    c, s = math.cos(joints[5]), math.sin(joints[5])
    return ((c, -s, 0., .5+.1*joints[0]),
            (s, c, 0., .2+.1*joints[1]),
            (0., 0., 1., .3+.1*joints[2]),
            (0., 0., 0., 1.))


def pose(dx=0.):
    return encode_pose((.5+dx, .2, .3), (1., 0., 0., 0.))


class PoseGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = PoseCommandGate(fk, calibration_verified=True)
        self.gate.connected = True
        self.sent = []
        self.feedback(10.)

    def feedback(self, now, q0=0., error=0, enabled=True):
        value = (q0, 0., 0., 0., 0., 0.)
        self.gate.receive_feedback(ArmFeedback(now, value, (True,)*5+(enabled,),
                                             (0,)*5+(error,), (0,)))

    def send(self, frame):
        self.sent.append(frame)
        return len(frame)

    def job(self, now=10., q0=0.):
        self.feedback(now, q0)
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), now+.14, now))
        job = self.gate.plan_job(now)
        self.assertIsNotNone(job)
        return job

    def move(self):
        job = self.job()
        self.assertTrue(self.gate.accept_plan(job, pose(.0002), 10.001))
        self.assertEqual(self.gate.transmit(10.002, self.send), 'motion')
        return job

    def test_fk_seed_is_typed_and_wire_contains_pose_not_joint(self):
        job = self.job(q0=.1)
        self.assertIsInstance(job.previous, PoseTarget)
        self.assertEqual(job.previous.pose_quat, (510000, 200000, 300000, 1000000, 0, 0, 0))
        self.assertEqual(job.measured, (.1, 0., 0., 0., 0., 0.))
        target = pose(.0102)
        self.assertTrue(self.gate.accept_plan(job, target, 10.001))
        self.assertEqual(self.gate.transmit(10.002, self.send), 'motion')
        self.assertEqual(json.loads(self.sent[0]), dict(command='movep_follow', pose_quat=list(target.pose_quat)))
        self.assertIs(self.gate.previous, target)
        self.assertEqual(self.gate.target_values(self.gate.previous), target.pose_quat)
        self.assertIsNone(self.gate.target_values(None))

    def test_joint_tuple_is_rejected_by_pose_gate_without_any_write(self):
        job = self.job()
        self.assertFalse(self.gate.accept_plan(job, (.001,)*6, 10.001))
        self.assertIsNotNone(self.gate.fault)
        self.assertIsNone(self.gate.pending)
        self.assertIsNone(self.gate.transmit(10.002, self.send))
        self.assertFalse(self.sent)

    def test_pose_target_is_rejected_by_original_joint_gate(self):
        gate = ArmCommandGate(calibration_verified=True)
        gate.connected = True
        gate.receive_feedback(self.gate.feedback)
        self.assertTrue(gate.submit((.01, 0., 0., 0., 0., 0.), 10.14, 10.))
        job = gate.plan_job(10.)
        self.assertIsInstance(job.previous, tuple)
        self.assertFalse(gate.accept_plan(job, pose(.0002), 10.001))
        self.assertIsNone(gate.transmit(10.002, self.send))
        self.assertFalse(self.sent)

    def test_pose_speed_limit_is_checked_at_accept(self):
        job = self.job()
        self.assertFalse(self.gate.accept_plan(job, pose(SPEED.linear*.02+.00002), 10.001))
        self.assertIn('rate', self.gate.fault)
        self.assertIsNone(self.gate.pending)

    def test_unchanged_twist_refresh_preserves_current_job_but_new_direction_drops_it(self):
        job = self.job()
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.15, 10.001))
        self.assertTrue(self.gate.accept_plan(job, pose(.0002), 10.002))
        self.assertTrue(self.gate.submit((-.01, 0., 0., 0., 0., 0.), 10.15, 10.003))
        self.assertIsNone(self.gate.pending)
        self.assertFalse(self.gate.accept_plan(job, pose(.0002), 10.004))
        self.assertIsNone(self.gate.transmit(10.005, self.send))

    def test_zero_invalidates_pending_and_inflight_pose_and_stop_has_priority(self):
        self.move()
        pending = self.gate.plan_job(10.003)
        self.assertTrue(self.gate.accept_plan(pending, pose(.0004), 10.004))
        self.assertTrue(self.gate.submit(ZERO, 10.15, 10.005))
        self.assertIsNone(self.gate.previous)
        self.assertIsNone(self.gate.pending)
        self.assertFalse(self.gate.accept_plan(pending, pose(.0004), 10.006))
        # STOP is allowed before the next 20 ms motion slot.
        self.assertEqual(self.gate.transmit(10.007, self.send), 'stop')
        self.assertEqual(self.sent, [self.sent[0], STOP_FRAME])
        self.assertFalse(self.gate.stop_complete(10.008))

    def test_stop_ack_requires_new_feedback_and_restarts_from_measured_pose(self):
        self.move()
        self.gate.request_stop()
        self.assertEqual(self.gate.transmit(10.01, self.send), 'stop')
        self.assertTrue(self.gate.receive_stop_reply({'command':'set_arm_stop', 'arm_stop':True}, 10.011))
        self.assertFalse(self.gate.stop_complete(10.012))
        self.assertFalse(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.15, 10.012))
        self.feedback(10.013, q0=.12)
        self.assertTrue(self.gate.stop_complete(10.014))
        self.assertIsNone(self.gate.previous)
        self.assertIsNone(self.gate.plan_job(10.014))
        restart = self.job(10.015, q0=.12)
        self.assertEqual(restart.previous, pose(.012))
        self.assertEqual(restart.dt, .02)

    def test_no_duplicate_send_and_twenty_millisecond_period_remain(self):
        old = self.move()
        self.assertFalse(self.gate.accept_plan(old, pose(.0002), 10.003))
        pending = self.gate.plan_job(10.004)
        self.assertTrue(self.gate.accept_plan(pending, pose(.0004), 10.005))
        self.assertIsNone(self.gate.transmit(10.010, self.send))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.gate.transmit(10.023, self.send), 'motion')
        self.assertIsNone(self.gate.transmit(10.024, self.send))
        self.assertEqual(len(self.sent), 2)

    def test_latest_feedback_pose_is_rechecked_before_actual_write(self):
        self.move()
        pending = self.job(10.025)
        self.assertTrue(self.gate.accept_plan(pending, pose(.0004), 10.026))
        self.feedback(10.027, q0=-(POSITION_LEAD-.0001)/.1)
        self.assertIsNone(self.gate.transmit(10.028, self.send))
        self.assertIsNone(self.gate.pending)
        self.assertIsNotNone(self.gate.tracking_since)
        self.assertIsNone(self.gate.fault)
        self.assertEqual(len(self.sent), 1)
        self.assertGreater(self.gate.tracking_reference, 1.)
        fresh = self.job(10.050)
        self.assertTrue(self.gate.accept_plan(fresh, pose(.0004), 10.051))
        self.assertEqual(self.gate.transmit(10.052, self.send), 'motion')

    def test_pose_tracking_stall_stops_with_pose_units_and_requires_neutral(self):
        self.move()
        lag = -(POSITION_LEAD-.0001)/.1
        pending = self.job(10.025, q0=lag)
        self.assertFalse(self.gate.accept_plan(pending, pose(.0004), 10.026))
        for index in range(1, 24):
            now = 10.026+index*.05
            self.feedback(now, q0=lag)
            self.gate.submit((.01, 0., 0., 0., 0., 0.), now+.14, now)
            self.gate.poll(now)
            if self.gate.motion_blocked or self.gate.fault:
                break
            pending = self.gate.plan_job(now)
            if pending is not None:
                self.gate.defer_tracking(pending, now+.001)
        self.assertEqual(self.gate.tracking_stall_count, 1)
        self.assertIn('pose_lead_ratio', self.gate.last_tracking_stall)
        self.assertNotIn('lead_rad', self.gate.last_tracking_stall)
        self.assertTrue(self.gate.motion_blocked or self.gate.fault)
        self.assertEqual(self.gate.transmit(now+.002, self.send), 'stop')
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[-1], STOP_FRAME)

    def test_pose_divergence_stops_without_treating_meters_as_joint_radians(self):
        self.move()
        lag = -POSITION_LEAD*1.6/.1
        pending = self.job(10.025, q0=lag)
        self.assertFalse(self.gate.accept_plan(pending, pose(.0004), 10.026))
        self.assertIsNotNone(self.gate.fault)
        self.assertEqual(self.gate.transmit(10.027, self.send), 'stop')

    def test_lease_expiry_discards_pending_pose_and_cannot_replay_after_ack(self):
        self.move()
        self.feedback(10.10)
        self.gate.poll(10.10)
        pending = self.gate.plan_job(10.11)
        self.assertTrue(self.gate.accept_plan(pending, pose(.0004), 10.111))
        self.feedback(10.141)
        self.assertEqual(self.gate.transmit(10.141, self.send), 'stop')
        self.assertFalse(self.gate.accept_plan(pending, pose(.0004), 10.142))
        self.assertTrue(self.gate.receive_stop_reply({'command':'set_arm_stop', 'arm_stop':True}, 10.143))
        self.feedback(10.144)
        self.assertIsNone(self.gate.plan_job(10.145))
        self.assertEqual(len(self.sent), 2)

    def test_expired_plan_and_missing_feedback_do_not_send_pose(self):
        job = self.job()
        self.feedback(10.061)
        self.assertFalse(self.gate.accept_plan(job, pose(.0002), 10.061))
        self.assertIsNone(self.gate.transmit(10.062, self.send))
        self.assertFalse(self.sent)
        self.setUp()
        self.move()
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.24, 10.10))
        self.gate.poll(10.10)
        self.assertEqual(self.gate.transmit(10.151, self.send), 'stop')
        self.assertIsNotNone(self.gate.fault)

    def test_actual_joint_limits_and_errors_still_block_pose_output(self):
        self.gate.position_blocker = lambda q: 'actual joint out of range' if q[0] > .1 else None
        self.move()
        self.feedback(10.025, q0=.2)
        self.assertEqual(self.gate.health(10.025), 'actual joint out of range')
        self.assertEqual(self.gate.transmit(10.026, self.send), 'stop')
        self.assertEqual(self.gate.fault, 'actual joint out of range')
        self.setUp()
        self.feedback(10., error=32, enabled=False)
        self.assertFalse(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.14, 10.))
        self.assertIsNone(self.gate.plan_job(10.))

    def test_partial_pose_write_disconnects_and_reconnect_cannot_resume(self):
        job = self.job()
        self.assertTrue(self.gate.accept_plan(job, pose(.0002), 10.001))
        self.assertIsNone(self.gate.transmit(10.002, lambda frame: 5))
        self.assertFalse(self.gate.connected)
        self.assertTrue(self.gate.moving)
        self.gate.transport_reconnected()
        self.assertIsNone(self.gate.previous)
        self.assertIsNone(self.gate.pending)
        self.assertFalse(any(self.gate.twist))
        self.assertIsNone(self.gate.feedback)
        self.assertIsNotNone(self.gate.fault)
        self.feedback(10.01, q0=.2)
        self.assertFalse(self.gate.accept_plan(job, pose(.0002), 10.011))
        self.assertEqual(self.gate.transmit(10.012, self.send), 'stop')
        self.assertTrue(self.gate.receive_stop_reply({'command':'set_arm_stop', 'arm_stop':True}, 10.013))
        self.feedback(10.014, q0=.2)
        self.assertIsNone(self.gate.plan_job(10.015))
        self.assertTrue(self.gate.acknowledge_fault(10.016))
        self.assertIsNone(self.gate.plan_job(10.017))
        self.assertEqual(self.sent, [STOP_FRAME])

    def test_stop_ack_timeout_is_not_reported_as_stopped(self):
        self.move()
        self.gate.request_stop()
        self.assertEqual(self.gate.transmit(10.01, self.send), 'stop')
        for now in (10.10, 10.20, 10.32):
            self.feedback(now)
            self.gate.poll(now)
        self.assertIsNotNone(self.gate.fault)
        self.assertFalse(self.gate.stop_complete(10.32))
        self.assertFalse(self.gate.acknowledge_fault(10.32))


if __name__ == '__main__':
    unittest.main()
