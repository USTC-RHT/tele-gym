#!/usr/bin/env python3
"""Supervised LAN posture service, optional bounded single-axis commissioning.

TCP 5006 is separate from diagnostic UDP 5005. Paired token + source IP + fresh
server tickets + monotonic per-connection IDs prevent accidental/replayed requests.
Token transport is plaintext: use ONLY on a trusted isolated LAN, not the Internet.
Default CHECK_ONLY; --allow-posture explicitly enables onsite button testing.
Disconnect cancels unsent requests, NEVER attempts to undo an executing posture.
UNKNOWN faults remain latched. A typed posture-completion timeout or report gap
can be resolved by explicit onsite confirmation of the healthy current target pose.
Ordinary continuous-teleop stops keep zero output
and require an onsite confirmation; speed estimates are not the release gate.
--allow-stick-trial permits individually selected X/Y/Yaw pulses, never free walking.
--allow-continuous-teleop enables an explicit neutral/standstill-checked session,
not automatic motion. Low-speed reference thresholds warn by default.
"""
import argparse
from collections import deque
from contextlib import ExitStack
import fcntl
import hmac
import json
import math
from pathlib import Path
import secrets
import signal
import socket
import struct
import termios
import threading
import time
import m20_record_events as recording
from m20_control_lease import controller_lease
from teleop_mapping import LEGACY_MAPPING, load_mapping

from m20_posture_test import ACTIONS, IdentifiedFrames, PostureCheck, finite, posture_frame, STATIONARY_LINEAR_X_LIMIT
from m20_status import heartbeat
from m20_wake import WakeCheck, wake_frame
from m20_stick_trial import StickTrial, axis_frame, blocker as trial_blocker, PROFILE, TRIAL_ACTIONS
from m20_continuous_teleop import ContinuousTeleop, FeedbackEnvelope, velocity_frame, ZERO, PROFILE as CONTINUOUS_PROFILE

WALK_ACTIONS = (*TRIAL_ACTIONS, "teleop-start")


def neutral(packet):
    age, axes = packet.get("sample_age_ms"), packet.get("axes")
    return (packet.get("valid") is True and finite(age) and 0 <= age <= 200 and
            isinstance(axes, list) and len(axes) == 4 and
            all(finite(x) and abs(x) <= .12 for x in axes) and packet.get("pressed") == [])


class Stability:
    """Commissioning bounds for THIS observed M20, not a general safety certificate."""
    def __init__(self):
        self.samples = deque()

    def update(self, check, now):
        if check.result(now) != "TARGET_OBSERVED":
            self.samples.clear()
            return False
        at, items = check.reports[4]
        motion = items.get("MotionStatus", {})
        height, roll, pitch = (motion.get(k) for k in ("Height", "Roll", "Pitch"))
        limits = (.30, .65) if check.action == "stand" else (.04, .15)
        good = (all(finite(v) for v in (height, roll, pitch)) and limits[0] <= height <= limits[1]
                and abs(roll) < .20 and abs(pitch) < .20)
        # Velocity estimates on this base drift even at rest. They must remain
        # finite, but do not veto a completed, stable target posture. Walking
        # still requires its separate preflight or explicit onsite confirmation.
        good = good and all(finite(motion.get(key)) for key in ("LinearX", "LinearY", "OmegaZ"))
        if not good:
            self.samples.clear()
            return False
        if not self.samples or at > self.samples[-1][0]:
            self.samples.append((at, height, roll, pitch))
        while self.samples and at-self.samples[0][0] > 2.5:
            self.samples.popleft()
        if len(self.samples) < 15 or at-self.samples[0][0] < 2.0:
            return False
        return all(max(s[i] for s in self.samples)-min(s[i] for s in self.samples) <= limit
                   for i, limit in ((1, .01), (2, .03), (3, .03)))


