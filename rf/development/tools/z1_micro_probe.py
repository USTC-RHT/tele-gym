#!/usr/bin/env python3
"""Bounded, attended Z1 commissioning probe; NOT a production safety controller.

Only talks to the installed z1_ctrl's loopback HIGH-LEVEL SDK interface.
Layout verified against both installed message/arm_common.h headers.
Never sends motor packets, LOWCMD, home, unfold, calibration, or gain commands.
PASSIVE on exit is damping, NOT a position hold. On-site support/stop required.
Default invocation performs offline checks only. Hardware requires --execute.
"""
import argparse
import collections
import math
import os
import signal
import socket
import struct
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

RAD = math.pi / 180.0
PEER = ("127.0.0.1", 8071)
PASSIVE, JOINT = 1, 2
FRAME = struct.Struct("<ffffbBBbBB")
DURATION = 3.0
AMPLITUDE = 0.5 * RAD


def profile(elapsed):
    """Half-cosine, +0.5 deg over 3s, peak commanded speed 0.262 deg/s."""
    u = max(0.0, min(1.0, elapsed / DURATION))
    return (AMPLITUDE * (1 - math.cos(math.pi * u)) / 2,
            AMPLITUDE * math.pi / (2 * DURATION) * math.sin(math.pi * u))


def packet(state, positions, velocity=0.0):
    if state not in (PASSIVE, JOINT) or len(positions) != 7:
        raise ValueError("Only PASSIVE/JOINT with seven current-position targets")
    if not all(math.isfinite(x) for x in list(positions) + [velocity]):
        raise ValueError("Nonfinite command")
    # Packed SDK SendCmd: FE FF, int32 state, bool track, JointCmd[7].
    data = struct.pack("<2si?", b"\xfe\xff", state, state == JOINT)
    for i, q in enumerate(positions):
        data += struct.pack("<5f", 0.0, velocity if i == 5 else 0.0, q, 0.0, 0.0)
    assert len(data) == 147
    return data


def decode(data):
    if len(data) != 208 or data[:2] != b"\xfe\xff":
        raise RuntimeError("Unexpected SDK feedback format")
    state = struct.unpack_from("<i", data, 2)[0]
    joints = [FRAME.unpack_from(data, 6 + i * 22) for i in range(7)]
    for j in joints:
        if not all(math.isfinite(x) for x in j[:4]):
            raise RuntimeError("Nonfinite motor feedback")
        if (j[5] & ~0x40) or (j[8] & ~0x40) or j[6] >> 6 or j[9] >> 6:
            raise RuntimeError("Motor fault/disconnection: {}".format(j[4:]))
        if max(j[4], j[7]) >= 60:
            raise RuntimeError("Conservative probe temperature limit reached")
    return state, [j[3] for j in joints]


def check_envelope(q, baseline, target):
    for i in range(7):
        # Command is only 0.5 deg; measured envelope allows feedback/tracking
        # tolerance, but cannot mechanically guarantee a hard travel limit.
        limit = (0.8 if i == 5 else 0.3) * RAD
        if abs(q[i] - baseline[i]) > limit:
            raise RuntimeError("J{} exceeded measured displacement envelope".format(i + 1))
        if abs(q[i] - target[i]) > 0.3 * RAD:
            raise RuntimeError("J{} tracking/holding error >0.3 deg".format(i + 1))


def self_test():
    q = [0.02, 0.001, 0.009, -0.009, 0.09, 0.009, 0.001]
    last = 0.0
    for step in range(3001):
        offset, speed = profile(step / 1000)
        assert last <= offset <= 0.5 * RAD + 1e-12
        assert abs(speed) <= 0.5 * RAD
        last = offset
        target = list(q)
        target[5] += offset
        data = packet(JOINT, target, speed)
        assert struct.unpack_from("<i?", data, 2) == (JOINT, True)
        for i in range(7):
            torque, vel, pos, kp, kd = struct.unpack_from("<5f", data, 7 + i * 20)
            assert torque == kp == kd == 0
            assert abs(pos - target[i]) < 1e-7
            if i != 5:
                assert vel == 0 and target[i] == q[i]
        check_envelope(target, q, target)
    for joint in range(7):
        bad = list(q)
        bad[joint] += RAD
        try:
            check_envelope(bad, q, q)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Displacement guard failed")
    frame = b"\xfe\xff" + struct.pack("<i", PASSIVE)
    frame += b"".join(FRAME.pack(0, 0, 0, x, 30, 64, 0, 0, 0, 0) for x in q)
    frame += bytes(48)
    state, measured = decode(frame)
    assert state == PASSIVE
    assert max(abs(a-b) for a, b in zip(measured, q)) < 1e-7
    for bad in (frame[:-1], b"\x00\x00" + frame[2:],
                frame[:23] + b"\x01" + frame[24:]):
        try:
            decode(bad)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Feedback validation failed")
    print("Offline codec/profile/envelope checks passed; no network or hardware used.", flush=True)


