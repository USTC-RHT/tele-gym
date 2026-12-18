"""Coherent diagnostics cannot manufacture a command or accept stale work."""
import types
import unittest
from unittest.mock import Mock, patch
from realman_command_gate import PlanJob
from realman_motion_backend import RealmanMotionBackend


class PlanSampleTests(unittest.TestCase):
    def run_one(self, accept):
        planner = types.SimpleNamespace(step=Mock(), model_profile=None)
        b = RealmanMotionBackend(planner, calibration_verified=True, feedback=object())
        job = PlanJob(7, 8, 9, (.01,)*6, (.02,)*6, (.03,)*6, .02, 10., 10.06)
        result = types.SimpleNamespace(joints=(.021,)*6, scale=.75, elapsed_s=.004)
        planner.step.return_value = result
        b.gate.plan_job = Mock(return_value=job)
        b.gate.accept_plan = Mock(return_value=accept)
        # One iteration only; the backend is never started and opens no socket.
        b._stop.wait = lambda timeout: b._stop.set()
        with patch('realman_motion_backend.emit') as emit:
            b._plan_loop()
        return b, job, result, emit

    def test_sample_uses_original_job_and_marks_acceptance_only(self):
        b, job, result, emit = self.run_one(True)
        sample = b._last_plan_sample
        self.assertEqual(sample['measured'], job.measured)
        self.assertEqual(sample['previous'], job.previous)
        self.assertEqual(sample['twist'], job.twist)
        self.assertEqual(sample['dt'], job.dt)
        self.assertEqual(sample['target'], result.joints)
        self.assertEqual(sample['job'], job.number)
        self.assertTrue(sample['accepted_not_sent'])
        self.assertEqual(b.gate.command_count, 0)
        self.assertIsNone(b._socket)
        emit.assert_called_once()

    def test_rejected_plan_is_not_reported_as_an_accepted_sample(self):
        b, job, result, emit = self.run_one(False)
        self.assertIsNone(b._last_plan_sample)
        self.assertEqual(b.gate.command_count, 0)
        emit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