class Controller:
    request_actions = (*ACTIONS, *WALK_ACTIONS, "wake", "teleop-stop", "confirm-stopped")

    def __init__(self, enabled=False, allow_stick_trial=False, allow_continuous_teleop=False,
                 continuous_feedback_envelope=None, teleop_mapping=LEGACY_MAPPING):
        self.lock = threading.RLock()
        self.teleop_mapping = teleop_mapping
        self.enabled = enabled
        self.trial_enabled = enabled and allow_stick_trial
        self.continuous_enabled = enabled and allow_continuous_teleop
        self.continuous_feedback_envelope = continuous_feedback_envelope or FeedbackEnvelope()
        self.recover_dog_input_jitter = False
        self.touch_posture_control = False  # Enabled only by the v2 supervisor.
        self.posture_timeout_pending = False
        self.posture_recovery_kind = None
        self.posture_feedback_wait_since = None
        self.posture_last_blocker = None
        self.posture_last_blocker_ages = None
        self.posture_confirmation_consumed = False
        self.trial_worker_ready = False
        self.trial = None
        self.session = None
        self.input_at = None
        self.input_neutral = False
        self.input_diagnostics = {}
        self.input_rejection = None
        self.last_id = 0
        self.tickets = deque(maxlen=16)
        self.phase, self.reason = "IDLE", "等待现场按钮请求；行走输出关闭"
        self.job = None
        self.check = PostureCheck("stand")
        self.connected = False
        self.event = 0
        self.request_id = 0
        self.request_session = None
        self.request_action = None
        self.stability = Stability()
        self.manual_still_until = -1.
        self.backlog_ack = None

    def attach(self):
        with self.lock:
            self.session = secrets.token_hex(16)
            self.input_at = None
            self.input_neutral = False
            self.input_diagnostics = {}
            self.input_rejection = None
            self.last_id = 0
            self.tickets.clear()
            self.manual_still_until = -1.
            self.backlog_ack = None
            return self.session

    def reject_buffered_input(self, now, requests=(), preserve_trial=False):
        """Stop stale control input without changing an already sent posture."""
        with self.lock:
            self.tickets.clear()
            self.input_at, self.input_neutral = None, False
            self.manual_still_until = -1.
            if self.phase == "CHECKING":
                self.finish("REJECTED", "输入积压，尚未发送的请求已取消")
            if self.trial:
                if preserve_trial and isinstance(self.trial, ContinuousTeleop) and self.trial.recover_input_jitter:
                    self.trial.pause_input(now)
                else:
                    self.trial.cancel(now, "输入积压，已停止遥控；请回中并重新确认")
            rejected = None
            for request in requests:
                if request["id"] > self.last_id:
                    self.last_id = request["id"]
                    rejected = dict(request)
            if rejected is not None:
                # This is an ACK overlay only: EXECUTING's phase/job/request
                # remain authoritative for the already sent posture command.
                self.backlog_ack = dict(request_id=rejected["id"], action=rejected["action"],
                    session=self.session, phase="REJECTED", reason="输入积压，未执行该请求；请回中后重新操作")
            return rejected

    def detach(self, session):
        with self.lock:
            if session == self.session:
                self.session = None
                self.input_at = None
                self.manual_still_until = -1.
                if self.trial:
                    self.trial.cancel(time.monotonic(), "G20连接断开，结束试验，不自动恢复")
                if self.phase == "CHECKING":
                    self.finish("REJECTED", "连接断开，未发送动作")

    def finish(self, phase, reason):
        self.posture_timeout_pending = False
        self.posture_recovery_kind = None
        self.posture_feedback_wait_since = None
        if phase == "REJECTED" and self.job and self.job.get("previous_stop") is not None:
            self.trial = self.job["previous_stop"]
        recording.emit("request_result", action=self.request_action, phase=phase, reason=reason, request_id=self.request_id)
        self.phase, self.reason = phase, reason
        self.event += 1
        self.job = None

    def finish_posture_timeout(self, now):
        # This marker is set ONLY by the healthy completion-timeout branch,
        # never by a transport failure, output fault or rejected command.
        self.finish("UNKNOWN", "起趴完成判定超时：请核对实物；反馈健康且目标姿态一致时，点击现场确认停稳。不会重发动作")
        self.posture_timeout_pending = True
        self.posture_recovery_kind = "completion_timeout"

    def posture_diagnostics(self, now):
        return dict(ack_received=self.check.ack, target_seen=self.check.target_seen,
            sent_age_s=None if self.check.sent_at is None else round(now-self.check.sent_at, 3),
            report_ages_s={str(cmd): None if cmd not in self.check.reports else
                round(now-self.check.reports[cmd][0], 3) for cmd in (3, 4, 5, 6)},
            blocker=self.check.common_blocker(now), recovery_kind=self.posture_recovery_kind,
            last_blocker=self.posture_last_blocker, last_blocker_report_ages_s=self.posture_last_blocker_ages)

    def observe_posture_completion(self, now):
        """Observe one sent posture. This method never sends or retries a command."""
        check = self.check
        health = check.reported_health_blocker(now, allow_stale_mode_for_observation=True)
        stale = check.freshness_blocker(now)
        blocker = health or stale
        if blocker:
            self.posture_last_blocker = blocker
            self.posture_last_blocker_ages = self.posture_diagnostics(now)["report_ages_s"]
        if health:
            self.finish("UNKNOWN", "起趴反馈报告异常，需排查："+health)
        elif stale:
            self.stability.samples.clear()
            if self.posture_feedback_wait_since is None:
                self.posture_feedback_wait_since = now
                self.reason = "起趴反馈短暂延迟，继续观察；不会重发动作："+stale
                self.event += 1
            if now-self.posture_feedback_wait_since >= 2. or now-check.sent_at > 20.:
                self.finish("UNKNOWN", "起趴反馈中断："+stale+"；反馈恢复且目标姿态一致后，请现场确认停稳。不会重发动作")
                self.posture_timeout_pending = True  # Legacy wire flag includes this typed report gap.
                self.posture_recovery_kind = "feedback_gap"
        else:
            if self.posture_feedback_wait_since is not None:
                self.posture_feedback_wait_since = None
                self.reason = "起趴反馈已恢复，继续确认目标姿态；不会重发动作"
                self.event += 1
            if self.stability.update(check, now):
                self.finish("STABLE", "目标姿态反馈稳定；可现场确认停稳后单独开启遥控，行走输出关闭")
            elif now-check.sent_at > 20.:
                self.finish_posture_timeout(now)

    def has_posture_confirmation_context(self):
        return (not isinstance(self.check, WakeCheck) and self.check.action in ACTIONS and
                self.request_action == self.check.action and self.check.sent_at is not None and
                (self.phase == "STABLE" and not self.posture_confirmation_consumed or
                 self.phase == "UNKNOWN" and self.posture_timeout_pending))

    def posture_confirmation_blocker(self, now):
        check = self.check
        if (not self.has_posture_confirmation_context() or
                self.phase == "UNKNOWN" and self.posture_recovery_kind == "completion_timeout" and
                now-check.sent_at < 20):
            return "当前不是可人工确认的已完成起趴或反馈等待；其他未知故障仍需排查"
        if not self.enabled or not self.connected or not self.trial_worker_ready:
            return "服务/反馈/输出线程未就绪"
        if not self.input_ok(now):
            return "需新鲜输入、全部摇杆回中并松开按键"
        if self.trial and self.trial.busy:
            return "遥控尚未停止"
        reason = check.common_blocker(now)
        if reason:
            return reason
        basic = check.reports[6][1].get("BasicStatus", {})
        motion = check.reports[4][1].get("MotionStatus", {})
        if basic.get("MotionState") != ACTIONS[check.action][2]:
            return "当前状态尚未到达请求的目标姿态"
        lo, hi = (.30, .65) if check.action == "stand" else (.04, .15)
        if (not finite(motion.get("Height")) or not lo <= motion["Height"] <= hi or
                any(not finite(motion.get(k)) or abs(motion[k]) >= .20 for k in ("Roll", "Pitch")) or
                any(not finite(motion.get(k)) for k in ("LinearX", "LinearY", "OmegaZ"))):
            return "目标姿态高度/倾角不符，或运动反馈无效"
        return None

    def confirm_posture_stopped(self, now):
        reason = self.posture_confirmation_blocker(now)
        if reason:
            raise ValueError(reason)
        self.finish("STABLE", "操作员已确认目标姿态并停稳；回到待命，不重发起趴、不自动行走")
        self.posture_confirmation_consumed = True
        self.manual_still_until = now+15.

    def input_ok(self, now):
        return (self.session is not None and self.input_at is not None and
                0 <= now-self.input_at <= .30 and self.input_neutral)

    def input_snapshot(self, now):
        return dict(self.input_diagnostics,
            receive_age_ms=None if self.input_at is None else round((now-self.input_at)*1000, 1),
            neutral=self.input_neutral)

    def preflight_input_blocker(self, now):
        """Explain the existing input gate; this does not grant permission."""
        if self.input_ok(now):
            return None
        if self.session is None:
            return "G20会话已断开"
        if self.input_at is None or not 0 <= now-self.input_at <= .30:
            return "新鲜输入已中断超过300ms或尚未收到"
        d = self.input_diagnostics
        if not d.get("valid", False):
            return "输入有效性检查未通过（采样、传输或监督状态）"
        age = d.get("sample_age_ms")
        if not finite(age) or not 0 <= age <= 200:
            return "遥控器采样已过期或时间无效"
        if not d.get("ticket_fresh", False):
            return "输入传输票据过期"
        if not d.get("buttons_released", False):
            return "按键尚未松开"
        return "摇杆未回中；请等界面显示遥控已开启后再推杆"

    def reject_preflight_input(self, now, reason):
        self.input_rejection = dict(reason=reason, **self.input_snapshot(now))
        self.finish("REJECTED", "开启检查取消，未发送动作："+reason)

    def manual_still_valid(self, now):
        return now <= self.manual_still_until and self.input_ok(now)

    def confirmation_blocker(self, now):
        if self.has_posture_confirmation_context():
            return self.posture_confirmation_blocker(now)
        if not self.enabled or not self.continuous_enabled or not self.connected or not self.trial_worker_ready:
            return "服务/反馈/输出线程未就绪"
        if not self.input_ok(now):
            return "需新鲜输入、全部摇杆回中并松开按键"
        t = self.trial
        if not isinstance(t, ContinuousTeleop) or not (
                (self.phase == "TRIAL" and t.phase == "STOPPING") or
                (self.phase in ("STABLE", "REJECTED") and t.phase == "DONE")):
            return "当前不是可人工确认的遥控停止状态；故障未知状态不能绕过"
        if t.last_zero_sent_at is None or (t.phase == "STOPPING" and (
                t.last_zero_sent_at < t.stopped_at or not 0 <= now-t.last_zero_sent_at <= .15)):
            return "尚未确认零指令正常发送（不代表实体已停稳）"
        return trial_blocker(self.check, now, velocity_limits=None)

    def walking_preflight(self, now, continuous=False, human_confirmed=False):
        return trial_blocker(self.check, now, stationary=not (continuous and human_confirmed),
                             velocity_limits=None if continuous and human_confirmed else (.20, .08, .15))

    def accept(self, packet, now):
        with self.lock:
            if packet.get("session") != self.session or self.session is None:
                raise ValueError("wrong session")
            # A fresh server ticket bounds transport age, independent of Android clock.
            ticket = packet.get("ticket")
            fresh = any(t == ticket and 0 <= now-at <= .60 for t, at in self.tickets)
            ticket_at = next((at for t, at in self.tickets if t == ticket), None)
            axes, age, pressed = packet.get("axes"), packet.get("sample_age_ms"), packet.get("pressed")
            # Explicit whitelist: no session identifiers, tickets or raw packets.
            self.input_diagnostics = dict(
                valid=packet.get("valid") is True,
                sample_age_ms=age if finite(age) else None,
                ticket_age_ms=None if ticket_at is None else round((now-ticket_at)*1000, 1),
                ticket_fresh=fresh, buttons_released=pressed == [],
                axes=list(axes) if isinstance(axes, list) and len(axes) == 4 and
                    all(finite(v) and abs(v) <= 1 for v in axes) else None,
                pressed=[k for k in pressed[:16] if isinstance(k, str) and
                    k in ("L1", "L2", "R1", "R2", "STOP", "HOME", "CAMERA", "PUMP")]
                    if isinstance(pressed, list) else None)
            if self.trial:
                self.trial.receive(packet, now, ticket_at)
            self.input_neutral = neutral(packet) and fresh
            if not self.input_neutral or (self.input_at is not None and now-self.input_at > .30):
                self.manual_still_until = -1.
            if fresh:
                self.input_at = now
            request = packet.get("request")
            if request is None:
                return
            if (not isinstance(request, dict) or type(request.get("id")) is not int or
                    request["id"] < 1 or request.get("action") not in self.request_actions):
                raise ValueError("invalid posture request")
            rid = request["id"]
            if rid <= self.last_id:
                return  # consumed even if rejected; never queue a replay
            self.last_id = rid
            if request["action"] == "confirm-stopped":
                reason = self.confirmation_blocker(now)
                if reason:
                    # Never overwrite a running posture/preflight action with a
                    # rejected confirmation (could otherwise change dispatch).
                    if self.phase not in ("CHECKING", "EXECUTING"):
                        self.reason = "未接受现场确认："+reason
                        self.event += 1
                else:
                    if self.has_posture_confirmation_context():
                        self.confirm_posture_stopped(now)
                        self.request_id, self.request_session = rid, self.session
                        return
                    self.request_id, self.request_session = rid, self.session
                    self.request_action = "confirm-stopped"
                    self.trial.confirm_stopped(now)
                    self.manual_still_until = now+15.
                    self.finish("STABLE", "现场已确认停稳，15秒内可单独开启遥控或请求趴下；偏杆/断联取消确认")
                return
            if request["action"] == "teleop-stop":
                # Stopping never requires a neutral stick. Still reject stale tickets.
                if fresh and isinstance(self.trial, ContinuousTeleop) and self.phase in ("CHECKING", "TRIAL"):
                    self.request_id, self.request_session = rid, self.session
                    self.request_action = "teleop-stop"
                    if self.phase == "CHECKING":
                        self.finish("REJECTED", "连续遥控开启已取消；未发送动作")
                    else:
                        self.trial.cancel(now, "操作员关闭连续遥控")
                return
            preempt_lie = (self.touch_posture_control and request["action"] == "lie-down" and
                self.phase == "TRIAL" and isinstance(self.trial, ContinuousTeleop) and
                self.trial.phase in ("ARMED", "ACTIVE") and self.input_ok(now))
            if ((self.phase in ("CHECKING", "EXECUTING", "TRIAL", "UNKNOWN") or
                    self.trial and self.trial.busy) and not preempt_lie):
                return  # Cannot replace active work or clear an unknown outcome.
            self.request_id, self.request_action = rid, request["action"]
            self.request_session = self.session
            self.input_rejection = None
            if not self.enabled or not self.connected or not self.input_ok(now):
                self.finish("REJECTED", "未发送：未启用/反馈离线/输入过期/按键或摇杆未回中")
                return
            human_confirmed = self.manual_still_valid(now) and request["action"] in ("teleop-start", "lie-down")
            previous_stop = self.trial if human_confirmed or preempt_lie else None
            if preempt_lie:
                self.trial.cancel(now, "已请求趴下；先发送零指令结束连续遥控")
            if request["action"] == "wake" or isinstance(self.check, WakeCheck):
                reports = self.check.reports
                self.check = WakeCheck() if request["action"] == "wake" else PostureCheck("stand")
                self.check.reports = reports
            if request["action"] in WALK_ACTIONS:
                allowed = self.continuous_enabled if request["action"] == "teleop-start" else self.trial_enabled
                if not allowed or not self.trial_worker_ready or self.walking_preflight(now, request["action"] == "teleop-start", human_confirmed):
                    self.finish("REJECTED", "单次推杆未开放或站立/常规模式/基础步态/静止检查未通过")
                    return
                self.trial = (ContinuousTeleop(self.continuous_feedback_envelope, self.recover_dog_input_jitter,
                                              mapping=self.teleop_mapping)
                              if request["action"] == "teleop-start" else
                              StickTrial(TRIAL_ACTIONS[request["action"]], mapping=self.teleop_mapping))
                self.trial.receive(packet, now, ticket_at)
                self.check.action = "lie-down"  # Reuse stationary-state preflight, NEVER send this posture.
            else:
                self.check.action = request["action"]
            self.check.sent_at = self.check.command_id = None
            self.check.ack = self.check.target_seen = False
            self.check.still_since = None
            self.stability = Stability()
            self.posture_feedback_wait_since = None
            self.posture_last_blocker = self.posture_last_blocker_ages = None
            self.posture_confirmation_consumed = False
            self.job = {"session": self.session, "started": now, "human_confirmed": human_confirmed,
                        "previous_stop": previous_stop}
            if preempt_lie:
                self.job["awaiting_teleop_zero"] = True
            self.manual_still_until = -1.  # Single-use authorization, not a permanent override.
            self.phase, self.reason = "CHECKING", "检查静止、状态和电量；尚未发送"
            if request["action"] == "teleop-start":
                self.reason = "开启检查中（约1秒），请保持回中；显示连续遥控已开启后再推杆"
            self.event += 1

    def posture_zero_pending(self, now):
        """A touch lie request waits for a real zero-send, never human stillness.

        The independent UDP worker emits zero and the v2 supervisor releases
        STOPPING only after that send and fresh healthy AOS feedback. This gate
        precedes the existing posture send path and never retries a command.
        """
        if not self.job or not self.job.get("awaiting_teleop_zero"):
            return False
        trial = self.trial
        if (isinstance(trial, ContinuousTeleop) and trial.phase == "DONE" and
                finite(trial.last_zero_sent_at) and finite(trial.stopped_at) and
                trial.last_zero_sent_at >= trial.stopped_at):
            self.job["awaiting_teleop_zero"] = False
            return False
        if now-self.job["started"] > 3.:
            self.finish("REJECTED", "零指令发送未完成，未发送趴下请求；请检查连接后重新操作")
        else:
            self.reason = "正在结束连续遥控并发送零指令；随后执行本次趴下请求"
        return True

    def status(self, now):
        with self.lock:
            ticket = secrets.token_hex(16)
            self.tickets.append((ticket, now))
            basic = self.check.reports.get(6, (0, {}))[1].get("BasicStatus", {})
            motion = self.check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
            health = self.check.common_blocker(now) if self.connected else "AOS disconnected"
            observation_warnings = self.check.observation_warnings(now)
            input_fresh = (self.input_at is not None and 0 <= now-self.input_at <= .30)
            unlocked = (self.enabled and not health and self.input_ok(now) and
                        self.phase not in ("CHECKING", "EXECUTING", "TRIAL", "UNKNOWN") and
                        not (self.trial and self.trial.busy))
            state = basic.get("MotionState")
            can_wake = (self.enabled and self.connected and self.input_ok(now) and
                        self.phase not in ("CHECKING", "EXECUTING", "TRIAL", "UNKNOWN") and
                        not (self.trial and self.trial.busy) and
                        self.check.common_blocker(now, allow_sleeping_lying=True) is None and
                        self.check.resting_base_reported() and type(basic.get("Sleep")) is int and basic["Sleep"] == 1)
            status = {"type": "m20_posture_status_v1", "session": self.session, "ticket": ticket,
                    "teleop_mapping": self.teleop_mapping.snapshot(),
                    "enabled": self.enabled, "phase": self.phase, "reason": self.reason,
                    "event": self.event,
                    "request_id": self.request_id if self.request_session == self.session else 0,
                    "action": self.request_action,
                    "state": state, "height": motion.get("Height"),
                    "health": health or ("提示（不阻断当前手动控制）：雷达数据采集丢失数据源（33794）"
                        if observation_warnings else None),
                    "observation_warnings": observation_warnings,
                    "posture_timeout_pending": self.posture_timeout_pending,
                    "posture_confirmation_blocker": self.posture_confirmation_blocker(now) if self.has_posture_confirmation_context() else None,
                    "posture_diagnostics": self.posture_diagnostics(now),
                    "input_rejection": self.input_rejection,
                    "sleep": basic.get("Sleep"), "can_wake": bool(can_wake),
                    "input_fresh": input_fresh, "input_neutral": self.input_neutral,
                    "can_stand": bool(unlocked and type(state) is int and state in (0, 3, 4)),
                    "can_lie": bool(unlocked and type(state) is int and state == 17),
                    "walking_enabled": self.trial_enabled or self.continuous_enabled,
                    "walking_profile": CONTINUOUS_PROFILE if self.continuous_enabled else (PROFILE if self.trial_enabled else None),
                    "continuous_enabled": self.continuous_enabled,
                    "continuous_feedback_envelope": self.continuous_feedback_envelope.snapshot(),
                    "can_confirm_stopped": self.confirmation_blocker(now) is None,
                    "confirmation_blocker": self.confirmation_blocker(now),
                    "manual_still_valid": self.manual_still_valid(now),
                    "velocity_reference": {k: motion.get(k) if finite(motion.get(k)) else None for k in ("LinearX", "LinearY", "OmegaZ")},
                    "can_teleop": bool(unlocked and self.continuous_enabled and self.trial_worker_ready and
                                       self.walking_preflight(now, True, self.manual_still_valid(now)) is None),
                    "can_stop_teleop": bool(isinstance(self.trial, ContinuousTeleop) and
                                            self.phase in ("CHECKING", "TRIAL")),
                    "can_trial": bool(unlocked and self.trial_enabled and self.trial_worker_ready and
                                      trial_blocker(self.check, now, stationary=True) is None),
                    "trial": self.trial.snapshot() if self.trial else None}
            if (self.backlog_ack and self.backlog_ack["session"] == self.session and
                    self.backlog_ack["request_id"] > status["request_id"]):
                status.update({key: value for key, value in self.backlog_ack.items() if key != "session"})
            return status


