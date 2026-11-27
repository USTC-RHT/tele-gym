import math
import random
import io
import tempfile
import unittest
from unittest.mock import patch

import m20_posture_service as service
from m20_continuous_teleop import ContinuousTeleop, FeedbackEnvelope, ZERO, PROFILE, velocity_frame
from m20_stick_trial import blocker as trial_blocker
from m20_posture_test import IdentifiedFrames
from test_m20_posture_service import fresh, input_packet
from test_m20_stick_trial import sample
from test_m20_posture_test import frame, reports


def ready(recover_input_jitter=False):
    t = ContinuousTeleop(recover_input_jitter=recover_input_jitter)
    t.receive(sample(), 10., 10.)
    t.arm(10.)
    return t


def update(t, now, axes, **changes):
    t.receive(sample(axes=list(axes), **changes), now, now)
    return t.tick(now)


class ContinuousTests(unittest.TestCase):
    def test_envelope_rejects_invalid_limits_and_missing_source(self):
        for value in (0., -1., float("nan"), float("inf"), True, "2"):
            for key in ("x", "y", "yaw"):
                with self.assertRaises(ValueError): FeedbackEnvelope(**{key: value})
        for source in (None, "", " ", "x"*301):
            with self.assertRaises(ValueError): FeedbackEnvelope(source=source)

    def test_default_envelope_is_warning_not_manufacturer_limit(self):
        e = FeedbackEnvelope()
        self.assertEqual((e.x, e.y, e.yaw), (.20, .08, .15))
        self.assertIn("非厂家", e.snapshot()["source"])
        self.assertEqual(e.policy, "warn")
        with self.assertRaises(ValueError): FeedbackEnvelope(policy="ignore-all")

    def test_input_failure_diagnostics_latched_without_packet_secrets(self):
        t = ready()
        t.receive(sample(1.), 10.05, 10.0)
        t.tick(10.05)
        t.receive(sample(1., sample_age_ms=151, token="SECRET"), 10.10, 10.)
        self.assertEqual(t.phase, "STOPPING")
        diag = t.snapshot()["stop_input_diagnostics"]
        self.assertEqual(diag["sample_age_ms"], 151)
        self.assertAlmostEqual(diag["ticket_age_ms"], 100)
        self.assertAlmostEqual(diag["receive_gap_ms"], 50)
        self.assertNotIn("SECRET", str(t.snapshot()))
        t.receive(sample(), 10.15, 10.15)
        self.assertEqual(t.snapshot()["stop_input_diagnostics"], diag)

    def test_no_packet_timeout_records_age_without_relaxing_watchdog(self):
        t = ready()
        t.tick(10.1); t.tick(10.2); t.tick(10.25)
        self.assertEqual(t.phase, "STOPPING")
        diag = t.snapshot()["stop_input_diagnostics"]
        self.assertAlmostEqual(diag["last_receive_age_ms"], 250)
        self.assertLess(diag["valid_remaining_ms"], 0)

    def test_pause_recovery_uses_first_zero_despite_tick_receive_send_race(self):
        t = ready(True)
        update(t, 10.05, [0., 1., 0., 0.])
        t.pause_input(10.06)
        self.assertEqual(t.tick(10.10), ZERO)
        # A neutral packet before the first successful zero cannot recover.
        t.receive(sample(), 10.101, 10.101)
        t.record_zero_sent(10.102)
        self.assertEqual(t.tick(10.15), ZERO)
        self.assertTrue(t.input_paused)
        # The same scheduling repeats: input arrives between tick and send.
        t.receive(sample(), 10.151, 10.151)
        t.record_zero_sent(10.152)
        self.assertEqual(t.pause_zero_sent_at, 10.102)
        self.assertEqual(t.last_zero_sent_at, 10.152)
        self.assertEqual(t.tick(10.20), ZERO)
        self.assertFalse(t.input_paused)
        self.assertEqual(t.phase, "ACTIVE")
        self.assertGreater(update(t, 10.25, [0., 1., 0., 0.])[0], 0.)

    def test_pause_barrier_cannot_resume_held_stick_and_resets_for_next_pause(self):
        t = ready(True)
        update(t, 10.05, [0., 1., 0., 0.])
        t.pause_input(10.06)
        t.record_zero_sent(10.07)
        for i in range(2, 52):
            now = 10.+i*.05
            self.assertEqual(update(t, now, [0., 1., 0., 0.]), ZERO)
            t.record_zero_sent(now+.001)
        self.assertEqual(t.phase, "ACTIVE")
        self.assertTrue(t.input_paused)
        self.assertEqual(update(t, 12.60, [0.]*4), ZERO)
        self.assertFalse(t.input_paused)
        t.pause_input(12.61)
        self.assertIsNone(t.pause_zero_sent_at)
        # A zero from the previous pause and a fresh neutral sample are insufficient.
        self.assertEqual(update(t, 12.65, [0.]*4), ZERO)
        self.assertTrue(t.input_paused)
        t.record_zero_sent(12.66)
        self.assertEqual(t.tick(12.70), ZERO)
        self.assertTrue(t.input_paused)
        self.assertEqual(update(t, 12.75, [0.]*4), ZERO)
        self.assertFalse(t.input_paused)

    def test_pause_zero_heartbeats_do_not_extend_missing_input_recovery(self):
        t = ready(True)
        update(t, 10.05, [0., 1., 0., 0.])
        t.pause_input(10.06)
        for i in range(2, 44):
            now = 10.+i*.05
            self.assertEqual(t.tick(now), ZERO)
            t.record_zero_sent(now+.001)
        self.assertEqual(t.phase, "STOPPING")
        self.assertIn("输入持续中断", t.stop_cause)
        self.assertEqual(update(t, 12.20, [0.]*4), ZERO)
        self.assertEqual(update(t, 12.25, [0., 1., 0., 0.]), ZERO)
        self.assertEqual(t.phase, "STOPPING")

    def test_input_diagnostics_only_expose_valid_axes_and_known_buttons(self):
        t = ready()
        t.receive(sample(axes=[.1, -.2, .3, -.4], pressed=["R1", "SECRET", "R1"],
                         token="SECRET"), 10.05, 10.05)
        diag = t.snapshot()["input_diagnostics"]
        self.assertEqual(diag["axes"], [.1, -.2, .3, -.4])
        self.assertEqual(diag["pressed"], ["R1"])
        self.assertNotIn("SECRET", str(t.snapshot()))
        for axes in ([float("nan")]*4, [2.]*4, [True]*4, "SECRET"):
            t.receive(sample(axes=axes, pressed="SECRET"), 10.10, 10.10)
            self.assertIsNone(t.input_diagnostics["axes"])
            self.assertIsNone(t.input_diagnostics["pressed"])

    def test_idle_and_neutral_arm_never_move(self):
        t = ContinuousTeleop()
        self.assertEqual(update(t, 10., [1., 1., 1., 0.]), ZERO)
        with self.assertRaises(ValueError): t.arm(10.)
        t = ready()
        for i in range(1, 601):
            self.assertEqual(update(t, 10.+i*.05, [0.]*4), ZERO)
        self.assertEqual(t.phase, "ACTIVE")  # No 20s idle expiry.

    def test_all_axes_both_signs_ramp_to_100_and_continue_beyond_one_second(self):
        for channel, component in ((1, 0), (0, 1), (2, 2)):
            for sign in (-1., 1.):
                t = ready(); axes = [0.]*4; axes[channel] = sign
                previous = ZERO
                for i in range(1, 81):
                    result = update(t, 10.+i*.05, axes)
                    self.assertLessEqual(abs(result[component]-previous[component]), .02500001)
                    self.assertTrue(all(v == 0. for k, v in enumerate(result) if k != component))
                    previous = result
                self.assertAlmostEqual(result[component], sign)
                self.assertEqual(t.phase, "ACTIVE")
                self.assertIsNone(t.snapshot()["pulse_seconds"])
                self.assertEqual(t.snapshot()["profile"], PROFILE)

    def test_combined_output_and_diagonal_bound(self):
        t = ready()
        for i in range(1, 81):
            result = update(t, 10.+i*.05, [1., 1., -1., 0.])
            self.assertLessEqual(math.hypot(*result[:2]), 1.+1e-9)
            _, packet = IdentifiedFrames().feed(velocity_frame(result, i))[0]
            self.assertEqual(packet["Command"], 21)
            self.assertEqual([packet["Items"][k] for k in ("Z", "Roll", "Pitch")], [0., 0., 0.])
        self.assertAlmostEqual(result[0], math.sqrt(.5))
        self.assertAlmostEqual(result[1], math.sqrt(.5))
        self.assertEqual(result[2], -1.)

    def test_neutral_is_immediate_zero_and_allows_next_move_without_click(self):
        t = ready()
        for i in range(1, 10): update(t, 10.+i*.05, [1., 1., 1., 0.])
        self.assertEqual(update(t, 10.5, [0.]*4), ZERO)
        self.assertEqual(t.phase, "ACTIVE")
        self.assertGreater(update(t, 10.55, [0., 1., 0., 0.])[0], 0.)

    def test_reverse_crosses_zero_then_ramps(self):
        t = ready()
        self.assertGreater(update(t, 10.05, [0., 1., 0., 0.])[0], 0.)
        self.assertEqual(update(t, 10.10, [0., -1., 0., 0.]), ZERO)
        self.assertAlmostEqual(update(t, 10.15, [0., -1., 0., 0.])[0], -.025)

    def test_random_targets_always_wire_valid(self):
        rng = random.Random(123)
        t = ready()
        for i in range(1, 2001):
            axes = [rng.uniform(-1, 1) for _ in range(3)]+[0.]
            result = update(t, 10.+i*.05, axes)
            velocity_frame(result, i)
            self.assertLessEqual(math.hypot(*result[:2]), 1.+1e-9)

    def test_stop_invalid_input_does_not_autoresume_or_self_confirm(self):
        for changes in ({"pressed": ["STOP"]}, {"valid": False},
                        {"sample_age_ms": 151}):
            t = ready(); update(t, 10.05, [1., 1., 1., 0.])
            t.receive(sample(**changes), 10.10, 10.10)
            self.assertEqual(t.tick(10.10), ZERO)
            for i in range(3, 30):
                now = 10.+i*.05
                t.receive(sample(1.), now, now)
                self.assertEqual(t.tick(now, stationary=True), ZERO)
            self.assertEqual(t.phase, "STOPPING")

    def test_unused_right_vertical_is_ignored_not_height_or_stop(self):
        t = ready()
        for i in range(1, 100):
            result = update(t, 10.+i*.05, [0., 0., .5, 1.])
            self.assertEqual(result[:2], (0., 0.))
            self.assertGreater(result[2], 0.)
            self.assertEqual(t.phase, "ACTIVE")

    def test_expired_tickets_loop_pause_and_health_stop(self):
        for cause in ("ticket", "pause", "health", "timeout"):
            t = ready(); update(t, 10.05, [1., 1., 1., 0.])
            if cause == "ticket": t.receive(sample(1.), 10.1, 9.)
            if cause == "pause": result = t.tick(10.3)
            elif cause == "health": result = t.tick(10.1, health="AOS stale")
            elif cause == "timeout":
                t.tick(10.15); t.tick(10.25); result = t.tick(10.35)
            else: result = t.tick(10.1)
            self.assertEqual(result, ZERO)
            self.assertEqual(t.phase, "STOPPING")
            self.assertEqual(update(t, 10.4, [1., 1., 1., 0.]), ZERO)

    def test_velocity_bias_waits_for_human_without_timeout_or_motion(self):
        t = ready(); t.cancel(10., "test stop")
        for i in range(1, 85):
            self.assertEqual(t.tick(10.+i*.05, stationary_reason="LinearX too high"), ZERO)
        self.assertEqual(t.phase, "STOPPING")
        self.assertIn("LinearX", t.last_stop_blocker)
        self.assertEqual(t.snapshot()["stop_cause"], "test stop")
        t.confirm_stopped(15.)
        self.assertEqual(t.phase, "DONE")
        self.assertEqual(update(t, 15.05, [1., 1., 1., 0.]), ZERO)

    def test_wire_rejects_bad_commands(self):
        for value in ((1.01, 0., 0.), (-1.01, 0., 0.), (1., 1., 0.),
                      (0., 0., float("nan")), (0., 0., True), (0., 0.), None):
            with self.assertRaises(ValueError): velocity_frame(value, 1)


