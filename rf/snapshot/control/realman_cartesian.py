"""Calibrated incremental TCP planning. This module has no robot transport.

Twists are [vx, vy, vz, wx, wy, wz] in the arm base frame. Rotation is
about the configured tool centre, not the flange. Collision checking is a
required callback; a caller must not substitute a permissive callback in live use.
"""
import hashlib
import math
from pathlib import Path
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from itertools import islice

import numpy as np
import yaml
from scipy.spatial.transform import Rotation
from realman_speed import SPEED
from realman_joint_limits import (FEEDBACK_QUANTIZATION_RAD, feedback_inside,
                                  command_bounds, validate_follow_target)
from realman_tracking import (TrackingLeadLimited, CartesianDirectionBlocked,
                              PlanningDeadlineExpired, TARGET_LEAD, TRACKING_DIVERGENCE)


JOINTS = ["joint%d" % i for i in range(1, 7)]
# Feedback/initial seed tolerance only. All generated targets remain strictly
# inside the calibrated IK bounds; neither URDF nor controller limits change.
FEEDBACK_LIMIT_TOLERANCE = math.radians(1.)
MAX_IK_CANDIDATES_PER_SCALE = 64
# Intermediate choices avoid halving an otherwise nearly feasible step. Keep
# the slow profile unchanged and retain every original fallback scale.
STEP_SCALES = ((1., .75, .5, .375, .25, .1875, .125, .09375, .0625)
               if SPEED.name == "device" else (1., .5, .25, .125, .0625))


class JointLimitRecoveryRequired(CartesianDirectionBlocked):
    """Feedback is readable, but Cartesian motion needs strict-range recovery."""


def rotation_matrix(vector):
    rotation = Rotation.from_rotvec(vector)
    return rotation.as_matrix() if hasattr(rotation, "as_matrix") else rotation.as_dcm()


def rotation_error(a, b):
    matrix = a.T @ b
    make = getattr(Rotation, "from_matrix", None) or Rotation.from_dcm
    return float(np.linalg.norm(make(matrix).as_rotvec()))


@dataclass(frozen=True)
class CartesianStep:
    joints: tuple
    scale: float
    tcp: tuple
    elapsed_s: float


