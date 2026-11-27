"""Recorded input timing recovery; fake backend, no hardware/network commands."""
import unittest

from realman_teleop import ArmTeleop, ZERO
import test_m20_dual_control as fixtures
from test_m20_posture_service import input_packet, fresh


def packet(axes=None, **changes):
    value = dict(valid=True, sample_age_ms=13, axes=axes or [0.]*4, pressed=[])
    value.update(changes)
    return value


class InputJitterTests(unittest.TestCase):
    def arm(self):
        arm = ArmTeleop()
        arm.receive(packet(), 10., 10.)
        arm.start(10.)
        return arm

    def dual(self):
        fixture = fixtures.DualTests()
        fixture.setUp()
        fixture.select('ARM')
        fixture.send(action='teleop-start')
        fixture.send([0., 1., 0., 0.])
        return fixture

    def test_recorded_191ms_expiry_outputs_zero_without_disarming(self):
        arm = self.arm()
        arm.receive(packet([0., 1., 0., 0.]), 10.05, 10.05-.1148)
        for now in (10.10, 10.15, 10.20): arm.tick(now)
        self.assertEqual(arm.tick(10.05+.1916), ZERO)
        self.assertTrue(arm.input_paused)
        self.assertEqual(arm.phase, 'ACTIVE')
        self.assertLess(arm.valid_until, 0.)

    def test_recovery_requires_ack_and_actual_neutral_then_new_push(self):
        arm = self.arm()
        arm.pause_input(10.05)
        arm.receive(packet([0., 1., 0., 0.]), 10.10, 10.10)
        self.assertEqual(arm.tick(10.10, stop_complete=True), ZERO)
        self.assertTrue(arm.input_paused)
        arm.receive(packet(), 10.15, 10.15)
        self.assertEqual(arm.tick(10.15, stop_complete=False), ZERO)
        self.assertTrue(arm.input_paused)
        arm.receive(packet(), 10.20, 10.20)
        self.assertEqual(arm.tick(10.20, stop_complete=True), ZERO)
        self.assertFalse(arm.input_paused)
        arm.receive(packet([0., 1., 0., 0.]), 10.25, 10.25)
        self.assertGreater(arm.tick(10.25)[0], 0.)

    def test_sustained_disconnect_latches_and_new_packets_cannot_restart(self):
        arm = self.arm()
        for n in range(1, 42): arm.tick(10.+n*.05)
        self.assertEqual(arm.phase, 'STOPPING')
        arm.receive(packet(), 12.10, 12.10)
        arm.receive(packet([1.]*4), 12.15, 12.15)
        self.assertEqual(arm.tick(12.15), ZERO)
        self.assertEqual(arm.phase, 'STOPPING')

    def test_stale_frames_do_not_extend_grace_and_malformed_input_is_not_jitter(self):
        arm = self.arm()
        for n in range(1, 42):
            now = 10.+n*.05
            arm.receive(packet([1.]*4), now, 9.)
            arm.tick(now)
        self.assertEqual(arm.last_rx, 10.)
        self.assertEqual(arm.phase, 'STOPPING')
        for invalid in (packet(pressed=['STOP']), packet([float('nan')]*4), packet(sample_age_ms=201)):
            arm = self.arm()
            arm.receive(invalid, 10.05, 10.05)
            self.assertEqual(arm.phase, 'STOPPING')

    def test_recorded_267ms_ticket_pauses_and_expired_button_is_rejected(self):
        f = self.dual(); f.now += .2079
        c = f.c
        c.last_tick = c.arm.last_tick = f.now-.0148
        fresh(f.dog, f.now, 17, .55)
        p = input_packet(f.dog, f.now)
        p.update(axes=[0., 1., 0., 0.], sample_age_ms=13, ticket='delayed')
        f.dog.tickets.append(('delayed', f.now-.2675))
        f.rid += 1
        p['request'] = dict(id=f.rid, action='gripper-close', mode='ARM', mode_epoch=c.mode_epoch)
        c.accept(p, f.now); c.tick(f.now)
        self.assertEqual(c.arm.phase, 'ACTIVE')
        self.assertTrue(c.arm.input_paused)
        self.assertEqual(c.backend.twist, ZERO)
        self.assertEqual(c.ack_phase, 'REJECTED')
        f.send([0., 1., 0., 0.])
        self.assertEqual(c.backend.twist, ZERO)
        f.send()
        self.assertFalse(c.arm.input_paused)
        f.send([0., 1., 0., 0.])
        self.assertGreater(c.backend.twist[0], 0.)

    def test_l1_aged_ticket_is_pause_but_mode_chord_still_stops(self):
        f = self.dual(); f.send(keys=['L1'])
        p = input_packet(f.dog, f.now)
        p.update(pressed=['L1'], ticket='delayed')
        f.dog.tickets.append(('delayed', f.now-.27))
        f.c.accept(p, f.now)
        self.assertEqual(f.c.arm.phase, 'ACTIVE')
        self.assertTrue(f.c.arm.input_paused)
        f.send(keys=['L1', 'R1'])
        self.assertEqual(f.c.arm.phase, 'STOPPING')

    def test_gesture_timeout_pauses_arm_then_latches_if_input_stays_missing(self):
        f = self.dual()
        for _ in range(6):
            f.now += .05; fresh(f.dog, f.now, 17, .55); f.c.tick(f.now)
        self.assertTrue(f.c.arm.input_paused)
        self.assertEqual(f.c.arm.phase, 'ACTIVE')
        self.assertEqual(f.c.backend.twist, ZERO)
        for _ in range(35):
            f.now += .05; fresh(f.dog, f.now, 17, .55); f.c.tick(f.now)
        self.assertEqual(f.c.arm.phase, 'STOPPING')
        f.send(); f.send([1.]*4)
        self.assertEqual(f.c.backend.twist, ZERO)

    def test_151_to_200ms_sdk_samples_pause_without_refreshing_motion(self):
        for age in (151, 200):
            arm = self.arm()
            self.assertFalse(arm.receive(packet([1.]*4, sample_age_ms=age), 10.05, 10.05))
            self.assertTrue(arm.input_paused)
            self.assertEqual(arm.phase, 'ACTIVE')
            self.assertEqual(arm.last_rx, 10.)
            self.assertLess(arm.valid_until, 0.)
            self.assertEqual(arm.tick(10.05), ZERO)

    def test_modifier_held_after_pause_requires_recenter_without_latching(self):
        for tick_during_gap in (False, True):
            f = self.dual()
            f.send(keys=['L1']); f.send([.5, 0., 0., 0.], ['L1'])
            for _ in range(6):
                f.now += .05
                fresh(f.dog, f.now, 17, .55)
                if tick_during_gap: f.c.tick(f.now)
            if not tick_during_gap:
                # Model a network gap with a healthy supervisor, before accept.
                f.c.last_tick = f.c.arm.last_tick = f.now
            f.send([.5, 0., 0., 0.], ['L1'])
            self.assertEqual(f.c.arm.phase, 'ACTIVE')
            self.assertTrue(f.c.arm.input_paused)
            self.assertEqual(f.c.backend.twist, ZERO)
            f.send(keys=['L1'])
            self.assertFalse(f.c.arm.input_paused)
            f.send([.5, 0., 0., 0.], ['L1'])
            self.assertGreater(f.c.backend.twist[3], 0.)

    def test_zero_output_recovery_window_can_survive_short_wifi_gap(self):
        arm = self.arm()
        for n in range(1, 21): self.assertEqual(arm.tick(10.+n*.05), ZERO)
        self.assertEqual(arm.phase, 'ACTIVE')
        arm.receive(packet([1.]*4), 11.05, 11.05)
        self.assertEqual(arm.tick(11.05), ZERO)
        arm.receive(packet(), 11.1, 11.1)
        self.assertEqual(arm.tick(11.1, stop_complete=True), ZERO)
        self.assertFalse(arm.input_paused)

    def test_real_fault_and_supervisor_stall_still_latch(self):
        for fault, dt in (('joint fault', .05), (None, .2)):
            arm = self.arm(); arm.pause_input(10.01)
            arm.tick(10.+dt, fault)
            self.assertEqual(arm.phase, 'STOPPING')


if __name__ == '__main__': unittest.main()
