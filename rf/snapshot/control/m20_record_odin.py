"""Odin RGB/native DTOF adapter for the existing recorder; Python 3.8+.

RGB and DTOF retain their distinct native grids. On the validated device/firmware,
native uint32 millimeters are range-checked before uint16 PNG storage.
No RealSense calibration or camera-to-arm transform is inherited.
"""
import collections
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import struct
import subprocess
import time

from m20_odin_usb_recovery import RecoveryPolicy

MAX_HEADER = 32768
MAX_PAYLOAD = 16 * 1024 * 1024
SDK_COMMIT = '978bae9842ffbcc5e5adc1912f14a24095b7b974'
_USB_RECOVERY = RecoveryPolicy()


def timing_diagnostics(message):
    """Keep vendor clock evidence separate from the causal availability clock.

    Candidate mappings are diagnostic only until their sign, clock domain and
    acquisition semantics have been checked on the actual device. Bad optional
    diagnostics must not interrupt otherwise valid camera data.
    """
    result = {}
    for key in ('clock_sync', 'depth_scan'):
        value = message.get(key)
        if value is None:
            continue  # Older compatible bridges have no clock diagnostics.
        try:
            if not isinstance(value, dict):
                raise ValueError('expected object')
            value = json.loads(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError):
            value = dict(status='invalid_optional_diagnostic')
        if key == 'clock_sync':
            value.update(mapping_verified=False, hardware_sync_verified=False)
        else:
            value['pixel_capture_time_verified'] = False
        result[key] = value
    return result


def validate_source_timestamp(value, previous=None):
    # Official pinned SDK contract: sensor time is Odin boot nanoseconds.
    if type(value) is not int or value <= 0:
        raise ValueError('Invalid Odin device timestamp')
    if previous is not None and value <= previous:
        raise ValueError('Odin source clock regressed or repeated')
    return value


# m20-async-restore: source timestamps are evidence, not a capture gate.
def source_timestamp_diagnostics(value, previous=None):
    """Describe native timestamp quality without discarding a valid image.

    valid describes only a positive integer nanosecond value. It does not
    establish exposure semantics or a mapping to the host clock. Segments are
    per stream; a native-clock regression never restarts the camera worker.
    """
    valid = type(value) is int and value > 0
    if value is None:
        status = 'missing'
    elif not valid:
        status = 'invalid'
    elif previous is None:
        status = 'first'
    elif value == previous:
        status = 'repeated'
    elif value < previous:
        status = 'regressed'
    else:
        status = 'increasing'
    return dict(source_timestamp_raw=value, source_timestamp_valid=valid,
                source_timestamp_status=status,
                source_timestamp_monotonic=status in ('first', 'increasing'),
                source_timestamp_previous_raw=previous)


def validate_capture_time(capture_ns, now_ns):
    if type(capture_ns) is not int or capture_ns <= 0 or capture_ns > now_ns:
        raise ValueError('Invalid Odin host capture timestamp')
    if now_ns - capture_ns > 2_000_000_000:
        raise TimeoutError('Odin capture frame is more than two seconds old')


def depth_to_uint16_millimeters(depth_mm):
    import numpy as np
    depth_mm = np.asarray(depth_mm)
    if depth_mm.ndim != 2 or depth_mm.dtype.kind != 'u' or depth_mm.dtype.itemsize != 4:
        raise ValueError('Odin depth must be a 2D uint32 millimeter image')
    valid = (depth_mm > 0) & (depth_mm <= 65535)
    result = np.zeros(depth_mm.shape, dtype=np.uint16)
    result[valid] = depth_mm[valid].astype(np.uint16)
    return result


