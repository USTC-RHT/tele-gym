import json
import math
import struct
import unittest

from m20_dog_preview import DogPreview, compact_status
from m20_status import Frames, HEADER, MAGIC, heartbeat


class DogTests(unittest.TestCase):
    def setUp(self):
        self.dog = DogPreview("192.168.1.93", hold_r1=True)
        self.peer = ("192.168.1.93", 34567)
        self.now, self.seq = 10., 0

    def send(self, buttons=(), axes=(0., 0., 0., 0.), **changes):
        self.now += .05
        self.seq += 1
        packet = dict(type="g20_probe_v1", session="test", seq=self.seq,
                      sent_elapsed_ms=round(self.now*1000), sample_age_ms=0,
                      valid=True, pressed=list(buttons), channels=[1500]*16,
                      axes=dict(zip(("lx", "ly", "rx", "ry"), axes)))
        packet.update(changes)
        self.dog.receive(json.dumps(packet).encode(), self.peer, self.now)
        return self.dog

    def select(self):
        self.send()
        self.send(("L1",))
        self.send()
        self.assertEqual(self.dog.state, "READY")

    def active(self):
        self.select()
        self.send(("R1",), (0., 1., 0., 0.))
        self.now += .05
        self.dog.tick(self.now)
        self.assertGreater(self.dog.intent[0], 0)

    def test_neutral_first_and_explicit_selection(self):
        self.send(("R1",), (0., 1., 0., 0.))
        self.assertIsNone(self.dog.identity)
        self.send()
        self.send(("R1",))
        self.assertEqual(self.dog.state, "DISARMED")
        self.select()

    def test_axis_units_norm_and_ramp(self):
        self.select()
        for _ in range(20):
            self.send(("R1",), (1., 1., -1., 0.))
        x, y, yaw = self.dog.intent
        self.assertGreater(x, 0)
        self.assertGreater(y, 0)
        self.assertLess(yaw, 0)
        self.assertLessEqual(math.hypot(x, y), .05000001)
        self.assertLessEqual(abs(yaw), .05)

    def test_release_immediate_zero(self):
        self.active()
        self.send(axes=(0., 1., 0., 0.))
        self.assertEqual(self.dog.intent, (0.,)*3)
        self.assertEqual(self.dog.state, "DISARMED")
        self.send()
        self.assertEqual(self.dog.state, "READY")

    def test_timeout_requires_release_neutral(self):
        self.active()
        self.now += .31
        self.dog.tick(self.now)
        self.assertEqual(self.dog.intent, (0.,)*3)
        self.send(("R1",), (0., 1., 0., 0.))
        self.assertEqual(self.dog.state, "DISARMED")
        self.send()
        self.send(("R1",))
        self.assertEqual(self.dog.state, "ACTIVE")

    def test_stop_latched_until_reselected(self):
        self.active()
        self.send(("STOP", "R1"))
        self.send()
        self.send(("R1",))
        self.assertEqual(self.dog.state, "DISARMED")
        self.assertFalse(self.dog.selected)
        self.select()

    def test_held_stop_cannot_resume(self):
        self.active()
        for _ in range(3):
            self.send(("STOP", "R1"), (0., 1., 0., 0.))
            self.assertEqual(self.dog.intent, (0.,)*3)

    def test_all_unmapped_buttons_disarm(self):
        for button in ("L2", "R2", "HOME", "CAMERA", "PUMP", "unknown"):
            self.select()
            self.send((button, "R1"))
            self.assertFalse(self.dog.selected)
            self.assertEqual(self.dog.intent, (0.,)*3)

    def test_mode_button_while_enabled_disarms(self):
        self.active()
        self.send(("L1", "R1"))
        self.assertFalse(self.dog.selected)
        self.assertEqual(self.dog.intent, (0.,)*3)

    def test_bad_sample_disarms(self):
        for changes in (dict(valid=False), dict(sample_age_ms=201),
                        dict(sample_age_ms=True), dict(sample_age_ms=float("nan")),
                        dict(sent_elapsed_ms=-1), dict(sent_elapsed_ms=True)):
            self.active()
            self.send(("R1",), (0., 1., 0., 0.), **changes)
            self.assertEqual(self.dog.state, "DISARMED")
            self.assertEqual(self.dog.intent, (0.,)*3)

    def test_duplicate_and_other_session_do_not_refresh(self):
        for changes in (dict(seq=1), dict(session="new"), dict(sent_elapsed_ms=0)):
            self.select()
            before = self.dog.last_rx
            self.send(**changes)
            self.assertEqual(self.dog.last_rx, before)

    def test_source_ip_and_port_pinned(self):
        self.active()
        before = self.dog.last_rx
        self.peer = ("192.168.1.94", 34567)
        self.send()
        self.assertEqual(self.dog.last_rx, before)
        self.peer = ("192.168.1.93", 34568)
        self.send()
        self.assertEqual(self.dog.last_rx, before)

    def test_invalid_packet_from_pinned_sender_zeroes(self):
        self.active()
        self.dog.receive(b"bad", self.peer, self.now+.01)
        self.assertEqual(self.dog.intent, (0.,)*3)

    def test_stalled_tick_does_not_jump_ramp(self):
        self.active()
        self.now += .29
        previous = self.dog.intent[0]
        self.dog.tick(self.now)
        self.assertLessEqual(self.dog.intent[0]-previous, .005000001)

    def test_ry_unused_but_must_recenter_to_rearm(self):
        self.select()
        self.send(("R1",), (0., 0., 0., 1.))
        self.dog.tick(self.now+.01)
        self.assertEqual(self.dog.intent, (0.,)*3)
        self.send(axes=(0., 0., 0., 1.))
        self.assertEqual(self.dog.state, "DISARMED")

    def test_snapshot_is_explicitly_nonexecuting(self):
        self.active()
        state = self.dog.snapshot(self.now)
        self.assertTrue(state["preview_only"])
        self.assertEqual(state["motion_commands_sent"], 0)


