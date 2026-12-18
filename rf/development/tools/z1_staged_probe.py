#!/usr/bin/env python3
"""Attended 5/10-degree unfolding segment and return, not full forward/unfold.

Default: offline tests only. Imports the already verified high-level SDK codec.
On fault: stop progressing targets, request JOINT hold, DO NOT auto-PASSIVE.
A hold request is not a hardware emergency stop or a guaranteed hold on faults.
On-site independent stopping/support is mandatory.
"""
import argparse
import collections
import math
import os
import signal
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from z1_micro_probe import RAD, PEER, PASSIVE, JOINT, decode, packet

MAX_TRAVEL = 5 * RAD
SPEED = 0.5 * RAD
MOVE_TIME = math.pi * MAX_TRAVEL / (2 * SPEED)


def configure_travel(degrees):
    """Only the separately authorized commissioning stages are selectable."""
    if degrees not in (5, 10):
        raise ValueError("Only 5 or 10 degree stages are supported")
    global MAX_TRAVEL, MOVE_TIME
    MAX_TRAVEL = degrees * RAD
    MOVE_TIME = math.pi * MAX_TRAVEL / (2 * SPEED)


def endpoint(q):
    """Only shoulder/elbow/wrist pitch; base, wrist roll/yaw, gripper unchanged."""
    if len(q) != 7 or not all(math.isfinite(x) for x in q):
        raise ValueError("Invalid baseline")
    # Commissioning envelope for the observed folded starting posture only.
    if any(abs(q[i]) > 2 * RAD for i in (0, 1, 2, 3, 5, 6)):
        raise ValueError("Starting posture differs from audited folded posture")
    if abs(q[4]) > 7 * RAD:
        raise ValueError("Unexpected wrist posture")
    result = list(q)
    fraction = MAX_TRAVEL / (1.5 - q[1])
    for i, destination in ((1, 1.5), (2, -1.0), (3, -0.54)):
        result[i] += fraction * (destination - q[i])
        if abs(result[i] - q[i]) > MAX_TRAVEL + 1e-10:
            raise ValueError("Segment exceeds command envelope")
    return result


def interpolate(a, b, elapsed):
    u = min(1.0, max(0.0, elapsed / MOVE_TIME))
    s = (1 - math.cos(math.pi * u)) / 2
    return [x + (y-x)*s for x, y in zip(a, b)]


def check_target(target, baseline, end):
    for q, a, b in zip(target, baseline, end):
        if not math.isfinite(q) or not min(a, b)-1e-9 <= q <= max(a, b)+1e-9:
            raise RuntimeError("Command outside planned segment")


def offline_test():
    baseline = [0.0203, 0.00141, 0.00892, -0.00796, 0.09218, 0.01404, 0.00094]
    end = endpoint(baseline)
    for a, b in ((baseline, end), (end, baseline)):
        previous = list(a)
        for i in range(20001):
            current = interpolate(a, b, i * MOVE_TIME / 20000)
            check_target(current, baseline, end)
            assert max(abs(x-y) for x, y in zip(current, previous)) <= SPEED*MOVE_TIME/20000+1e-10
            assert all(current[j] == baseline[j] for j in (0, 4, 5, 6))
            assert len(packet(JOINT, current)) == 147
            previous = current
        assert max(abs(x-y) for x, y in zip(previous, b)) < 1e-10
    try:
        endpoint([0, 1, 0, 0, 0, 0, 0])
    except ValueError:
        pass
    else:
        raise AssertionError("Posture guard failed")
    print("OFFLINE PASS: segment bounds, 0.5 deg/s command limit, unchanged axes, return.",
          flush=True)
    print("Planned delta_deg={}; each direction {:.2f}s".format(
        [round((x-y)/RAD, 4) for x, y in zip(end, baseline)], MOVE_TIME), flush=True)