def aos_worker(control, host, stop, audit):
    """Only this thread owns/writes the AOS TCP socket. No command resend/reconnect recovery."""
    seq, logged_event = 0, -1
    while not stop.is_set():
        try:
            with socket.create_connection((host, 30001), timeout=2) as sock:
                sock.settimeout(.05)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                parser = IdentifiedFrames()
                with control.lock:
                    control.check.reports.clear()
                    control.connected = True
                    recording.emit("boundary", reason="AOS connected")
                next_beat, last_packet = 0., time.monotonic()
                while not stop.is_set():
                    entry = None
                    with control.lock:
                        if control.event != logged_event:
                            basic = control.check.reports.get(6, (0, {}))[1].get("BasicStatus", {})
                            motion = control.check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
                            entry = {"phase": control.phase, "reason": control.reason,
                                     "request_id": control.request_id, "action": control.request_action,
                                     "state": basic.get("MotionState"), "height": motion.get("Height"),
                                     "trial": control.trial.snapshot() if control.trial else None,
                                     "posture_diagnostics": control.posture_diagnostics(time.monotonic()),
                                     "input_diagnostics": control.input_snapshot(time.monotonic()),
                                     "input_rejection": control.input_rejection,
                                     "observation_warnings": control.check.observation_warnings(time.monotonic()),
                                     "time": time.time()}
                            logged_event = control.event
                    # Journal/disk latency must not hold the motion worker's lock.
                    if entry is not None:
                        line = json.dumps(entry, ensure_ascii=False)
                        audit.write(line+"\n"); audit.flush()
                        print(line, flush=True)
                    now = time.monotonic()
                    if now-last_packet > 2:
                        raise TimeoutError("AOS feedback lost")
                    if now >= next_beat:
                        sock.sendall(heartbeat(seq)); seq = (seq+1) % 65536
                        next_beat = now+.8
                    try:
                        data = sock.recv(65536)
                        if not data:
                            raise ConnectionError("AOS closed")
                        with control.lock:
                            for frame_id, packet in parser.feed(data):
                                last_packet = time.monotonic()
                                if packet["Type"] == 1002 and packet["Command"] in (3, 4, 5, 6):
                                    recording.emit("dog_feedback", cmd=packet["Command"], items=packet["Items"],
                                                   protocol_time=packet.get("Time"), frame_id=frame_id)
                                else:
                                    recording.emit("dog_reply", cmd=packet["Command"], frame_id=frame_id,
                                                   protocol_type=packet["Type"], items=packet["Items"])
                                control.check.observe(frame_id, packet, last_packet)
                    except socket.timeout:
                        pass
                    with control.lock:
                        now = time.monotonic()
                        check = control.check
                        if control.phase == "CHECKING":
                            input_blocker = control.preflight_input_blocker(now)
                            if input_blocker or control.job["session"] != control.session:
                                control.reject_preflight_input(now, input_blocker or "G20会话已改变")
                                continue
                            if control.posture_zero_pending(now):
                                continue
                            human_confirmed = control.job.get("human_confirmed", False)
                            # Stand/lie are explicit onsite-confirmed App actions.
                            # Keep finite/fresh health checks, but estimated
                            # velocity drift must not veto those posture actions.
                            require_stationary = not (human_confirmed or control.request_action in ACTIONS)
                            blocker = check.preflight(now, require_stationary=require_stationary)
                            if human_confirmed:
                                blocker = trial_blocker(check, now, velocity_limits=None) or blocker
                            if blocker:
                                if not blocker.startswith("waiting for 1s") or now-control.job["started"] > 5:
                                    control.finish("REJECTED", "未发送："+blocker)
                                continue
                            if control.request_action in WALK_ACTIONS:
                                reason = control.walking_preflight(now, isinstance(control.trial, ContinuousTeleop), human_confirmed)
                                if not control.trial_worker_ready:
                                    reason = "UDP试验线程未就绪"
                                if reason or now > control.trial.valid_until:
                                    control.finish("REJECTED", "推杆检查未通过："+str(reason or "输入过期"))
                                else:
                                    control.trial.arm(now)
                                    control.phase = "TRIAL"
                                    control.reason = "连续遥控已开启；三轴可组合，无单次时长限制" if isinstance(control.trial, ContinuousTeleop) else "单次推杆窗口已开放，请看试验状态"
                                    control.event += 1
                                continue
                            # Record before send; a partial send or crash has an unknown outcome.
                            audit.write(json.dumps({"event": "send_attempt", "action": check.action,
                                                    "request_id": control.request_id, "time": time.time()})+"\n")
                            audit.flush()
                            import os
                            os.fsync(audit.fileno())
                            now = time.monotonic()
                            if not control.input_ok(now):
                                control.finish("REJECTED", "发送前输入已过期，未发送")
                                continue
                            check.mark_sending(seq, now, require_stationary=require_stationary)
                            control.phase, control.reason = "EXECUTING", "执行中：等待目标状态和持续稳定反馈"
                            control.event += 1
                            recording.emit("posture_attempt", action=check.action, seq=seq)
                            try:
                                sock.sendall(wake_frame(seq) if isinstance(check, WakeCheck) else posture_frame(check.action, seq))
                            except OSError:
                                recording.emit("posture_failed", action=check.action, seq=seq)
                                raise
                            recording.emit("posture_sent", action=check.action, seq=seq)
                            seq = (seq+1) % 65536
                        elif control.phase == "EXECUTING":
                            if isinstance(check, WakeCheck):
                                if check.result(now) == "TARGET_OBSERVED":
                                    control.finish("STABLE", "机器狗已退出休眠，仍保持趴下；请单独请求起立")
                                elif (check.common_blocker(now, allow_sleeping_lying=True) or
                                      not check.resting_base_reported() or
                                      now-check.sent_at > 20):
                                    control.finish("UNKNOWN", "唤醒已尝试但状态未确认；不自动重试或起立")
                                continue
                            control.observe_posture_completion(now)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            with control.lock:
                if control.connected:
                    recording.emit("boundary", reason="AOS disconnected")
                control.connected = False
                control.check.reports.clear()
                if control.phase == "EXECUTING":
                    control.finish("UNKNOWN", "动作已尝试，连接或反馈异常；不要重试："+str(exc))
                elif control.phase == "CHECKING":
                    control.finish("REJECTED", "AOS异常，未发送："+str(exc))
                elif control.phase == "TRIAL":
                    control.trial.cancel(time.monotonic(), "AOS反馈中断")
                    control.finish("UNKNOWN", "推杆反馈中断；零指令停止，现场检查后再恢复")
            stop.wait(1)
    with control.lock:
        control.connected = False


