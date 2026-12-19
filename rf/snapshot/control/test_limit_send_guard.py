"""RF latest-feedback limit regressions; memory transport, no device I/O."""
import json
import math
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4,
                                                    flock=lambda *args: None))

from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback


LOW, HIGH = -3.106, 2.5307


class LimitPlanner:
    """An in-bounds fixed tiny step; feedback may change during calculation."""
    def __init__(self):
        self.after_step = None

    def strict_position_blocker(self, joints):
        if not LOW <= joints[2] <= HIGH:
            return 'J3 latest feedback is outside strict model limits'
        return None

    def step(self, measured, previous, twist, dt, deadline):
        target = list(previous)
        target[0] += math.radians(.001)
        if self.after_step is not None:
            self.after_step()
        return SimpleNamespace(joints=tuple(target), scale=1., elapsed_s=.001)


class LimitSendGuardTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.frames = []
        self.enter(patch('realman_motion_backend.socket.socket',
                         side_effect=AssertionError('device I/O forbidden')))
        self.enter(patch('realman_motion_backend.time.monotonic', lambda: self.now))
        self.enter(patch('realman_motion_backend.emit'))
        self.enter(patch('realman_motion_backend.STREAM_COMMAND', 'movej_canfd'))
        self.enter(patch('realman_motion_backend.StowConfig.from_environment',
                         return_value=(None, 'not used by this test')))
        self.planner = LimitPlanner()
        self.backend = RealmanMotionBackend(self.planner, allow_motion=True,
            calibration_verified=True, gripper_disabled=True,
            feedback=SimpleNamespace())
        self.backend.gate.connected = True
        self.backend._last_io = self.now
        self.backend._send = self.send
        self.backend._feedback = Mock()
        self.backend._read_replies = Mock()
        self.backend._gripper_io = Mock(return_value=None)
        self.backend._recover_stow_stop = Mock()
        self.backend.request_reconnect = Mock()
        self.backend._limit_reported_phase = self.backend.limit_recovery.phase
        self.backend._stow_reported_phase = self.backend.stow.phase
        self.backend._metrics_at = self.now
        # Run the real loop body once, synchronously; never start worker threads.
        self.backend._stop.wait = lambda delay: self.backend._stop.set()
        self.feed(0.)

    def enter(self, context):
        value = context.start()
        self.addCleanup(context.stop)
        return value

    def feed(self, joint3):
        q = (0., 0., joint3, 0., 0., 0.)
        self.backend.gate.receive_feedback(ArmFeedback(self.now, q, (True,)*6,
            (0,)*6, (0,), joint_speed_deg_s=(0.,)*6))

    def send(self, frame):
        self.frames.append(json.loads(frame))
        return len(frame)

    def submit(self):
        self.assertTrue(self.backend.gate.submit((.001, 0., 0., 0., 0., 0.),
                                                self.now+.15, self.now))

    def run_plan_once(self):
        self.backend._stop.clear()
        self.backend._plan_loop()

    def run_io_once(self):
        self.backend._stop.clear()
        self.backend._io_loop()

    def motions(self):
        return [frame for frame in self.frames if frame['command'] != 'set_arm_stop']

    def test_feedback_crosses_limit_during_ik_result_is_not_accepted(self):
        for inside, outside in ((LOW+.001, LOW-.001), (HIGH-.001, HIGH+.001)):
            with self.subTest(outside=outside):
                gate = self.backend.gate
                gate.motion_blocked = None
                self.feed(inside)
                self.submit()
                self.planner.after_step = lambda q=outside: self.feed(q)
                self.run_plan_once()
                self.assertIsNone(gate.pending)
                self.assertIn('J3', gate.motion_blocked)
                self.assertIsNone(gate.fault)
                self.assertEqual(gate.command_count, 0)
                self.assertEqual(self.frames, [])

    def test_feedback_crosses_limit_after_accept_before_write_only_stop_is_sent(self):
        self.feed(LOW+.001)
        self.submit()
        self.run_plan_once()
        gate = self.backend.gate
        self.assertIsNotNone(gate.pending)
        # A prior command is moving; the pending next target must be discarded.
        gate.moving = True
        gate.last_send = gate.last_plan_activity = self.now-.025
        self.now += .01
        self.backend._feedback.side_effect = lambda: self.feed(LOW-.001)
        self.run_io_once()
        self.assertEqual(self.motions(), [])
        self.assertEqual([f['command'] for f in self.frames], ['set_arm_stop'])
        self.assertIsNone(gate.pending)
        self.assertIn('J3', gate.motion_blocked)
        self.assertIsNone(gate.fault)
        self.assertEqual(gate.command_count, 0)

    def test_inside_feedback_keeps_normal_plan_and_send_available(self):
        self.submit()
        self.run_plan_once()
        self.assertIsNotNone(self.backend.gate.pending)
        self.now += .01
        self.feed(0.)
        self.run_io_once()
        self.assertEqual(len(self.motions()), 1)
        self.assertIn(self.motions()[0]['command'], ('movej_canfd', 'movej_follow'))
        self.assertEqual(self.motions()[0]['joint'][0], 1)
        self.assertEqual(self.backend.gate.command_count, 1)
        self.assertIsNone(self.backend.gate.motion_blocked)
        self.assertIsNone(self.backend.gate.fault)

    def test_explicit_joint_owners_are_not_blocked_by_normal_limit_guard(self):
        self.feed(LOW-.001)
        for owner, dispatch in (('_limit_owned', '_limit_recovery_io'),
                                ('_stow_owned', '_stow_io')):
            with self.subTest(owner=owner), \
                    patch.object(self.backend, owner, return_value=True), \
                    patch.object(self.backend, dispatch, return_value=None) as call, \
                    patch.object(self.backend.gate, 'transmit') as normal_send:
                self.assertTrue(self.backend._normal_limit_guard(self.now))
                self.assertIsNone(self.backend.gate.motion_blocked)
                self.run_io_once()
                call.assert_called_once_with(self.now)
                normal_send.assert_not_called()
                self.assertIsNone(self.backend.gate.fault)
        self.assertEqual(self.frames, [])


if __name__ == '__main__':
    unittest.main()
