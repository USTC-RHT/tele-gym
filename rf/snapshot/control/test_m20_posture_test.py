import argparse
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import m20_posture_test as posture
from m20_status import HEADER, MAGIC, Frames


def frame(kind, cmd, items, seq=0):
    body = json.dumps({"PatrolDevice": {"Type": kind, "Command": cmd, "Items": items}}).encode()
    return HEADER.pack(MAGIC, len(body), seq, 1)+body


def reports(state=0):
    return {3: {"ErrorList": []},
            4: {"MotionStatus": {"LinearX": 0., "LinearY": 0., "OmegaZ": 0.}},
            5: {"BatteryStatus": {"BatteryLevelLeft": 70, "BatteryLevelRight": 70}},
            6: {"BasicStatus": {"MotionState": state, "HES": 0, "Charge": 0, "Sleep": 0}}}


class PostureTests(unittest.TestCase):
    def ready(self, action="stand"):
        check = posture.PostureCheck(action)
        for i in range(12):
            now = 10+i*.1
            for cmd, items in reports(17 if action == "lie-down" else 0).items():
                check.observe(0, {"Type": 1002, "Command": cmd, "Items": items}, now)
            blocker = check.preflight(now)
        self.assertIsNone(blocker)
        return check, now

    def test_frames_only_allow_two_postures(self):
        for action, value in (("stand", 1), ("lie-down", 4)):
            wire = posture.posture_frame(action, 123)
            packet = Frames().feed(wire)[0]
            self.assertEqual((packet["Type"], packet["Command"], packet["Items"]), (2, 22, {"MotionParam": value}))
            self.assertEqual(HEADER.unpack_from(wire)[2], 123)
        for action in ("stop", "walk", "2", None):
            with self.assertRaises(ValueError):
                posture.posture_frame(action, 1)
        with self.assertRaises(ValueError):
            posture.posture_frame("stand", True)

    def test_fragmented_identified_frames(self):
        wire = frame(2, 22, {"ErrorCode": 0}, 123)+frame(1002, 6, {"BasicStatus": {"MotionState": 17}}, 8)
        parser = posture.IdentifiedFrames()
        result = []
        for byte in wire:
            result.extend(parser.feed(bytes([byte])))
        self.assertEqual([x[0] for x in result], [123, 8])
        with self.assertRaises(ValueError):
            posture.IdentifiedFrames().feed(b"bad!"+wire[4:])

    def test_stale_or_missing_feedback_blocks(self):
        for cmd in (3, 4, 5, 6):
            check, now = self.ready()
            del check.reports[cmd]
            self.assertIsNotNone(check.preflight(now))
        check, now = self.ready()
        self.assertIsNotNone(check.preflight(now+.31))

    def test_motion_state_transition_rules(self):
        for action, allowed in (("stand", (0, 3, 4)), ("lie-down", (17,))):
            for state in (0, 1, 2, 3, 4, 17, True):
                check, now = self.ready(action)
                check.reports[6][1]["BasicStatus"]["MotionState"] = state
                self.assertEqual(check.preflight(now) is None, type(state) is int and state in allowed)

    def test_stationarity_checks_rotation_and_bad_numbers(self):
        for key in ("LinearX", "LinearY", "OmegaZ"):
            for value in (1, -.5, float("nan"), float("inf"), True, None):
                check, now = self.ready("lie-down")
                check.reports[4][1]["MotionStatus"][key] = value
                self.assertIsNotNone(check.preflight(now))
                self.assertIsNone(check.still_since)

    def test_x_static_tolerance_boundary_and_continuous_hold(self):
        for action in ("stand", "lie-down"):
            for value in (-.03, -.0205, .0205, .03):
                check = posture.PostureCheck(action)
                for i in range(12):
                    now = 10+i*.1
                    data = reports(17 if action == "lie-down" else 0)
                    data[4]["MotionStatus"]["LinearX"] = value
                    for cmd, items in data.items():
                        check.observe(0, {"Type": 1002, "Command": cmd, "Items": items}, now)
                    result = check.preflight(now)
                    if i < 10: self.assertIsNotNone(result)
                self.assertIsNone(result)
            for key, value in (("LinearX", .03001), ("LinearX", -.03001),
                               ("LinearY", .02001), ("OmegaZ", .03001)):
                check, now = self.ready(action)
                check.reports[4][1]["MotionStatus"][key] = value
                self.assertIn(key, check.preflight(now))
                self.assertIsNone(check.still_since)

    def test_emergency_charge_sleep_errors_battery_block(self):
        for key in ("HES", "Charge", "Sleep"):
            check, now = self.ready()
            check.reports[6][1]["BasicStatus"][key] = 1
            self.assertIsNotNone(check.preflight(now))
        for value in ([{"code": 1}], None):
            check, now = self.ready()
            check.reports[3][1]["ErrorList"] = value
            self.assertIsNotNone(check.preflight(now))
        for value in (10, float("nan"), True, 101):
            check, now = self.ready()
            check.reports[5][1]["BatteryStatus"]["BatteryLevelRight"] = value
            self.assertIsNotNone(check.preflight(now))

    def test_single_pack_requires_reported_mode_and_one_powered_pack(self):
        for active, empty in (("Right", "Left"), ("Left", "Right")):
            check, now = self.ready()
            basic = check.reports[6][1]["BasicStatus"]
            battery = check.reports[5][1]["BatteryStatus"]
            battery.update({"Voltage"+active: 76, "BatteryLevel"+active: 20,
                            "Voltage"+empty: 0, "BatteryLevel"+empty: 0})
            for mode in (None, 0, 2, True, "1"):
                basic["PowerManagement"] = mode
                self.assertIsNotNone(check.common_blocker(now))
            basic["PowerManagement"] = 1
            self.assertIsNone(check.common_blocker(now))
            self.assertIsNotNone(check.common_blocker(now+2))
            for key, invalid in (("Voltage"+active, 0), ("Voltage"+empty, 72),
                                 ("Voltage"+active, None), ("Voltage"+empty, False),
                                 ("BatteryLevel"+empty, 1), ("BatteryLevel"+empty, None),
                                 ("BatteryLevel"+active, 19), ("BatteryLevel"+active, 101)):
                with self.subTest(active=active, key=key, invalid=invalid):
                    with patch.dict(battery, {key: invalid}):
                        self.assertIsNotNone(check.common_blocker(now))
            check.reports[3][1]["ErrorList"] = [{"errorCode": 0x8102, "component": 1}]
            self.assertIn("33026", check.common_blocker(now))

    def test_one_attempt_only(self):
        check, now = self.ready()
        check.mark_sending(123, now)
        with self.assertRaises(RuntimeError):
            check.mark_sending(124, now)

    def test_ack_alone_not_success(self):
        check, now = self.ready()
        check.mark_sending(123, now)
        check.observe(123, {"Type": 2, "Command": 22, "Items": {"ErrorCode": 0}}, now)
        self.assertNotEqual(check.result(now), "TARGET_OBSERVED")

    def test_state_alone_not_success(self):
        check, now = self.ready()
        check.mark_sending(123, now)
        check.observe(0, {"Type": 1002, "Command": 6, "Items": reports(17)[6]}, now)
        self.assertNotEqual(check.result(now), "TARGET_OBSERVED")
        check.observe(123, {"Type": 2, "Command": 22, "Items": {"ErrorCode": 0}}, now)
        self.assertEqual(check.result(now), "TARGET_OBSERVED")
        self.assertNotEqual(check.result(now+2), "TARGET_OBSERVED")

    def test_wrong_ack_id_or_rejection_fails(self):
        for seq, code in ((124, 0), (123, 57352), (123, False), (123, None)):
            check, now = self.ready()
            check.mark_sending(123, now)
            with self.assertRaises(ValueError):
                check.observe(seq, {"Type": 2, "Command": 22, "Items": {"ErrorCode": code}}, now)


