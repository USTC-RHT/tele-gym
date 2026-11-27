"""Human recovery of a healthy posture timeout; no network or robot commands."""
import unittest
import test_m20_dual_control as fixtures
from test_m20_posture_service import fresh


class PostureTimeoutTests(unittest.TestCase):
    def fixture(self, mode='DOG'):
        f = fixtures.DualTests(); f.setUp(); f.select(mode)
        f.now = 40.
        f.c.last_tick = f.now
        f.send()
        d = f.dog
        d.request_action = d.check.action = 'stand'
        d.check.sent_at, d.check.command_id = f.now-21., 99
        d.check.ack = False  # Human confirmation is not an invented ACK.
        d.finish_posture_timeout(f.now)
        return f

    def test_confirm_recovers_timeout_without_reissuing_or_walking(self):
        f = self.fixture(); d = f.dog
        d.check.reports[4][1]['MotionStatus']['LinearX'] = .044
        self.assertTrue(f.c.status(f.now)['can_confirm_stopped'])
        self.assertFalse(f.c.status(f.now)['can_teleop'])
        self.assertFalse(f.c.status(f.now)['can_lie'])
        f.motion_override['LinearX'] = .044
        f.send(action='confirm-stopped')
        self.assertEqual(d.phase, 'STABLE')
        self.assertFalse(d.posture_timeout_pending)
        self.assertIsNone(d.job)
        self.assertIsNone(d.trial)
        self.assertEqual(d.check.command_id, 99)
        self.assertFalse(d.check.ack)
        self.assertTrue(f.c.status(f.now)['can_lie'])

    def test_reconnect_keeps_timeout_and_allows_explicit_selection_and_confirmation(self):
        f = self.fixture(); f.c.attach(); f.c.last_tick = f.now
        self.assertEqual(f.dog.phase, 'UNKNOWN')
        f.send(); self.assertTrue(f.c.status(f.now)['can_confirm_stopped'])
        self.assertIsNone(f.c.mode)
        f.select('DOG')
        self.assertEqual(f.dog.phase, 'STABLE')
        self.assertIsNone(f.dog.trial)
        self.assertIsNone(f.dog.job)

    def test_generic_unknown_and_execute_never_get_recovery(self):
        for phase in ('UNKNOWN', 'EXECUTING'):
            f = self.fixture(); f.dog.finish(phase, 'transport failure')
            f.send(action='confirm-stopped')
            self.assertEqual(f.dog.phase, phase)
            self.assertFalse(f.c.status(f.now)['can_confirm_stopped'])

    def test_target_health_neutral_and_arm_stop_are_all_required(self):
        for change in ('wrong_state', 'height', 'error', 'stale', 'input', 'arm', 'tilt'):
            f = self.fixture(); d = f.dog
            if change == 'wrong_state': d.check.reports[6][1]['BasicStatus']['MotionState'] = 4
            if change == 'height': d.check.reports[4][1]['MotionStatus']['Height'] = .08
            if change == 'tilt': d.check.reports[4][1]['MotionStatus']['Roll'] = .4
            if change == 'error': d.check.reports[3][1]['ErrorList'] = [{'errorCode': 123}]
            if change == 'stale': d.check.reports[4] = (f.now-1., d.check.reports[4][1])
            if change == 'input': d.input_neutral = False
            if change == 'arm':
                original = f.c.backend.snapshot
                f.c.backend.snapshot = lambda now: dict(original(now), stop_complete=False)
            self.assertFalse(f.c.status(f.now)['can_confirm_stopped'], change)
            self.assertIsNotNone(f.c._confirmation_blocker(f.now), change)

    def test_lie_down_target_can_be_confirmed_but_wake_cannot(self):
        f = self.fixture(); d = f.dog
        d.request_action = d.check.action = 'lie-down'
        fresh(d, f.now, 4, .082)
        self.assertIsNone(d.posture_confirmation_blocker(f.now))
        d.request_action = 'wake'
        self.assertIsNotNone(d.posture_confirmation_blocker(f.now))

    def test_completed_stand_exposes_human_confirmation_with_biased_velocity(self):
        f = self.fixture(); d = f.dog
        d.finish('STABLE', 'target observed')
        d.manual_still_until = -1.
        f.motion_override.update(LinearX=.044, LinearY=.035, OmegaZ=.06)
        status = f.send()
        self.assertTrue(status['can_confirm_stopped'])
        self.assertFalse(status['can_teleop'])
        f.send(action='confirm-stopped')
        self.assertTrue(d.manual_still_valid(f.now))
        self.assertTrue(f.c.status(f.now)['can_teleop'])
        self.assertIsNone(d.trial)
        self.assertIsNone(d.job)
        self.assertEqual(d.check.command_id, 99)
        self.assertFalse(d.check.ack)

    def test_persistent_report_gap_requires_current_target_and_confirmation(self):
        f = self.fixture(); d = f.dog
        d.finish('EXECUTING', 'sent')
        d.check.sent_at = f.now-1.
        for now in (f.now+.4, f.now+2.5):
            motion = d.check.reports[4]
            fresh(d, now, 17, .55)
            d.check.reports[4] = motion
            d.observe_posture_completion(now)
        self.assertEqual(d.phase, 'UNKNOWN')
        self.assertEqual(d.posture_recovery_kind, 'feedback_gap')
        self.assertFalse(f.c.status(f.now+2.5)['can_confirm_stopped'])
        f.now += 2.6; f.c.last_tick = f.now
        status = f.send()
        self.assertTrue(status['can_confirm_stopped'])
        self.assertIn('report 4', status['posture_diagnostics']['last_blocker'])
        self.assertFalse(status['posture_diagnostics']['ack_received'])
        f.send(action='confirm-stopped')
        self.assertEqual(d.phase, 'STABLE')
        self.assertIsNone(d.job)
        self.assertEqual(d.check.command_id, 99)

    def test_fault_during_stale_motion_is_never_classified_as_report_gap(self):
        f = self.fixture(); d = f.dog
        d.finish('EXECUTING', 'sent')
        d.check.sent_at = f.now-1.
        d.check.reports[6][1]['BasicStatus']['ControlUsageMode'] = 1
        d.check.reports[3][1]['ErrorList'] = [{'errorCode':33794, 'component':2}]
        d.observe_posture_completion(f.now+.4)
        self.assertEqual(d.phase, 'UNKNOWN')
        self.assertFalse(d.posture_timeout_pending)
        self.assertIn('33794', d.reason)
        self.assertFalse(f.c.status(f.now+.4)['can_confirm_stopped'])
        # Fresh later reports must not turn a true error into a typed gap.
        f.now += .5; f.c.last_tick = f.now
        status = f.send()
        self.assertFalse(status['can_confirm_stopped'])

    def test_completed_pose_with_hardware_fault_cannot_be_confirmed(self):
        f = self.fixture(); d = f.dog
        d.finish('STABLE', 'target observed')
        d.check.reports[3][1]['ErrorList'] = [{'errorCode':33793, 'component':2}]
        self.assertFalse(f.c.status(f.now)['can_confirm_stopped'])

    def test_lidar_source_warning_keeps_manual_completed_pose_recovery_available(self):
        f = self.fixture(); d = f.dog
        d.finish('STABLE', 'target observed')
        d.check.reports[3][1]['ErrorList'] = [{'errorCode':33794, 'component':2}]
        status = f.c.status(f.now)
        self.assertTrue(status['can_confirm_stopped'])
        self.assertIn('不阻断', status['health'])
        self.assertEqual(status['observation_warnings'][0]['errorCode'], 33794)

    def test_stale_basic_with_lidar_warning_waits_but_cannot_authorize_motion(self):
        f = self.fixture(); d = f.dog
        d.finish('EXECUTING', 'sent')
        d.check.sent_at = f.now-1.
        d.check.reports[3][1]['ErrorList'] = [{'errorCode':33794, 'component':2}]
        d.check.reports[6] = (f.now-1.1, d.check.reports[6][1])
        d.observe_posture_completion(f.now)
        self.assertEqual(d.phase, 'EXECUTING')
        self.assertIn('report 6', d.reason)
        self.assertFalse(d.posture_timeout_pending)
        status = f.c.status(f.now)
        self.assertFalse(status['can_teleop'])
        self.assertFalse(status['can_confirm_stopped'])
        self.assertEqual(status['observation_warnings'], [])
        # The unchanged reported target is considered only after fresh data.
        f.now += .2; fresh(d, f.now, 17, .55)
        d.check.reports[6][1]['BasicStatus'].update(ControlUsageMode=0, Gait=4097)
        d.check.reports[3][1]['ErrorList'] = [{'errorCode':33794, 'component':2}]
        d.observe_posture_completion(f.now)
        self.assertEqual(d.phase, 'EXECUTING')
        self.assertIsNone(d.posture_feedback_wait_since)
        # A fresh switch to navigation immediately blocks this exception.
        d.check.reports[6][1]['BasicStatus']['ControlUsageMode'] = 1
        d.observe_posture_completion(f.now)
        self.assertEqual(d.phase, 'UNKNOWN')
        self.assertFalse(d.posture_timeout_pending)

    def test_confirmed_posture_does_not_pin_future_mode_selection_to_old_pose(self):
        f = self.fixture(); d = f.dog
        d.finish('STABLE', 'target observed')
        f.send(action='confirm-stopped')
        self.assertFalse(d.has_posture_confirmation_context())
        fresh(d, f.now, 4, .082)
        d.check.reports[6][1]['BasicStatus'].update(ControlUsageMode=0, Gait=4097)
        f.c.pending_mode = 'ARM'
        self.assertIsNone(f.c._confirmation_blocker(f.now))
        self.assertTrue(f.c.status(f.now)['can_confirm_stopped'])


if __name__ == '__main__': unittest.main()
