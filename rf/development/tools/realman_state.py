"""Strict RML63 UDP feedback and bounded joint-command encoding (no I/O)."""
import json
import math
from dataclasses import dataclass
from typing import Optional

from g20_mode_switch import finite
from realman_tracking import TrackingLeadLimited, TARGET_LEAD


@dataclass(frozen=True)
class ArmFeedback:
    at: float
    joints: tuple
    enabled: tuple
    joint_errors: tuple
    system_errors: tuple
    # Optional fields follow the original five positional arguments. ``at``
    # remains the kernel receive time, not a controller acquisition timestamp.
    joint_speed_deg_s: Optional[tuple] = None
    joint_speed_raw: Optional[tuple] = None

    def blocker(self, now):
        if not finite(now) or not 0 <= now-self.at <= .15:
            return "机械臂 UDP 反馈过期"
        errors = ["J%d=%d" % (i+1, e) for i, e in enumerate(self.joint_errors) if e]
        if errors:
            return "机械臂关节错误："+", ".join(errors)
        if any(self.system_errors):
            return "机械臂系统错误："+str(self.system_errors)
        disabled = [str(i+1) for i, enabled in enumerate(self.enabled) if not enabled]
        if disabled:
            return "机械臂关节未使能："+", ".join(disabled)
        return None


def decode_feedback(packet, at):
    if not finite(at) or at < 0 or not isinstance(packet, dict) or packet.get("state") != "realtime_arm_joint_state":
        raise ValueError("unexpected arm feedback")
    state = packet.get("joint_status")
    if not isinstance(state, dict):
        raise ValueError("missing joint status")
    q, enabled, errors = (state.get(k) for k in ("joint_position", "joint_en_flag", "joint_err_code"))
    if not all(isinstance(a, list) and len(a) == 6 for a in (q, enabled, errors)):
        raise ValueError("expected six joints")
    if not all(type(v) is int and abs(v) <= 360000 for v in q):
        raise ValueError("invalid millidegree feedback")
    if not all(type(v) in (int, bool) and v in (0, 1) for v in enabled):
        raise ValueError("invalid joint enable flags")
    if not all(type(v) is int and 0 <= v <= 65535 for v in errors):
        raise ValueError("invalid joint errors")
    system = packet.get("err")
    if not isinstance(system, list) or not system or not all(type(v) is int and 0 <= v <= 65535 for v in system):
        raise ValueError("invalid system errors")
    speed_raw = speed_deg_s = None
    if 'joint_speed' in state:
        speed = state['joint_speed']
        if not isinstance(speed, list) or len(speed) != 6 or not all(type(v) is int for v in speed):
            raise ValueError("expected six integer joint speeds")
        speed_raw = tuple(speed)
        # RML63III / third-generation JSON UDP reports 0.01 degree/second.
        # Do not substitute the fourth-generation RPM conversion or infer
        # speed from the spacing of UDP arrivals. Missing speed is unknown.
        try:
            speed_deg_s = tuple(v/100. for v in speed_raw)
        except OverflowError as exc:
            raise ValueError("invalid joint speed magnitude") from exc
        if not all(math.isfinite(v) for v in speed_deg_s):
            raise ValueError("invalid joint speed magnitude")
    return ArmFeedback(at, tuple(math.radians(v/1000.) for v in q),
                       tuple(bool(v) for v in enabled), tuple(errors), tuple(system),
                       joint_speed_deg_s=speed_deg_s, joint_speed_raw=speed_raw)


def joint_frame(target, measured, previous, dt):
    """Last-mile guards are independent of the planner. radians -> 0.001 degree.

    These are application bounds, not vendor maximum speeds. The selected
    profile's finite target lead is checked again on every actual write.
    """
    if not finite(dt) or not 0 < dt <= .05:
        raise ValueError("invalid command interval")
    for values in (target, measured, previous):
        if not isinstance(values, (tuple, list)) or len(values) != 6 or not all(finite(v) and abs(v) <= 2*math.pi for v in values):
            raise ValueError("invalid joint target")
    encoded = [round(math.degrees(v)*1000) for v in target]
    actual = [math.radians(v/1000.) for v in encoded]
    if max(abs(a-b) for a, b in zip(actual, measured)) > TARGET_LEAD:
        raise TrackingLeadLimited("target too far ahead of feedback")
    from realman_speed import SPEED, STREAM_COMMAND
    if max(abs(a-b) for a, b in zip(actual, previous)) > SPEED.joint*dt+1e-10:
        raise ValueError("joint target rate exceeded")
    if STREAM_COMMAND == "movej_follow":
        payload = dict(command="movej_follow", joint=encoded)
    elif STREAM_COMMAND == 'movej_canfd':
        # Preserve the legacy frame byte-for-byte when the optional startup
        # selection is absent. No high-follow/velocity mode is enabled here.
        payload = dict(command="movej_canfd", joint=encoded,
                       follow=False, trajectory_mode=0, radio=0)
    else:
        raise ValueError('joint encoder cannot encode a Cartesian follow command')
    return (json.dumps(payload, separators=(",", ":"))+"\r\n").encode()
