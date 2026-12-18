#!/usr/bin/env python3
"""G20 -> dog-only DISPLAY preview + optional read-only AOS telemetry.

NO motion/state/mode commands, no standing up, no hardware emergency stop.
g20_probe_v1 is unauthenticated diagnostic telemetry, NOT a production control
protocol. Outputs must NOT be piped into a hardware driver. AOS status is shown
separately: input rehearsal is permitted with the dog idle, not permission to move.
"""
import argparse
import json
import math
import socket
import time

from m20_status import StatusMonitor
from udp_probe_receiver import decode_packet


def shape(x):
    return math.copysign(((abs(x)-.12)/.88)**2, x) if abs(x) > .12 else 0.


class DogPreview:
    """Pure input state machine. All values are normalized ratios, NOT m/s."""
    TIMEOUT = .30
    CAP = .05
    SLEW = .10  # normalized units / second; only increases are ramped by tick

    def __init__(self, source_ip, hold_r1=False):
        self.source_ip = source_ip
        self.hold_r1 = hold_r1
        self.require_select = hold_r1
        self.neutral_since = None
        self.offset_min = None
        self.last_wire_rx = None
        self.last_wire_sent = None
        self.wire_seq = 0
        self.diag = {}
        self.last_anomaly = None
        self.max_loop_gap_ms = 0.
        self.request_id = 0
        self.request_notice = None
        self.last_rejection = None
        self.axes = None
        self.identity = None
        self.seq = 0
        self.sent_ms = None
        self.last_rx = None
        self.last_tick = None
        self.state = "DISARMED"
        self.reason = "center sticks to start DIRECT preview (no R1 required)" if not hold_r1 else "select DOG with L1"
        self.selected = False
        self.buttons = set()
        self.target = (0., 0., 0.)
        self.intent = (0., 0., 0.)
        self.count = self.ignored = self.gaps = 0
        self.max_gap = 0.

    def ignore(self, reason):
        self.ignored += 1
        self.last_rejection = reason

    def disarm(self, reason, deselect=False):
        self.state, self.reason = "DISARMED", reason
        self.intent = self.target = (0., 0., 0.)
        self.neutral_since = None
        if deselect:
            self.selected = False

    def receive(self, data, peer, now):
        self.tick(now)
        if peer[0] != self.source_ip:
            self.ignore("source IP mismatch: expected {}, received {}".format(self.source_ip, peer[0]))
            return
        if self.identity is not None and peer != self.identity[0]:
            self.ignore("sender port changed: restart preview receiver after restarting App UDP")
            return
        try:
            p = decode_packet(data)
            if self.identity is None and (not p["valid"] or p["pressed"] or
                    max(abs(p["axes"][k]) for k in ("lx", "ly", "rx", "ry")) > .12):
                self.ignore("first packet must be valid with all buttons released and sticks centered")
                return
            if self.identity is not None and (peer, p["session"]) != self.identity:
                self.ignore("sender session changed: restart preview receiver after restarting App UDP")
                return
            if p["seq"] <= self.seq:
                self.ignore("duplicate/out-of-order packet")
                return
            sent = p.get("sent_elapsed_ms")
            if type(sent) is not int or sent < 0:
                raise ValueError("invalid source clock")
            if self.sent_ms is not None and sent <= self.sent_ms:
                raise ValueError("non-increasing source clock")
            if p["seq"] <= self.wire_seq:
                self.ignored += 1
                return
            offset = now*1000 - sent
            if self.offset_min is None:
                self.offset_min = offset
            self.offset_min = min(self.offset_min, offset)
            lag = max(0., offset-self.offset_min)
            self.diag = {
                "rx_gap_ms": None if self.last_wire_rx is None else round((now-self.last_wire_rx)*1000, 2),
                "source_gap_ms": None if self.last_wire_sent is None else sent-self.last_wire_sent,
                "relative_lag_ms": round(lag, 2), "sample_age_ms": p.get("sample_age_ms"),
                "source_timing": p.get("timing"), "last_wire_seq": p["seq"]}
            self.last_wire_rx, self.last_wire_sent, self.wire_seq = now, sent, p["seq"]
            if (self.diag["rx_gap_ms"] or 0) > 250 or lag > 150:
                self.last_anomaly = dict(self.diag, observed_monotonic_s=round(now, 3))
            if lag > 200:
                raise ValueError("excess transport/receiver delay (>200ms above baseline)")
            if not p["valid"]:
                raise ValueError("G20 SDK data invalid")
            age = p.get("sample_age_ms")
            if type(age) not in (float, int) or not math.isfinite(age) or not 0 <= age <= 200:
                raise ValueError("G20 SDK sample stale/invalid")
            axes = tuple(p["axes"][k] for k in ("lx", "ly", "rx", "ry"))
            buttons = set(p["pressed"])
            neutral = max(abs(x) for x in axes) <= .12
            if self.identity is None:
                if buttons or not neutral:
                    self.ignored += 1
                    return
                self.identity = (peer, p["session"])
            if self.last_rx is not None:
                self.max_gap = max(self.max_gap, now-self.last_rx)
            if self.seq:
                self.gaps += p["seq"]-self.seq-1
            self.seq, self.sent_ms, self.last_rx = p["seq"], sent, now
            self.count += 1
            previous_buttons = self.buttons
            self.buttons = buttons
            self.axes = axes
            request = p.get("preview_request")
            if request is not None:
                if (not isinstance(request, dict) or request.get("name") not in ("STAND", "LIE_DOWN")
                        or type(request.get("id")) is not int or request["id"] < 1
                        or type(request.get("created_elapsed_ms")) is not int):
                    raise ValueError("invalid preview request")
                request_age = sent-request["created_elapsed_ms"]
                if request["id"] > self.request_id:
                    self.request_id = request["id"]
                    name = request["name"]
                    self.request_notice = ("{} request #{}: DISPLAY ONLY, NOT EXECUTED".format(name, self.request_id)
                                           if 0 <= request_age <= 1000 and neutral and not buttons
                                           else "{} request rejected: stale or sticks/buttons not neutral".format(name))
                    self.require_select = True
                    self.disarm("posture request preview; release buttons, center sticks, then press L1 to resume", deselect=True)
                    return
            if not self.hold_r1:
                self._direct(buttons, previous_buttons, axes, neutral, now)
                return
            if "STOP" in buttons:
                self.disarm("STOP held: reselect DOG with L1", deselect=True)
                return
            if buttons - {"L1", "R1"}:
                self.disarm("unmapped button: release all and reselect L1", deselect=True)
                return
            if "L1" in buttons:
                if "R1" in buttons or not neutral:
                    self.disarm("mode selection requires neutral and R1 released", deselect=True)
                elif "L1" not in previous_buttons:
                    self.selected = True
                    self.state, self.reason = "READY", "DOG preview selected"
                    self.target = self.intent = (0., 0., 0.)
                return
            if "R1" not in buttons:
                self.disarm("R1 released; recenter to rearm")
                if self.selected and neutral:
                    self.state, self.reason = "READY", "neutral and released"
                return
            if not self.selected or self.state not in ("READY", "ACTIVE"):
                self.disarm("release R1 and recenter before rearming")
                return
            self.state, self.reason = "ACTIVE", "PREVIEW ONLY: R1 held"
            x, y, yaw = shape(axes[1]), shape(axes[0]), shape(axes[2])
            norm = max(1., math.hypot(x, y))
            self.target = (self.CAP*x/norm, self.CAP*y/norm, self.CAP*yaw)
        except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError) as exc:
            self.ignore(str(exc))
            # Conservative for malformed data from the pinned sender, never keep old intent.
            self.disarm("invalid/stale input: {}; recenter".format(exc))

    def _direct(self, buttons, previous_buttons, axes, neutral, now):
        if "STOP" in buttons or buttons - {"L1", "R1"}:
            self.require_select = True
            self.disarm("STOP/unmapped button: center sticks and press L1 to resume", deselect=True)
            return
        if "L1" in buttons:
            if not neutral:
                self.disarm("L1 pressed before neutral: center ALL sticks, release L1, then press L1 again")
            elif "L1" not in previous_buttons:
                self.require_select = False
                self.selected = True
                self.state, self.reason = "READY", "DIRECT preview resumed; R1 not required"
                self.intent = self.target = (0.,)*3
            elif self.state == "DISARMED" or self.require_select:
                self.disarm("L1 already held: release L1, keep sticks centered, then press L1 again")
            return
        if self.require_select:
            self.disarm("cancelled: center sticks and press L1 to resume", deselect=True)
            return
        if self.state == "DISARMED":
            if not neutral:
                self.neutral_since = None
                self.reason = "DIRECT preview blocked: recenter sticks for 300ms"
                return
            if self.neutral_since is None:
                self.neutral_since = now
            if now-self.neutral_since < .30:
                self.reason = "waiting for 300ms of fresh neutral input"
                return
            self.selected = True
            self.state, self.reason = "READY", "DIRECT preview ready; no R1 required"
        if neutral:
            self.state, self.reason = "READY", "sticks centered; intent zero"
            self.intent = self.target = (0.,)*3
            return
        self.state, self.reason = "ACTIVE", "DIRECT PREVIEW ONLY; R1 not required"
        x, y, yaw = shape(axes[1]), shape(axes[0]), shape(axes[2])
        norm = max(1., math.hypot(x, y))
        self.target = (self.CAP*x/norm, self.CAP*y/norm, self.CAP*yaw)

    def tick(self, now):
        if not math.isfinite(now) or now < 0:
            self.disarm("invalid local clock", deselect=True)
            return
        if self.last_tick is not None and now < self.last_tick:
            self.disarm("clock moved backwards", deselect=True)
            self.last_tick = now
            return
        dt = min(.05, max(0., now-self.last_tick)) if self.last_tick is not None else 0.
        if self.last_tick is not None:
            self.max_loop_gap_ms = max(self.max_loop_gap_ms, (now-self.last_tick)*1000)
        self.last_tick = now
        if self.last_rx is not None and now-self.last_rx > self.TIMEOUT:
            self.disarm("input timeout; recenter sticks before resuming")
        if self.state != "ACTIVE":
            self.intent = (0., 0., 0.)
            return
        step = self.SLEW * dt
        self.intent = tuple(a+max(-step, min(step, b-a)) for a, b in zip(self.intent, self.target))

    def snapshot(self, now):
        return {"preview_only": True, "motion_commands_sent": 0,
                "state": self.state, "reason": self.reason,
                "axis_ratio_X_Y_Yaw": [round(v, 4) for v in self.intent],
                "last_buttons": sorted(self.buttons),
                "last_axes_lx_ly_rx_ry": self.axes,
                "last_rejection": self.last_rejection,
                "input_age_ms": None if self.last_rx is None else round((now-self.last_rx)*1000),
                "accepted": self.count, "ignored": self.ignored, "sequence_gaps": self.gaps,
                "max_receive_gap_ms": round(self.max_gap*1000), "peer_session": self.identity,
                "control_style": "HOLD_R1" if self.hold_r1 else "DIRECT",
                "timing": self.diag, "max_loop_gap_ms": round(self.max_loop_gap_ms, 2),
                "last_timing_anomaly": self.last_anomaly,
                "preview_request": self.request_notice}


