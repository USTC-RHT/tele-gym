"""Telemetry-only setup using deterministic fake sockets; no robot IO."""
import copy
import json
import unittest
from unittest.mock import patch

import realman_stow_telemetry as telemetry


BIND, PEER = '192.0.2.10', '192.0.2.18'


def configuration(speed=False):
    return dict(command='get_realtime_push', cycle=1, enable=True, port=8089,
                force_coordinate=0, ip=BIND,
                custom=dict(joint_speed=speed, arm_current_status=False,
                            tail_end=False, future_option=True))


def encode(value):
    return (json.dumps(value, separators=(',', ':'))+'\r\n').encode()


class Clock:
    def __init__(self):
        self.at = 10.

    def __call__(self):
        return self.at


class FakeSocket:
    def __init__(self, clock, responses, chunk=4096, delay=0.):
        self.clock, self.responses = clock, list(responses)
        self.chunk, self.delay = chunk, delay
        self.sent, self.timeouts = [], []
        self.buffer = b''
        self.bound = self.connected = None
        self.closed = False

    def settimeout(self, value):
        self.timeouts.append(value)

    def bind(self, address):
        self.bound = address

    def connect(self, address):
        self.connected = address

    def sendall(self, wire):
        self.sent.append(json.loads(wire))
        self.buffer += self.responses.pop(0) if self.responses else b''

    def recv(self, size):
        self.clock.at += self.delay
        n = min(size, self.chunk)
        result, self.buffer = self.buffer[:n], self.buffer[n:]
        return result

    def close(self):
        self.closed = True


