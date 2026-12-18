"""Deterministic planner deadline recovery; no threads, sockets or hardware."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback
from realman_tracking import PlanningDeadlineExpired


class PlanningDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.backend = RealmanMotionBackend(None, calibration_verified=True, feedback=object())
        self.gate = self.backend.gate
        self.gate.connected = True
        self.sent = []
        self.refresh(10.)

    def refresh(self, now):
        self.gate.receive_feedback(ArmFeedback(now, (0.,)*6, (True,)*6, (0,)*6, (0,)))
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), now+.14, now))

    def send(self, frame):
        self.sent.append(json.loads(frame))
        return len(frame)

    def start_motion(self):
        job = self.gate.plan_job(10.)
        self.assertTrue(self.gate.accept_plan(job, (.0001,)*6, 10.001))
        self.assertEqual(self.gate.transmit(10.002, self.send), "motion")

    def report(self, job, now, exc=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch(
                "realman_motion_backend.time.monotonic", return_value=now):
            self.backend._handle_plan_exception(job, exc or PlanningDeadlineExpired(
                "cartesian planning deadline expired"))
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_one_expired_plan_recovers_from_fresh_job_without_replay(self):
        self.start_motion()
        old_job = self.gate.plan_job(10.025)
        self.refresh(10.086)
        activity = self.gate.last_plan_activity
        events = self.report(old_job, 10.086)
        self.assertEqual(events[0]["event"], "arm_plan_expired")
        self.assertIsNone(self.gate.fault)
        self.assertIsNone(self.gate.pending)
        self.assertEqual(self.gate.command_count, 1)
        self.assertEqual(self.gate.last_send, 10.002)
        self.assertEqual(self.gate.last_plan_activity, activity)
        new_job = self.gate.plan_job(10.087)
        self.assertGreater(new_job.number, old_job.number)
        self.assertFalse(self.gate.accept_plan(old_job, (.0002,)*6, 10.088))
        self.assertTrue(self.gate.accept_plan(new_job, (.0002,)*6, 10.088))
        self.assertEqual(self.gate.transmit(10.089, self.send), "motion")
        self.assertEqual(self.gate.command_count, 2)

    def test_repeated_expiration_still_stops_after_150ms_without_output(self):
        self.start_motion()
        first = self.gate.plan_job(10.025)
        self.refresh(10.086)
        self.report(first, 10.086)
        self.gate.poll(10.086)  # I/O remains responsive throughout the stall.
        second = self.gate.plan_job(10.09)
        self.refresh(10.153)
        self.report(second, 10.153)
        self.assertEqual(self.gate.fault, "机械臂规划输出超时")
        self.assertEqual(self.gate.last_send, 10.002)
        self.assertEqual(self.gate.last_plan_activity, 10.002)
        self.assertEqual(self.gate.transmit(10.153, self.send), "stop")
        self.assertEqual([frame["command"] for frame in self.sent],
                         ["movej_canfd", "set_arm_stop"])

    def test_other_timeout_error_is_not_treated_as_expired_calculation(self):
        job = self.gate.plan_job(10.)
        self.refresh(10.061)
        events = self.report(job, 10.061, TimeoutError("transport or unexpected timeout"))
        self.assertEqual(events[0]["event"], "arm_plan_failure")
        self.assertIn("TimeoutError", self.gate.fault)

    def test_deadline_exception_before_deadline_is_a_failure(self):
        job = self.gate.plan_job(10.)
        self.report(job, 10.01)
        self.assertIn("PlanningDeadlineExpired", self.gate.fault)

    def test_superseded_job_number_does_not_poll_or_fault_current_input(self):
        old_job = self.gate.plan_job(10.)
        new_job = self.gate.plan_job(10.001)
        self.assertEqual(old_job.generation, new_job.generation)
        self.assertEqual(old_job.revision, new_job.revision)
        with patch.object(self.gate, "poll", wraps=self.gate.poll) as poll:
            self.assertEqual(self.report(old_job, 10.2), [])
            poll.assert_not_called()
        self.assertIsNone(self.gate.fault)
        self.assertTrue(any(self.gate.twist))

    def test_canceled_generation_and_sent_revision_cannot_fault_new_input(self):
        old_job = self.gate.plan_job(10.)
        self.gate.request_stop()
        self.refresh(10.01)
        with patch.object(self.gate, "poll", wraps=self.gate.poll) as poll:
            self.assertEqual(self.report(old_job, 10.2), [])
            poll.assert_not_called()
        self.assertIsNone(self.gate.fault)
        current = self.gate.plan_job(10.011)
        self.assertTrue(self.gate.accept_plan(current, (.0001,)*6, 10.012))
        self.assertEqual(self.gate.transmit(10.013, self.send), "motion")
        with patch.object(self.gate, "poll", wraps=self.gate.poll) as poll:
            self.assertEqual(self.report(current, 10.2), [])
            poll.assert_not_called()
        self.assertIsNone(self.gate.fault)


if __name__ == "__main__":
    unittest.main()
