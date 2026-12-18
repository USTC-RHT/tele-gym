"""Finite gripper control with fake time and writes; no robot/network calls."""
import json
import unittest
from unittest.mock import patch

from realman_gripper import GripperControl, MAX_MODEL_POSITION
from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback


def state(**overrides):
    result = dict(command='get_gripper_state', status=1, enable=1, error=0,
                  mode=2, actpos=0, current_force=0)
    result.update(overrides)
    return result


class GripperTests(unittest.TestCase):
    def test_reconnect_preserves_unknown_action_and_model_latch_until_fresh_queries(self):
        g = self.ready()
        self.dispatch(g)
        g.out_of_model_position = 990
        g.sent('get_gripper_state', 10.03)
        g.transport_reconnected()
        self.assertIsNone(g.pending)
        self.assertIsNotNone(g.sent_at)
        self.assertEqual(g.state, 'UNKNOWN')
        self.assertEqual(g.query, {})
        self.assertIsNone(g.feedback_at)
        self.assertIsNone(g.voltage_at)
        self.assertEqual(g.out_of_model_position, 990)
        self.assertNotEqual(g.next_frame(10.04, True)[0], 'action')
        self.assertFalse(g.receive(state(), 10.05))  # Reply from old transport.
        g.sent('get_tool_voltage', 10.06)
        g.receive(dict(state='tool_voltage_state', voltage_type=3), 10.07)
        for at in (10.1, 10.2, 10.3): self.sample(g, at)
        self.assertIsNone(g.sent_at)
        self.assertIsNone(g.model_blocker)
        self.assertEqual(g.state, 'REJECTED')

    def ready(self):
        g = GripperControl()
        g.sent('get_tool_voltage', 9.98)
        g.receive(dict(state='tool_voltage_state', voltage_type=3), 9.99)
        self.sample(g, 10.)
        self.assertTrue(g.snapshot(10.01)['ready'])
        return g

    def sample(self, g, now, **updates):
        g.sent('get_gripper_state', now)
        g.receive(state(**updates), now+.001)

    def dispatch(self, g, action='gripper-open'):
        self.assertTrue(g.request(action, 10.15, 10.01)[0])
        kind, payload = g.next_frame(10.02, True)
        self.assertEqual(kind, 'action')
        g.sent(kind, 10.02)
        return json.loads(payload)

    def test_offline_disables_only_gripper_and_never_writes_power(self):
        g = self.ready()
        self.sample(g, 10.02, status=0, enable=0, mode=0)
        status = g.snapshot(10.03)
        self.assertFalse(status['ready'])
        self.assertFalse(status['busy'])
        self.assertEqual(status['state'], 'UNINITIALIZED')
        self.assertFalse(g.request('gripper-open', 10.17, 10.03)[0])
        self.assertEqual(g.command_count, 0)

    def test_initialization_is_explicit_empty_open_and_needs_online_completion(self):
        g = self.ready()
        self.sample(g, 10.005, status=0, enable=0, mode=0)
        status = g.snapshot(10.01)
        self.assertTrue(status['can_initialize'])
        self.assertFalse(status['ready'])
        self.assertEqual(self.dispatch(g, 'gripper-initialize'),
                         dict(command='set_gripper_position', position=714, block=False))
        g.receive(dict(command='set_gripper', state=True), 10.03)
        for now in (10.1, 10.2, 10.3):
            self.sample(g, now, status=0, enable=0, mode=0)
        self.assertTrue(g.snapshot(10.31)['busy'])
        for now in (10.4, 10.5, 10.6): self.sample(g, now, mode=3, actpos=714)
        self.assertEqual(g.snapshot(10.61)['state'], 'SUCCEEDED')

    def test_initialization_rejects_nonzero_fault_force_or_changed_feedback(self):
        for update in (dict(error=1), dict(current_force=1), dict(actpos=1)):
            g = self.ready()
            self.sample(g, 10.005, **dict(status=0, enable=0, mode=0, **update))
            self.assertFalse(g.snapshot(10.01)['can_initialize'])
            self.assertFalse(g.request('gripper-initialize', 10.15, 10.01)[0])
        g = self.ready()
        self.sample(g, 10.005, status=0, enable=0, mode=0)
        self.assertTrue(g.request('gripper-initialize', 10.15, 10.01)[0])
        self.sample(g, 10.015, current_force=100)
        candidate = g.next_frame(10.02, True)
        self.assertTrue(candidate is None or candidate[0] != 'action')

    def test_exact_finite_commands_and_no_double_queue(self):
        for action, expected in (
            ('gripper-open', dict(command='set_gripper_position', position=714, block=False)),
            ('gripper-close', dict(command='set_gripper_pick', speed=100, force=200, block=False))):
            g = self.ready()
            self.assertEqual(self.dispatch(g, action), expected)
            self.assertFalse(g.request(action, 10.18, 10.04)[0])
            self.assertEqual(g.command_count, 1)

    def test_expired_canceled_and_simulation_commands_never_send(self):
        for cancel in (True, False):
            g = self.ready()
            self.assertTrue(g.request('gripper-close', 10.05, 10.01)[0])
            if cancel: g.cancel_pending()
            candidate = g.next_frame(10.06, True)
            self.assertTrue(candidate is None or candidate[0] != 'action')
            self.assertEqual(g.command_count, 0)
        g = GripperControl(enabled=False)
        self.assertFalse(g.request('gripper-open', 10.1, 10.)[0])
        self.assertIsNone(g.next_frame(10., True))

    def test_ack_is_not_completion_requires_three_new_stable_samples(self):
        g = self.ready()
        self.dispatch(g)
        g.receive(dict(command='set_gripper', state=True), 10.03)
        self.assertTrue(g.snapshot(10.04)['busy'])
        self.assertEqual(g.snapshot(10.04)['state'], 'EXECUTING')
        for now in (10.10, 10.20):
            self.sample(g, now, mode=3, actpos=714)
            self.assertTrue(g.snapshot(now+.002)['busy'])
        self.sample(g, 10.30, mode=3, actpos=714)
        self.assertEqual(g.snapshot(10.31)['state'], 'SUCCEEDED')
        self.assertFalse(g.snapshot(10.31)['busy'])

    def test_missing_ack_never_claims_success_and_idle_resolves_unknown(self):
        g = self.ready()
        self.dispatch(g, 'gripper-close')
        for now in (10.1, 10.2, 10.3): self.sample(g, now, mode=6, actpos=400, current_force=200)
        self.assertTrue(g.snapshot(10.31)['busy'])
        g.poll(22.1)
        self.assertEqual(g.state, 'UNKNOWN')
        g.sent('get_tool_voltage', 22.1)
        g.receive(dict(state='tool_voltage_state', voltage_type=3), 22.101)
        self.sample(g, 22.2, mode=6, actpos=400, current_force=200)
        self.assertEqual(g.state, 'REJECTED')
        self.assertFalse(g.snapshot(22.21)['busy'])

    def test_stop_does_not_release_or_replay_sent_grip(self):
        g = self.ready()
        self.dispatch(g, 'gripper-close')
        g.cancel_pending()
        g.disconnect()
        self.assertEqual(g.state, 'UNKNOWN')
        self.assertTrue(g.snapshot(10.1)['busy'])
        self.assertIsNone(g.next_frame(10.1, True))
        self.assertEqual(g.command_count, 1)

    def test_late_query_is_drained_and_cannot_be_new_feedback(self):
        g = self.ready()
        g.sent('get_gripper_state', 10.1)
        self.assertIsNone(g.next_frame(11., True))
        g.receive(state(mode=3, actpos=714), 11.01)
        self.assertAlmostEqual(g.feedback_at, 10.001)
        self.assertFalse(g.snapshot(11.01)['ready'])
        self.assertEqual(g.next_frame(11.02, True)[0], 'get_gripper_state')

    def test_dispatch_rechecks_arm_and_fresh_gripper(self):
        g = self.ready()
        self.assertTrue(g.request('gripper-close', 10.15, 10.01)[0])
        self.assertIsNone(g.next_frame(10.02, False))
        self.sample(g, 10.03, error=1)
        candidate = g.next_frame(10.04, True)
        self.assertTrue(candidate is None or candidate[0] != 'action')
        self.assertIsNone(g.pending)

    def test_observed_motion_does_not_become_idle_on_stale_or_offline_feedback(self):
        g = self.ready()
        self.sample(g, 10.1, mode=4, actpos=400)
        self.assertTrue(g.snapshot(11.2)['busy'])
        self.sample(g, 11.3, mode=0, status=0, enable=0)
        self.assertTrue(g.snapshot(11.31)['busy'])
        for now in (11.4, 11.5, 11.6): self.sample(g, now, mode=6, actpos=300)
        self.assertFalse(g.snapshot(11.61)['busy'])

    def test_known_opening_outside_cad_blocks_all_actions_until_valid_recovery(self):
        g = self.ready()
        self.sample(g, 10.02, actpos=MAX_MODEL_POSITION)
        self.assertTrue(g.snapshot(10.03)['ready'])
        self.sample(g, 10.04, actpos=MAX_MODEL_POSITION+1)
        self.assertEqual(g.snapshot(10.05)['state'], 'OUT_OF_MODEL')
        for action in ('gripper-open', 'gripper-close', 'gripper-initialize'):
            self.assertFalse(g.request(action, 10.18, 10.05)[0])
        self.assertIn('碰撞模型', g.model_blocker)
        self.assertIsNotNone(g.snapshot(12.)['model_blocker'])
        for update in (dict(status=0, enable=0, mode=0), dict(enable=0, actpos=714),
                       dict(error=1, actpos=714), dict(mode=0, actpos=714)):
            self.sample(g, 12.01, **update)
            self.assertIsNotNone(g.model_blocker)
            self.assertFalse(g.snapshot(12.02)['can_initialize'])
        self.sample(g, 12.03, actpos=714)
        self.assertIsNone(g.model_blocker)
        self.assertTrue(g.snapshot(12.04)['ready'])

    def test_range_violation_cancels_queued_grip_and_late_reply_cannot_clear_it(self):
        g = self.ready()
        self.assertTrue(g.request('gripper-close', 10.15, 10.01)[0])
        self.sample(g, 10.02, actpos=MAX_MODEL_POSITION+1)
        self.assertIsNone(g.pending)
        candidate = g.next_frame(10.03, True)
        self.assertTrue(candidate is None or candidate[0] != 'action')
        g.sent('get_gripper_state', 10.04)
        g.receive(state(actpos=714), 11.)
        self.assertIsNotNone(g.model_blocker)
        self.assertEqual(g.command_count, 0)


