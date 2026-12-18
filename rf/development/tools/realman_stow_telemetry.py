"""Enable only native joint-speed telemetry on the verified third-gen arm.

No motion commands, background workers, retries or persistent-settings command.
Call after identity verification. Any exception means setup was not verified;
the caller must keep native-speed-dependent stow unavailable.
"""
import json
from ipaddress import IPv4Address
import socket
import time


TOTAL_TIMEOUT = 3.
MAX_LINE_BYTES = 8192
MAX_RESPONSE_BYTES = 32768
MAX_UNRELATED_REPLIES = 16
SPEED_SOURCE = 'controller_udp_gen3_0.01_deg_s'


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate telemetry reply key')
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError('non-JSON telemetry reply value')


class _Exchange:
    def __init__(self, connection, deadline):
        self.connection = connection
        self.deadline = deadline
        self.buffer = b''
        self.received = 0
        self.unrelated = 0

    def remaining(self):
        left = self.deadline-time.monotonic()
        if left <= 0:
            raise TimeoutError('native joint-speed setup deadline exceeded')
        return left

    def _read(self):
        while True:
            self.remaining()
            end = self.buffer.find(b'\n')
            if end >= 0:
                if end+1 > MAX_LINE_BYTES:
                    raise ValueError('oversized telemetry reply line')
                line, self.buffer = self.buffer[:end+1], self.buffer[end+1:]
                try:
                    value = json.loads(line, object_pairs_hook=_object,
                                       parse_constant=_invalid_constant)
                except (UnicodeError, RecursionError) as exc:
                    raise ValueError('invalid telemetry JSON reply') from exc
                if not isinstance(value, dict):
                    raise ValueError('telemetry reply must be an object')
                self.remaining()
                return value
            if len(self.buffer) >= MAX_LINE_BYTES:
                raise ValueError('oversized or unterminated telemetry reply')
            self.connection.settimeout(self.remaining())
            data = self.connection.recv(min(4096, MAX_RESPONSE_BYTES-self.received+1))
            self.remaining()
            if not data:
                raise ConnectionError('telemetry setup connection closed before reply')
            self.received += len(data)
            if self.received > MAX_RESPONSE_BYTES:
                raise ValueError('telemetry setup response budget exceeded')
            self.buffer += data

    def request(self, command, **fields):
        wire = (json.dumps(dict(command=command, **fields),
                           separators=(',', ':'), allow_nan=False)+'\r\n').encode()
        if len(wire) > MAX_LINE_BYTES:
            raise ValueError('oversized telemetry setup request')
        self.connection.settimeout(self.remaining())
        self.connection.sendall(wire)
        self.remaining()
        while True:
            reply = self._read()
            if reply.get('command') == command:
                return reply
            self.unrelated += 1
            if self.unrelated > MAX_UNRELATED_REPLIES:
                raise ValueError('too many unrelated telemetry replies')


def _configuration(reply, bind, port):
    if (reply.get('enable') is not True or
            type(reply.get('ip')) is not str or reply['ip'] != bind or
            type(reply.get('port')) is not int or reply['port'] != port or
            type(reply.get('cycle')) is not int or reply['cycle'] <= 0 or
            type(reply.get('force_coordinate')) is not int or
            reply['force_coordinate'] not in (0, 1, 2)):
        raise ValueError('existing UDP telemetry target or configuration is invalid')
    custom = reply.get('custom')
    if not isinstance(custom, dict) or any(type(key) is not str or not key or
                                          type(value) is not bool for key, value in custom.items()):
        raise ValueError('UDP telemetry custom settings must be named booleans')
    # Preserve every advertised custom field, including firmware-specific ones
    # such as tail_end. Do not reconstruct a list of only known options.
    return dict(cycle=reply['cycle'], enable=True, port=port,
                force_coordinate=reply['force_coordinate'], ip=bind, custom=dict(custom))


def ensure_joint_speed_feedback(bind, peer, port=8089):
    """Read/modify/read back speed reporting with a single bounded connection.

    Returns a configuration summary only after verification. A missing speed
    flag is enabled; an already true flag needs no write. Other settings are
    preserved exactly and any changed readback is rejected, never repaired.
    """
    if (type(bind) is not str or not bind or type(peer) is not str or not peer or
            type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('invalid telemetry setup endpoint')
    # Numeric IPv4 only: DNS lookups are not bounded by a socket timeout.
    IPv4Address(bind)
    IPv4Address(peer)
    deadline = time.monotonic()+TOTAL_TIMEOUT
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        exchange = _Exchange(connection, deadline)
        connection.settimeout(exchange.remaining())
        connection.bind((bind, 0))
        connection.settimeout(exchange.remaining())
        connection.connect((peer, 8080))
        before = _configuration(exchange.request('get_realtime_push'), bind, port)
        changed = before['custom'].get('joint_speed') is not True
        expected = dict(before, custom=dict(before['custom'], joint_speed=True))
        if changed:
            accepted = exchange.request('set_realtime_push', **expected)
            if accepted.get('state') is not True:
                raise ValueError('controller rejected native joint-speed telemetry')
            after = _configuration(exchange.request('get_realtime_push'), bind, port)
            if after != expected:
                raise ValueError('UDP telemetry readback differs from requested settings')
        exchange.remaining()
        return dict(changed=changed, joint_speed=True, source=SPEED_SOURCE,
                    configuration=expected)
    finally:
        connection.close()
