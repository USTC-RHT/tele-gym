import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import m20_posture_service as service
from m20_posture_test import IdentifiedFrames, PostureCheck
from m20_stick_trial import CAP, StickTrial, axis_frame, blocker, AXES, TRIAL_ACTIONS
from test_m20_posture_service import fresh, input_packet
from test_m20_posture_test import frame, reports


def sample(y=0., **changes):
    p = dict(valid=True, sample_age_ms=0, axes=[0., y, 0., 0.], pressed=[])
    p.update(changes)
    return p


def armed():
    t = StickTrial()
    t.receive(sample(), 10., 10.)
    t.arm(10.)
    return t


class TrialTests(unittest.TestCase):
    def test_all_axes_both_signs_map_to_exactly_one_wire_field(self):
        for axis, (channel, _) in AXES.items():
            for sign in (-1., 1.):
                t = StickTrial(axis)
                t.receive(sample(), 10., 10.); t.arm(10.)
                p = sample(); p["axes"][channel] = sign
                t.receive(p, 10.05, 10.05)
                output = t.tick(10.05)
                self.assertGreater(output*sign, 0.)
                _, wire = IdentifiedFrames().feed(axis_frame(output, 4, axis))[0]
                expected = dict(X=0., Y=0., Z=0., Roll=0., Pitch=0., Yaw=0.)
                expected[axis] = output
                self.assertEqual(wire["Items"], expected)
                snap = t.snapshot()
                self.assertEqual((snap["x"], snap["y"], snap["yaw"]),
                                 (expected["X"], expected["Y"], expected["Yaw"]))
                t.receive(sample(), 10.1, 10.1)
                self.assertEqual(t.tick(10.1), 0.)
                self.assertEqual(t.phase, "STOPPING")

    def test_each_axis_excludes_all_other_channels(self):
        for axis, (channel, _) in AXES.items():
            for other in range(4):
                if other == channel: continue
                t = StickTrial(axis); t.receive(sample(), 10., 10.); t.arm(10.)
                p = sample(); p["axes"][channel] = .5; p["axes"][other] = .2
                t.receive(p, 10.05, 10.05)
                self.assertEqual(t.tick(10.05), 0.)
                self.assertEqual(t.phase, "STOPPING")

    def test_each_axis_limited_one_second_and_no_resume_after_timeout(self):
        for axis, (channel, _) in AXES.items():
            t = StickTrial(axis); t.receive(sample(), 10., 10.); t.arm(10.)
            values = []
            for i in range(1, 81):
                now = 10.+i*.05; p = sample(); p["axes"][channel] = 1.
                t.receive(p, now, now)
                value = t.tick(now, stationary=True); values.append(value)
                if now-t.started_at >= 1.: self.assertEqual(value, 0.)
            self.assertGreater(max(values), 0.)
            self.assertLessEqual(max(values), .100001 if axis == "X" else .500001)
            self.assertEqual(t.phase, "DONE")
            t = StickTrial(axis); t.receive(sample(), 10., 10.); t.arm(10.)
            t.tick(10.1); t.tick(10.2); t.tick(10.3)
            p = sample(); p["axes"][channel] = 1.
            t.receive(p, 10.35, 10.35)
            self.assertEqual(t.tick(10.35), 0.)
            self.assertEqual(t.phase, "STOPPING")

    def test_unsupported_axes_rejected(self):
        for axis in ("Z", "Roll", "Pitch", "XY", ""):
            with self.assertRaises(ValueError): StickTrial(axis)
            with self.assertRaises(ValueError): axis_frame(.01, 0, axis)

    def test_axis_specific_full_stick_ramp_both_signs(self):
        for axis, (channel, _) in AXES.items():
            for sign in (-1., 1.):
                with self.subTest(axis=axis, sign=sign):
                    t = StickTrial(axis); t.receive(sample(), 10., 10.); t.arm(10.)
                    rate = .10 if axis == "X" else .50
                    cap = .40 if axis == "X" else .50
                    previous = 0.
                    for i in range(1, 21):
                        now = 10.+i*.05
                        p = sample(); p["axes"][channel] = sign
                        t.receive(p, now, now)
                        value = t.tick(now)
                        self.assertAlmostEqual(value, sign*rate*i*.05)
                        self.assertLessEqual(abs(value-previous), rate*.05+1e-9)
                        self.assertLessEqual(abs(value), cap)
                        axis_frame(value, i, axis)
                        previous = value
                    self.assertEqual(t.snapshot()["cap"], cap)
                    self.assertEqual(t.snapshot()["slew_per_second"], rate)
                    t.receive(p, 11.06, 11.06)
                    self.assertEqual(t.tick(11.06), 0.)
                    self.assertEqual(t.phase, "STOPPING")

    def test_side_turn_frame_caps_are_independent_of_x(self):
        for axis in ("Y", "Yaw"):
            for value in (-.50, .50):
                _, wire = IdentifiedFrames().feed(axis_frame(value, 1, axis))[0]
                self.assertEqual(wire["Items"][axis], value)
                self.assertEqual(wire["Items"]["X"], 0.)
            for value in (-.50001, .50001, float("nan"), True):
                with self.assertRaises(ValueError): axis_frame(value, 1, axis)
        with self.assertRaises(ValueError): axis_frame(.50, 1, "X")

    def test_side_turn_ramp_still_honors_partial_stick_and_feedback_stop(self):
        for axis, channel in (("Y", 0), ("Yaw", 2)):
            t = StickTrial(axis); t.receive(sample(), 10., 10.); t.arm(10.)
            p = sample(); p["axes"][channel] = .56
            for i in range(1, 11):
                now = 10.+i*.05; t.receive(p, now, now)
                self.assertLessEqual(abs(t.tick(now)), .125001)
            self.assertAlmostEqual(t.output, .125)
            self.assertEqual(t.tick(10.55, health="feedback limit"), 0.)
            p["axes"][channel] = 1.; t.receive(p, 10.60, 10.60)
            self.assertEqual(t.tick(10.60), 0.)
            self.assertEqual(t.phase, "STOPPING")

    def test_frame_only_bounded_x(self):
        _, p = IdentifiedFrames().feed(axis_frame(.40, 7))[0]
        self.assertEqual((p["Type"], p["Command"]), (2, 21))
        self.assertEqual(p["Items"], dict(X=.40, Y=0., Z=0., Roll=0., Pitch=0., Yaw=0.))
        for x in (.401, -.401, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError): axis_frame(x, 0)

    def test_default_no_output_even_with_stick(self):
        t = StickTrial()
        t.receive(sample(1.), 10., 10.)
        self.assertEqual(t.tick(10.), 0.)
        self.assertEqual(t.phase, "IDLE")

    def test_cannot_arm_deflected_or_stale(self):
        for p, now in ((sample(1.), 10.), (sample(), 11.)):
            t = StickTrial(); t.receive(p, 10., 10.)
            with self.assertRaises(ValueError): t.arm(now)

    def test_one_second_bound_and_no_automatic_repeat(self):
        for sign in (-1, 1):
            t = armed(); outputs = []
            for i in range(1, 81):
                now = 10.+i*.05
                t.receive(sample(sign), now, now)
                outputs.append((now, t.tick(now, stationary=True)))
            self.assertTrue(any(x != 0 for _, x in outputs))
            self.assertTrue(all(abs(x) <= CAP for _, x in outputs))
            self.assertLessEqual(max(abs(x) for _, x in outputs), .100001)
            self.assertGreater(max(abs(x) for _, x in outputs), .03)
            self.assertTrue(all(x == 0 for at, x in outputs if at-t.started_at >= 1.))
            self.assertEqual(t.phase, "DONE")
            t.receive(sample(1.), 15., 15.)
            self.assertEqual(t.tick(15., stationary=True), 0.)

    def test_release_reverse_other_axes_and_buttons_cancel(self):
        for p in (sample(), sample(-1.), sample(1., axes=[.2, 1., 0., 0.]),
                  sample(1., axes=[0., 1., .2, 0.]), sample(1., pressed=["STOP"]),
                  sample(1., pressed=["R1"])):
            t = armed(); t.receive(sample(1.), 10.05, 10.05)
            self.assertGreater(t.tick(10.05), 0)
            t.receive(p, 10.1, 10.1)
            self.assertEqual(t.tick(10.1), 0.)
            self.assertEqual(t.phase, "STOPPING")

    def test_invalid_input_cancels_and_fresh_input_does_not_rearm(self):
        for p in (sample(valid=False), sample(sample_age_ms=151), sample(sample_age_ms=True),
                  sample(axes=[float("nan")]*4), sample(axes=[2., 0., 0., 0.])):
            t = armed(); t.receive(p, 10.05, 10.05)
            self.assertEqual(t.tick(10.05), 0.)
            t.receive(sample(1.), 10.1, 10.1)
            self.assertEqual(t.tick(10.1), 0.)
            self.assertEqual(t.phase, "STOPPING")

    def test_ticket_delay_and_timeout_cancel(self):
        t = armed(); t.receive(sample(1.), 10.05, 9.)
        self.assertEqual(t.phase, "STOPPING")
        t = armed()
        for at in (10.1, 10.2, 10.3): t.tick(at)
        self.assertEqual(t.phase, "STOPPING")

    def test_worker_pause_or_feedback_failure_zeros(self):
        for at, health in ((10.2, None), (10.05, "missing feedback")):
            t = armed(); t.receive(sample(1.), at, at)
            self.assertEqual(t.tick(at, health=health), 0.)
            self.assertEqual(t.phase, "STOPPING")

    def test_idle_window_ends_and_stop_unconfirmed_faults(self):
        t = armed()
        for i in range(1, 501):
            now = 10+i*.05
            t.receive(sample(), now, now)
            self.assertEqual(t.tick(now), 0.)
        self.assertEqual(t.phase, "FAULT")
        self.assertEqual(t.output, 0.)

    def test_preflight_requires_mode_gait_stable_pose_and_health(self):
        c = service.Controller(); fresh(c, 10., 17, .55)
        basic = c.check.reports[6][1]["BasicStatus"]
        basic.update(ControlUsageMode=0, Gait=4097)
        self.assertIsNone(blocker(c.check, 10., stationary=True))
        for key, value in (("ControlUsageMode", 2), ("Gait", 4099), ("MotionState", 4)):
            previous = basic[key]; basic[key] = value
            self.assertIsNotNone(blocker(c.check, 10.))
            basic[key] = previous
        self.assertIsNotNone(blocker(c.check, 11.))
        c.check.reports[4][1]["MotionStatus"]["LinearX"] = .21
        self.assertIsNotNone(blocker(c.check, 10.))

    def test_stop_fault_preserves_cause_and_specific_last_blocker(self):
        t = armed(); t.cancel(10., "operator stop")
        for i in range(1, 84):
            now = 10.+i*.05
            self.assertEqual(t.tick(now, stationary=False,
                                    stationary_reason="OmegaZ abs=0.040000 > limit=0.030000"), 0.)
        self.assertEqual(t.phase, "FAULT")
        snap = t.snapshot()
        self.assertEqual(snap["stop_cause"], "operator stop")
        self.assertIn("OmegaZ", snap["last_stop_blocker"])
        self.assertIn("OmegaZ", snap["reason"])
        self.assertGreater(snap["stop_wait_s"], 4.)
        self.assertEqual(snap["stop_still_s"], 0.)
        t.receive(sample(), 15., 15.)
        self.assertEqual(t.tick(15., stationary=True), 0.)
        self.assertEqual(t.phase, "FAULT")

    def test_stop_diagnostics_do_not_relax_continuous_still_requirement(self):
        t = armed(); t.cancel(10., "timeout")
        for i in range(1, 15): t.tick(10.+i*.05, stationary=True)
        t.tick(10.75, stationary_reason="stale report")
        self.assertEqual(t.stop_still_s, 0.)
        for i in range(16, 35): t.tick(10.+i*.05, stationary=True)
        self.assertEqual(t.phase, "STOPPING")
        t.tick(11.85, stationary=True)
        self.assertEqual(t.phase, "DONE")
        self.assertEqual(t.last_stop_blocker, "stale report")

    def test_stationary_blocker_reports_value_and_limit(self):
        c = service.Controller(); fresh(c, 10., 17, .55)
        c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        c.check.reports[4][1]["MotionStatus"]["OmegaZ"] = -.04
        self.assertEqual(blocker(c.check, 10., stationary=True),
                         "OmegaZ abs=0.040000 > limit=0.030000")
        self.assertIsNone(blocker(c.check, 10.))

    def test_x_stationary_tolerance_matches_posture_without_changing_motion_limits(self):
        c = service.Controller(); fresh(c, 10., 17, .55)
        c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        motion = c.check.reports[4][1]["MotionStatus"]
        for value in (-.03, -.0205, .0205, .03):
            motion["LinearX"] = value
            self.assertIsNone(blocker(c.check, 10., stationary=True))
        for value in (-.03001, .03001):
            motion["LinearX"] = value
            self.assertIn("LinearX", blocker(c.check, 10., stationary=True))
            self.assertIsNone(blocker(c.check, 10.))
        for key, limit in (("LinearX", .20), ("LinearY", .08), ("OmegaZ", .15)):
            motion.update(LinearX=0., LinearY=0., OmegaZ=0.)
            motion[key] = limit
            self.assertIsNone(blocker(c.check, 10.))
            motion[key] = limit+.00001
            self.assertIn(key, blocker(c.check, 10.))


