"""Production touch policy tests: fake feedback and output backends; no sockets."""
import sys
import types
import unittest
from unittest.mock import patch

if sys.platform == 'win32':
    sys.modules.setdefault('fcntl', types.SimpleNamespace(LOCK_EX=2,LOCK_NB=4,flock=lambda *a:None))
    sys.modules.setdefault('termios', types.SimpleNamespace())

from m20_dual_control import DualController, PreviewArmBackend, TOUCH_CAPABILITY, TouchInput
from m20_posture_service import Controller
from m20_continuous_teleop import ContinuousTeleop
from realman_teleop import ZERO
from realman_command_gate import ArmCommandGate, STOP_FRAME
from realman_state import ArmFeedback
from test_m20_posture_service import fresh, input_packet


class FakePhysicalBackend(PreviewArmBackend):
    simulation = False
    def __init__(self):
        super().__init__()
        self.stopped = True
        self.fault = None
        self.recoverable = False
        self.ready = True
        self.stop_calls = 0
        self.acknowledged = 0
    def request_stop(self):
        self.stop_calls += 1
        super().request_stop()
    def snapshot(self, now):
        value = super().snapshot(now)
        value.update(simulation=False,stop_complete=self.stopped,ready=self.ready,
                     fault=self.fault,can_confirm_fault=self.recoverable)
        return value
    def acknowledge_fault(self, now):
        if not self.stopped or not self.recoverable:
            return False
        self.acknowledged += 1
        self.fault = None
        self.ready = True
        self.recoverable = False
        return True


class GateBackend(PreviewArmBackend):
    """Real last-mile gate, fake transport/feedback; simulation flag stays false."""
    simulation = False
    def __init__(self):
        super().__init__()
        self.gate = ArmCommandGate(calibration_verified=True)
        self.gate.connected = True
        self.now = 10.
        self.observe(self.now)
    def observe(self, now):
        self.now = now
        self.gate.receive_feedback(ArmFeedback(now, (0.,)*6, (True,)*6, (0,)*6, (0,)))
    def request_stop(self):
        self.gate.request_stop()
    def submit(self, vector, until):
        self.twist = vector
        self.gate.submit(vector, until, self.now)
    def snapshot(self, now):
        self.now = now
        value = super().snapshot(now)
        value.update(simulation=False, ready=self.gate.health(now) is None,
            stop_complete=self.gate.stop_complete(now), fault=self.gate.fault,
            can_confirm_fault=bool(self.gate.fault and self.gate.stop_complete(now)))
        return value
    def acknowledge_fault(self, now):
        return self.gate.acknowledge_fault(now)