class CartesianPlanner:
    def __init__(self, ik, tcp, collision_check, joint_speed=None, clock=time.monotonic):
        self.ik = ik
        bounds = [command_bounds(float(a), float(b)) for a, b in
                  zip(self._vector(ik.lower), self._vector(ik.upper))]
        self.command_lower, self.command_upper = np.asarray(bounds, float).T
        self.tcp = np.asarray(tcp, float)
        if (self.tcp.shape != (4, 4) or not np.isfinite(self.tcp).all() or
                not np.allclose(self.tcp[3], [0, 0, 0, 1], atol=1e-10) or
                not np.allclose(self.tcp[:3, :3].T @ self.tcp[:3, :3], np.eye(3), atol=1e-8) or
                abs(np.linalg.det(self.tcp[:3, :3])-1) > 1e-8):
            raise ValueError("invalid rigid flange-to-TCP transform")
        self.inverse_tcp = np.linalg.inv(self.tcp)
        self.collision_check = collision_check
        if not callable(collision_check):
            raise ValueError("collision checker is required")
        speeds = np.asarray(joint_speed if joint_speed is not None else [SPEED.joint]*6, float)
        if speeds.shape != (6,) or not np.isfinite(speeds).all() or np.any(speeds <= 0):
            raise ValueError("invalid joint speeds")
        self.joint_speed = np.minimum(speeds, SPEED.joint)
        self.clock = clock

    def _vector(self, value):
        q = np.asarray(value, float)
        if q.shape != (6,) or not np.isfinite(q).all():
            raise ValueError("expected six finite values")
        return q

    def _deadline(self, deadline):
        if not math.isfinite(deadline) or self.clock() >= deadline:
            raise PlanningDeadlineExpired("cartesian planning deadline expired")

    def _collision_states(self, joints):
        offsets = np.asarray(self.ik.offsets)
        # Deduplicate only a confirmed all-zero calibration. Even a tiny
        # nonzero offset retains both checks, including if addition rounds
        # to identical floats. Never approximate or cache collision results.
        if offsets.shape == (6,) and np.all(offsets == 0):
            return (joints,)
        return joints, joints+offsets

    def position_blocker(self, joints):
        q = self._vector(joints)
        outside = np.flatnonzero((q < self.ik.lower-FEEDBACK_LIMIT_TOLERANCE-1e-12) |
                                 (q > self.ik.upper+FEEDBACK_LIMIT_TOLERANCE+1e-12))
        if not len(outside):
            return None
        details = ["J%d 当前 %.3f°，模型范围 [%.3f°, %.3f°]" %
                   (i+1, math.degrees(q[i]), math.degrees(self.ik.lower[i]),
                    math.degrees(self.ik.upper[i])) for i in outside]
        return ("；".join(details) + "；以上关节超出模型范围加 1° 反馈容差；"
                "请先用原厂关节点动移回范围内，再开启遥控（不要调零）")

    def _limit_status(self, joints, feedback=False):
        q = self._vector(joints)
        violations = []
        rounding_only = []
        for i in range(6):
            low, high = float(self.ik.lower[i]), float(self.ik.upper[i])
            if q[i] < low or q[i] > high:
                below = bool(q[i] < low)
                excess = low-q[i] if below else q[i]-high
                item = dict(joint='J%d' % (i+1), index=i,
                    position_deg=math.degrees(q[i]), lower_deg=math.degrees(low),
                    upper_deg=math.degrees(high), violation_deg=math.degrees(excess),
                    direction='increase' if below else 'decrease')
                if feedback and feedback_inside(float(q[i]), low, high):
                    rounding_only.append(item)
                else:
                    violations.append(item)
        reason = None
        if violations:
            details = ['%s 当前 %.3f°，严格模型范围 [%.6f°, %.6f°]（%s %.6f°）' %
                       (item['joint'], item['position_deg'], item['lower_deg'], item['upper_deg'],
                        '低于下限' if item['direction'] == 'increase' else '高于上限',
                        item['violation_deg']) for item in violations]
            reason = '；'.join(details) + '；需要超限恢复后才能继续笛卡尔遥控'
        result = dict(inside_strict_bounds=not (violations or rounding_only), recovery_required=bool(violations),
                    joints=violations, reason=reason)
        if feedback:
            result.update(feedback_within_resolution=not violations,
                          feedback_tolerance_deg=math.degrees(FEEDBACK_QUANTIZATION_RAD),
                          quantization_only_joints=rounding_only)
        return result

    def strict_limit_status(self, joints):
        """Exact command/model bounds, without any feedback rounding tolerance."""
        return self._limit_status(joints)

    def strict_position_blocker(self, joints):
        return self.strict_limit_status(joints)['reason']

    def feedback_limit_status(self, joints):
        """Report raw positions while accounting for half a feedback millidegree.

        ``inside_strict_bounds`` remains the exact mathematical result. Only
        ``recovery_required`` and ``reason`` exclude reporting-precision overlap.
        """
        return self._limit_status(joints, feedback=True)

    def feedback_position_blocker(self, joints):
        return self.feedback_limit_status(joints)['reason']

    def feedback_seed(self, joints):
        """Make a bounded initial IK reference, never a motion command.

        Only an explicitly measured starting reference may use this function.
        The command gate keeps actual previous targets separate; their strict
        check in ``step`` is not relaxed. Raw measured joints remain untouched.
        """
        q = self._vector(joints)
        blocker = self.feedback_position_blocker(q)
        if blocker:
            raise JointLimitRecoveryRequired('实测关节：'+blocker)
        return tuple(float(v) for v in np.clip(q, self.ik.lower, self.ik.upper))

    def check_gripper_sweep(self, measured, deadline):
        """Check the full-opening tool envelope at the current arm position."""
        profile = getattr(self, 'model_profile', None)
        if profile is not None and profile.data['gripper']['collision_geometry'] == 'unknown':
            raise ValueError('replacement gripper mounting geometry is not modeled')
        return self.check_stationary_arm(measured, deadline)

    def check_stationary_arm(self, measured, deadline):
        """Check the currently loaded collision scope, without claiming a tool sweep.

        Legacy runtime includes the original full-opening envelope. Replacement
        flange runtime includes the arm body only; the caller records that scope.
        """
        q = self._vector(measured)
        blocker = self.position_blocker(q)
        if blocker:
            raise ValueError(blocker)
        for state in self._collision_states(q):
            self._deadline(deadline)
            if self.collision_check(tuple(float(value) for value in state)) is not True:
                raise ValueError("current modeled collision scope collides or model state invalid")
            self._deadline(deadline)
        return True

    def step(self, measured, previous, twist, dt, deadline):
        start = self.clock()
        self._deadline(deadline)
        measured, previous, twist = (self._vector(v) for v in (measured, previous, twist))
        if not math.isfinite(dt) or not 0 < dt <= .05:
            raise ValueError("invalid servo interval")
        if np.linalg.norm(twist[:3]) > SPEED.linear_guard+1e-9 or np.linalg.norm(twist[3:]) > SPEED.angular_guard+1e-9:
            raise ValueError("cartesian profile speed exceeded")
        for label, q, check in (('实测关节', measured, self.feedback_position_blocker),
                                ('上一关节目标', previous, self.strict_position_blocker)):
            blocker = check(q)
            if blocker:
                raise JointLimitRecoveryRequired(label+'：'+blocker)
        if np.max(abs(previous-measured)) > TRACKING_DIVERGENCE:
            raise ValueError("previous command too far ahead of measured state")
        if np.max(abs(previous-measured)) > TARGET_LEAD:
            raise TrackingLeadLimited("previous target waiting for feedback")
        current_tcp = self.ik.fk(previous) @ self.tcp
        # A measured/previous pair already on the same outer side may leave
        # the fixed command-margin band through genuine small inward IK steps.
        # Do not manufacture a large jump to the inner boundary by clipping.
        # All other axes retain the regular command envelope. The shared final
        # validator checks the encoded target's strictly inward direction.
        retreat = ((measured < self.command_lower) & (previous < self.command_lower) |
                   (measured > self.command_upper) & (previous > self.command_upper))
        quantization_lower = np.where(retreat, self.ik.lower, self.command_lower)
        quantization_upper = np.where(retreat, self.ik.upper, self.command_upper)
        validation_bounds = tuple(tuple(float(v) for v in values) for values in
            (self.ik.lower, self.ik.upper, self.command_lower, self.command_upper))
        measured_values, previous_values = (tuple(float(v) for v in values)
                                             for values in (measured, previous))
        # No accumulated Cartesian goal: stop/restart seeds from measured joints.
        chosen = None
        lead_blocked = False
        scales = STEP_SCALES
        if SPEED.name == "device" and dt > .02:
            # A delayed retry may use more elapsed time, but must still try the
            # small targets that were feasible at the normal 20 ms interval.
            scales = sorted(set(scales) | {s*.02/dt for s in scales}, reverse=True)
        # Use the original Cartesian fallback scales. Proximity alone does not
        # reduce speed; every candidate still has to satisfy the hard bounds.
        for scale in scales:
            self._deadline(deadline)
            desired = current_tcp.copy()
            desired[:3, 3] += twist[:3]*dt*scale
            desired[:3, :3] = rotation_matrix(twist[3:]*dt*scale) @ current_tcp[:3, :3]
            candidates = []
            for solution in islice(self.ik.solutions(desired @ self.inverse_tcp, previous),
                                   MAX_IK_CANDIDATES_PER_SCALE):
                self._deadline(deadline)
                # Test the exact millidegree values that the transport will encode.
                solution = self._vector(solution)
                if np.any(solution < self.ik.lower) or np.any(solution > self.ik.upper):
                    continue
                # Only an already model-valid IK solution reaches conversion.
                # On an axis leaving the margin band, round within the original
                # model and require real inward progress instead of snapping to
                # the command boundary. Every candidate still needs the desired
                # Cartesian pose, joint rate, target lead and full collision path.
                units = np.clip(np.rint(np.degrees(solution)*1000),
                                np.ceil(np.degrees(quantization_lower)*1000),
                                np.floor(np.degrees(quantization_upper)*1000))
                q = np.radians(units/1000)
                if (np.any(q < self.ik.lower) or np.any(q > self.ik.upper) or
                        np.any(abs(q-previous) > self.joint_speed*dt+1e-10)):
                    continue
                try:
                    validate_follow_target(tuple(float(v) for v in q), measured_values,
                                           previous_values, *validation_bounds)
                except ValueError:
                    continue
                if np.max(abs(q-previous)) < math.radians(.0005):
                    continue  # Do not report a quantized zero step as progress.
                achieved = self.ik.fk(q) @ self.tcp
                if (np.linalg.norm(achieved[:3, 3]-desired[:3, 3]) > .000025 or
                        rotation_error(achieved[:3, :3], desired[:3, :3]) > .0002):
                    continue
                if np.max(abs(q-measured)) > TARGET_LEAD:
                    lead_blocked = True
                    continue
                candidates.append((float(np.linalg.norm(q-previous)), q, achieved))
            if candidates:
                _, q, achieved = min(candidates, key=lambda entry: entry[0])
                chosen = q, achieved, scale
                break
        if chosen is None:
            if lead_blocked:
                raise TrackingLeadLimited("no step within measured joint target lead limit")
            raise CartesianDirectionBlocked("no bounded accurate Cartesian IK step")
        q, achieved, scale = chosen
        # Check the measured-to-target interval, not only the predicted segment.
        # Nominal and corrected configurations use the same frozen collision model.
        count = max(1, int(math.ceil(float(np.max(abs(q-measured)))/.003)))
        for fraction in np.linspace(0., 1., count+1):
            sample = measured+(q-measured)*fraction
            for state in self._collision_states(sample):
                self._deadline(deadline)
                if self.collision_check(tuple(float(v) for v in state)) is not True:
                    raise ValueError("collision or invalid model state")
                self._deadline(deadline)
        return CartesianStep(tuple(float(v) for v in q), scale,
                             tuple(tuple(float(v) for v in row) for row in achieved),
                             self.clock()-start)


