"""Replay the observed 159 ms stand input and exercise real lock-queue ordering.

Evidence: ui_v16/evidence/control-journal-before.log:1117-1120. Stand #2 was
EXECUTING, then one neutral SDK sample aged 159 ms with a 176.5 ms ticket, then
a 50 ms SDK sample, then successful STABLE feedback after 9.155 s. V1.5 erased
the continuation on the 159 ms sample even though the later stand succeeded.
No network to devices, no actuator writes, no synthetic neutral input in code.
"""
from collections import deque
import json
import threading
import unittest
from unittest.mock import patch

import test_touch_posture_flow as posture_fixtures
from test_m20_posture_service import fresh
import m20_posture_service as service


class StandInputTimingTests(unittest.TestCase):
    setUp=posture_fixtures.TouchPostureFlowTests.setUp
    packet=posture_fixtures.TouchPostureFlowTests.packet
    send=posture_fixtures.TouchPostureFlowTests.send
    select=posture_fixtures.TouchPostureFlowTests.select
    lying_dog=posture_fixtures.TouchPostureFlowTests.lying_dog
    stand_requested=posture_fixtures.TouchPostureFlowTests.stand_requested
    stand_sent=posture_fixtures.TouchPostureFlowTests.stand_sent
    stand_completed=posture_fixtures.TouchPostureFlowTests.stand_completed

    def test_field_159ms_sample_pauses_but_does_not_erase_sent_stand(self):
        self.stand_sent()
        last_good=self.c.posture_activation['last_fresh_input_at']
        packet=self.packet(extra={'sample_age_ms':159})
        self.dog.tickets=deque(((ticket,self.now-.1765 if ticket==packet['ticket'] else at)
                               for ticket,at in self.dog.tickets),maxlen=16)
        self.c.accept(packet,self.now)
        self.assertIsNotNone(self.c.posture_activation)
        self.assertEqual(self.c.posture_activation['last_fresh_input_at'],last_good)
        self.assertFalse(self.c.input_diagnostics['accepted'])
        self.assertFalse(self.dog.input_neutral)
        self.assertEqual(self.c.posture_activation_diagnostics['state'],'input_timing_pause')
        self.assertFalse(self.c._active())
        self.assertFalse(any(self.backend.twist))
        self.send(extra={'sample_age_ms':50})
        self.assertEqual(self.c.posture_activation_diagnostics['state'],'waiting_posture')
        self.stand_completed()
        status=self.send()
        self.assertTrue(status['dual']['control_enabled'])
        self.assertEqual(status['phase'],'STABLE')
        self.assertEqual(self.c.posture_activation_diagnostics['state'],'active')

    def test_final_orientation_supervisor_preserves_the_stand_recovery(self):
        from m20_arm_touch_control import DualController as ProductionController
        self.c=ProductionController(self.dog,self.backend)
        self.c.attach()
        self.send()
        self.stand_sent()
        self.send(extra={'sample_age_ms':159})
        self.assertIsNotNone(self.c.posture_activation)
        self.send(extra={'sample_age_ms':50})
        self.stand_completed()
        status=self.send()
        self.assertTrue(status['dual']['control_enabled'])
        self.assertEqual(status['phase'],'STABLE')
        self.assertFalse(status['dual']['arm']['orientation_enabled'])

    def test_known_expired_ticket_is_zero_only_and_does_not_refresh_permission(self):
        self.stand_sent()
        last_good=self.c.posture_activation['last_fresh_input_at']
        packet=self.packet()
        self.dog.tickets=deque(((ticket,self.now-.3 if ticket==packet['ticket'] else at)
                               for ticket,at in self.dog.tickets),maxlen=16)
        self.c.accept(packet,self.now)
        self.assertIsNotNone(self.c.posture_activation)
        self.assertEqual(self.c.posture_activation['last_fresh_input_at'],last_good)
        self.assertFalse(self.c._active())
        self.assertFalse(any(self.backend.twist))

    def test_repeated_aged_samples_cannot_extend_two_second_recovery(self):
        self.stand_sent()
        for _ in range(39): self.send(extra={'sample_age_ms':159})
        self.assertIsNone(self.c.posture_activation)
        self.assertEqual(self.c.posture_activation_diagnostics['state'],'cancelled')
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())

    def gap(self,duration):
        until=self.now+duration
        while self.now<until:
            self.now += .05
            fresh(self.dog,self.now,17,.55)
            self.dog.check.reports[6][1]['BasicStatus'].update(Gait=4097,ControlUsageMode=0)
            self.c.tick(self.now)

    def test_short_missing_input_keeps_only_zero_output_and_recovers_fresh(self):
        self.stand_sent()
        self.gap(.4)
        self.assertIsNotNone(self.c.posture_activation)
        self.assertFalse(self.c._active())
        self.assertFalse(any(self.backend.twist))
        self.send()
        self.stand_completed()
        self.send()
        self.assertTrue(self.c._active())

    def test_continuing_input_loss_requires_new_authorization(self):
        self.stand_sent()
        self.gap(2.1)
        self.assertIsNone(self.c.posture_activation)
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())

    def test_sdk_invalid_missing_axes_unknown_ticket_and_buttons_still_cancel(self):
        for extra in ({'valid':False}, {'axes':None}, {'ticket':'unknown'},
                      {'pressed':['L1']}, {'sample_age_ms':201}):
            with self.subTest(extra=extra):
                self.setUp(); self.stand_sent()
                self.send(extra=extra)
                self.assertIsNone(self.c.posture_activation)
                self.assertFalse(self.c._active())

    def test_supervisor_stall_does_not_receive_input_jitter_exception(self):
        self.stand_sent()
        self.now += .16
        fresh(self.dog,self.now,17,.55)
        self.c.tick(self.now)
        self.assertIsNone(self.c.posture_activation)

    def test_stop_during_timing_pause_cannot_restart_on_later_fresh_samples(self):
        self.stand_sent()
        self.send(extra={'sample_age_ms':159})
        self.send(action='teleop-stop',extra={'valid':False,'axes':None})
        self.assertIsNone(self.c.posture_activation)
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())

    def test_real_fault_during_timing_pause_still_revokes_authorization(self):
        self.stand_sent()
        self.send(extra={'sample_age_ms':159})
        self.backend.fault='real arm fault'
        self.c.tick(self.now)
        self.backend.fault=None
        self.assertIsNone(self.c.posture_activation)
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())

    def test_no_exception_for_unsent_preflight_or_finished_control(self):
        self.stand_requested()
        self.send(extra={'sample_age_ms':159})
        self.assertEqual(self.dog.phase,'REJECTED')
        self.assertIsNone(self.c.posture_activation)

    def test_continuation_diagnostic_contains_no_credentials(self):
        self.stand_sent()
        self.send(extra={'sample_age_ms':159})
        result=self.c.status(self.now)['dual']['posture_continuation']
        self.assertEqual(set(result),{'state','reason','request_id','mode_epoch','at_mono_s'})
        text=json.dumps(result)
        self.assertNotIn(self.c.session,text)
        for ticket,_ in self.dog.tickets: self.assertNotIn(ticket,text)

    def test_processing_clock_is_sampled_after_a_real_shared_lock_wait(self):
        self.stand_sent()
        packet=self.packet()
        clock=[self.now]
        attempted=threading.Event()
        owner=threading.get_ident()
        inner=self.c.lock
        class ObservedLock:
            def __enter__(lock):
                if threading.get_ident()!=owner: attempted.set()
                inner.acquire()
                return lock
            def __exit__(lock,*args): inner.release()
        shared=ObservedLock()
        self.c.lock=self.dog.lock=shared
        errors=[]
        def accept():
            try: service.call_with_control_clock(self.c,'accept',packet)
            except Exception as exc: errors.append(exc)
        with patch.object(service.time,'monotonic',side_effect=lambda:clock[0]):
            with shared:
                thread=threading.Thread(target=accept)
                thread.start()
                self.assertTrue(attempted.wait(1.))
                clock[0] += .01
                self.c.tick(clock[0])  # Newer supervisor obtains the lock first.
            thread.join(1.)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertTrue(self.c.input_diagnostics['accepted'])
        self.assertGreaterEqual(self.c.input_diagnostics['supervisor_age_ms'],0.)
        self.assertIsNotNone(self.c.posture_activation)


if __name__=='__main__':
    unittest.main()
