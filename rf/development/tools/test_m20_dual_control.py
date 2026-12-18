"""Legacy v1 chord/manual-confirmation regression; v2 lives in test_touch_dual_control."""
import json
import threading
import unittest
from unittest.mock import patch

from m20_dual_control import LegacyDualController as DualController, PreviewArmBackend
from m20_posture_service import Controller, serve_connection
from m20_continuous_teleop import ContinuousTeleop
from realman_teleop import ZERO
from test_m20_posture_service import fresh, input_packet


class DualTests(unittest.TestCase):
    def test_dog_selection_can_clear_recovered_arm_fault_without_starting_motion(self):
        class Recovered(PreviewArmBackend):
            fault = 'transport recovered; awaiting confirmation'
            def snapshot(self, now):
                result = super().snapshot(now)
                result.update(ready=self.fault is None, fault=self.fault,
                    can_confirm_fault=self.fault is not None)
                return result
            def acknowledge_fault(self, now):
                self.fault = None
                return True
        self.c.backend = Recovered()
        self.select('DOG')
        self.assertIsNone(self.c.backend.fault)
        self.assertTrue(self.c.status(self.now)['can_teleop'])
        self.assertIsNone(self.dog.trial)
        self.assertIsNone(self.dog.job)

    def test_new_session_requests_transport_recovery_and_drops_old_mode(self):
        self.select('ARM')
        self.send(action='teleop-start')
        with patch.object(self.c.backend, 'request_reconnect', create=True) as reconnect:
            self.c.attach()
            reconnect.assert_called_once_with()
        self.assertIsNone(self.c.mode)
        self.assertIsNone(self.c.pending_mode)
        self.assertEqual(self.c.backend.twist, ZERO)
        self.assertNotEqual(self.c.arm.phase, 'ACTIVE')

    def setUp(self):
        self.dog = Controller(True, False, True)
        self.c = DualController(self.dog, PreviewArmBackend())
        self.c.attach()
        self.dog.connected = self.dog.trial_worker_ready = True
        self.now, self.rid = 10., 0
        self.basic_override = {}
        self.motion_override = {}
        self.c.tick(self.now)
        self.send()

    def send(self, axes=None, keys=None, action=None, request_extra=None):
        self.now += .05
        fresh(self.dog, self.now, 17, .55)
        self.dog.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        self.dog.check.reports[6][1]["BasicStatus"].update(self.basic_override)
        self.dog.check.reports[4][1]["MotionStatus"].update(self.motion_override)
        p = input_packet(self.dog, self.now)
        p.update(axes=axes or [0.]*4, pressed=keys or [])
        if action:
            self.rid += 1
            p["request"] = dict(id=self.rid, action=action, mode=self.c.mode, mode_epoch=self.c.mode_epoch)
            p["request"].update(request_extra or {})
        self.c.accept(p, self.now)
        self.c.tick(self.now)
        return self.c.status(self.now)

    def select(self, mode):
        keys = ["L2", "R2"] if mode == "ARM" else ["L1", "R1"]
        for _ in range(15): self.send(keys=keys)
        status = self.send()
        self.assertEqual(status["dual"]["pending_mode"], mode)
        self.assertFalse(status["can_teleop"])
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, mode)
        self.assertIsNone(self.c.pending_mode)
        self.send()

    def test_arm_mode_has_no_dog_posture_or_walking_commands(self):
        self.select("ARM")
        self.send(action="teleop-start")
        for _ in range(8): status = self.send([1.]*4)
        self.assertTrue(any(self.c.backend.twist))
        self.assertIsNone(self.dog.trial)
        self.assertFalse(status["can_stand"])
        self.assertFalse(status["can_lie"])
        self.send()
        self.send(action="lie-down")
        self.assertIsNone(self.dog.job)
        self.assertEqual(self.c.ack_phase, "REJECTED")

    def test_out_of_model_pose_blocks_arm_start_without_repeated_stopping(self):
        original = self.c.backend.snapshot
        def blocked(now):
            state = original(now)
            state['position_blocker'] = 'J3 当前角度超出规划模型范围'
            return state
        with patch.object(self.c.backend, 'snapshot', side_effect=blocked):
            self.select('ARM')
            state = self.send(action='teleop-start')
            self.assertFalse(state['can_teleop'])
            self.assertEqual(self.c.ack_phase, 'REJECTED')
            self.assertEqual(self.c.arm.phase, 'READY')
            self.assertIn('J3', state['dual']['arm']['reason'])
            self.assertFalse(state['can_confirm_stopped'])
            self.assertEqual(self.c.backend.twist, ZERO)
            # A stationary arm outside the Cartesian model does not block DOG selection.
            self.select('DOG')
            self.assertTrue(self.c.status(self.now)['can_teleop'])
        self.select('ARM')
        self.assertTrue(self.send()['can_teleop'])
        self.send(action='teleop-start')
        self.assertEqual(self.c.arm.phase, 'ACTIVE')

    def test_workspace_stop_keeps_active_but_needs_physical_recenter(self):
        self.select('ARM')
        self.send(action='teleop-start')
        self.send([0.,1.,0.,0.])
        original=self.c.backend.snapshot
        def blocked(now):
            state=original(now)
            state['motion_blocked']='当前方向无可行小步：请摇杆回中后换方向'
            return state
        with patch.object(self.c.backend,'snapshot',side_effect=blocked):
            status=self.send([0.,1.,0.,0.])
        self.assertEqual(self.c.arm.phase,'ACTIVE')
        self.assertFalse(status['can_confirm_stopped'])
        self.assertEqual(self.c.backend.twist,ZERO)
        # Opposite held input alone is insufficient: it must cross neutral.
        self.send([0.,-1.,0.,0.])
        self.assertEqual(self.c.backend.twist,ZERO)
        self.send()
        self.send([0.,-1.,0.,0.])
        self.assertLess(self.c.backend.twist[0],0.)

    def test_dog_request_uses_existing_controller(self):
        self.select("DOG")
        self.send(action="teleop-start")
        self.assertEqual(self.dog.phase, "CHECKING")
        self.assertIsInstance(self.dog.trial, ContinuousTeleop)
        self.assertEqual(self.c.arm.phase, "READY")
        self.assertEqual(self.c.backend.twist, ZERO)

    def test_first_chord_button_stops_arm_then_requires_handoff(self):
        self.select("ARM")
        self.send(action="teleop-start")
        self.send([0., 1., 0., 0.])
        self.send(keys=["R1"])
        self.assertEqual(self.c.arm.phase, "STOPPING")
        self.assertEqual(self.c.backend.twist, ZERO)
        self.select("DOG")
        self.assertIsNone(self.dog.trial)

    def test_l1_modifier_does_not_cancel_arm(self):
        self.select("ARM")
        self.send(action="teleop-start")
        self.send([1.]*4, ["L1"])
        self.assertEqual(self.c.backend.twist, ZERO)
        self.send(keys=["L1"])
        self.send([1.]*4, ["L1"])
        self.assertEqual(self.c.arm.phase, "ACTIVE")
        self.assertEqual(self.c.backend.twist[:3], (0.,)*3)
        self.assertTrue(any(self.c.backend.twist[3:]))
        self.send([1.]*4)
        self.assertEqual(self.c.backend.twist, ZERO)

    def test_stale_request_epoch_cannot_start_other_device(self):
        epoch = self.c.mode_epoch
        self.select("ARM")
        self.send(action="teleop-start", request_extra=dict(mode="DOG", mode_epoch=epoch))
        self.assertEqual(self.c.arm.phase, "READY")
        self.assertIsNone(self.dog.trial)
        self.assertEqual(self.c.ack_phase, "REJECTED")

    def test_disconnect_and_timeout_do_not_resume(self):
        self.select("ARM")
        self.send(action="teleop-start")
        self.send([1.]*4)
        self.c.tick(self.now+.4)
        self.assertEqual(self.c.backend.twist, ZERO)
        self.now += .4
        self.send()
        self.send([1.]*4)
        self.assertEqual(self.c.arm.phase, "STOPPING")
        self.c.detach(self.c.session)
        self.c.attach()
        self.assertIsNone(self.c.mode)
        self.assertEqual(self.c.backend.twist, ZERO)

    def test_backend_output_lease_expires_without_supervisor(self):
        backend = PreviewArmBackend()
        backend.submit((.01, 0., 0., 0., 0., 0.), 10.)
        self.assertFalse(backend.snapshot(9.9)["stop_complete"])
        self.assertEqual(backend.snapshot(10.1)["twist"], list(ZERO))

    def test_stalled_supervisor_invalidates_input_even_when_packets_arrive(self):
        self.select("DOG")
        self.send(action="teleop-start")
        self.dog.trial.arm(self.now)
        self.dog.phase = "TRIAL"
        self.now += .3
        p = input_packet(self.dog, self.now)
        p["axes"] = [0., 1., 0., 0.]
        self.c.accept(p, self.now)  # No supervisor tick.
        self.assertEqual(self.dog.trial.phase, "STOPPING")
        self.assertFalse(self.c.status(self.now)["can_teleop"])

    def test_stop_cancels_pending_switch(self):
        for _ in range(15): self.send(keys=["L2", "R2"])
        self.send()
        self.send(keys=["STOP"])
        self.assertIsNone(self.c.pending_mode)
        self.assertIsNone(self.c.mode)

    def test_invalid_sample_explains_cancel_and_invalidates_open_dialog(self):
        for _ in range(15): self.send(keys=["L2", "R2"])
        self.send()
        epoch = self.c.mode_epoch
        self.now += .05
        packet = input_packet(self.dog, self.now)
        packet["sample_age_ms"] = 170
        self.c.accept(packet, self.now)
        state = self.c.status(self.now)["dual"]
        self.assertIsNone(state["pending_mode"])
        self.assertEqual(state["switch_cancel_reason"], "invalid controller sample")
        self.assertEqual(state["cancel_diagnostics"]["sample_age_ms"], 170)
        self.assertGreater(state["mode_epoch"], epoch)
        self.send(action="confirm-stopped", request_extra=dict(mode_epoch=epoch))
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertIsNone(self.c.mode)

    def test_active_stop_preserves_first_input_diagnostics(self):
        self.select("ARM")
        self.send(action="teleop-start")
        self.send([0., .7, 0., 0.])
        self.now += .05
        packet = input_packet(self.dog, self.now)
        packet["sample_age_ms"] = 201
        self.c.accept(packet, self.now)
        self.assertEqual(self.c.arm.phase, "STOPPING")
        self.assertEqual(self.c.arm_stop_diagnostics["sample_age_ms"], 201)
        self.assertIn("已停止", self.c.reason)
        self.send()
        self.assertEqual(self.c.arm_stop_diagnostics["sample_age_ms"], 201)

    def test_pending_switch_survives_idle_fresh_samples_but_explains_disconnect(self):
        for _ in range(15): self.send(keys=["L2", "R2"])
        self.send()
        for _ in range(300): self.send()
        self.assertEqual(self.c.pending_mode, "ARM")
        self.c.tick(self.now+.4)
        state = self.c.status(self.now+.4)["dual"]
        self.assertIsNone(state["pending_mode"])
        self.assertEqual(state["switch_cancel_reason"], "input timeout")
        self.assertAlmostEqual(state["cancel_diagnostics"]["receive_age_ms"], 400)
        self.send()
        self.assertEqual(self.c.switch_cancel_reason, "input timeout")

    def test_pending_switch_survives_short_gap_without_confirm_permission(self):
        for _ in range(15): self.send(keys=["L2", "R2"])
        self.send()
        epoch = self.c.mode_epoch
        for _ in range(6):
            self.now += .05
            self.c.tick(self.now)
        self.assertEqual(self.c.pending_mode, "ARM")
        self.assertEqual(self.c.mode_epoch, epoch)
        self.assertFalse(self.c.status(self.now)["can_confirm_stopped"])
        self.assertIsNone(self.c.mode)
        self.assertFalse(any(self.c.backend.twist))
        self.send()
        self.assertTrue(self.c.status(self.now)["can_confirm_stopped"])
        self.assertIsNone(self.c.mode)
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, "ARM")
        self.assertEqual(self.c.arm.phase, "READY")

    def test_pending_switch_long_gap_still_cancels(self):
        for _ in range(15): self.send(keys=["L1", "R1"])
        self.send()
        for _ in range(17):
            self.now += .05
            self.c.tick(self.now)
        self.assertIsNone(self.c.pending_mode)
        self.assertEqual(self.c.switch_cancel_reason, "input timeout")

    def test_pending_old_ticket_does_not_confirm_or_refresh_grace(self):
        for _ in range(15): self.send(keys=["L2", "R2"])
        self.send()
        packet = input_packet(self.dog, self.now)
        packet["request"] = dict(id=1, action="confirm-stopped", mode=None, mode_epoch=self.c.mode_epoch)
        last_rx = self.c.gesture.last_rx
        for _ in range(6):
            self.now += .05
            self.c.tick(self.now)
        self.c.accept(packet, self.now)
        self.assertEqual(self.c.pending_mode, "ARM")
        self.assertIsNone(self.c.mode)
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertEqual(self.c.gesture.last_rx, last_rx)
        self.assertFalse(self.c.status(self.now)["can_confirm_stopped"])

    def test_old_app_rejected_before_session_attach(self):
        c = DualController(Controller(), PreviewArmBackend())
        class OldApp:
            def settimeout(self, value): pass
            def recv(self, size):
                return (json.dumps(dict(type="m20_posture_hello_v1", token="a"*64))+"\n").encode()
        with self.assertRaises(ValueError):
            serve_connection(OldApp(), c, "a"*64, threading.Event())
        self.assertIsNone(c.session)

    def test_dog_zero_must_be_sent_before_handoff_confirmation(self):
        self.select("DOG")
        self.send(action="teleop-start")
        self.dog.trial.arm(self.now)
        self.dog.phase = "TRIAL"
        for _ in range(15): self.send(keys=["L2", "R2"])
        status = self.send()
        self.assertFalse(status["can_confirm_stopped"])
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, "DOG")
        self.dog.trial.last_zero_sent_at = self.now
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, "ARM")
        self.assertEqual(self.dog.trial.phase, "DONE")

    def test_recoverable_arm_fault_requires_explicit_stopped_confirmation(self):
        self.select("ARM")
        self.c.arm.stop("fault")
        self.c.arm.phase = "STOPPING"
        class Recoverable(PreviewArmBackend):
            fault = "规划错误，已收到停止应答"
            acknowledgements = 0
            def snapshot(self, now):
                state = super().snapshot(now)
                state.update(ready=self.fault is None, fault=self.fault,
                             can_confirm_fault=self.fault is not None)
                return state
            def acknowledge_fault(self, now):
                self.acknowledgements += 1
                self.fault = None
                return True
        self.c.backend = Recoverable()
        self.send()
        self.assertEqual(self.c.backend.acknowledgements, 0)
        self.assertFalse(self.c.status(self.now)["can_teleop"])
        self.assertTrue(self.c.status(self.now)["can_confirm_stopped"])
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.backend.acknowledgements, 1)
        self.assertEqual(self.c.arm.phase, "READY")
        self.assertEqual(self.c.backend.twist, ZERO)

    def test_unknown_arm_stop_cannot_be_released_by_confirmation(self):
        self.select("ARM")
        class UnknownStop(PreviewArmBackend):
            def snapshot(self, now):
                state = super().snapshot(now)
                state.update(ready=False, fault="停止结果未知", stop_complete=False, can_confirm_fault=False)
                return state
        self.c.backend = UnknownStop()
        self.c.arm.phase = "STOPPING"
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertEqual(self.c.arm.phase, "STOPPING")

    def test_sleeping_lying_base_allows_arm_only_not_dog_motion(self):
        self.basic_override = dict(MotionState=4, Sleep=1)
        self.select("ARM")
        self.send(action="teleop-start")
        self.assertEqual(self.c.arm.phase, "ACTIVE")
        self.assertIsNone(self.dog.job)
        self.assertIn("Sleep", self.dog.check.common_blocker(self.now))
        for _ in range(15): self.send(keys=["L1", "R1"])
        status = self.send()
        self.assertEqual(self.c.pending_mode, "DOG")
        self.assertTrue(status["can_confirm_stopped"])
        status = self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, "DOG")
        self.assertTrue(status["can_wake"])
        self.assertFalse(status["can_stand"])
        self.assertFalse(status["can_teleop"])
        self.assertIsNone(self.dog.job)
        self.send(action="wake")
        self.assertEqual(self.dog.request_action, "wake")
        self.assertEqual(self.dog.phase, "CHECKING")
        self.assertEqual(self.c.backend.twist, ZERO)

    def test_cold_boot_resting_sleep_allows_selection_without_wake_or_motion(self):
        self.basic_override = dict(MotionState=0, Sleep=1)
        self.motion_override = dict(Height=.082, Roll=0., Pitch=0.)
        self.select('ARM')
        self.assertIsNone(self.dog.job)
        self.assertEqual(self.c.backend.twist, ZERO)
        self.assertTrue(self.c.status(self.now)['can_teleop'])
        self.select('DOG')
        status=self.c.status(self.now)
        self.assertTrue(status['can_wake'])
        self.assertFalse(status['can_stand'])
        self.assertFalse(status['can_teleop'])
        self.assertIsNone(self.dog.job)

    def test_cold_boot_state_zero_alone_cannot_unlock_confirmation(self):
        for bad in (dict(Height=.55),dict(Height=float('nan')),dict(Height=None),
                    dict(Roll=.3),dict(Pitch=-.3)):
            self.setUp()
            self.basic_override = dict(MotionState=0, Sleep=1)
            self.motion_override = dict(Height=.082, Roll=0., Pitch=0.)
            self.motion_override.update(bad)
            for _ in range(15):self.send(keys=['L2','R2'])
            status=self.send()
            self.assertEqual(self.c.pending_mode,'ARM')
            self.assertFalse(status['can_confirm_stopped'],bad)
            self.assertFalse(status['can_teleop'],bad)

    def test_wake_is_not_allowed_in_arm_or_unconfirmed_dog_mode(self):
        self.basic_override = dict(MotionState=4, Sleep=1)
        self.select("ARM")
        self.assertFalse(self.c.status(self.now)["can_wake"])
        self.send(action="wake")
        self.assertIsNone(self.dog.job)
        for _ in range(15): self.send(keys=["L1", "R1"])
        self.send()
        self.assertFalse(self.c.status(self.now)["can_wake"])
        self.send(action="wake")
        self.assertIsNone(self.dog.job)

    def test_sleep_allowance_does_not_bypass_emergency_charge_or_unknown_states(self):
        self.select("ARM")
        for override in (dict(MotionState=4, Sleep=1, HES=1),
                         dict(MotionState=4, Sleep=1, Charge=1),
                         dict(MotionState=17, Sleep=1),
                         dict(MotionState=3, Sleep=1),
                         dict(MotionState=4, Sleep=2)):
            self.basic_override = override
            status = self.send()
            self.assertFalse(status["can_teleop"], override)


if __name__ == "__main__":
    unittest.main()
