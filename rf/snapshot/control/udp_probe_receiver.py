#!/usr/bin/env python3
"""Display-only G20 UDP probe. No robot SDK, forwarding, or motor commands.

Default: listen only on the mini PC hotspot address, port 5005.
Python 3 standard library only. Ctrl+C exits.
"""
import argparse
import json
import math
import socket
import time


def decode_packet(data):
    packet = json.loads(data.decode("utf-8"))
    if not isinstance(packet, dict) or packet.get("type") != "g20_probe_v1":
        raise ValueError("unknown protocol")
    if not isinstance(packet.get("session"), str) or not 1 <= len(packet["session"]) <= 64:
        raise ValueError("bad session")
    if type(packet.get("seq")) is not int or packet["seq"] < 1:
        raise ValueError("bad sequence")
    if type(packet.get("valid")) is not bool:
        raise ValueError("bad valid flag")
    if packet["valid"]:
        axes = packet.get("axes")
        if not isinstance(axes, dict):
            raise ValueError("missing axes")
        for name in ("lx", "ly", "rx", "ry"):
            value = axes.get(name)
            if type(value) not in (int, float) or not math.isfinite(value) or not -1 <= value <= 1:
                raise ValueError("bad axis")
        channels = packet.get("channels")
        if not isinstance(channels, list) or not 16 <= len(channels) <= 256:
            raise ValueError("bad channels")
        if any(type(value) is not int for value in channels):
            raise ValueError("bad channel value")
        pressed = packet.get("pressed")
        if not isinstance(pressed, list) or any(not isinstance(value, str) for value in pressed):
            raise ValueError("bad buttons")
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="192.168.50.1")
    parser.add_argument("--port", type=int, default=5005)
    args = parser.parse_args()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((args.bind, args.port))
        sock.settimeout(0.2)
        print("DISPLAY ONLY -- no robot commands", flush=True)
        print("Listening on {}:{}; waiting for G20...".format(args.bind, args.port), flush=True)
        session = None
        last_seq = 0
        count = 0
        gaps = 0
        late = 0
        last_received = None
        last_print = 0.0
        previous_controls = None
        timed_out = False
        try:
            while True:
                # Check even if unrelated/malformed packets are arriving continuously.
                now = time.monotonic()
                if last_received is not None and now - last_received > 1.0 and not timed_out:
                    print("TIMEOUT: no new probe packet for >1s; previous values INVALID", flush=True)
                    timed_out = True
                try:
                    data, peer = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                try:
                    packet = decode_packet(data)
                except (ValueError, UnicodeError, TypeError, OverflowError):
                    continue
                now = time.monotonic()
                identity = (peer, packet["session"])
                if identity != session:
                    session = identity
                    last_seq = count = gaps = late = 0
                    previous_controls = None
                    print("SESSION {} from {}".format(packet["session"], peer), flush=True)
                seq = packet["seq"]
                if seq <= last_seq:
                    late += 1
                    continue
                if last_seq:
                    gaps += max(0, seq - last_seq - 1)
                last_seq = seq
                count += 1
                last_received = now
                if timed_out:
                    print("RESUMED: new packet received", flush=True)
                    timed_out = False
                controls = (packet["valid"], tuple(packet["pressed"]) if packet["valid"] else ())
                if now - last_print < 0.5 and controls == previous_controls:
                    continue
                last_print = now
                previous_controls = controls
                prefix = "seq={} received={} gaps={} late={}".format(seq, count, gaps, late)
                if packet["valid"]:
                    axes = packet["axes"]
                    print(
                        "{} valid=true LX={:+.3f} LY={:+.3f} RX={:+.3f} RY={:+.3f} buttons={}".format(
                            prefix, axes["lx"], axes["ly"], axes["rx"], axes["ry"],
                            ",".join(packet["pressed"]) or "-"
                        ), flush=True
                    )
                    print("  channels={}".format(packet["channels"]), flush=True)
                else:
                    print(prefix + " valid=false -- controller data INVALID", flush=True)
        except KeyboardInterrupt:
            print("\nStopped. No robot commands were sent.", flush=True)


if __name__ == "__main__":
    main()
