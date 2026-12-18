"""Bounded recovery for the one commissioned Odin wrist camera.

Independent camera power can disappear while its USB device stays enumerated.
On the commissioned device, a USB reset restored SDK discovery after that fault.
This helper never resets a hub, detaches a driver, or terminates another owner.
It runs only after the capture bridge has exited and released its descriptors.
"""
from dataclasses import dataclass
import collections
import json
import os
from pathlib import Path
import stat
import struct
import sys
import time

USB_SERIAL = '67f59fe29fda0d5e'
SDK_SERIAL = 'O1-P090300085'
USB_ROOT = Path('/sys/bus/usb/devices')
USB_NODES = Path('/dev/bus/usb')
RESET = (ord('U') << 8) | 20
CLAIM_INTERFACE = 0x8004550f  # _IOR('U', 15, unsigned int), Linux x86_64
RELEASE_INTERFACE = 0x80045510
COOLDOWN_SECONDS = 60.0
BACKOFF_SECONDS = 2.0
MAX_ATTEMPTS_IN_WINDOW = 2
ATTEMPT_WINDOW_SECONDS = 120.0


class DeviceAbsent(RuntimeError):
    """The exact USB camera is absent; wait for its ordinary re-enumeration."""


@dataclass(frozen=True)
class DeviceIdentity:
    sysfs: Path
    bus: int
    device: int

    @property
    def node(self):
        return USB_NODES / ('%03d' % self.bus) / ('%03d' % self.device)


def _identity(path):
    def value(name):
        return (path / name).read_text().strip()
    if (value('idVendor'), value('idProduct'), value('serial')) != ('2207', '0019', USB_SERIAL):
        return None
    # A device reset covers all interfaces: accept only the commissioned layout.
    if any(int(value(name), 16) != 1 for name in
           ('bNumConfigurations', 'bNumInterfaces', 'bConfigurationValue')):
        raise RuntimeError('Odin USB configuration differs from the commissioned device')
    bus, device = int(value('busnum')), int(value('devnum'))
    if not 1 <= bus <= 999 or not 1 <= device <= 127:
        raise RuntimeError('Invalid Odin USB address')
    return DeviceIdentity(path.resolve(), bus, device)


def _find_device():
    found = []
    for path in USB_ROOT.iterdir():
        try:
            identity = _identity(path)
        except FileNotFoundError:
            continue  # Interface entries and devices unplugged during the scan.
        if identity is not None:
            found.append(identity)
    if not found:
        raise DeviceAbsent('Commissioned Odin USB device is not connected')
    if len(found) != 1:
        raise RuntimeError('Expected exactly one commissioned Odin USB device')
    return found[0]


def _visible_owners(node):
    """Supplement the kernel interface claim; never signal another process.

    /proc visibility is permission dependent. The subsequent exclusive claim,
    not this scan, prevents resetting a normally claimed capture interface.
    """
    owners = []
    own_pid = str(os.getpid())
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or process.name == own_pid:
            continue
        try:
            for descriptor in (process / 'fd').iterdir():
                try:
                    if os.readlink(descriptor) == str(node):
                        owners.append(int(process.name))
                        break
                except (FileNotFoundError, PermissionError, ProcessLookupError):
                    continue
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return owners


def _verify_open_identity(identity, fd):
    if _identity(identity.sysfs) != identity:
        raise RuntimeError('Odin USB identity changed before reset')
    current = identity.node.stat()
    opened = os.fstat(fd)
    if (not stat.S_ISCHR(current.st_mode) or not stat.S_ISCHR(opened.st_mode) or
            os.major(opened.st_rdev) != 189 or current.st_rdev != opened.st_rdev or
            current.st_ino != opened.st_ino):
        raise RuntimeError('Odin USB node changed before reset')


