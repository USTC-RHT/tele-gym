"""Only new supervisor cases; imports old fixtures without running their suites."""
from pathlib import Path
import sys
import unittest

BASE = Path(__file__).resolve().parents[2] / 'arm_teleop_v194/minipc'
if BASE.is_dir():
    sys.path.append(str(BASE))
import test_arm_stow_supervisor as fixtures
from realman_teleop import ZERO


class SameArmRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.StowSupervisorTests()
        self.f.setUp()

    def test_failed_stow_recovers_with_one_arm_tap_and_synchronous_neutral(self):
        f = self.f
        f.start()
        f.backend.stow_active = False
        f.backend.phase = 'FAILED'
        f.backend.stopped = True
        f.send()
        f.send()
        f.backend.submit_calls.clear()
        f.select('ARM')
        self.assertEqual(f.c.mode, 'ARM')
        self.assertEqual(f.c.arm.phase, 'ACTIVE')
        self.assertTrue(f.backend.submit_calls)
        self.assertEqual(f.backend.submit_calls[0][0], ZERO)
        self.assertEqual(len(f.backend.start_calls), 1)

    def test_recovery_keeps_single_authorization_and_completion_keeps_arm_active(self):
        f = self.f
        f.start()
        authorization = dict(f.c.stow_request)
        epoch, request_id = f.c.mode_epoch, f.c.stow_request['id']
        f.backend.phase = 'PLANNING'  # Backend task recovery uses this compatible UI phase.
        for _ in range(5):
            f.send()
            self.assertEqual(f.c.stow_request, authorization)
            self.assertEqual(f.c.arm.phase, 'ACTIVE')
            self.assertEqual(f.c.mode_epoch, epoch)
        f.backend.phase = 'COMPLETED'
        f.backend.stow_active = False
        f.backend.stopped = True
        f.send()
        self.assertIsNone(f.c.stow_request)
        self.assertEqual(f.c.arm.phase, 'ACTIVE')
        self.assertEqual(f.c.mode_epoch, epoch)
        self.assertEqual(len(f.backend.start_calls), 1)
        self.assertGreater(request_id, 0)

    def test_mode_switch_or_physical_stop_revokes_recovering_task(self):
        f = self.f
        f.start()
        f.backend.phase = 'PLANNING'
        f.send(action='select-dog')
        self.assertIsNone(f.c.stow_request)
        self.assertFalse(f.backend.stow_active)
        self.assertEqual(len(f.backend.start_calls), 1)
        f = fixtures.StowSupervisorTests()
        f.setUp()
        f.start()
        f.send(keys=['STOP'])
        self.assertIsNone(f.c.stow_request)
        self.assertFalse(f.backend.stow_active)


if __name__ == '__main__':
    unittest.main()