class IntegrationTests(unittest.TestCase):
    def control(self, enabled=True):
        c = service.Controller(True, enabled)
        c.trial_worker_ready = True
        c.connected = True; c.attach(); fresh(c, 10., 17, .55)
        c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        return c

    def test_explicit_arm_only_and_no_posture_overlap(self):
        c = self.control(False)
        c.accept(input_packet(c, 10., dict(id=1, action="stick-test")), 10.)
        self.assertEqual(c.phase, "REJECTED")
        c = self.control()
        c.accept(input_packet(c, 10., dict(id=1, action="stick-test")), 10.)
        self.assertEqual(c.phase, "CHECKING")
        c.phase = "TRIAL"; c.trial.arm(10.)
        c.accept(input_packet(c, 10., dict(id=2, action="lie-down")), 10.)
        self.assertEqual(c.phase, "TRIAL")
        self.assertEqual(c.request_action, "stick-test")
        self.assertFalse(c.status(10.)["can_lie"])

    def test_detach_cancels_trial_without_rearm(self):
        c = self.control()
        c.accept(input_packet(c, 10., dict(id=1, action="stick-test")), 10.)
        c.phase = "TRIAL"; c.trial.arm(10.)
        with patch.object(service.time, "monotonic", return_value=10.1): c.detach(c.session)
        self.assertEqual(c.trial.phase, "STOPPING")
        c.attach()
        c.accept(input_packet(c, 10.2), 10.2)
        self.assertEqual(c.trial.phase, "STOPPING")

    def test_worker_unavailable_cannot_arm(self):
        c = self.control(); c.trial_worker_ready = False
        self.assertFalse(c.status(10.)["can_trial"])
        c.accept(input_packet(c, 10., dict(id=1, action="stick-test")), 10.)
        self.assertEqual(c.phase, "REJECTED")

    def run_udp_worker(self, do_arm=True, rejected=False, action="stick-test"):
        c = self.control()
        clock, sent = [10.], []
        if do_arm:
            c.accept(input_packet(c, 10., dict(id=1, action=action)), 10.)
            c.phase = "TRIAL"; c.trial.arm(10.)
        class Stop:
            def is_set(self): return clock[0] >= 13.
            def wait(self, duration):
                clock[0] += max(.001, duration)
                fresh(c, clock[0], 17, .55)
                c.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
                p = input_packet(c, clock[0]); p["axes"][c.trial.channel if c.trial else 1] = 1.
                c.accept(p, clock[0])
        class Wire:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def setblocking(self, value): pass
            def connect(self, peer): pass
            def send(self, data):
                sent.append((clock[0], IdentifiedFrames().feed(data)[0][1]))
                return len(data)
            def recv(self, size):
                if rejected and any(p["Items"]["X"] for _, p in sent):
                    return frame(2, 21, {"ErrorCode": 57350})
                raise BlockingIOError()
        with patch.object(service.socket, "socket", return_value=Wire()), patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.stick_worker(c, "unused", Stop())
        return c, sent

    def test_udp_worker_only_sends_bounded_x_then_zero(self):
        c, sent = self.run_udp_worker()
        moving = [(at, p) for at, p in sent if p["Items"]["X"] != 0]
        self.assertTrue(moving)
        self.assertLess(moving[-1][0]-moving[0][0], 1.)
        self.assertTrue(all(p["Command"] == 21 and abs(p["Items"]["X"]) <= .100001 for _, p in sent))
        self.assertEqual(sent[-1][1]["Items"]["X"], 0.)
        self.assertEqual(c.phase, "STABLE")
        self.assertEqual(c.trial.phase, "DONE")

    def test_udp_worker_idle_sends_nothing(self):
        c, sent = self.run_udp_worker(False)
        self.assertEqual(sent, [])

    def test_side_and_turn_worker_wire_mapping_and_zero_stop(self):
        for action in ("stick-side", "stick-turn"):
            c, sent = self.run_udp_worker(action=action)
            axis = TRIAL_ACTIONS[action]
            moving = [(at, p) for at, p in sent if p["Items"][axis] != 0]
            self.assertTrue(moving)
            self.assertLess(moving[-1][0]-moving[0][0], 1.)
            for _, p in sent:
                self.assertEqual((p["Type"], p["Command"]), (2, 21))
                self.assertTrue(all(value == 0 for key, value in p["Items"].items() if key != axis))
                self.assertLessEqual(abs(p["Items"][axis]), .50)
            self.assertGreater(max(abs(p["Items"][axis]) for _, p in sent), .45)
            self.assertTrue(all(value == 0 for value in sent[-1][1]["Items"].values()))
            self.assertEqual(c.trial.phase, "DONE")

    def test_cannot_switch_trial_axis_while_active(self):
        c = self.control()
        c.accept(input_packet(c, 10., dict(id=1, action="stick-side")), 10.)
        c.phase = "TRIAL"; c.trial.arm(10.)
        c.accept(input_packet(c, 10., dict(id=2, action="stick-turn")), 10.)
        self.assertEqual(c.trial.axis, "Y")
        self.assertEqual(c.request_action, "stick-side")
        self.assertEqual(c.last_id, 2)

    def test_udp_rejection_latches_unknown_and_zeros(self):
        c, sent = self.run_udp_worker(rejected=True)
        self.assertEqual(c.phase, "UNKNOWN")
        self.assertEqual(sent[-1][1]["Items"]["X"], 0.)
        self.assertIn("57350", c.reason)

    def test_aos_preflight_for_trial_never_sends_lie_down(self):
        c = self.control()
        c.accept(input_packet(c, 10., dict(id=1, action="stick-test")), 10.)
        clock, stop, sent = [10.], threading.Event(), []
        class Wire:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def settimeout(self, *a): pass
            def setsockopt(self, *a): pass
            def sendall(self, data): sent.extend(IdentifiedFrames().feed(data))
            def recv(self, size):
                clock[0] += .05
                if c.phase == "TRIAL" or clock[0] > 13: stop.set()
                c.accept(input_packet(c, clock[0]), clock[0])
                data = reports(17)
                data[6]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
                data[4]["MotionStatus"].update(Height=.55, Roll=0., Pitch=0.)
                return b"".join(frame(1002, cmd, items) for cmd, items in data.items())
        with tempfile.TemporaryFile(mode="w+") as audit, patch.object(service.socket, "create_connection", return_value=Wire()), patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.aos_worker(c, "unused", stop, audit)
        self.assertEqual(c.trial.phase, "ARMED")
        self.assertTrue(all(p["Type"] == 100 for _, p in sent))


if __name__ == "__main__": unittest.main()
