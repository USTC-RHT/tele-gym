import io
import json
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import m20_posture_service as service
from m20_posture_test import IdentifiedFrames
from test_m20_posture_test import frame, reports


def fresh(control, now, state=4, height=.082):
    data = reports(state)
    data[4]["MotionStatus"].update(Height=height, Roll=0., Pitch=0.)
    for cmd, items in data.items():
        control.check.observe(0, {"Type": 1002, "Command": cmd, "Items": items}, now)


def input_packet(control, now, request=None):
    status = control.status(now)
    return dict(type="m20_posture_input_v1", session=status["session"], ticket=status["ticket"],
                valid=True, sample_age_ms=0, axes=[0.]*4, pressed=[], request=request)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.c = service.Controller(True)
        self.c.connected = True
        self.c.attach()
        fresh(self.c, 10.)

    def test_default_check_only(self):
        c = service.Controller(); c.attach(); c.connected = True; fresh(c, 10.)
        c.accept(input_packet(c, 10., {"id": 1, "action": "stand"}), 10.)
        self.assertEqual(c.phase, "REJECTED")
        self.assertIsNone(c.job)

    def test_duplicate_consumed_and_busy_request_not_queued(self):
        p = input_packet(self.c, 10., {"id": 1, "action": "stand"})
        self.c.accept(p, 10.)
        self.assertEqual(self.c.phase, "CHECKING")
        self.c.accept(dict(p, request={"id": 2, "action": "lie-down"}), 10.)
        self.assertEqual(self.c.request_action, "stand")
        self.c.finish("STABLE", "done")
        self.c.accept(dict(p, request={"id": 2, "action": "lie-down"}), 10.)
        self.assertEqual(self.c.phase, "STABLE")
        self.assertIsNone(self.c.job)

    def test_old_ticket_rejected_and_never_retried(self):
        p = input_packet(self.c, 10., {"id": 1, "action": "stand"})
        self.c.accept(p, 11.)
        self.assertEqual(self.c.phase, "REJECTED")
        self.c.accept(input_packet(self.c, 11., p["request"]), 11.)
        self.assertEqual(self.c.phase, "REJECTED")

    def test_disconnect_cancels_only_unsent(self):
        self.c.accept(input_packet(self.c, 10., {"id": 1, "action": "stand"}), 10.)
        self.c.detach(self.c.session)
        self.assertEqual(self.c.phase, "REJECTED")
        self.c.attach(); self.c.phase = "EXECUTING"
        self.c.detach(self.c.session)
        self.assertEqual(self.c.phase, "EXECUTING")

    def test_unknown_latches_across_reconnect(self):
        self.c.finish("UNKNOWN", "uncertain")
        self.c.attach()
        self.c.accept(input_packet(self.c, 10., {"id": 1, "action": "stand"}), 10.)
        self.assertEqual(self.c.phase, "UNKNOWN")
        self.assertFalse(self.c.status(10.)["can_stand"])

    def test_previous_session_result_cannot_ack_new_client_request(self):
        self.c.accept(input_packet(self.c, 10., {"id": 1, "action": "stand"}), 10.)
        self.c.finish("STABLE", "done")
        self.assertEqual(self.c.status(10.)["request_id"], 1)
        self.c.attach()
        self.assertEqual(self.c.status(10.)["request_id"], 0)

    def test_invalid_stale_deflected_or_stop_input(self):
        for change in (dict(sample_age_ms=201), dict(sample_age_ms=True), dict(valid=False),
                       dict(pressed=["STOP"]), dict(axes=[0, 0, 0, 1]), dict(axes=[float("nan")]*4)):
            c = service.Controller(True); c.attach(); c.connected = True; fresh(c, 10.)
            p = input_packet(c, 10., {"id": 1, "action": "stand"}); p.update(change)
            c.accept(p, 10.)
            self.assertEqual(c.phase, "REJECTED")

    def test_wrong_session_and_non_posture_rejected(self):
        p = input_packet(self.c, 10.)
        with self.assertRaises(ValueError): self.c.accept(dict(p, session="old"), 10.)
        with self.assertRaises(ValueError): self.c.accept(dict(p, request={"id": 1, "action": "walk"}), 10.)

    def test_auth_failure_never_attaches(self):
        class BadHello:
            def settimeout(self, value): pass
            def recv(self, size): return b'{"type":"m20_posture_hello_v1","token":"wrong"}\n'
        c = service.Controller(True)
        with self.assertRaises(ValueError): service.serve_connection(BadHello(), c, "a"*64, threading.Event())
        self.assertIsNone(c.session)

    def test_stale_input_disables_buttons_without_detaching(self):
        session = self.c.session
        self.c.accept(input_packet(self.c, 10.), 10.)
        self.assertTrue(self.c.status(10.)["can_stand"])
        fresh(self.c, 12.)
        status = self.c.status(12.)
        self.assertFalse(status["input_fresh"])
        self.assertFalse(status["can_stand"])
        self.assertEqual(self.c.session, session)
        self.c.accept(input_packet(self.c, 12.), 12.)
        self.assertTrue(self.c.status(12.)["can_stand"])
        self.assertIsNone(self.c.job)


