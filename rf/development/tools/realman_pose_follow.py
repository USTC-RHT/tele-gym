"""Bounded Cartesian targets for an isolated controller-IK experiment.

No IO, inverse kinematics, collision prediction, or mutable target accumulator.
The caller owns input leases, STOP, measured-joint monitoring, and FK locking.
The budgets below bound the requested flange pose, not controller joint motion
or the unknown path/IK branch selected by movep_follow.
"""
import json
import math
from dataclasses import dataclass
from numbers import Real
import time

from realman_speed import SPEED
from realman_tracking import TrackingLeadLimited, PlanningDeadlineExpired

PERIOD = .02
POSITION_LEAD = SPEED.linear * .1
ROTATION_LEAD = SPEED.angular * .1
POSITION_DIVERGENCE = POSITION_LEAD * 1.5
ROTATION_DIVERGENCE = ROTATION_LEAD * 1.5
# FK feedback is represented on the same wire grid. Reserve more than its
# rounding error (sqrt(3)/2 um and about 2 urad) inside the stated lead budget.
_POSITION_ROUNDING_RESERVE = .000002
_ROTATION_ROUNDING_RESERVE = .000004


def _finite(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


def _vector(value, count):
    try:
        result = tuple(value)
    except TypeError as exc:
        raise ValueError("expected finite vector") from exc
    if len(result) != count or not all(_finite(v) for v in result):
        raise ValueError("expected %d finite values" % count)
    return tuple(float(v) for v in result)


def _unit_quaternion(value):
    value = _vector(value, 4)
    length = math.hypot(*value)
    if not math.isfinite(length) or length < 1e-12:
        raise ValueError("invalid quaternion norm")
    return tuple(v / length for v in value)


def _multiply(a, b):
    w, x, y, z = a
    v, i, j, k = b
    return (w*v-x*i-y*j-z*k, w*i+x*v+y*k-z*j,
            w*j-x*k+y*v+z*i, w*k+x*j-y*i+z*v)


@dataclass(frozen=True)
class PoseTarget:
    """Exact seven JSON integers: position in um, unit quaternion wxyz * 1e6.

    quaternion decodes and normalizes only for geometric comparisons. The
    original encoded integers are sent unchanged, never re-quantized by IO.
    """
    encoded: tuple

    def __post_init__(self):
        if (not isinstance(self.encoded, tuple) or len(self.encoded) != 7 or
                any(type(v) is not int for v in self.encoded) or
                any(not -2147483648 <= v <= 2147483647 for v in self.encoded[:3]) or
                any(abs(v) > 1000000 for v in self.encoded[3:])):
            raise ValueError("invalid pose_quat integer representation")
        norm = math.hypot(*self.encoded[3:]) / 1e6
        if abs(norm - 1.) > .000002:
            raise ValueError("encoded quaternion is not unit length within rounding")

    @property
    def position(self):
        return tuple(v / 1e6 for v in self.encoded[:3])

    @property
    def quaternion(self):
        return _unit_quaternion(self.encoded[3:])

    @property
    def pose_quat(self):
        return self.encoded

    @property
    def matrix(self):
        w, x, y, z = self.quaternion
        a, b, c = self.position
        return ((1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w), a),
                (2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w), b),
                (2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y), c),
                (0., 0., 0., 1.))


def encode_pose(position, quaternion, reference=None):
    position = _vector(position, 3)
    if any(not math.isfinite(v*1e6) for v in position):
        raise ValueError("position cannot be represented on the wire")
    quaternion = _unit_quaternion(quaternion)
    if reference is not None:
        if not isinstance(reference, PoseTarget):
            raise ValueError("expected PoseTarget reference")
        reverse = sum(a*b for a, b in zip(quaternion, reference.quaternion)) < 0
    else:
        reverse = next((v < 0 for v in quaternion if abs(v) > 1e-15), False)
    if reverse:
        quaternion = tuple(-v for v in quaternion)
    encoded = tuple(round(v * 1e6) for v in position + quaternion)
    return PoseTarget(encoded)


def pose_from_matrix(matrix):
    try:
        rows = tuple(_vector(row, 4) for row in matrix)
    except TypeError as exc:
        raise ValueError("expected rigid 4x4 transform") from exc
    if len(rows) != 4 or any(abs(a-b) > 1e-9 for a, b in zip(rows[3], (0, 0, 0, 1))):
        raise ValueError("expected rigid 4x4 transform")
    r = tuple(row[:3] for row in rows[:3])
    for i in range(3):
        for j in range(3):
            if abs(sum(r[k][i]*r[k][j] for k in range(3)) - (1. if i == j else 0.)) > 1e-7:
                raise ValueError("FK rotation is not orthonormal")
    determinant = (r[0][0]*(r[1][1]*r[2][2]-r[1][2]*r[2][1]) -
                   r[0][1]*(r[1][0]*r[2][2]-r[1][2]*r[2][0]) +
                   r[0][2]*(r[1][0]*r[2][1]-r[1][1]*r[2][0]))
    if abs(determinant-1.) > 1e-7:
        raise ValueError("FK rotation is not proper")
    trace = r[0][0]+r[1][1]+r[2][2]
    if trace > 0:
        s = math.sqrt(trace+1.)*2
        q = (s/4, (r[2][1]-r[1][2])/s, (r[0][2]-r[2][0])/s, (r[1][0]-r[0][1])/s)
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.+r[0][0]-r[1][1]-r[2][2])*2
        q = ((r[2][1]-r[1][2])/s, s/4, (r[0][1]+r[1][0])/s, (r[0][2]+r[2][0])/s)
    elif r[1][1] > r[2][2]:
        s = math.sqrt(1.+r[1][1]-r[0][0]-r[2][2])*2
        q = ((r[0][2]-r[2][0])/s, (r[0][1]+r[1][0])/s, s/4, (r[1][2]+r[2][1])/s)
    else:
        s = math.sqrt(1.+r[2][2]-r[0][0]-r[1][1])*2
        q = ((r[1][0]-r[0][1])/s, (r[0][2]+r[2][0])/s, (r[1][2]+r[2][1])/s, s/4)
    return encode_pose(tuple(row[3] for row in rows[:3]), q)


