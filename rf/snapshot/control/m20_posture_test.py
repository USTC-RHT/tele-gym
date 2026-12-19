#!/usr/bin/env python3
"""Supervised ONE-SHOT M20 stand/lie-down commissioning. Default: CHECK ONLY.

No UDP/G20 input, walking, gait/mode changes, automatic retry or soft emergency
stop. Does not promote g20_probe_v1 preview requests into hardware commands.
Operator must keep the hardware emergency stop accessible. Losing this process
does NOT undo an accepted posture command. --execute requires --confirm-site-safe.
Protocol source: saved motion/basic_server docs, section 4.2 (Type 2 / Cmd 22).
"""
import argparse
import datetime
import fcntl
import json
import math
import socket
import sys
import time
from m20_control_lease import controller_lease

from m20_status import Frames, HEADER, MAGIC, heartbeat

ACTIONS = {"stand": (1, (0, 3, 4), 17), "lie-down": (4, (17,), 4)}
# Site-approved commissioning tolerance after observed static LinearX bias.
# Shared by posture preflight and trial stop confirmation. Posture completion
# uses target pose stability; biased velocity estimates are diagnostic only.
# Not a manufacturer limit or an automatic zero-offset subtraction.
STATIONARY_LINEAR_X_LIMIT = .03


def posture_frame(action, seq):
    if action not in ACTIONS or type(seq) is not int or not 0 <= seq <= 65535:
        raise ValueError("only stand/lie-down and a valid frame ID are allowed")
    body = json.dumps({"PatrolDevice": {
        "Type": 2, "Command": 22,
        "Time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Items": {"MotionParam": ACTIONS[action][0]}}}, separators=(",", ":")).encode()
    return HEADER.pack(MAGIC, len(body), seq, 1) + body


class IdentifiedFrames:
    """Preserve frame IDs for exact acknowledgement matching."""
    def __init__(self):
        self.buffer = b""

    def feed(self, data):
        self.buffer += data
        packets = []
        while len(self.buffer) >= HEADER.size:
            magic, size, seq, fmt = HEADER.unpack_from(self.buffer)
            if magic != MAGIC or not size or fmt != 1:
                raise ValueError("invalid AOS frame")
            length = HEADER.size+size
            if len(self.buffer) < length:
                break
            packet = Frames().feed(self.buffer[:length])[0]
            self.buffer = self.buffer[length:]
            packets.append((seq, packet))
        return packets


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


