"""Dog input recovery with no robot I/O; replay observed timing and failure paths."""
import unittest
from m20_continuous_teleop import ContinuousTeleop, ZERO
from test_m20_stick_trial import sample
import test_m20_dual_control as fixtures
from test_m20_posture_service import fresh, input_packet


class DogJitterTests(unittest.TestCase):
    def ready(self):
        t = ContinuousTeleop(recover_input_jitter=True)
        t.receive(sample(), 10., 10.)
        t.arm(10.)
        return t

    def test_recorded_ticket_expiry_zeroes_without_disarming(self):
        t = self.ready()
        t.receive(sample(1.), 10.05, 10.05-.17354)
        for now in (10.05, 10.10, 10.15): t.tick(now)
        self.assertEqual(t.tick(10.1959), ZERO)
        self.assertTrue(t.input_paused)
        self.assertEqual(t.phase, 'ACTIVE')
        # Held input, even fresh, cannot resume.
        t.receive(sample(1.), 10.20, 10.20)
        self.assertEqual(t.tick(10.20), ZERO)
        # Neutral is insufficient before a zero command was actually emitted.
        t.receive(sample(), 10.25, 10.25)
        self.assertEqual(t.tick(10.25), ZERO)
        self.assertTrue(t.input_paused)
        t.record_zero_sent(10.26)
        t.tick(10.27)
        self.assertTrue(t.input_paused)
        t.receive(sample(), 10.30, 10.30)
        self.assertEqual(t.tick(10.30), ZERO)
        self.assertFalse(t.input_paused)
        t.receive(sample(1.), 10.35, 10.35)
        self.assertGreater(t.tick(10.35)[0], 0.)

    def test_missing_or_old_packets_cannot_extend_grace(self):
        for stale in (False, True):
            t = self.ready()
            for n in range(1, 42):
                now = 10.+n*.05
                if stale: t.receive(sample(1.), now, 9.)
                self.assertEqual(t.tick(now), ZERO)
            self.assertEqual(t.phase, 'STOPPING')
            t.receive(sample(), 12.10, 12.10)
            t.receive(sample(1.), 12.15, 12.15)
            self.assertEqual(t.tick(12.15), ZERO)

    def test_late_fresh_packet_without_intermediate_tick_still_latches(self):
        t = self.ready()
        t.receive(sample(1.), 12.1, 12.1)
        self.assertEqual(t.phase, 'STOPPING')

    def test_fault_stop_bad_sample_and_loop_stall_still_latch(self):
        for p in (sample(pressed=['STOP']), sample(sample_age_ms=201),
                  sample(axes=[float('nan')]*4), sample(valid=False)):
            t = self.ready(); t.receive(p, 10.05, 10.05)
            self.assertEqual(t.phase, 'STOPPING')
        for dt, health in ((.2, None), (.05, 'AOS离线')):
            t = self.ready(); t.tick(10.+dt, health)
            self.assertEqual(t.phase, 'STOPPING')

    def test_sdk_age_difference_pauses_without_extending_lease(self):
        t = self.ready()
        t.receive(sample(1., sample_age_ms=175), 10.05, 10.05)
        self.assertNotEqual(t.phase, 'STOPPING')
        self.assertTrue(t.input_paused)
        self.assertEqual(t.last_good_input_at, 10.)
        self.assertLess(t.valid_until, 0.)
        self.assertEqual(t.tick(10.05), ZERO)

    def test_dual_gesture_timeout_and_stale_ticket_pause_but_stop_latches(self):
        f = fixtures.DualTests(); f.setUp(); f.select('DOG')
        f.send(action='teleop-start'); t = f.dog.trial
        t.arm(f.now); f.dog.phase = 'TRIAL'
        self.assertTrue(t.recover_input_jitter)
        for _ in range(6):
            f.now += .05; fresh(f.dog, f.now, 17, .55)
            f.c.tick(f.now); t.tick(f.now)
        self.assertTrue(t.input_paused)
        self.assertNotEqual(t.phase, 'STOPPING')
        p = input_packet(f.dog, f.now)
        p.update(axes=[0., 1., 0., 0.], ticket='old')
        f.dog.tickets.append(('old', f.now-.27))
        f.c.accept(p, f.now)
        self.assertNotEqual(t.phase, 'STOPPING')
        f.send(action='teleop-stop')
        self.assertEqual(t.phase, 'STOPPING')


if __name__ == '__main__': unittest.main()
