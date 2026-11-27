#!/usr/bin/env python3
"""Supervised LAN posture service, optional bounded single-axis commissioning.

TCP 5006 is separate from diagnostic UDP 5005. Paired token + source IP + fresh
server tickets + monotonic per-connection IDs prevent accidental/replayed requests.
Token transport is plaintext: use ONLY on a trusted isolated LAN, not the Internet.
Default CHECK_ONLY; --allow-posture explicitly enables onsite button testing.
Disconnect cancels unsent requests, NEVER attempts to undo an executing posture.
UNKNOWN faults remain latched. Ordinary continuous-teleop stops keep zero output
and require an onsite confirmation; speed estimates are not the release gate.
--allow-stick-trial permits individually selected X/Y/Yaw pulses, never free walking.
--allow-continuous-teleop enables an explicit neutral/standstill-checked session,
not automatic motion. Low-speed reference thresholds warn by default.
"""
import argparse
from collections import deque
import fcntl
import hmac
import json
import math
from pathlib import Path
import secrets
import socket
import threading
import time

from m20_posture_test import ACTIONS, IdentifiedFrames, PostureCheck, finite, posture_frame, STATIONARY_LINEAR_X_LIMIT
from m20_status import heartbeat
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
        for key, limit in (("LinearX", STATIONARY_LINEAR_X_LIMIT), ("LinearY", .02), ("OmegaZ", .05)):
            good = good and finite(motion.get(key)) and abs(motion[key]) <= limit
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
    def __init__(self, enabled=False, allow_stick_trial=False, allow_continuous_teleop=False,
                 continuous_feedback_envelope=None):
        self.lock = threading.RLock()
        self.enabled = enabled
        self.trial_enabled = enabled and allow_stick_trial
        self.continuous_enabled = enabled and allow_continuous_teleop
        self.continuous_feedback_envelope = continuous_feedback_envelope or FeedbackEnvelope()
        self.trial_worker_ready = False
        self.trial = None
        self.session = None
        self.input_at = None
        self.input_neutral = False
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

    def attach(self):
        with self.lock:
            self.session = secrets.token_hex(16)
            self.input_at = None
            self.input_neutral = False
            self.last_id = 0
            self.tickets.clear()
            self.manual_still_until = -1.
            return self.session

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
        if phase == "REJECTED" and self.job and self.job.get("previous_stop") is not None:
            self.trial = self.job["previous_stop"]
        self.phase, self.reason = phase, reason
        self.event += 1
        self.job = None

    def input_ok(self, now):
        return (self.session is not None and self.input_at is not None and
                0 <= now-self.input_at <= .30 and self.input_neutral)

    def manual_still_valid(self, now):
        return now <= self.manual_still_until and self.input_ok(now)

    def confirmation_blocker(self, now):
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
                    request["id"] < 1 or request.get("action") not in (*ACTIONS, *WALK_ACTIONS, "teleop-stop", "confirm-stopped")):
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
            if self.phase in ("CHECKING", "EXECUTING", "TRIAL", "UNKNOWN") or (self.trial and self.trial.busy):
                return  # Cannot replace active work or clear an unknown outcome.
            self.request_id, self.request_action = rid, request["action"]
            self.request_session = self.session
            if not self.enabled or not self.connected or not self.input_ok(now):
                self.finish("REJECTED", "未发送：未启用/反馈离线/输入过期/按键或摇杆未回中")
                return
            human_confirmed = self.manual_still_valid(now) and request["action"] in ("teleop-start", "lie-down")
            previous_stop = self.trial if human_confirmed else None
            if request["action"] in WALK_ACTIONS:
                allowed = self.continuous_enabled if request["action"] == "teleop-start" else self.trial_enabled
                if not allowed or not self.trial_worker_ready or self.walking_preflight(now, request["action"] == "teleop-start", human_confirmed):
                    self.finish("REJECTED", "单次推杆未开放或站立/常规模式/基础步态/静止检查未通过")
                    return
                self.trial = ContinuousTeleop(self.continuous_feedback_envelope) if request["action"] == "teleop-start" else StickTrial(TRIAL_ACTIONS[request["action"]])
                self.trial.receive(packet, now, ticket_at)
                self.check.action = "lie-down"  # Reuse stationary-state preflight, NEVER send this posture.
            else:
                self.check.action = request["action"]
            self.check.sent_at = self.check.command_id = None
            self.check.ack = self.check.target_seen = False
            self.check.still_since = None
            self.stability = Stability()
            self.job = {"session": self.session, "started": now, "human_confirmed": human_confirmed,
                        "previous_stop": previous_stop}
            self.manual_still_until = -1.  # Single-use authorization, not a permanent override.
            self.phase, self.reason = "CHECKING", "检查静止、状态和电量；尚未发送"
            self.event += 1

    def status(self, now):
        with self.lock:
            ticket = secrets.token_hex(16)
            self.tickets.append((ticket, now))
            basic = self.check.reports.get(6, (0, {}))[1].get("BasicStatus", {})
            motion = self.check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
            health = self.check.common_blocker(now) if self.connected else "AOS disconnected"
            input_fresh = (self.input_at is not None and 0 <= now-self.input_at <= .30)
            unlocked = (self.enabled and not health and self.input_ok(now) and
                        self.phase not in ("CHECKING", "EXECUTING", "TRIAL", "UNKNOWN") and
                        not (self.trial and self.trial.busy))
            state = basic.get("MotionState")
            return {"type": "m20_posture_status_v1", "session": self.session, "ticket": ticket,
                    "enabled": self.enabled, "phase": self.phase, "reason": self.reason,
                    "event": self.event,
                    "request_id": self.request_id if self.request_session == self.session else 0,
                    "action": self.request_action,
                    "state": state, "height": motion.get("Height"), "health": health,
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
                next_beat, last_packet = 0., time.monotonic()
                while not stop.is_set():
                    with control.lock:
                        if control.event != logged_event:
                            basic = control.check.reports.get(6, (0, {}))[1].get("BasicStatus", {})
                            motion = control.check.reports.get(4, (0, {}))[1].get("MotionStatus", {})
                            entry = {"phase": control.phase, "reason": control.reason,
                                     "request_id": control.request_id, "action": control.request_action,
                                     "state": basic.get("MotionState"), "height": motion.get("Height"),
                                     "trial": control.trial.snapshot() if control.trial else None,
                                     "time": time.time()}
                            audit.write(json.dumps(entry, ensure_ascii=False)+"\n"); audit.flush()
                            print(json.dumps(entry, ensure_ascii=False), flush=True)
                            logged_event = control.event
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
                                control.check.observe(frame_id, packet, last_packet)
                    except socket.timeout:
                        pass
                    now = time.monotonic()
                    with control.lock:
                        check = control.check
                        if control.phase == "CHECKING":
                            if not control.input_ok(now) or control.job["session"] != control.session:
                                control.finish("REJECTED", "输入中断或未回中，未发送动作")
                                continue
                            human_confirmed = control.job.get("human_confirmed", False)
                            blocker = check.preflight(now, require_stationary=not human_confirmed)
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
                            check.mark_sending(seq, now, require_stationary=not human_confirmed)
                            control.phase, control.reason = "EXECUTING", "执行中：等待目标状态和持续稳定反馈"
                            control.event += 1
                            sock.sendall(posture_frame(check.action, seq)); seq = (seq+1) % 65536
                        elif control.phase == "EXECUTING":
                            if control.stability.update(check, now):
                                control.finish("STABLE", "姿态反馈稳定，请现场确认；行走输出关闭")
                            elif check.common_blocker(now) or now-check.sent_at > 20:
                                control.finish("UNKNOWN", "动作已下发但结果不确定；现场检查，禁止重试，请重启服务前确认姿态")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            with control.lock:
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
                    sock.send(velocity_frame(x, seq) if combined else axis_frame(x, seq, axis)); seq = (seq+1) % 65536
                    if control.lock.acquire(timeout=.001):
                        try:
                            if control.trial:
                                control.trial.frames += 1
                                control.trial.nonzero_frames += int(any(x) if combined else x != 0.)
                                if combined and not any(x):
                                    control.trial.last_zero_sent_at = time.monotonic()
                        finally:
                            control.lock.release()
                except OSError:
                    transport_fault = "UDP指令发送失败"
                    lock_missed = True  # Next tick cancels; firmware watchdog remains the fallback.
            try:
                data = sock.recv(8192)
                for _, packet in IdentifiedFrames().feed(data):
                    if packet.get("Items", {}).get("ErrorCode", 0) != 0:
                        transport_fault = "AOS拒绝轴指令，错误码="+str(packet["Items"].get("ErrorCode"))
                        lock_missed = True
            except BlockingIOError:
                pass
            except (OSError, ValueError, TypeError):
                transport_fault = "UDP通信或响应异常"
                lock_missed = True
        if sending:
            try:
                sock.send(axis_frame(0., seq))
            except OSError:
                pass


def serve_connection(conn, control, token, stop):
    conn.settimeout(.05)
    buffer, session = b"", None
    deadline, last_status = time.monotonic()+2, 0.
    outbound = b""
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
                if len(lines) > 4:
                    raise ValueError("queued input burst")
                for line in lines:
                    packet = json.loads(line)
                    if not isinstance(packet, dict):
                        raise ValueError("invalid packet")
                    if session is None:
                        received = packet.get("token")
                        if (packet.get("type") != "m20_posture_hello_v1" or
                                not isinstance(received, str) or not hmac.compare_digest(received, token)):
                            raise ValueError("authentication failed")
                        session = control.attach()
                    else:
                        if packet.get("type") != "m20_posture_input_v1":
                            raise ValueError("wrong protocol")
                        control.accept(packet, time.monotonic())
            except socket.timeout:
                pass
            now = time.monotonic()
            if session and not outbound and now-last_status >= .1:
                # Keep at most ONE partially written frame. Never accumulate a
                # queue of stale feedback while Wi-Fi is blocked. A partial JSON
                # line must finish before a new snapshot can replace it.
                outbound = (json.dumps(control.status(now), ensure_ascii=False, allow_nan=False)+"\n").encode()
                last_status = now
            if outbound:
                try:
                    sent = conn.send(outbound)
                    if sent == 0:
                        raise ConnectionError("G20 write closed")
                    outbound = outbound[sent:]
                except socket.timeout:
                    # This is backpressure, NOT idle disconnect. Keep reading
                    # and let independent input/feedback freshness gates act.
                    pass
    finally:
        if session:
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
    args = parser.parse_args()
    if bool(args.continuous_feedback_limits) != bool(args.continuous_feedback_source):
        parser.error("custom feedback limits and their source must be supplied together")
    try:
        envelope = (FeedbackEnvelope(*args.continuous_feedback_limits, source=args.continuous_feedback_source, policy="stop")
                    if args.continuous_feedback_limits else FeedbackEnvelope())
    except ValueError as exc:
        parser.error(str(exc))
    token = Path(args.token_file).read_text().strip()
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        parser.error("expected a provisioned 256-bit hex token")
    if (args.allow_stick_trial or args.allow_continuous_teleop) and not args.allow_posture:
        parser.error("walking requires --allow-posture")
    control, stop = Controller(args.allow_posture, args.allow_stick_trial, args.allow_continuous_teleop, envelope), threading.Event()
    # Shared with the one-shot test tool when run in the same deployment directory.
    with open(".m20_posture_test.lock", "a") as lock, open("posture-audit.jsonl", "a", buffering=1) as audit:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((args.bind, args.port)); listener.listen(1); listener.settimeout(.5)
            worker = threading.Thread(target=aos_worker, args=(control, args.aos, stop, audit), daemon=True)
            worker.start()
            stick = None
            if args.allow_stick_trial or args.allow_continuous_teleop:
                stick = threading.Thread(target=stick_worker, args=(control, args.aos, stop), daemon=True)
                stick.start()
            print("POSTURE SERVICE {}:{} enabled={} bounded_stick_trial={}".format(args.bind, args.port, args.allow_posture, args.allow_stick_trial), flush=True)
            try:
                while True:
                    try:
                        conn, peer = listener.accept()
                    except socket.timeout:
                        continue
                    with conn:
                        if peer[0] != args.source_ip:
                            continue
                        try:
                            serve_connection(conn, control, token, stop)
                        except (OSError, ValueError, TypeError, RecursionError) as exc:
                            # Do not include untrusted packet content or the token.
                            print("G20 connection error: {}; no automatic action/retry".format(type(exc).__name__), flush=True)
                        finally:
                            print("G20 connection ended; service remains running; no action retry", flush=True)
            except KeyboardInterrupt:
                pass
            finally:
                stop.set(); worker.join(4)
                if stick:
                    stick.join(2)
                print("Service stopped; an already accepted posture is NOT undone.", flush=True)


if __name__ == "__main__":
    main()