class TelemetryConfigTests(unittest.TestCase):
    def run_setup(self, responses, *, chunk=4096, delay=0.):
        clock = Clock()
        connection = FakeSocket(clock, responses, chunk, delay)
        with patch.object(telemetry.socket, 'socket', return_value=connection), \
                patch.object(telemetry.time, 'monotonic', clock):
            result = telemetry.ensure_joint_speed_feedback(BIND, PEER)
        return result, connection

    def assert_rejected(self, responses, *, error=ValueError, chunk=4096, delay=0.):
        clock = Clock()
        connection = FakeSocket(clock, responses, chunk, delay)
        with patch.object(telemetry.socket, 'socket', return_value=connection), \
                patch.object(telemetry.time, 'monotonic', clock):
            with self.assertRaises(error):
                telemetry.ensure_joint_speed_feedback(BIND, PEER)
        self.assertTrue(connection.closed)
        self.assertTrue(all(item['command'] in ('get_realtime_push', 'set_realtime_push')
                            for item in connection.sent))
        return connection

    def test_already_enabled_is_read_only_and_drains_non_target_fragmented_reply(self):
        message = encode(dict(command='unsolicited_notice', state=True))+encode(configuration(True))
        result, connection = self.run_setup([message], chunk=7)
        self.assertEqual(connection.sent, [dict(command='get_realtime_push')])
        self.assertFalse(result['changed'])
        self.assertTrue(result['joint_speed'])
        self.assertEqual(result['source'], 'controller_udp_gen3_0.01_deg_s')
        self.assertEqual(result['configuration'], {k: v for k, v in configuration(True).items() if k != 'command'})
        self.assertEqual(connection.bound, (BIND, 0))
        self.assertEqual(connection.connected, (PEER, 8080))
        self.assertTrue(connection.closed)

    def test_enables_only_speed_preserves_unknown_custom_and_verifies_readback(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                initial = configuration()
                if missing:
                    del initial['custom']['joint_speed']
                expected = configuration(True)
                replies = [encode(initial), encode(dict(command='set_realtime_push', state=True)),
                           encode(expected)]
                result, connection = self.run_setup(replies, chunk=11)
                self.assertTrue(result['changed'])
                self.assertEqual([m['command'] for m in connection.sent],
                                 ['get_realtime_push', 'set_realtime_push', 'get_realtime_push'])
                self.assertEqual(connection.sent[1], dict(expected, command='set_realtime_push'))
                self.assertFalse(connection.sent[1]['custom']['tail_end'])
                self.assertTrue(connection.sent[1]['custom']['future_option'])
                self.assertNotIn('persistent', connection.sent[1])
                self.assertNotIn('param', connection.sent[1])

    def test_invalid_existing_target_types_or_custom_prevent_any_write(self):
        for endpoint in ((BIND, 'robot.local', 8089), ('local.host', PEER, 8089),
                         (BIND, PEER, True), (BIND, PEER, 0)):
            with self.subTest(endpoint=endpoint), patch.object(telemetry.socket, 'socket') as factory:
                with self.assertRaises(ValueError):
                    telemetry.ensure_joint_speed_feedback(*endpoint)
                factory.assert_not_called()
        updates = [dict(enable=False), dict(enable=1), dict(ip=PEER), dict(port=8090),
                   dict(port=True), dict(cycle=0), dict(cycle=True), dict(cycle='1'),
                   dict(force_coordinate=3), dict(force_coordinate=False), dict(custom=[]),
                   dict(custom=dict(joint_speed=True, tail_end=0)),
                   dict(custom=dict(joint_speed='true')), dict(custom={'': False})]
        for update in updates:
            with self.subTest(update=update):
                connection = self.assert_rejected([encode(dict(configuration(), **update))])
                self.assertEqual(connection.sent, [dict(command='get_realtime_push')])
        for field in ('cycle', 'enable', 'port', 'force_coordinate', 'ip', 'custom'):
            with self.subTest(missing=field):
                initial = configuration()
                del initial[field]
                connection = self.assert_rejected([encode(initial)])
                self.assertEqual(len(connection.sent), 1)

    def test_rejected_ack_and_any_readback_change_fail_without_retry(self):
        for state in (False, 1, None):
            with self.subTest(ack=state):
                connection = self.assert_rejected([encode(configuration()),
                    encode(dict(command='set_realtime_push', state=state))])
                self.assertEqual(len(connection.sent), 2)
        changes = [dict(cycle=2), dict(port=8090), dict(ip=PEER), dict(force_coordinate=1),
                   dict(enable=False), dict(custom=dict(joint_speed=True)),
                   dict(custom=dict(configuration(True)['custom'], tail_end=True)),
                   dict(custom=dict(configuration(True)['custom'], extra=False)),
                   dict(custom=configuration(False)['custom'])]
        for change in changes:
            with self.subTest(change=change):
                after = dict(copy.deepcopy(configuration(True)), **change)
                connection = self.assert_rejected([encode(configuration()),
                    encode(dict(command='set_realtime_push', state=True)), encode(after)])
                self.assertEqual(len(connection.sent), 3)

    def test_deadline_body_line_json_and_unrelated_limits_are_bounded(self):
        # Trickle replies cannot reset the total three-second deadline.
        connection = self.assert_rejected([encode(configuration(True))], error=TimeoutError,
                                          chunk=1, delay=.8)
        self.assertEqual(len(connection.sent), 1)
        self.assertGreater(connection.timeouts[0], connection.timeouts[-1])
        self.assertLessEqual(max(connection.timeouts), telemetry.TOTAL_TIMEOUT)
        bad = [b'x'*(telemetry.MAX_LINE_BYTES+1), b'[]\r\n',
               b'{"command":"get_realtime_push","command":"get_realtime_push"}\r\n',
               b'{"command":"notice","value":NaN}\r\n',
               encode(dict(command='notice'))*(telemetry.MAX_UNRELATED_REPLIES+1),
               encode(dict(command='notice', padding='x'*4000))*9]
        for raw in bad:
            with self.subTest(length=len(raw)):
                connection = self.assert_rejected([raw])
                self.assertEqual(len(connection.sent), 1)
        self.assert_rejected([b'{"command":'], error=ConnectionError)
        # The deadline is shared by read / set / readback, not per request.
        connection = self.assert_rejected([encode(configuration()),
            encode(dict(command='set_realtime_push', state=True)), encode(configuration(True))],
            error=TimeoutError, delay=1.1)
        self.assertEqual(len(connection.sent), 3)


if __name__ == '__main__':
    unittest.main()