def load_frozen_planner(project, collision_check, clock=time.monotonic):
    """Load the installed RML63 model only if it matches taught-point identity."""
    from realman_model_profile import configured_profile, load_profile_planner
    profile = configured_profile()
    if profile is not None:
        return load_profile_planner(project, profile, collision_check, clock)
    root = Path(project).resolve()
    grasp = root / "src/usr/fixed_grasp"
    description = root / "src/rml63_tools_description"
    files = dict(calibration_sha256=grasp/"config/runtime_kinematics.yaml",
                 mount_sha256=description/"config/measured_mount.yaml",
                 urdf_sha256=description/"urdf/fixed_runtime.urdf",
                 srdf_sha256=description/"config/rml63_with_gripper.srdf")
    identity = yaml.safe_load((grasp/"config/waypoints.yaml").read_text())["identity"]
    for key, path in files.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != identity[key]:
            raise ValueError("frozen model identity mismatch: "+key)
    if (identity["joint_names"] != JOINTS or identity["base_frame"] != "rml_base_link" or
            identity["flange_frame"] != "link6"):
        raise ValueError("unexpected joint order or frames")
    sys.path.insert(0, str(grasp/"scripts"))
    from kinematics_config import load_config
    from fast_ik import CalibratedIK
    xml = files["urdf_sha256"].read_text()
    config, chain, offsets, _ = load_config(str(files["calibration_sha256"]), xml)
    if config["base_frame"] != identity["base_frame"] or config["nominal_effector_frame"] != identity["flange_frame"]:
        raise ValueError("calibration frames disagree with taught model")
    nodes = {node.get("name"): node for node in ET.fromstring(xml).findall("joint")}
    limits = [nodes[name].find("limit") for name in JOINTS]
    bounds = [[float(node.get("lower")), float(node.get("upper"))] for node in limits]
    speeds = [float(node.get("velocity")) for node in limits]
    ik = CalibratedIK(chain, offsets, bounds)
    return CartesianPlanner(ik, identity["flange_tcp"], collision_check, speeds, clock)
