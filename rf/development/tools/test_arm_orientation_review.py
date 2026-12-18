"""Independent touch-orientation review: fake feedback/output only, no hardware IO."""
import copy
import unittest

import test_touch_dual_control as touch_fakes
from m20_arm_touch_control import DualController
from m20_posture_service import Controller
from realman_teleop import ZERO


class ArmOrientationReviewTests(unittest.TestCase):
    packet = touch_fakes.TouchControlTests.packet
    send = touch_fakes.TouchControlTests.send
    select = touch_fakes.TouchControlTests.select

    def setUp(self):
        self.dog = Controller(True, False, True)
        self.backend = touch_fakes.FakePhysicalBackend()
        self.c = DualController(self.dog, self.backend)
        self.c.attach()
        self.dog.connected = self.dog.trial_worker_ready = True
        self.now, self.rid = 10., 0
        self.motion, self.basic = {}, {}
        self.last_dog_output = (0.,) * 3
        self.send()
        self.select('ARM')

    def toggle(self, enabled, axes=None, keys=None, epoch=None):
        packet = self.packet(axes=axes, keys=keys, action='set-arm-orientation', epoch=epoch)
        packet['request']['enabled'] = enabled
        before = copy.deepcopy(packet)
        self.c.accept(packet, self.now)
        self.assertEqual(packet, before, 'Controller rewrote physical input')
        self.now += .005
        self.c.tick(self.now)
        return self.c.status(self.now)

    def test_handoff_requires_new_epoch_neutral_and_backend_stop_ack(self):
        self.send([0., 1., 0., 0.])
        old_epoch = self.c.mode_epoch
        self.backend.stopped = False
        self.toggle(True, axes=[0., 1., 0., 0.])
        self.assertEqual(self.backend.twist, ZERO)
        self.assertTrue(self.c.orientation_handoff)
        old_lease = self.c.arm.valid_until
        self.send(epoch=old_epoch)
        self.assertEqual(self.c.arm.valid_until, old_lease)
        self.assertTrue(self.c.orientation_handoff)
        self.send()
        self.assertTrue(self.c.orientation_handoff, 'Neutral cannot replace backend stop ACK')
        self.send([0., 1., 0., 0.])
        self.assertEqual(self.backend.twist, ZERO)
        self.backend.stopped = True
        self.send([0., 1., 0., 0.])
        self.assertEqual(self.backend.twist, ZERO)
        self.send()
        self.assertFalse(self.c.orientation_handoff)
        self.send([0., 1., 0., 0.])
        self.assertEqual(self.backend.twist[:3], ZERO[:3])
        self.assertTrue(any(self.backend.twist[3:]))

    def test_pending_orientation_can_be_closed_without_first_recentering(self):
        self.backend.stopped = False
        self.toggle(True, axes=[0., 1., 0., 0.])
        enabled_epoch = self.c.mode_epoch
        self.send([0., 1., 0., 0.])
        self.assertTrue(self.c.status(self.now)['can_set_arm_orientation'])
        self.toggle(False, axes=[0., 1., 0., 0.])
        self.assertEqual(self.c.ack_phase, 'STABLE')
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertGreater(self.c.mode_epoch, enabled_epoch)
        self.assertTrue(self.c.orientation_handoff)
        self.assertEqual(self.backend.twist, ZERO)
        self.backend.stopped = True
        self.send()
        self.send([0., 1., 0., 0.])
        self.assertTrue(any(self.backend.twist[:3]))
        self.assertEqual(self.backend.twist[3:], ZERO[3:])

    def test_physical_l1_does_not_change_the_touch_mapping_or_raw_input(self):
        self.send([0., 1., 0., 0.], keys=['L1'])
        self.assertTrue(any(self.backend.twist[:3]))
        self.assertFalse(self.c.arm.modifier)
        self.toggle(True, keys=['L1'])
        self.send(keys=['L1'])
        self.send([0., 1., 0., 0.], keys=['L1'])
        self.assertTrue(any(self.backend.twist[3:]))
        self.send([0., 1., 0., 0.])
        self.assertTrue(self.c.arm.modifier)
        self.assertEqual(self.backend.twist[:3], ZERO[:3])

    def test_stop_beats_orientation_request_with_old_epoch_and_bad_axes(self):
        self.toggle(True)
        packet = self.packet(action='set-arm-orientation', epoch=self.c.mode_epoch - 1)
        packet.update(pressed=['STOP'], axes=None, valid=False, sample_age_ms=999)
        packet['request']['enabled'] = True
        self.c.accept(packet, self.now)
        self.assertEqual(self.backend.twist, ZERO)
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c.orientation_handoff)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(self.c.ack_phase, 'REJECTED')

    def test_touch_stop_also_works_with_old_epoch_and_invalid_controller_sample(self):
        self.toggle(True)
        packet = self.packet(action='teleop-stop', epoch=self.c.mode_epoch - 1)
        packet.update(axes=None, valid=False, sample_age_ms=999)
        self.c.accept(packet, self.now)
        self.assertEqual(self.backend.twist, ZERO)
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c.orientation_handoff)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')
        self.assertEqual(self.c.ack_phase, 'STABLE')

    def test_disconnect_and_new_session_reset_orientation(self):
        self.toggle(True)
        self.c.detach('not-the-active-session')
        self.assertTrue(self.c.arm.touch_orientation)
        self.c.detach(self.c.session)
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c.orientation_handoff)
        self.c.attach()
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertIsNone(self.c.mode)

    def test_backend_fault_resets_orientation(self):
        self.toggle(True)
        self.backend.fault = 'fake controller fault'
        self.send()
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c.orientation_handoff)
        self.assertEqual(self.backend.twist, ZERO)

    def test_buffered_input_rejection_resets_orientation(self):
        self.toggle(True)
        self.c.reject_buffered_input(self.now)
        self.assertFalse(self.c.arm.touch_orientation)
        self.assertFalse(self.c.orientation_handoff)
        self.assertEqual(self.backend.twist, ZERO)

    def test_old_epoch_orientation_request_preserves_parent_stop_policy(self):
        self.send([0., 1., 0., 0.])
        self.assertTrue(any(self.backend.twist))
        packet = self.packet(axes=[0., 1., 0., 0.], action='set-arm-orientation', epoch=self.c.mode_epoch - 1)
        packet['request']['enabled'] = True
        self.c.accept(packet, self.now)
        self.assertEqual(self.c.ack_phase, 'REJECTED')
        self.assertEqual(self.backend.twist, ZERO, 'Old epoch with a touch request must revoke the old output too')
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')


if __name__ == '__main__':
    unittest.main()
