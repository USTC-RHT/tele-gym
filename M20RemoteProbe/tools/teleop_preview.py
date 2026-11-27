#!/usr/bin/env python3
"""G20 UDP -> DISPLAY ONLY. No SDK, forwarding, robot connection or real feedback.

All robot feedback/interlocks are ASSUMED for this input preview, NOT measured.
This is not a physical simulation, authenticated control link or hardware driver.
Do not pipe these outputs into a controller. Keep M20/Z1 powered off.
Restart this program after restarting UDP in the App (new session).
"""
import argparse
import math
import socket
import time

from teleop_offline import Feedback, Input, Supervisor
from udp_probe_receiver import decode_packet

BUTTONS = {"L1", "L2", "R1", "R2", "HOME", "STOP", "CAMERA", "PUMP"}


def simulated_feedback(now):
    return Feedback(at=now, healthy=True, stopped=True, dog_stationary=True,
                    arm_stowed=True, payload_clear=True, cartesian_ready=True)


def map_packet(packet):
    """Provisional preview bindings only, NOT the manufacturer's control map."""
    if not packet["valid"]:
        return Input(packet["session"], packet["seq"], valid=False)
    age = packet.get("sample_age_ms")
    if type(age) not in (int, float) or not math.isfinite(age) or age < 0:
        raise ValueError("missing/invalid sample age")
    buttons = set(packet["pressed"])
    if buttons - BUTTONS:
        raise ValueError("unknown button")
    # Stale SDK samples do not create motion intentions.
    if age > Supervisor.MAX_SAMPLE_AGE * 1000:
        return Input(packet["session"], packet["seq"], valid=False)
    actions = [action for key, action in (
        ("L1", "ARM_TRANSLATE"), ("L2", "ARM_ROTATE"), ("HOME", "HOME"))
        if key in buttons]
    if "STOP" in buttons or len(actions) > 1 or {"CAMERA", "PUMP"} <= buttons:
        action = "CANCEL"
    else:
        action = actions[0] if actions else "NONE"
    return Input(
        packet["session"], packet["seq"],
        axes=tuple(packet["axes"][k] for k in ("lx", "ly", "rx", "ry")),
        enable="R1" in buttons, normal_speed="R2" in buttons,
        gripper=int("CAMERA" in buttons) - int("PUMP" in buttons),
        action=action, sample_age=age / 1000)


class Preview:
    def __init__(self):
        self.identity = None
        self.supervisor = None
        self.buttons = ()
        self.accepted = self.ignored = 0

    def receive(self, data, peer, now):
        try:
            packet = decode_packet(data)
            frame = map_packet(packet)
        except (ValueError, UnicodeError, TypeError, OverflowError, RecursionError):
            self.ignored += 1
            return self.tick(now)
        identity = (peer, frame.session)
        if self.identity is None:
            # Claim only a valid sample, with everything released and centered.
            if (not frame.valid or packet["pressed"] or
                    max(abs(v) for v in frame.axes) > 0.12):
                self.ignored += 1
                return None
            self.identity = identity
            self.supervisor = Supervisor(frame.session)
        if identity != self.identity or frame.seq <= self.supervisor.last_seq:
            self.ignored += 1
            return self.tick(now)
        self.accepted += 1
        self.buttons = tuple(packet.get("pressed", ())) if packet["valid"] else ()
        fb = simulated_feedback(now)
        output = self.supervisor.receive(frame, fb, now)
        # STOP/conflicts are level-sensitive here, including while held.
        if frame.action == "CANCEL":
            self.supervisor.stop("STOP held or conflicting buttons; release and recenter")
            output = self.supervisor.tick(fb, now)
        return output

    def tick(self, now):
        if self.supervisor is None:
            return None
        return self.supervisor.tick(simulated_feedback(now), now)


def describe(output):
    if output is None:
        return "等待中：请先松开所有按钮、摇杆回中。"
    angular = tuple(round(math.degrees(v), 2) for v in output.arm_twist_base[:3])
    linear = tuple(round(v * 1000, 2) for v in output.arm_twist_base[3:])
    return ("{} | {} | {}\n"
            "  仅意图: vXYZ={} mm/s; wXYZ={} deg/s; gripper={:+.3f} rad/s"
            .format(output.state, output.mode or "未选择模式", output.reason,
                    linear, angular, output.gripper_velocity))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1",
                        help="接收电脑的局域网 IPv4；默认仅本机回环")
    parser.add_argument("--port", type=int, default=5005)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be 1024..65535")
    preview = Preview()
    print("DISPLAY ONLY / SIMULATED FEEDBACK — 无机器人连接，所有反馈均为假定值",
          flush=True)
    print("L1=平移 L2=旋转 R1=按住使能 R2=较快档（先松开R1并回中再切档）\n"
          "CAMERA/PUMP=夹爪开/合意图 STOP=取消 HOME=归位请求（未配置，拒绝）\n"
          "平移: LY→X LX→Y RY→Z；旋转: RY→绕X LY→绕Y LX→绕Z。\n"
          "方向符号待实测确认；DOG不映射。切模式前松开R1、摇杆回中。\n"
          "仅接收首个回中会话；App重启UDP后，请重启本程序。Ctrl+C退出。",
          flush=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((args.bind, args.port))
        sock.settimeout(0.05)
        print("Listening {}:{}".format(args.bind, args.port), flush=True)
        last_text, last_print, last_identity = None, 0., None
        try:
            while True:
                # At most one datagram per iteration; tick even during garbage floods.
                output = preview.tick(time.monotonic())
                try:
                    data, peer = sock.recvfrom(8192)
                    output = preview.receive(data, peer, time.monotonic())
                except socket.timeout:
                    output = preview.tick(time.monotonic())
                if preview.identity != last_identity:
                    last_identity = preview.identity
                    print("Pinned session: {}".format(last_identity), flush=True)
                text = describe(output)
                now = time.monotonic()
                if text != last_text or now - last_print >= 2:
                    print(text, flush=True)
                    print("  received={} ignored={} last_buttons={} (可能已过期)"
                          .format(preview.accepted, preview.ignored, preview.buttons),
                          flush=True)
                    last_text, last_print = text, now
        except KeyboardInterrupt:
            print("\n预览已退出；从未发送机器人指令。", flush=True)


if __name__ == "__main__":
    main()
