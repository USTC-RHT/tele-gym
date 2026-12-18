"""Regression cases for receive bursts and controller velocity safety."""
import json
import math
import unittest

from realman_state import ArmFeedback
from realman_stow import StowControl


class Config:
    target_mdeg = (10000, 0, 0, 0, 0, 0)
    target = tuple(math.radians(v/1000.) for v in target_mdeg)
    identity = 'test-only'
    scope = 'arm_only'
    warning = 'test-only'

    def check_bounds(self, joints, tolerance=0.):
        if any(not -math.pi <= q <= math.pi for q in joints):
            raise ValueError('outside fixture bounds')


def feedback(at, q=0., speed=0.):
    return ArmFeedback(at, (math.radians(q), 0., 0., 0., 0., 0.),
                       (True,)*6, (0,)*6, (),
                       None if speed is None else (speed, 0., 0., 0., 0., 0.))


def moving():
    stow = StowControl(Config())
    first = feedback(10.)
    assert stow.request(10.15, 10., first)[0]
    job = stow.plan_job(first, 10.)
    plan = dict(serial=job['serial'], config_id=stow.config.identity,
                points=(stow.config.target_mdeg,))
    assert stow.accept_plan(job, plan, first, 10.)
    stow.mark_attempt('motion', 10.)
    stow.receive(dict(command='movej', receive_state=True), 10.)
    return stow


class NativeVelocityRegression(unittest.TestCase):
    def test_receive_burst_does_not_imply_overspeed(self):
        stow = moving()
        # A normal 5 ms joint displacement received only 0.2 ms after its
        # predecessor. The old q/rx-dt calculation treated this as overspeed.
        stow.poll(10.005, feedback(10.0002, q=.9, speed=180.), None)
        self.assertEqual(stow.phase, 'MOVING')

    def test_actual_native_overspeed_stops_without_retry(self):
        stow = moving()
        stow.poll(10.005, feedback(10.005, q=.1, speed=400.), None)
        self.assertEqual(stow.failure_code, 'DEVICE_OVERSPEED')
        self.assertTrue(stow.stop_required)
        self.assertFalse(stow.retryable)

    def test_overspeed_takes_priority_over_retryable_motion_timeout(self):
        stow = moving()
        stow.motion_timeout_s = .001
        stow.poll(10.005, feedback(10.005, q=.1, speed=400.), None)
        self.assertEqual(stow.failure_code, 'DEVICE_OVERSPEED')
        self.assertFalse(stow.retryable)

    def test_missing_speed_takes_priority_over_io_delay(self):
        stow = moving()
        stow.last_tick = 9.8
        stow.poll(10.005, feedback(10.005, speed=None), None)
        self.assertEqual(stow.failure_code, 'SPEED_UNAVAILABLE')
        self.assertFalse(stow.retryable)

    def test_missing_native_speed_cannot_start_or_continue(self):
        stow = StowControl(Config())
        self.assertFalse(stow.request(10.15, 10., feedback(10., speed=None))[0])
        stow = moving()
        stow.poll(10.005, feedback(10.005, speed=None), None)
        self.assertEqual(stow.failure_code, 'SPEED_UNAVAILABLE')
        self.assertFalse(stow.retryable)

    def test_wire_uses_80_percent_and_original_goal_once(self):
        stow = StowControl(Config())
        first = feedback(10.)
        self.assertTrue(stow.request(10.15, 10., first)[0])
        job = stow.plan_job(first, 10.)
        stow.accept_plan(job, dict(serial=job['serial'], config_id=Config.identity,
                                  points=(Config.target_mdeg,)), first, 10.)
        kind, frame = stow.next_frame()
        wire = json.loads(frame)
        self.assertEqual(wire['v'], 80)
        self.assertEqual(wire['joint'], list(Config.target_mdeg))
        stow.mark_attempt(kind, 10.)
        self.assertIsNone(stow.next_frame())

    def test_unknown_ack_is_not_retryable(self):
        stow = moving()
        stow.accepted = False
        stow.sent_at = 9.49
        stow.poll(10.005, feedback(10.005), None)
        self.assertEqual(stow.failure_code, 'ACK_UNKNOWN')
        self.assertFalse(stow.retryable)

    def test_accepted_motion_timeout_is_retryable_after_stop(self):
        stow = moving()
        stow.motion_timeout_s = .001
        stow.poll(10.005, feedback(10.005), None)
        self.assertEqual(stow.failure_code, 'MOTION_TIMEOUT')
        self.assertTrue(stow.retryable)
        self.assertTrue(stow.stop_required)


if __name__ == '__main__':
    unittest.main()
