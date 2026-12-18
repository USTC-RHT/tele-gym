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

import numpy as np
import yaml
from scipy.spatial.transform import Rotation
from realman_speed import SPEED
from realman_tracking import (TrackingLeadLimited, CartesianDirectionBlocked,
                              PlanningDeadlineExpired, TARGET_LEAD, TRACKING_DIVERGENCE)


JOINTS = ["joint%d" % i for i in range(1, 7)]
# Feedback/initial seed tolerance only. All generated targets remain strictly
# inside the calibrated IK bounds; neither URDF nor controller limits change.
FEEDBACK_LIMIT_TOLERANCE = math.radians(1.)
# Intermediate choices avoid halving an otherwise nearly feasible step. Keep
# the slow profile unchanged and retain every original fallback scale.
STEP_SCALES = ((1., .75, .5, .375, .25, .1875, .125, .09375, .0625)
               if SPEED.name == "device" else (1., .5, .25, .125, .0625))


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
        i = int(outside[0])
        return ("J%d 当前 %.3f° 超出规划模型范围 [%.3f°, %.3f°] 加 1° 反馈容差；"
                "请先用原厂关节点动移回范围内，再开启遥控（不要调零）" %
                (i+1, math.degrees(q[i]), math.degrees(self.ik.lower[i]),
                 math.degrees(self.ik.upper[i])))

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
        for q in (measured, previous):
            blocker = self.position_blocker(q)
            if blocker:
                raise ValueError(blocker)
        if np.max(abs(previous-measured)) > TRACKING_DIVERGENCE:
            raise ValueError("previous command too far ahead of measured state")
        if np.max(abs(previous-measured)) > TARGET_LEAD:
            raise TrackingLeadLimited("previous target waiting for feedback")
        current_tcp = self.ik.fk(previous) @ self.tcp
        # No accumulated Cartesian goal: stop/restart seeds from measured joints.
        chosen = None
        lead_blocked = False
        scales = STEP_SCALES
        if SPEED.name == "device" and dt > .02:
            # A delayed retry may use more elapsed time, but must still try the
            # small targets that were feasible at the normal 20 ms interval.
            scales = sorted(set(scales) | {s*.02/dt for s in scales}, reverse=True)
        for scale in scales:
            self._deadline(deadline)
            desired = current_tcp.copy()
            desired[:3, 3] += twist[:3]*dt*scale
            desired[:3, :3] = rotation_matrix(twist[3:]*dt*scale) @ current_tcp[:3, :3]
            candidates = []
            for solution in self.ik.solutions(desired @ self.inverse_tcp, previous):
                self._deadline(deadline)
                # Test the exact millidegree values that the transport will encode.
                solution = self._vector(solution)
                if np.any(solution < self.ik.lower) or np.any(solution > self.ik.upper):
                    continue
                # Rounding an in-bounds solution can cross a fractional-millidegree
                # limit (e.g. 178.017986 -> 178.018). Select a representable value
                # inside the SAME limits, then recheck pose, speed and collision.
                units = np.clip(np.rint(np.degrees(solution)*1000),
                                np.ceil(np.degrees(self.ik.lower)*1000),
                                np.floor(np.degrees(self.ik.upper)*1000))
                q = np.radians(units/1000)
                if (np.any(q < self.ik.lower) or np.any(q > self.ik.upper) or
                        np.any(abs(q-previous) > self.joint_speed*dt+1e-10)):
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
