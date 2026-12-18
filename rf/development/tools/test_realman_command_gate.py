import json
import unittest

from realman_command_gate import ArmCommandGate, STOP_FRAME
from realman_state import ArmFeedback
from realman_teleop import ZERO


class GateTests(unittest.TestCase):
    def test_reconnected_transport_rejects_old_stop_and_waits_for_new_feedback(self):
        self.move()
        self.gate.stop_ack_at = 9.
        self.gate.transport_reconnected()
        self.assertFalse(self.gate.stop_complete(10.003))
        self.assertIsNone(self.gate.feedback)
        reply = dict(command='set_arm_stop', arm_stop=True)
        self.assertFalse(self.gate.receive_stop_reply(reply, 10.004))
        self.assertEqual(self.gate.transmit(10.005, self.send), 'stop')
        self.feedback(10.006)
        self.assertTrue(self.gate.receive_stop_reply(reply, 10.007))
        self.assertFalse(self.gate.stop_complete(10.008))
        self.feedback(10.009)
        self.assertTrue(self.gate.stop_complete(10.01))
        self.assertIsNotNone(self.gate.fault)
        self.assertTrue(self.gate.acknowledge_fault(10.01))
        self.assertEqual(self.gate.twist, ZERO)

    def setUp(self):
        self.gate = ArmCommandGate(calibration_verified=True)
        self.gate.connected = True
        self.feedback(10.)
        self.sent = []

    def feedback(self, at, q=(0.,)*6, error=0, enabled=True):
        self.gate.receive_feedback(ArmFeedback(at, q, (True,)*5+(enabled,), (0,)*5+(error,), (0,)))

    def send(self, frame):
        self.sent.append(frame)
        return len(frame)

    def job(self, now=10.):
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), now+.15, now))
        job = self.gate.plan_job(now)
        self.assertIsNotNone(job)
        return job

    def move(self):
        job = self.job()
        self.assertTrue(self.gate.accept_plan(job, (.001,)*6, 10.001))
        self.assertEqual(self.gate.transmit(10.002, self.send), "motion")

    def test_startup_never_sends_motion_or_stop(self):
        self.gate.transmit(10., self.send)
        self.assertEqual(self.sent, [])

    def test_calibration_not_verified_is_not_overridden_by_healthy_feedback(self):
        self.gate.calibration_verified = False
        self.assertFalse(self.gate.submit((.01,)*3+(0.,)*3, 10.1, 10.))
        self.assertIsNone(self.gate.plan_job(10.))
        self.assertFalse(self.gate.acknowledge_fault(10.))

    def test_joint_fault_blocks_initial_motion(self):
        self.feedback(10., error=32768, enabled=False)
        self.assertFalse(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.1, 10.))
        self.assertIsNone(self.gate.plan_job(10.))

    def test_stop_discards_inflight_planning_result(self):
        job = self.job()
        self.gate.request_stop()
        self.assertFalse(self.gate.accept_plan(job, (.001,)*6, 10.001))
        self.gate.transmit(10.002, self.send)
        self.assertEqual(self.sent, [])

    def test_new_input_invalidates_old_plan(self):
        job = self.job()
        self.gate.submit((0., .01, 0., 0., 0., 0.), 10.11, 10.01)
        self.assertFalse(self.gate.accept_plan(job, (.001,)*6, 10.02))

    def test_identical_live_input_keeps_inflight_plan_but_not_expired_plan(self):
        job = self.job()
        self.gate.submit(job.twist, 10.16, 10.01)
        self.assertTrue(self.gate.accept_plan(job, (.001,)*6, 10.02))
        self.assertIsNone(self.gate.transmit(10.07, self.send))
        self.assertEqual(self.sent, [])

    def test_plan_ahead_but_do_not_transmit_ahead_of_rate_slot(self):
        self.move()
        job = self.gate.plan_job(10.003)
        self.assertIsNotNone(job)
        self.assertTrue(self.gate.accept_plan(job, (.002,)*6, 10.005))
        self.assertIsNone(self.gate.transmit(10.006, self.send))
        self.assertEqual(self.gate.transmit(10.023, self.send), 'motion')
        self.assertEqual(len(self.sent), 2)

    def wait_tracking(self, until, recover=False):
        # Repeat completed blocked plans with fresh input and feedback. Never
        # send additional targets merely to keep a watchdog alive.
        at = 10.03
        while at < until:
            self.feedback(at, q=(.0008,)*6 if recover else (0.,)*6)
            self.gate.submit((.01, 0., 0., 0., 0., 0.), at+.14, at)
            self.gate.poll(at)
            job = self.gate.plan_job(at)
            if job is not None:
                self.gate.defer_tracking(job, at+.001)
            at += .025

    def test_tracking_wait_resumes_without_operator_rearm(self):
        self.move()
        self.wait_tracking(10.4)
        self.assertIsNone(self.gate.fault)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNotNone(self.gate.tracking_since)
        self.feedback(10.42, q=(.001,)*6)
        self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.56, 10.42)
        job = self.gate.plan_job(10.42)
        self.assertTrue(self.gate.accept_plan(job, (.002,)*6, 10.421))
        self.assertEqual(self.gate.transmit(10.422, self.send), 'motion')
        self.assertIsNone(self.gate.tracking_since)

    def test_tracking_stuck_despite_fresh_packets_still_stops(self):
        self.move()
        self.wait_tracking(11.15)
        self.assertIn('持续未跟上', self.gate.fault)
        self.gate.transmit(11.15, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)

    def test_tracking_wait_cannot_mask_dead_planner(self):
        self.move()
        self.wait_tracking(10.1)
        for at in (10.15, 10.2, 10.25):
            self.feedback(at)
            self.gate.submit((.01, 0., 0., 0., 0., 0.), at+.14, at)
            self.gate.transmit(at, self.send)
        self.assertIn('规划输出超时', self.gate.fault)
        self.assertEqual(self.sent[-1], STOP_FRAME)

    def test_tracking_wait_stop_discards_deferred_job(self):
        self.move()
        job = self.gate.plan_job(10.03)
        self.gate.request_stop()
        self.assertFalse(self.gate.defer_tracking(job, 10.031))
        self.assertIsNone(self.gate.tracking_since)
        self.gate.transmit(10.032, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)

    def test_tracking_wait_does_not_extend_expired_input(self):
        self.move()
        job = self.gate.plan_job(10.03)
        self.assertTrue(self.gate.defer_tracking(job, 10.031))
        self.feedback(10.16)
        self.gate.transmit(10.16, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)

    def test_stop_between_planning_and_transmit_discards_pending_motion(self):
        job = self.job()
        self.gate.accept_plan(job, (.001,)*6, 10.001)
        self.gate.request_stop()
        self.gate.transmit(10.002, self.send)
        self.assertEqual(self.sent, [])

    def test_expired_plan_not_sent_even_if_input_lease_still_valid(self):
        job = self.job()
        self.gate.accept_plan(job, (.001,)*6, 10.001)
        self.gate.transmit(10.061, self.send)
        self.assertEqual(self.sent, [])

    def test_stale_feedback_at_send_discards_previously_valid_plan(self):
        self.feedback(9.87)
        job = self.job()
        self.gate.accept_plan(job, (.001,)*6, 10.001)
        self.gate.transmit(10.03, self.send)
        self.assertEqual(self.sent, [])
        self.assertIsNotNone(self.gate.fault)

    def test_new_measured_position_checked_at_final_write(self):
        job = self.job()
        self.gate.accept_plan(job, (.001,)*6, 10.001)
        self.feedback(10.002, q=(-.06,)*6)
        self.gate.transmit(10.003, self.send)
        self.assertEqual(self.sent, [])
        self.assertIsNotNone(self.gate.fault)

    def test_lead_change_at_final_write_waits_instead_of_latching(self):
        self.move()
        job = self.gate.plan_job(10.004)
        self.assertTrue(self.gate.accept_plan(job, (.002,)*6, 10.005))
        self.feedback(10.022, q=(-.0235,)*6)
        self.assertIsNone(self.gate.transmit(10.023, self.send))
        self.assertIsNone(self.gate.fault)
        self.assertIsNone(self.gate.pending)
        self.assertIsNotNone(self.gate.tracking_since)
        self.assertEqual(len(self.sent), 1)

    def test_lead_change_at_accept_waits_and_old_target_is_not_replayed(self):
        self.move()
        job = self.gate.plan_job(10.004)
        self.feedback(10.005, q=(-.025,)*6)
        self.assertFalse(self.gate.accept_plan(job, (.002,)*6, 10.006))
        self.assertIsNone(self.gate.fault)
        self.assertIsNone(self.gate.pending)
        self.assertIsNotNone(self.gate.tracking_since)

    def test_infeasible_direction_requires_stop_ack_and_neutral_not_manual_rearm(self):
        self.move()
        job = self.gate.plan_job(10.004)
        self.assertTrue(self.gate.block_direction(job, 10.005))
        self.assertIsNone(self.gate.fault)
        self.assertIsNotNone(self.gate.motion_blocked)
        self.gate.transmit(10.006, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)
        self.gate.submit(ZERO,10.15,10.007)
        self.assertIsNotNone(self.gate.motion_blocked)
        self.gate.receive_stop_reply({'command':'set_arm_stop','arm_stop':True},10.008)
        self.feedback(10.009)
        self.assertFalse(self.gate.submit((-.01,0,0,0,0,0),10.15,10.01))
        self.gate.submit(ZERO,10.15,10.011)
        self.assertIsNone(self.gate.motion_blocked)
        self.assertTrue(self.gate.submit((-.01,0,0,0,0,0),10.15,10.012))
        self.assertIsNotNone(self.gate.plan_job(10.013))

    def test_canceled_job_cannot_block_new_direction(self):
        job=self.job()
        self.gate.submit((-.01,0,0,0,0,0),10.15,10.01)
        self.assertFalse(self.gate.block_direction(job,10.011))
        self.assertIsNone(self.gate.motion_blocked)

    def test_no_duplicate_send_of_same_plan(self):
        self.move()
        self.gate.transmit(10.003, self.send)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(json.loads(self.sent[0])["command"], "movej_canfd")

    def test_old_plan_cannot_be_replayed_after_successful_send(self):
        job = self.job()
        self.gate.accept_plan(job, (.001,)*6, 10.001)
        self.gate.transmit(10.002, self.send)
        self.assertFalse(self.gate.accept_plan(job, (.001,)*6, 10.003))

    def test_expired_input_sends_stop_without_more_motion(self):
        self.move()
        self.feedback(10.16)
        self.gate.transmit(10.16, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)
        self.assertFalse(self.gate.stop_complete(10.16))

    def test_zero_twist_stops_then_requires_post_ack_feedback(self):
        self.move()
        self.gate.submit(ZERO, 10.12, 10.02)
        self.gate.transmit(10.021, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)
        reply = {"command": "set_arm_stop", "arm_stop": True}
        self.assertTrue(self.gate.receive_stop_reply(reply, 10.022))
        self.assertFalse(self.gate.stop_complete(10.023))
        self.assertFalse(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.12, 10.023))
        self.feedback(10.024)
        self.assertTrue(self.gate.stop_complete(10.025))
        self.assertTrue(self.gate.submit((.01, 0., 0., 0., 0., 0.), 10.12, 10.026))

    def test_unrelated_or_unsolicited_stop_reply_not_accepted(self):
        reply = {"command": "set_arm_stop", "arm_stop": True}
        self.assertFalse(self.gate.receive_stop_reply(reply, 10.))
        self.move()
        self.gate.request_stop()
        self.gate.transmit(10.01, self.send)
        self.assertFalse(self.gate.receive_stop_reply({"arm_stop": True}, 10.02))
        self.assertFalse(self.gate.stop_complete(10.02))

    def test_stop_timeout_is_not_silently_cleared(self):
        self.move()
        self.gate.request_stop()
        self.gate.transmit(10.01, self.send)
        for at in (10.1, 10.2, 10.32):
            self.feedback(at)
            self.gate.poll(at)
        self.assertIn("停止应答超时", self.gate.fault)
        self.assertFalse(self.gate.stop_complete(10.32))
        self.assertFalse(self.gate.acknowledge_fault(10.32))

    def test_failed_or_partial_write_requires_transport_close_and_no_replay(self):
        for failure in ("partial", "exception"):
            self.setUp()
            job = self.job()
            self.gate.accept_plan(job, (.001,)*6, 10.001)
            def write(frame):
                if failure == "exception":
                    raise BlockingIOError()
                return 5
            self.gate.transmit(10.002, write)
            self.assertFalse(self.gate.connected)
            self.assertFalse(self.gate.stop_complete(10.003))
            self.gate.transmit(10.004, self.send)
            self.assertEqual(self.sent, [])

    def test_watchdog_stall_stops_even_with_extended_input_and_fresh_feedback(self):
        self.move()
        self.gate.until = 11.
        self.feedback(10.3)
        self.gate.transmit(10.3, self.send)
        self.assertEqual(self.sent[-1], STOP_FRAME)
        self.assertIn("发送线程超时", self.gate.fault)

    def test_fault_recovery_does_not_restore_old_input(self):
        self.move()
        self.gate.fail("test fault")
        self.gate.transmit(10.01, self.send)
        self.gate.receive_stop_reply({"command": "set_arm_stop", "arm_stop": True}, 10.02)
        self.feedback(10.03)
        self.assertIsNotNone(self.gate.fault)
        self.assertTrue(self.gate.acknowledge_fault(10.04))
        self.assertIsNone(self.gate.plan_job(10.05))


if __name__ == "__main__":
    unittest.main()