class TransportTests(unittest.TestCase):
    def exercise(self, execute, ack=True):
        clock = [10.]
        sent = []
        class FakeSocket:
            pending = None
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def settimeout(self, timeout): pass
            def setsockopt(self, *args): pass
            def sendall(self, wire):
                seq, packet = posture.IdentifiedFrames().feed(wire)[0]
                sent.append(packet)
                if packet["Type"] == 2:
                    self.pending = seq
            def recv(self, size):
                clock[0] += .1
                wire = b"".join(frame(1002, cmd, items) for cmd, items in reports(17 if self.pending is not None else 0).items())
                if self.pending is not None and ack:
                    wire += frame(2, 22, {"ErrorCode": 0}, self.pending)
                return wire
        args = argparse.Namespace(host="127.0.0.1", port=30001, action="stand", execute=execute)
        with patch.object(posture.socket, "create_connection", return_value=FakeSocket()), patch.object(posture.time, "monotonic", side_effect=lambda: clock[0]), contextlib.redirect_stdout(io.StringIO()):
            if execute and not ack:
                with self.assertRaises(TimeoutError): posture.run(args)
            else:
                self.assertEqual(posture.run(args), 0)
        return sent

    def test_default_check_never_sends_motion(self):
        self.assertTrue(all((p["Type"], p["Command"]) == (100, 100) for p in self.exercise(False)))

    def test_execute_sends_exactly_one_posture_no_walk(self):
        commands = [p for p in self.exercise(True) if p["Type"] != 100]
        self.assertEqual(len(commands), 1)
        self.assertEqual((commands[0]["Command"], commands[0]["Items"]), (22, {"MotionParam": 1}))

    def test_missing_ack_does_not_retry(self):
        commands = [p for p in self.exercise(True, ack=False) if p["Type"] != 100]
        self.assertEqual(len(commands), 1)


if __name__ == "__main__":
    unittest.main()