class PostureCheck:
    def __init__(self, action):
        if action not in ACTIONS:
            raise ValueError("unsupported action")
        self.action = action
        self.reports = {}
        self.still_since = None
        self.sent_at = None
        self.command_id = None
        self.ack = False
        self.target_seen = False

    def observe(self, seq, packet, now):
        kind, cmd, items = packet["Type"], packet["Command"], packet["Items"]
        if kind == 1002 and cmd in (3, 4, 5, 6):
            self.reports[cmd] = (now, items)
        if kind == 2 and cmd == 22:
            if self.command_id is None or seq != self.command_id:
                raise ValueError("unexpected posture acknowledgement; outcome uncertain")
            if type(items.get("ErrorCode")) is not int or items["ErrorCode"] != 0:
                raise ValueError("AOS rejected posture request: {}".format(items))
            self.ack = True
        if self.sent_at is not None and kind == 1002 and cmd == 6:
            state = items.get("BasicStatus", {}).get("MotionState")
            if type(state) is int and state == ACTIONS[self.action][2]:
                self.target_seen = True

    def resting_base_reported(self):
        """Site-observed cold-boot state 0 needs pose evidence, not an alias for 4.

        Callers also require fresh/error-free reports and explicit operator
        confirmation before mode selection or a wake request.
        """
        basic = self.reports.get(6, (0, {}))[1].get("BasicStatus", {})
        state = basic.get("MotionState")
        if type(state) is not int:
            return False
        if state == 4:
            return True
        if state != 0:
            return False
        motion = self.reports.get(4, (0, {}))[1].get("MotionStatus", {})
        height, roll, pitch = (motion.get(k) for k in ("Height", "Roll", "Pitch"))
        return (all(finite(v) for v in (height, roll, pitch)) and .04 <= height <= .15
                and abs(roll) < .20 and abs(pitch) < .20)

    def freshness_blocker(self, now):
        for cmd, limit in ((3, 1.5), (4, .3), (5, 1.5), (6, 1.0)):
            if cmd not in self.reports or not 0 <= now-self.reports[cmd][0] <= limit:
                return "missing/stale AOS report {}".format(cmd)
        return None

    @staticmethod
    def _is_lidar_source_warning(item):
        return (isinstance(item, dict) and type(item.get("errorCode")) is int and
                item["errorCode"] == 0x8402 and type(item.get("component")) is int and
                item["component"] >= 0)

    def observation_warnings(self, now, require_fresh=True):
        """One SDK warning is nonblocking in explicitly reported manual mode.

        SDK LidarDataCollectionLostSource is MinorWarning. This explicit
        exception never grants navigation/assisted operation or hides unknown
        errors, and requires current mode evidence rather than cached intent.
        """
        if not finite(now):
            return []
        at, items = self.reports.get(6, (None, {}))
        basic = items.get("BasicStatus", {})
        if (not finite(at) or now-at < 0 or require_fresh and now-at > 1. or
                type(basic.get("ControlUsageMode")) is not int or basic["ControlUsageMode"] != 0):
            return []
        errors = self.reports.get(3, (None, {}))[1].get("ErrorList")
        if not isinstance(errors, list):
            return []
        return [dict(item, description="雷达数据采集丢失数据源", policy="manual_warning_only")
                for item in errors if self._is_lidar_source_warning(item)]

    def reported_health_blocker(self, now=None, allow_sleeping_lying=False,
                                allow_stale_mode_for_observation=False):
        """Check reported faults independently of freshness during an observation gap."""
        errors = self.reports.get(3, (0, {}))[1].get("ErrorList")
        if isinstance(errors, list):
            # An already-sent posture can keep observing through a brief mode
            # report gap. This grants no motion or confirmation on stale data;
            # common_blocker always requires fresh reports before any action.
            warnings = self.observation_warnings(now, require_fresh=not allow_stale_mode_for_observation)
            if warnings:
                errors = [item for item in errors if not self._is_lidar_source_warning(item)]
        if errors not in ([], {}):
            # SDK RobotErrorEnum.LowBatteryWarning (0x8102). Explain the
            # existing blocker; this does not bypass or downgrade any report.
            if isinstance(errors, list) and any(isinstance(item, dict) and
                    item.get("errorCode") == 0x8102 for item in errors):
                batteries = self.reports.get(5, (0, {}))[1].get("BatteryStatus", {})
                levels = [batteries.get(key) for key in ("BatteryLevelLeft", "BatteryLevelRight")]
                left, right = ["{}%".format(v) if finite(v) else "未知" for v in levels]
                return ("机器狗低电量预警（33026）：左电池{}，右电池{}；"
                        "请充电或更换电池后再确认。AOS报告：{}".format(left, right, errors))
            if isinstance(errors, list) and any(isinstance(item, dict) and
                    item.get("errorCode") == 0x8402 for item in errors):
                # RobotSDK RobotErrorEnum.LidarDataCollectionLostSource.
                # Decode the concrete cause without implicitly bypassing it.
                return "雷达数据采集丢失数据源（33794）；AOS报告：{}".format(errors)
            return "AOS errors present or error list missing: {}".format(errors)
        basic = self.reports.get(6, (0, {}))[1].get("BasicStatus", {})
        for key in ("HES", "Charge", "Sleep"):
            if (key == "Sleep" and allow_sleeping_lying and self.resting_base_reported()
                    and type(basic.get(key)) is int and basic[key] == 1):
                # Arm operation, mode selection and an explicit wake preflight
                # may accept a resting base. Posture/walking still require Sleep=0.
                continue
            if type(basic.get(key)) is not int or basic[key] != 0:
                return "{} must be reported as 0".format(key)
        batteries = self.reports.get(5, (0, {}))[1].get("BatteryStatus", {})
        if not isinstance(batteries, dict):
            return "机器狗电池状态缺失"
        sides = ("Left", "Right")
        power_mode = basic.get("PowerManagement")
        if type(power_mode) is int and power_mode == 1:
            powered = []
            for side in sides:
                voltage = batteries.get("Voltage"+side)
                level = batteries.get("BatteryLevel"+side)
                if not finite(voltage) or voltage < 0 or not finite(level):
                    return "单电池模式下电压或电量反馈无效："+side
                if voltage > 0:
                    powered.append(side)
                elif level != 0:
                    return "单电池模式下电压与电量反馈不一致："+side
            if len(powered) != 1:
                return "单电池模式需要恰好一侧报告供电电压"
            sides = powered
        for side in sides:
            key = "BatteryLevel"+side
            if not finite(batteries.get(key)) or not 20 <= batteries[key] <= 100:
                return "battery low/invalid: {}".format(key)
        return None

    def common_blocker(self, now, allow_sleeping_lying=False):
        return self.freshness_blocker(now) or self.reported_health_blocker(now, allow_sleeping_lying)

    def preflight(self, now, require_stationary=True):
        reason = self.common_blocker(now)
        basic = self.reports.get(6, (0, {}))[1].get("BasicStatus", {})
        motion = self.reports.get(4, (0, {}))[1].get("MotionStatus", {})
        if reason is None and (type(basic.get("MotionState")) is not int or
                               basic["MotionState"] not in ACTIONS[self.action][1]):
            reason = "state {} not allowed for {}".format(basic.get("MotionState"), self.action)
        # Conservative commissioning thresholds, not manufacturer's motion limits.
        for key, limit in (("LinearX", STATIONARY_LINEAR_X_LIMIT), ("LinearY", .02), ("OmegaZ", .03)):
            if not finite(motion.get(key)):
                reason = reason or "missing/nonfinite {}".format(key)
            elif require_stationary and abs(motion[key]) > limit:
                reason = reason or "{} abs={:.6f} > stationary limit={:.6f}".format(key, abs(motion[key]), limit)
        if reason:
            self.still_since = None
            return reason
        if self.still_since is None:
            self.still_since = now
        if now-self.still_since < 1.0:
            return ("waiting for 1s continuous fresh stationary feedback" if require_stationary else
                    "waiting for 1s continuous fresh feedback after onsite confirmation")
        return None

    def mark_sending(self, seq, now, require_stationary=True):
        if self.sent_at is not None:
            raise RuntimeError("posture command already attempted; NEVER retry automatically")
        reason = self.preflight(now, require_stationary=require_stationary)
        if reason:
            raise ValueError(reason)
        self.sent_at, self.command_id = now, seq

    def result(self, now):
        if self.sent_at is None:
            return "NOT_SENT"
        basic = self.reports.get(6, (0, {}))[1].get("BasicStatus", {})
        if (self.ack and self.target_seen and self.common_blocker(now) is None and
                basic.get("MotionState") == ACTIONS[self.action][2]):
            return "TARGET_OBSERVED"
        return "WAITING_OR_UNKNOWN"

    def snapshot(self, now):
        return {"action": self.action, "command_attempted": self.sent_at is not None,
                "ack_received": self.ack, "result": self.result(now),
                "reports": {str(k): {"age_s": round(now-at, 3), "items": items}
                            for k, (at, items) in self.reports.items()}}


