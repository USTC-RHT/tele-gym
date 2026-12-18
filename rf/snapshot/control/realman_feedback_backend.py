"""Receive existing RML63 UDP feedback; never send a robot command.

Uses kernel receive times so queued telemetry cannot revive an expired state.
This is a commissioning backend, not the eventual motion sender.
"""
import json
import socket
import struct
import threading
import time

from m20_record_events import emit
from realman_state import decode_feedback
from realman_teleop import ZERO


class FeedbackPreviewBackend:
    simulation = True

    def __init__(self, bind="192.168.1.10", port=8089, peer="192.168.1.18"):
        self.bind, self.port, self.peer = bind, port, peer
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._socket = None
        self._feedback = None
        self._fault = None
        self._twist, self._until = ZERO, -1.

    def start(self):
        if self._thread is not None:
            raise RuntimeError("feedback receiver already started")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Linux SO_TIMESTAMPNS (old ABI); mini PC is 64-bit Linux.
            sock.setsockopt(socket.SOL_SOCKET, 35, 1)
            sock.bind((self.bind, self.port))
            sock.settimeout(.05)
        except BaseException:
            sock.close()
            raise
        self._socket = sock
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def ingest(self, data, peer, received_at, now, kernel_ns=None):
        """Validate timestamp and payload before replacing authoritative state."""
        if peer != self.peer:
            return False
        try:
            feedback = decode_feedback(json.loads(data), received_at)
            if not 0 <= now-received_at <= .15:
                raise ValueError("stale telemetry")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            with self._lock:
                self._feedback = None
                self._fault = "机械臂反馈格式或接收时间无效"
            return False
        with self._lock:
            self._feedback, self._fault = feedback, None
        emit("arm_feedback", q=feedback.joints, enabled=feedback.enabled, errors=feedback.joint_errors,
             system_errors=feedback.system_errors, kernel_realtime_ns=kernel_ns,
             rx_mono_ns=int(received_at * 1e9), read_mono_ns=int(now * 1e9),
             joint_speed_raw=feedback.joint_speed_raw, joint_speed_deg_s=feedback.joint_speed_deg_s,
             joint_speed_source=("controller_udp_gen3_0.01_deg_s"
                                 if feedback.joint_speed_raw is not None else None))
        return True

    def _run(self):
        try:
            while not self._stop.is_set():
                try:
                    data, anc, flags, peer = self._socket.recvmsg(16384, socket.CMSG_SPACE(struct.calcsize("@ll")))
                except socket.timeout:
                    continue
                if peer[0] != self.peer:
                    continue
                now = time.monotonic()
                realtime = time.time()
                stamp = None
                for level, kind, value in anc:
                    if level == socket.SOL_SOCKET and kind == 35 and len(value) == struct.calcsize("@ll"):
                        sec, ns = struct.unpack("@ll", value)
                        if 0 <= ns < 1000000000:
                            stamp = sec+ns/1e9
                if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or stamp is None:
                    self.ingest(b"", self.peer, now, now)
                    continue
                age = realtime-stamp
                # A clock correction invalidates this frame rather than making it fresh.
                self.ingest(data, peer[0], now-age, now, sec*1000000000+ns)
        except Exception as exc:
            with self._lock:
                self._feedback = None
                self._fault = "机械臂反馈接收线程退出："+type(exc).__name__

    def submit(self, twist, valid_until):
        with self._lock:
            self._twist, self._until = tuple(twist), valid_until

    def read_feedback(self):
        with self._lock:
            return self._feedback, self._fault

    def request_stop(self):
        with self._lock:
            self._twist, self._until = ZERO, -1.

    def snapshot(self, now):
        with self._lock:
            feedback = self._feedback
            fault = self._fault or (feedback.blocker(now) if feedback else "等待机械臂真实 UDP 反馈")
            if now > self._until or fault:
                self._twist = ZERO
            return dict(ready=fault is None, fault=fault,
                        stop_complete=not any(self._twist), simulation=True,
                        name="真实反馈预览 — 不发送机械臂命令", twist=list(self._twist),
                        feedback_age_s=None if feedback is None else round(now-feedback.at, 4),
                        joint_enabled=None if feedback is None else list(feedback.enabled),
                        joint_errors=None if feedback is None else list(feedback.joint_errors),
                        joint_position_rad=None if feedback is None else list(feedback.joints))

    def close(self):
        self.request_stop()
        self._stop.set()
        if self._thread:
            self._thread.join(1.)
        if self._socket:
            self._socket.close()