def reset_commissioned_device(stop):
    """Reset exactly one identity after claiming its sole USB interface."""
    import fcntl  # Linux only; policy and tests remain importable without Linux.
    if stop.is_set():
        return 'cancelled'
    identity = _find_device()
    if _visible_owners(identity.node):
        raise RuntimeError('Odin USB device has another visible owner')
    fd = os.open(str(identity.node), os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    claimed = False
    try:
        # Prevent concurrent recovery instances using this exact device node.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _verify_open_identity(identity, fd)
        if stop.is_set():
            return 'cancelled'
        fcntl.ioctl(fd, CLAIM_INTERFACE, struct.pack('I', 0))
        claimed = True
        _verify_open_identity(identity, fd)
        if _visible_owners(identity.node):
            raise RuntimeError('Another Odin USB owner appeared before reset')
        if stop.is_set():
            return 'cancelled'
        fcntl.ioctl(fd, RESET)
        return 'reset'
    finally:
        if claimed:
            try:
                fcntl.ioctl(fd, RELEASE_INTERFACE, struct.pack('I', 0))
            except OSError:
                pass  # A successful reset or unplug may already release it.
        os.close(fd)


class RecoveryPolicy:
    """State survives bridge restarts inside the existing wrist worker."""
    def __init__(self):
        self.discovery_failures = 0
        self.attempts = 0
        self.last_attempt_completed = float('-inf')
        self.recent_attempts = collections.deque()
        self.last_throttle_notice = float('-inf')

    def healthy_rgbd(self):
        # Metadata or a single surviving stream cannot replenish reset attempts.
        self.discovery_failures = 0
        self.attempts = 0
        # Preserve the global 60-second cooldown, even after a healthy interval.

    def failed(self, error, sdk_serial, stop, resetter=None):
        if not (isinstance(error, RuntimeError) and
                'odin_capture: Expected serial not discovered' in str(error)):
            self.discovery_failures = 0
            return None
        if (os.environ.get('M20_ODIN_USB_SERIAL') != USB_SERIAL or sdk_serial != SDK_SERIAL):
            return None
        self.discovery_failures += 1
        if self.discovery_failures < 2 or stop.is_set():
            return None
        now = time.monotonic()
        while self.recent_attempts and now - self.recent_attempts[0] >= ATTEMPT_WINDOW_SECONDS:
            self.recent_attempts.popleft()
        remaining = max(0.0, COOLDOWN_SECONDS - (now - self.last_attempt_completed))
        if len(self.recent_attempts) >= MAX_ATTEMPTS_IN_WINDOW:
            remaining = max(remaining, ATTEMPT_WINDOW_SECONDS - (now - self.recent_attempts[0]))
        if remaining > 0:
            if now - self.last_throttle_notice >= 30:
                print('Odin USB recovery ' + json.dumps(dict(result='throttled',
                      retry_after_s=round(remaining, 1))), file=sys.stderr, flush=True)
                self.last_throttle_notice = now
            return None
        # Existing worker retries continue during cooldown; there is no new service.
        if stop.wait(BACKOFF_SECONDS):
            return 'cancelled'
        self.attempts += 1
        self.discovery_failures = 0
        result = None
        try:
            result = (resetter or reset_commissioned_device)(stop)
        except DeviceAbsent:
            result = 'waiting_for_usb'
            self.attempts -= 1
        except (OSError, RuntimeError, ValueError) as error:
            # Missing nodes, inaccessible devices and BUSY all consume this
            # bounded attempt. Never spin or reset a fallback device instead.
            result = 'skipped: ' + type(error).__name__ + ': ' + str(error)
        finally:
            if result != 'waiting_for_usb':
                self.last_attempt_completed = time.monotonic()
                self.recent_attempts.append(self.last_attempt_completed)
        print('Odin USB recovery ' + json.dumps(dict(result=result, attempt=self.attempts,
              usb_serial=USB_SERIAL, sdk_serial=SDK_SERIAL)), file=sys.stderr, flush=True)
        return result
