import math
import unittest
from dataclasses import replace

from teleop_offline import Feedback, Input, Output, Route, Supervisor, ZERO6


class TeleopTests(unittest.TestCase):
    def setUp(self):
        self.core = Supervisor("operator")
        self.seq = 0
        self.now = 0.

    def fb(self, **changes):
        return replace(Feedback(self.now, healthy=True, stopped=True, dog_stationary=True,
                                arm_stowed=True, payload_clear=True, cartesian_ready=True),
                       **changes)

    def send(self, feedback=None, **changes):
        self.now += 0.02
        self.seq += 1
        fb = self.fb() if feedback is None else replace(feedback, at=self.now)
        return self.core.receive(Input("operator", self.seq, **changes), fb, self.now)

    def ready(self, mode="ARM_TRANSLATE"):
        return self.send(action=mode)

    def assert_stopped(self, out):
        self.assertEqual(out.arm_twist_base, ZERO6)
        self.assertEqual(out.dog_velocity, (0., 0., 0.))
        self.assertEqual(out.gripper_velocity, 0.)
        self.assertIsNone(out.joint_target)
        self.assertTrue(out.hold_arm)
        self.assertTrue(out.stop_dog)
        self.assertTrue(out.simulation_only)

    def test_start_disarmed_and_held_enable_cannot_start(self):
        self.assert_stopped(self.send(enable=True, axes=(0, 1, 0, 0)))
        self.assertEqual(self.core.state, "DISARMED")

    def test_translation_signs_and_vector_norm(self):
        self.ready()
        out = self.send(enable=True, axes=(1, 1, 0, 1))
        self.assertEqual(out.arm_twist_base[:3], (0., 0., 0.))
        self.assertTrue(all(x > 0 for x in out.arm_twist_base[3:]))
        self.assertAlmostEqual(math.sqrt(sum(x*x for x in out.arm_twist_base)), 0.005)
        self.assertEqual(out.dog_velocity, (0., 0., 0.))
        self.assertFalse(out.hold_arm)

    def test_mutating_input_after_acceptance_does_not_change_commands(self):
        self.ready()
        axes = [0., 1., 0., 0.]
        out = self.send(enable=True, axes=axes)
        axes[1] = float("nan")
        tick = self.core.tick(self.fb(), self.now)
        self.assertEqual(out.arm_twist_base, tick.arm_twist_base)

    def test_deadzone_and_release_stop_gripper_and_arm(self):
        self.ready()
        out = self.send(enable=True, axes=(0.1, 0.1, 0.1, 0.1))
        self.assertEqual(out.arm_twist_base, ZERO6)
        self.assertEqual(self.send(enable=True, gripper=1).gripper_velocity, 0.1)
        self.assert_stopped(self.send())

    def test_rotation_is_not_translation(self):
        self.ready("ARM_ROTATE")
        out = self.send(enable=True, axes=(1, 1, 0, 1))
        self.assertEqual(out.arm_twist_base[3:], (0., 0., 0.))
        self.assertAlmostEqual(math.sqrt(sum(x*x for x in out.arm_twist_base)), math.radians(2))

    def test_normal_speed_only_selected_while_released(self):
        self.ready()
        out = self.send(enable=True, normal_speed=True, axes=(0, 1, 0, 0))
        self.assertAlmostEqual(out.arm_twist_base[3], 0.02)
        self.assert_stopped(self.send(enable=True, normal_speed=False, axes=(0, 1, 0, 0)))

    def test_mode_switch_requires_release_neutral_and_measured_stop(self):
        self.ready()
        self.send(enable=True, axes=(0, 1, 0, 0))
        out = self.send(enable=True, action="ARM_ROTATE")
        self.assert_stopped(out)
        self.assertEqual(out.mode, "ARM_TRANSLATE")
        self.send()  # release action before another rising edge
        out = self.send(action="ARM_ROTATE", feedback=self.fb(stopped=False))
        self.assert_stopped(out)
        self.assertEqual(out.mode, "ARM_TRANSLATE")
        self.send()
        self.assertEqual(self.send(action="ARM_ROTATE").mode, "ARM_ROTATE")

    def test_dog_arm_mutual_exclusion_and_transport_interlock(self):
        out = self.send(action="DOG", feedback=self.fb(arm_stowed=False))
        self.assert_stopped(out)
        self.send()
        self.ready("DOG")
        out = self.send(enable=True, axes=(0, 1, 0.5, 0))
        self.assertGreater(out.dog_velocity[0], 0)
        self.assertEqual(out.arm_twist_base, ZERO6)
        self.assertTrue(out.hold_arm)
        out = self.send(enable=True, feedback=self.fb(arm_stowed=False))
        self.assertEqual(out.state, "FAULT")
        self.assert_stopped(out)

    def test_moving_dog_blocks_arm(self):
        self.ready()
        out = self.send(enable=True, feedback=self.fb(dog_stationary=False))
        self.assertEqual(out.state, "FAULT")
        self.assert_stopped(out)

    def test_cartesian_gate_blocks_singular_or_unvalidated_pose(self):
        self.ready()
        out = self.send(enable=True, axes=(0, 1, 0, 0),
                        feedback=self.fb(cartesian_ready=False))
        self.assertEqual(out.state, "FAULT")
        self.assert_stopped(out)

    def test_timeout_no_automatic_resume(self):
        self.ready()
        self.send(enable=True, axes=(0, 1, 0, 0))
        self.now += 0.31
        self.assert_stopped(self.core.tick(self.fb(), self.now))
        self.assert_stopped(self.send(enable=True, axes=(0, 1, 0, 0)))
        self.send()
        self.assertGreater(self.send(enable=True, axes=(0, 1, 0, 0)).arm_twist_base[3], 0)

    def test_duplicate_and_wrong_session_do_not_refresh_watchdog(self):
        self.ready()
        self.send(enable=True, axes=(0, 1, 0, 0))
        old_seq = self.seq
        self.now += 0.20
        self.core.receive(Input("stranger", 999), self.fb(), self.now)
        self.now += 0.11
        out = self.core.receive(Input("operator", old_seq), self.fb(), self.now)
        self.assert_stopped(out)
        self.assertEqual(out.state, "DISARMED")

    def test_invalid_values_fail_closed(self):
        bad = (dict(axes=(float("nan"), 0, 0, 0)), dict(axes=(2, 0, 0, 0)),
               dict(enable=1), dict(sample_age=0.5), dict(seq=True),
               dict(gripper=2), dict(sample_age=-1), dict(action="PASSIVE"))
        for changes in bad:
            core = Supervisor("operator")
            out = core.receive(replace(Input("operator", 1), **changes), self.fb(), self.now)
            self.assertEqual(out.state, "FAULT")
            self.assert_stopped(out)

    def test_fault_cannot_clear_without_explicit_reset(self):
        self.ready()
        self.send(feedback=self.fb(healthy=False))
        self.assertEqual(self.send(valid=False).state, "FAULT")
        self.assertEqual(self.send().state, "FAULT")
        self.assertEqual(self.send(action="RESET", enable=True).state, "FAULT")
        self.send()
        out = self.send(action="RESET")
        self.assertEqual(out.state, "DISARMED")
        self.assertIsNone(out.mode)
        self.assert_stopped(self.send(enable=True))

    def test_stale_feedback_and_backward_clock_latch_fault(self):
        self.ready()
        self.now += 0.02
        out = self.core.tick(self.fb(at=self.now-0.11), self.now)
        self.assertEqual(out.state, "FAULT")
        other = Supervisor("operator")
        other.tick(self.fb(), self.now)
        self.assertEqual(other.tick(self.fb(at=0), 0).state, "FAULT")

    def route_ready(self):
        a = (0., 0.10, -0.10, 0., 0., 0.)
        b = (0., 0.09, -0.09, 0., 0., 0.)
        c = (0., 0.08, -0.08, 0., 0., 0.)
        self.core.route = Route("SIMULATED ONLY", (a, b, c), True)
        self.ready()
        return a, b, c

    def test_no_route_no_auto_home(self):
        self.ready()
        out = self.send(action="HOME", enable=True)
        self.assert_stopped(out)
        self.assertIn("no approved", out.reason)

    def test_home_rejects_unknown_start_payload_and_unapproved_route(self):
        a, _, _ = self.route_ready()
        out = self.send(action="HOME", enable=True, feedback=self.fb(q=ZERO6))
        self.assert_stopped(out)
        self.assertIn("route entrance", out.reason)
        self.send()
        out = self.send(action="HOME", enable=True, feedback=self.fb(q=a, payload_clear=False))
        self.assert_stopped(out)
        self.send()
        self.core.route = replace(self.core.route, approved_in_simulation=False)
        self.assert_stopped(self.send(action="HOME", enable=True, feedback=self.fb(q=a)))

    def test_home_completion_is_feedback_gated_and_never_relaxes(self):
        a, _, c = self.route_ready()
        out = self.send(action="HOME", enable=True, feedback=self.fb(q=a))
        self.assertEqual(out.state, "HOMING")
        q = a
        last_target = a
        for _ in range(1000):
            if out.joint_target is not None:
                q = out.joint_target  # Ideal kinematic fixture, NOT a Z1 simulator.
            out = self.send(enable=True, feedback=self.fb(q=q))
            if out.joint_target is not None:
                self.assertLessEqual(max(abs(x-y) for x, y in zip(out.joint_target, last_target)),
                                     self.core.route.speed*0.02+1e-9)
                last_target = out.joint_target
            if out.state == "DISARMED":
                break
        self.assertIn("return complete", out.reason)
        self.assertLessEqual(max(abs(x-y) for x, y in zip(q, c)), self.core.HOME_END_TOL)
        self.assert_stopped(out)
        self.assert_stopped(self.send(enable=True))

    def test_home_release_cancels_without_auto_resume(self):
        a, _, _ = self.route_ready()
        self.send(action="HOME", enable=True, feedback=self.fb(q=a))
        self.assert_stopped(self.send(feedback=self.fb(q=a)))
        self.assert_stopped(self.send(enable=True, feedback=self.fb(q=a)))

    def test_home_cancel_and_timeout(self):
        for use_timeout in (True, False):
            self.setUp()
            a, _, _ = self.route_ready()
            self.send(action="HOME", enable=True, feedback=self.fb(q=a))
            if use_timeout:
                self.now += 0.31
                out = self.core.tick(self.fb(q=a), self.now)
            else:
                out = self.send(action="CANCEL", enable=True, feedback=self.fb(q=a))
            self.assert_stopped(out)
            self.assert_stopped(self.send(enable=True, feedback=self.fb(q=a)))

    def test_home_does_not_complete_without_arrival(self):
        a, _, _ = self.route_ready()
        self.send(action="HOME", enable=True, feedback=self.fb(q=a))
        for _ in range(500):
            out = self.send(enable=True, feedback=self.fb(q=a))
            if out.state == "FAULT":
                break
        self.assertEqual(out.state, "FAULT")
        self.assertIn("arrival timeout", out.reason)
        self.assert_stopped(out)

    def test_home_fault_on_payload_change_or_tracking_loss(self):
        for changes in (dict(payload_clear=False), dict(q=ZERO6)):
            self.setUp()
            a, _, _ = self.route_ready()
            self.send(action="HOME", enable=True, feedback=self.fb(q=a))
            out = self.send(enable=True, feedback=replace(self.fb(q=a), **changes))
            self.assertEqual(out.state, "FAULT")
            self.assert_stopped(out)

    def test_held_home_button_does_not_restart_after_cancel(self):
        a, _, _ = self.route_ready()
        self.send(action="HOME", enable=True, feedback=self.fb(q=a))
        self.assert_stopped(self.send(action="HOME", enable=False, feedback=self.fb(q=a)))
        self.assert_stopped(self.send(action="HOME", enable=True, feedback=self.fb(q=a)))

    def test_output_has_no_passive_or_hardware_controls(self):
        self.assertTrue(Output("DISARMED", None, "test").simulation_only)
        self.assertNotIn("passive", Output.__dataclass_fields__)


if __name__ == "__main__":
    unittest.main()