class ConnectionTests(unittest.TestCase):
    def test_long_idle_keeps_connection_and_heartbeat_recovers_without_action(self):
        c = service.Controller(True)
        c.connected = True
        clock = [10.]
        stop = threading.Event()
        statuses = []

        class Wire:
            count = 0
            def settimeout(self, value): pass
            def recv(self, size):
                self.count += 1
                clock[0] += .25
                fresh(c, clock[0])
                if self.count == 1:
                    return json.dumps(dict(type="m20_posture_hello_v1", token="a"*64)).encode()+b"\n"
                if self.count == 1202:
                    # Five minutes without input: same connection, NEW ticket,
                    # heartbeat only, never an old posture request.
                    return json.dumps(input_packet(c, clock[0])).encode()+b"\n"
                if self.count == 1203:
                    stop.set()
                raise socket.timeout()
            def send(self, data):
                statuses.append(json.loads(data))
                return len(data)

        with patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.serve_connection(Wire(), c, "a"*64, stop)
        self.assertGreater(len(statuses), 1000)
        self.assertFalse(statuses[-3]["can_stand"])
        self.assertTrue(statuses[-2]["can_stand"])
        self.assertEqual(c.phase, "IDLE")
        self.assertEqual(c.request_id, 0)
        self.assertIsNone(c.job)

    def test_partial_write_and_long_backpressure_preserve_framing(self):
        c = service.Controller(True)
        c.connected = True
        clock = [10.]
        stop = threading.Event()
        received = bytearray()
        class Wire:
            count = 0
            writes = 0
            def settimeout(self, value): pass
            def recv(self, size):
                self.count += 1
                clock[0] += .25
                fresh(c, clock[0])
                if self.count == 1:
                    return json.dumps(dict(type="m20_posture_hello_v1", token="a"*64)).encode()+b"\n"
                if self.count == 30:
                    stop.set()
                raise socket.timeout()
            def send(self, data):
                self.writes += 1
                if 2 <= self.writes <= 20:
                    raise socket.timeout()  # About five seconds of backpressure.
                sent = 7 if self.writes == 1 else len(data)
                received.extend(data[:sent])
                return sent
        with patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.serve_connection(Wire(), c, "a"*64, stop)
        messages = [json.loads(line) for line in received.splitlines()]
        self.assertGreater(len(messages), 1)
        self.assertTrue(all(m["type"] == "m20_posture_status_v1" for m in messages))
        self.assertEqual(c.phase, "IDLE")
        self.assertEqual(c.request_id, 0)

    def test_unauthenticated_connection_still_times_out(self):
        clock = [10.]
        class Wire:
            def settimeout(self, value): pass
            def recv(self, size):
                clock[0] += .5
                raise socket.timeout()
        c = service.Controller(True)
        with patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(TimeoutError):
                service.serve_connection(Wire(), c, "a"*64, threading.Event())
        self.assertIsNone(c.session)