def execute():
    root = "/home/lw/z1_controller"
    if ET.parse(root + "/config/config.xml").getroot().findtext("IP") != "192.168.123.110":
        raise RuntimeError("Unexpected controller IP")
    if subprocess.run(["pgrep", "-x", "z1_ctrl"], stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Controller already running")
    abort = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: abort.set())
    logs = collections.deque(maxlen=30)
    process = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 8072))
        sock.settimeout(0.02)
        print("ATTENDED {:.0f} DEGREE SEGMENT + RETURN. 10 second countdown.".format(
            MAX_TRAVEL / RAD), flush=True)
        for _ in range(10):
            if abort.wait(1):
                return
        # No kill-on-timeout: dropping an unfolded arm into PASSIVE is unsafe.
        process = subprocess.Popen(
            ["./z1_ctrl"], cwd=root + "/build", stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, start_new_session=True)

        def collect():
            for line in process.stdout:
                logs.append(line.rstrip())
        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        baseline = target = end = latest = None
        phase = "warmup"
        phase_start = started = last_rx = time.monotonic()
        last_print = 0
        count = 0
        fault = None
        state = None
        fault_reported = False
        peaks = [0.0]*7
        tracking_peaks = [0.0]*7
        clean_exit = False
        try:
            while True:
                now = time.monotonic()
                if process.poll() is not None:
                    raise RuntimeError("Controller exited; hardware hold cannot be guaranteed")
                if abort.is_set() and fault is None:
                    fault = "Operator interruption: stop target progression"
                if now - started > 2 * MOVE_TIME + 18 and fault is None:
                    fault = "Overall movement deadline exceeded"
                fresh = False
                try:
                    data, peer = sock.recvfrom(1024)
                    if peer != PEER:
                        raise RuntimeError("Unexpected SDK peer")
                    state, latest = decode(data)
                    now = time.monotonic()
                    if count and now - last_rx > 0.15:
                        raise RuntimeError("Control/feedback gap >150ms")
                    last_rx = now
                    count += 1
                    fresh = True
                except socket.timeout:
                    if now-last_rx > (2.5 if count == 0 else 0.15):
                        fault = fault or "Feedback timeout"
                except Exception as exc:
                    fault = fault or str(exc)
                if baseline is None and fresh:
                    if state != PASSIVE:
                        fault = fault or "Not initially PASSIVE"
                    else:
                        baseline = target = list(latest)
                        try:
                            end = endpoint(baseline)
                            print("LIVE baseline_deg={} target_delta_deg={}".format(
                                [round(q/RAD, 4) for q in baseline],
                                [round((q-b)/RAD, 4) for q, b in zip(end, baseline)]),
                                flush=True)
                        except Exception as exc:
                            fault = fault or str(exc)
                        phase_start = now
                if fault is not None:
                    # Freeze last commanded pose, zero velocity. Never resume by
                    # itself, never auto-return on a fault, never auto-PASSIVE.
                    if not fault_reported:
                        if fresh and state == JOINT:
                            target = list(latest)
                        print("FAULT: {}. Cancelled motion; no automatic recovery.".format(fault),
                              flush=True)
                        fault_reported = True
                    # Do not reactivate a controller that has dropped out of
                    # JOINT mode. No blind state transitions on missing feedback.
                    if target is not None and fresh and state == JOINT and phase != "warmup":
                        sock.sendto(packet(JOINT, target), PEER)
                    elif phase == "warmup":
                        # Never activated JOINT, so controller still PASSIVE.
                        raise RuntimeError("Pre-motion rejection: " + fault)
                    if now-last_print > 1:
                        print("FAULT HOLD REQUEST: {}. On-site stop required; "
                              "hold is NOT guaranteed on hardware/comms faults.".format(fault),
                              flush=True)
                        last_print = now
                    continue
                if not fresh:
                    continue
                elapsed = now-phase_start
                if state not in (PASSIVE, JOINT):
                    fault = "Unexpected controller state"
                    continue
                for i in range(7):
                    peaks[i] = max(peaks[i], abs(latest[i]-baseline[i]))
                    tracking_peaks[i] = max(tracking_peaks[i], abs(latest[i]-target[i]))
                    if not min(baseline[i], end[i])-RAD <= latest[i] <= max(baseline[i], end[i])+RAD:
                        fault = "J{} measured travel envelope".format(i+1)
                    if abs(latest[i]-target[i]) > RAD:
                        fault = "J{} tracking error >1 degree".format(i+1)
                if fault:
                    continue
                requested = PASSIVE
                if phase == "warmup":
                    if state != PASSIVE:
                        fault = "Unexpected activation"
                    elif elapsed >= 1:
                        phase, phase_start = "enter_hold", now
                elif phase == "enter_hold":
                    requested = JOINT
                    if state == JOINT:
                        phase, phase_start = "hold", now
                    elif elapsed > 1:
                        fault = "JOINT transition timeout"
                elif phase in ("hold", "outbound", "settle", "return", "returned"):
                    if state != JOINT:
                        fault = "Lost JOINT mode"
                        continue
                    requested = JOINT
                    if phase == "hold" and elapsed >= 1:
                        phase, phase_start = "outbound", now
                    elif phase == "outbound":
                        target = interpolate(baseline, end, elapsed)
                        if elapsed >= MOVE_TIME:
                            phase, phase_start = "settle", now
                    elif phase == "settle" and elapsed >= 1:
                        print("OUTBOUND measured delta_deg={}".format(
                            [round((q-b)/RAD, 4) for q, b in zip(latest, baseline)]), flush=True)
                        phase, phase_start = "return", now
                    elif phase == "return":
                        target = interpolate(end, baseline, elapsed)
                        if elapsed >= MOVE_TIME:
                            phase, phase_start = "returned", now
                    elif phase == "returned" and elapsed >= 1:
                        # Only relax after feedback confirms return to the
                        # originally supported folded envelope.
                        if max(abs(q-b) for q, b in zip(latest, baseline)) > RAD:
                            fault = "Not back at supported starting envelope"
                            continue
                        print("RETURN measured delta_deg={}".format(
                            [round((q-b)/RAD, 4) for q, b in zip(latest, baseline)]), flush=True)
                        phase, phase_start = "passive", now
                        requested = PASSIVE
                elif phase == "passive":
                    if state == PASSIVE and elapsed >= 0.6:
                        print("PASSIVE acknowledged after return; max excursion_deg={}".format(
                            [round(x/RAD, 4) for x in peaks]), flush=True)
                        print("Max sampled tracking_error_deg={}".format(
                            [round(x/RAD, 4) for x in tracking_peaks]), flush=True)
                        clean_exit = True
                        break
                    if elapsed > 1:
                        fault = "PASSIVE transition timeout"
                if fault:
                    continue
                check_target(target, baseline, end)
                sock.sendto(packet(requested, target), PEER)
                if now-last_print > 1:
                    print("phase={} state={} packets={} delta_deg={}".format(
                        phase, state, count,
                        [round((q-b)/RAD, 4) for q, b in zip(latest, baseline)]), flush=True)
                    last_print = now
        finally:
            if clean_exit or phase == "warmup":
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGINT)
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        # Only ever force termination in confirmed PASSIVE.
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=2)
                reader.join(timeout=1)
                print("Controller stopped.", flush=True)
            else:
                print("ABNORMAL EXIT: controller not killed; on-site stop required.",
                      flush=True)
            for line in logs:
                print(line, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--travel-deg", type=int, choices=(5, 10), default=5)
    args = parser.parse_args()
    configure_travel(args.travel_deg)
    offline_test()
    if args.execute:
        execute()
