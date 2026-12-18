import json
import unittest

from realman_feedback_backend import FeedbackPreviewBackend
from realman_teleop import ZERO


def packet(error=0, enabled=1):
    return json.dumps(dict(state="realtime_arm_joint_state", err=[0], joint_status=dict(
        joint_position=[0]*6, joint_en_flag=[1]*5+[enabled],
        joint_err_code=[0]*5+[error]))).encode()


class FeedbackBackendTests(unittest.TestCase):
    def setUp(self):
        self.backend = FeedbackPreviewBackend()

    def test_no_feedback_is_not_ready(self):
        self.assertFalse(self.backend.snapshot(1.)["ready"])

    def test_real_joint_fault_blocks_even_when_system_error_zero(self):
        self.backend.ingest(packet(32768, 0), "192.168.1.18", 10., 10.01)
        self.backend.submit((.01, 0., 0., 0., 0., 0.), 10.2)
        state = self.backend.snapshot(10.02)
        self.assertFalse(state["ready"])
        self.assertIn("J6=32768", state["fault"])
        self.assertEqual(state["twist"], list(ZERO))
        self.assertEqual(state["joint_enabled"], [True]*5+[False])

    def test_wrong_source_cannot_replace_authoritative_feedback(self):
        self.backend.ingest(packet(32768, 0), "192.168.1.18", 10., 10.)
        self.assertFalse(self.backend.ingest(packet(), "192.168.1.19", 10.01, 10.01))
        self.assertIn("J6=32768", self.backend.snapshot(10.02)["fault"])

    def test_backlogged_and_future_frames_are_rejected(self):
        for at in (9., 10.1):
            self.assertFalse(self.backend.ingest(packet(), "192.168.1.18", at, 10.))
            self.assertFalse(self.backend.snapshot(10.)["ready"])

    def test_disconnect_expires_feedback_and_output(self):
        self.backend.ingest(packet(), "192.168.1.18", 10., 10.)
        self.backend.submit((.01, 0., 0., 0., 0., 0.), 10.5)
        self.assertTrue(self.backend.snapshot(10.01)["ready"])
        state = self.backend.snapshot(10.2)
        self.assertFalse(state["ready"])
        self.assertEqual(state["twist"], list(ZERO))

    def test_valid_input_recovers_feedback_not_old_output(self):
        self.backend.ingest(packet(), "192.168.1.18", 10., 10.)
        self.backend.submit((.01, 0., 0., 0., 0., 0.), 10.5)
        self.backend.snapshot(10.2)
        self.backend.ingest(packet(), "192.168.1.18", 10.21, 10.21)
        self.assertEqual(self.backend.snapshot(10.22)["twist"], list(ZERO))

    def test_malformed_authoritative_packet_invalidates_previous_state(self):
        self.backend.ingest(packet(), "192.168.1.18", 10., 10.)
        self.backend.ingest(b"{}", "192.168.1.18", 10.01, 10.01)
        self.assertFalse(self.backend.snapshot(10.02)["ready"])


if __name__ == "__main__":
    unittest.main()