class DogTransitionAudit:
    """Small snapshots for logging outside control.lock and the UDP thread."""
    def __init__(self):
        self.previous = None

    def capture(self, control, now):
        trial = control.trial
        if not isinstance(trial, ContinuousTeleop):
            self.previous = None
            return None
        state = (trial, control.phase, trial.phase, trial.input_paused, trial.stop_cause)
        if state == self.previous:
            return None
        self.previous = state
        return dict(event="dog_teleop_state", time=time.time(),
            request_id=control.request_id, action=control.request_action,
            service_phase=control.phase, phase=trial.phase, reason=trial.reason,
            stop_cause=trial.stop_cause, input_paused=trial.input_paused,
            input_diagnostics=dict(trial.input_diagnostics),
            stop_input_diagnostics=trial.stop_input_diagnostics,
            receive_age_ms=None if trial.last_input_at is None else round((now-trial.last_input_at)*1000, 1),
            valid_remaining_ms=round((trial.valid_until-now)*1000, 1),
            zero_sent_age_ms=None if trial.last_zero_sent_at is None else round((now-trial.last_zero_sent_at)*1000, 1),
            report_ages_s=control.posture_diagnostics(now)["report_ages_s"],
            frames=trial.frames, nonzero_frames=trial.nonzero_frames)


