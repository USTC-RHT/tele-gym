"""New RF supervisor regressions only; fake backends, no device transports."""
from pathlib import Path
import sys
import unittest

import test_arm_stow_supervisor as fixture
from m20_limit_recovery_control import DualController, RECOVERY_ACTION
from m20_posture_service import Controller
from realman_teleop import ZERO


class RecoveryBackend(fixture.StowBackend):
    def __init__(self):
        super().__init__()
        self.out_of_limit = True
        self.recovery = dict(available=True, active=False, can_start=True,
            phase='IDLE', reason='J3 below lower limit', requires_recenter=False)
        self.recovery_requests = []
        self.renewals = []
        self.confirmations = []
        self.completed_at = None

    def snapshot(self, now):
        value = super().snapshot(now)
        value['position_blocker'] = 'J3 below lower limit' if self.out_of_limit else None
        return value

    def limit_recovery_snapshot(self, now):
        return dict(self.recovery, completed_monotonic_s=self.completed_at)

    def request_limit_recovery(self, valid_until, now):
        self.recovery_requests.append((valid_until, now))
        self.recovery.update(active=True, can_start=False, phase='MOVING')
        self.stopped = False
        return True, 'accepted'

    def renew_limit_recovery(self, valid_until, now):
        self.renewals.append((valid_until, now))
        return True

    def request_stop(self):
        if hasattr(self, 'recovery') and self.recovery['active']:
            self.recovery.update(active=False, phase='CANCELLED', requires_recenter=True)
            self.stopped = True
        super().request_stop()

    def finish(self, now, phase='COMPLETED'):
        self.completed_at = now
        self.out_of_limit = False
        self.stopped = True
        self.recovery.update(active=False, phase=phase, requires_recenter=True)

    def confirm_limit_recovery_neutral(self, sample_at, valid_until, now):
        self.confirmations.append((sample_at, valid_until, now))
        if (not self.stopped or self.recovery['active'] or valid_until <= now or
                self.completed_at is not None and sample_at <= self.completed_at):
            return False
        self.recovery['requires_recenter'] = False
        return True


class LimitRecoveryTouchTests(unittest.TestCase):
    packet = fixture.fixtures.TouchControlTests.packet
    send = fixture.fixtures.TouchControlTests.send

    def setUp(self):
        self.dog = Controller(True, False, True)
        self.backend = RecoveryBackend()
        self.c = DualController(self.dog, self.backend)
        self.c.attach()
        self.dog.connected = self.dog.trial_worker_ready = True
        self.now, self.rid = 10., 0
        self.motion, self.basic = {}, {}
        self.last_dog_output = ZERO[:3]
        self.send()
        self.send(action='select-arm')
        self.send()
        self.send()
        self.assertEqual(self.c.mode, 'ARM')
        self.assertEqual(self.c.arm.phase, 'READY')

    def start(self):
        self.send(action=RECOVERY_ACTION)
        self.assertTrue(self.backend.recovery['active'])

    def test_selected_ready_accepts_once_and_renews_only_short_zero_leases(self):
        self.assertTrue(self.c.status(self.now)['can_arm_limit_recover'])
        self.start()
        original = dict(id=self.rid, action=RECOVERY_ACTION, mode='ARM', mode_epoch=self.c.mode_epoch)
        for _ in range(3):
            self.send(extra={'request': original})
            self.assertEqual(self.c.arm.phase, 'READY')
            self.assertEqual(self.backend.twist, ZERO)
        self.assertEqual(len(self.backend.recovery_requests), 1)
        self.assertTrue(self.backend.renewals)
        for until, now in self.backend.renewals:
            self.assertGreater(until, now)
            self.assertLessEqual(until-now, .150000001)

    def test_old_epoch_or_other_session_cannot_start(self):
        self.send(action=RECOVERY_ACTION, epoch=self.c.mode_epoch-1)
        self.assertEqual(self.backend.recovery_requests, [])
        packet = self.packet(action=RECOVERY_ACTION)
        packet['session'] = 'unrelated-session'
        with self.assertRaises(ValueError):
            self.c.accept(packet, self.now)
        self.assertEqual(self.backend.recovery_requests, [])

    def test_stop_overrides_same_packet_recovery_and_invalid_input(self):
        self.start()
        self.send(action=RECOVERY_ACTION, keys=['STOP'], epoch=self.c.mode_epoch-1,
                  extra={'axes': None, 'valid': False, 'sample_age_ms': 999})
        self.assertFalse(self.backend.recovery['active'])
        self.assertIsNone(self.c.limit_request)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(len(self.backend.recovery_requests), 1)

    def test_lease_loss_cancels_without_new_motion(self):
        self.start()
        sample = self.c.touch_sample_at
        for elapsed in (.05, .10, .151):
            self.now = sample+elapsed
            fixture.fixtures.fresh(self.dog, self.now, 17, .55)
            self.c.tick(self.now)
        self.assertFalse(self.backend.recovery['active'])
        self.assertIsNone(self.c.limit_request)
        self.assertEqual(self.backend.twist, ZERO)

    def test_old_epoch_sample_revokes_running_task_and_cannot_renew_it(self):
        self.start()
        self.send(epoch=self.c.mode_epoch-1)
        self.assertFalse(self.backend.recovery['active'])
        self.assertIsNone(self.c.limit_request)
        count = len(self.backend.renewals)
        self.send()
        self.assertEqual(len(self.backend.renewals), count)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')

    def test_detach_revokes_and_new_session_never_replays_authorization(self):
        self.start()
        old_session = self.c.session
        self.c.detach(old_session)
        self.assertFalse(self.backend.recovery['active'])
        self.assertIsNone(self.c.limit_request)
        self.c.attach()
        self.send()
        self.assertNotEqual(self.c.session, old_session)
        self.assertEqual(len(self.backend.recovery_requests), 1)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')

    def test_sample_captured_before_completion_cannot_release_recenter(self):
        self.start()
        self.backend.finish(self.now)
        # A legal 100ms-old SDK sample arrives only 50ms after completion.
        self.send(extra={'sample_age_ms': 100.})
        self.assertTrue(self.backend.recovery['requires_recenter'])
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.send()
        self.assertFalse(self.backend.recovery['requires_recenter'])
        self.assertEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(len(self.backend.recovery_requests), 1)

    def test_mode_switch_cancels_and_never_resumes_recovery(self):
        self.start()
        self.send(action='select-dog')
        self.assertFalse(self.backend.recovery['active'])
        self.assertIsNone(self.c.limit_request)
        self.assertEqual(self.c.pending_mode, 'DOG')
        self.send()
        self.assertEqual(self.c.mode, 'DOG')
        self.assertTrue(self.c._active())
        self.assertTrue(self.c.status(self.now)['dual']['control_enabled'])
        self.assertEqual(len(self.backend.recovery_requests), 1)
        self.assertEqual(self.backend.twist, ZERO)

    def test_new_explicit_arm_selection_after_cancel_is_not_consumed_by_recenter(self):
        self.start()
        # Recovered physically, but operator STOP revokes the task continuation.
        self.backend.finish(self.now, 'CANCELLED')
        self.send(action='teleop-stop')
        self.send(action='select-arm')
        self.send()
        self.assertIsNone(self.c.pending_mode)
        self.assertFalse(self.backend.recovery['requires_recenter'])
        self.assertEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(len(self.backend.recovery_requests), 1)


if __name__ == '__main__':
    unittest.main()
