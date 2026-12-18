"""Generic transport plus production v2 status/mapping provenance; no v1 gestures."""
import json
import socket
import unittest
import threading
from unittest.mock import Mock, patch

import m20_posture_service as service
from m20_posture_service import Controller, configure_g20_socket
from m20_dual_control import DualController, PreviewArmBackend
from m20_continuous_teleop import ContinuousTeleop
from teleop_mapping import TeleopMapping
from test_m20_posture_service import fresh


class StatusTransportTests(unittest.TestCase):
    def test_tcp_queue_is_bounded_and_small_writes_are_not_delayed(self):
        conn = Mock()
        configure_g20_socket(conn)
        conn.setsockopt.assert_any_call(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.setsockopt.assert_any_call(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        if hasattr(socket, 'TCP_NOTSENT_LOWAT'):
            conn.setsockopt.assert_any_call(socket.IPPROTO_TCP, socket.TCP_NOTSENT_LOWAT, 1)

    def test_wire_has_one_mapping_and_local_snapshots_keep_provenance(self):
        mapping = TeleopMapping('rear-arm-unreviewed', (1, -1, -1), (1,) * 6)
        dog = Controller(teleop_mapping=mapping)
        dual = DualController(dog, PreviewArmBackend())
        dog.trial = ContinuousTeleop(mapping=mapping)
        status = dual.status(10.)
        compact = json.dumps(status, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        self.assertEqual(compact.count(b'"teleop_mapping"'), 1)
        decoded = json.loads(compact)
        self.assertEqual(decoded['teleop_mapping'], mapping.snapshot())
        self.assertEqual(dog.trial.snapshot()['teleop_mapping'], mapping.snapshot())
        self.assertEqual(dual.arm.snapshot()['teleop_mapping'], mapping.snapshot())
        self.assertFalse(decoded['can_stand'])
        self.assertFalse(decoded['can_teleop'])
        self.assertLess(len(compact), 8192)

    def test_wholly_unsent_frame_is_refreshed_after_backpressure(self):
        c = Controller(True)
        c.connected = True
        clock = [10.]
        stop = threading.Event()
        delivered_ages = []

        class Wire:
            count = 0
            def settimeout(self, value): pass
            def recv(self, size):
                self.count += 1
                clock[0] += .10
                fresh(c, clock[0])
                if self.count == 1:
                    return json.dumps(dict(type='m20_posture_hello_v1', token='a'*64)).encode()+b'\n'
                if self.count == 20:
                    stop.set()
                raise socket.timeout()
            def send(self, data):
                if self.count < 15:
                    raise socket.timeout()
                ticket = json.loads(data)['ticket']
                issued = next(at for t, at in c.tickets if t == ticket)
                delivered_ages.append(clock[0]-issued)
                return len(data)

        with patch.object(service.time, 'monotonic', side_effect=lambda: clock[0]):
            service.serve_connection(Wire(), c, 'a'*64, stop)
        self.assertTrue(delivered_ages)
        self.assertLessEqual(max(delivered_ages), .05)
        self.assertIsNone(c.job)


if __name__ == '__main__':
    unittest.main()
