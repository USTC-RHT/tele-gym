#!/usr/bin/env python3
"""Read-only basic_server TCP monitor, Python 3.8+, standard library only.

The ONLY application request constructed here is Type=100, Command=100 heartbeat.
No query/motion/mode/state command API exists. Heartbeats enable active reports on
the tested M20 Pro firmware; direct Type=1002 queries are not portable.
Source: saved basic_server protocol docs; verified on device 2026-10-27.
"""
import copy
import datetime
import json
import socket
import struct
import threading
import time

MAGIC = bytes.fromhex("eb91eb90")
HEADER = struct.Struct("<4sHHB7x")


def heartbeat(seq):
    body = json.dumps({"PatrolDevice": {
        "Type": 100, "Command": 100,
        "Time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Items": {}}}, separators=(",", ":")).encode("utf-8")
    return HEADER.pack(MAGIC, len(body), seq % 65536, 1) + body


class Frames:
    """Incremental TCP frame decoder. Invalid streams are disconnected, not guessed."""
    def __init__(self):
        self.buffer = b""

    def feed(self, data):
        self.buffer += data
        result = []
        while len(self.buffer) >= 16:
            magic, size, seq, fmt = HEADER.unpack_from(self.buffer)
            if magic != MAGIC or fmt != 1 or size == 0:
                raise ValueError("invalid basic_server frame")
            if len(self.buffer) < 16 + size:
                break
            packet = json.loads(self.buffer[16:16+size].decode("utf-8"))
            self.buffer = self.buffer[16+size:]
            if not isinstance(packet, dict):
                raise ValueError("invalid JSON packet")
            body = packet.get("PatrolDevice")
            if (not isinstance(body, dict) or type(body.get("Type")) is not int
                    or type(body.get("Command")) is not int
                    or not isinstance(body.get("Items"), dict)):
                raise ValueError("invalid PatrolDevice")
            result.append(body)
        return result


class StatusMonitor:
    def __init__(self, host="10.21.31.103", port=30001):
        self.host, self.port = host, port
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._reports = {}
        self._connected = False
        self._error = "not started"

    def start(self):
        if self._thread is not None:
            raise RuntimeError("monitor already started")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=4)

    def snapshot(self, now):
        with self._lock:
            reports = {str(cmd): {"age_s": round(max(0., now-at), 3), "items": copy.deepcopy(items)}
                       for cmd, (at, items) in self._reports.items()}
            return {"connected": self._connected, "error": self._error, "reports": reports}

    def _run(self):
        seq = 0
        while not self._stop.is_set():
            try:
                with socket.create_connection((self.host, self.port), timeout=2) as sock:
                    sock.settimeout(.2)
                    parser = Frames()
                    with self._lock:
                        self._connected, self._error = True, None
                        self._reports.clear()
                    next_beat = 0.
                    last_valid = time.monotonic()
                    while not self._stop.is_set():
                        now = time.monotonic()
                        if now - last_valid > 3:
                            raise TimeoutError("no valid AOS messages for 3s")
                        if now >= next_beat:
                            sock.sendall(heartbeat(seq))
                            seq += 1
                            next_beat = now + 1.
                        try:
                            data = sock.recv(65536)
                        except socket.timeout:
                            continue
                        if not data:
                            raise ConnectionError("AOS closed connection")
                        for packet in parser.feed(data):
                            at = time.monotonic()
                            last_valid = at
                            if packet["Items"].get("ErrorCode", 0) != 0:
                                raise ValueError("AOS rejected request: {}".format(packet["Items"]))
                            if packet["Type"] == 1002 and packet["Command"] in (3, 4, 5, 6):
                                with self._lock:
                                    self._reports[packet["Command"]] = (at, packet["Items"])
            except (OSError, ValueError, TypeError, UnicodeError, RecursionError) as exc:
                with self._lock:
                    self._connected, self._error = False, str(exc)
                    self._reports.clear()
                self._stop.wait(2)
        with self._lock:
            self._connected = False