def stick_worker(control, host, stop):
    try:
        _stick_worker(control, host, stop)
    except Exception as exc:
        with control.lock:
            if control.trial and control.trial.busy:
                control.trial.cancel(time.monotonic(), "UDP线程异常")
                control.finish("UNKNOWN", "UDP试验线程异常；依赖设备失联保护，现场确认："+type(exc).__name__)
        print("Stick worker stopped: " + type(exc).__name__, flush=True)
    finally:
        with control.lock:
            control.trial_worker_ready = False


def _stick_worker(control, host, stop):
    """Independent 20 Hz watchdog. No logging/fsync or blocking network writes here."""
    seq, next_tick, sending, lock_missed = 0, time.monotonic(), False, False
    transport_fault = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.connect((host, 30000))
        with control.lock:
            control.trial_worker_ready = True
        while not stop.is_set():
            now = time.monotonic()
            if now < next_tick:
                stop.wait(next_tick-now)
                continue
            next_tick = now+.05  # Never catch up by replaying queued commands.
            x, should_send, axis, combined = 0., sending, "X", False
            if control.lock.acquire(timeout=.005):
                try:
                    # Input/activation can have acquired the same lock after
                    # this loop's scheduling timestamp. Observe protected state
                    # and its processing time together; do not clamp real ages.
                    now = time.monotonic()
                    trial = control.trial
                    if trial and trial.busy:
                        combined = isinstance(trial, ContinuousTeleop)
                        axis = trial.axis
                        if transport_fault:
                            trial.cancel(now, transport_fault)
                            if control.phase != "UNKNOWN":
                                control.finish("UNKNOWN", transport_fault+"；现场检查，禁止重试")
                        if lock_missed:
                            trial.cancel(now, "控制锁延迟，取消试验")
                        if not control.session or control.phase != "TRIAL":
                            trial.cancel(now, "会话/控制状态失效")
                        feedback_check = trial.feedback_envelope.blocker if combined else trial_blocker
                        health = feedback_check(control.check, now) if control.connected else "AOS离线"
                        if combined:
                            trial.speed_warnings = trial.feedback_envelope.warnings(control.check) if not health else []
                        stationary_reason = trial_blocker(control.check, now, stationary=True) if control.connected else "AOS离线"
                        stationary = stationary_reason is None
                        was_busy = trial.busy
                        x = trial.tick(now, health, stationary, stationary_reason)
                        should_send = was_busy
                        motion = control.check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
                        for key, attr in (("LinearX", "peak_x"), ("LinearY", "peak_y"), ("OmegaZ", "peak_yaw")):
                            if finite(motion.get(key)):
                                setattr(trial, attr, max(getattr(trial, attr), abs(motion[key])))
                        if not trial.busy and control.phase == "TRIAL":
                            control.finish("STABLE" if trial.phase == "DONE" else "UNKNOWN", trial.reason)
                    else:
                        should_send = sending  # Final zero once, never a stale nonzero.
                    lock_missed = False
                    sending = bool(trial and trial.busy)
                finally:
                    control.lock.release()
            else:
                lock_missed = True
            if should_send:
                try:
                    if time.monotonic()-now > .02:
                        x = ZERO if combined else 0.
                        lock_missed = True
                    frame = velocity_frame(x, seq) if combined else axis_frame(x, seq, axis)
                    if sock.send(frame) != len(frame):
                        raise OSError("partial dog datagram")
                    axes = tuple(x) if combined else tuple(x if a == axis else 0. for a in ("X", "Y", "Yaw"))
                    recording.emit("dog_sent", axes=axes, seq=seq)
                    seq = (seq+1) % 65536
                    if control.lock.acquire(timeout=.001):
                        try:
                            if control.trial:
                                control.trial.frames += 1
                                control.trial.nonzero_frames += int(any(x) if combined else x != 0.)
                                if combined and not any(x):
                                    control.trial.record_zero_sent(time.monotonic())
                        finally:
                            control.lock.release()
                except OSError:
                    recording.emit("dog_failed", seq=seq)
                    transport_fault = "UDP指令发送失败"
                    lock_missed = True  # Next tick cancels; firmware watchdog remains the fallback.
            try:
                data = sock.recv(8192)
                for response_seq, packet in IdentifiedFrames().feed(data):
                    if packet.get("Items", {}).get("ErrorCode", 0) != 0:
                        recording.emit("dog_rejected", seq=response_seq, error=packet["Items"].get("ErrorCode"))
                        transport_fault = "AOS拒绝轴指令，错误码="+str(packet["Items"].get("ErrorCode"))
                        lock_missed = True
            except BlockingIOError:
                pass
            except (OSError, ValueError, TypeError):
                transport_fault = "UDP通信或响应异常"
                lock_missed = True
        if sending:
            try:
                frame = axis_frame(0., seq)
                if sock.send(frame) != len(frame):
                    raise OSError("partial dog datagram")
                recording.emit("dog_sent", axes=ZERO, seq=seq)
            except OSError:
                recording.emit("dog_failed", seq=seq)


