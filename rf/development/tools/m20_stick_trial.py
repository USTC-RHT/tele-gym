"""One explicitly selected X, Y or Yaw pulse. Never combined motion.
Ratios are NOT metres/second or radians/second.

No stand, gait, mode, joint-power-off or autonomous trajectory commands.
Pure state machine; the service owns the single UDP sender.
"""
import datetime
import json
import math

from m20_status import HEADER, MAGIC
from m20_posture_test import finite, STATIONARY_LINEAR_X_LIMIT
from teleop_mapping import LEGACY_MAPPING

CAP = .40
PULSE_SECONDS = 1.
SLEW_PER_SECOND = .10  # Unchanged: a 1s pulse cannot jump to the 40% ceiling.
AXIS_CAPS = {"X": CAP, "Y": .50, "Yaw": .50}
AXIS_SLEWS = {"X": SLEW_PER_SECOND, "Y": .50, "Yaw": .50}
PROFILE = "xyz-single-axis-v4-side-turn50"
TRIAL_ACTIONS = {"stick-test": "X", "stick-side": "Y", "stick-turn": "Yaw"}
AXES = {"X": (1, "左杆前后"), "Y": (0, "左杆左右侧移"), "Yaw": (2, "右杆左右转向")}


def axis_frame(value, seq, axis="X"):
    if axis not in AXES or not finite(value) or abs(value) > AXIS_CAPS[axis] or type(seq) is not int:
        raise ValueError("invalid bounded single-axis command")
    items = dict(X=0., Y=0., Z=0., Roll=0., Pitch=0., Yaw=0.)
    items[axis] = value
    body = json.dumps({"PatrolDevice": {
        "Type": 2, "Command": 21,
        "Time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        "Items": items}},
        separators=(",", ":")).encode()
    return HEADER.pack(MAGIC, len(body), seq % 65536, 1)+body


def blocker(check, now, stationary=False, velocity_limits=(.20, .08, .15)):
    # None disables ONLY moving-speed magnitude trips, never finite/fresh data
    # checks, posture/state guards or the stationary gate.
    speeds = velocity_limits if velocity_limits is not None else (None, None, None)
    reason = check.common_blocker(now)
    if reason:
        return reason
    basic = check.reports[6][1].get("BasicStatus", {})
    motion = check.reports[4][1].get("MotionStatus", {})
    for key, expected in (("MotionState", 17), ("ControlUsageMode", 0), ("Gait", 4097)):
        if type(basic.get(key)) is not int or basic[key] != expected:
            return "{} must equal {}".format(key, expected)
    for key, limit in (("Roll", .15), ("Pitch", .15),
                       ("LinearX", STATIONARY_LINEAR_X_LIMIT if stationary else speeds[0]),
                       ("LinearY", .02 if stationary else speeds[1]),
                       ("OmegaZ", .03 if stationary else speeds[2])):
        if not finite(motion.get(key)):
            return "missing/nonfinite " + key
        if limit is not None and abs(motion[key]) > limit:
            return "{} abs={:.6f} > limit={:.6f}".format(key, abs(motion[key]), limit)
    if not finite(motion.get("Height")) or not .30 <= motion["Height"] <= .65:
        return "standing height outside trial envelope"
    return None


class StickTrial:
    def __init__(self, axis="X", mapping=LEGACY_MAPPING):
        if axis not in AXES:
            raise ValueError("unsupported trial axis")
        self.axis = axis
        self.mapping = mapping
        self.output_sign = mapping.dog_signs[("X", "Y", "Yaw").index(axis)]
        self.cap = AXIS_CAPS[axis]
        self.slew_per_second = AXIS_SLEWS[axis]
        self.channel, self.label = AXES[axis]
        self.phase = "IDLE"
        self.reason = "未开放推杆；每次需现场点击单次试验"
        self.axes = (0.,)*4
        self.valid_until = -1.
        self.armed_at = self.started_at = self.stopped_at = None
        self.last_tick = None
        self.still_since = None
        self.stop_cause = None
        self.last_stop_blocker = None
        self.last_stop_blocker_at_s = None
        self.stop_wait_s = self.stop_still_s = 0.
        self.output = 0.
        self.peak_output = 0.
        self.direction = 0
        self.peak_x = self.peak_y = self.peak_yaw = 0.
        self.frames = self.nonzero_frames = 0

    @property
    def busy(self):
        return self.phase in ("ARMED", "ACTIVE", "STOPPING")

    def arm(self, now):
        # A new object is used for each explicit request; never rearm implicitly.
        if self.phase != "IDLE" or now > self.valid_until:
            raise ValueError("fresh neutral input required")
        if any(abs(v) > .12 for v in self.axes):
            raise ValueError("sticks not centered")
        self.phase, self.reason = "ARMED", "仅{}；20秒内推杆，单次最多1秒；无需R1".format(self.label)
        self.armed_at = self.last_tick = now

    def cancel(self, now, reason):
        if self.phase in ("ARMED", "ACTIVE"):
            self.phase, self.reason = "STOPPING", reason
            self.stop_cause = reason
            self.stopped_at, self.still_since = now, None
        self.output = 0.

    def receive(self, packet, now, ticket_at):
        age, axes = packet.get("sample_age_ms"), packet.get("axes")
        good = (packet.get("valid") is True and finite(age) and 0 <= age <= 150 and
                finite(ticket_at) and 0 <= now-ticket_at <= .25 and
                isinstance(axes, list) and len(axes) == 4 and
                all(finite(v) and abs(v) <= 1 for v in axes) and packet.get("pressed") == [])
        if not good:
            self.valid_until = -1.
            self.cancel(now, "输入失效/按键/链路延迟：已取消本次试验，不自动恢复")
            return
        self.axes = tuple(axes)
        # Bound input's lifetime from both receipt and server-issued challenge.
        self.valid_until = min(now+.20, ticket_at+.30)

    def tick(self, now, health=None, stationary=False, stationary_reason=None):
        dt = 0. if self.last_tick is None else now-self.last_tick
        self.last_tick = now
        if self.phase in ("ARMED", "ACTIVE"):
            if not 0 <= dt <= .15:
                self.cancel(now, "控制循环延迟，取消试验")
            elif health:
                self.cancel(now, "反馈保护："+health)
            elif now > self.valid_until:
                self.cancel(now, "输入心跳过期：发送零指令，不自动恢复")
            elif any(abs(self.axes[i]) > .12 for i in range(4) if i != self.channel):
                self.cancel(now, "本次仅允许{}；其他轴或斜推取消试验".format(self.label))
        if self.phase == "ARMED":
            if now-self.armed_at > 20:
                self.cancel(now, "未推杆，本次试验窗口结束；连接保持")
            elif abs(self.axes[self.channel]) > .12:
                self.phase, self.reason = "ACTIVE", "单次{}试验执行中".format(self.label)
                self.started_at = now
                self.direction = 1 if self.axes[self.channel] > 0 else -1
        if self.phase == "ACTIVE":
            y = self.axes[self.channel]
            if abs(y) <= .12 or y*self.direction < 0:
                self.cancel(now, "摇杆回中/换向：结束单次试验")
            elif now-self.started_at >= PULSE_SECONDS:
                self.cancel(now, "已到1秒上限：结束试验，需重新点击才能再测")
            else:
                target = self.output_sign * self.cap * math.copysign(((abs(y)-.12)/.88)**2, y)
                # Increases ramp; decreases/stop are immediate.
                self.output = math.copysign(min(self.cap, abs(target), abs(self.output)+self.slew_per_second*min(dt, .05)), target)
                self.peak_output = max(self.peak_output, abs(self.output))
                return self.output
        if self.phase == "STOPPING":
            self.stop_wait_s = max(0., now-self.stopped_at)
            if stationary and not health:
                if self.still_since is None:
                    self.still_since = now
                if now-self.still_since >= 1.:
                    self.phase = "DONE"
                    self.reason += "；反馈已持续静止，请现场确认"
            else:
                self.still_since = None
                self.last_stop_blocker = health or stationary_reason or "静止条件未满足（无详细反馈）"
                self.last_stop_blocker_at_s = self.stop_wait_s
            self.stop_still_s = 0. if self.still_since is None else max(0., now-self.still_since)
            if self.phase == "STOPPING" and now-self.stopped_at > 4:
                self.phase = "FAULT"
                self.reason = ("停止反馈未确认：禁止重试；现场检查，必要时硬件急停"
                               "；连续静止仅{:.2f}s/需1s；最近不满足项：{}".format(
                                   self.stop_still_s, self.last_stop_blocker or "无记录"))
        self.output = 0.
        return 0.

    def snapshot(self):
        return dict(profile=PROFILE, axis=self.axis, phase=self.phase, reason=self.reason,
                    teleop_mapping=self.mapping.snapshot(),
                    cap=self.cap, pulse_seconds=PULSE_SECONDS, slew_per_second=self.slew_per_second,
                    x=self.output if self.axis == "X" else 0.,
                    y=self.output if self.axis == "Y" else 0.,
                    yaw=self.output if self.axis == "Yaw" else 0., peak_output=self.peak_output,
                    peak_x=self.peak_x, peak_y=self.peak_y, peak_yaw=self.peak_yaw,
                    stop_cause=self.stop_cause, last_stop_blocker=self.last_stop_blocker,
                    last_stop_blocker_at_s=self.last_stop_blocker_at_s,
                    stop_wait_s=self.stop_wait_s, stop_still_s=self.stop_still_s,
                    frames=self.frames, nonzero_frames=self.nonzero_frames)
