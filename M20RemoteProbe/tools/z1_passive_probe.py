#!/usr/bin/env python3
"""Run ONLY on the mini PC, after on-site authorization for PASSIVE operation.

Starts the existing controller in its audited default PASSIVE state for at most
10 seconds (+ 2 seconds forced-shutdown grace). The observer sends NO SDK packets.
PASSIVE changes motor/possibly gripper gains; it is NOT motion-free or a hold.
No homing, tracking, calibration, or position commands are issued by this script.
"""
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


def main():
    root = "/home/lw/z1_controller"
    config = ET.parse(root + "/config/config.xml").getroot()
    if config.findtext("IP") != "192.168.123.110":
        raise RuntimeError("Unexpected controller IP; refusing to start")
    if subprocess.run(["pgrep", "-x", "z1_ctrl"], stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("z1_ctrl is already running; refusing to interfere")
    logs = collections.deque(maxlen=80)
    count = 0
    first = last = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        # Bind before starting the controller; fail if an SDK already owns this port.
        listener.bind(("127.0.0.1", 8072))
        listener.settimeout(0.3)
        print("Starting bounded PASSIVE test; observer will not send any SDK commands.", flush=True)
        process = subprocess.Popen(
            ["/usr/bin/timeout", "--signal=INT", "--kill-after=2s", "10s", "./z1_ctrl"],
            cwd=root + "/build", stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, start_new_session=True,
        )

        def collect():
            for line in process.stdout:
                logs.append(line.rstrip())

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        started = time.monotonic()
        last_print = 0.0
        try:
            while time.monotonic() - started < 7.0:
                if process.poll() is not None:
                    raise RuntimeError("Controller exited early: {}".format(process.returncode))
                try:
                    data, peer = listener.recvfrom(1024)
                except socket.timeout:
                    if last is not None and time.monotonic() - last > 1.0:
                        raise RuntimeError("Feedback stopped for >1s")
                    continue
                if peer != ("127.0.0.1", 8071) or len(data) != 208:
                    raise RuntimeError("Unexpected peer or feedback size: {} {}".format(peer, len(data)))
                state = struct.unpack_from("<i", data, 2)[0]
                if state != 1:
                    raise RuntimeError("Expected PASSIVE=1, got {}; stopping".format(state))
                # RecvState: header(2), state(4), JointState[7](22 each), posture(48).
                joints = [struct.unpack_from("<ffffbBBbBB", data, 6 + i * 22) for i in range(7)]
                q = [j[3] for j in joints]
                qd = [j[1] for j in joints]
                if not all(math.isfinite(v) for v in q + qd):
                    raise RuntimeError("Non-finite feedback")
                now = time.monotonic()
                count += 1
                first = first if first is not None else now
                last = now
                errors = [(j[5], j[8]) for j in joints]
                connection = [(j[6] >> 6, j[9] >> 6) for j in joints]
                if now - last_print >= 0.5:
                    print("state=PASSIVE packets={} head={} q_deg={} qd_rad_s={} temp={} errors={} connection={}".format(
                        count, data[:2].hex(),
                        [round(math.degrees(v), 3) for v in q],
                        [round(v, 4) for v in qd],
                        [(j[4], j[7]) for j in joints], errors, connection,
                    ), flush=True)
                    last_print = now
                # This installed SDK's LowlevelState.h explicitly defines 0x40 as
                # "Ignore". Preserve raw values above; reject every other error bit.
                if any((a & ~0x40) or (b & ~0x40) for a, b in errors) or any(
                    a or b for a, b in connection
                ):
                    raise RuntimeError("Motor fault/communication status; inspect before further testing")
                if any(abs(v) > 0.1 for v in qd[:6]):
                    raise RuntimeError("Unexpected joint speed >0.1 rad/s during PASSIVE test")
            if not count:
                raise RuntimeError("No controller feedback received")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGINT)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
            reader.join(timeout=1)
            print("Controller stopped; captured packets={}".format(count), flush=True)
            print("Controller log (tail):", flush=True)
            for line in list(logs):
                print(line, flush=True)


if __name__ == "__main__":
    main()
