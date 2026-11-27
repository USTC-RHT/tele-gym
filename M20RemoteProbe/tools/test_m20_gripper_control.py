"""Only the new gripper/supervisor paths; fake feedback, no robot commands."""
import unittest

from m20_dual_control import PreviewArmBackend
import test_m20_dual_control as dual_tests
from test_m20_posture_service import input_packet
from realman_teleop import ZERO


class GripperBackend(PreviewArmBackend):
    simulation = False

    def __init__(self):
        super().__init__()
        self.grip = dict(available=True, ready=True, busy=False, state="IDLE", reason="ready")
        self.requests = []
        self.pending = False

    def gripper_snapshot(self, now):
        return dict(self.grip)

    def request_gripper(self, action, valid_until, now):
        self.requests.append((action, valid_until, now))
        self.pending = True
        self.grip.update(busy=True, ready=False, state="QUEUED")
        return True, "已排队"

    def cancel_gripper_pending(self):
        if self.pending:
            self.pending = False
            self.grip.update(busy=False, ready=True, state="REJECTED")


class GripperSupervisorTests(unittest.TestCase):
    send, select = dual_tests.DualTests.send, dual_tests.DualTests.select

    def setUp(self):
        dual_tests.DualTests.setUp(self)
        self.backend = GripperBackend()
        self.c.backend = self.backend

    def test_only_confirmed_arm_mode_accepts_one_shot(self):
        self.select("DOG")
        self.send(action="gripper-close")
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertFalse(self.backend.requests)
        self.assertIsNone(self.dog.job)
        self.select("ARM")
        status = self.send()
        self.assertTrue(status["can_gripper_open"])
        self.send(action="gripper-open")
        self.assertEqual(self.c.ack_phase, "STABLE")  # Receipt only, not completion.
        self.assertEqual(self.backend.requests[0][0], "gripper-open")
        self.assertEqual(self.c.status(self.now)["dual"]["gripper"]["state"], "QUEUED")
        packet = input_packet(self.dog, self.now)
        packet["request"] = dict(id=self.rid, action="gripper-open", mode="ARM", mode_epoch=self.c.mode_epoch)
        self.c.accept(packet, self.now)
        self.assertEqual(len(self.backend.requests), 1)

    def test_stale_mode_epoch_rejected(self):
        self.select("ARM")
        self.send(action="gripper-close", request_extra=dict(mode_epoch=self.c.mode_epoch-1))
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertFalse(self.backend.requests)

    def test_deflected_stick_cannot_issue_gripper_command(self):
        self.select("ARM")
        self.send([0., .8, 0., 0.], action="gripper-close")
        self.assertEqual(self.c.ack_phase, "REJECTED")
        self.assertFalse(self.backend.requests)

    def test_busy_gripper_pauses_arm_without_forcing_stopped_confirmation(self):
        self.select("ARM")
        self.send(action="teleop-start")
        self.send(action="gripper-close")
        self.backend.pending = False  # Already sent: STOP must not release it.
        self.backend.grip.update(state="EXECUTING")
        status = self.send([0., 1., 0., 0.])
        self.assertEqual(self.c.arm.phase, "ACTIVE")
        self.assertEqual(self.backend.twist, ZERO)
        self.assertFalse(status["can_confirm_stopped"])
        self.backend.grip.update(ready=True, busy=False, state="SUCCEEDED")
        self.send([0., 1., 0., 0.])
        self.assertEqual(self.backend.twist, ZERO)
        self.send()
        self.send([0., 1., 0., 0.])
        self.assertGreater(self.backend.twist[0], 0.)

    def test_stop_cancels_unsent_command_and_does_not_open_sent_gripper(self):
        self.select("ARM")
        self.send(action="gripper-close")
        self.send(action="teleop-stop")
        self.assertFalse(self.backend.pending)
        self.assertEqual(len(self.backend.requests), 1)
        self.backend.grip.update(busy=True, ready=False, state="EXECUTING")
        self.send(action="teleop-stop")
        self.assertTrue(self.backend.grip["busy"])
        self.assertEqual(len(self.backend.requests), 1)

    def test_busy_gripper_blocks_mode_handoff(self):
        self.select("ARM")
        self.backend.grip.update(busy=True, ready=False, state="EXECUTING", reason="waiting")
        for _ in range(15): self.send(keys=["L1", "R1"])
        status = self.send()
        self.assertEqual(self.c.pending_mode, "DOG")
        self.assertFalse(status["can_confirm_stopped"])
        self.send(action="confirm-stopped")
        self.assertEqual(self.c.mode, "ARM")

    def test_offline_gripper_does_not_disable_existing_arm_control(self):
        self.backend.grip.update(ready=False, state="OFFLINE", reason="offline")
        self.select("ARM")
        status = self.send(action="teleop-start")
        self.assertFalse(status["can_gripper_open"])
        self.assertEqual(self.c.arm.phase, "ACTIVE")
        self.send([0., .5, 0., 0.])
        self.assertGreater(self.backend.twist[0], 0.)

    def test_initial_zero_state_only_permits_explicit_empty_initialization(self):
        self.backend.grip.update(ready=False, state="UNINITIALIZED", can_initialize=True)
        self.select("ARM")
        status = self.send()
        self.assertTrue(status["can_gripper_open"])
        self.assertFalse(status["can_gripper_close"])
        self.send(action="gripper-open")
        self.send(action="gripper-close")
        self.assertFalse(self.backend.requests)
        self.send(action="gripper-initialize")
        self.assertEqual(self.backend.requests[0][0], "gripper-initialize")


if __name__ == "__main__":
    unittest.main()
