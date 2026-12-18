"""Explicitly armed continuous XYZ-plane teleop. Pure logic; no network I/O.

Uses the same input watchdog as trials, but onsite human stop confirmation.
The moving-speed
feedback envelope is separately configured. Commissioning speed thresholds are
warnings by default, NOT factory limits or measured-speed guarantees.
Each command axis is normalized [-1, 1], NOT a physical velocity. Translation
is norm-limited so diagonal stick motion does not increase its total magnitude.
No automatic activation or recovery after STOP, sustained loss or a fault.
The dual supervisor may opt into a zero-output pause for short input jitter;
recovery requires a subsequent physical neutral sample, never a held stick.
"""
import datetime
import json
import math
from dataclasses import dataclass

from m20_posture_test import finite
from m20_status import HEADER, MAGIC
from m20_stick_trial import StickTrial, blocker
from teleop_mapping import LEGACY_MAPPING

PROFILE = "xyz-continuous-v4-human-stop"
ZERO = (0., 0., 0.)
CAP = 1.
SLEW_PER_SECOND = .50
INPUT_KEYS = ("L1", "L2", "R1", "R2", "HOME", "STOP", "CAMERA", "PUMP")


@dataclass(frozen=True)
class FeedbackEnvelope:
    """Measured-speed warning/trip thresholds, not a Cmd=21 physical-speed mapping.

    Defaults WARN at commissioning speeds without cancelling continuous motion.
    Explicit custom limits can STOP instead. Neither policy bypasses stationary
    checks or invalid feedback checks. Do not infer limits from Cmd=25 tables.
    """
    x: float = .20
    y: float = .08
    yaw: float = .15
    source: str = "低速试验参考值，仅提示；非厂家速度上限"
    policy: str = "warn"

    def __post_init__(self):
        if not all(finite(v) and v > 0 for v in (self.x, self.y, self.yaw)):
            raise ValueError("feedback limits must be positive finite numbers")
        if not isinstance(self.source, str) or not self.source.strip() or len(self.source) > 300:
            raise ValueError("feedback limit source required (1..300 characters)")
        if self.policy not in ("warn", "stop"):
            raise ValueError("feedback policy must be warn or stop")

    def snapshot(self):
        return dict(x_m_s=self.x, y_m_s=self.y, yaw_rad_s=self.yaw, source=self.source, policy=self.policy)

    def blocker(self, check, now, stationary=False):
        limits = (self.x, self.y, self.yaw) if self.policy == "stop" else None
        return blocker(check, now, stationary, limits)

    def warnings(self, check):
        motion = check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
        return ["{} abs={:.6f} > reference={:.6f}".format(key, abs(motion[key]), limit)
                for key, limit in (("LinearX", self.x), ("LinearY", self.y), ("OmegaZ", self.yaw))
                if finite(motion.get(key)) and abs(motion[key]) > limit]


