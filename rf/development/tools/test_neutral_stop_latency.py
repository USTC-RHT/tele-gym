"""Authentic release reaches the real output gate before the next UI tick.

Production supervisor, fake dog feedback and real arm command state machine;
all writes are captured in memory. No device, socket or background thread.
"""
import unittest
from unittest.mock import patch

import test_touch_dual_control as fixtures
import test_arm_touch_control as production
import test_arm_stow_supervisor as stow_fixtures
from m20_arm_touch_control import DualController
from m20_posture_service import Controller
from realman_command_gate import STOP_FRAME
from realman_teleop import ZERO


class CountingGateBackend(fixtures.GateBackend):
    def __init__(self):
        super().__init__()
        self.stop_calls = 0

    def request_stop(self):
        self.stop_calls += 1
        super().request_stop()


class NeutralStopLatencyTests(unittest.TestCase):
    packet = fixtures.TouchControlTests.packet
    send = fixtures.TouchControlTests.send
    select = fixtures.TouchControlTests.select

    def setUp(self):
        production.ProductionModeTests.setUp(self)
        self.backend = CountingGateBackend()
        self.c.backend = self.backend
        self.select('ARM')
        self.writes = []

    def write(self, data):
        self.writes.append(data)
        return len(data)

    def raw_packet(self, axes=None, keys=None, extra=None, dt=.001):
        """Receive a fresh packet without silently running a supervisor tick."""
        self.now += dt
        fixtures.fresh(self.dog, self.now, 17, .55)
        self.dog.check.reports[6][1]['BasicStatus'].update(Gait=4097, ControlUsageMode=0)
        self.backend.observe(self.now)
        value = fixtures.input_packet(self.dog, self.now)
        value.update(axes=[0.]*4 if axes is None else axes,
                     pressed=[] if keys is None else keys,
                     mode=self.c.mode, mode_epoch=self.c.mode_epoch)
        value.update(extra or {})
        return value

    def moving_with_pending(self):
        self.send([0., 1., 0., 0.])
        gate = self.backend.gate
        first = gate.plan_job(self.now)
        self.assertIsNotNone(first)
        self.assertTrue(gate.accept_plan(first, (.001,)*6, self.now))
        self.assertEqual(gate.transmit(self.now, self.write), 'motion')
        self.now += .001
        self.backend.observe(self.now)
        pending = gate.plan_job(self.now)
        self.assertIsNotNone(pending)
        self.assertTrue(gate.accept_plan(pending, (.002,)*6, self.now))
        self.assertTrue(any(self.c.arm.vector))
        return pending

    def test_release_invalidates_pending_before_next_tick_and_stop_bypasses_period(self):
        pending = self.moving_with_pending()
        gate = self.backend.gate
        epoch, tick = self.c.mode_epoch, self.c.last_tick
        release = self.raw_packet()
        self.assertLess(self.now-gate.last_send, gate.PERIOD)
        with patch('m20_arm_touch_control.emit') as emit:
            self.c.accept(release, self.now)
        emit.assert_called_once_with('arm_neutral_stop', received_monotonic_s=self.now, mode_epoch=epoch)
        self.assertEqual(self.c.last_tick, tick)
        self.assertEqual((self.c.mode, self.c.arm.phase, self.c.mode_epoch), ('ARM', 'ACTIVE', epoch))
        self.assertEqual(self.c.arm.vector, ZERO)
        self.assertIsNone(gate.pending)
        self.assertFalse(gate.accept_plan(pending, (.002,)*6, self.now))
        self.assertEqual(gate.transmit(self.now, self.write), 'stop')
        self.assertEqual(self.writes[-1], STOP_FRAME)
        self.assertEqual(len(self.writes), 2)

    def test_pending_only_motion_is_discarded_without_sending_a_late_first_target(self):
        self.send([0., 1., 0., 0.])
        gate = self.backend.gate
        pending = gate.plan_job(self.now)
        self.assertTrue(gate.accept_plan(pending, (.001,)*6, self.now))
        self.assertFalse(gate.moving)
        release = self.raw_packet()
        self.c.accept(release, self.now)
        self.assertIsNone(gate.pending)
        self.assertFalse(gate.accept_plan(pending, (.001,)*6, self.now))
        self.assertIsNone(gate.transmit(self.now, self.write))
        self.assertEqual(self.writes, [])

    def test_repeated_neutral_does_not_repeat_stop_or_diagnostic(self):
        self.moving_with_pending()
        before = self.backend.stop_calls
        with patch('m20_arm_touch_control.emit') as emit:
            for _ in range(4):
                release = self.raw_packet()
                self.c.accept(release, self.now)
        self.assertEqual(self.backend.stop_calls, before+1)
        self.assertEqual(emit.call_count, 1)

    def test_fresh_push_resumes_after_stop_ack_without_new_touch_or_epoch(self):
        self.moving_with_pending()
        gate = self.backend.gate
        epoch = self.c.mode_epoch
        release = self.raw_packet()
        self.c.accept(release, self.now)
        self.assertEqual(gate.transmit(self.now, self.write), 'stop')
        self.now += .001
        self.assertTrue(gate.receive_stop_reply({'command':'set_arm_stop', 'arm_stop':True}, self.now))
        pushed = self.raw_packet([0., 1., 0., 0.])
        self.c.accept(pushed, self.now)
        self.c.tick(self.now)
        self.assertTrue(any(gate.twist))
        self.assertIsNotNone(gate.plan_job(self.now))
        self.assertEqual((self.c.mode, self.c.arm.phase, self.c.mode_epoch), ('ARM', 'ACTIVE', epoch))

    def test_deadzone_release_with_physical_l1_preserves_orientation_selection(self):
        self.moving_with_pending()
        self.c.arm.touch_orientation = self.c.arm.modifier = True
        epoch = self.c.mode_epoch
        release = self.raw_packet([.12, -.12, .1, -.1], keys=['L1'])
        self.c.accept(release, self.now)
        self.assertTrue(self.backend.gate.need_stop)
        self.assertEqual(self.c.arm.vector, ZERO)
        self.assertTrue(self.c.arm.touch_orientation)
        self.assertEqual(self.c.mode_epoch, epoch)

    def test_partial_release_and_direction_reversal_are_not_physical_neutral(self):
        self.moving_with_pending()
        before = self.backend.stop_calls
        for axes in ([0., .12001, 0., 0.], [0., -1., 0., 0.]):
            packet = self.raw_packet(axes)
            self.c.accept(packet, self.now)
            self.assertTrue(any(self.c.arm.vector))
            self.assertEqual(self.backend.stop_calls, before)
        self.c.tick(self.now)
        self.assertEqual(self.c.arm.vector, ZERO)  # Existing reversal-through-zero.
        self.assertTrue(self.backend.gate.need_stop)

    def test_wrong_session_never_reaches_neutral_hook(self):
        pending = self.moving_with_pending()
        release = self.raw_packet(extra={'session':'wrong-session'})
        before = self.backend.stop_calls
        with patch('m20_arm_touch_control.emit') as emit, self.assertRaises(ValueError):
            self.c.accept(release, self.now)
        self.assertEqual(self.backend.stop_calls, before)
        self.assertIsNotNone(self.backend.gate.pending)
        emit.assert_not_called()

    def test_stale_epoch_stops_through_existing_policy_without_fast_path_or_revival(self):
        pending = self.moving_with_pending()
        release = self.raw_packet(extra={'mode_epoch':self.c.mode_epoch-1})
        with patch('m20_arm_touch_control.emit') as emit:
            self.c.accept(release, self.now)
        self.assertFalse(any(call.args and call.args[0] == 'arm_neutral_stop' for call in emit.call_args_list))
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertFalse(self.backend.gate.accept_plan(pending, (.002,)*6, self.now))
        self.assertEqual(self.backend.gate.transmit(self.now, self.write), 'stop')

    def test_expired_ticket_and_sample_cannot_enter_fast_path_or_extend_output(self):
        for extra in ({'ticket':'expired'}, {'sample_age_ms':151}, {'valid':False}):
            with self.subTest(extra=extra):
                self.setUp()
                pending = self.moving_with_pending()
                release = self.raw_packet(extra=extra)
                with patch('m20_arm_touch_control.emit') as emit:
                    self.c.accept(release, self.now)
                self.assertFalse(any(call.args and call.args[0] == 'arm_neutral_stop' for call in emit.call_args_list))
                self.assertFalse(self.backend.gate.accept_plan(pending, (.002,)*6, self.now))
                self.assertEqual(self.backend.gate.transmit(self.now, self.write), 'stop')

    def test_physical_stop_still_revokes_authorization_instead_of_release_resume(self):
        self.moving_with_pending()
        epoch = self.c.mode_epoch
        packet = self.raw_packet(keys=['STOP'])
        self.c.accept(packet, self.now)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertGreater(self.c.mode_epoch, epoch)
        self.assertEqual(self.backend.gate.transmit(self.now, self.write), 'stop')