class GripperBackendTests(unittest.TestCase):
    def backend(self):
        class Planner:
            def check_gripper_sweep(self, measured, deadline): return True
        b = RealmanMotionBackend(Planner(), allow_motion=True, calibration_verified=True, feedback=object())
        b.gate.connected = True
        self.feedback(b, 10.)
        return b

    def feedback(self, b, now):
        b.gate.receive_feedback(ArmFeedback(now, (0.,)*6, (True,)*6, (0,)*6, (0,)))

    def test_read_query_without_reply_does_not_block_arm_transport(self):
        b = self.backend()
        sent = []
        b._send = lambda payload: sent.append(json.loads(payload)) or len(payload)
        b._gripper_io(10.)
        b._gripper_io(10.01)
        self.assertEqual([p['command'] for p in sent], ['get_tool_voltage', 'get_gripper_state'])
        self.feedback(b, 11.)
        self.assertIsNone(b._gripper_io(11.))
        self.assertIsNone(b.gate.fault)
        self.assertTrue(b.gate.submit((.01, 0., 0., 0., 0., 0.), 11.14, 11.))
        job = b.gate.plan_job(11.)
        self.assertTrue(b.gate.accept_plan(job, (.0001,)*6, 11.001))
        self.assertEqual(b.gate.transmit(11.002, b._send), 'motion')
        self.assertEqual(sent[-1]['command'], 'movej_canfd')

    def test_uninitialized_or_offline_gripper_does_not_fault_arm(self):
        for update in (dict(status=0, enable=0, mode=0), dict(status=0, enable=0, actpos=1000)):
            b = self.backend()
            b.gripper = GripperTests().ready()
            GripperTests().sample(b.gripper, 10.01, **update)
            b._last_io = 10.02
            with patch('realman_motion_backend.time.monotonic', return_value=10.02):
                self.assertIsNone(b.snapshot(10.02)['fault'])
                b.submit((.01, 0., 0., 0., 0., 0.), 10.16)
            self.assertTrue(any(b.gate.twist))

    def test_known_outside_cad_opening_cancels_pending_arm_and_stops_active_arm(self):
        for already_sent in (False, True):
            b = self.backend()
            b.gripper = GripperTests().ready()
            sent = []
            b._send = lambda payload: sent.append(json.loads(payload)) or len(payload)
            self.assertTrue(b.gate.submit((.01, 0., 0., 0., 0., 0.), 10.14, 10.01))
            job = b.gate.plan_job(10.01)
            self.assertTrue(b.gate.accept_plan(job, (.0001,)*6, 10.011))
            if already_sent:
                self.assertEqual(b.gate.transmit(10.012, b._send), 'motion')
            GripperTests().sample(b.gripper, 10.014, actpos=MAX_MODEL_POSITION+1)
            # Same ordering as I/O: read state, apply range guard, then send.
            self.assertIsNotNone(b._apply_gripper_model_guard())
            self.assertIsNone(b.gate.pending)
            self.assertFalse(any(b.gate.twist))
            self.assertEqual(b.gate.transmit(10.02, b._send), 'stop' if already_sent else None)
            if already_sent:
                self.assertEqual(sent[-1]['command'], 'set_arm_stop')
            else:
                self.assertFalse(sent)
            b._last_io = 10.02
            with patch('realman_motion_backend.time.monotonic', return_value=10.02):
                self.assertFalse(b.snapshot(10.02)['ready'])
                self.assertIn('碰撞模型', b.snapshot(10.02)['fault'])
                b.submit((.01, 0., 0., 0., 0., 0.), 10.16)
                self.assertFalse(b.request_gripper('gripper-open', 10.16, 10.02)[0])
            self.assertFalse(any(b.gate.twist))
            self.assertIsNone(b.gate.fault)  # Clears only via fresh model-valid grip state.

    def test_partial_gripper_write_closes_path_and_never_replays(self):
        b = self.backend()
        b.gripper = GripperTests().ready()
        self.assertTrue(b.gripper.request('gripper-close', 10.15, 10.01)[0])
        with patch('realman_motion_backend.time.monotonic', return_value=10.015):
            b._run_gripper_plan(b._gripper_plan_job(10.012))
        b._send = lambda payload: len(payload)-1
        self.assertEqual(b._gripper_io(10.02)['event'], 'gripper_transport_failure')
        self.assertFalse(b.gate.connected)
        self.assertEqual(b.gripper.state, 'UNKNOWN')
        self.assertIsNone(b._gripper_io(10.03))

    def test_pending_gripper_rejects_arm_input_and_stop_remains_priority(self):
        b = self.backend()
        b.gripper = GripperTests().ready()
        self.assertTrue(b.gripper.request('gripper-close', 10.15, 10.01)[0])
        with patch('realman_motion_backend.time.monotonic', return_value=10.02):
            b.submit((.01, 0., 0., 0., 0., 0.), 10.16)
        self.assertFalse(any(b.gate.twist))
        self.assertIsNone(b._gripper_io(10.021, arm_sent='stop'))
        self.assertIsNotNone(b.gripper.pending)

    def test_idle_arm_fault_does_not_prevent_gripper_readonly_recovery(self):
        b = self.backend()
        b.gate.fail('latched arm fault')
        sent = []
        b._send = lambda payload: sent.append(json.loads(payload)) or len(payload)
        b._gripper_io(10.)
        self.assertEqual(sent, [dict(command='get_tool_voltage')])
        self.assertEqual(b.gate.fault, 'latched arm fault')

    def test_gripper_needs_collision_proof_before_send_and_changed_pose_cancels(self):
        b = self.backend()
        b.gripper = GripperTests().ready()
        self.assertTrue(b.gripper.request('gripper-open', 10.15, 10.01)[0])
        sent = []
        b._send = lambda payload: sent.append(json.loads(payload)) or len(payload)
        self.assertIsNone(b._gripper_io(10.011))
        self.assertFalse(sent)
        with patch('realman_motion_backend.time.monotonic', return_value=10.015):
            b._run_gripper_plan(b._gripper_plan_job(10.012))
        b.gate.receive_feedback(ArmFeedback(10.02, (.004,)*6, (True,)*6, (0,)*6, (0,)))
        self.assertIsNone(b._gripper_io(10.021))
        self.assertIsNone(b.gripper.pending)
        self.assertFalse(sent)

    def test_missing_failed_or_late_collision_check_fails_closed(self):
        for issue in ('missing', 'failed', 'late'):
            b = self.backend()
            b.gripper = GripperTests().ready()
            self.assertTrue(b.gripper.request('gripper-open', 10.15, 10.01)[0])
            if issue == 'missing': b.planner = object()
            if issue == 'failed': b.planner.check_gripper_sweep = lambda *args: False
            job = b._gripper_plan_job(10.012)
            with patch('realman_motion_backend.time.monotonic', return_value=10.08 if issue == 'late' else 10.015):
                b._run_gripper_plan(job)
            self.assertIsNone(b.gripper.pending)
            self.assertEqual(b.gripper.command_count, 0)
            self.assertIsNone(b.gate.fault)

    def test_valid_collision_proof_dispatches_exactly_one_finite_command(self):
        b = self.backend()
        b.gripper = GripperTests().ready()
        self.assertTrue(b.gripper.request('gripper-close', 10.15, 10.01)[0])
        with patch('realman_motion_backend.time.monotonic', return_value=10.015):
            b._run_gripper_plan(b._gripper_plan_job(10.012))
        sent = []
        b._send = lambda payload: sent.append(json.loads(payload)) or len(payload)
        self.assertEqual(b._gripper_io(10.02)['event'], 'gripper_command_sent')
        b._gripper_io(10.021)
        self.assertEqual(sent, [dict(command='set_gripper_pick', speed=100, force=200, block=False)])
        self.assertIsNone(b._gripper_proof)
        self.assertTrue(b.gripper.snapshot(10.03)['busy'])

    def test_preflight_result_of_canceled_request_cannot_validate_new_request(self):
        b = self.backend()
        b.gripper = GripperTests().ready()
        self.assertTrue(b.gripper.request('gripper-open', 10.15, 10.01)[0])
        job = b._gripper_plan_job(10.012)
        b.cancel_gripper_pending()
        self.assertTrue(b.gripper.request('gripper-close', 10.17, 10.03)[0])
        with patch('realman_motion_backend.time.monotonic', return_value=10.04):
            b._run_gripper_plan(job)
        self.assertIsNone(b._gripper_proof)
        self.assertEqual(b.gripper.pending[0], 'gripper-close')


if __name__ == '__main__':
    unittest.main()