def run(args):
    check = PostureCheck(args.action)
    print("ONE-SHOT POSTURE TEST; walking disabled; execute={}".format(args.execute), flush=True)
    seq, next_beat, last_print = 0, 0., 0.
    with socket.create_connection((args.host, args.port), timeout=2) as sock:
        sock.settimeout(.1)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        parser = IdentifiedFrames()
        started = time.monotonic()
        while True:
            now = time.monotonic()
            if now >= next_beat:
                sock.sendall(heartbeat(seq))
                seq = (seq+1) % 65536
                next_beat = now+0.8
            try:
                data = sock.recv(65536)
                if not data:
                    raise ConnectionError("AOS disconnected; do not retry posture automatically")
                for frame_id, packet in parser.feed(data):
                    check.observe(frame_id, packet, time.monotonic())
            except socket.timeout:
                pass
            now = time.monotonic()
            if check.sent_at is None:
                blocker = check.preflight(now)
                if now-last_print >= 1:
                    print(json.dumps({"preflight": blocker, **check.snapshot(now)}, ensure_ascii=False), flush=True)
                    last_print = now
                if blocker is None:
                    if not args.execute:
                        print("CHECK PASSED. NO POSTURE COMMAND SENT.", flush=True)
                        return 0
                    wire = posture_frame(args.action, seq)
                    print("PREPARING ONE SEND: {} frame_id={}".format(args.action, seq), flush=True)
                    # Recheck after potentially blocking stdout, before any physical action.
                    check.mark_sending(seq, time.monotonic())
                    sock.sendall(wire)
                    seq = (seq+1) % 65536
                elif now-started > 8:
                    raise RuntimeError("preflight blocked: "+blocker)
            else:
                if now-last_print >= .5:
                    print(json.dumps(check.snapshot(now), ensure_ascii=False), flush=True)
                    last_print = now
                if check.result(now) == "TARGET_OBSERVED":
                    print(json.dumps(check.snapshot(now), ensure_ascii=False), flush=True)
                    print("ACK + target state observed. Operator must confirm physical posture. NO walking sent.", flush=True)
                    return 0
                blocker = check.common_blocker(now)
                if blocker:
                    raise RuntimeError("post-send feedback unsafe/unknown: "+blocker)
                if now-check.sent_at > 15:
                    raise TimeoutError("target not confirmed within 15s; NO automatic retry")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=tuple(ACTIONS), required=True)
    parser.add_argument("--host", default="10.21.31.103")
    parser.add_argument("--port", type=int, default=30001)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-site-safe", action="store_true",
                        help="onsite operator ready, no other controllers, cable clearance, hardware stop accessible")
    args = parser.parse_args()
    if args.execute and not args.confirm_site_safe:
        parser.error("--execute requires --confirm-site-safe; default only reads feedback")
    if not 1 <= args.port <= 65535:
        parser.error("invalid port")
    try:
        # Local exclusivity only; does not claim to lock out manufacturer clients.
        with controller_lease():
            return run(args)
    except (OSError, ValueError, TypeError, RuntimeError, KeyboardInterrupt) as exc:
        print("STOPPED: {}. If send was attempted, outcome may be unknown. Inspect robot; no retry, no automatic lie-down or power-off.".format(exc), file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