class StowNeutralIsolationTests(unittest.TestCase):
    packet = fixtures.TouchControlTests.packet
    send = fixtures.TouchControlTests.send
    select = fixtures.TouchControlTests.select
    setUp = stow_fixtures.StowSupervisorTests.setUp
    start = stow_fixtures.StowSupervisorTests.start

    def test_active_stow_neutral_keeps_renewal_and_does_not_call_stop(self):
        self.start()
        before = self.backend.stop_calls
        for _ in range(4):
            self.send()
        self.assertTrue(self.backend.stow_active)
        self.assertEqual(self.backend.stop_calls, before)
        self.assertTrue(all(vector == ZERO for vector, until in self.backend.submit_calls[-4:]))

    def test_pending_stow_authorization_never_enters_manual_neutral_fast_path(self):
        self.start()
        packet = self.packet()
        # Even if an older manual intent is still visible, this packet belongs
        # to the trajectory lease, not manual stop-on-release semantics.
        self.c.arm.vector = (.01, 0., 0., 0., 0., 0.)
        before = self.backend.stop_calls
        with patch('m20_arm_touch_control.emit') as emit:
            self.c.accept(packet, self.now)
        self.assertTrue(self.backend.stow_active)
        self.assertEqual(self.backend.stop_calls, before)
        self.assertFalse(any(call.args and call.args[0] == 'arm_neutral_stop' for call in emit.call_args_list))


if __name__ == '__main__':
    unittest.main()
