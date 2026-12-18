import copy
import json
import math
import unittest

from realman_state import decode_feedback, joint_frame


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.packet = {
            "state": "realtime_arm_joint_state", "err": [0],
            "joint_status": {
                "joint_position": [156, 77927, -175344, 8923, -34536, -13],
                "joint_en_flag": [1, 1, 1, 1, 1, 0],
                "joint_err_code": [0, 0, 0, 0, 0, 32768],
            },
        }

    def test_system_zero_does_not_hide_joint_error(self):
        state = decode_feedback(self.packet, 10.)
        self.assertIn("J6=32768", state.blocker(10.1))
        self.assertFalse(state.enabled[5])
        self.assertAlmostEqual(state.joints[1], math.radians(77.927))

    def test_disabled_joint_remains_blocked_after_error_cleared(self):
        self.packet["joint_status"]["joint_err_code"][5] = 0
        self.assertIn("未使能：6", decode_feedback(self.packet, 10.).blocker(10.1))

    def test_healthy_feedback_still_requires_fresh_timestamp(self):
        self.packet["joint_status"]["joint_err_code"][5] = 0
        self.packet["joint_status"]["joint_en_flag"][5] = 1
        state = decode_feedback(self.packet, 10.)
        self.assertIsNone(state.blocker(10.1))
        for now in (9., 10.2, float("nan")):
            self.assertIsNotNone(state.blocker(now))

    def test_malformed_feedback_rejected(self):
        for key, value in (("joint_position", [0]*5),
                           ("joint_position", [True]*6),
                           ("joint_en_flag", [2]*6),
                           ("joint_err_code", [-1]*6)):
            packet = copy.deepcopy(self.packet)
            packet["joint_status"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                decode_feedback(packet, 10.)


class FrameTests(unittest.TestCase):
    def test_units_and_framing(self):
        target = [math.radians(.1)]*6
        frame = joint_frame(target, [0.]*6, [0.]*6, .02)
        self.assertTrue(frame.endswith(b"\r\n"))
        parsed = json.loads(frame)
        self.assertEqual(parsed["joint"], [100]*6)
        self.assertFalse(parsed["follow"])

    def test_lagging_feedback_does_not_allow_target_runaway(self):
        with self.assertRaises(ValueError):
            joint_frame([.026]*6, [0.]*6, [.026]*6, .02)

    def test_velocity_and_interval_guards(self):
        with self.assertRaises(ValueError):
            joint_frame([.004]*6, [0.]*6, [0.]*6, .02)
        for dt in (0, -.01, .1, float("nan")):
            with self.subTest(dt=dt), self.assertRaises(ValueError):
                joint_frame([0.]*6, [0.]*6, [0.]*6, dt)

    def test_nonfinite_target_rejected(self):
        with self.assertRaises(ValueError):
            joint_frame([float("nan")]*6, [0.]*6, [0.]*6, .02)

    def test_quantization_must_not_cross_rate_bound(self):
        # .003 rad is exactly the nominal cap, but rounds upwards in millidegrees.
        with self.assertRaises(ValueError):
            joint_frame([.003]*6, [0.]*6, [0.]*6, .02)


if __name__ == "__main__":
    unittest.main()