class DirectTests(unittest.TestCase):
    send = DogTests.send

    def setUp(self):
        self.dog = DogPreview("192.168.1.93")
        self.peer = ("192.168.1.93", 34567)
        self.now, self.seq = 10., 0

    def ready(self):
        for _ in range(9):
            self.send()
        self.assertEqual(self.dog.state, "READY")

    def test_move_without_r1_and_center_stops(self):
        self.ready()
        self.send(axes=(0., 1., 0., 0.))
        self.dog.tick(self.now+.02)
        self.assertEqual(self.dog.state, "ACTIVE")
        self.assertGreater(self.dog.intent[0], 0)
        self.send()
        self.assertEqual(self.dog.intent, (0.,)*3)

    def test_start_needs_continuous_neutral(self):
        self.send(axes=(0., 1., 0., 0.))
        self.assertIsNone(self.dog.identity)
        self.send()
        self.assertEqual(self.dog.state, "DISARMED")
        self.send(axes=(0., 1., 0., 0.))
        self.assertEqual(self.dog.intent, (0.,)*3)
        self.ready()

    def test_timeout_held_stick_cannot_resume(self):
        self.ready()
        self.send(axes=(0., 1., 0., 0.))
        self.now += .4
        self.dog.tick(self.now)
        for _ in range(5):
            self.send(axes=(0., 1., 0., 0.))
            self.assertEqual(self.dog.state, "DISARMED")
        self.ready()

    def test_stop_stays_latched_even_after_neutral(self):
        self.ready()
        self.send(("STOP",))
        for _ in range(10):
            self.send()
        self.assertEqual(self.dog.state, "DISARMED")
        self.assertIn("press L1", self.dog.reason)
        self.send(("L1",))
        self.assertEqual(self.dog.state, "READY")

    def test_stale_backlog_is_not_used_to_rearm(self):
        self.ready()
        self.now += 1.
        self.send(sent_elapsed_ms=round((self.now-.4)*1000))
        self.assertEqual(self.dog.state, "DISARMED")
        self.assertGreater(self.dog.diag["relative_lag_ms"], 200)
        self.assertIsNotNone(self.dog.last_anomaly)
        self.send(axes=(0., 1., 0., 0.))
        self.assertEqual(self.dog.state, "DISARMED")
        self.ready()

    def test_stop_keeps_receiving_and_l1_needs_release_after_early_press(self):
        self.ready()
        count = self.dog.count
        self.send(("STOP",))
        self.send(("L1",), axes=(0., 1., 0., 0.))
        self.send(("L1",))
        self.assertEqual(self.dog.count, count+3)
        self.assertEqual(self.dog.state, "DISARMED")
        self.assertIn("release L1", self.dog.reason)
        self.send()
        self.send(("L1",))
        self.assertEqual(self.dog.state, "READY")
        self.assertEqual(self.dog.intent, (0.,)*3)

    def test_stop_and_l1_overlap_cannot_rearm(self):
        self.ready()
        self.send(("STOP", "L1"))
        self.send(("L1",))
        self.assertEqual(self.dog.state, "DISARMED")
        self.send()
        self.send(("L1",))
        self.assertEqual(self.dog.state, "READY")

    def test_restarted_sender_has_visible_rejection_without_takeover(self):
        self.ready()
        before = self.dog.last_rx
        self.send(session="restarted")
        self.assertIn("session changed", self.dog.last_rejection)
        self.assertEqual(self.dog.last_rx, before)
        self.peer = ("192.168.1.93", 45678)
        self.send()
        self.assertIn("port changed", self.dog.last_rejection)
        self.assertEqual(self.dog.last_rx, before)

    def test_lie_down_is_nonexecuting_deduplicated_and_requires_l1(self):
        self.ready()
        request = dict(name="LIE_DOWN", id=1, created_elapsed_ms=round(self.now*1000))
        self.send(preview_request=request)
        self.assertIn("LIE_DOWN request #1: DISPLAY ONLY, NOT EXECUTED", self.dog.request_notice)
        self.assertEqual(self.dog.state, "DISARMED")
        self.send(preview_request=request)
        self.assertEqual(self.dog.state, "DISARMED")
        self.send(("L1",), preview_request=request)
        self.assertEqual(self.dog.state, "READY")
        self.assertEqual(self.dog.snapshot(self.now)["motion_commands_sent"], 0)

    def test_lie_down_stale_or_deflected_rejected(self):
        self.ready()
        request = dict(name="LIE_DOWN", id=1, created_elapsed_ms=round(self.now*1000))
        self.send(axes=(0., 1., 0., 0.), preview_request=request)
        self.assertIn("rejected", self.dog.request_notice)
        self.send(preview_request=dict(request, id=2, created_elapsed_ms=0))
        self.assertIn("rejected", self.dog.request_notice)
        self.assertEqual(self.dog.intent, (0.,)*3)

    def test_stand_request_preview_only_and_deduplicated(self):
        self.ready()
        request = dict(name="STAND", id=1, created_elapsed_ms=round(self.now*1000))
        self.send(preview_request=request)
        self.assertIn("NOT EXECUTED", self.dog.request_notice)
        self.assertEqual(self.dog.intent, (0.,)*3)
        self.send(("L1",), preview_request=request)
        self.assertEqual(self.dog.state, "READY")
        self.assertEqual(self.dog.request_id, 1)

    def test_stand_request_while_deflected_rejected(self):
        self.ready()
        request = dict(name="STAND", id=2, created_elapsed_ms=round(self.now*1000))
        self.send(axes=(0., 1., 0., 0.), preview_request=request)
        self.assertIn("rejected", self.dog.request_notice)
        self.assertEqual(self.dog.state, "DISARMED")

    def test_invalid_stand_request_disarms(self):
        self.ready()
        self.send(preview_request=dict(name="STAND", id=True))
        self.assertEqual(self.dog.state, "DISARMED")

    def test_source_pause_can_be_distinguished_from_backlog(self):
        self.ready()
        self.now += .8
        self.send()
        self.assertGreater(self.dog.diag["source_gap_ms"], 800)
        self.assertLess(self.dog.diag["relative_lag_ms"], 1)
        self.assertEqual(self.dog.state, "DISARMED")


