"""Ensure both cameras share a hard traffic budget; no physical devices."""
import unittest
from m20_preview_policy import PreviewBudget, MAX_JPEG_BYTES, BYTES_PER_SECOND, BURST_BYTES


class PreviewBudgetTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.
        self.budget = PreviewBudget(lambda: self.now)

    def test_parallel_camera_burst_cannot_double_the_budget(self):
        self.assertTrue(self.budget.allow(MAX_JPEG_BYTES))
        self.assertTrue(self.budget.allow(MAX_JPEG_BYTES))
        self.assertFalse(self.budget.allow(1))
        self.now += .125
        self.assertTrue(self.budget.allow(BYTES_PER_SECOND//8))
        self.assertFalse(self.budget.allow(1))

    def test_long_idle_does_not_build_a_large_burst(self):
        self.now += 100.
        self.assertTrue(self.budget.allow(MAX_JPEG_BYTES))
        self.assertTrue(self.budget.allow(MAX_JPEG_BYTES))
        self.assertFalse(self.budget.allow(MAX_JPEG_BYTES))

    def test_whole_second_payload_stays_bounded(self):
        total = 0
        for _ in range(1000):
            if self.budget.allow(8192): total += 8192
            self.now += .001
        self.assertLessEqual(total, BURST_BYTES+BYTES_PER_SECOND)

    def test_main_and_pip_close_together_do_not_force_spurious_backoff(self):
        self.assertTrue(self.budget.allow(25*1024))
        self.now += .025
        self.assertTrue(self.budget.allow(25*1024))

    def test_oversized_frames_are_not_partially_transmitted(self):
        for size in (MAX_JPEG_BYTES+1, 0, -1, None, True):
            self.assertFalse(self.budget.allow(size))
        self.assertTrue(self.budget.allow(MAX_JPEG_BYTES))


if __name__ == '__main__': unittest.main()
