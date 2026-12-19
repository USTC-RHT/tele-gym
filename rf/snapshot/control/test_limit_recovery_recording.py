"""RF limit-recovery telemetry regressions; no real IPC, sockets or worker threads."""
import json
import unittest
from unittest.mock import patch

import m20_record_events as recording


class LimitRecoveryRecordingTests(unittest.TestCase):
    def test_input_keeps_recovery_action_without_copying_session_or_envelope(self):
        outlet = recording.Outlet('unused-fake-recording-path')
        packet = dict(axes=[0., 0., 0., 0.], pressed=[], sample_age_ms=32.5, valid=True,
                      session='must-not-be-recorded', ticket='private-ticket',
                      request=dict(id=41, action='arm-limit-recover', mode='ARM', mode_epoch=9,
                                   arbitrary='must-not-be-copied'))
        with patch.object(recording, '_sink', outlet), patch.object(
                recording.time, 'monotonic_ns', return_value=123456789):
            recording.input_event(packet)
        stamp, kind, data = outlet.events.get_nowait()
        self.assertEqual((stamp, kind), (123456789, 'input'))
        self.assertEqual(data['request'], 'arm-limit-recover')
        self.assertEqual(data['axes'], (0., 0., 0., 0.))
        self.assertEqual(data['sample_age_ms'], 32.5)
        self.assertTrue(data['valid'])
        self.assertFalse(data['backlog_discarded'])
        encoded = json.dumps(data, allow_nan=False)
        self.assertNotIn('must-not-', encoded)
        self.assertNotIn('private-ticket', encoded)
        self.assertNotIn('session', data)
        self.assertTrue(outlet.events.empty())
        self.assertFalse(outlet.thread.is_alive())

    def check_wire_event(self, ok):
        outlet = recording.Outlet('fake-recording-destination')
        joint_mdeg = [0, 1200, -177400, 3000, -4000, 5000]
        wire = json.dumps(dict(command='movej', joint=joint_mdeg, v=3,
                               r=0, trajectory_connect=0)).encode()+b'\r\n'
        stamp = 987654321
        outlet.events.put_nowait((stamp, 'arm_limit_recovery_wire',
                                   dict(request_id=17, wire=wire, ok=ok)))
        captured, lifecycle = [], []

        class FakeSocket:
            def __enter__(self):
                lifecycle.append('enter')
                return self

            def __exit__(self, *args):
                lifecycle.append('exit')

            def settimeout(self, timeout):
                self.timeout = timeout

            def sendto(self, payload, destination):
                captured.append((payload, destination))
                outlet.stopped.set()  # Run exactly one event on this calling thread.
                return len(payload)

        fake = FakeSocket()
        family = getattr(recording.socket, 'AF_UNIX', 1)
        with patch.object(recording.socket, 'socket', return_value=fake) as constructor, \
                patch.object(recording.socket, 'AF_UNIX', family, create=True), \
                patch.object(recording.time, 'monotonic', return_value=100.):
            outlet.run()
        constructor.assert_called_once_with(family, recording.socket.SOCK_DGRAM)
        self.assertEqual(lifecycle, ['enter', 'exit'])
        self.assertEqual(fake.timeout, .05)
        self.assertFalse(outlet.thread.is_alive())
        self.assertEqual(len(captured), 1)
        payload, destination = captured[0]
        self.assertEqual(destination, 'fake-recording-destination')
        self.assertIsInstance(payload, bytes)
        event = json.loads(payload.decode('utf-8'))
        self.assertEqual(event['kind'], 'arm_limit_recovery_sent' if ok else 'arm_limit_recovery_failed')
        self.assertEqual((event['v'], event['seq'], event['t_ns'], event['dropped']), (1, 1, stamp, 0))
        self.assertTrue(event['producer'])
        self.assertEqual(event['data'], dict(request_id=17, command_type='movej',
                         joint_mdeg=joint_mdeg, speed_percent=3, trajectory_connect=0))
        # Recording has actual command units, not inferred joint degrees or a claimed result.
        self.assertNotIn('joint_deg', event['data'])
        self.assertNotIn('wire', event['data'])
        self.assertNotIn('ok', event['data'])
        self.assertEqual(json.loads(json.dumps(event, allow_nan=False)), event)

    def test_successful_wire_becomes_serializable_sent_with_actual_target_speed_and_id(self):
        self.check_wire_event(True)

    def test_failed_wire_keeps_command_identity_and_never_claims_success(self):
        self.check_wire_event(False)


if __name__ == '__main__':
    unittest.main()
