"""RML63 Cartesian input mapping. No transport or SDK side effects.

Output order is vx, vy, vz, wx, wy, wz, in metres/s and radians/s.
The backend must independently expire each output lease and check arm health.
Four G20 channels are left X, left Y, right X, right Y. A mode handoff does
not call start(); only a fresh, explicit, neutral operator request can do so.
"""
import math

from g20_mode_switch import finite
from m20_continuous_teleop import shaped
from realman_speed import SPEED
from teleop_mapping import LEGACY_MAPPING

ZERO = (0.,) * 6


def arm_shaped(value):
    if SPEED.name != "device":
        return shaped(value)
    return 0. if abs(value) <= .12 else math.copysign((abs(value)-.12)/.88, value)


class ArmTeleop:
    # Output leases are unchanged. This only bounds recovery of the UI session
    # while zero output / a real stop request is maintained.
    INPUT_RECOVERY_SECONDS = 2.

    def __init__(self, linear_speed=SPEED.linear, angular_speed=SPEED.angular, mapping=LEGACY_MAPPING):
        if not all(finite(v) and 0 < v <= limit for v, limit in
                   ((linear_speed, SPEED.linear_guard), (angular_speed, SPEED.angular_guard))):
            raise ValueError("arm speed outside selected profile bounds")
        self.linear_speed, self.angular_speed = linear_speed, angular_speed
        self.mapping = mapping
        self.phase = "READY"
        self.reason = "机械臂遥控未开启"
        self.axes = (0.,) * 4
        self.modifier = False
        # None preserves the legacy physical-L1 policy for legacy tools/tests.
        # Production touch control explicitly sets a boolean; raw keys remain
        # untouched in both watchdog validation and recorded controller input.
        self.touch_orientation = None
        self.recenter = True
        self.recenter_reason = "请先将两个摇杆回中"
        self.valid_until = -1.
        self.last_rx = self.last_tick = None
        self.vector = ZERO
        self.input_paused = False

    def stop(self, reason):
        if self.phase == "ACTIVE":
            self.phase = "STOPPING"
        if self.phase == "STOPPING":
            self.reason = reason
        self.vector = ZERO
        self.recenter = True

    def confirm_stopped(self):
        self.complete_output_stop()
        self.reason = "现场已确认停稳；机械臂遥控未开启"

    def complete_output_stop(self):
        """Reset input state after backend stop ACK/health; grants no motion."""
        self.phase, self.reason = "READY", "停止指令已完成；等待新的触摸授权"
        self.vector = ZERO
        self.recenter = True
        self.input_paused = False

    @staticmethod
    def timing_sample(packet):
        axes, keys, age = (packet.get(k) for k in ("axes", "pressed", "sample_age_ms"))
        # The App marks samples up to 200 ms valid. The 150 ms motion gate is
        # stricter, but that 50 ms difference is timing jitter, not corruption.
        return (packet.get("valid") is True and finite(age) and 0 <= age <= 200 and
                isinstance(axes, (list, tuple)) and len(axes) == 4 and
                all(finite(v) and abs(v) <= 1 for v in axes) and keys in ([], ["L1"]))

    @staticmethod
    def sample_valid(packet):
        return ArmTeleop.timing_sample(packet) and packet["sample_age_ms"] <= 150

    def pause_input(self, now):
        if self.phase != "ACTIVE":
            return
        self.vector = ZERO
        self.valid_until = -1.
        self.input_paused = self.recenter = True
        self.recenter_reason = "输入短暂延迟：已停止输出，待通信恢复、停止应答到齐后回中再推杆"
        self.reason = self.recenter_reason
        if (not finite(now) or self.last_rx is None or
                not 0 <= now-self.last_rx < self.INPUT_RECOVERY_SECONDS):
            self.stop("机械臂输入持续中断，需现场确认后重新开启")

    def receive(self, packet, now, ticket_at):
        axes, keys, age = (packet.get(k) for k in ("axes", "pressed", "sample_age_ms"))
        sample_good = self.sample_valid(packet)
        good = finite(now) and finite(ticket_at) and 0 <= now-ticket_at <= .25 and sample_good
        if not good:
            self.valid_until = -1.
            if self.timing_sample(packet) and finite(now) and finite(ticket_at) and now >= ticket_at:
                self.pause_input(now)
            else:
                self.stop("机械臂输入无效或按键被占用")
            return False
        if self.last_rx is not None and not 0 <= now-self.last_rx <= .25:
            self.pause_input(now)
        self.last_rx, self.valid_until = now, min(now+.2, ticket_at+.3)
        modifier = keys == ["L1"] if self.touch_orientation is None else self.touch_orientation
        if modifier != self.modifier:
            self.modifier = modifier
            self.recenter = True
            self.recenter_reason = "控制映射已切换，请先将两个摇杆回中"
            self.vector = ZERO
        self.axes = tuple(axes)
        if self.recenter and not self.input_paused and all(abs(v) <= .12 for v in axes):
            self.recenter = False
        return True

    def start(self, now):
        if (not finite(now) or now > self.valid_until or self.modifier or self.recenter or
                any(abs(v) > .12 for v in self.axes) or self.phase != "READY"):
            raise ValueError("arm start requires released fresh neutral input and READY")
        self.phase, self.reason = "ACTIVE", "机械臂连续遥控已开启"
        self.last_tick, self.vector = now, ZERO

    def tick(self, now, health=None, stop_complete=True):
        if self.phase != "ACTIVE":
            return ZERO
        dt = now-self.last_tick if finite(now) and self.last_tick is not None else -1.
        self.last_tick = now
        if health or not 0 <= dt <= .15:
            self.stop(health or "机械臂输入/循环超时，需重新开启")
            return ZERO
        if now > self.valid_until:
            self.pause_input(now)
            return ZERO
        if self.input_paused:
            # A held stick must never resume when packets return. Require a
            # fresh physical neutral sample plus the backend stop ACK/feedback.
            if stop_complete and all(abs(v) <= .12 for v in self.axes):
                self.input_paused = self.recenter = False
                self.reason = "通信已恢复且摇杆已回中；可重新推杆"
            return ZERO
        if self.recenter:
            self.reason = self.recenter_reason
            self.vector = ZERO
            return ZERO
        lx, ly, rx, ry = map(arm_shaped, self.axes)
        target = [0., 0., 0., lx, ly, rx] if self.modifier else [ly, lx, ry, 0., 0., rx]
        target = list(self.mapping.arm_vector(target))
        for offset, speed in ((0, self.linear_speed), (3, self.angular_speed)):
            norm = max(1., math.sqrt(sum(v*v for v in target[offset:offset+3])))
            for i in range(offset, offset+3):
                target[i] *= speed/norm
        result = []
        for i, (old, desired) in enumerate(zip(self.vector, target)):
            ramp_s = .25 if SPEED.name == "device" else .5
            step = (self.linear_speed if i < 3 else self.angular_speed)*min(dt, .05)/ramp_s
            if old*desired < 0:
                result.append(0.)
            elif abs(desired) <= abs(old):
                result.append(desired)
            else:
                result.append(math.copysign(min(abs(desired), abs(old)+step), desired))
        # Component slew must not let a changing diagonal exceed the norm cap.
        for offset, cap in ((0, self.linear_speed), (3, self.angular_speed)):
            norm = math.sqrt(sum(v*v for v in result[offset:offset+3]))
            if norm > cap:
                result[offset:offset+3] = [v*cap/norm for v in result[offset:offset+3]]
        self.vector = tuple(result)
        self.reason = "姿态映射" if self.modifier else "XYZ平移 + 偏航"
        return self.vector

    def snapshot(self):
        return dict(phase=self.phase, reason=self.reason, modifier=self.modifier,
                    teleop_mapping=self.mapping.snapshot(),
                    recenter=self.recenter, input_paused=self.input_paused, twist=list(self.vector),
                    linear_speed_m_s=self.linear_speed, angular_speed_rad_s=self.angular_speed,
                    speed_profile=SPEED.name, joint_speed_rad_s=SPEED.joint)