def execute():
    root = "/home/lw/z1_controller"
    config = ET.parse(root + "/config/config.xml").getroot()
    if config.findtext("IP") != "192.168.123.110":
        raise RuntimeError("Unexpected controller target")
    if subprocess.run(["pgrep", "-x", "z1_ctrl"], stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Existing z1_ctrl: refusing to interfere")
    logs = collections.deque(maxlen=40)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: stop.set())
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 8072))  # Exclusive SDK endpoint.
        sock.settimeout(0.05)
        print("ATTENDED TEST: J6 +0.5 deg/3s; no home. Starting in 10 seconds.", flush=True)
        for _ in range(10):
            if stop.wait(1):
                return
        process = subprocess.Popen(
            ["/usr/bin/timeout", "--signal=INT", "--kill-after=2s", "16s", "./z1_ctrl"],
            cwd=root + "/build", stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, start_new_session=True)

        def collect():
            for line in process.stdout:
                logs.append(line.rstrip())
        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        baseline = target = latest = None
        phase = "warmup"
        started = time.monotonic()
        phase_start = started
        last_rx = started
        last_print = 0.0
        count = 0
        maxima = [0.0] * 7
        final_offset = None
        try:
            while True:
                now = time.monotonic()
                if stop.is_set() or now - started > 12:
                    raise RuntimeError("Interrupted or overall time limit")
                if process.poll() is not None:
                    raise RuntimeError("Controller exited")
                try:
                    data, peer = sock.recvfrom(1024)
                except socket.timeout:
                    if now - last_rx > (2.5 if count == 0 else 0.15):
                        raise RuntimeError("Feedback timeout; no more tracking commands")
                    continue
                if peer != PEER:
                    raise RuntimeError("Unexpected sender")
                state, latest = decode(data)
                now = time.monotonic()
                if count and now - last_rx > 0.15:
                    raise RuntimeError("Feedback/control loop gap >150ms")
                last_rx = now
                count += 1
                if state not in (PASSIVE, JOINT):
                    raise RuntimeError("Unexpected controller mode {}".format(state))
                if baseline is None:
                    if state != PASSIVE:
                        raise RuntimeError("Not starting in PASSIVE")
                    baseline = list(latest)
                    target = list(latest)
                    phase_start = now
                check_envelope(latest, baseline, target)
                maxima = [max(m, abs(q-b)) for m, q, b in zip(maxima, latest, baseline)]
                elapsed = now - phase_start
                requested = PASSIVE
                velocity = 0.0
                if phase == "warmup":
                    if state != PASSIVE:
                        raise RuntimeError("Mode changed during warmup")
                    if elapsed >= 1.0:
                        baseline = list(latest)
                        target = list(latest)
                        phase, phase_start = "enter_hold", now
                elif phase == "enter_hold":
                    requested = JOINT
                    if state == JOINT:
                        phase, phase_start = "hold", now
                    elif elapsed > 1.0:
                        raise RuntimeError("JOINT mode not acknowledged")
                elif phase in ("hold", "move", "settle"):
                    if state != JOINT:
                        raise RuntimeError("Lost JOINT control")
                    requested = JOINT
                    if phase == "hold" and elapsed >= 1.0:
                        phase, phase_start = "move", now
                    elif phase == "move":
                        offset, velocity = profile(elapsed)
                        target = list(baseline)
                        target[5] += offset
                        if elapsed >= DURATION:
                            velocity = 0.0
                            phase, phase_start = "settle", now
                    elif phase == "settle" and elapsed >= 0.6:
                        final_offset = [(q-b) / RAD for q, b in zip(latest, baseline)]
                        phase, phase_start = "passive", now
                        requested = PASSIVE
                elif phase == "passive":
                    if state == PASSIVE and elapsed >= 0.6:
                        print("PASSIVE acknowledged. End-of-hold delta_deg={}".format(
                            [round(x, 4) for x in final_offset]), flush=True)
                        break
                    if elapsed > 1.0:
                        raise RuntimeError("PASSIVE not acknowledged")
                sock.sendto(packet(requested, target, velocity), PEER)
                if now - last_print > 0.25:
                    print("phase={} state={} packets={} delta_deg={}".format(
                        phase, state, count,
                        [round((q-b)/RAD, 4) for q, b in zip(latest, baseline)]), flush=True)
                    last_print = now
                # Controller feedback ~250Hz paces this loop; no backlog of commands.
            print("Measured max excursion_deg={}".format(
                [round(x / RAD, 4) for x in maxima]), flush=True)
        finally:
            # Best effort PASSIVE request before teardown, including on exceptions.
            # This is not a hardware emergency stop and can allow gravity motion.
            if latest is not None:
                for _ in range(20):
                    sock.sendto(packet(PASSIVE, latest), PEER)
                    time.sleep(0.01)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGINT)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
            reader.join(timeout=1)
            print("Probe/controller stopped. Controller log tail:", flush=True)
            for line in logs:
                print(line, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Attended physical test")
    args = parser.parse_args()
    self_test()
    if args.execute:
        execute()
