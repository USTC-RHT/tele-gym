"""New recovery integration only: real state machines, in-memory transport.

No backend constructor/start, ROS, SDK or hardware is used. Socket creation and
thread startup are forbidden explicitly for every test.
"""
import json
import math
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform == 'win32':
    # Transitive CLI-only imports; these stubs are never used as I/O evidence.
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *a: None))
    sys.modules.setdefault('termios', SimpleNamespace())

from realman_command_gate import ArmCommandGate
from realman_limit_recovery import RecoveryConfig, RecoveryControl, diagnose_limits, plan_recovery
from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback
from realman_stow import StowControl


def radians(values):
    return tuple(math.radians(v) for v in values)


class LimitRecoveryBackendTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.q = radians((-4.349, 88.786, -178.199, 30.677, -13.555, -31.418))
        self.config = RecoveryConfig((-3.106,)*5+(-6.28,),
            (3.106, 3.106, 2.5307, 3.106, 3.106, 6.28),
            radians((-178.,)*5+(-360.,)), radians((178.,178.,145.,178.,178.,360.)), 'fixture')
        for target, value in [('time.monotonic', lambda: self.now),
                              ('socket.socket', Mock(side_effect=AssertionError('network forbidden'))),
                              ('threading.Thread.start', Mock(side_effect=AssertionError('threads forbidden')))]:
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.events = []
        for module in ('realman_recovery_backend', 'realman_motion_backend'):
            p = patch(module+'.emit', lambda kind, **data: self.events.append((kind, data)))
            p.start()
            self.addCleanup(p.stop)
        b = self.b = RealmanMotionBackend.__new__(RealmanMotionBackend)
        b.simulation = b._closing = False
        b._lock, b._stop = threading.RLock(), threading.Event()
        b.gate = ArmCommandGate(calibration_verified=True)
        b.gate.connected = True
        b.limit_recovery = RecoveryControl(self.config)
        b._limit_neutral_required = False
        b._limit_completed_at = b._limit_reported_phase = None
        b.stow = StowControl(None)
        b._stow_task = None
        b._stow_neutral_required = False
        b._stow_speed_setup_error = None
        b._gripper_proof = b._last_target = None
        b.gripper = SimpleNamespace(model_blocker=None, enabled=True,
            snapshot=lambda now: {'busy': False}, receive=lambda reply, now: False)
        b.planner = SimpleNamespace(ik=SimpleNamespace(offsets=(0.,)*6), collision_check=lambda q: True)
        b._buffer = b''
        b._transport_error = None
        self.frames = []
        def send(frame):
            payload = json.loads(frame)
            if payload['command'] == 'movej':
                # At-most-once bookkeeping must precede even an uncertain write.
                self.assertEqual(b.limit_recovery.command_count, 1)
                self.assertIsNotNone(b.limit_recovery.sent_at)
            self.frames.append(payload)
            return len(frame)
        self.send = send
        b._socket = SimpleNamespace(send=send)
        self.feedback(self.q)

    def feedback(self, q=None, at=None, speed=(0.,)*6):
        self.b.gate.feedback = ArmFeedback(self.now if at is None else at,
            self.q if q is None else tuple(q), (True,)*6, (0,)*6, (0,), speed)
        self.b._last_io = self.now

    def tick(self, t, q=None, renew=True, speed=(0.,)*6):
        self.now = t
        self.feedback(q, speed=speed)
        if renew:
            self.b.renew_limit_recovery(t+.15, t)
        return self.b._limit_recovery_io(t)

    def planning(self):
        self.assertTrue(self.b.request_limit_recovery(10.15, 10.)[0])
        for t in (10.01, 10.09, 10.17):
            self.tick(t)
        self.assertEqual(self.b.limit_recovery.phase, 'PLANNING')
        self.now = 10.18
        self.feedback()
        return self.b.limit_recovery.plan_job(self.b.gate.feedback, self.now)

    def moving(self):
        job = self.planning()
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase, 'MOVING')
        self.assertEqual(self.frames, [])
        return job

    def reply(self, reply, t):
        self.now = t
        chunks = [(json.dumps(reply)+'\r\n').encode()]
        def recv(size):
            if chunks:
                return chunks.pop(0)
            raise BlockingIOError()
        self.b._socket.recv = recv
        self.b._read_replies()

    def commands(self, command):
        return [p for p in self.frames if p['command'] == command]

    def completed_waiting_stop(self):
        self.moving()
        self.assertEqual(self.tick(10.19), 'limit_recovery_motion')
        self.reply(dict(command='movej', receive_state=True), 10.20)
        self.reply(dict(state='current_trajectory_state', device=0, trajectory_state=True), 10.21)
        target = self.b.limit_recovery.target
        for t in (10.22, 10.23, 10.24):
            self.tick(t, target)
        self.assertEqual(len(self.commands('get_arm_current_trajectory')), 1)
        self.reply(dict(state='arm_current_trajectory', type='none'), 10.245)
        self.assertEqual(self.tick(10.25, target), 'stop')
        self.assertEqual(self.b.limit_recovery.phase, 'COMPLETED')
        self.assertTrue(self.b._limit_owned())
        self.assertTrue(self.b._limit_neutral_required)
        return target

    def test_request_guards_and_invalidates_old_cartesian_work(self):
        old_generation, old_revision = self.b.gate.generation, self.b.gate.revision
        for change in ('stale', 'native_missing', 'busy', 'simulation', 'pending', 'disconnected'):
            with self.subTest(change=change):
                if change == 'stale': self.feedback(at=9.8)
                elif change == 'native_missing': self.feedback(speed=None)
                elif change == 'busy': self.b.gripper.snapshot = lambda now: {'busy': True}
                elif change == 'simulation': self.b.simulation = True
                elif change == 'pending': self.b.gate.pending = object()
                elif change == 'disconnected': self.b.gate.connected = False
                self.assertFalse(self.b.request_limit_recovery(10.15, 10.)[0])
                self.feedback()
                self.b.gripper.snapshot = lambda now: {'busy': False}
                self.b.simulation, self.b.gate.connected, self.b.gate.pending = False, True, None
        self.assertFalse(self.b.request_limit_recovery(10.2, 10.)[0])
        self.assertTrue(self.b.request_limit_recovery(10.15, 10.)[0])
        self.assertGreater(self.b.gate.generation, old_generation)
        self.assertGreater(self.b.gate.revision, old_revision)
        self.assertIsNone(self.b.gate.pending)
        self.assertEqual(self.b.gate.twist, (0.,)*6)
        self.assertFalse(self.b.request_limit_recovery(10.15, 10.)[0])
        self.assertEqual(self.b.limit_recovery.serial, 1)
        self.assertEqual(sum(k == 'arm_limit_recovery_request' for k, _ in self.events), 1)

    def test_completed_requires_real_stop_new_feedback_and_new_neutral(self):
        target = self.completed_waiting_stop()
        self.assertEqual(len(self.commands('movej')), 1)
        self.assertEqual(self.commands('movej')[0]['v'], 3)
        self.assertEqual(len(self.commands('set_arm_stop')), 1)
        self.assertFalse(self.b.confirm_limit_recovery_neutral(10.25, 10.4, 10.25))
        self.reply(dict(command='set_arm_stop', arm_stop=True), 10.26)
        self.now = 10.265
        self.b._limit_recovery_io(self.now)  # UDP still predates STOP ACK.
        self.assertTrue(self.b._limit_owned())
        for t in (10.27,10.35):
            self.tick(t,target,renew=False)
            self.assertTrue(self.b._limit_owned())
        self.tick(10.43,target,renew=False)
        self.assertFalse(self.b._limit_owned())
        self.assertTrue(self.b._limit_neutral_required)
        self.b.submit((.01,0.,0.,0.,0.,0.), self.now+.15)
        self.assertEqual(self.b.gate.twist, (0.,)*6)
        self.assertIsNone(self.b.gate.plan_job(self.now))
        self.assertFalse(self.b.confirm_limit_recovery_neutral(10.25,self.now+.15,self.now))
        self.assertTrue(self.b.confirm_limit_recovery_neutral(self.now,self.now+.15,self.now))
        self.assertFalse(self.b._limit_neutral_required)
        self.assertIsNone(self.b.gate.transmit(self.now, self.b._send))
        self.b.submit((.01,0.,0.,0.,0.,0.), self.now+.15)
        self.assertEqual(self.b.gate.twist, (.01,0.,0.,0.,0.,0.))
        self.assertEqual(len(self.commands('movej')), 1)

    def test_mutual_exclusion_and_nonzero_cancels_without_transmitting_it(self):
        self.moving()
        self.assertFalse(self.b.request_stow(10.3,self.now)[0])
        self.assertFalse(self.b.request_gripper('open',10.3,self.now)[0])
        self.assertIsNone(self.b._gripper_io(self.now))
        self.b.submit((.01,0.,0.,0.,0.,0.), 10.3)
        self.assertEqual(self.b.limit_recovery.phase, 'CANCELLED')
        self.assertEqual(self.b.gate.twist, (0.,)*6)
        self.tick(10.19, renew=False)
        self.assertTrue(self.b._limit_neutral_required)
        self.assertEqual(self.commands('movej'), [])

    def test_partial_write_marks_attempt_and_never_replays_after_reconnect(self):
        self.moving()
        self.b._socket.send = lambda frame: (self.send(frame), len(frame)-1)[1]
        self.tick(10.19)
        self.assertEqual(self.b.limit_recovery.phase, 'FAILED')
        self.assertFalse(self.b.gate.connected)
        self.assertEqual(self.b.limit_recovery.command_count, 1)
        self.tick(10.20, renew=False)
        self.assertEqual(len(self.frames), 1)  # No STOP appended to partial JSON.
        self.b._socket.send = self.send
        self.b.gate.transport_reconnected()
        self.tick(10.21, renew=False)
        self.reply(dict(command='set_arm_stop',arm_stop=True),10.22)
        for t in (10.23,10.31,10.39):
            self.tick(t,renew=False)
        self.assertFalse(self.b._limit_owned())
        self.assertTrue(self.b._limit_neutral_required)
        self.assertFalse(self.b.renew_limit_recovery(self.now+.15,self.now))
        self.assertEqual(len(self.commands('movej')),1)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')

    def test_cancelled_or_changed_serial_plan_cannot_commit(self):
        job = self.planning()
        self.b.request_stop()
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase,'CANCELLED')
        self.assertIsNone(self.b.limit_recovery.next_frame())
        self.assertEqual(self.frames,[])
        # A late plan from another serial cannot mutate a newly waiting task.
        self.b.limit_recovery.phase = 'PLANNING'
        self.b.limit_recovery.serial += 1
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase,'PLANNING')
        self.assertIsNone(self.b.limit_recovery.plan)

    def test_collision_invalid_and_plan_proof_mismatch_never_send(self):
        job = self.planning()
        self.b.planner.collision_check = lambda q: False
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')
        self.assertEqual(self.frames,[])
        # Wrong result identity is rejected by the real state machine too.
        c = RecoveryControl(self.config)
        c.phase, c.serial, c.until = 'PLANNING', job['serial'], 10.33
        c.diagnostic = self.b.limit_recovery.diagnostic
        c.target = self.b.limit_recovery.target
        self.b.planner.collision_check = lambda q: True
        proof = plan_recovery(self.b.planner,self.config,job,clock=lambda:self.now)
        proof['config_id'] = 'wrong-model'
        self.assertFalse(c.accept_plan(job,proof,self.b.gate.feedback,self.now))
        self.assertEqual(c.phase,'FAILED')

    def test_input_expiry_or_stale_feedback_stops_once_no_restart(self):
        self.moving()
        self.tick(10.19)
        self.now = 10.20
        self.feedback(at=10.0)
        self.b._limit_recovery_io(self.now)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')
        self.assertEqual(len(self.commands('set_arm_stop')),1)
        self.tick(10.21,renew=False)
        self.assertFalse(self.b.renew_limit_recovery(10.35,self.now))
        self.assertEqual(len(self.commands('movej')),1)
        self.assertEqual(len(self.commands('set_arm_stop')),1)

    def test_first_wire_rechecks_outer_envelope_after_plan_acceptance(self):
        job = self.planning()
        shifted = list(self.q)
        shifted[2] -= math.radians(.006)
        self.feedback(shifted)
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase,'MOVING')
        # Another small drift is inside the live monotonic tolerance but is now
        # outside the actual collision-checked outer-start envelope.
        shifted[2] -= math.radians(.006)
        self.tick(10.19,shifted)
        self.assertEqual(self.commands('movej'),[])
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')

    def test_stop_ack_with_native_motion_cannot_release_recovery_latch(self):
        self.moving()
        self.tick(10.19)
        self.b.request_stop()
        self.tick(10.20,renew=False)
        self.reply(dict(command='set_arm_stop',arm_stop=True),10.21)
        self.tick(10.22,renew=False,speed=(0.,0.,1.,0.,0.,0.))
        self.assertTrue(self.b._limit_owned())
        self.assertFalse(self.b.confirm_limit_recovery_neutral(10.22,10.35,10.22))
        self.assertTrue(self.b._limit_neutral_required)
        self.assertEqual(len(self.commands('movej')),1)

    def test_expired_input_and_late_ack_are_terminal_without_retry(self):
        self.moving()
        self.tick(10.19)
        self.b.limit_recovery.until = 10.20
        self.tick(10.20,renew=False)
        self.assertEqual(self.b.limit_recovery.phase,'CANCELLED')
        self.assertEqual(len(self.commands('set_arm_stop')),1)
        self.assertFalse(self.b.renew_limit_recovery(10.35,self.now))
        self.reply(dict(command='movej',receive_state=True),10.21)
        self.assertEqual(self.b.limit_recovery.phase,'CANCELLED')
        self.assertEqual(len(self.commands('movej')),1)

    def test_pre_motion_rejection_can_complete_its_stop_cleanup(self):
        job = self.planning()
        self.b.planner.collision_check = lambda q: False
        self.b._run_limit_recovery_plan(job)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')
        self.assertEqual(self.tick(10.19,renew=False),'stop')
        self.reply(dict(command='set_arm_stop',arm_stop=True),10.20)
        for t in (10.21,10.29,10.37):
            self.tick(t,renew=False)
        self.assertFalse(self.b._limit_owned())
        self.assertTrue(self.b.confirm_limit_recovery_neutral(self.now,self.now+.15,self.now))
        self.assertEqual(self.commands('movej'),[])
        self.assertEqual(len(self.commands('set_arm_stop')),1)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')

    def test_failed_recovery_transport_gets_one_stop_only_rescue_without_clearing_fault(self):
        self.moving()
        self.b._socket.send = lambda frame: (self.send(frame), len(frame)-1)[1]
        self.tick(10.19)
        b = self.b
        b._started = True  # Does not call start or construct a thread/socket.
        b.bind, b.peer = '192.0.2.10', '192.0.2.18'
        b._stow_stop_recovery_serial = b._stow_stop_recovery_result = None
        b._stow_stop_recovery_active = False
        closed, rescue_frames, destinations = [], [], []
        b._socket.close = lambda: closed.append('old')
        def factory(*args):
            self.assertEqual(closed,['old'])
            self.assertFalse(b._lock._is_owned())
            def send(frame):
                rescue_frames.append(json.loads(frame))
                return len(frame)
            return SimpleNamespace(settimeout=lambda value: self.assertLessEqual(value,.25),
                bind=lambda value: destinations.append(('bind',value)),
                connect=lambda value: destinations.append(('connect',value)), send=send,
                recv=lambda size: b'{"command":"set_arm_stop","arm_stop":true}\r\n',
                close=lambda:closed.append('rescue'))
        with patch('realman_motion_backend.socket.socket',side_effect=factory) as constructor:
            result = b._recover_stow_stop(recovery=True)
            self.assertIsNone(b._recover_stow_stop(recovery=True))
            self.assertEqual(constructor.call_count,1)
        self.assertEqual(rescue_frames,[{'command':'set_arm_stop'}])
        self.assertEqual(destinations,[('bind',('192.0.2.10',0)),('connect',('192.0.2.18',8080))])
        self.assertTrue(result['acknowledged'])
        self.assertFalse(result['physical_stop_confirmed'])
        self.assertFalse(b.gate.connected)
        self.assertIsNotNone(b.gate.fault)
        self.assertTrue(b.limit_recovery.stop_required)
        self.assertTrue(b._limit_neutral_required)
        self.assertEqual(len(self.commands('movej')),1)

    def test_query_partial_write_fails_stops_and_records_serializable_event_without_replay(self):
        self.moving()
        self.tick(10.19)
        self.reply(dict(command='movej',receive_state=True),10.20)
        self.reply(dict(state='current_trajectory_state',device=0,trajectory_state=True),10.21)
        target = self.b.limit_recovery.target
        for t in (10.22,10.23):
            self.tick(t,target)
        def partial_query(frame):
            self.assertEqual(json.loads(frame)['command'],'get_arm_current_trajectory')
            self.send(frame)
            return len(frame)-1
        self.b._socket.send = partial_query
        self.tick(10.24,target)
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')
        self.assertTrue(self.b.limit_recovery.stop_required)
        self.assertFalse(self.b.gate.connected)
        self.assertTrue(self.b._limit_neutral_required)
        failures = [data for kind,data in self.events if kind == 'arm_limit_recovery_query_failed']
        self.assertEqual(len(failures),1)
        self.assertEqual(failures[0]['request_id'],self.b.limit_recovery.serial)
        self.assertTrue(failures[0]['reason'])
        self.assertNotIn('wire',failures[0])
        self.assertEqual(json.loads(json.dumps(failures[0])),failures[0])
        wire_events = [data for kind,data in self.events if kind == 'arm_limit_recovery_wire']
        self.assertEqual(len(wire_events),1)
        self.assertTrue(wire_events[0]['ok'])  # Only the original MOVEJ is a motion event.
        self.tick(10.25,target,renew=False)
        self.assertEqual(len(self.frames),2)  # No STOP appended to incomplete query JSON.
        self.b._socket.send = self.send
        self.b.gate.transport_reconnected()
        self.assertEqual(self.tick(10.26,target,renew=False),'stop')
        self.reply(dict(command='set_arm_stop',arm_stop=True),10.27)
        for t in (10.28,10.36,10.44):
            self.tick(t,target,renew=False)
        self.assertFalse(self.b._limit_owned())
        self.assertFalse(self.b.renew_limit_recovery(self.now+.15,self.now))
        self.assertEqual(self.b.limit_recovery.phase,'FAILED')
        self.assertEqual(len(self.commands('movej')),1)
        self.assertEqual(len(self.commands('get_arm_current_trajectory')),1)
        self.assertEqual(len(self.commands('set_arm_stop')),1)

    def test_snapshot_after_handoff_clears_obsolete_violation_but_keeps_last_result(self):
        recovery = self.b.limit_recovery
        recovery.diagnostic = diagnose_limits(self.q,self.config)
        recovery.phase, recovery.reason, recovery.serial = 'COMPLETED','previous J3 recovery completed',9
        self.b._limit_neutral_required = False
        current = list(self.q)
        current[2] = math.radians(-176.960)
        self.feedback(current)
        state = self.b.limit_recovery_snapshot(self.now)
        self.assertEqual(state['phase'],'IDLE')
        self.assertEqual(state['progress'],0.)
        self.assertFalse(state['active'])
        self.assertFalse(state['requires_recenter'])
        self.assertFalse(state['can_start'])
        self.assertIsNone(state['joint_index'])
        self.assertIsNone(state['target_deg'])
        self.assertEqual(state['excess_deg'],0.)
        self.assertNotIn('J3',state['reason'])
        self.assertEqual(state['last_result'],dict(phase='COMPLETED',
            reason='previous J3 recovery completed',request_id=9))
        self.assertEqual(recovery.phase,'COMPLETED')
        self.assertEqual(self.frames,[])

    def test_snapshot_next_joint_violation_shows_current_joint_and_new_target(self):
        recovery = self.b.limit_recovery
        recovery.diagnostic = diagnose_limits(self.q,self.config)
        recovery.phase, recovery.reason, recovery.serial = 'COMPLETED','previous J3 recovery completed',9
        self.b._limit_neutral_required = False
        current = list(self.q)
        current[2], current[3] = math.radians(-176.960), math.radians(178.200)
        self.feedback(current)
        state = self.b.limit_recovery_snapshot(self.now)
        self.assertEqual(state['phase'],'IDLE')
        self.assertEqual(state['joint_index'],3)
        self.assertTrue(state['can_start'])
        self.assertAlmostEqual(state['current_deg'][3],178.200)
        self.assertAlmostEqual(state['target_deg'][3],176.960)
        self.assertAlmostEqual(state['target_deg'][2],-176.960)
        self.assertGreater(state['excess_deg'],.23)
        self.assertIn('J4',state['reason'])
        self.assertNotIn('J3',state['reason'])
        self.assertEqual(state['last_result']['request_id'],9)
        self.assertEqual(recovery.diagnostic['joint_index'],2)
        self.assertEqual(recovery.phase,'COMPLETED')
        self.assertEqual(self.frames,[])


if __name__ == '__main__':
    unittest.main()
