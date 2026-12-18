"""Native speed decoding and receive timestamps; fake payloads, no robot IO."""
import json
import math
import unittest
from unittest.mock import patch

from realman_state import ArmFeedback, decode_feedback
from realman_feedback_backend import FeedbackPreviewBackend


MISSING = object()


def packet(speed=MISSING):
    status = dict(joint_position=[1000, -2000, 3000, -4000, 5000, -6000],
                  joint_en_flag=[1]*6, joint_err_code=[0]*6)
    if speed is not MISSING:
        status['joint_speed'] = speed
    return dict(state='realtime_arm_joint_state', err=[0], joint_status=status)


class StowDeviceSpeedTests(unittest.TestCase):
    def test_old_positional_construction_and_missing_speed_remain_unknown(self):
        direct = ArmFeedback(10., (0.,)*6, (True,)*6, (0,)*6, (0,))
        self.assertIsNone(direct.joint_speed_deg_s)
        self.assertIsNone(direct.joint_speed_raw)
        feedback = decode_feedback(packet(), 10.)
        self.assertEqual(feedback.at, 10.)
        self.assertIsNone(feedback.joint_speed_deg_s)
        self.assertIsNone(feedback.joint_speed_raw)
        self.assertIsNone(feedback.blocker(10.01))
        receiver = FeedbackPreviewBackend()
        with patch('realman_feedback_backend.emit') as emit:
            self.assertTrue(receiver.ingest(json.dumps(packet()), receiver.peer, 10., 10.01))
        event = emit.call_args.kwargs
        self.assertIsNone(event['joint_speed_raw'])
        self.assertIsNone(event['joint_speed_deg_s'])
        self.assertIsNone(event['joint_speed_source'])

    def test_signed_native_units_and_raw_position_are_preserved(self):
        raw = [0, 1, -1, 12345, -18000, 22500]
        source = packet(raw)
        before = json.dumps(source)
        feedback = decode_feedback(source, 12.345)
        self.assertEqual(feedback.joint_speed_raw, tuple(raw))
        self.assertEqual(feedback.joint_speed_deg_s, (0., .01, -.01, 123.45, -180., 225.))
        self.assertEqual(feedback.joints, tuple(math.radians(v) for v in (1, -2, 3, -4, 5, -6)))
        self.assertEqual(feedback.enabled, (True,)*6)
        self.assertEqual(feedback.joint_errors, (0,)*6)
        self.assertEqual(feedback.system_errors, (0,))
        self.assertEqual(feedback.at, 12.345)
        self.assertEqual(json.dumps(source), before)
        raw[0] = 999
        self.assertEqual(feedback.joint_speed_raw[0], 0)  # No alias of mutable payload.

    def test_bad_speed_is_rejected_and_invalidates_previous_valid_feedback(self):
        bad_values = [None, {}, '0', [], [0]*5, [0]*7, [True]+[0]*5,
                      [1.0]+[0]*5, ['1']+[0]*5, [None]+[0]*5,
                      [float('nan')]+[0]*5, [float('inf')]+[0]*5, [10**400]+[0]*5]
        for speed in bad_values:
            with self.subTest(speed_type=type(speed).__name__, value=str(speed)[:40]):
                with self.assertRaises(ValueError):
                    decode_feedback(packet(speed), 10.)
                receiver = FeedbackPreviewBackend()
                with patch('realman_feedback_backend.emit') as emit:
                    self.assertTrue(receiver.ingest(json.dumps(packet([0]*6)), receiver.peer, 10., 10.01))
                    emit.reset_mock()
                    self.assertFalse(receiver.ingest(json.dumps(packet(speed)), receiver.peer, 10.02, 10.03))
                    self.assertIsNone(receiver.read_feedback()[0])
                    self.assertIsNotNone(receiver.read_feedback()[1])
                    emit.assert_not_called()
        # Decoder accepts actual JSON arrays only, not an arbitrary Python tuple.
        with self.assertRaises(ValueError):
            decode_feedback(packet((0,)*6), 10.)

    def test_native_speed_does_not_replace_kernel_time_or_old_event_fields(self):
        receiver = FeedbackPreviewBackend()
        raw = [10000, -20000, 300, 0, 1, -1]
        kernel_ns = 1796800000000000000
        with patch('realman_feedback_backend.emit') as emit:
            self.assertTrue(receiver.ingest(json.dumps(packet(raw)), receiver.peer,
                                            received_at=10., now=10.14, kernel_ns=kernel_ns))
        feedback, fault = receiver.read_feedback()
        self.assertIsNone(fault)
        self.assertEqual(feedback.at, 10.)
        self.assertIsNone(feedback.blocker(10.14))
        self.assertIsNotNone(feedback.blocker(10.151))
        self.assertEqual(emit.call_args.args, ('arm_feedback',))
        event = emit.call_args.kwargs
        self.assertEqual(event['q'], feedback.joints)
        self.assertEqual(event['enabled'], feedback.enabled)
        self.assertEqual(event['errors'], feedback.joint_errors)
        self.assertEqual(event['system_errors'], feedback.system_errors)
        self.assertEqual(event['kernel_realtime_ns'], kernel_ns)
        self.assertEqual(event['rx_mono_ns'], 10_000_000_000)
        self.assertEqual(event['read_mono_ns'], int(10.14*1e9))
        self.assertEqual(event['joint_speed_raw'], tuple(raw))
        self.assertEqual(event['joint_speed_deg_s'], (100., -200., 3., 0., .01, -.01))
        self.assertEqual(event['joint_speed_source'], 'controller_udp_gen3_0.01_deg_s')

    def test_native_speed_does_not_make_stale_future_or_wrong_peer_data_fresh(self):
        for speed in (MISSING, [0]*6):
            for received_at in (9.849, 10.001):
                with self.subTest(speed_present=speed is not MISSING, received_at=received_at):
                    receiver = FeedbackPreviewBackend()
                    with patch('realman_feedback_backend.emit') as emit:
                        self.assertFalse(receiver.ingest(json.dumps(packet(speed)), receiver.peer,
                                                         received_at, 10.))
                        self.assertIsNone(receiver.read_feedback()[0])
                        self.assertIsNotNone(receiver.read_feedback()[1])
                        emit.assert_not_called()
        receiver = FeedbackPreviewBackend()
        with patch('realman_feedback_backend.emit') as emit:
            self.assertTrue(receiver.ingest(json.dumps(packet([10]*6)), receiver.peer, 10., 10.01))
            previous = receiver.read_feedback()
            emit.reset_mock()
            self.assertFalse(receiver.ingest(json.dumps(packet([0]*6)), '203.0.113.1', 10.02, 10.03))
            self.assertEqual(receiver.read_feedback(), previous)
            emit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