def connection_error_reason(exc):
    """Classify connection failures without logging payloads or credentials."""
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json"
    if isinstance(exc, ValueError):
        message = str(exc)
        if message in {
                "queued input burst", "frame too large", "wrong session",
                "authentication failed", "dual-control capable App required",
                "wrong protocol", "invalid packet", "invalid posture request",
                "invalid dual-control request", "invalid buffered request"}:
            return message
        nonfinite = "Out of range float values are not JSON compliant"
        if message == nonfinite or message.startswith(nonfinite+": "):
            return "nonfinite_status"
    return type(exc).__name__


def configure_g20_socket(conn):
    """Bound kernel buffering as well as the one application-level pending frame.

    Ubuntu doubles SO_SNDBUF: 4096 requests an 8192-byte send queue. A large
    autotuned queue otherwise stores seconds of obsolete status/ticket frames
    on a slow AP, even when serve_connection retains only one partial frame.
    TCP_NOTSENT_LOWAT prevents writable/send wakeups while older bytes are queued.
    This does not extend ticket/command leases or replay any incoming request.
    """
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    if hasattr(socket, "TCP_NOTSENT_LOWAT"):
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NOTSENT_LOWAT, 1)
        except OSError:
            print("G20 TCP_NOTSENT_LOWAT unavailable; bounded SO_SNDBUF retained", flush=True)


def status_in_flight(conn):
    if not isinstance(conn, socket.socket):
        return False
    queued = fcntl.ioctl(conn, termios.TIOCOUTQ, bytes(4))
    return struct.unpack("i", queued)[0] > 0


def call_with_control_clock(control, method, *args):
    """Take processing time after shared-lock acquisition, never before waiting."""
    with control.lock:
        return getattr(control, method)(*args, time.monotonic())


