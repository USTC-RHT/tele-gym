"""Actual v2 posture/continuous transitions with fake feedback and socket writes."""
import io
import tempfile
import threading
import unittest
from unittest.mock import patch

import test_touch_dual_control as touch_fixtures
from test_m20_posture_service import fresh
from test_m20_posture_test import frame, reports
from m20_posture_test import IdentifiedFrames
import m20_posture_service as service


class TouchPostureFlowTests(unittest.TestCase):
    setUp=touch_fixtures.TouchControlTests.setUp
    packet=touch_fixtures.TouchControlTests.packet
    send=touch_fixtures.TouchControlTests.send
    select=touch_fixtures.TouchControlTests.select

    def lying_dog(self):
        self.basic={'MotionState':4}
        self.motion={'Height':.082}
        self.send(action='select-dog')
        self.send()
        self.assertEqual(self.c.mode,'DOG')
        self.assertTrue(self.c.status(self.now)['can_stand'])

    def stand_requested(self):
        self.lying_dog()
        self.send(action='stand')
        self.assertEqual(self.dog.phase,'CHECKING')
        self.assertIsNotNone(self.c.posture_activation)
        self.assertFalse(self.dog.job['human_confirmed'])

    def stand_sent(self):
        self.stand_requested()
        for _ in range(22):
            self.send()
            self.dog.check.preflight(self.now,require_stationary=False)
        self.dog.check.mark_sending(501,self.now,require_stationary=False)
        self.dog.phase='EXECUTING'
        self.dog.check.observe(501,dict(Type=2,Command=22,Items={'ErrorCode':0}),self.now)
        self.basic={'MotionState':17}
        self.motion={'Height':.55}

    def stand_completed(self):
        for _ in range(50):
            self.send()
            if self.dog.phase=='EXECUTING':
                self.dog.observe_posture_completion(self.now)
            if self.dog.phase=='STABLE':
                return
        self.fail('actual posture stability observer did not complete')

    def test_lying_selection_then_stand_success_enables_continuous_and_keeps_stable_ack(self):
        self.stand_sent()
        request_id=self.dog.request_id
        epoch=self.c.mode_epoch
        self.stand_completed()
        status=self.send()
        self.assertTrue(self.c._active())
        self.assertGreater(self.c.mode_epoch,epoch)
        self.assertEqual((status['request_id'],status['action'],status['phase']),
                         (request_id,'stand','STABLE'))
        self.assertTrue(status['can_lie'])
        self.assertIsNone(self.dog.trial.operator_confirmed_at)
        self.send([0.,.7,0.,0.])
        self.assertTrue(any(self.last_dog_output))

    def test_stand_success_requires_actual_new_epoch_neutral(self):
        self.stand_sent()
        self.stand_completed()
        self.send([0.,.7,0.,0.])
        self.assertFalse(self.c._active())
        self.assertIsNotNone(self.c.touch_grant)
        self.send()
        self.assertTrue(self.c._active())

    def test_stop_during_sent_stand_cancels_future_start_but_does_not_retry_posture(self):
        self.stand_sent()
        sent_at=self.dog.check.sent_at
        self.send(action='teleop-stop')
        self.assertIsNone(self.c.posture_activation)
        self.assertEqual(self.dog.phase,'EXECUTING')
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())
        self.assertEqual(self.dog.check.sent_at,sent_at)
        self.assertIsNone(self.c.touch_grant)

    def test_stop_after_stand_before_new_epoch_neutral_cancels_future_start(self):
        self.stand_sent()
        self.stand_completed()
        self.send([0.,.7,0.,0.])
        self.assertIsNotNone(self.c.touch_grant)
        self.send(action='teleop-stop')
        self.send()
        self.assertFalse(self.c._active())
        self.assertIsNone(self.c.touch_grant)

    def test_completed_stand_is_not_reported_failed_when_held_stick_expires_continuation(self):
        self.stand_sent()
        self.stand_completed()
        for _ in range(40): self.send([0.,.7,0.,0.])
        self.assertIsNone(self.c.touch_grant)
        self.assertFalse(self.c._active())
        self.assertEqual(self.c.ack_action,'stand')
        self.assertEqual(self.c.ack_phase,'STABLE')
        self.assertEqual(self.dog.phase,'STABLE')

    def test_transient_arm_fault_while_standing_does_not_auto_start_when_it_clears(self):
        self.stand_sent()
        self.backend.fault='test fault'
        self.c.tick(self.now)
        self.backend.fault=None
        self.assertIsNone(self.c.posture_activation)
        self.stand_completed()
        self.send()
        self.assertFalse(self.c._active())

    def test_disconnect_while_standing_cannot_resume_previous_authorization(self):
        self.stand_sent()
        self.c.detach(self.c.session)
        self.c.attach()
        self.stand_completed()
        self.send()
        self.assertIsNone(self.c.mode)
        self.assertFalse(self.c._active())

    def test_failed_or_unknown_stand_is_not_treated_as_success(self):
        for phase in ('UNKNOWN','REJECTED'):
            with self.subTest(phase=phase):
                self.setUp()
                self.stand_sent()
                self.dog.finish(phase,'test incomplete posture')
                self.send()
                self.assertIsNone(self.c.posture_activation)
                self.assertIsNone(self.c.touch_grant)
                self.assertFalse(self.c._active())

    def test_old_epoch_stand_request_is_rejected_without_continuation(self):
        self.lying_dog()
        self.send(action='stand',epoch=self.c.mode_epoch-1)
        self.assertEqual(self.c.ack_phase,'REJECTED')
        self.assertIsNone(self.c.posture_activation)
        self.assertIsNone(self.dog.job)

    def test_arm_to_dog_can_lie_and_waits_for_real_zero_without_confirmation(self):
        self.select('ARM')
        self.select('DOG')
        self.assertTrue(self.c.status(self.now)['can_lie'])
        self.send([0.,.7,0.,0.])
        packet=self.packet(action='lie-down')
        self.c.accept(packet,self.now)
        self.assertEqual(self.dog.phase,'CHECKING')
        self.assertEqual(self.dog.request_action,'lie-down')
        self.assertEqual(self.dog.trial.phase,'STOPPING')
        self.assertTrue(self.dog.posture_zero_pending(self.now))
        self.assertIsNone(self.dog.check.sent_at)
        self.assertFalse(self.dog.job['human_confirmed'])
        self.dog.trial.record_zero_sent(self.now+.001)
        self.now += .005
        self.c.tick(self.now)
        self.assertFalse(self.dog.posture_zero_pending(self.now))
        self.assertEqual(self.dog.trial.phase,'DONE')
        self.assertFalse(self.c._active())

    def test_stand_auto_control_then_lie_pending_stop_prevents_posture_send(self):
        self.stand_sent()
        self.stand_completed()
        self.send()
        packet=self.packet(action='lie-down')
        self.c.accept(packet,self.now)
        self.assertTrue(self.dog.job['awaiting_teleop_zero'])
        self.send(action='teleop-stop')
        self.assertIsNone(self.dog.job)
        self.assertEqual(self.dog.phase,'REJECTED')
        self.assertIsNone(self.c.posture_activation)
        self.send()
        self.assertFalse(self.c._active())

    def test_lie_zero_send_failure_rejects_instead_of_silently_waiting_forever(self):
        self.select('DOG')
        packet=self.packet(action='lie-down')
        self.c.accept(packet,self.now)
        self.assertTrue(self.dog.posture_zero_pending(self.now+3.01))
        self.assertEqual(self.dog.phase,'REJECTED')
        self.assertIsNone(self.dog.job)
        self.assertIsNone(self.dog.check.sent_at)

    def test_busy_posture_request_gets_explicit_rejected_ack_without_replacing_job(self):
        self.stand_sent()
        original=self.dog.job
        self.send(action='lie-down')
        status=self.c.status(self.now)
        self.assertEqual(status['phase'],'REJECTED')
        self.assertEqual(status['request_id'],self.rid)
        self.assertEqual(self.dog.phase,'EXECUTING')
        self.assertIs(self.dog.job,original)

    def test_actual_aos_worker_waits_zero_then_sends_lie_exactly_once(self):
        self.select('ARM')
        self.select('DOG')
        self.send(action='lie-down')
        dog=self.dog
        self.assertTrue(dog.job['awaiting_teleop_zero'])
        stop=threading.Event()
        clock=[self.now]
        start=self.now
        commands=[]
        zero_at=[None]
        owner=self
        class Wire:
            pending=None
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def settimeout(self,*args): pass
            def setsockopt(self,*args): pass
            def sendall(self,data):
                seq,packet=IdentifiedFrames().feed(data)[0]
                if packet['Type']==2:
                    owner.assertIsNotNone(zero_at[0])
                    owner.assertGreater(clock[0],zero_at[0])
                    commands.append(packet)
                    self.pending=seq
            def recv(self,size):
                clock[0] += .05
                dog.input_at=clock[0]
                dog.input_neutral=True
                if clock[0]-start > .5 and zero_at[0] is None:
                    zero_at[0]=clock[0]
                    dog.trial.record_zero_sent(clock[0])
                    dog.trial.complete_output_stop(clock[0])
                if dog.phase in ('STABLE','UNKNOWN','REJECTED') or clock[0]-start>8:
                    stop.set()
                data=reports(4 if self.pending is not None else 17)
                data[4]['MotionStatus'].update(Height=.082 if self.pending is not None else .55,Roll=0.,Pitch=0.)
                wire=b''.join(frame(1002,cmd,items) for cmd,items in data.items())
                if self.pending is not None:
                    wire += frame(2,22,{'ErrorCode':0},self.pending)
                return wire
        with tempfile.TemporaryFile(mode='w+') as audit, \
             patch.object(service.socket,'create_connection',return_value=Wire()), \
             patch.object(service.time,'monotonic',side_effect=lambda:clock[0]), \
             patch('sys.stdout',new_callable=io.StringIO):
            service.aos_worker(dog,'mock-only',stop,audit)
        self.assertEqual(dog.phase,'STABLE')
        self.assertEqual([(p['Command'],p['Items']) for p in commands],[(22,{'MotionParam':4})])
        self.assertIsNone(self.c.posture_activation)


if __name__=='__main__':
    unittest.main()