class TouchControlTests(unittest.TestCase):
    def setUp(self):
        self.dog = Controller(True,False,True)
        self.backend = FakePhysicalBackend()
        self.c = DualController(self.dog,self.backend)
        self.c.attach()
        self.dog.connected = self.dog.trial_worker_ready = True
        self.now = 10.
        self.rid = 0
        self.motion = {}
        self.basic = {}
        self.last_dog_output = (0.,)*3
        self.send()

    def packet(self, axes=None, keys=None, action=None, epoch=None, extra=None):
        self.now += .05
        fresh(self.dog,self.now,17,.55)
        self.dog.check.reports[6][1]['BasicStatus'].update(Gait=4097,ControlUsageMode=0,**self.basic)
        self.dog.check.reports[4][1]['MotionStatus'].update(self.motion)
        if hasattr(self.backend, 'observe'):
            self.backend.observe(self.now)
        self.c.tick(self.now)
        packet=input_packet(self.dog,self.now)
        packet.update(axes=axes or [0.]*4,pressed=keys or [],mode=self.c.mode,
                      mode_epoch=self.c.mode_epoch if epoch is None else epoch)
        if action:
            self.rid += 1
            packet['request']=dict(id=self.rid,action=action,mode=packet['mode'],mode_epoch=packet['mode_epoch'])
        packet.update(extra or {})
        return packet

    def send(self, axes=None, keys=None, action=None, epoch=None, extra=None):
        packet=self.packet(axes,keys,action,epoch,extra)
        self.c.accept(packet,self.now)
        self.now += .005  # The independent output worker runs after the packet.
        self.c.tick(self.now)
        trial=self.dog.trial
        if isinstance(trial,ContinuousTeleop) and trial.busy:
            self.last_dog_output=trial.tick(self.now)
            if not any(self.last_dog_output):
                trial.record_zero_sent(self.now)
        return self.c.status(self.now)

    def select(self,target):
        self.send(action='select-'+target.lower())
        self.assertEqual(self.c.mode,target)
        self.assertEqual(self.c.pending_mode,target)
        self.send()
        self.assertIsNone(self.c.pending_mode)
        self.assertTrue(self.c._active())

    def test_first_arm_touch_activates_on_new_epoch_neutral_without_second_request(self):
        self.select('ARM')
        self.send([0.,1.,0.,0.])
        self.assertTrue(any(self.backend.twist))
        self.assertIsNone(self.dog.trial)
        self.assertEqual(self.rid,1)
        self.assertFalse(self.backend.snapshot(self.now)['simulation'])

    def test_first_dog_touch_uses_existing_continuous_worker_without_posture_job(self):
        self.select('DOG')
        self.send([0.,1.,0.,0.])
        self.assertTrue(any(self.last_dog_output))
        self.assertIsNone(self.dog.job)
        self.assertEqual(self.backend.twist,ZERO)

    def test_touch_cannot_bypass_server_continuous_control_enable_flag(self):
        self.dog.continuous_enabled=False
        self.send(action='select-dog')
        self.send()
        self.assertEqual(self.c.mode,'DOG')
        self.assertFalse(self.c._active())
        self.assertIsNone(self.dog.trial)
        self.assertEqual(self.c.ack_phase,'REJECTED')

    def test_held_stick_must_cross_actual_new_epoch_neutral(self):
        old=self.c.mode_epoch
        self.send([1.,0.,0.,0.],action='select-arm')
        self.send([1.,0.,0.,0.])
        self.assertFalse(self.c._active())
        self.send(epoch=old)
        self.assertFalse(self.c._active())
        self.send()
        self.assertTrue(self.c._active())

    def test_switch_clears_old_arm_and_stale_input_cannot_drive_dog(self):
        self.select('ARM')
        self.send([0.,1.,0.,0.])
        old=self.c.mode_epoch
        self.send(action='select-dog')
        self.assertEqual(self.backend.twist,ZERO)
        self.send([0.,1.,0.,0.],epoch=old)
        self.assertIsNone(self.dog.trial)
        self.send()
        self.assertTrue(self.c._active())

    def test_arm_switch_waits_for_previous_dog_zero_send(self):
        self.select('DOG')
        self.send([0.,1.,0.,0.])
        packet=self.packet(action='select-arm')
        self.c.accept(packet,self.now)
        self.assertEqual(self.dog.trial.phase,'STOPPING')
        self.send()
        self.assertIsNotNone(self.c.pending_mode)
        self.send()
        self.assertEqual(self.c.arm.phase,'ACTIVE')

    def test_repeat_active_target_is_idempotent(self):
        self.select('ARM')
        epoch=self.c.mode_epoch
        self.send(action='select-arm')
        self.assertEqual(self.c.mode_epoch,epoch)
        self.assertTrue(self.c._active())

    def test_repeated_active_taps_keep_fresh_input_without_renewing_epoch(self):
        self.select('ARM')
        epoch=self.c.mode_epoch
        for _ in range(12): self.send(action='select-arm')
        self.assertEqual(self.c.mode_epoch,epoch)
        self.assertTrue(self.c._active())

    def test_repeat_pending_taps_do_not_renew_authorization_deadline(self):
        self.backend.stopped=False
        self.send(action='select-arm')
        until=self.c.touch_grant['until']
        for _ in range(5): self.send(action='select-arm')
        self.assertEqual(self.c.touch_grant['until'],until)

    def test_stop_requires_new_touch_and_accepts_old_epoch_stop(self):
        self.select('ARM')
        self.send(action='teleop-stop',epoch=self.c.mode_epoch-1)
        for _ in range(3): self.send([0.,1.,0.,0.])
        self.assertFalse(self.c._active())
        self.assertEqual(self.backend.twist,ZERO)
        self.send()
        self.select('ARM')

    def test_stop_ignores_invalid_sdk_sample_and_old_mode_but_stops_immediately(self):
        self.select('ARM')
        self.send([0.,1.,0.,0.])
        self.assertTrue(any(self.backend.twist))
        packet=self.packet(action='teleop-stop',epoch=self.c.mode_epoch-1,
            extra=dict(valid=False,sample_age_ms=None,axes=None,mode='DOG'))
        self.c.accept(packet,self.now)
        self.assertEqual(self.c.ack_phase,'STABLE')
        self.assertEqual(self.backend.twist,ZERO)
        self.assertFalse(self.c._active())
        self.assertIsNone(self.c.touch_grant)
        self.send()
        self.assertFalse(self.c._active())

    def test_stop_does_not_require_fresh_supervisor_or_sdk_age(self):
        self.select('ARM')
        packet=self.packet(action='teleop-stop',extra=dict(valid=False,sample_age_ms=9999,axes=['bad']))
        self.c.last_tick=self.now-1.
        self.c.accept(packet,self.now)
        self.assertEqual(self.c.ack_phase,'STABLE')
        self.assertFalse(self.c._active())

    def test_ui_stop_still_rejects_expired_ticket_and_consumes_request_id(self):
        self.select('ARM')
        packet=self.packet(action='teleop-stop',extra={'ticket':'expired'})
        self.c.accept(packet,self.now)
        self.assertEqual(self.c.ack_phase,'REJECTED')
        self.assertEqual(self.dog.last_id,packet['request']['id'])

    def test_physical_stop_dominates_selection_and_release_cannot_activate(self):
        for action in ('select-arm','select-dog'):
            with self.subTest(action=action):
                self.send(keys=['STOP'],action=action)
                self.assertEqual(self.c.ack_phase,'REJECTED')
                self.assertIsNone(self.c.pending_mode)
                self.assertIsNone(self.c.touch_grant)
                self.send()
                self.assertFalse(self.c._active())
                self.assertEqual(self.backend.twist,ZERO)

    def test_physical_stop_cancels_pending_grant_even_with_same_packet_new_select(self):
        self.send(action='select-arm')
        self.assertIsNotNone(self.c.touch_grant)
        self.send(keys=['STOP'],action='select-dog',extra={'valid':False,'axes':None})
        self.assertIsNone(self.c.touch_grant)
        self.assertIsNone(self.c.pending_mode)
        self.send()
        self.assertFalse(self.c._active())

    def test_physical_stop_with_old_epoch_stops_active_target(self):
        self.select('ARM')
        self.send([0.,1.,0.,0.])
        packet=self.packet(keys=['STOP'],epoch=self.c.mode_epoch-1)
        self.c.accept(packet,self.now)
        self.assertEqual(self.backend.twist,ZERO)
        self.assertFalse(self.c._active())

    def test_consumed_selection_id_does_not_restart_after_stop(self):
        self.select('ARM')
        used=self.rid
        self.send(action='teleop-stop')
        packet=self.packet()
        packet['request']=dict(id=used,action='select-arm',mode=self.c.mode,mode_epoch=self.c.mode_epoch)
        self.c.accept(packet,self.now)
        self.send()
        self.assertFalse(self.c._active())

    def test_chords_never_select_mode_and_l1_orientation_modifier_survives(self):
        for _ in range(15): self.send(keys=['L1','R1'])
        self.send()
        self.assertIsNone(self.c.mode)
        self.select('ARM')
        self.send(keys=['L1'])
        self.send([1.,1.,0.,0.],keys=['L1'])
        self.assertEqual(self.backend.twist[:3],(0.,)*3)
        self.assertTrue(any(self.backend.twist[3:]))

    def test_stale_ticket_rejected_without_grant(self):
        packet=self.packet(action='select-arm',extra={'ticket':'expired'})
        self.c.accept(packet,self.now)
        self.assertIsNone(self.c.mode)
        self.assertEqual(self.c.ack_phase,'REJECTED')

    def test_request_epoch_mismatch_is_rejected(self):
        packet=self.packet(action='select-arm')
        packet['request']['mode_epoch']-=1
        self.c.accept(packet,self.now)
        self.assertIsNone(self.c.mode)

    def test_disconnect_during_handoff_cannot_resume(self):
        self.send(action='select-arm')
        self.c.detach(self.c.session)
        self.assertIsNone(self.c.touch_grant)
        self.c.attach()
        self.send()
        self.assertIsNone(self.c.mode)
        self.assertFalse(self.c._active())

    def test_stop_ack_timeout_cancels_authorization(self):
        self.backend.stopped=False
        self.send(action='select-arm')
        for _ in range(42): self.send()
        self.assertIsNone(self.c.touch_grant)
        self.assertFalse(self.c._active())
        self.backend.stopped=True
        self.send()
        self.assertFalse(self.c._active())

    def test_recovered_transport_needs_explicit_touch_to_clear(self):
        self.backend.fault='transport recovered'
        self.backend.ready=False
        self.backend.recoverable=True
        self.send()
        self.assertEqual(self.backend.acknowledged,0)
        self.select('ARM')
        self.assertEqual(self.backend.acknowledged,1)

    def test_new_fault_during_handoff_is_not_automatically_cleared(self):
        self.send(action='select-arm')
        self.backend.fault='new transport failure'
        self.backend.recoverable=True
        self.send()
        self.assertIsNone(self.c.touch_grant)
        self.assertEqual(self.backend.acknowledged,0)

    def test_transient_fault_while_recentering_revokes_touch(self):
        self.send([1.,0.,0.,0.],action='select-arm')
        self.backend.fault='new transient failure'
        self.backend.recoverable=True
        self.c.tick(self.now)
        self.backend.fault=None
        self.send()
        self.assertIsNone(self.c.touch_grant)
        self.assertFalse(self.c._active())

    def test_no_switch_speed_threshold_or_fake_human_confirmation(self):
        self.motion=dict(LinearX=.3,LinearY=.12,OmegaZ=.2)
        self.select('DOG')
        self.assertIsNone(self.dog.trial.operator_confirmed_at)
        self.assertIsNone(self.dog.job)
        self.assertEqual(self.dog.manual_still_until,-1.)

    def test_status_advertises_touch_policy_and_no_manual_confirmation(self):
        self.select('ARM')
        status=self.c.status(self.now)
        self.assertEqual(status['dual']['protocol'],TOUCH_CAPABILITY)
        self.assertEqual(status['dual']['mode_switch_policy'],'touch-v1')
        self.assertTrue(status['dual']['control_enabled'])
        self.assertFalse(status['can_confirm_stopped'])
        self.assertFalse(status['can_teleop'])
        self.assertTrue(status['can_select_dog'])

    def test_request_results_keep_recording_event_fields(self):
        with patch('m20_dual_control.emit') as emit:
            self.select('ARM')
        events=[c.kwargs for c in emit.call_args_list if c.args==('request_result',)]
        self.assertTrue(events)
        self.assertEqual(events[-1]['action'],'select-arm')
        self.assertEqual(events[-1]['request_id'],1)
        self.assertEqual(events[-1]['phase'],'TRIAL')

    def test_unknown_posture_outcome_stays_blocked(self):
        self.dog.phase='UNKNOWN'
        self.send(action='select-arm')
        self.assertIsNone(self.c.mode)
        self.assertFalse(self.c._active())

    def test_backlog_paths_never_restore_physical_mode_chords(self):
        self.select('ARM')
        packet=self.packet()
        self.assertTrue(self.c.pause_buffered_input(self.now,[packet]*5))
        self.assertIsInstance(self.c.gesture,TouchInput)
        self.send()
        self.c.reject_buffered_input(self.now)
        self.assertIsInstance(self.c.gesture,TouchInput)
        self.send()
        for _ in range(15): self.send(keys=['L2','R2'])
        self.send()
        self.assertIsNone(self.c.pending_mode)
        self.assertFalse(self.c._active())

    def test_sustained_input_loss_needs_a_new_touch(self):
        self.select('ARM')
        for _ in range(45):
            self.now += .05
            fresh(self.dog,self.now,17,.55)
            self.c.tick(self.now)
        self.send()
        self.send([0.,1.,0.,0.])
        self.assertFalse(self.c._active())
        self.assertEqual(self.backend.twist,ZERO)

    def test_wrong_session_does_not_consume_or_select(self):
        packet=self.packet(action='select-arm',extra={'session':'old-session'})
        with self.assertRaises(ValueError): self.c.accept(packet,self.now)
        self.assertIsNone(self.c.mode)
        self.assertEqual(self.dog.last_id,0)

    def test_real_command_gate_discards_old_plan_and_waits_stop_ack(self):
        self.backend=GateBackend()
        self.c.backend=self.backend
        self.select('ARM')
        self.send([0.,1.,0.,0.])
        gate=self.backend.gate
        job=gate.plan_job(self.now)
        self.assertIsNotNone(job)
        self.assertTrue(gate.accept_plan(job,(.001,)*6,self.now))
        wire=[]
        def send(frame):
            wire.append(frame)
            return len(frame)
        self.assertEqual(gate.transmit(self.now,send),'motion')
        old_job=gate.plan_job(self.now+.001)
        self.send(action='select-dog')
        if old_job is not None:
            self.assertFalse(gate.accept_plan(old_job,(.002,)*6,self.now))
        self.send()
        self.assertIsNotNone(self.c.pending_mode)
        self.assertEqual(gate.transmit(self.now,send),'stop')
        self.assertEqual(wire[-1],STOP_FRAME)
        self.assertTrue(gate.receive_stop_reply({'command':'set_arm_stop','arm_stop':True},self.now))
        self.send()
        self.assertIsNone(self.c.pending_mode)
        self.assertTrue(self.c._active())
        self.assertEqual(self.c.mode,'DOG')
        self.assertFalse(self.backend.simulation)


if __name__=='__main__':
    unittest.main()
