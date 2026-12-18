"""Focused task-retry simulations: no threads, sockets, or device commands."""
import json
import math
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parents[2] / 'arm_teleop_v194/minipc'
if BASE.is_dir():
    sys.path.append(str(BASE))
if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None))

from realman_motion_backend import RealmanMotionBackend, STOW_IDLE_QUERY, STOW_RETRY_CODES
from realman_command_gate import STOP_FRAME
from realman_state import ArmFeedback
from realman_stow import StowControl

ZERO = (0.,)*6


class Config:
    identity = 'unchanged-saved-target'
    target_mdeg = (30000, 0, 0, 0, 0, 0)
    target = tuple(math.radians(v/1000.) for v in target_mdeg)
    warning = ''
    scope = 'fixture geometry'

    def check_bounds(self, joints, *args):
        if len(joints) != 6 or not all(math.isfinite(v) for v in joints):
            raise ValueError('bad measured joints')


class TaskRetryTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.frames = []
        self.emitter = self.enter(patch('realman_motion_backend.emit'))
        self.enter(patch('realman_motion_backend.time.monotonic', lambda: self.now))
        self.enter(patch('realman_motion_backend.socket.socket', side_effect=AssertionError('network forbidden')))
        self.enter(patch.dict(os.environ, {'M20_ARM_STOW_CONFIG': ''}))
        self.b = RealmanMotionBackend(SimpleNamespace(), allow_motion=True,
            calibration_verified=True, feedback=SimpleNamespace())
        self.b.stow = StowControl(Config())
        self.b.gripper = SimpleNamespace(model_blocker=None, snapshot=lambda now: {'busy': False})
        self.b.gate.connected = True
        self.b._last_io = self.now
        self.b._send = self.send
        self.feed()
        self.assertTrue(self.b.request_stow(self.now+.15, self.now)[0])
        self.plan()
        self.b._stow_io(self.now)
        self.assertEqual(len(self.motions()), 1)
        self.b.stow.receive({'command': 'movej', 'receive_state': True}, self.now)

    def enter(self, context):
        value = context.start()
        self.addCleanup(context.stop)
        return value

    def send(self, frame):
        self.frames.append(frame)
        return len(frame)

    def motions(self):
        return [json.loads(v) for v in self.frames if json.loads(v).get('command') == 'movej']

    def feed(self, dt=0., q=.2, renew=True, speed=ZERO):
        self.now += dt
        self.b._last_io = self.now
        feedback = ArmFeedback(self.now, (q, 0., 0., 0., 0., 0.), (True,)*6, (0,)*6, (0,),
                               joint_speed_deg_s=speed, joint_speed_raw=(0,)*6 if speed is not None else None)
        self.b.gate.receive_feedback(feedback)
        if renew and self.b._stow_task is not None:
            self.b.submit(ZERO, self.now+.15)
        return feedback

    def plan(self):
        job = self.b.stow.plan_job(self.b.gate.feedback, self.now)
        self.assertIsNotNone(job)
        result = dict(serial=job['serial'], config_id=Config.identity,
                      points=(Config.target_mdeg,), samples=5, scope=Config.scope)
        with patch('realman_motion_backend.plan_stow', return_value=result) as planner:
            self.b._run_stow_plan(job)
        return planner.call_args[0][2]['measured']

    def fail_retryable(self, code='MOTION_TIMEOUT'):
        self.b.stow.cancel('transient attempt failure', failed=True, code=code, retryable=True)
        self.b._stow_io(self.now)
        self.assertEqual(self.b._stow_task['phase'], 'RECOVERING')
        self.assertEqual(self.frames[-1], STOP_FRAME)

    def stop_ack(self):
        self.feed(.01)
        self.assertTrue(self.b.gate.receive_stop_reply({'command': 'set_arm_stop', 'arm_stop': True}, self.now))

    def wait_stable(self):
        for _ in range(12):
            self.feed(.05)
            self.b._stow_io(self.now)

    def test_one_task_replans_after_new_stop_stable_feedback_and_idle_then_completes(self):
        task_id = self.b._stow_task['id']
        deadline = self.b._stow_task['deadline']
        self.fail_retryable()
        self.stop_ack()
        self.wait_stable()
        self.assertEqual(len(self.motions()), 1, 'No move before idle response')
        self.assertEqual(self.frames[-1], STOW_IDLE_QUERY)
        self.b._stow_recovery_reply({'state': 'arm_current_trajectory', 'type': 'none'}, self.now)
        self.feed(.05, q=.2)
        self.b._stow_io(self.now)
        self.assertEqual(self.b._stow_task['attempt'], 2)
        self.assertEqual(self.b._stow_task['id'], task_id)
        self.assertEqual(self.b._stow_task['deadline'], deadline)
        self.assertEqual(self.plan(), (.2, 0., 0., 0., 0., 0.))
        self.b._stow_io(self.now)
        self.assertEqual(len(self.motions()), 2)
        self.assertTrue(all(v['joint'] == list(Config.target_mdeg) for v in self.motions()))
        self.b.stow.phase = 'COMPLETED'
        self.b.stow.stop_required = False
        self.b._stow_io(self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(self.b._stow_task['phase'], 'COMPLETED')
        self.assertFalse(self.b._stow_neutral_required)
        events = self.emitter.call_args_list
        self.assertEqual(sum(c.args[0] == 'arm_stow_request' for c in events), 1)
        self.assertTrue(all(c.kwargs['task_id'] == task_id for c in events if c.args[0] == 'arm_stow_task'))

    def test_recovery_cannot_use_preexisting_stop_ack_or_only_one_stable_sample(self):
        self.b.gate.stop_ack_at = self.now-1.
        self.fail_retryable()
        self.assertIsNone(self.b.gate.stop_ack_at)
        self.feed(.05)
        self.b._stow_io(self.now)
        self.assertNotIn(STOW_IDLE_QUERY, self.frames)
        self.stop_ack()
        self.feed(.05)
        self.b._stow_io(self.now)
        self.assertNotIn(STOW_IDLE_QUERY, self.frames)
        self.assertEqual(self.b._stow_task['attempt'], 1)

    def test_stop_nonzero_or_expired_lease_cancels_the_entire_task(self):
        for cause in ('stop', 'nonzero', 'lease'):
            with self.subTest(cause=cause):
                # Each scenario uses one fresh fixture; none sends a real command.
                if cause != 'stop':
                    self.setUp()
                self.fail_retryable()
                if cause == 'stop':
                    self.b.request_stop()
                elif cause == 'nonzero':
                    self.b.submit((.01, 0., 0., 0., 0., 0.), self.now+.15)
                else:
                    self.now += .2
                    self.feed(renew=False)
                    self.b._stow_io(self.now)
                self.assertFalse(self.b._stow_task['active'])
                self.assertEqual(self.b._stow_task['phase'], 'CANCELLED')
                self.assertEqual(len(self.motions()), 1)

    def test_hard_fault_and_unaccepted_motion_timeout_never_retry(self):
        self.assertEqual(STOW_RETRY_CODES, {'START_DRIFT', 'IO_DELAY', 'MOTION_TIMEOUT', 'IDLE_QUERY_TIMEOUT'})
        self.b.stow.cancel('real overspeed', failed=True, code='DEVICE_OVERSPEED', retryable=True)
        self.b._stow_io(self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(self.b._stow_task['attempt'], 1)
        self.assertEqual(len(self.motions()), 1)
        self.setUp()
        self.b.stow.accepted = False
        self.b.stow.cancel('unacknowledged motion', failed=True, code='MOTION_TIMEOUT', retryable=True)
        self.b._stow_io(self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(self.b._stow_task['attempt'], 1)

    def test_retryable_label_cannot_hide_native_overspeed_or_unknown_ack(self):
        for cause in ('overspeed', 'unknown_ack'):
            with self.subTest(cause=cause):
                if cause == 'unknown_ack':
                    self.setUp()
                    self.b.stow.accepted = False
                else:
                    self.feed(speed=(999., 0., 0., 0., 0., 0.))
                self.b.stow.cancel('scheduling delay', failed=True, code='IO_DELAY', retryable=True)
                self.b._stow_io(self.now)
                self.assertFalse(self.b._stow_task['active'])
                self.assertEqual(self.b._stow_task['phase'], 'FAILED')
                self.assertTrue(self.b.stow.stop_required)
                self.assertEqual(self.b._stow_task['attempt'], 1)
                self.assertEqual(len(self.motions()), 1)

    def test_unknown_write_is_terminal_and_not_reissued(self):
        self.fail_retryable()
        self.stop_ack()
        self.b._send = lambda frame: len(frame)-1
        self.wait_stable()
        self.assertFalse(self.b._stow_task['active'])
        self.assertFalse(self.b.gate.connected)
        self.assertEqual(self.b._stow_task['attempt'], 1)
        self.assertEqual(len(self.motions()), 1)

    def test_transient_hard_fault_during_recovery_latches_even_after_normal_feedback(self):
        for cause in ('overspeed', 'path_box'):
            with self.subTest(cause=cause):
                if cause == 'path_box':
                    self.setUp()
                self.fail_retryable()
                self.stop_ack()
                if cause == 'overspeed':
                    self.feed(.05, speed=(999., 0., 0., 0., 0., 0.))
                else:
                    self.feed(.05, q=1.)
                self.b._stow_io(self.now)
                self.assertFalse(self.b._stow_task['active'])
                self.assertEqual(self.b._stow_task['phase'], 'FAILED')
                for _ in range(4):
                    self.feed(.05)
                    self.b._stow_io(self.now)
                self.assertFalse(self.b._stow_task['active'])
                self.assertTrue(self.b.stow.stop_required)
                self.assertEqual(self.frames.count(STOP_FRAME), 2, 'New hard fault requires a new STOP')
                self.assertEqual(self.b._stow_task['attempt'], 1)
                self.assertEqual(len(self.motions()), 1)

    def test_old_timed_out_idle_reply_is_drained_and_never_proves_recovery_idle(self):
        self.b.stow.query_at = self.now-.7
        self.b.stow.trajectory_none = False
        self.fail_retryable('IDLE_QUERY_TIMEOUT')
        self.stop_ack()
        self.wait_stable()
        self.assertNotIn(STOW_IDLE_QUERY, self.frames, 'Do not overlap indistinguishable idle queries')
        self.b._stow_recovery_reply({'state': 'arm_current_trajectory', 'type': 'none'}, self.now)
        self.assertFalse(self.b._stow_task['recovery']['idle'])
        self.feed(.05)
        self.b._stow_io(self.now)
        self.assertEqual(self.frames[-1], STOW_IDLE_QUERY)
        self.assertEqual(self.b._stow_task['attempt'], 1)
        self.b._stow_recovery_reply({'state': 'arm_current_trajectory', 'type': 'none'}, self.now)
        self.feed(.05)
        self.b._stow_io(self.now)
        self.assertEqual(self.b._stow_task['attempt'], 2)
        self.assertEqual(len(self.motions()), 1, 'Attempt two still requires a new path plan')

    def test_late_new_idle_reply_is_not_fresh_confirmation(self):
        self.fail_retryable()
        self.stop_ack()
        self.wait_stable()
        self.assertEqual(self.frames[-1], STOW_IDLE_QUERY)
        # Heartbeat/UDP may still arrive while an I/O poll is delayed. A response
        # read before that next poll must not bypass the query's own deadline.
        self.now += self.b.stow.ACK_TIMEOUT+.01
        self.b._stow_task['until'] = self.now+.15
        self.feed(renew=False)
        self.b._stow_recovery_reply({'state': 'arm_current_trajectory', 'type': 'none'}, self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(self.b._stow_task['phase'], 'FAILED')
        self.assertEqual(self.b._stow_task['attempt'], 1)
        self.assertEqual(len(self.motions()), 1)

    def test_original_180_second_deadline_is_not_extended_by_renewal(self):
        deadline = self.b._stow_task['deadline']
        self.fail_retryable()
        self.b._stow_task['until'] = deadline+.1
        self.now = deadline
        self.feed(renew=False)
        self.b._stow_io(self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(self.b._stow_task['deadline'], deadline)
        self.assertEqual(self.b._stow_task['phase'], 'FAILED')
        self.assertEqual(len(self.motions()), 1)

    def test_missing_native_speed_or_busy_idle_reply_ends_recovery(self):
        self.fail_retryable()
        self.stop_ack()
        self.feed(.05, speed=None)
        self.b._stow_io(self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.setUp()
        self.fail_retryable()
        self.stop_ack()
        self.wait_stable()
        self.b._stow_recovery_reply({'state': 'arm_current_trajectory', 'type': 'joint'}, self.now)
        self.assertFalse(self.b._stow_task['active'])
        self.assertEqual(len(self.motions()), 1)


if __name__ == '__main__':
    unittest.main()
