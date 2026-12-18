import math
import unittest

from realman_teleop import ArmTeleop, ZERO


class ArmInputTests(unittest.TestCase):
    def setUp(self):
        self.arm = ArmTeleop()
        self.now = 10.
        self.feed()
        self.arm.start(self.now)

    def feed(self, axes=None, keys=None):
        self.now += .05
        self.arm.receive(dict(valid=True, sample_age_ms=0, axes=axes or [0.]*4,
                              pressed=keys or []), self.now, self.now)
        return self.arm.tick(self.now)

    def test_default_xyz_and_yaw_simultaneous(self):
        for _ in range(15):
            v = self.feed([1., 1., 1., 1.])
        self.assertTrue(all(v[i] > 0 for i in (0, 1, 2, 5)))
        self.assertEqual(v[3:5], (0., 0.))
        self.assertAlmostEqual(math.sqrt(sum(x*x for x in v[:3])), .03)
        self.assertAlmostEqual(v[5], .12)

    def test_l1_press_and_release_require_recenter(self):
        self.feed([.8]*4)
        self.assertEqual(self.feed([.8]*4, ["L1"]), ZERO)
        self.assertEqual(self.feed([.8]*4, ["L1"]), ZERO)
        self.feed(keys=["L1"])
        v = self.feed([1., 1., 1., 1.], ["L1"])
        self.assertEqual(v[:3], (0.,)*3)
        self.assertTrue(all(x > 0 for x in v[3:]))
        self.assertEqual(self.feed([.8]*4), ZERO)
        self.assertEqual(self.feed([.8]*4), ZERO)
        self.feed()
        self.assertGreater(self.feed([0., 1., 0., 0.])[0], 0.)

    def test_release_zero_does_not_disarm(self):
        self.feed([1.]*4)
        self.assertEqual(self.feed(), ZERO)
        self.assertEqual(self.arm.phase, "ACTIVE")

    def test_timeout_does_not_resume(self):
        self.feed([1.]*4)
        self.now += .5
        self.assertEqual(self.arm.tick(self.now), ZERO)
        self.feed()
        self.assertEqual(self.feed([1.]*4), ZERO)
        with self.assertRaises(ValueError): self.arm.start(self.now)

    def test_stop_bad_data_and_old_ticket(self):
        for change in (dict(pressed=["STOP"]), dict(axes=[float("nan")]*4),
                       dict(axes=[True]*4), dict(axes=[2.]*4), dict(sample_age_ms=151)):
            self.setUp()
            p = dict(valid=True, sample_age_ms=0, axes=[1.]*4, pressed=[])
            p.update(change)
            self.assertFalse(self.arm.receive(p, self.now, self.now))
            self.assertEqual(self.arm.tick(self.now), ZERO)
        self.setUp()
        self.assertFalse(self.arm.receive(dict(valid=True, sample_age_ms=0, axes=[0.]*4, pressed=[]), self.now, self.now-1))

    def test_health_stops_and_reversal_crosses_zero(self):
        self.feed([0., 1., 0., 0.])
        self.assertEqual(self.feed([0., -1., 0., 0.]), ZERO)
        self.assertLess(self.feed([0., -1., 0., 0.])[0], 0.)
        self.assertEqual(self.arm.tick(self.now, "arm fault"), ZERO)
        self.assertEqual(self.arm.phase, "STOPPING")


if __name__ == "__main__":
    unittest.main()
