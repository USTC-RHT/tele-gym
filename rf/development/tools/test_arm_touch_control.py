"""Real production wrapper with fake backend/feedback; no device transport."""
import unittest
from unittest.mock import patch
import test_touch_dual_control as fixtures
import test_touch_posture_flow as posture
from m20_arm_touch_control import DualController
from realman_teleop import ZERO


class ProductionModeTests(fixtures.TouchControlTests):
    def setUp(self):
        with patch.object(fixtures, 'DualController', DualController):
            fixtures.TouchControlTests.setUp(self)

    def test_chords_never_select_mode_and_l1_orientation_modifier_survives(self):
        # Production deliberately replaces this legacy test's L1 expectation.
        for _ in range(15):
            self.send(keys=['L1', 'R1'])
        self.send()
        self.assertIsNone(self.c.mode)
        self.select('ARM')
        self.send(keys=['L1'])
        self.send([1., 1., 0., 0.], keys=['L1'])
        self.assertTrue(any(self.backend.twist[:3]))
        self.assertFalse(any(self.backend.twist[3:]))


class ProductionPostureTests(posture.TouchPostureFlowTests):
    def setUp(self):
        with patch.object(fixtures, 'DualController', DualController):
            fixtures.TouchControlTests.setUp(self)


class OrientationTests(unittest.TestCase):
    setUp = ProductionModeTests.setUp
    packet = fixtures.TouchControlTests.packet
    send = fixtures.TouchControlTests.send
    select = fixtures.TouchControlTests.select

    def toggle(self, enabled, axes=None, **kwargs):
        packet = self.packet(axes, action='set-arm-orientation', **kwargs)
        packet['request']['enabled'] = enabled
        self.c.accept(packet, self.now)
        self.now += .005
        self.c.tick(self.now)
        return self.c.status(self.now)

    def test_touch_latches_orientation_and_second_touch_restores_translation(self):
        self.select('ARM')
        self.send([0., .8, 0., 0.])
        old_epoch = self.c.mode_epoch
        result = self.toggle(True, [0., .8, 0., 0.])
        self.assertTrue(result['dual']['arm']['orientation_enabled'])
        self.assertTrue(result['dual']['arm']['orientation_pending_neutral'])
        self.assertEqual(self.backend.twist, ZERO)
        self.assertGreater(self.c.mode_epoch, old_epoch)
        for _ in range(4):
            self.send([0., .8, 0., 0.])
            self.assertEqual(self.backend.twist, ZERO)
        self.send()
        self.send([0., .8, 0., 0.])
        self.assertFalse(any(self.backend.twist[:3]))
        self.assertTrue(any(self.backend.twist[3:]))
        self.toggle(False)
        self.send()
        self.send([0., .8, 0., 0.])
        self.assertTrue(any(self.backend.twist[:3]))
        self.assertFalse(any(self.backend.twist[3:]))

    def test_physical_l1_does_not_change_mapping_and_raw_keys_untouched(self):
        self.select('ARM')
        packet = self.packet([0., .8, 0., 0.], ['L1'])
        self.c.accept(packet, self.now)
        self.now += .01
        self.c.tick(self.now)
        self.assertEqual(packet['pressed'], ['L1'])
        self.assertFalse(self.c.arm.modifier)
        self.assertTrue(any(self.backend.twist[:3]))
        self.toggle(True)
        self.send()
        self.send([0., .8, 0., 0.], ['L1'])
        self.assertTrue(self.c.arm.modifier)
        self.assertTrue(any(self.backend.twist[3:]))

    def test_old_epoch_during_handoff_cannot_resume_or_revoke_new_mapping(self):
        self.select('ARM')
        old = self.c.mode_epoch
        self.toggle(True)
        self.send([0., .8, 0., 0.], epoch=old)
        self.assertEqual(self.backend.twist, ZERO)
        self.assertTrue(self.c.arm.touch_orientation)
        self.assertTrue(self.c.orientation_handoff)
        self.send()
        self.send([0., .8, 0., 0.])
        self.assertTrue(any(self.backend.twist[3:]))

    def test_new_neutral_must_wait_for_backend_stop_ack(self):
        self.select('ARM')
        self.backend.stopped = False
        self.toggle(True)
        self.send()
        self.assertEqual(self.backend.twist, ZERO)
        self.assertTrue(self.c.orientation_handoff)
        self.send([0., .8, 0., 0.])
        self.backend.stopped = True
        self.send([0., .8, 0., 0.])
        self.assertEqual(self.backend.twist, ZERO)
        self.send()
        self.send([0., .8, 0., 0.])
        self.assertTrue(any(self.backend.twist[3:]))

    def test_can_switch_back_before_recenter(self):
        self.select('ARM')
        self.toggle(True, [0., .8, 0., 0.])
        self.toggle(False, [0., .8, 0., 0.])
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertTrue(self.c.orientation_handoff)
        self.assertEqual(self.backend.twist, ZERO)
        self.send()
        self.send([0., .8, 0., 0.])
        self.assertTrue(any(self.backend.twist[:3]))

    def test_same_desired_value_does_not_toggle_or_change_epoch(self):
        self.select('ARM')
        self.toggle(True)
        epoch = self.c.mode_epoch
        self.toggle(True)
        self.assertEqual(self.c.mode_epoch, epoch)
        self.assertTrue(self.c.arm.touch_orientation)

    def test_stop_preempts_even_same_packet_orientation_request(self):
        self.select('ARM')
        self.toggle(True)
        self.toggle(True, keys=['STOP'])
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c._active())
        self.assertEqual(self.backend.twist, ZERO)

    def test_leaving_arm_disconnect_and_fault_reset_mapping(self):
        for reason in ('mode', 'disconnect', 'fault'):
            with self.subTest(reason=reason):
                self.setUp()
                self.select('ARM')
                self.toggle(True)
                self.send()
                if reason == 'mode':
                    self.select('DOG')
                elif reason == 'disconnect':
                    self.c.detach(self.c.session)
                else:
                    self.backend.fault = 'test fault'
                    self.c.tick(self.now)
                self.assertFalse(self.c.arm.touch_orientation)
                self.assertEqual(self.backend.twist, ZERO)

    def test_strict_bool_and_old_request_epoch_reject(self):
        self.select('ARM')
        for invalid in (1, 0, 'true', None):
            self.toggle(invalid)
            self.assertEqual(self.c.ack_phase, 'REJECTED')
            self.assertFalse(self.c.arm.touch_orientation)
        self.toggle(True, epoch=self.c.mode_epoch-1)
        self.assertEqual(self.c.ack_phase, 'REJECTED')
        self.assertFalse(self.c.arm.touch_orientation)

    def test_dog_mode_and_stale_samples_cannot_enable_orientation(self):
        self.select('DOG')
        self.toggle(True)
        self.assertEqual(self.c.ack_phase, 'REJECTED')
        self.select('ARM')
        self.toggle(True, extra={'sample_age_ms': 151})
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertEqual(self.c.ack_phase, 'REJECTED')


if __name__ == '__main__':
    unittest.main()
