"""TCP coalescing recovery with fake sockets/time; no robot or network I/O.

Dual cases here retain v1 fixtures/manual-confirmation semantics explicitly.
Production v2 handoff/backlog coverage is in test_touch_dual_control, and its real
serve_connection handshake is covered by test_touch_service_transport.
"""
import io
import json
import threading
import unittest
from unittest.mock import patch

from m20_posture_service import Controller, serve_connection
from m20_dual_control import LegacyDualController, PreviewArmBackend
from test_m20_posture_service import fresh, input_packet
import test_m20_dual_control as fixtures


TOKEN = "a"*64
HELLO = json.dumps(dict(type="m20_posture_hello_v1", token=TOKEN)).encode()+b"\n"


def line(packet):
    return json.dumps(packet).encode()+b"\n"


class RecordedController(Controller):
    def __init__(self):
        super().__init__(True, False, True)
        self.connected = self.trial_worker_ready = True
        self.accepted = []
        self.dropped = []

    def accept(self, packet, now):
        self.accepted.append(packet)
        super().accept(packet, now)

    def reject_buffered_input(self, now, requests=(), preserve_trial=False):
        self.dropped.append(list(requests))
        return super().reject_buffered_input(now, requests, preserve_trial=preserve_trial)


class Wire:
    def __init__(self, control, steps, partial_first=False):
        self.control, self.steps = control, list(steps)
        self.clock = 10.
        self.partial_first = partial_first
        self.output, self.frames = b"", []
        self.send_count = 0

    def settimeout(self, _): pass

    def recv(self, _):
        self.clock += .11
        fresh(self.control, self.clock)
        if not self.steps:
            return b""
        step = self.steps.pop(0)
        return step(self) if callable(step) else step

    def send(self, payload):
        self.send_count += 1
        size = min(17, len(payload)) if self.partial_first and self.send_count == 1 else len(payload)
        self.output += payload[:size]
        while b"\n" in self.output:
            frame, self.output = self.output.split(b"\n", 1)
            self.frames.append(json.loads(frame))
        return size

    def packet(self, request=None, ticket=None):
        return dict(type="m20_posture_input_v1", session=self.control.session,
                    ticket=ticket if ticket is not None else self.frames[-1]["ticket"],
                    valid=True, sample_age_ms=0, axes=[0.]*4, pressed=[], request=request)

    def run(self):
        with patch("m20_posture_service.time.monotonic", side_effect=lambda: self.clock), \
                patch("sys.stdout", new_callable=io.StringIO):
            serve_connection(self, self.control, TOKEN, threading.Event())


