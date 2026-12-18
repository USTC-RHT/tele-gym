"""Output mapping and production v2 attach provenance; never a hardware exercise.

The standalone Controller commissioning test retains its own API; DualController
is only used for mapping/reattach checks and intentionally remains production v2.
"""
import math
from pathlib import Path
import unittest

from m20_continuous_teleop import ContinuousTeleop, velocity_frame
from m20_dual_control import DualController, PreviewArmBackend
from m20_posture_service import Controller
from m20_posture_test import IdentifiedFrames
from m20_stick_trial import StickTrial
from realman_teleop import ArmTeleop
from teleop_mapping import LEGACY_MAPPING, TeleopMapping, load_mapping
from test_m20_posture_service import fresh, input_packet


REAR = load_mapping(Path(__file__).resolve().parents[1] / "config/teleop-mapping/factory-rear-example.json")
OPERATOR = load_mapping(Path(__file__).resolve().parents[1] / "config/teleop-mapping/operator-arm-20261127-v2.json")


def packet(axes=(0.,) * 4, keys=()):
    return dict(valid=True, sample_age_ms=0, axes=list(axes), pressed=list(keys))


def armed_dog(mapping):
    dog = ContinuousTeleop(mapping=mapping)
    dog.receive(packet(), 10., 10.)
    dog.arm(10.)
    return dog


def armed_arm(mapping):
    arm = ArmTeleop(mapping=mapping)
    arm.receive(packet(), 10., 10.)
    arm.start(10.)
    return arm


