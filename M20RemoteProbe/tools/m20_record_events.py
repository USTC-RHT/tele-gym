"""Optional telemetry outlet. Only the daemon thread serializes or touches IPC."""
import json
import os
import queue
import socket
import threading
import time
import uuid

_sink = None


def socket_path():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid()),
                        "m20-record", "events.sock")


def emit(kind, **data):
    sink = _sink
    if sink is not None:
        sink.offer(kind, data)


def input_event(packet, dropped=False):
    if _sink is None:
        return
    # Never copy the envelope, credentials, or user-supplied arbitrary strings.
    axes = packet.get("axes")
    keys = packet.get("pressed")
    req = packet.get("request")
    actions = ("stand", "wake", "lie-down", "teleop-start", "teleop-stop", "confirm-stopped",
               "gripper-initialize", "gripper-open", "gripper-close", "stick-test", "stick-side", "stick-turn")
    emit("input", axes=tuple(axes) if isinstance(axes, list) and len(axes) == 4
         and all(type(x) in (int, float) for x in axes) else None,
         keys=tuple(k for k in keys if k in ("L1","L2","R1","R2","STOP","HOME","PUMP","CAMERA"))
         if isinstance(keys, list) else None,
         sample_age_ms=packet.get("sample_age_ms") if type(packet.get("sample_age_ms")) in (float, int) else None,
         valid=packet.get("valid") is True, backlog_discarded=dropped,
         request=req["action"] if isinstance(req, dict) and req.get("action") in actions else None)


def start(path):
    global _sink
    if not path:
        return
    sink = Outlet(path)
    sink.thread.start()
    _sink = sink


def close():
    global _sink
    sink, _sink = _sink, None
    if sink:
        sink.stopped.set()
        sink.thread.join(timeout=1)


class Outlet:
    def __init__(self, path):
        self.path = path
        self.events = queue.Queue(maxsize=1024)
        self.dropped = 0
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, name="dataset-events", daemon=True)

    def offer(self, kind, data):
        try:
            self.events.put_nowait((time.monotonic_ns(), kind, data))
        except queue.Full:
            self.dropped += 1

    def run(self):
        producer = uuid.uuid4().hex
        seq = send_losses = 0
        beat = time.monotonic()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(.05)
            while not self.stopped.is_set():
                if time.monotonic() >= beat:
                    self.offer("heartbeat", {"utc_ns": time.time_ns()})
                    beat = time.monotonic() + .4
                try:
                    stamp, kind, data = self.events.get(timeout=min(.4, max(.001, beat-time.monotonic())))
                except queue.Empty:
                    continue
                seq += 1
                try:
                    # Decode only immutable, locally generated controller frames.
                    if kind in ("arm_wire", "gripper_wire"):
                        payload = json.loads(data.pop("wire"))
                        ok = data.pop("ok")
                        if kind == "arm_wire":
                            kind = "arm_sent" if payload["command"] == "movej_canfd" else "arm_stop"
                            if kind == "arm_sent":
                                data["joint_mdeg"] = payload["joint"]
                        else:
                            kind = "gripper_sent"
                            data.update(payload)
                        if not ok:
                            kind = "gripper_failed" if kind == "gripper_sent" else "arm_failed"
                    event = dict(v=1, producer=producer, seq=seq, dropped=self.dropped+send_losses,
                                 kind=kind, t_ns=stamp, data=data)
                    sock.sendto(json.dumps(event, separators=(",", ":"), allow_nan=False).encode(), self.path)
                except (OSError, ValueError, TypeError, KeyError):
                    send_losses += 1
