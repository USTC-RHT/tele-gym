"""One immutable startup profile shared by mapping, planning and transmission.

These are application limits, not manufacturer maximum speeds. Changing the
environment of an already-running process cannot change its imported profile.
"""
import os
import math
import json
import socket
from dataclasses import dataclass


@dataclass(frozen=True)
class ArmSpeed:
    name: str
    linear: float
    angular: float
    joint: float
    linear_guard: float
    angular_guard: float


PROFILES = {
    "slow": ArmSpeed("slow", .03, .12, .15, .05, .2),
    # Read from this RML63 on 2026-11-07; the frozen URDF caps each joint at 1.
    # Revalidated against the controller before every live connection.
    "device": ArmSpeed("device", .25, .60, 1., .25, .60),
}
PROFILE_NAME = os.environ.get("M20_ARM_SPEED_PROFILE", "slow")
if PROFILE_NAME not in PROFILES:
    raise ValueError("M20_ARM_SPEED_PROFILE must be slow or device")
SPEED = PROFILES[PROFILE_NAME]
STREAM_COMMAND = os.environ.get("M20_ARM_STREAM_COMMAND", "movej_canfd")
if STREAM_COMMAND not in ("movej_canfd", "movej_follow", "movep_follow"):
    raise ValueError("M20_ARM_STREAM_COMMAND must be movej_canfd, movej_follow or movep_follow")


def validate_stream_firmware(reply):
    """Allow controller-planned following only on the reviewed arm/firmware.

    This identity check is not a claim of measured follow latency, physical
    velocity, or controller-side stopping on a broken network connection.
    """
    if not isinstance(reply, dict):
        raise ValueError("invalid stream firmware response")
    ctrl, plan = reply.get("ctrl_info"), reply.get("plan_info")
    if (reply.get("Product_version") != "RML63III-6FB" or
            not isinstance(ctrl, dict) or not isinstance(plan, dict) or
            ctrl.get("version") != "V1.7.5" or plan.get("version") != "V1.7.5"):
        raise ValueError("controller follow requires reviewed RML63III-6FB ctrl/plan V1.7.5")
    return dict(product=reply["Product_version"], controller_version=ctrl["version"],
                planner_version=plan["version"], stream_command=STREAM_COMMAND)


def verify_stream_firmware(bind, peer):
    """Read-only preconnection check; legacy CANFD creates no extra socket."""
    if STREAM_COMMAND == "movej_canfd":
        return None
    with socket.socket() as connection:
        connection.settimeout(3.)
        connection.bind((bind, 0))
        connection.connect((peer, 8080))
        with connection.makefile("rb") as reader:
            connection.sendall(b'{"command":"get_arm_software_info"}\r\n')
            raw = reader.readline(4097)
            if len(raw) > 4096 or not raw.endswith(b"\n"):
                raise ValueError("invalid stream firmware query response")
            reply = json.loads(raw)
            if (not isinstance(reply, dict) or
                    not (reply.get("command") in ("arm_software_info", "get_arm_software_info") or
                         reply.get("state") == "arm_software_info")):
                raise ValueError("unexpected stream firmware query response")
    result = validate_stream_firmware(reply)
    print(json.dumps(dict(event="arm_stream_verified", **result)), flush=True)
    return result


def validate_device_limits(replies):
    """Reject changed/lower limits; do not alter controller configuration."""
    line = replies["get_arm_max_line_speed"].get("arm_line_speed")
    angular = replies["get_arm_max_angular_speed"].get("arm_angular_speed")
    joints = replies["get_joint_max_speed"].get("joint_speed")
    if (type(line) is not int or line <= 0 or line/1000 < SPEED.linear or
            type(angular) is not int or angular <= 0 or angular/1000 < SPEED.angular or
            not isinstance(joints, list) or len(joints) != 6 or
            any(type(v) is not int or v <= 0 or v/1000*2*math.pi/60 < SPEED.joint for v in joints)):
        raise ValueError("controller speed limits are invalid or below selected profile")


def verify_device_limits(bind, peer):
    if SPEED.name != "device":
        return
    replies = {}
    with socket.socket() as connection:
        connection.settimeout(3.)
        connection.bind((bind, 0))
        connection.connect((peer, 8080))
        with connection.makefile("rb") as reader:
            for command, state in (("get_arm_max_line_speed", "arm_max_line_speed"),
                    ("get_arm_max_angular_speed", "arm_max_angular_speed"),
                    ("get_joint_max_speed", "joint_max_speed")):
                connection.sendall((json.dumps({"command": command})+"\r\n").encode())
                raw = reader.readline(4097)
                if len(raw) > 4096 or not raw.endswith(b"\n"):
                    raise ValueError("invalid speed query response")
                reply = json.loads(raw)
                if not isinstance(reply, dict) or not (reply.get("state") == state or reply.get("command") == command):
                    raise ValueError("unexpected speed query response")
                replies[command] = reply
    validate_device_limits(replies)
    print(json.dumps(dict(event="arm_speed_verified", profile=SPEED.name,
        linear_m_s=SPEED.linear, angular_rad_s=SPEED.angular,
        joint_rad_s=SPEED.joint, controller=replies)), flush=True)
