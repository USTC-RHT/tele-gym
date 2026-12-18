"""STOP-only transport recovery with mocked sockets; never contacts hardware."""
import json
import os
import socket
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None))

from realman_motion_backend import RealmanMotionBackend
from realman_command_gate import STOP_FRAME
from realman_state import ArmFeedback


class Clock:
    def __init__(self):
        self.now = 10.

    def __call__(self):
        return self.now


class StopSocket:
    def __init__(self, clock, events, lock, *, connect_error=None, partial=False,
                 replies=None, spend_timeout=False, on_connect=None):
        self.clock, self.events, self.lock = clock, events, lock
        self.connect_error, self.partial = connect_error, partial
        self.replies = list(replies if replies is not None else
                            [b'{"command":"set_arm_stop",', b'"arm_stop":true}\r\n'])
        self.spend_timeout, self.on_connect = spend_timeout, on_connect
        self.timeout = None
        self.timeouts, self.frames = [], []
        self.closed = False

    def unlocked(self):
        if self.lock._is_owned():
            raise AssertionError('recovery socket operated under state lock')

    def settimeout(self, value):
        self.unlocked()
        self.timeout = value
        self.timeouts.append(value)

    def bind(self, address):
        self.unlocked(); self.events.append(('bind', address))

    def connect(self, address):
        self.unlocked(); self.events.append(('connect', address))
        if self.spend_timeout:self.clock.now += self.timeout
        if self.on_connect:self.on_connect()
        if self.connect_error:raise self.connect_error

    def send(self, frame):
        self.unlocked(); self.events.append(('send', frame)); self.frames.append(frame)
        if self.spend_timeout:self.clock.now += self.timeout
        return len(frame)-1 if self.partial else len(frame)

    def recv(self, size):
        self.unlocked(); self.events.append(('recv', size))
        if self.spend_timeout:self.clock.now += self.timeout
        if not self.replies:raise socket.timeout('injected ACK timeout')
        item = self.replies.pop(0)
        if isinstance(item, Exception):raise item
        return item

    def close(self):
        self.unlocked(); self.closed = True; self.events.append(('close_new',))


class StopRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.events = []
        # Constructor creates no transport. Do not load a deployment config.
        with patch.dict(os.environ, {'M20_ARM_STOW_CONFIG': ''}):
            self.b = RealmanMotionBackend(SimpleNamespace(), allow_motion=True,
                calibration_verified=True, feedback=SimpleNamespace())
        self.b._started = True
        self.b.stow.phase = 'MOVING'
        self.b.stow.serial = 7
        self.b.stow.command_count = 1
        self.b.gate.connected = False
        self.b.gate.moving = True
        self.b.gate.fail('original TCP fault')
        self.b._socket = SimpleNamespace(close=lambda:self.events.append(('close_old',)))
        self.clock_patch = patch('realman_motion_backend.time.monotonic', self.clock)
        self.clock_patch.start(); self.addCleanup(self.clock_patch.stop)
        # Unconfigured socket creation fails the test instead of reaching LAN.
        self.socket_patch = patch('realman_motion_backend.socket.socket')
        self.factory = self.socket_patch.start(); self.addCleanup(self.socket_patch.stop)
        self.factory.side_effect = AssertionError('unexpected transport creation')
        self.emit_patch = patch('realman_motion_backend.emit')
        self.emit = self.emit_patch.start(); self.addCleanup(self.emit_patch.stop)
        self.query_patch = patch('realman_motion_backend.verify_device_limits',
                                 side_effect=AssertionError('no speed query before STOP'))
        self.query_patch.start(); self.addCleanup(self.query_patch.stop)

    def prepare_socket(self, **kwargs):
        candidate = StopSocket(self.clock, self.events, self.b._lock, **kwargs)
        self.factory.side_effect = None
        self.factory.return_value = candidate
        return candidate

    def test_closes_old_first_sends_only_stop_and_keeps_fault_unconfirmed(self):
        candidate = self.prepare_socket()
        result = self.b._recover_stow_stop()
        self.assertEqual(self.events[0], ('close_old',))
        self.assertIn(('bind',(self.b.bind,0)), self.events)
        self.assertIn(('connect',(self.b.peer,8080)), self.events)
        self.assertEqual(candidate.frames, [STOP_FRAME])
        self.assertTrue(candidate.closed)
        self.assertTrue(result['sent']); self.assertTrue(result['acknowledged'])
        self.assertFalse(result['physical_stop_confirmed'])
        self.assertIsNone(self.b._socket)
        self.assertFalse(self.b.gate.connected)
        self.assertEqual(self.b.gate.fault,'original TCP fault')
        self.assertIsNone(self.b.gate.stop_ack_at)
        self.assertTrue(self.b.stow.stop_required)
        self.assertEqual(self.b.stow.phase,'FAILED')
        self.assertFalse(self.b.gate.stop_complete(self.clock()))

    def test_once_per_request_even_after_failed_connection(self):
        candidate = self.prepare_socket(connect_error=ConnectionRefusedError())
        result = self.b._recover_stow_stop()
        self.assertFalse(result['sent'])
        self.assertEqual(result['stage'],'connect')
        self.assertEqual(candidate.frames,[])
        self.assertIsNone(self.b._recover_stow_stop())
        self.factory.assert_called_once()
        # A distinct explicitly authorized request has its own rescue allowance.
        self.b.stow.serial += 1
        self.prepare_socket()
        self.assertIsNotNone(self.b._recover_stow_stop())
        self.assertEqual(self.factory.call_count,2)

    def test_old_socket_close_error_does_not_skip_independent_stop(self):
        def broken_close():
            self.events.append(('close_old',))
            raise OSError('descriptor already broken')
        self.b._socket=SimpleNamespace(close=broken_close)
        candidate=self.prepare_socket()
        result=self.b._recover_stow_stop()
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertTrue(result['acknowledged'])
        self.assertEqual(result['old_close_error'],'OSError')

    def test_partial_stop_is_not_retried_or_appended(self):
        candidate=self.prepare_socket(partial=True)
        result=self.b._recover_stow_stop()
        self.assertFalse(result['sent']); self.assertFalse(result['acknowledged'])
        self.assertEqual(result['stage'],'send')
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertTrue(candidate.closed)
        self.assertIsNone(self.b._recover_stow_stop())

    def test_total_network_budget_and_each_operation_are_bounded(self):
        candidate=self.prepare_socket(replies=[b'x']*8,spend_timeout=True)
        result=self.b._recover_stow_stop()
        self.assertLessEqual(result['elapsed_s'],.8)
        self.assertFalse(result['acknowledged'])
        self.assertTrue(all(0 < t <= .25 for t in candidate.timeouts))
        self.assertLessEqual(sum(candidate.timeouts),.75+1e-9)
        self.assertTrue(candidate.closed)

    def test_invalid_negative_or_missing_ack_never_confirms_stop(self):
        for replies in ([b'[]\n',b'{"command":"set_arm_stop","arm_stop":false}\n'],
                        [socket.timeout('no reply')], [b'']):
            self.b.stow.serial += 1
            candidate=self.prepare_socket(replies=replies)
            result=self.b._recover_stow_stop()
            self.assertTrue(result['sent'])
            self.assertFalse(result['acknowledged'])
            self.assertIsNotNone(self.b.gate.fault)
            self.assertIsNone(self.b.gate.stop_ack_at)
            self.assertTrue(candidate.closed)

    def test_no_intervention_without_unconfirmed_started_live_stow(self):
        cases = ('simulation','not_started','connected','not_sent','completed','stopped')
        for case in cases:
            self.b.simulation=False; self.b._started=True; self.b.gate.connected=False
            self.b.stow.command_count=1; self.b.stow.phase='MOVING'; self.b.stow.stop_required=False
            if case=='simulation':self.b.simulation=True
            if case=='not_started':self.b._started=False
            if case=='connected':self.b.gate.connected=True
            if case=='not_sent':self.b.stow.command_count=0
            if case=='completed':self.b.stow.phase='COMPLETED'
            if case=='stopped':self.b.stow.phase='CANCELLED'
            self.assertIsNone(self.b._recover_stow_stop(),case)
        self.factory.assert_not_called()

    def test_normal_reconnect_cannot_compete_with_rescue(self):
        self.b._io=SimpleNamespace(is_alive=lambda:True)
        def during_connect():
            self.assertTrue(self.b._stow_stop_recovery_active)
            self.assertFalse(self.b.request_reconnect())
            self.assertFalse(self.b.request_stow(10.15,10.)[0])
        self.prepare_socket(on_connect=during_connect)
        self.b._recover_stow_stop()
        self.assertIsNone(self.b._reconnector)
        self.assertFalse(self.b._stow_stop_recovery_active)

    def test_io_disconnect_runs_rescue_before_normal_reconnect(self):
        self.b.gate.connected=True
        self.b._socket=SimpleNamespace(recv=lambda count:b'',
                                      close=lambda:self.events.append(('close_old',)))
        self.b._feedback=lambda:None
        candidate=self.prepare_socket()
        def reconnect(automatic=False):
            self.assertTrue(candidate.closed)
            self.assertTrue(self.b._stow_stop_recovery_result['sent'])
            self.b._stop.set()
            return False
        self.b.request_reconnect=reconnect
        self.b._io_loop()
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertTrue(self.b.stow.stop_required)
        self.assertEqual(self.b.stow.command_count,1)

    def test_io_exception_with_disconnected_socket_still_runs_rescue(self):
        candidate=self.prepare_socket()
        def crash():raise RuntimeError('injected IO failure')
        self.b._feedback=crash
        self.b._io_loop()
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertEqual(self.b.stow.phase,'FAILED')
        self.assertFalse(self.b.gate.connected)
        self.assertIsNone(self.b.gate.stop_ack_at)

    def test_partial_movej_closes_old_socket_then_stop_only_no_motion_replay(self):
        original_frames=[]
        def receive(_):raise BlockingIOError()
        def partial_send(frame):
            original_frames.append(frame)
            return len(frame)-1
        self.b._socket=SimpleNamespace(recv=receive,send=partial_send,
                                      close=lambda:self.events.append(('close_old',)))
        self.b.gate.connected=True; self.b.gate.fault=None
        self.b.gate.feedback=ArmFeedback(10.,(0.,)*6,(True,)*6,(0,)*6,(0,))
        self.b._feedback=lambda:None
        self.b.stow.command_count=0
        self.b.stow.started=self.b.stow.last_tick=10.
        self.b.stow.until=10.15
        target=(1000,0,0,0,0,0)
        self.b.stow.config=SimpleNamespace(identity='test',target_mdeg=target,
            scope='arm_only',check_bounds=lambda *args:None)
        self.b.stow.plan={'points':(target,)}
        candidate=self.prepare_socket()
        def reconnect(automatic=False):
            self.b._stop.set()
            return False
        self.b.request_reconnect=reconnect
        self.b._io_loop()
        self.assertEqual([json.loads(v)['command'] for v in original_frames],['movej'])
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertEqual(self.events[0],('close_old',))
        self.assertEqual(self.b.stow.command_count,1)
        self.assertEqual(self.b.stow.phase,'FAILED')
        self.assertTrue(self.b.stow.stop_required)

    def test_io_exception_tries_original_stop_then_rescue_without_motion(self):
        old_frames=[]
        self.b.gate.connected=True
        self.b._send=lambda frame:old_frames.append(frame) or len(frame)
        candidate=self.prepare_socket()
        def crash():raise RuntimeError('injected IO failure')
        self.b._feedback=crash
        self.b._io_loop()
        self.assertEqual(old_frames,[STOP_FRAME])
        self.assertEqual(candidate.frames,[STOP_FRAME])
        self.assertTrue(self.b.stow.stop_required)
        self.assertTrue(all(json.loads(frame)['command']=='set_arm_stop'
                            for frame in old_frames+candidate.frames))


if __name__ == '__main__':
    unittest.main()
