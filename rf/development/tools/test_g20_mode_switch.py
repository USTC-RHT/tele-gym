import unittest

from g20_mode_switch import CHORDS, ModeGesture


class ModeGestureTests(unittest.TestCase):
    def setUp(self):
        self.g = ModeGesture()
        self.zero = [0.] * 4
        self.g.update(self.zero, [], 0.)

    def hold(self, keys, start=.05, count=15):
        results = [self.g.update(self.zero, keys, start+i*.05) for i in range(count)]
        self.assertTrue(all(r.inhibit_motion for r in results))
        self.assertTrue(all(r.requested_mode is None for r in results))
        return start+(count-1)*.05

    def test_each_chord_emits_once_after_release(self):
        for chord, mode in CHORDS.items():
            with self.subTest(mode=mode):
                self.setUp()
                end = self.hold(list(chord))
                r = self.g.update(self.zero, [], end+.05)
                self.assertEqual(r.requested_mode, mode)
                self.assertTrue(r.inhibit_motion)
                self.assertIsNone(self.g.update(self.zero, [], end+.1).requested_mode)

    def test_short_press_does_not_select(self):
        self.hold(["L1", "R1"], count=4)
        self.assertIsNone(self.g.update(self.zero, [], .25).requested_mode)

    def test_arm_chord_selects_combined_arm_mode(self):
        end = self.hold(["L2", "R2"])
        self.assertEqual(self.g.update(self.zero, [], end+.05).requested_mode, "ARM")

    def test_old_rotation_chord_does_not_select_a_mode(self):
        self.hold(["L1", "R2"])
        self.assertIsNone(self.g.update(self.zero, [], .8).requested_mode)

    def test_staggered_press_and_release(self):
        self.g.update(self.zero, ["L1"], .05)
        end = self.hold(["L1", "R1"], start=.1)
        self.g.update(self.zero, ["R1"], end+.05)
        self.assertEqual(self.g.update(self.zero, [], end+.1).requested_mode, "DOG")

    def test_partial_hold_does_not_qualify(self):
        self.g.update(self.zero, ["L1", "R1"], .05)
        for i in range(2, 18):
            self.g.update(self.zero, ["L1"], i*.05)
        self.assertIsNone(self.g.update(self.zero, [], .9).requested_mode)

    def test_partial_button_keeps_output_inhibited_between_packets(self):
        self.g.update(self.zero, ["L1"], .05)
        self.assertTrue(self.g.tick(.1).inhibit_motion)

    def test_interrupted_chord_hold_does_not_accumulate(self):
        self.g.update(self.zero, ["L1", "R1"], .05)
        for i in range(2, 16):
            self.g.update(self.zero, ["L1"], i*.05)
        self.g.update(self.zero, ["L1", "R1"], .8)
        self.assertIsNone(self.g.update(self.zero, [], .85).requested_mode)

    def test_new_session_requires_released_neutral_baseline(self):
        self.g = ModeGesture()
        self.hold(["L2", "R2"])
        self.assertIsNone(self.g.update(self.zero, [], .8).requested_mode)

    def test_timeout_during_hold_prevents_switch(self):
        self.hold(["L2", "R2"])
        self.assertTrue(self.g.tick(1.1).stop_requested)
        self.assertIsNone(self.g.update(self.zero, [], 1.15).requested_mode)

    def test_gap_without_tick_prevents_switch(self):
        self.hold(["L2", "R2"])
        self.assertIsNone(self.g.update(self.zero, [], 1.1).requested_mode)

    def test_stop_wins_over_chord(self):
        self.hold(["L2", "R2"])
        self.assertTrue(self.g.update(self.zero, ["L2", "R2", "STOP"], .8).stop_requested)
        self.assertIsNone(self.g.update(self.zero, [], .85).requested_mode)

    def test_deflection_cancels_qualified_gesture(self):
        self.hold(["L2", "R2"])
        self.g.update([0., .5, 0., 0.], ["L2", "R2"], .8)
        self.assertIsNone(self.g.update(self.zero, [], .85).requested_mode)

    def test_chord_change_requires_full_release(self):
        self.hold(["L2", "R2"])
        self.assertTrue(self.g.update(self.zero, ["L1", "R1"], .8).stop_requested)
        self.assertIsNone(self.g.update(self.zero, [], .85).requested_mode)

    def test_invalid_values_and_clock_are_rejected(self):
        for axes, keys, valid in [
                ([float("nan"), 0., 0., 0.], [], True),
                ([True, 0., 0., 0.], [], True),
                ([2., 0., 0., 0.], [], True),
                (self.zero, [None], True), (self.zero, [], False)]:
            self.assertTrue(self.g.update(axes, keys, .05, valid).stop_requested)
        self.assertTrue(self.g.tick(-1).stop_requested)

    def test_ordinary_sticks_do_not_select_a_mode(self):
        r = self.g.update([.5, .4, .3, .2], [], .05)
        self.assertIsNone(r.requested_mode)
        self.assertFalse(r.inhibit_motion)


if __name__ == "__main__":
    unittest.main()
