"""Production supervisor with fake stow/feedback; never opens device transport."""
import copy
import unittest

import test_touch_dual_control as fixtures
from m20_arm_touch_control import DualController, STOW_ACTION
from m20_posture_service import Controller
from realman_teleop import ZERO


class StowBackend(fixtures.FakePhysicalBackend):
    def __init__(self):
        super().__init__()
        self.stow_active = False
        self.phase = 'IDLE'
        self.stow_available = True
        self.stow_ready = True
        self.start_calls = []
        self.submit_calls = []
        self.gripper_calls = []
        self.gripper_busy = False
        self.reject_start = False
        self.target = [-4.369, 88.740, -177.911, 30.352, -9.975, -31.419]

    def request_stow(self, valid_until, now):
        self.start_calls.append((valid_until, now))
        if self.reject_start:
            return False, 'planning backend declined'
        self.stow_active = True
        self.stopped = False
        self.phase = 'PLANNING'
        self.valid_until = valid_until
        return True, 'stow accepted; completion is reported separately'

    def stow_snapshot(self, now):
        return dict(available=self.stow_available, active=self.stow_active, phase=self.phase,
                    reason='fake '+self.phase, progress=.25 if self.stow_active else 0.,
                    target_deg=list(self.target), can_start=self.stow_available and self.stow_ready and not self.stow_active)

    def submit(self, twist, valid_until):
        self.submit_calls.append((tuple(twist), valid_until))
        if self.stow_active and any(twist):
            self.request_stop()
            return
        super().submit(twist, valid_until)

    def request_stop(self):
        if self.stow_active:
            self.stow_active = False
            self.phase = 'CANCELLED'
            self.stopped = True
        super().request_stop()

    def gripper_snapshot(self, now):
        return dict(available=True, ready=True, busy=self.gripper_busy,
                    can_initialize=False, reason='fake gripper')

    def request_gripper(self, action, valid_until, now):
        self.gripper_calls.append(action)
        return True, 'fake gripper accepted'


