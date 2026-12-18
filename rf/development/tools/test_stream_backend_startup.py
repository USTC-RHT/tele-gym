"""Every action-socket connection is preceded by stream firmware validation."""
import types
import unittest
from unittest.mock import Mock, patch
from realman_motion_backend import RealmanMotionBackend


class StreamStartupTests(unittest.TestCase):
    def backend(self, events):
        planner=types.SimpleNamespace(model_profile=None,
            verify_device_identity=lambda *a: events.append('identity'))
        return RealmanMotionBackend(planner, calibration_verified=True, feedback=object())

    def test_firmware_refusal_prevents_opening_action_transport(self):
        events=[];b=self.backend(events)
        with patch('realman_motion_backend.verify_stream_firmware',side_effect=ValueError('unsupported firmware')) as firmware, \
                patch('realman_motion_backend.verify_device_limits') as limits, \
                patch('realman_motion_backend.socket.socket') as socket:
            with self.assertRaisesRegex(ValueError,'unsupported firmware'):b._open_transport()
        firmware.assert_called_once_with(b.bind,b.peer)
        limits.assert_not_called();socket.assert_not_called()
        self.assertEqual(events,['identity'])
        self.assertIsNone(b._socket)

    def test_every_new_transport_checks_identity_firmware_and_limits_before_connect(self):
        events=[];b=self.backend(events);candidate=Mock()
        candidate.connect.side_effect=lambda *a:events.append('connect')
        with patch('realman_motion_backend.verify_stream_firmware',side_effect=lambda *a:events.append('firmware')) as firmware, \
                patch('realman_motion_backend.verify_device_limits',side_effect=lambda *a:events.append('limits')), \
                patch('realman_motion_backend.socket.socket',return_value=candidate):
            self.assertIs(b._open_transport(),candidate)
            self.assertIs(b._open_transport(),candidate)
        self.assertEqual(events,['identity','firmware','limits','connect']*2)
        self.assertEqual(firmware.call_count,2)
        candidate.send.assert_not_called();candidate.sendall.assert_not_called()


if __name__=='__main__':unittest.main()