def pose_from_fk(fk, joints):
    if not callable(fk):
        raise ValueError("FK callback is required")
    joints = _vector(joints, 6)
    if any(abs(v) > 2*math.pi for v in joints):
        raise ValueError("invalid measured joint angles")
    return pose_from_matrix(fk(joints))


def pose_error(a, b):
    """Separate translation norm (m) and shortest SO(3) angle (rad)."""
    if not isinstance(a, PoseTarget) or not isinstance(b, PoseTarget):
        raise ValueError("expected explicit PoseTarget objects")
    position = math.dist(a.position, b.position)
    w, x, y, z = a.quaternion
    relative = _multiply((w, -x, -y, -z), b.quaternion)
    angle = 2*math.atan2(math.hypot(*relative[1:]), abs(relative[0]))
    return position, angle


def _interval(dt):
    if not _finite(dt) or not 0 < dt <= .05:
        raise ValueError("invalid pose command interval")
    return min(float(dt), PERIOD)


def pose_frame(target, measured_pose, previous_pose, dt):
    """Validate the exact outgoing pose, with latest feedback at write time.

    This does NOT verify any controller IK solution, joint velocity or path.
    The measured FK rounding reserve is part of, never added to, the lead cap.
    """
    dt = _interval(dt)
    distance, angle = pose_error(target, measured_pose)
    if (distance > POSITION_LEAD-_POSITION_ROUNDING_RESERVE or
            angle > ROTATION_LEAD-_ROTATION_ROUNDING_RESERVE):
        raise TrackingLeadLimited("Cartesian pose target waiting for feedback")
    distance, angle = pose_error(target, previous_pose)
    if distance > SPEED.linear*dt+1e-12 or angle > SPEED.angular*dt+1e-12:
        raise ValueError("quantized Cartesian target rate exceeded")
    if sum(a*b for a, b in zip(target.quaternion, previous_pose.quaternion)) < 0:
        raise ValueError("quaternion hemisphere must stay continuous")
    return (json.dumps(dict(command="movep_follow", pose_quat=target.encoded),
                       separators=(",", ":"))+"\r\n").encode()


@dataclass(frozen=True)
class PoseStep:
    target: PoseTarget
    scale: float
    tcp: tuple
    elapsed_s: float


class PoseFollowPlanner:
    """Stateless base-frame twist integration; controller owns all inverse IK."""
    def __init__(self, fk, clock=time.monotonic):
        if not callable(fk) or not callable(clock):
            raise ValueError("FK and clock callbacks required")
        self.fk, self.clock = fk, clock

    def _deadline(self, deadline):
        if not _finite(deadline) or self.clock() >= deadline:
            raise PlanningDeadlineExpired("pose planning deadline expired")

    def step(self, measured_joints, previous_pose, twist, dt, deadline):
        start = self.clock()
        self._deadline(deadline)
        dt = _interval(dt)
        twist = _vector(twist, 6)
        linear, angular = math.hypot(*twist[:3]), math.hypot(*twist[3:])
        if linear > SPEED.linear+1e-12 or angular > SPEED.angular+1e-12:
            raise ValueError("Cartesian profile speed exceeded")
        if not any(twist):
            raise ValueError("neutral input requires STOP and measured-pose reseeding")
        measured = pose_from_fk(self.fk, measured_joints)
        self._deadline(deadline)
        previous = measured if previous_pose is None else previous_pose
        distance, angle = pose_error(previous, measured)
        if distance > POSITION_DIVERGENCE or angle > ROTATION_DIVERGENCE:
            raise ValueError("previous Cartesian target diverged from feedback")
        if distance > POSITION_LEAD or angle > ROTATION_LEAD:
            raise TrackingLeadLimited("previous Cartesian target waiting for feedback")
        for candidate_scale in (1., .75, .5, .25, .125, .0625):
            scale = candidate_scale
            for _ in range(8):
                self._deadline(deadline)
                position = tuple(p+v*dt*scale for p, v in zip(previous.position, twist[:3]))
                theta = angular*dt*scale
                delta = ((1., 0., 0., 0.) if angular == 0. else
                         (math.cos(theta/2),) + tuple(v/angular*math.sin(theta/2) for v in twist[3:]))
                # Left multiplication: angular velocity is expressed in base axes.
                target = encode_pose(position, _multiply(delta, previous.quaternion), previous)
                step_m, step_rad = pose_error(target, previous)
                if step_m < 1e-12 and step_rad < 1e-12:
                    break
                if step_m > SPEED.linear*dt+1e-12 or step_rad > SPEED.angular*dt+1e-12:
                    # Rounding can put a full-speed point just beyond its budget.
                    # Shorten the requested increment; never loosen the wire guard.
                    ratio = min(1., SPEED.linear*dt/step_m if step_m else 1.,
                                SPEED.angular*dt/step_rad if step_rad else 1.)
                    scale *= ratio*.9999
                    continue
                try:
                    pose_frame(target, measured, previous, dt)
                except TrackingLeadLimited:
                    break
                self._deadline(deadline)
                return PoseStep(target, scale, target.matrix, self.clock()-start)
        raise TrackingLeadLimited("no representable pose step fits the finite pose budget")
