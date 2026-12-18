import errno
import json
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback
from realman_tracking import TrackingLeadLimited, CartesianDirectionBlocked


class Feedback:
    error = 0
    def start(self): pass
    def close(self): pass
    def read_feedback(self):
        return ArmFeedback(time.monotonic(), (0.,)*6, (True,)*6, (0,)*5+(self.error,), (0,)), None


class Planner:
    def step(self, measured, previous, twist, dt, deadline):
        return SimpleNamespace(joints=tuple(q+.0001 for q in previous), scale=1., elapsed_s=.001)


class Socket:
    def __init__(self):
        self.sent = []
        self.reply = b""
        self.closed = False
    def settimeout(self, value): pass
    def bind(self, value): self.source = value
    def connect(self, value): self.target = value
    def setsockopt(self, *args): pass
    def setblocking(self, value): pass
    def close(self): self.closed = True
    def send(self, data):
        self.sent.append(json.loads(data))
        if self.sent[-1]["command"] == "set_arm_stop":
            self.reply += b'{"command":"set_arm_stop","arm_stop":true}\r\n'
        return len(data)
    def recv(self, size):
        if not self.reply:
            raise BlockingIOError()
        data, self.reply = self.reply[:size], self.reply[size:]
        return data


class BackendTests(unittest.TestCase):
    def test_initial_speed_query_refusal_recovers_only_to_manual_confirmation(self):
        sock = Socket()
        feedback = Feedback()
        with patch('realman_motion_backend.verify_device_limits', side_effect=[
                ConnectionRefusedError(errno.ECONNREFUSED, 'controller booting'), None]) as verify, \
                patch('realman_motion_backend.socket.socket', return_value=sock) as factory, \
                patch.object(feedback, 'start', wraps=feedback.start) as feedback_start:
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=feedback)
            backend.start()
            try:
                feedback_start.assert_called_once_with()
                self.assertTrue(backend._io.is_alive())
                self.assertTrue(backend._planner.is_alive())
                state = backend.snapshot(time.monotonic())
                self.assertFalse(state['transport_connected'])
                self.assertFalse(state['ready'])
                self.assertFalse(state['can_confirm_fault'])
                self.assertEqual(state['transport_error']['errno'], errno.ECONNREFUSED)
                self.assertGreater(state['reconnect_in_s'], 2.)
                self.assertLessEqual(state['reconnect_in_s'], 3.)
                self.assertFalse(backend.request_reconnect(automatic=True))
                self.submit(backend)
                time.sleep(.03)
                factory.assert_not_called()
                self.assertEqual(verify.call_count, 1)
                self.assertEqual(backend.gate.command_count, 0)
                with backend._lock:
                    backend._reconnect_at = time.monotonic()-.01
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertEqual(verify.call_count, 2)
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                self.assertEqual(sock.sent[0]['command'], 'set_arm_stop')
                self.submit(backend)
                time.sleep(.03)
                self.assertEqual(backend.gate.command_count, 0)
                self.assertTrue(all(c['command'] in
                    ('set_arm_stop', 'get_tool_voltage', 'get_gripper_state') for c in sock.sent))
                self.assertTrue(backend.acknowledge_fault(time.monotonic()))
                self.assertTrue(backend.snapshot(time.monotonic())['ready'])
                self.assertEqual(backend.gate.twist, (0.,)*6)
                time.sleep(.03)
                self.assertEqual(backend.gate.command_count, 0)
                self.submit(backend)
                self.wait_for(lambda: backend.gate.command_count > 0)
            finally:
                backend.close()

    def test_initial_command_connect_failure_closes_socket_and_recovers(self):
        class RefusedSocket(Socket):
            def connect(self, value):
                raise ConnectionRefusedError(errno.ECONNREFUSED, 'controller booting')
        failed, recovered = RefusedSocket(), Socket()
        with patch('realman_motion_backend.verify_device_limits') as verify, \
                patch('realman_motion_backend.socket.socket', side_effect=[failed, recovered]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.assertTrue(failed.closed)
                self.assertEqual(failed.sent, [])
                self.assertIsNone(backend._socket)
                self.assertFalse(backend.gate.connected)
                self.assertTrue(backend._io.is_alive())
                self.assertTrue(backend._planner.is_alive())
                with backend._lock:
                    backend._reconnect_at = time.monotonic()-.01
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertEqual(verify.call_count, 2)
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                self.assertEqual(recovered.sent[0]['command'], 'set_arm_stop')
                self.assertEqual(backend.gate.command_count, 0)
                self.assertTrue(all(c['command'] in
                    ('set_arm_stop', 'get_tool_voltage', 'get_gripper_state') for c in recovered.sent))
            finally:
                backend.close()

    def test_initial_transport_timeouts_resets_and_unreachable_remain_live(self):
        for error in (socket.timeout('timed out'), ConnectionResetError(errno.ECONNRESET, 'reset'),
                OSError(errno.EHOSTUNREACH, 'host unreachable'), OSError(errno.ENETUNREACH, 'network unreachable')):
            with self.subTest(error=error), \
                    patch('realman_motion_backend.verify_device_limits', side_effect=error), \
                    patch('realman_motion_backend.socket.socket') as factory:
                backend = RealmanMotionBackend(Planner(), allow_motion=True,
                    calibration_verified=True, feedback=Feedback())
                backend.start()
                try:
                    self.wait_for(lambda: backend._last_io is not None)
                    self.assertTrue(backend._io.is_alive())
                    self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                    self.assertGreater(backend._reconnect_at, time.monotonic()+2.)
                    factory.assert_not_called()
                finally:
                    backend.close()

    def test_initial_invalid_limits_and_local_bind_failure_still_raise(self):
        for error in (ValueError('invalid speed query response'),
                ValueError('controller speed limits are invalid or below selected profile'),
                OSError(errno.EADDRNOTAVAIL, 'local bind address missing')):
            with self.subTest(error=error), \
                    patch('realman_motion_backend.verify_device_limits', side_effect=error), \
                    patch('realman_motion_backend.socket.socket') as factory:
                backend = RealmanMotionBackend(Planner(), allow_motion=True,
                    calibration_verified=True, feedback=Feedback())
                with self.assertRaises(type(error)):
                    backend.start()
                self.assertIsNone(backend._io)
                self.assertIsNone(backend._reconnect_at)
                self.assertTrue(backend._closing)
                factory.assert_not_called()
        class BadBindSocket(Socket):
            def bind(self, value):
                raise OSError(errno.EADDRNOTAVAIL, 'local bind address missing')
        sock = BadBindSocket()
        with patch('realman_motion_backend.verify_device_limits'), \
                patch('realman_motion_backend.socket.socket', return_value=sock):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            with self.assertRaises(OSError):
                backend.start()
            self.assertTrue(sock.closed)
            self.assertEqual(sock.sent, [])
            self.assertIsNone(backend._reconnect_at)

    def test_fatal_reconnect_limits_or_bind_error_cancel_automatic_retry(self):
        class BadBindSocket(Socket):
            def bind(self, value):
                raise OSError(errno.EADDRNOTAVAIL, 'local bind address missing')
        for failure in ('limits', 'bind'):
            failed, recovered = BadBindSocket(), Socket()
            replies = [ConnectionRefusedError(errno.ECONNREFUSED, 'controller booting'),
                       ValueError('controller speed limits changed') if failure == 'limits' else None, None]
            sockets = [recovered] if failure == 'limits' else [failed, recovered]
            with self.subTest(failure=failure), \
                    patch('realman_motion_backend.verify_device_limits', side_effect=replies) as verify, \
                    patch('realman_motion_backend.socket.socket', side_effect=sockets):
                backend = RealmanMotionBackend(Planner(), allow_motion=True,
                    calibration_verified=True, feedback=Feedback())
                backend.start()
                try:
                    self.assertTrue(backend.request_reconnect())
                    backend._reconnector.join(1.)
                    state = backend.snapshot(time.monotonic())
                    self.assertFalse(state['transport_connected'])
                    self.assertFalse(state['ready'])
                    self.assertIsNone(state['reconnect_in_s'])
                    self.assertIn('自动重试已停止', state['fault'])
                    self.assertTrue(backend._io.is_alive())
                    self.assertFalse(backend.request_reconnect(automatic=True))
                    self.assertEqual(verify.call_count, 2)
                    if failure == 'bind':
                        self.assertTrue(failed.closed)
                    # Correcting the cause still permits an explicit new attempt.
                    self.assertTrue(backend.request_reconnect())
                    backend._reconnector.join(1.)
                    self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                    self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                    self.assertEqual(backend.gate.command_count, 0)
                finally:
                    backend.close()

    def test_missing_stop_ack_rebuilds_handshake_without_replaying_motion(self):
        class NoStopReply(Socket):
            def send(self, data):
                self.sent.append(json.loads(data))
                return len(data)
        old, new = NoStopReply(), Socket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, new]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                with backend._lock:
                    backend.gate.need_stop = True
                self.wait_for(lambda: old.closed)
                self.assertEqual(backend.snapshot(time.monotonic())['transport_error']['error'], 'StopAckTimeout')
                with backend._lock:
                    backend._reconnect_at = time.monotonic()-.01
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                self.assertIsNone(backend.snapshot(time.monotonic())['transport_error'])
                self.assertEqual(new.sent[0]['command'], 'set_arm_stop')
                self.assertTrue(all(c['command'] in
                    ('set_arm_stop', 'get_tool_voltage', 'get_gripper_state') for c in old.sent+new.sent))
            finally:
                backend.close()

    def test_cable_recovery_reconnects_without_restarting_app_and_never_replays(self):
        old, new = Socket(), Socket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, new]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())['ready'])
                with backend._lock:
                    backend.gate.connected = False
                    backend.gate.fail('cable lost')
                self.wait_for(lambda: old.closed)
                with backend._lock:
                    backend._reconnect_at = time.monotonic()-.01
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertTrue(backend.gate.connected)
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                self.assertEqual(backend.gate.command_count, 0)
                self.assertEqual(new.sent[0]['command'], 'set_arm_stop')
                self.assertTrue(all(c['command'] in
                    ('set_arm_stop', 'get_tool_voltage', 'get_gripper_state') for c in new.sent))
                self.assertTrue(backend.acknowledge_fault(time.monotonic()))
                self.assertEqual(backend.gate.twist, (0.,)*6)
            finally:
                backend.close()

    def test_failed_auto_reconnect_observes_backoff_and_does_not_queue_workers(self):
        class FailedSocket(Socket):
            def connect(self, value): raise ConnectionRefusedError(111, 'refused')
        old, failed = Socket(), FailedSocket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, failed]) as factory:
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                with backend._lock:
                    backend.gate.connected = False
                self.assertTrue(backend.request_reconnect())
                backend._reconnector.join(1.)
                self.assertTrue(failed.closed)
                self.assertGreater(backend._reconnect_at, time.monotonic()+2.)
                self.assertFalse(backend.request_reconnect(automatic=True))
                self.assertEqual(factory.call_count, 2)
                self.assertFalse(backend.gate.connected)
                self.assertEqual(backend.snapshot(time.monotonic())['transport_error']['errno'],111)
            finally:
                backend.close()

    def test_reconnect_requires_fresh_stop_and_manual_ack_without_motion_replay(self):
        old, new = Socket(), Socket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, new]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())['ready'])
                with backend._lock:
                    backend.gate.connected = False
                    backend.gate.fail('cable lost')
                    backend._buffer = b'old partial reply'
                self.assertTrue(backend.request_reconnect())
                backend._reconnector.join(1.)
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertTrue(old.closed)
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                self.submit(backend)
                time.sleep(.04)
                self.assertEqual(backend.gate.command_count, 0)
                self.assertEqual(new.sent[0]['command'], 'set_arm_stop')
                self.assertTrue(all(c['command'] in
                    ('set_arm_stop', 'get_tool_voltage', 'get_gripper_state') for c in new.sent))
                self.assertTrue(backend.acknowledge_fault(time.monotonic()))
                self.assertTrue(backend.snapshot(time.monotonic())['ready'])
                self.assertFalse(backend.request_reconnect())
                self.assertEqual(backend.gate.twist, (0.,)*6)
            finally:
                backend.close()

    def test_failed_reconnect_leaves_output_blocked_and_allows_explicit_retry(self):
        class FailedSocket(Socket):
            def connect(self, value): raise ConnectionRefusedError()
        old, failed, recovered = Socket(), FailedSocket(), Socket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, failed, recovered]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                with backend._lock:
                    backend.gate.connected = False
                self.assertTrue(backend.request_reconnect())
                backend._reconnector.join(1.)
                self.assertTrue(failed.closed)
                self.assertFalse(backend.gate.connected)
                self.assertFalse(backend.snapshot(time.monotonic())['can_confirm_fault'])
                self.assertTrue(backend.request_reconnect())
                backend._reconnector.join(1.)
                self.wait_for(lambda: backend.snapshot(time.monotonic())['can_confirm_fault'])
            finally:
                backend.close()

    def test_reconnect_is_nonblocking_single_attempt_and_shutdown_discards_socket(self):
        entered, release = threading.Event(), threading.Event()
        class SlowSocket(Socket):
            def connect(self, value):
                entered.set()
                release.wait(2.)
        old, new = Socket(), SlowSocket()
        with patch('realman_motion_backend.socket.socket', side_effect=[old, new]):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                with backend._lock:
                    backend.gate.connected = False
                self.assertTrue(backend.request_reconnect())
                self.assertTrue(entered.wait(.5))
                self.assertFalse(backend.request_reconnect())
                # Snapshot/control lock remains responsive while connect waits.
                self.assertFalse(backend.snapshot(time.monotonic())['ready'])
                backend.close()
                release.set()
                backend._reconnector.join(1.)
                self.assertTrue(new.closed)
                self.assertFalse(backend.gate.connected)
                self.assertEqual(new.sent, [])
            finally:
                release.set()
                backend.close()

    def test_position_preflight_is_separate_from_connection_and_stop_health(self):
        class OutsidePlanner(Planner):
            blocker = 'J3 outside model'
            def position_blocker(self, joints): return self.blocker
        planner = OutsidePlanner()
        backend = RealmanMotionBackend(planner, calibration_verified=True, feedback=Feedback())
        backend.gate.connected = True
        backend._last_io = 10.
        backend.gate.receive_feedback(ArmFeedback(10., (0.,)*6, (True,)*6, (0,)*6, (0,)))
        with patch('realman_motion_backend.time.monotonic', return_value=10.):
            state = backend.snapshot(10.)
            self.assertTrue(state['ready'])
            self.assertTrue(state['stop_complete'])
            self.assertIsNone(state['fault'])
            self.assertIn('J3', state['position_blocker'])
            planner.blocker = None
            self.assertIsNone(backend.snapshot(10.)['position_blocker'])

    def test_infeasible_direction_stops_without_fault_and_held_input_cannot_restart(self):
        sock = Socket()
        class BoundaryPlanner(Planner):
            def step(self, measured, previous, *args):
                if any(previous):
                    raise CartesianDirectionBlocked('no bounded accurate Cartesian IK step')
                return super().step(measured, previous, *args)
        with patch('realman_motion_backend.socket.socket', return_value=sock):
            backend = RealmanMotionBackend(BoundaryPlanner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())['ready'])
                self.submit(backend)
                self.wait_for(lambda: backend.snapshot(time.monotonic())['motion_blocked'])
                self.wait_for(lambda: backend.snapshot(time.monotonic())['stop_complete'])
                self.assertIsNone(backend.snapshot(time.monotonic())['fault'])
                self.submit(backend)
                time.sleep(.03)
                self.assertEqual(backend.snapshot(time.monotonic())['command_count'],1)
                now=time.monotonic()
                backend.submit((0.,)*6,now+.14)
                self.assertIsNone(backend.snapshot(time.monotonic())['motion_blocked'])
            finally:
                backend.close()

    def test_live_tracking_backpressure_recovers_without_latching_or_replaying(self):
        sock = Socket()
        release = threading.Event()
        class TrackingPlanner(Planner):
            def step(self, measured, previous, *args):
                if any(previous) and not release.is_set():
                    raise TrackingLeadLimited('no step within measured joint target lead limit')
                return super().step(measured, previous, *args)
        with patch('realman_motion_backend.socket.socket', return_value=sock):
            backend = RealmanMotionBackend(TrackingPlanner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())['ready'])
                self.submit(backend)
                self.wait_for(lambda: backend.snapshot(time.monotonic())['tracking_wait'])
                for _ in range(6):
                    self.submit(backend)
                    time.sleep(.04)
                state = backend.snapshot(time.monotonic())
                self.assertTrue(state['ready'], state['fault'])
                self.assertEqual(state['command_count'], 1)
                release.set()
                self.submit(backend)
                self.wait_for(lambda: backend.snapshot(time.monotonic())['command_count'] > 1)
                backend.request_stop()
                self.wait_for(lambda: backend.snapshot(time.monotonic())['stop_complete'])
                self.assertIsNone(backend.snapshot(time.monotonic())['fault'])
            finally:
                backend.close()

    def test_snapshot_uses_time_after_acquiring_backend_state(self):
        backend = RealmanMotionBackend(Planner(), calibration_verified=True, feedback=Feedback())
        backend.gate.connected = True
        # Caller captures its tick time, then I/O publishes newer state before
        # snapshot acquires the backend lock. This is normal thread scheduling.
        caller_now = 10.
        backend._last_io = 10.002
        backend.gate.receive_feedback(ArmFeedback(9.999, (0.,)*6, (True,)*6, (0,)*6, (0,)))
        with patch("realman_motion_backend.time.monotonic", return_value=10.004):
            state = backend.snapshot(caller_now)
        self.assertTrue(state["ready"], state["fault"])
        self.assertAlmostEqual(state["io_age_s"], .002)

    def test_snapshot_still_rejects_real_io_stall_and_stale_feedback(self):
        backend = RealmanMotionBackend(Planner(), calibration_verified=True, feedback=Feedback())
        backend.gate.connected = True
        backend._last_io = 10.
        backend.gate.receive_feedback(ArmFeedback(10.19, (0.,)*6, (True,)*6, (0,)*6, (0,)))
        with patch("realman_motion_backend.time.monotonic", return_value=10.2):
            state = backend.snapshot(10.)
        self.assertFalse(state["ready"])
        self.assertIn("发送监视", state["fault"])
        backend._last_io = 10.2
        backend.gate.receive_feedback(ArmFeedback(10., (0.,)*6, (True,)*6, (0,)*6, (0,)))
        with patch("realman_motion_backend.time.monotonic", return_value=10.2):
            self.assertFalse(backend.snapshot(10.)["ready"])

    def wait_for(self, condition, timeout=.8):
        end = time.monotonic()+timeout
        while time.monotonic() < end:
            if condition(): return
            time.sleep(.005)
        self.fail("condition not reached within timeout")

    def submit(self, backend):
        now = time.monotonic()
        backend.submit((.01, 0., 0., 0., 0., 0.), now+.14)

    def test_default_shadow_mode_never_opens_command_socket(self):
        with patch("realman_motion_backend.socket.socket") as socket_factory:
            backend = RealmanMotionBackend(Planner(), calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())["ready"])
                self.submit(backend)
                self.wait_for(lambda: backend.snapshot(time.monotonic())["command_count"] > 0)
                backend.request_stop()
                self.wait_for(lambda: backend.snapshot(time.monotonic())["stop_complete"])
            finally:
                backend.close()
            socket_factory.assert_not_called()

    def test_live_mode_requires_explicit_calibration_verification(self):
        with self.assertRaises(ValueError):
            RealmanMotionBackend(Planner(), allow_motion=True)

    def arm_only_gripper(self, actpos=998):
        planner = Planner()
        planner.model_profile = SimpleNamespace(data={"gripper": {
            "available": True, "model": "EG2-4C2", "interface": "realman_native_rs485",
            "mount_transform": None, "collision_geometry": "unknown", "action_precheck": "arm_only"}})
        planner.check_stationary_arm = Mock(return_value=True)
        planner.check_gripper_sweep = Mock(side_effect=AssertionError("no mounted tool geometry"))
        backend = RealmanMotionBackend(planner, allow_motion=True, calibration_verified=True, feedback=Feedback())
        backend._socket = Socket()
        backend.gate.connected = True
        backend.gate.receive_feedback(ArmFeedback(10., (0.,)*6, (True,)*6, (0,)*6, (0,)))
        backend.gripper.sent('get_tool_voltage', 9.95)
        backend.gripper.receive(dict(state='tool_voltage_state', voltage_type=3), 9.96)
        backend.gripper.sent('get_gripper_state', 9.97)
        backend.gripper.receive(dict(command='get_gripper_state', status=1, enable=1,
            error=0, mode=2, actpos=actpos, current_force=0), 9.98)
        return backend

    def test_flange_eg2_checks_only_current_arm_and_tags_single_finite_wire_output(self):
        for action, expected in (
                ('gripper-open', dict(command='set_gripper_position', position=714, block=False)),
                ('gripper-close', dict(command='set_gripper_pick', speed=100, force=200, block=False))):
            with self.subTest(action=action):
                backend = self.arm_only_gripper()
                with patch('realman_motion_backend.time.monotonic', return_value=10.):
                    status = backend.gripper_snapshot(10.)
                    self.assertTrue(status['ready'])
                    self.assertIsNone(status['max_model_position'])
                    self.assertEqual(status['collision_scope'], 'arm_only')
                    self.assertIn('安装位姿未标定', status['reason'])
                    self.assertTrue(backend.request_gripper(action, 10.14, 10.)[0])
                    job = backend._gripper_plan_job(10.)
                    backend._run_gripper_plan(job)
                backend.planner.check_stationary_arm.assert_called_once_with((0.,)*6, job['deadline'])
                backend.planner.check_gripper_sweep.assert_not_called()
                with patch('realman_motion_backend.emit') as emit:
                    event = backend._gripper_io(10.001)
                self.assertEqual(event['collision_scope'], 'arm_only')
                self.assertEqual(emit.call_args[0], ('gripper_wire',))
                self.assertEqual(emit.call_args[1]['collision_scope'], 'arm_only')
                self.assertEqual(backend._socket.sent, [expected])

    def test_flange_eg2_rejects_missing_arm_check_pose_change_and_invalid_wire_feedback(self):
        for issue in ('missing', 'rejected', 'pose changed', 'invalid position'):
            with self.subTest(issue=issue):
                backend = self.arm_only_gripper(1001 if issue == 'invalid position' else 1000)
                with patch('realman_motion_backend.time.monotonic', return_value=10.):
                    accepted, _ = backend.request_gripper('gripper-close', 10.14, 10.)
                    if issue == 'invalid position':
                        self.assertFalse(accepted)
                    else:
                        self.assertTrue(accepted)
                        if issue == 'missing':
                            del backend.planner.check_stationary_arm
                        elif issue == 'rejected':
                            backend.planner.check_stationary_arm.return_value = False
                        backend._run_gripper_plan(backend._gripper_plan_job(10.))
                        if issue == 'pose changed':
                            backend.gate.receive_feedback(ArmFeedback(10.001, (.005,)*6, (True,)*6, (0,)*6, (0,)))
                backend._gripper_io(10.002)
                backend.planner.check_gripper_sweep.assert_not_called()
                self.assertEqual(backend.gripper.command_count, 0)
                self.assertIsNone(backend.gripper.pending)
                self.assertFalse(any(s['command'].startswith('set_') for s in backend._socket.sent))

    def test_replacement_gripper_disables_only_tool_io(self):
        from realman_shadow_backend import CartesianBackend
        sock, feedback = Socket(), Feedback()
        with patch("realman_shadow_backend.PlanningRuntime") as runtime, \
                patch("realman_feedback_backend.FeedbackPreviewBackend", return_value=feedback), \
                patch("realman_motion_backend.verify_device_limits") as limits, \
                patch("realman_motion_backend.socket.socket", return_value=sock):
            runtime.return_value.start.return_value = Planner()
            arm = CartesianBackend("model", model_reviewed=True, allow_motion=True, gripper_disabled=True)
            arm.start()
            try:
                limits.assert_called_once()
                self.wait_for(lambda: arm.snapshot(time.monotonic())["ready"])
                for action in ("gripper-initialize", "gripper-open", "gripper-close"):
                    now = time.monotonic()
                    accepted, reason = arm.request_gripper(action, now+.1, now)
                    self.assertFalse(accepted)
                    self.assertIn("型号", reason)
                status = arm.gripper_snapshot(time.monotonic())
                self.assertFalse(status["available"] or status["ready"] or status["busy"] or status["can_initialize"])
                self.assertIn("型号", status["reason"])
                self.assertIsNone(status["position"])
                self.assertIsNone(status["max_model_position"])
                with arm.backend._lock:
                    self.assertIsNone(arm.backend._gripper_io(time.monotonic()))
                    self.assertIsNone(arm.backend._gripper_plan_job(time.monotonic()))
                self.assertEqual(sock.sent, [])
                self.submit(arm)
                self.wait_for(lambda: any(c["command"] == "movej_canfd" for c in sock.sent))
                feedback.error = 32768
                self.wait_for(lambda: arm.snapshot(time.monotonic())["fault"] is not None)
                self.wait_for(lambda: any(c["command"] == "set_arm_stop" for c in sock.sent))
                self.assertFalse(arm.snapshot(time.monotonic())["ready"])
            finally:
                arm.close()
            self.assertEqual({c["command"] for c in sock.sent}, {"movej_canfd", "set_arm_stop"})

    def test_live_transport_only_queries_gripper_without_explicit_request(self):
        sock = Socket()
        with patch("realman_motion_backend.socket.socket", return_value=sock):
            backend = RealmanMotionBackend(Planner(), allow_motion=True,
                calibration_verified=True, feedback=Feedback())
            backend.start()
            try:
                self.wait_for(lambda: backend.snapshot(time.monotonic())["ready"])
                readonly = {'get_tool_voltage', 'get_gripper_state'}
                self.assertTrue(all(c['command'] in readonly for c in sock.sent))
                self.submit(backend)
                self.wait_for(lambda: any(c["command"] == "movej_canfd" for c in sock.sent))
                backend.request_stop()
                self.wait_for(lambda: backend.snapshot(time.monotonic())["stop_complete"])
                count = len([c for c in sock.sent if c['command'] not in readonly])
                time.sleep(.03)
                self.assertEqual(len([c for c in sock.sent if c['command'] not in readonly]), count)
                self.assertEqual(set(c["command"] for c in sock.sent)-readonly, {"movej_canfd", "set_arm_stop"})
            finally:
                backend.close()
            self.assertTrue(sock.closed)

    def test_canceled_slow_plan_cannot_be_sent_after_stop(self):
        started, release = threading.Event(), threading.Event()
        class SlowPlanner(Planner):
            def step(self, *args):
                started.set()
                release.wait(1.)
                return super().step(*args)
        backend = RealmanMotionBackend(SlowPlanner(), calibration_verified=True, feedback=Feedback())
        backend.start()
        try:
            self.wait_for(lambda: backend.snapshot(time.monotonic())["ready"])
            self.submit(backend)
            self.assertTrue(started.wait(.5))
            backend.request_stop()
            release.set()
            time.sleep(.03)
            self.assertEqual(backend.snapshot(time.monotonic())["command_count"], 0)
        finally:
            release.set()
            backend.close()

    def test_joint_fault_stops_motion_and_remains_latched_after_feedback_recovers(self):
        feedback = Feedback()
        backend = RealmanMotionBackend(Planner(), calibration_verified=True, feedback=feedback)
        backend.start()
        try:
            self.wait_for(lambda: backend.snapshot(time.monotonic())["ready"])
            self.submit(backend)
            self.wait_for(lambda: backend.snapshot(time.monotonic())["command_count"] > 0)
            feedback.error = 32768
            self.wait_for(lambda: backend.snapshot(time.monotonic())["fault"] is not None)
            feedback.error = 0
            self.wait_for(lambda: backend.snapshot(time.monotonic())["stop_complete"])
            self.assertFalse(backend.snapshot(time.monotonic())["ready"])
            before = backend.snapshot(time.monotonic())["command_count"]
            self.submit(backend)
            time.sleep(.03)
            self.assertEqual(backend.snapshot(time.monotonic())["command_count"], before)
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