def decode_frame(header, payload, cv2, source_depth_format=None):
    import numpy as np
    width, height = header.get('width'), header.get('height')
    if any(type(value) is not int or not 0 < value <= 4096 for value in (width, height)):
        raise ValueError('Invalid Odin frame dimensions')
    stream, encoding = header.get('stream'), header.get('format')
    if stream == 'depth' and encoding == 'raw32':
        if source_depth_format != 'uint32_mm':
            raise ValueError('Odin native depth units have not been verified/configured')
        if len(payload) != width * height * 4:
            raise ValueError('Invalid Odin raw-depth payload length')
        depth = np.frombuffer(payload, dtype='<u4').reshape(height, width)
        return depth_to_uint16_millimeters(depth)
    if stream != 'wrist':
        raise ValueError('Unexpected Odin stream or depth format')
    if encoding == 'nv12':
        if width % 2 or height % 2 or len(payload) != width * height * 3 // 2:
            raise ValueError('Invalid Odin NV12 payload length')
        frame = np.frombuffer(payload, dtype=np.uint8).reshape(height * 3 // 2, width)
        image = cv2.cvtColor(frame, cv2.COLOR_YUV2BGR_NV12)
    elif encoding == 'mjpeg':
        if not payload.startswith(b'\xff\xd8') or not payload.endswith(b'\xff\xd9'):
            raise ValueError('Invalid Odin JPEG markers')
        image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    else:
        raise ValueError('Unsupported Odin RGB format')
    if image is None or image.shape != (height, width, 3):
        raise ValueError('Odin decoded dimensions differ from device metadata')
    return image


def recorder_calibration(message, factory):
    return dict(
        model=message.get('model') or 'Manifold Odin1 (device model field unspecified)',
        serial=message.get('serial'), firmware=message.get('firmware'),
        sdk='Manifold host SDK commit ' + SDK_COMMIT,
        intrinsics=dict(wrist=factory['rgb_intrinsics'], depth=None), extrinsics=None,
        mount_extrinsics=None,
        calibration_status='Native RGB FishPoly calibration; DTOF intrinsics and mounting transform unavailable',
        device_query=message, odin_calibration=factory,
        timestamp_contract=dict(schema=1, host_clock='minipc_monotonic_ns',
            frame_t_ns='decoded_image_availability', source_timestamp_unit='ns',
            source_clock_domain='odin_boot_ns', source_clock_id='odin:'+message['serial'],
            source_clock_shared_streams=['wrist','depth'], source_host_mapping=None,
            callback_semantics='SDK callback entry; exposure time unverified',
            hardware_sync_verified=False),
        streams_registered=False,
        depth_scale_m=0.001, depth_zero_invalid=True,
        depth_source_format='native DTOF little-endian uint32 millimeters',
        depth_source_scale_m=0.001,
        depth_semantics=None,
        depth_storage_format='uint16 millimeters, PNG',
        depth_quantization='None within 1..65535 mm; source integer millimeters preserved exactly',
        depth_invalid_policy='0 or >65535 mm -> invalid 0; never wrap or saturate',
        depth_format_validation='Device O1-P090300085, SoC 0.14.1, direct raw-word and SDK XYZ comparison',
        depth_format_validation_samples=327,
        depth_format_validation_max_xyz_z_delta_mm=0.9998800000000756,
    )


def _drain_diagnostics(process, logs):
    """Read diagnostics already available when the protocol pipe ends.

    stdout and stderr can become readable in either order. In particular, a
    failed SDK startup may close stdout before the selector has delivered its
    final stderr event. Never wait for more output from a stalled SDK here.
    """
    for _ in range(16):
        try:
            chunk = os.read(process.stderr.fileno(), 65536)
        except (BlockingIOError, OSError, ValueError):
            break
        if not chunk:
            break
        logs.append(chunk[-2048:])
    return b''.join(logs)[-4096:].decode('utf-8', 'replace').strip()


def _packets(process, stop):
    """Bounded framed input while draining SDK diagnostics without blocking it."""
    buffer = bytearray()
    header = None
    logs = collections.deque(maxlen=32)
    deadline = time.monotonic() + 15
    with selectors.DefaultSelector() as selector:
        for stream, kind in ((process.stdout, 'data'), (process.stderr, 'log')):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, kind)
        while not stop.is_set():
            while True:
                if header is None:
                    if len(buffer) < 4:
                        break
                    length = struct.unpack('!I', buffer[:4])[0]
                    if not 0 < length <= MAX_HEADER:
                        raise ValueError('Invalid Odin protocol header length')
                    if len(buffer) < 4 + length:
                        break
                    header = json.loads(bytes(buffer[4:4 + length]).decode('utf-8'))
                    del buffer[:4 + length]
                    if not isinstance(header, dict):
                        raise ValueError('Invalid Odin protocol header')
                    size = header.get('payload_size')
                    if type(size) is not int or not 0 <= size <= MAX_PAYLOAD:
                        raise ValueError('Invalid Odin protocol payload size')
                size = header['payload_size']
                if len(buffer) < size:
                    break
                payload = bytes(buffer[:size])
                del buffer[:size]
                message, header = header, None
                deadline = time.monotonic() + 8
                yield message, payload
                if stop.is_set():
                    return
            if time.monotonic() > deadline:
                diagnostic = _drain_diagnostics(process, logs)
                raise TimeoutError('Odin did not deliver data before its deadline: ' + diagnostic)
            events = selector.select(0.1)
            for key, _ in events:
                try:
                    chunk = os.read(key.fileobj.fileno(), 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    if key.data == 'data':
                        diagnostic = _drain_diagnostics(process, logs)
                        if buffer or header is not None:
                            raise RuntimeError('Odin bridge ended inside a frame: ' + diagnostic)
                        raise RuntimeError('Odin capture bridge stopped: ' + diagnostic)
                    continue
                if key.data == 'log':
                    logs.append(chunk[-2048:])
                else:
                    buffer.extend(chunk)
                    if len(buffer) > MAX_PAYLOAD + MAX_HEADER + 65540:
                        raise ValueError('Odin protocol buffer limit exceeded')


def read_wrist(out, stop, cv2):
    binary = os.environ.get('M20_ODIN_EXECUTABLE', '')
    serial = os.environ.get('M20_ODIN_SERIAL', '')
    source_depth_format = os.environ.get('M20_ODIN_DEPTH_FORMAT', '')
    calibration_file = os.environ.get('M20_ODIN_CALIBRATION', '')
    if not binary or not Path(binary).is_file() or not serial:
        raise RuntimeError('Odin executable and exact SDK serial must be configured')
    if source_depth_format != 'uint32_mm':
        raise RuntimeError('Odin depth units must be verified and configured first')
    factory = json.loads(Path(calibration_file).read_text())
    if (factory.get('serial') != serial or
            hashlib.sha256(factory.get('source_yaml', '').encode()).hexdigest() != factory.get('source_yaml_sha256')):
        raise RuntimeError('Odin factory calibration serial or source hash mismatch')
    process = subprocess.Popen([binary, '--serial', serial],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    opened = False
    last = {}
    source_last = {}
    source_segments = {}
    freshness = {}
    healthy_streams = set()
    healthy_reported = False
    failure = None
    try:
        for message, payload in _packets(process, stop):
            if message.get('type') == 'calibration':
                if opened or payload or message.get('serial') != serial:
                    raise ValueError('Unexpected or mismatched Odin calibration message')
                if (message.get('sdk_commit') != SDK_COMMIT or
                        message.get('firmware', {}).get('soc') != [0, 14, 1] or
                        message.get('firmware', {}).get('mcu') != [1, 5, 2] or
                        message.get('firmware', {}).get('daemon') != [0, 6, 1] or
                        message.get('host_capture_clock') != 'monotonic_ns' or
                        message.get('payload_endianness') != 'little'):
                    raise ValueError('Odin SDK/firmware/endianness changed; depth layout must be revalidated')
                out.open(recorder_calibration(message, factory))
                freshness = dict(wrist=time.monotonic(), depth=time.monotonic())
                opened = True
                continue
            if message.get('type') != 'frame' or not opened:
                raise ValueError('Odin frame arrived before device metadata')
            stream = message.get('stream')
            sequence = message.get('seq')
            if type(sequence) is not int or sequence < 0:
                raise ValueError('Invalid Odin frame sequence')
            now = time.monotonic()
            if any(now - stamp > 5 for stamp in freshness.values()):
                raise TimeoutError('An Odin stream stopped delivering fresh frames')
            if last.get(stream) == sequence:
                continue
            if sequence < last.get(stream, 0):
                raise ValueError('Odin frame sequence regressed')
            source_stamp = message.get('device_timestamp_raw')
            source_diagnostic = source_timestamp_diagnostics(source_stamp, source_last.get(stream))
            if source_diagnostic['source_timestamp_status'] == 'regressed':
                source_segments[stream] = source_segments.get(stream, 0) + 1
            image = decode_frame(message, payload, cv2, source_depth_format)
            if stream == 'wrist' and image.shape[:2] != (factory['rgb_intrinsics']['height'], factory['rgb_intrinsics']['width']):
                raise ValueError('Odin RGB dimensions changed; factory calibration no longer matches')
            last[stream] = sequence
            if source_diagnostic['source_timestamp_valid']:
                source_last[stream] = source_stamp
            freshness[stream] = now
            # Preserve the existing recorder's host-decoded-availability semantics.
            stamp = time.monotonic_ns()
            validate_capture_time(message.get('host_capture_ns'), stamp)
            metadata = dict(timing_schema=1, host_clock='minipc_monotonic_ns',
                            host_available_ns=stamp, host_callback_ns=message['host_capture_ns'],
                            pipeline_latency_ns=stamp-message['host_capture_ns'],
                            source_timestamp_raw=source_stamp, source_timestamp_unit='ns',
                            source_clock_domain='odin_boot_ns', source_clock_id='odin:'+serial,
                            exposure_time_verified=False,
                            device_timestamp_raw=message.get('device_timestamp_raw'),
                            timestamp_domain='vendor device timestamp (unconverted)',
                            bridge_host_capture_ns=message.get('host_capture_ns'),
                            bridge_host_capture_clock='monotonic_ns',
                            source_encoding=message.get('format'),
                            streams_registered=False)
            metadata.update(source_diagnostic)
            metadata.update(source_clock_segment=source_segments.get(stream, 0),
                            source_clock_segment_scope='stream_within_capture_generation')
            metadata.update(timing_diagnostics(message))
            if stream == 'depth':
                metadata.update(depth_scale_m=0.001, depth_zero_invalid=True,
                                source_dtype='uint32', source_units='mm',
                                depth_values_preserved_without_quantization=True)
            out.frame(cv2, stream, sequence, stamp, image, metadata)
            healthy_streams.add(stream)
            if not healthy_reported and healthy_streams == {'wrist', 'depth'}:
                _USB_RECOVERY.healthy_rgbd()
                healthy_reported = True
    except Exception as error:
        failure = error
        raise
    finally:
        try:
            if process.poll() is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    # Let an in-flight bounded frame finish while SDK cleanup runs.
                    # Waiting without draining the pipe would block its writer.
                    deadline = time.monotonic() + 10
                    with selectors.DefaultSelector() as drain:
                        for pipe in (process.stdout, process.stderr):
                            os.set_blocking(pipe.fileno(), False)
                            drain.register(pipe, selectors.EVENT_READ)
                        while process.poll() is None and time.monotonic() < deadline:
                            for key, _ in drain.select(0.1):
                                try:
                                    chunk = os.read(key.fileobj.fileno(), 65536)
                                except BlockingIOError:
                                    continue
                                if not chunk:
                                    drain.unregister(key.fileobj)
                    process.wait(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=2)
            else:
                process.wait()  # Explicitly reap before any recovery touches USB.
        finally:
            process.stdout.close()
            process.stderr.close()
        if failure is not None:
            _USB_RECOVERY.failed(failure, serial, stop)