def compact_status(snapshot):
    reports = snapshot["reports"]
    basic = reports.get("6", {})
    motion = reports.get("4", {})
    batteries = reports.get("5", {}).get("items", {}).get("BatteryStatus", {})
    return {"connected": snapshot["connected"], "error": snapshot["error"],
            "basic_age_s": basic.get("age_s"),
            "basic": basic.get("items", {}).get("BasicStatus"),
            "motion_age_s": motion.get("age_s"),
            "motion": motion.get("items", {}).get("MotionStatus"),
            "battery_age_s": reports.get("5", {}).get("age_s"),
            "battery_percent": [batteries.get("BatteryLevelLeft"), batteries.get("BatteryLevelRight")],
            "errors_age_s": reports.get("3", {}).get("age_s"),
            "errors": reports.get("3", {}).get("items", {}).get("ErrorList"),
            "hardware_execution": "DISABLED; telemetry is not a safety permission"}


def display(out):
    sample = out["input"]
    x, y, yaw = sample["axis_ratio_X_Y_Yaw"]
    text = ("PREVIEW {state} | X={x:+.4f} Y={y:+.4f} Yaw={yaw:+.4f} (ratio, NOT m/s)"
            " | packets={accepted} ignored={ignored} gaps={sequence_gaps} age_ms={input_age_ms}\n"
            "  {reason} | last_buttons={last_buttons}").format(x=x, y=y, yaw=yaw, **sample)
    text += "\n  timing={} max_loop_gap_ms={} request={}".format(
        sample["timing"], sample["max_loop_gap_ms"], sample["preview_request"])
    text += "\n  axes={} LAST_REJECTION={}".format(sample["last_axes_lx_ly_rx_ry"], sample["last_rejection"])
    if sample["last_timing_anomaly"]:
        text += "\n  LAST_TIMING_ANOMALY={}".format(sample["last_timing_anomaly"])
    if "aos" in out:
        aos = out["aos"]
        basic = aos["basic"] or {}
        motion = aos["motion"] or {}
        text += ("\n  AOS connected={} state={} mode={} battery={} basic_age_s={}"
                 " motion_age_s={} measured_vXY=({}, {}) error={} | MOTION OUTPUT DISABLED").format(
                     aos["connected"], basic.get("MotionState"), basic.get("ControlUsageMode"),
                     aos["battery_percent"], aos["basic_age_s"], aos["motion_age_s"],
                     motion.get("LinearX"), motion.get("LinearY"), aos["error"])
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--source-ip", required=True, help="G20 IPv4; pin first neutral session")
    parser.add_argument("--aos", help="optional read-only heartbeat/status host, e.g. 10.21.31.103")
    parser.add_argument("--duration", type=float, default=0, help="seconds; 0 runs until Ctrl+C")
    parser.add_argument("--json", action="store_true", help="structured output for diagnostics")
    parser.add_argument("--hold-r1", action="store_true", help="legacy hold-R1 preview; default is DIRECT")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or not math.isfinite(args.duration) or args.duration < 0:
        parser.error("invalid port/duration")
    dog = DogPreview(args.source_ip, hold_r1=args.hold_r1)
    monitor = StatusMonitor(args.aos) if args.aos else None
    print("DISPLAY ONLY — NO ROBOT MOTION COMMANDS. AOS sends heartbeat only.", flush=True)
    print(("旧版按住R1模式。\n" if args.hold_r1 else "直接预览模式：回中300ms后即可拨杆，不需要R1。\n") +
          "实体STOP取消预览但继续收包；松开STOP、回中并点按L1恢复。L1按早了需松开再按。\n"
          "App起立/趴下按钮仅显示请求，不实际执行；L1不能重启已停止的读取/UDP/接收程序。\n"
          "LY→X, LX→Y, RX→Yaw; RY unused. 方向符号待实测。\n"
          "上限0.05为归一化比例，不是m/s；其他按键禁用。无起立/趴下/模式切换。\n"
          "断流300ms清零；恢复后须回中。App重启UDP后需重启接收程序。\n"
          "relative_lag_ms是相对最低延迟的增量，不是绝对单程延迟。",
          flush=True)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((args.bind, args.port))
            sock.settimeout(.05)
            if monitor:
                monitor.start()
            start = time.monotonic()
            last_print, last_state = 0., None
            print("Listening {}:{} from G20 {}".format(args.bind, args.port, args.source_ip), flush=True)
            while args.duration == 0 or time.monotonic()-start < args.duration:
                dog.tick(time.monotonic())
                try:
                    data, peer = sock.recvfrom(8192)
                    dog.receive(data, peer, time.monotonic())
                except socket.timeout:
                    pass
                now = time.monotonic()
                dog.tick(now)
                state = (dog.state, dog.reason)
                if now-last_print >= .5 or state != last_state:
                    out = {"input": dog.snapshot(now)}
                    if monitor:
                        out["aos"] = compact_status(monitor.snapshot(now))
                    print(json.dumps(out, ensure_ascii=False, allow_nan=False) if args.json
                          else display(out), flush=True)
                    last_print, last_state = now, state
    except KeyboardInterrupt:
        pass
    finally:
        if monitor:
            monitor.close()
        print("Preview stopped. No robot motion commands were sent.", flush=True)


if __name__ == "__main__":
    main()