def velocity_frame(values, seq):
    if (not isinstance(values, (tuple, list)) or len(values) != 3 or
            not all(finite(v) and abs(v) <= CAP for v in values) or
            math.hypot(values[0], values[1]) > CAP+1e-9 or type(seq) is not int):
        raise ValueError("invalid continuous velocity command")
    x, y, yaw = values
    body = json.dumps({"PatrolDevice": {
        "Type": 2, "Command": 21,
        "Time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        "Items": dict(X=x, Y=y, Z=0., Roll=0., Pitch=0., Yaw=yaw)}},
        separators=(",", ":")).encode()
    return HEADER.pack(MAGIC, len(body), seq % 65536, 1)+body


def shaped(value):
    return 0. if abs(value) <= .12 else math.copysign(((abs(value)-.12)/.88)**2, value)


class ContinuousTeleop(StickTrial):
    INPUT_RECOVERY_SECONDS = 2.

    def __init__(self, feedback_envelope=None, recover_input_jitter=False, mapping=LEGACY_MAPPING):
        super().__init__("X", mapping=mapping)
        self.feedback_envelope = feedback_envelope or FeedbackEnvelope()
        self.speed_warnings = []
        self.input_diagnostics = {}
        self.stop_input_diagnostics = None
        self.last_input_at = None
        self.last_zero_sent_at = None
        self.recover_input_jitter = recover_input_jitter
        self.input_paused = False
        self.pause_started_at = None
        self.pause_zero_sent_at = None
        self.last_good_input_at = None
        self.operator_confirmed_at = None
        self.axis = "XYZ"
        self.cap, self.slew_per_second = CAP, SLEW_PER_SECOND
        self.vector = ZERO
        self.reason = "连续遥控未开启；需站稳、回中并明确确认"

    def arm(self, now):
        super().arm(now)
        self.reason = "连续遥控已开启；三轴可组合；回中发零；STOP/断联后需重新开启"

    def cancel(self, now, reason):
        if self.phase in ("ARMED", "ACTIVE"):
            self.stop_input_diagnostics = dict(self.input_diagnostics,
                last_receive_age_ms=None if self.last_input_at is None else (now-self.last_input_at)*1000,
                valid_remaining_ms=(self.valid_until-now)*1000)
        super().cancel(now, reason)
        self.vector = ZERO

    def receive(self, packet, now, ticket_at):
        # Bounded diagnostics only: never log tokens, tickets or packet bodies.
        age = packet.get("sample_age_ms")
        axes, pressed = packet.get("axes"), packet.get("pressed")
        self.input_diagnostics = dict(
            sample_age_ms=age if finite(age) else None,
            ticket_age_ms=(now-ticket_at)*1000 if finite(ticket_at) else None,
            receive_gap_ms=None if self.last_input_at is None else (now-self.last_input_at)*1000,
            valid=packet.get("valid") is True,
            buttons_released=pressed == [],
            axes=list(axes) if (isinstance(axes, (list, tuple)) and len(axes) == 4 and
                all(finite(v) and abs(v) <= 1 for v in axes)) else None,
            pressed=[key for key in INPUT_KEYS if key in pressed]
                if isinstance(pressed, (list, tuple)) else None)
        self.last_input_at = now
        if self.recover_input_jitter and self.phase in ("ARMED", "ACTIVE"):
            if self.last_good_input_at is not None and now > self.valid_until:
                self.pause_input(now)
            if (self.timing_sample(packet) and finite(ticket_at) and now >= ticket_at
                    and (now-ticket_at > .25 or packet["sample_age_ms"] > 150)):
                self.pause_input(now)
                return
        super().receive(packet, now, ticket_at)
        if now <= self.valid_until:
            self.last_good_input_at = now

    @staticmethod
    def timing_sample(packet):
        axes, age = packet.get("axes"), packet.get("sample_age_ms")
        return (packet.get("valid") is True and finite(age) and 0 <= age <= 200
                and packet.get("pressed") == [] and isinstance(axes, list) and len(axes) == 4
                and all(finite(v) and abs(v) <= 1 for v in axes))

    @staticmethod
    def sample_valid(packet):
        return ContinuousTeleop.timing_sample(packet) and packet["sample_age_ms"] <= 150

    def pause_input(self, now):
        if not self.recover_input_jitter or self.phase not in ("ARMED", "ACTIVE"):
            return
        if not self.input_paused:
            self.pause_started_at = now
            self.pause_zero_sent_at = None
        self.input_paused = True
        self.vector = ZERO
        self.valid_until = -1.
        self.reason = "输入短暂延迟：零输出；通信恢复后请回中，再推杆"
        if self.last_good_input_at is None or not 0 <= now-self.last_good_input_at < self.INPUT_RECOVERY_SECONDS:
            self.cancel(now, "输入持续中断：需现场确认后重新开启")

    def record_zero_sent(self, now):
        """Record a successful zero send under the controller's shared lock."""
        if not finite(now) or now < 0:
            raise ValueError("zero send timestamp must be finite and nonnegative")
        self.last_zero_sent_at = now
        if (self.input_paused and self.phase in ("ARMED", "ACTIVE") and
                self.pause_zero_sent_at is None and now >= self.pause_started_at):
            # Later zero heartbeats must not move this barrier past every fresh
            # neutral packet arriving between the worker's tick and send.
            self.pause_zero_sent_at = now

    def tick(self, now, health=None, stationary=False, stationary_reason=None):
        if self.phase in ("ARMED", "ACTIVE"):
            dt = 0. if self.last_tick is None else now-self.last_tick
            self.last_tick = now
            if not 0 <= dt <= .15:
                self.cancel(now, "控制循环延迟，连续遥控停止")
            elif health:
                self.cancel(now, "反馈保护："+health)
            elif now > self.valid_until:
                if self.recover_input_jitter:
                    self.pause_input(now)
                else:
                    self.cancel(now, "输入心跳过期：连续遥控停止，需重新开启")
            elif self.input_paused:
                # UDP send success is NOT a physical stop acknowledgement.
                # Require healthy AOS feedback (above), an emitted zero, and a
                # newer actual neutral sample. A held stick never resumes.
                if (self.pause_zero_sent_at is not None and
                        self.last_good_input_at > self.pause_zero_sent_at and
                        all(abs(v) <= .12 for v in self.axes)):
                    self.input_paused = False
                    self.reason = "通信已恢复，摇杆已回中；可重新推杆"
                return ZERO
            else:
                # Right-stick vertical is unused: never command height or cancel
                # an otherwise valid turn because of incidental vertical input.
                target = list(self.mapping.dog_vector([shaped(self.axes[i]) for i in (1, 0, 2)]))
                norm = math.hypot(target[0], target[1])
                if norm > 1.:
                    target[0] /= norm
                    target[1] /= norm
                step = self.slew_per_second*min(dt, .05)
                result = []
                for previous, desired in zip(self.vector, target):
                    if previous*desired < 0:
                        # Reversal must pass through zero before ramping opposite.
                        result.append(0.)
                    elif abs(desired) <= abs(previous):
                        result.append(desired)  # Release/deceleration: no ramp delay.
                    else:
                        result.append(math.copysign(min(abs(desired), abs(previous)+step, CAP), desired))
                self.vector = tuple(result)
                self.phase = "ACTIVE"
                self.reason = "连续遥控中；回中仍保持开启" if any(result) else "摇杆已回中；零输出，连续遥控仍开启"
                self.peak_output = max(self.peak_output, *(abs(v) for v in result))
                return self.vector
        # Stop remains zero until an explicit onsite confirmation. Velocity
        # estimates are diagnostic only; no 4s timeout into an unrecoverable lock.
        if self.phase == "STOPPING":
            self.stop_wait_s = max(0., now-self.stopped_at)
            self.last_stop_blocker = health or stationary_reason
            self.reason = "已发零指令，等待现场确认停稳；不自动恢复运动"
            if health:
                self.reason += "；确认暂不可用："+health
        self.vector = ZERO
        return ZERO

    def confirm_stopped(self, now):
        self.complete_output_stop(now)
        self.operator_confirmed_at = now
        self.reason = "操作员已确认停稳，回到待命；不会自动恢复运动"

    def complete_output_stop(self, now):
        """Release zero-output bookkeeping without asserting physical stillness."""
        if self.phase not in ("STOPPING", "DONE"):
            raise ValueError("only an already stopped teleop can be confirmed")
        self.phase = "DONE"
        self.vector = ZERO
        self.operator_confirmed_at = None
        self.reason = "零指令已发出，等待新的触摸授权"

    def snapshot(self):
        snap = super().snapshot()
        snap.update(profile=PROFILE, continuous=True, pulse_seconds=None,
                    x=self.vector[0], y=self.vector[1], yaw=self.vector[2],
                    feedback_envelope=self.feedback_envelope.snapshot(),
                    speed_warnings=list(self.speed_warnings),
                    needs_stop_confirmation=self.phase == "STOPPING",
                    operator_confirmed_at=self.operator_confirmed_at,
                    input_diagnostics=dict(self.input_diagnostics),
                    stop_input_diagnostics=self.stop_input_diagnostics)
        snap.update(input_paused=self.input_paused, recover_input_jitter=self.recover_input_jitter)
        return snap
