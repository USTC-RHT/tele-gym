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
               "gripper-initialize", "gripper-open", "gripper-close", "stick-test", "stick-side", "stick-turn",
               "select-dog", "select-arm", "set-arm-orientation", "arm-stow", "arm-limit-recover")
    emit("input", axes=tuple(axes) if isinstance(axes, list) and len(axes) == 4
         and all(type(x) in (int, float) for x in axes) else None,
         keys=tuple(k for k in keys if k in ("L1","L2","R1","R2","STOP","HOME","PUMP","CAMERA"))
         if isinstance(keys, list) else None,
         sample_age_ms=packet.get("sample_age_ms") if type(packet.get("sample_age_ms")) in (float, int) else None,
         valid=packet.get("valid") is True, backlog_discarded=dropped,
         request=req["action"] if isinstance(req, dict) and req.get("action") in actions else None,
         orientation_enabled=req.get("enabled") if isinstance(req, dict) and
         req.get("action") == "set-arm-orientation" and type(req.get("enabled")) is bool else None)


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
                    if kind in ("arm_wire", "gripper_wire", "arm_stow_wire", "arm_limit_recovery_wire"):
                        payload = json.loads(data.pop("wire"))
                        ok = data.pop("ok")
                        if kind in ("arm_stow_wire", "arm_limit_recovery_wire"):
                            if payload.get("command") != "movej":
                                raise ValueError("Unexpected stow motion frame")
                            prefix = 'arm_stow' if kind == 'arm_stow_wire' else 'arm_limit_recovery'
                            kind = prefix+('_sent' if ok else '_failed')
                            data.update(command_type="movej", joint_mdeg=payload["joint"],
                                        speed_percent=payload["v"],
                                        trajectory_connect=payload["trajectory_connect"])
                        elif kind == "arm_wire":
                            command = payload["command"]
                            if command in ("movej_canfd", "movej_follow"):
                                kind = "arm_sent"
                                data["joint_mdeg"] = payload["joint"]
                            elif command == "movep_follow":
                                kind = "arm_sent"
                                # Preserve the actual controller pose encoding;
                                # never invent joints for a Cartesian action.
                                data["pose_quat"] = payload["pose_quat"]
                            elif command == "set_arm_stop":
                                kind = "arm_stop"
                            else:
                                raise ValueError("Unexpected arm stream/stop frame")
                            data["command_type"] = command
                        else:
                            kind = "gripper_sent"
                            data.update(payload)
                        if not ok and kind not in ("arm_stow_failed", "arm_limit_recovery_failed"):
                            kind = "gripper_failed" if kind == "gripper_sent" else "arm_failed"
                    event = dict(v=1, producer=producer, seq=seq, dropped=self.dropped+send_losses,
                                 kind=kind, t_ns=stamp, data=data)
                    sock.sendto(json.dumps(event, separators=(",", ":"), allow_nan=False).encode(), self.path)
                except (OSError, ValueError, TypeError, KeyError):
                    send_losses += 1