class InputBacklogTests(unittest.TestCase):
    def active(self, mode):
        f = fixtures.DualTests(); f.setUp(); f.select(mode)
        f.send(action='teleop-start')
        if mode == 'DOG':
            f.dog.trial.arm(f.now); f.dog.phase = 'TRIAL'
        f.send([0., .7, 0., 0.])
        if mode == 'DOG': f.dog.trial.tick(f.now)
        return f

    def test_pure_arm_burst_pauses_and_revoked_ticket_cannot_resume(self):
        f = self.active('ARM')
        old = input_packet(f.dog, f.now)
        last_good = f.c.arm.last_rx
        self.assertTrue(f.c.pause_buffered_input(f.now, [old]*7))
        self.assertEqual(f.c.arm.phase, 'ACTIVE')
        self.assertTrue(f.c.arm.input_paused)
        self.assertFalse(f.dog.tickets)
        self.assertFalse(any(f.c.backend.twist))
        f.now += .05
        fresh(f.dog, f.now, 17, .55)
        f.c.accept(old, f.now); f.c.tick(f.now)
        self.assertEqual(f.c.arm.last_rx, last_good)
        self.assertLess(f.c.arm.valid_until, 0.)
        self.assertTrue(f.c.arm.input_paused)
        f.send([0., .7, 0., 0.])
        self.assertFalse(any(f.c.backend.twist))
        f.send()
        self.assertFalse(f.c.arm.input_paused)
        f.send([0., .7, 0., 0.])
        self.assertTrue(any(f.c.backend.twist))

    def test_pure_dog_burst_requires_new_ticket_emitted_zero_and_new_neutral(self):
        f = self.active('DOG'); t = f.dog.trial
        old = input_packet(f.dog, f.now)
        last_good = t.last_good_input_at
        self.assertTrue(f.c.pause_buffered_input(f.now, [old]*8))
        self.assertNotEqual(t.phase, 'STOPPING')
        self.assertTrue(t.input_paused)
        self.assertEqual(t.vector, (0., 0., 0.))
        f.now += .05; fresh(f.dog, f.now, 17, .55)
        f.c.accept(old, f.now); f.c.tick(f.now); t.tick(f.now)
        self.assertEqual(t.last_good_input_at, last_good)
        self.assertLess(t.valid_until, 0.)
        f.send(); t.tick(f.now)
        self.assertTrue(t.input_paused)
        # Match the current worker's successful-send callback; writing only
        # last_zero_sent_at bypasses the first-zero recovery barrier.
        t.record_zero_sent(f.now+.001)
        f.send([0., .7, 0., 0.]); t.tick(f.now)
        self.assertTrue(t.input_paused)
        f.send(); t.tick(f.now)
        self.assertFalse(t.input_paused)
        f.send([0., .7, 0., 0.]); t.tick(f.now)
        self.assertTrue(any(t.vector))

    def test_burst_with_actions_stop_or_mode_keys_cannot_use_timing_recovery(self):
        for keys, request in ((['STOP'], None), (['L2', 'R2'], None),
                              ([], dict(id=3, action='gripper-close'))):
            f = self.active('ARM'); p = input_packet(f.dog, f.now)
            p.update(pressed=keys, request=request)
            self.assertFalse(f.c.pause_buffered_input(f.now, [p]*5))
            f.c.reject_buffered_input(f.now, [request] if request else [])
            self.assertEqual(f.c.arm.phase, 'STOPPING')
            self.assertFalse(any(f.c.backend.twist))

    def test_tcp_pure_burst_uses_pause_hook_and_recovers_same_session(self):
        dog = RecordedController(); dual = LegacyDualController(dog, PreviewArmBackend())
        hello = line(dict(type='m20_posture_hello_v1', token=TOKEN,
                          control_protocol='m20-realman-dual-v1'))
        def arm(w):
            dual.tick(w.clock)
            dual.mode = 'ARM'
            dual.accept(w.packet(), w.clock)
            dual.accept(w.packet(), w.clock)
            dual.arm.start(w.clock)
            return line(w.packet())
        def burst(w):
            dual.tick(w.clock)
            w.old = w.packet()
            w.session = dog.session
            return line(w.old)*7
        def old_neutral(w):
            self.assertEqual(dual.arm.phase, 'ACTIVE')
            self.assertTrue(dual.arm.input_paused)
            dual.tick(w.clock)
            return line(w.old)
        def new_neutral(w):
            dual.tick(w.clock)
            self.assertEqual(dual.arm.phase, 'ACTIVE')
            self.assertTrue(dual.arm.input_paused)
            self.assertLess(dual.arm.valid_until, 0.)
            return line(w.packet())
        def done(w):
            dual.tick(w.clock)
            self.assertEqual(dog.session, w.session)
            self.assertEqual(dual.arm.phase, 'ACTIVE')
            self.assertFalse(dual.arm.input_paused)
            self.assertFalse(any(dual.backend.twist))
            return b''
        wire = Wire(dog, [hello, arm, burst, old_neutral, new_neutral, done])
        with patch('m20_posture_service.time.monotonic', side_effect=lambda: wire.clock), \
                patch('sys.stdout', new_callable=io.StringIO):
            serve_connection(wire, dual, TOKEN, threading.Event())

    def test_unsent_posture_canceled_and_old_ticket_and_manual_permission_revoked(self):
        c = RecordedController(); session = c.attach(); fresh(c, 10.)
        old = input_packet(c, 10., dict(id=1, action="stand"))
        c.accept(old, 10.)
        self.assertEqual(c.phase, "CHECKING")
        c.manual_still_until = 25.
        c.reject_buffered_input(10.01, [dict(id=2, action="lie-down")])
        self.assertEqual(c.session, session)
        self.assertEqual(c.phase, "REJECTED")
        self.assertIsNone(c.job)
        self.assertFalse(c.tickets)
        self.assertFalse(c.input_ok(10.01))
        self.assertFalse(c.manual_still_valid(10.01))
        c.accept(dict(old, request=dict(id=3, action="stand")), 10.02)
        self.assertIsNone(c.job)
        # The rejected request remains consumed even if later supplied a fresh ticket.
        c.accept(input_packet(c, 10.03, dict(id=2, action="lie-down")), 10.03)
        self.assertIsNone(c.job)

    def test_executing_posture_is_preserved_and_only_new_request_gets_rejected_ack(self):
        c = RecordedController(); c.attach(); fresh(c, 10.)
        c.accept(input_packet(c, 10., dict(id=4, action="stand")), 10.)
        c.phase = "EXECUTING"; c.check.sent_at = 10.; job = c.job
        c.reject_buffered_input(10.01, [dict(id=4, action="stand")])
        self.assertIsNone(c.backlog_ack)
        c.reject_buffered_input(10.02, [dict(id=5, action="lie-down")])
        self.assertEqual(c.phase, "EXECUTING")
        self.assertIs(c.job, job)
        self.assertEqual((c.request_id, c.request_action, c.check.sent_at), (4, "stand", 10.))
        status = c.status(10.03)
        self.assertEqual((status["request_id"], status["phase"]), (5, "REJECTED"))
        self.assertFalse(status["can_stand"] or status["can_lie"])

    def test_dual_stops_arm_cancels_switch_and_does_not_resume_from_new_input(self):
        dog = RecordedController()
        backend = PreviewArmBackend()
        backend.cancel_gripper_pending = lambda: setattr(backend, "tool_canceled", True)
        c = LegacyDualController(dog, backend); c.attach(); c.mode = "ARM"
        c.pending_mode = "DOG"; c.arm.phase = "ACTIVE"
        backend.submit((.01, 0., 0., 0., 0., 0.), 10.15)
        epoch = c.mode_epoch
        c.reject_buffered_input(10., [dict(id=6, action="gripper-close")])
        self.assertEqual(c.arm.phase, "STOPPING")
        self.assertFalse(any(backend.twist))
        self.assertTrue(backend.tool_canceled)
        self.assertIsNone(c.pending_mode)
        self.assertGreater(c.mode_epoch, epoch)
        self.assertEqual((c.ack_id, c.ack_phase), (6, "REJECTED"))
        fresh(dog, 10.01); c.tick(10.01)
        c.accept(input_packet(dog, 10.02), 10.02); c.tick(10.02)
        self.assertEqual(c.arm.phase, "STOPPING")
        self.assertFalse(any(backend.twist))

    def test_authenticated_burst_stays_connected_and_acks_without_executing(self):
        c = RecordedController()
        def burst(w):
            w.old_ticket = w.frames[-1]["ticket"]
            return line(w.packet(dict(id=1, action="stand")))+line(w.packet())*4
        def after_drop(w):
            self.assertIsNotNone(c.session)
            self.assertFalse(c.accepted)
            self.assertEqual((w.frames[-1]["request_id"], w.frames[-1]["phase"]), (1, "REJECTED"))
            self.assertIsNone(c.job)
            self.assertFalse(any(ticket == w.old_ticket for ticket, _ in c.tickets))
            return line(w.packet())
        def after_neutral(w):
            self.assertIsNone(c.job)
            self.assertTrue(c.input_ok(w.clock-.11))
            return b""
        Wire(c, [HELLO, burst, after_drop, after_neutral]).run()
        self.assertEqual(len(c.dropped), 1)
        self.assertEqual(len(c.accepted), 1)

    def test_split_trailing_old_frame_is_completed_but_never_dispatched(self):
        c = RecordedController()
        def burst(w):
            tail = line(w.packet(dict(id=7, action="stand")))
            w.tail = tail[31:]
            return line(w.packet())*5+tail[:31]
        def tail(w): return w.tail
        def check(w):
            self.assertIsNotNone(c.session)
            self.assertFalse(c.accepted)
            self.assertEqual((w.frames[-1]["request_id"], w.frames[-1]["phase"]), (7, "REJECTED"))
            self.assertIsNone(c.job)
            return b""
        Wire(c, [HELLO, burst, tail, check]).run()
        self.assertEqual(len(c.dropped), 2)

    def test_malformed_unauthenticated_or_oversized_input_still_rejected(self):
        for kind in ("unauthenticated", "json", "protocol", "request", "oversized"):
            with self.subTest(kind=kind):
                c = RecordedController()
                def bad(w):
                    good = line(w.packet())
                    if kind == "json": return good*4+b"{bad}\n"
                    if kind == "protocol": return good*4+line(dict(w.packet(), type="wrong"))
                    if kind == "request": return good*4+line(w.packet(dict(id=True, action="stand")))
                    return b"x"*8193
                steps = [HELLO*5] if kind == "unauthenticated" else [HELLO, bad]
                with self.assertRaises(ValueError): Wire(c, steps).run()
                self.assertFalse(c.accepted)
                self.assertFalse(c.dropped)

    def test_partially_sent_status_finishes_and_its_ticket_is_invalidated(self):
        c = RecordedController()
        def burst(w):
            old_ticket = c.tickets[-1][0]
            w.old_ticket = old_ticket
            return line(w.packet(dict(id=8, action="stand"), ticket=old_ticket))*5
        def inspect_old_status(w):
            self.assertEqual(w.frames[0]["ticket"], w.old_ticket)
            self.assertFalse(any(t == w.old_ticket for t, _ in c.tickets))
            self.assertIsNone(c.job)
            return line(w.packet(ticket=w.old_ticket))
        def inspect_new_status(w):
            self.assertEqual((w.frames[-1]["request_id"], w.frames[-1]["phase"]), (8, "REJECTED"))
            self.assertFalse(c.input_ok(w.clock-.11))
            return b""
        w = Wire(c, [HELLO, burst, inspect_old_status, inspect_new_status], partial_first=True)
        w.run()
        self.assertFalse(w.output)
        self.assertGreaterEqual(len(w.frames), 2)


if __name__ == "__main__": unittest.main()