class FrameTests(unittest.TestCase):
    def test_heartbeat_is_only_allowed_request(self):
        wire = heartbeat(65536)
        self.assertEqual(wire[:4], MAGIC)
        self.assertEqual(struct.unpack_from("<H", wire, 6)[0], 0)
        self.assertEqual(wire[9:16], b"\0"*7)
        packet = Frames().feed(wire)[0]
        self.assertEqual((packet["Type"], packet["Command"]), (100, 100))
        self.assertEqual(packet["Items"], {})

    def test_fragmented_and_coalesced_frames(self):
        wire = heartbeat(1) + heartbeat(2)
        parser = Frames()
        output = []
        for byte in wire:
            output.extend(parser.feed(bytes([byte])))
        self.assertEqual(len(output), 2)
        self.assertEqual(len(Frames().feed(wire)), 2)

    def test_bad_frames_rejected(self):
        for wire in (b"x"*16, HEADER.pack(MAGIC, 0, 0, 1),
                     HEADER.pack(MAGIC, 2, 0, 0)+b"{}",
                     HEADER.pack(MAGIC, 2, 0, 1)+b"[]"):
            with self.assertRaises(ValueError):
                Frames().feed(wire)

    def test_missing_feedback_is_not_invented(self):
        status = compact_status(dict(connected=False, error="offline", reports={}))
        self.assertIsNone(status["basic"])
        self.assertIsNone(status["motion"])
        self.assertEqual(status["battery_percent"], [None, None])
        self.assertIn("DISABLED", status["hardware_execution"])


if __name__ == "__main__":
    unittest.main()