class ControllerTests(unittest.TestCase):
    def control(self, enabled=True):
        c = service.Controller(True, False, enabled)
        c.trial_worker_ready = c.connected = True
        c.attach(); fresh(c, 10., 17, .55)
        c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        return c

    def stopped_with_bias(self):
        c = self.control()
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.trial.arm(10.); c.phase = "TRIAL"
        c.trial.cancel(10., "operator stop")
        c.trial.last_zero_sent_at = 10.
        c.check.reports[4][1]["MotionStatus"]["LinearX"] = .044
        c.accept(input_packet(c, 10.), 10.)
        return c

    def test_human_confirmation_returns_only_to_ready_and_is_single_use(self):
        c = self.stopped_with_bias()
        self.assertTrue(c.status(10.)["can_confirm_stopped"])
        p = input_packet(c, 10., dict(id=2, action="confirm-stopped"))
        c.accept(p, 10.)
        self.assertEqual((c.phase, c.trial.phase, c.trial.vector), ("STABLE", "DONE", ZERO))
        self.assertTrue(c.status(10.)["can_teleop"])
        self.assertIsNone(c.check.sent_at)
        self.assertTrue(c.manual_still_valid(10.))
        c.accept(input_packet(c, 10., dict(id=3, action="teleop-start")), 10.)
        self.assertEqual(c.phase, "CHECKING")
        self.assertTrue(c.job["human_confirmed"])
        self.assertFalse(c.manual_still_valid(10.))
        self.assertEqual(c.trial.vector, ZERO)
        c.accept(p, 10.)  # Replay cannot clear the preflight or arm anything.
        self.assertEqual(c.request_action, "teleop-start")

    def test_confirmation_cannot_bypass_health_stale_neutral_or_zero_send(self):
        for failure in ("hes", "errors", "stale", "offline", "worker", "nan", "tilt", "zero", "old_zero", "unknown", "pressed", "stick", "old_ticket"):
            c = self.stopped_with_bias()
            p = input_packet(c, 10., dict(id=2, action="confirm-stopped"))
            if failure == "hes": c.check.reports[6][1]["BasicStatus"]["HES"] = 1
            if failure == "errors": c.check.reports[3][1]["ErrorList"] = [123]
            if failure == "stale": c.check.reports[4] = (9., c.check.reports[4][1])
            if failure == "offline": c.connected = False
            if failure == "worker": c.trial_worker_ready = False
            if failure == "nan": c.check.reports[4][1]["MotionStatus"]["LinearX"] = float("nan")
            if failure == "tilt": c.check.reports[4][1]["MotionStatus"]["Roll"] = .2
            if failure == "zero": c.trial.last_zero_sent_at = None
            if failure == "old_zero": c.trial.last_zero_sent_at = 9.99
            if failure == "unknown": c.phase = "UNKNOWN"
            if failure == "pressed": p["pressed"] = ["STOP"]
            if failure == "stick": p["axes"][1] = .5
            if failure == "old_ticket": p["ticket"] = "not-issued"
            c.accept(p, 10.)
            self.assertEqual(c.trial.phase, "STOPPING", failure)
            self.assertFalse(c.manual_still_valid(10.), failure)
            self.assertFalse(c.status(10.)["can_confirm_stopped"], failure)

    def test_rejected_confirmation_does_not_replace_running_job(self):
        for action in ("teleop-start", "stand", "lie-down"):
            c = self.control()
            c.phase = "CHECKING"; c.request_action = action
            c.job = {"session": c.session, "started": 10.}
            c.accept(input_packet(c, 10., dict(id=2, action="confirm-stopped")), 10.)
            self.assertEqual((c.phase, c.request_action), ("CHECKING", action))

    def test_confirmation_expires_on_deflection_disconnect_gap_and_time(self):
        for failure in ("deflection", "disconnect", "gap", "time"):
            c = self.stopped_with_bias()
            c.accept(input_packet(c, 10., dict(id=2, action="confirm-stopped")), 10.)
            if failure == "deflection":
                p = input_packet(c, 10.1); p["axes"][1] = .5
                c.accept(p, 10.1); c.accept(input_packet(c, 10.2), 10.2)
            if failure == "disconnect":
                c.detach(c.session); c.attach(); c.accept(input_packet(c, 10.2), 10.2)
            if failure == "gap": c.accept(input_packet(c, 10.4), 10.4)
            if failure == "time":
                for i in range(1, 81): c.accept(input_packet(c, 10.+i*.2), 10.+i*.2)
            self.assertFalse(c.manual_still_valid(26. if failure == "time" else 10.4), failure)

    def test_failed_human_preflight_allows_fresh_confirmation_not_restart(self):
        c = self.stopped_with_bias()
        c.accept(input_packet(c, 10., dict(id=2, action="confirm-stopped")), 10.)
        old = c.trial
        c.accept(input_packet(c, 10., dict(id=3, action="teleop-start")), 10.)
        c.finish("REJECTED", "test input interruption")
        self.assertIs(c.trial, old)
        self.assertTrue(c.status(10.)["can_confirm_stopped"])
        self.assertFalse(c.manual_still_valid(10.))

    def test_human_confirmation_bias_survives_preflight_and_send_checks(self):
        for action in ("teleop-start", "lie-down"):
            c = self.stopped_with_bias(); clock, sent = [10.], []
            c.accept(input_packet(c, 10., dict(id=2, action="confirm-stopped")), 10.)
            c.accept(input_packet(c, 10., dict(id=3, action=action)), 10.)
            class Stop:
                def is_set(self): return c.phase in ("TRIAL", "EXECUTING", "REJECTED") or clock[0] > 12.
                def wait(self, duration): clock[0] += duration
            class Wire:
                def __enter__(self): return self
                def __exit__(self, *args): pass
                def settimeout(self, v): pass
                def setsockopt(self, *args): pass
                def sendall(self, data): sent.extend(p for _, p in IdentifiedFrames().feed(data))
                def recv(self, size):
                    clock[0] += .1
                    c.accept(input_packet(c, clock[0]), clock[0])
                    data = reports(17)
                    data[6]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
                    data[4]["MotionStatus"].update(Height=.55, Roll=0., Pitch=0., LinearX=.044)
                    return b"".join(frame(1002, cmd, items) for cmd, items in data.items())
            with tempfile.TemporaryFile(mode="w+") as audit, patch.object(service.socket, "create_connection", return_value=Wire()), patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
                service.aos_worker(c, "unused", Stop(), audit)
            postures = [p for p in sent if p["Command"] == 22]
            self.assertEqual(len(postures), 1 if action == "lie-down" else 0, (c.phase, c.reason))
            self.assertEqual(c.phase, "EXECUTING" if action == "lie-down" else "TRIAL")

    def test_custom_envelope_does_not_relax_trial_or_stationary_guards(self):
        # Synthetic test values, NOT manufacturer defaults or deployable advice.
        e = FeedbackEnvelope(.4, .3, .4, "unit-test fixture only", policy="stop")
        c = self.control()
        motion = c.check.reports[4][1]["MotionStatus"]
        motion.update(LinearX=.3, LinearY=.2, OmegaZ=.3)
        self.assertIsNone(e.blocker(c.check, 10.))
        self.assertIsNotNone(trial_blocker(c.check, 10.))
        self.assertIsNotNone(e.blocker(c.check, 10., stationary=True))
        for field in ("LinearX", "LinearY", "OmegaZ", "Roll", "Pitch", "Height"):
            original = motion[field]
            motion[field] = float("nan")
            self.assertIsNotNone(e.blocker(c.check, 10.))
            motion[field] = original
        self.assertIsNotNone(e.blocker(c.check, 12.))  # Stale feedback still stops.
        for key in ("MotionState", "ControlUsageMode", "Gait"):
            basic = c.check.reports[6][1]["BasicStatus"]
            original = basic[key]; basic[key] = -1
            self.assertIsNotNone(e.blocker(c.check, 10.))
            basic[key] = original

    def test_service_exposes_and_binds_exact_config_to_session(self):
        c = self.control()
        e = FeedbackEnvelope(.4, .3, .4, "unit-test fixture only")
        c.continuous_feedback_envelope = e
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        self.assertIs(c.trial.feedback_envelope, e)
        self.assertEqual(c.status(10.)["continuous_feedback_envelope"], e.snapshot())
        self.assertEqual(c.trial.snapshot()["feedback_envelope"], e.snapshot())

    def test_warning_policy_only_removes_moving_speed_magnitude_trip(self):
        c = self.control(); e = FeedbackEnvelope()
        motion = c.check.reports[4][1]["MotionStatus"]
        motion.update(LinearX=.4, LinearY=-.3, OmegaZ=.5)
        self.assertIsNone(e.blocker(c.check, 10.))
        self.assertEqual(len(e.warnings(c.check)), 3)
        self.assertIsNotNone(trial_blocker(c.check, 10.))
        self.assertIsNotNone(e.blocker(c.check, 10., stationary=True))
        # Stationary preflight/stop confirmation and unknown-data rejection remain.
        for field in ("LinearX", "LinearY", "OmegaZ", "Roll", "Pitch", "Height"):
            original = motion[field]
            for bad in (None, float("nan"), float("inf"), True):
                motion[field] = bad
                self.assertIsNotNone(e.blocker(c.check, 10.))
            del motion[field]
            self.assertIsNotNone(e.blocker(c.check, 10.))
            motion[field] = original
        for field, bad in (("Roll", .16), ("Pitch", -.16), ("Height", .7)):
            original = motion[field]; motion[field] = bad
            self.assertIsNotNone(e.blocker(c.check, 10.))
            motion[field] = original
        self.assertIsNotNone(e.blocker(c.check, 12.))
        # Neither speed warnings nor reconnect can open a moving preflight.
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        self.assertEqual(c.phase, "REJECTED")

    def test_explicit_speed_trip_still_enforced(self):
        c = self.control()
        c.check.reports[4][1]["MotionStatus"]["OmegaZ"] = .3
        e = FeedbackEnvelope(policy="stop")
        self.assertIn("OmegaZ", e.blocker(c.check, 10.))

    def test_separate_opt_in_and_explicit_neutral_start(self):
        c = self.control(False)
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        self.assertEqual(c.phase, "REJECTED")
        c = self.control()
        p = input_packet(c, 10., dict(id=1, action="teleop-start")); p["axes"][1] = .5
        c.accept(p, 10.); self.assertEqual(c.phase, "REJECTED")
        c.accept(input_packet(c, 10., dict(id=2, action="teleop-start")), 10.)
        self.assertEqual(c.phase, "CHECKING")
        self.assertIsInstance(c.trial, ContinuousTeleop)
        self.assertEqual(c.trial.phase, "IDLE")
        self.assertTrue(c.status(10.)["can_stop_teleop"])

    def test_stop_during_preflight_sends_nothing_and_does_not_arm(self):
        c = self.control(); c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.accept(input_packet(c, 10., dict(id=2, action="teleop-stop")), 10.)
        self.assertEqual(c.phase, "REJECTED")
        self.assertEqual(c.trial.phase, "IDLE")

    def test_stop_can_interrupt_deflected_stick_but_not_clear_unknown(self):
        c = self.control(); c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.trial.arm(10.); c.phase = "TRIAL"
        p = input_packet(c, 10., dict(id=2, action="teleop-stop")); p["axes"][1] = 1.
        c.accept(p, 10.)
        self.assertEqual(c.trial.phase, "STOPPING")
        self.assertEqual(c.trial.vector, ZERO)
        c.phase = "UNKNOWN"
        c.accept(input_packet(c, 10., dict(id=3, action="teleop-stop")), 10.)
        self.assertEqual(c.phase, "UNKNOWN")

    def test_posture_and_trial_cannot_overlap_continuous_or_replay_start(self):
        c = self.control(); c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.trial.arm(10.); c.phase = "TRIAL"
        for i, action in enumerate(("lie-down", "stick-side", "teleop-start"), 2):
            c.accept(input_packet(c, 10., dict(id=i, action=action)), 10.)
            self.assertEqual(c.request_action, "teleop-start")
            self.assertIsInstance(c.trial, ContinuousTeleop)
        status = c.status(10.)
        self.assertFalse(status["can_lie"])
        self.assertFalse(status["can_trial"])
        self.assertFalse(status["can_teleop"])
        self.assertEqual(status["walking_profile"], PROFILE)

    def test_reconnection_does_not_restore_motion(self):
        c = self.control(); c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.trial.arm(10.); c.phase = "TRIAL"
        with patch.object(service.time, "monotonic", return_value=10.05): c.detach(c.session)
        c.attach(); c.accept(input_packet(c, 10.10), 10.10)
        self.assertEqual(c.trial.phase, "STOPPING")
        self.assertEqual(c.trial.tick(10.10), ZERO)

    def test_aos_preflight_arms_continuous_without_sending_posture(self):
        c = self.control(); clock, sent = [10.], []
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        class Stop:
            def is_set(self): return clock[0] >= 13. or c.phase == "TRIAL"
            def wait(self, seconds): clock[0] += seconds
        class Wire:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def settimeout(self, *a): pass
            def setsockopt(self, *a): pass
            def sendall(self, data): sent.extend(p for _, p in IdentifiedFrames().feed(data))
            def recv(self, size):
                clock[0] += .1
                c.accept(input_packet(c, clock[0]), clock[0])
                data = reports(17)
                data[6]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
                data[4]["MotionStatus"].update(Height=.55, Roll=0., Pitch=0.)
                return b"".join(frame(1002, cmd, items) for cmd, items in data.items())
        with patch.object(service.socket, "create_connection", return_value=Wire()), \
                patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.aos_worker(c, "unused", Stop(), io.StringIO())
        self.assertEqual(c.phase, "TRIAL")
        self.assertEqual(c.trial.phase, "ARMED")
        self.assertIsInstance(c.trial, ContinuousTeleop)
        self.assertTrue(sent)
        self.assertTrue(all(p["Type"] == 100 and p["Command"] == 100 for p in sent))

    def run_worker(self, fail=None, envelope=None, feedback_yaw=0.):
        c = self.control(); clock, sent = [10.], []
        if envelope is not None:
            c.continuous_feedback_envelope = envelope
        c.accept(input_packet(c, 10., dict(id=1, action="teleop-start")), 10.)
        c.trial.arm(10.); c.phase = "TRIAL"
        class Stop:
            def is_set(self): return clock[0] >= 15.
            def wait(self, duration):
                clock[0] += max(.001, duration)
                fresh(c, clock[0], 17, .55)
                c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
                if clock[0] < 13.:
                    c.check.reports[4][1]["MotionStatus"]["OmegaZ"] = feedback_yaw
                p = input_packet(c, clock[0]); p["axes"] = [.7, 1., -.8, 0.]
                if fail == "input" and clock[0] > 12.: return
                if clock[0] > 13.: p["pressed"] = ["STOP"]
                c.accept(p, clock[0])
        class Wire:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def setblocking(self, value): pass
            def connect(self, peer): pass
            def send(self, data):
                if fail == "send" and clock[0] > 12.: raise OSError("test send failure")
                sent.append((clock[0], IdentifiedFrames().feed(data)[0][1]))
                return len(data)
            def recv(self, size):
                if fail == "reject" and clock[0] > 12.: return frame(2, 21, {"ErrorCode": 57350})
                raise BlockingIOError()
        with patch.object(service.socket, "socket", return_value=Wire()), patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.stick_worker(c, "unused", Stop())
        return c, sent

    def test_worker_continuous_three_axes_then_stop_no_posture(self):
        c, sent = self.run_worker()
        moving = [(at, p) for at, p in sent if any(p["Items"][k] for k in ("X", "Y", "Yaw"))]
        self.assertGreater(moving[-1][0]-moving[0][0], 2.)
        self.assertTrue(any(all(p["Items"][k] != 0 for k in ("X", "Y", "Yaw")) for _, p in moving))
        self.assertTrue(all(p["Command"] == 21 for _, p in sent))
        self.assertTrue(all(v == 0. for v in sent[-1][1]["Items"].values()))
        self.assertEqual(c.phase, "TRIAL")
        self.assertEqual(c.trial.phase, "STOPPING")

    def test_worker_selects_continuous_envelope_not_trial_speed_guard(self):
        custom = FeedbackEnvelope(.4, .3, .4, "unit-test fixture only", policy="stop")
        c, sent = self.run_worker(envelope=custom, feedback_yaw=.3)
        moving = [at for at, p in sent if any(p["Items"][k] for k in ("X", "Y", "Yaw"))]
        self.assertGreater(moving[-1]-moving[0], 2.)
        self.assertEqual(c.phase, "TRIAL")
        c, sent = self.run_worker(feedback_yaw=.3)
        moving = [at for at, p in sent if any(p["Items"][k] for k in ("X", "Y", "Yaw"))]
        self.assertGreater(moving[-1]-moving[0], 2.)
        self.assertEqual(c.phase, "TRIAL")
        self.assertNotIn("OmegaZ", c.trial.stop_cause)
        c, sent = self.run_worker(envelope=FeedbackEnvelope(policy="stop"), feedback_yaw=.3)
        self.assertIn("OmegaZ", c.trial.stop_cause)
        self.assertTrue(all(not any(p["Items"].values()) for _, p in sent))

    def test_worker_input_or_transport_failure_stops(self):
        for failure in ("input", "reject", "send"):
            c, sent = self.run_worker(failure)
            self.assertEqual(c.trial.vector, ZERO)
            if failure == "input": self.assertEqual(c.phase, "TRIAL")
            else: self.assertEqual(c.phase, "UNKNOWN")
            if failure != "send":
                self.assertTrue(all(v == 0. for v in sent[-1][1]["Items"].values()))


if __name__ == "__main__":
    unittest.main()