class StableTests(unittest.TestCase):
    def test_posture_completion_shares_x_tolerance_but_retains_stability_window(self):
        for value, expected in ((.0205, True), (-.03, True), (.03, True), (.03001, False)):
            c = service.Controller(True); c.check.sent_at = 9.; c.check.command_id = 10; c.check.ack = True
            stable = service.Stability()
            for i in range(25):
                now = 10+i*.1
                fresh(c, now, 17, .55)
                c.check.reports[4][1]["MotionStatus"]["LinearX"] = value
                result = stable.update(c.check, now)
                if i < 20: self.assertFalse(result)
            self.assertEqual(result, expected)

    def test_state_four_alone_does_not_mean_lying_complete(self):
        c = service.Controller(True); c.check.action = "lie-down"
        c.check.sent_at = 9.; c.check.command_id = 10; c.check.ack = True
        stable = service.Stability()
        for i in range(40):
            fresh(c, 10+i*.1, 4, .53)
            self.assertFalse(stable.update(c.check, 10+i*.1))
        result = False
        for i in range(25):
            fresh(c, 14+i*.1, 4, .082)
            result = stable.update(c.check, 14+i*.1)
        self.assertTrue(result)

    def test_moving_height_or_stale_feedback_not_stable(self):
        c = service.Controller(True); c.check.sent_at = 9.; c.check.command_id = 10; c.check.ack = True
        stable = service.Stability()
        for i in range(30):
            fresh(c, 10+i*.1, 17, .4+i*.005)
            self.assertFalse(stable.update(c.check, 10+i*.1))
        self.assertFalse(stable.update(c.check, 15.))


class ActorTests(unittest.TestCase):
    def exercise(self, disconnect=False, stop_before=False):
        c = service.Controller(True); c.connected = True; c.attach(); fresh(c, 10.)
        c.accept(input_packet(c, 10., {"id": 1, "action": "stand"}), 10.)
        stop = threading.Event(); clock = [10.]; sent = []
        class Wire:
            pending = None
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def settimeout(self, *a): pass
            def setsockopt(self, *a): pass
            def sendall(self, data):
                seq, packet = IdentifiedFrames().feed(data)[0]; sent.append(packet)
                if packet["Type"] == 2: self.pending = seq
            def recv(self, size):
                clock[0] += .05
                if c.phase in ("STABLE", "UNKNOWN", "REJECTED") or clock[0] > 20:
                    stop.set()
                c.input_at = clock[0]; c.input_neutral = not stop_before
                if self.pending is not None and disconnect:
                    stop.set()
                    raise OSError("link lost after send")
                data = reports(17 if self.pending is not None else 4)
                data[4]["MotionStatus"].update(Height=.55 if self.pending is not None else .082, Roll=0., Pitch=0.)
                wire = b"".join(frame(1002, cmd, items) for cmd, items in data.items())
                if self.pending is not None: wire += frame(2, 22, {"ErrorCode": 0}, self.pending)
                return wire
        with tempfile.TemporaryFile(mode="w+") as audit, patch.object(service.socket, "create_connection", return_value=Wire()), patch.object(service.time, "monotonic", side_effect=lambda: clock[0]):
            service.aos_worker(c, "unused", stop, audit)
        return c, [p for p in sent if p["Type"] != 100]

    def test_worker_one_command_and_stable_result(self):
        c, commands = self.exercise()
        self.assertEqual(c.phase, "STABLE")
        self.assertEqual([(p["Command"], p["Items"]) for p in commands], [(22, {"MotionParam": 1})])

    def test_stop_before_send_no_command(self):
        c, commands = self.exercise(stop_before=True)
        self.assertEqual(c.phase, "REJECTED")
        self.assertEqual(commands, [])

    def test_failure_after_send_unknown_no_retry(self):
        c, commands = self.exercise(disconnect=True)
        self.assertEqual(c.phase, "UNKNOWN")
        self.assertEqual(len(commands), 1)


if __name__ == "__main__": unittest.main()