class StowSupervisorTests(unittest.TestCase):
    packet = fixtures.TouchControlTests.packet
    send = fixtures.TouchControlTests.send
    select = fixtures.TouchControlTests.select

    def setUp(self):
        self.dog = Controller(True, False, True)
        self.backend = StowBackend()
        self.c = DualController(self.dog, self.backend)
        self.c.attach()
        self.dog.connected = self.dog.trial_worker_ready = True
        self.now, self.rid = 10., 0
        self.motion, self.basic = {}, {}
        self.last_dog_output = ZERO[:3]
        self.send()
        self.select('ARM')

    def start(self):
        result = self.send(action=STOW_ACTION)
        self.assertTrue(self.backend.stow_active, self.c.reason)
        return result

    def assert_stopped(self):
        self.assertFalse(self.backend.stow_active)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(self.backend.twist, ZERO)

    def test_start_ack_and_projection_do_not_claim_motion_completed(self):
        before = self.c.status(self.now)
        self.assertTrue(before['can_arm_stow'])
        status = self.start()
        self.assertEqual(status['request_id'], self.rid)
        self.assertEqual(status['action'], STOW_ACTION)
        self.assertEqual(status['phase'], 'STABLE')
        self.assertEqual(status['dual']['stow']['phase'], 'PLANNING')
        self.assertEqual(status['dual']['stow']['target_deg'], self.backend.target)
        self.assertFalse(status['can_arm_stow'])
        self.assertFalse(status['can_set_arm_orientation'])
        self.assertFalse(status['can_gripper_open'])
        self.assertFalse(status['can_gripper_close'])
        self.assertTrue(status['can_stop_teleop'])
        until, now = self.backend.start_calls[0]
        self.assertGreater(until, now)
        self.assertLessEqual(until-now, .150000001)

    def test_current_authentic_neutral_samples_refresh_only_short_zero_leases(self):
        self.start()
        for _ in range(6):
            packet = self.packet()
            original = copy.deepcopy(packet)
            self.c.accept(packet, self.now)
            self.assertEqual(packet, original)
            self.now += .005
            self.c.tick(self.now)
            self.assertTrue(self.backend.stow_active)
            vector, until = self.backend.submit_calls[-1]
            self.assertEqual(vector, ZERO)
            self.assertLessEqual(until-self.now, .150000001)
        self.assertEqual(len(self.backend.start_calls), 1)

    def test_same_request_id_never_restarts_active_or_completed_stow(self):
        self.start()
        request = dict(id=self.rid, action=STOW_ACTION, mode='ARM', mode_epoch=self.c.mode_epoch)
        for completed in (False, True):
            if completed:
                self.backend.stow_active = False
                self.backend.phase = 'COMPLETED'
                self.backend.stopped = True
            self.send(extra={'request': request})
        self.assertEqual(len(self.backend.start_calls), 1)

    def test_new_stow_request_while_running_is_rejected_without_restarting(self):
        self.start()
        self.send(action=STOW_ACTION)
        self.assertEqual(self.c.ack_phase, 'REJECTED')
        self.assertTrue(self.backend.stow_active)
        self.assertEqual(len(self.backend.start_calls), 1)

    def test_orientation_and_gripper_requests_are_rejected_while_running(self):
        self.start()
        for action in ('set-arm-orientation', 'gripper-open', 'gripper-close', 'gripper-initialize'):
            packet = self.packet(action=action)
            packet['request']['enabled'] = True
            self.c.accept(packet, self.now)
            self.now += .005
            self.c.tick(self.now)
            self.assertEqual(self.c.ack_phase, 'REJECTED')
            self.assertTrue(self.backend.stow_active)
            self.assertFalse(self.c.arm.touch_orientation)
        self.assertEqual(self.backend.gripper_calls, [])

    def test_physical_stop_beats_same_packet_stow_and_invalid_axes(self):
        self.start()
        self.send(action=STOW_ACTION, epoch=self.c.mode_epoch-1,
                  extra=dict(axes=None, pressed=['STOP'], valid=False, sample_age_ms=999))
        self.assert_stopped()
        self.assertEqual(len(self.backend.start_calls), 1)
        self.assertEqual(self.c.ack_phase, 'REJECTED')

    def test_touch_stop_needs_no_valid_axes_or_current_epoch(self):
        self.start()
        self.send(action='teleop-stop', epoch=self.c.mode_epoch-1,
                  extra=dict(axes=None, valid=False, sample_age_ms=999))
        self.assert_stopped()
        self.assertEqual(self.c.ack_phase, 'STABLE')

    def test_mode_selection_cancels_stow_before_starting_mode_handoff(self):
        for mode in ('DOG', 'ARM'):
            with self.subTest(mode=mode):
                self.setUp()
                self.start()
                self.send(action='select-'+mode.lower())
                self.assertFalse(self.backend.stow_active)
                self.assertEqual(self.c.pending_mode, mode)
                self.assertEqual(self.backend.twist, ZERO)
                self.send()
                self.assertEqual(len(self.backend.start_calls), 1)

    def test_nonzero_stick_cancels_and_same_sample_never_drives_manual_arm(self):
        self.start()
        self.send([0., 1., 0., 0.])
        self.assert_stopped()
        self.send([0., 1., 0., 0.])
        self.send()
        self.assert_stopped()
        self.assertTrue(all(vector == ZERO for vector, _ in self.backend.submit_calls))

    def test_nonzero_sample_with_blocked_gripper_action_still_stops(self):
        self.start()
        self.send([0., 1., 0., 0.], action='gripper-close')
        self.assert_stopped()
        self.assertEqual(self.backend.gripper_calls, [])

    def test_stale_epoch_revokes_stow_and_cannot_be_refreshed(self):
        self.start()
        self.send(epoch=self.c.mode_epoch-1)
        self.assert_stopped()
        self.send()
        self.assert_stopped()

    def test_old_sdk_sample_cancels_instead_of_using_ordinary_input_jitter_recovery(self):
        self.start()
        self.send(extra=dict(sample_age_ms=151))
        self.assert_stopped()
        self.send()
        self.assert_stopped()

    def test_expired_or_unknown_ticket_cannot_keep_stow_alive(self):
        for ticket in ('missing-ticket', 'old-ticket'):
            self.setUp()
            self.start()
            if ticket == 'old-ticket':
                self.dog.tickets.append((ticket, self.now-1))
            self.send(extra={'ticket': ticket})
            self.assert_stopped()

    def test_disconnect_reconnect_never_resumes_stow(self):
        self.start()
        self.c.detach(self.c.session)
        self.assert_stopped()
        self.c.attach()
        self.send()
        self.assertEqual(len(self.backend.start_calls), 1)
        self.assertFalse(self.backend.stow_active)

    def test_input_backlog_uses_full_stop_not_manual_control_pause_recovery(self):
        self.start()
        packet = self.packet()
        self.assertFalse(self.c.pause_buffered_input(self.now, [packet, packet]))
        self.c.reject_buffered_input(self.now)
        self.assert_stopped()
        self.send()
        self.assert_stopped()

    def test_buffered_stow_request_is_consumed_and_never_replayed(self):
        packet = self.packet(action=STOW_ACTION)
        self.c.reject_buffered_input(self.now, [packet['request']])
        self.select('ARM')
        self.send(extra={'request': packet['request']})
        self.assertEqual(self.backend.start_calls, [])

    def test_wrong_session_has_no_new_stow_or_lease_authority(self):
        self.start()
        packet = self.packet(action=STOW_ACTION)
        before = self.backend.valid_until  # only the ordinary intervening tick ran
        packet['session'] = 'wrong-session'
        with self.assertRaises(ValueError):
            self.c.accept(packet, self.now)
        self.assertEqual(self.backend.valid_until, before)
        self.assertEqual(len(self.backend.start_calls), 1)

    def test_missing_input_stops_at_150ms_even_if_supervisor_keeps_ticking(self):
        self.start()
        last_sample = self.c.touch_sample_at
        for delta in (.05, .10, .151):
            self.now = last_sample+delta
            fixtures.fresh(self.dog, self.now, 17, .55)
            self.c.tick(self.now)
        self.assert_stopped()

    def test_supervisor_stall_backend_fault_and_invalid_dog_posture_all_cancel(self):
        for cause in ('loop', 'backend', 'dog'):
            self.setUp()
            self.start()
            if cause == 'loop':
                self.c.tick(self.now+.16)
            elif cause == 'backend':
                self.backend.fault = 'arm fault'
                self.send()
            else:
                self.basic['MotionState'] = 99
                self.send()
            self.assert_stopped()

    def test_actual_completion_retains_arm_control_but_does_not_repeat_stow(self):
        self.start()
        self.backend.stow_active = False
        self.backend.phase = 'COMPLETED'
        self.backend.stopped = True
        self.send()
        self.assertIsNone(self.c.stow_request)
        self.assertEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(self.backend.twist, ZERO)
        self.assertEqual(len(self.backend.start_calls), 1)

    def test_failed_or_cancelled_backend_cannot_resume_without_new_touch(self):
        for phase in ('FAILED', 'CANCELLED'):
            self.setUp()
            self.start()
            self.backend.stow_active = False
            self.backend.phase = phase
            self.backend.stopped = True
            self.send()
            self.send()
            self.assert_stopped()
            self.assertEqual(len(self.backend.start_calls), 1)

    def test_non_neutral_busy_unready_and_unavailable_cannot_start(self):
        for cause in ('sticks', 'gripper', 'ready', 'config', 'backend-declined'):
            self.setUp()
            if cause == 'gripper': self.backend.gripper_busy = True
            if cause == 'ready': self.backend.ready = False
            if cause == 'config': self.backend.stow_available = False
            if cause == 'backend-declined': self.backend.reject_start = True
            self.send([0., 1., 0., 0.] if cause == 'sticks' else None, action=STOW_ACTION)
            self.assertFalse(self.backend.stow_active)
            self.assertEqual(self.c.ack_phase, 'REJECTED')
            self.assertEqual(len(self.backend.start_calls), int(cause == 'backend-declined'))

    def test_old_request_context_does_not_start_even_with_fresh_input_packet(self):
        packet = self.packet(action=STOW_ACTION)
        packet['request']['mode_epoch'] -= 1
        self.c.accept(packet, self.now)
        self.assertEqual(self.c.ack_phase, 'REJECTED')
        self.assertEqual(self.backend.start_calls, [])

    def test_dog_mode_and_backend_without_capability_show_unavailable(self):
        self.select('DOG')
        self.send(action=STOW_ACTION)
        self.assertEqual(self.backend.start_calls, [])
        self.assertFalse(self.c.status(self.now)['can_arm_stow'])
        self.c.backend = fixtures.FakePhysicalBackend()
        self.assertFalse(self.c.status(self.now)['dual']['stow']['available'])

    def test_orientation_handoff_and_recenter_cannot_be_bypassed(self):
        packet = self.packet(action='set-arm-orientation')
        packet['request']['enabled'] = True
        self.c.accept(packet, self.now)
        self.assertTrue(self.c.orientation_handoff)
        # No fresh epoch-neutral handoff sample has been observed yet.
        request = dict(id=self.rid+1, action=STOW_ACTION, mode='ARM', mode_epoch=self.c.mode_epoch)
        self.rid += 1
        packet.update(mode_epoch=self.c.mode_epoch, request=request)
        self.c.accept(packet, self.now)
        self.assertEqual(self.backend.start_calls, [])
        self.assertEqual(self.c.ack_phase, 'REJECTED')


if __name__ == '__main__':
    unittest.main()