def serve_connection(conn, control, token, stop):
    # The client echoes the latest status ticket. At 10 Hz, ticket scheduling
    # alone consumed up to 100 ms of the fixed 300 ms motion lease. Publish at
    # the input rate and bound the idle receive wait; do not extend any lease.
    conn.settimeout(.01)
    buffer, session = b"", None
    deadline, last_status = time.monotonic()+2, 0.
    outbound = b""
    outbound_started = False
    discard_partial = False
    last_gate = None
    last_gate_log = 0.

    def discard_input(lines, now):
        requests = []
        packets = []
        for line in lines:
            packet = json.loads(line)
            if not isinstance(packet, dict):
                raise ValueError("invalid packet")
            if packet.get("type") != "m20_posture_input_v1":
                raise ValueError("wrong protocol")
            if packet.get("session") != session:
                raise ValueError("wrong session")
            packets.append(packet)
            recording.input_event(packet, dropped=True)
            request = packet.get("request")
            if request is not None:
                if (not isinstance(request, dict) or type(request.get("id")) is not int or
                        request["id"] < 1 or request.get("action") not in control.request_actions):
                    raise ValueError("invalid buffered request")
                requests.append(request)
        with control.lock:
            now = time.monotonic()
            pause = getattr(control, "pause_buffered_input", None)
            recovered = bool(pause and pause(now, packets))
            if not recovered:
                control.reject_buffered_input(now, requests)
        print(json.dumps(dict(event="input_backlog_dropped", count=len(lines),
            zero_output_pause=recovered)), flush=True)

    try:
        while not stop.is_set():
            now = time.monotonic()
            # Only authentication has a disconnect deadline. Once paired, idle
            # or temporarily missing input disables actions, not the connection.
            # The independent 300 ms execution gate is deliberately unchanged.
            if session is None and now > deadline:
                raise TimeoutError("G20 authentication timed out")
            try:
                data = conn.recv(4096)
                if not data:
                    break
                buffer += data
                if len(buffer) > 8192:
                    raise ValueError("frame too large")
                # Never execute a command from a backlog of queued frames.
                lines = buffer.split(b"\n")
                buffer = lines.pop()
                if discard_partial and lines:
                    # Retain the bytes until newline so a split old frame does
                    # not become invalid JSON or execute on the next recv().
                    discard_input(lines[:1], time.monotonic())
                    lines = lines[1:]
                    discard_partial = False
                    last_status = 0.
                if len(lines) > 4:
                    if session is None:
                        raise ValueError("queued input burst")
                    discard_input(lines, time.monotonic())
                    discard_partial = bool(buffer)
                    lines = []
                    last_status = 0.
                for line in lines:
                    packet = json.loads(line)
                    if not isinstance(packet, dict):
                        raise ValueError("invalid packet")
                    if session is None:
                        received = packet.get("token")
                        if (packet.get("type") != "m20_posture_hello_v1" or
                                not isinstance(received, str) or not hmac.compare_digest(received, token)):
                            raise ValueError("authentication failed")
                        capability = getattr(control, "required_capability", None)
                        if capability and packet.get("control_protocol") != capability:
                            raise ValueError("dual-control capable App required")
                        session = control.attach()
                        recording.emit("boundary", reason="G20 connected")
                    else:
                        if packet.get("type") != "m20_posture_input_v1":
                            raise ValueError("wrong protocol")
                        recording.input_event(packet)
                        call_with_control_clock(control, "accept", packet)
            except socket.timeout:
                pass
            now = time.monotonic()
            if session and (not outbound or not outbound_started) and now-last_status >= .05:
                if status_in_flight(conn):
                    outbound = b""
                    continue
                # Keep at most ONE partially written frame. Never accumulate a
                # queue of stale feedback while Wi-Fi is blocked. A partial JSON
                # line must finish before a new snapshot can replace it.
                # A wholly UNSENT frame may be replaced: do not eventually send
                # a ticket which expired while the kernel queue was unwritable.
                status = call_with_control_clock(control, "status")
                dual = status.get("dual")
                if dual:
                    backend = dual["backend"]
                    gate = (dual["mode"], dual["pending_mode"], status["can_confirm_stopped"],
                            dual["confirmation_blocker"], status["input_neutral"],
                            backend["stop_complete"], backend.get("can_confirm_fault", False))
                    if gate != last_gate and now-last_gate_log >= 1.:
                        print(json.dumps(dict(event="g20_confirmation", mode=gate[0], pending=gate[1],
                            allowed=gate[2], blocker=gate[3], neutral=gate[4], arm_stopped=gate[5],
                            arm_recoverable=gate[6], input=control.dog.input_snapshot(now)),
                            ensure_ascii=False), flush=True)
                        last_gate, last_gate_log = gate, now
                outbound = (json.dumps(status, ensure_ascii=False, allow_nan=False,
                                       separators=(",", ":"))+"\n").encode()
                outbound_started = False
                last_status = now
            if outbound:
                try:
                    sent = conn.send(outbound)
                    if sent == 0:
                        raise ConnectionError("G20 write closed")
                    outbound_started = True
                    outbound = outbound[sent:]
                except socket.timeout:
                    # This is backpressure, NOT idle disconnect. Keep reading
                    # and let independent input/feedback freshness gates act.
                    pass
    finally:
        if session:
            recording.emit("boundary", reason="G20 disconnected")
            control.detach(session)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True)
    parser.add_argument("--source-ip", required=True)
    parser.add_argument("--port", type=int, default=5006)
    parser.add_argument("--aos", default="10.21.31.103")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--allow-posture", action="store_true")
    parser.add_argument("--allow-stick-trial", action="store_true",
                        help="single axis <=1s: X ceiling .40/ramp .10 per s; Y/Yaw ceiling .50/ramp .50 per s; no combined motion")
    parser.add_argument("--allow-continuous-teleop", action="store_true",
                        help="explicitly armed continuous X/Y/Yaw, cap 1.0, ramp .50/s; feedback guards retained")
    parser.add_argument("--continuous-feedback-limits", type=float, nargs=3, metavar=("X_M_S", "Y_M_S", "YAW_RAD_S"),
                        help="separately verified measured-speed trip thresholds; NOT normalized command limits")
    parser.add_argument("--continuous-feedback-source", help="required provenance for custom feedback limits")
    arm_modes = parser.add_mutually_exclusive_group()
    arm_modes.add_argument("--arm-preview", action="store_true",
                        help="enable DOG/ARM supervisor; arm outputs are preview only, dog flags still apply")
    arm_modes.add_argument("--arm-feedback-preview", action="store_true",
                        help="read real arm UDP state, preview both devices without motion")
    arm_modes.add_argument("--arm-cartesian-shadow", action="store_true",
                        help="real feedback + calibrated IK/collision planning; NO robot motion")
    arm_modes.add_argument("--arm-live", action="store_true",
                        help="enable real RML63 output only after an explicit App ARM start; requires model review and legacy dog lock")
    parser.add_argument("--arm-project", default="/home/lw/RML63")
    parser.add_argument("--legacy-dog-dir", help="original dog deployment directory; lock shared with its older service")
    parser.add_argument("--arm-model-reviewed", action="store_true",
                        help="operator has verified physical zero and applicability of the existing model after maintenance")
    parser.add_argument("--gripper-disabled", action="store_true",
                        help="disable EG2 gripper polling and actions for an unverified replacement tool")
    parser.add_argument("--arm-feedback-bind", default="192.168.1.10")
    parser.add_argument("--arm-feedback-port", type=int, default=8089)
    parser.add_argument("--arm-ip", default="192.168.1.18")
    args = parser.parse_args()
    if (args.arm_feedback_preview or args.arm_cartesian_shadow) and (args.allow_posture or args.allow_stick_trial or args.allow_continuous_teleop):
        parser.error("real-feedback preview does not permit robot motion flags")
    if args.arm_model_reviewed and not (args.arm_cartesian_shadow or args.arm_live):
        parser.error("--arm-model-reviewed applies only to Cartesian backends")
    if args.arm_live and (not args.arm_model_reviewed or not args.legacy_dog_dir):
        parser.error("--arm-live requires --arm-model-reviewed and --legacy-dog-dir")
    if args.legacy_dog_dir and not Path(args.legacy_dog_dir).is_dir():
        parser.error("legacy dog deployment directory does not exist")
    if args.arm_live and args.allow_stick_trial:
        parser.error("dual live mode uses continuous teleop, not legacy single-axis trials")
    if bool(args.continuous_feedback_limits) != bool(args.continuous_feedback_source):
        parser.error("custom feedback limits and their source must be supplied together")
    try:
        mapping = load_mapping()
        envelope = (FeedbackEnvelope(*args.continuous_feedback_limits, source=args.continuous_feedback_source, policy="stop")
                    if args.continuous_feedback_limits else FeedbackEnvelope())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    token = Path(args.token_file).read_text().strip()
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        parser.error("expected a provisioned 256-bit hex token")
    if (args.allow_stick_trial or args.allow_continuous_teleop) and not args.allow_posture:
        parser.error("walking requires --allow-posture")
    control, stop = Controller(args.allow_posture, args.allow_stick_trial, args.allow_continuous_teleop,
                               envelope, teleop_mapping=mapping), threading.Event()
    print(json.dumps(dict(event="teleop_mapping", teleop_mapping=mapping.snapshot())), flush=True)
    dog_control = control
    dual_mode = args.arm_preview or args.arm_feedback_preview or args.arm_cartesian_shadow or args.arm_live
    managed_arm_backend = args.arm_feedback_preview or args.arm_cartesian_shadow or args.arm_live
    arm_backend = None
    if dual_mode:
        from m20_dual_control import PreviewArmBackend
        from m20_limit_recovery_control import DualController
        if args.arm_cartesian_shadow or args.arm_live:
            from realman_shadow_backend import CartesianBackend
            arm_backend = CartesianBackend(args.arm_project, args.arm_model_reviewed,
                args.arm_feedback_bind, args.arm_ip, args.arm_feedback_port,
                allow_motion=args.arm_live, gripper_disabled=args.gripper_disabled)
        elif args.arm_feedback_preview:
            from realman_feedback_backend import FeedbackPreviewBackend
            arm_backend = FeedbackPreviewBackend(args.arm_feedback_bind, args.arm_feedback_port, args.arm_ip)
        else:
            arm_backend = PreviewArmBackend()
        control = DualController(dog_control, arm_backend)
    legacy = [str(Path(args.legacy_dog_dir)/".m20_posture_test.lock")] if args.legacy_dog_dir else []
    with controller_lease(legacy), open("posture-audit.jsonl", "a", buffering=1) as audit:
        with ExitStack() as resources, socket.socket() as listener:
            if args.arm_live:
                recording.start(recording.socket_path())
                resources.callback(recording.close)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((args.bind, args.port)); listener.listen(1); listener.settimeout(.5)
            if managed_arm_backend:
                resources.callback(arm_backend.close)
                arm_backend.start()
            for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                previous_handler = signal.signal(signum, lambda *_: stop.set())
                resources.callback(signal.signal, signum, previous_handler)
            worker = threading.Thread(target=aos_worker, args=(dog_control, args.aos, stop, audit), daemon=True)
            worker.start()
            stick = None
            if args.allow_stick_trial or args.allow_continuous_teleop:
                stick = threading.Thread(target=stick_worker, args=(dog_control, args.aos, stop), daemon=True)
                stick.start()
            supervisor = None
            if dual_mode:
                def supervise():
                    previous = None
                    previous_gripper = None
                    previous_posture_continuation = None
                    dog_audit = DogTransitionAudit()
                    try:
                        while not stop.is_set():
                            call_with_control_clock(control, "tick")
                            with control.lock:
                                backend_status = control.backend.snapshot(time.monotonic())
                                state = (control.mode, control.pending_mode, control.arm.phase,
                                         control.arm.modifier, control.arm.recenter,
                                         backend_status.get("fault"), control.arm.input_paused)
                                gripper_status = control._gripper_state(time.monotonic())
                                dog_trial = dog_control.trial
                                dog_active = control._dog_input_recoverable() and not dog_trial.input_paused
                                arm_active = control._arm_input_recoverable() and not control.arm.input_paused
                                recording.emit("mode", mode=control.mode, epoch=control.mode_epoch,
                                               active=bool(dog_active or arm_active), pending=control.pending_mode,
                                               arm_phase=control.arm.phase, dog_phase=dog_control.phase,
                                               modifier=control.arm.modifier, reason=control.reason,
                                               teleop_mapping=dog_control.teleop_mapping.snapshot())
                                dog_transition = dog_audit.capture(dog_control, time.monotonic())
                                posture_continuation = getattr(control, "posture_activation_diagnostics", None)
                                posture_continuation = dict(posture_continuation) if posture_continuation else None
                            if dog_transition is not None:
                                print(json.dumps(dog_transition, ensure_ascii=False), flush=True)
                            if posture_continuation != previous_posture_continuation:
                                if posture_continuation is not None:
                                    print(json.dumps(dict(event="posture_continuation", **posture_continuation),
                                                     ensure_ascii=False), flush=True)
                                previous_posture_continuation = posture_continuation
                            if state != previous:
                                print(json.dumps(dict(event="dual_state", mode=state[0],
                                    pending_mode=state[1], arm_phase=state[2], modifier=state[3],
                                    recenter=state[4], arm_fault=state[5],
                                    arm_input_paused=state[6], arm_input_reason=control.arm.reason,
                                    arm_commands=backend_status.get("command_count"),
                                    arm_stop_diagnostics=control.arm_stop_diagnostics,
                                    switch_cancel_reason=control.switch_cancel_reason,
                                    cancel_diagnostics=control.cancel_diagnostics), ensure_ascii=False), flush=True)
                                previous = state
                            gripper_state = (gripper_status.get("state"), gripper_status.get("busy"),
                                             gripper_status.get("command_count"))
                            if gripper_state != previous_gripper:
                                print(json.dumps(dict(event="gripper_state", **gripper_status),
                                                 ensure_ascii=False), flush=True)
                                previous_gripper = gripper_state
                            stop.wait(.05)
                    except Exception as exc:
                        with control.lock:
                            control._stop_all(time.monotonic(), "监督线程异常")
                        print("Dual supervisor failed: "+type(exc).__name__, flush=True)
                        stop.set()
                supervisor = threading.Thread(target=supervise, daemon=True)
                supervisor.start()
            print("POSTURE SERVICE {}:{} enabled={} bounded_stick_trial={}".format(args.bind, args.port, args.allow_posture, args.allow_stick_trial), flush=True)
            try:
                while not stop.is_set():
                    try:
                        conn, peer = listener.accept()
                    except socket.timeout:
                        continue
                    with conn:
                        if peer[0] != args.source_ip:
                            continue
                        try:
                            configure_g20_socket(conn)
                            serve_connection(conn, control, token, stop)
                        except (OSError, ValueError, TypeError, RecursionError) as exc:
                            # Do not include untrusted packet content or the token.
                            print("G20 connection error: {}; reason={}; no automatic action/retry".format(
                                type(exc).__name__, connection_error_reason(exc)), flush=True)
                        finally:
                            print("G20 connection ended; service remains running; no action retry", flush=True)
            except KeyboardInterrupt:
                pass
            finally:
                if arm_backend:
                    arm_backend.request_stop()
                stop.set(); worker.join(4)
                if stick:
                    stick.join(2)
                if supervisor:
                    supervisor.join(2)
                    control.backend.request_stop()
                print("Service stopped; an already accepted posture is NOT undone.", flush=True)


if __name__ == "__main__":
    main()
