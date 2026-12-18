import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import m20_posture_service as service
from m20_posture_test import IdentifiedFrames, PostureCheck
from m20_wake import WakeCheck, wake_frame
from test_m20_posture_service import fresh, input_packet
from test_m20_posture_test import frame, reports


class WakeTests(unittest.TestCase):
    def exercise(self, *, disconnect=False, wrong_ack=False, no_ack=False,
                 stay_asleep=False, cancel=False, enabled=True, ack_items=None,
                 initial_state=4, awake_state=4):
        c = service.Controller(enabled); c.connected = True; c.attach()
        fresh(c, 10., state=initial_state)
        c.check.reports[6][1]["BasicStatus"]["Sleep"] = 1
        c.accept(input_packet(c, 10., {"id": 1, "action": "wake"}), 10.)
        clock, sent, stop = [10.], [], threading.Event()
        class Wire:
            pending = None
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def settimeout(self, *args): pass
            def setsockopt(self, *args): pass
            def sendall(self, data):
                seq, packet = IdentifiedFrames().feed(data)[0]
                if packet["Type"] != 100:
                    sent.append(packet); self.pending = seq
            def recv(self, size):
                clock[0] += .05
                if c.phase in ("STABLE", "UNKNOWN", "REJECTED") or clock[0] > 35: stop.set()
                c.input_at, c.input_neutral = clock[0], not cancel
                if self.pending is not None and disconnect:
                    stop.set(); raise OSError("disconnected after wake")
                data = reports(initial_state if self.pending is None or stay_asleep else awake_state)
                data[4]["MotionStatus"].update(Height=.082, Roll=0., Pitch=0.)
                data[6]["BasicStatus"]["Sleep"] = int(self.pending is None or stay_asleep)
                output = b"".join(frame(1002, cmd, items) for cmd, items in data.items())
                if self.pending is not None and not no_ack:
                    output += frame(1101, 6, {"ErrorCode": 0} if ack_items is None else ack_items,
                                    self.pending+int(wrong_ack))
                return output
        with tempfile.TemporaryFile(mode="w+") as audit, \
             patch.object(service.socket, "create_connection", return_value=Wire()), \
             patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.aos_worker(c, "unused", stop, audit)
        return c, sent, clock[0]

    def test_wake_one_send_and_requires_ack_plus_awake_feedback(self):
        c, sent, now = self.exercise()
        self.assertEqual(c.phase, "STABLE")
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["Type"], sent[0]["Command"], sent[0]["Items"]),
                         (1101, 6, {"Sleep": False}))
        self.assertFalse(c.trial)
        self.assertIsNone(c.job)
        # The fake worker has deliberately exited (and marked disconnected).
        # Model a fresh live connection before the next explicit App request.
        c.connected = True
        fresh(c, now)
        c.accept(input_packet(c, now, {"id": 1, "action": "wake"}), now)
        self.assertIsNone(c.job)  # Replayed request cannot re-wake or queue stand.
        c.accept(input_packet(c, now, {"id": 2, "action": "stand"}), now)
        self.assertEqual(type(c.check), PostureCheck)
        self.assertEqual(c.phase, "CHECKING")

    def test_default_disabled_or_input_cancel_never_sends(self):
        for args in ({"enabled": False}, {"cancel": True}):
            c, sent, _ = self.exercise(**args)
            self.assertEqual(c.phase, "REJECTED")
            self.assertEqual(sent, [])

    def test_explicit_cold_boot_wake_accepts_resting_feedback_without_stand(self):
        for awake_state in (0, 4):
            c, sent, _ = self.exercise(initial_state=0, awake_state=awake_state)
            self.assertEqual(c.phase, "STABLE")
            self.assertEqual(len(sent), 1)
            self.assertEqual((sent[0]["Type"], sent[0]["Command"], sent[0]["Items"]),
                             (1101, 6, {"Sleep": False}))
            self.assertIsNone(c.job)
        for args in ({"no_ack": True}, {"stay_asleep": True}):
            c, sent, _ = self.exercise(initial_state=0, awake_state=0, **args)
            self.assertEqual(c.phase, "UNKNOWN")
            self.assertEqual(len(sent), 1)

    def test_cold_boot_wake_still_requires_valid_pose_freshness_and_health(self):
        for bad in ("height", "missing_height", "roll", "stale", "HES", "Charge", "Sleep"):
            c = service.Controller(True); c.connected = True; c.attach()
            fresh(c, 10., state=0)
            basic = c.check.reports[6][1]["BasicStatus"]
            basic["Sleep"] = 1
            motion = c.check.reports[4][1]["MotionStatus"]
            if bad == "height": motion["Height"] = .5
            elif bad == "missing_height": motion.pop("Height")
            elif bad == "roll": motion["Roll"] = .3
            elif bad == "stale": c.check.reports[4] = (9., c.check.reports[4][1])
            else: basic[bad] = None if bad == "Sleep" else 1
            c.accept(input_packet(c, 10.), 10.)
            self.assertFalse(c.status(10.)["can_wake"], bad)
            check = WakeCheck(); check.reports = c.check.reports
            self.assertIsNotNone(check.preflight(10.), bad)

    def test_configuration_response_still_requires_awake_feedback(self):
        for items in ({"Auto": True, "Time": 30}, {"Sleep": 0}):
            c, sent, _ = self.exercise(ack_items=items)
            self.assertEqual(c.phase, "STABLE")
            self.assertEqual(len(sent), 1)
            c, sent, _ = self.exercise(ack_items=items, stay_asleep=True)
            self.assertEqual(c.phase, "UNKNOWN")
        for items in ({}, {"ErrorCode": 1, "Sleep": 0}, {"ErrorCode": False}):
            c, sent, _ = self.exercise(ack_items=items)
            self.assertEqual(c.phase, "UNKNOWN")
            self.assertEqual(len(sent), 1)

    def test_uncertain_wake_never_retries_or_stands(self):
        for args in ({"disconnect": True}, {"wrong_ack": True}, {"no_ack": True}, {"stay_asleep": True}):
            c, sent, _ = self.exercise(**args)
            self.assertEqual(c.phase, "UNKNOWN", args)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["Items"], {"Sleep": False})

    def test_only_healthy_sleeping_lying_state_can_wake(self):
        for key, value in (("MotionState", 17), ("Sleep", 0), ("HES", 1), ("Charge", 1)):
            c = service.Controller(True); c.connected = True; c.attach(); fresh(c, 10.)
            c.check.reports[6][1]["BasicStatus"].update(Sleep=1)
            c.check.reports[6][1]["BasicStatus"][key] = value
            c.accept(input_packet(c, 10.), 10.)
            self.assertFalse(c.status(10.)["can_wake"])
            check = WakeCheck(); check.reports = c.check.reports
            self.assertIsNotNone(check.preflight(10.))
        for seq in (-1, 65536, True):
            with self.assertRaises(ValueError): wake_frame(seq)


if __name__ == "__main__": unittest.main()