class OutputMappingTests(unittest.TestCase):
    def test_operator_arm_directions_preserve_normal_left_horizontal_and_l1_left_vertical(self):
        # Exercise actual channels and modifier transitions, including yaw in
        # both modes. Compare to the previously deployed mapping, not constants
        # alone: no deadzone, speed, or acceleration change is requested.
        cases = ((0, 1, False, -1), (1, 0, False, 1), (2, 3, False, -1),
                 (5, 2, False, -1), (3, 0, True, -1), (4, 1, True, 1),
                 (5, 2, True, -1))
        for index, channel, modifier, sign in cases:
            for direction in (-1., 1.):
                with self.subTest(axis=index, modifier=modifier, direction=direction):
                    old, new = armed_arm(REAR), armed_arm(OPERATOR)
                    keys = ["L1"] if modifier else []
                    for arm in (old, new):
                        arm.receive(packet(keys=keys), 10.05, 10.05)
                        self.assertEqual(arm.tick(10.05), (0.,) * 6)
                    axes = [0.] * 4
                    axes[channel] = direction
                    for step in range(1, 7):
                        now = 10.05 + step * .05
                        for arm in (old, new):
                            arm.receive(packet(axes, keys), now, now)
                        before, after = old.tick(now), new.tick(now)
                        self.assertGreater(abs(before[index]), 0.)
                        self.assertEqual(after[index], sign * before[index])
                        self.assertTrue(all(v == 0. for i, v in enumerate(after) if i != index))
                        self.assertEqual(new.axes, tuple(axes))
                    new.receive(packet(keys=keys), now + .05, now + .05)
                    self.assertEqual(new.tick(now + .05), (0.,) * 6)

    def test_operator_profile_leaves_dog_and_unassigned_l1_right_vertical_unchanged(self):
        old, new = armed_dog(REAR), armed_dog(OPERATOR)
        for step, axes in enumerate(((1., -.7, .6, .3), (-.8, .5, -.4, -.3), (0.,) * 4), 1):
            now = 10. + step * .05
            for dog in (old, new):
                dog.receive(packet(axes), now, now)
            self.assertEqual(old.tick(now), new.tick(now))
        arm = armed_arm(OPERATOR)
        arm.receive(packet(keys=["L1"]), 10.05, 10.05)
        self.assertEqual(arm.tick(10.05), (0.,) * 6)
        arm.receive(packet((0., 0., 0., 1.), ["L1"]), 10.10, 10.10)
        self.assertEqual(arm.tick(10.10), (0.,) * 6)

    def test_dog_each_direction_final_packet_and_unmodified_input(self):
        for channel, axis, sign in ((1, "X", 1), (0, "Y", -1), (2, "Yaw", -1)):
            for direction in (-1., 1.):
                dog = armed_dog(REAR)
                axes = [0.] * 4
                axes[channel] = direction
                p = packet(axes)
                dog.receive(p, 10.05, 10.05)
                vector = dog.tick(10.05)
                frames = IdentifiedFrames().feed(velocity_frame(vector, 123))
                body = list(frames)[0][1]["Items"]
                self.assertGreater(body[axis] * direction * sign, 0.)
                for other in {"X", "Y", "Yaw"} - {axis}:
                    self.assertEqual(body[other], 0.)
                self.assertEqual(dog.axes, tuple(axes))
                self.assertEqual(p["axes"], axes)

    def test_dog_slew_norm_release_reversal_and_expiry_unchanged(self):
        old, new = armed_dog(LEGACY_MAPPING), armed_dog(REAR)
        sequence = [(1., 1., 1., 1.)] * 45 + [(-1., -1., -1., 0.)] * 4 + [(0.,) * 4]
        for step, axes in enumerate(sequence, 1):
            now = 10. + step * .05
            vectors = []
            for dog in (old, new):
                dog.receive(packet(axes), now, now)
                vectors.append(dog.tick(now))
            self.assertEqual(vectors[1], REAR.dog_vector(vectors[0]))
            self.assertLessEqual(math.hypot(*vectors[1][:2]), 1. + 1e-9)
        self.assertEqual(vectors[1], (0., 0., 0.))
        for dog in (old, new):
            self.assertEqual(dog.tick(now + .4), (0., 0., 0.))
            self.assertEqual(dog.phase, "STOPPING")

    def test_single_axis_commissioning_uses_same_direction(self):
        for axis, channel, sign in (("X", 1, 1), ("Y", 0, -1), ("Yaw", 2, -1)):
            dog = StickTrial(axis, mapping=REAR)
            dog.receive(packet(), 10., 10.)
            dog.arm(10.)
            axes = [0.] * 4
            axes[channel] = 1.
            dog.receive(packet(axes), 10.05, 10.05)
            self.assertGreater(dog.tick(10.05) * sign, 0.)
            dog.receive(packet(), 10.10, 10.10)
            self.assertEqual(dog.tick(10.10), 0.)

    def test_unreviewed_arm_remains_identical_in_both_modes(self):
        old, new = armed_arm(LEGACY_MAPPING), armed_arm(REAR)
        for i, (axes, keys) in enumerate([
                ([1.] * 4, []), ([0.] * 4, []), ([0.] * 4, ["L1"]),
                ([1.] * 4, ["L1"]), ([-1.] * 4, ["L1"]), ([0.] * 4, [])], 1):
            now = 10. + .05 * i
            for arm in (old, new):
                arm.receive(packet(axes, keys), now, now)
            self.assertEqual(old.tick(now), new.tick(now))
            self.assertEqual(new.axes, tuple(axes))

    def test_arm_each_configurable_axis_maps_in_normal_or_l1_mode(self):
        for index, channel, modifier in ((0, 1, False), (1, 0, False), (2, 3, False),
                                          (3, 0, True), (4, 1, True), (5, 2, False), (5, 2, True)):
            signs = [1] * 6
            signs[index] = -1
            mapping = TeleopMapping("test-one-axis", REAR.dog_signs, signs)
            arm = armed_arm(mapping)
            keys = ["L1"] if modifier else []
            arm.receive(packet(keys=keys), 10.05, 10.05)
            self.assertEqual(arm.tick(10.05), (0.,) * 6)
            axes = [0.] * 4
            axes[channel] = 1.
            arm.receive(packet(axes, keys), 10.10, 10.10)
            vector = arm.tick(10.10)
            self.assertLess(vector[index], 0.)
            self.assertTrue(all(v == 0. for i, v in enumerate(vector) if i != index))

    def test_service_binds_mapping_to_trial_status_and_arm_reconnect(self):
        dog = Controller(True, False, True, teleop_mapping=REAR)
        dog.attach()
        dog.connected = dog.trial_worker_ready = True
        fresh(dog, 10., 17, .55)
        dog.check.reports[6][1]["BasicStatus"].update(Gait=4097, ControlUsageMode=0)
        dog.accept(input_packet(dog, 10., dict(id=1, action="teleop-start")), 10.)
        self.assertEqual(dog.phase, "CHECKING")
        self.assertIs(dog.trial.mapping, REAR)
        self.assertEqual(dog.status(10.)["teleop_mapping"], REAR.snapshot())
        dual = DualController(dog, PreviewArmBackend())
        self.assertIs(dual.arm.mapping, REAR)
        dual.attach()
        self.assertIs(dual.arm.mapping, REAR)
        self.assertEqual(dual.arm.phase, "READY")
        self.assertIsNone(dual.mode)


if __name__ == "__main__":
    unittest.main()
