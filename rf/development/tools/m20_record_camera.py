"""Read-only camera workers for the M20 recorder (Python 3.8+).

Capture time t_ns is the host time when the decoded frame became available,
not a hardware-synchronized acquisition time. Transport and device timestamps
remain alongside it. No camera dependencies are imported by the control service.
"""
import ctypes
import multiprocessing as mp
import os
import queue
import re
import sys
import threading
import time
import uuid
from m20_preview_policy import MAX_JPEG_BYTES

PREVIEW_PERIOD_NS = 125_000_000  # 8 preview slots/second, independent of raw recording.
PREVIEW_MAX_AGE_NS = 500_000_000


def timing_metadata(meta, available_ns):
    """Preserve availability causality; source/callback times remain separate."""
    if type(available_ns) is not int or available_ns <= 0:
        raise ValueError('Invalid host availability timestamp')
    result = dict(meta)
    if result.get('host_available_ns', available_ns) != available_ns:
        raise ValueError('Conflicting host availability timestamps')
    callback = result.get('host_callback_ns', result.get('bridge_host_capture_ns'))
    if callback is not None and (type(callback) is not int or not 0 < callback <= available_ns):
        raise ValueError('Invalid callback timestamp')
    result.update(timing_schema=1, host_clock='minipc_monotonic_ns',
                  host_available_ns=available_ns, host_callback_ns=callback,
                  pipeline_latency_ns=None if callback is None else available_ns-callback,
                  exposure_time_verified=False)
    return result


def _encode(cv2, stream, image):
    if stream == 'depth':
        if image.dtype.name != 'uint16' or image.ndim != 2:
            raise ValueError('expected native Z16')
        ext, options = '.png', [cv2.IMWRITE_PNG_COMPRESSION, 1]
    else:
        ext, options = '.jpg', [cv2.IMWRITE_JPEG_QUALITY, 95]
    ok, encoded = cv2.imencode(ext, image, options)
    if not ok:
        raise ValueError('camera image encoding failed')
    return encoded.tobytes()


def _thumbnail(cv2, bgr):
    h, w = bgr.shape[:2]
    # Bound worst-case bursts (e.g. textured/noisy images) as well as average
    # frame rate. Only the display copy is resized; _encode stays untouched.
    for width, quality in ((640, 65), (480, 50), (320, 40)):
        out_w = min(width, w)
        small = cv2.resize(bgr, (out_w, max(1, round(h * out_w / w))), interpolation=cv2.INTER_AREA)
        ok, jpg = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if ok and jpg.nbytes <= MAX_JPEG_BYTES:
            return jpg.tobytes()
    return None


class _Output:
    def __init__(self, source, events, episode, preview_until):
        self.source = source
        self.events = events
        self.episode = episode
        self.preview_until = preview_until
        self.dropped = 0
        self.generation = uuid.uuid4().hex
        self.last_thumbnail = 0
        self.next_thumbnail = 0
        self.calibration = None
        self.published_calibration = False

    def publish(self, message):
        message.update(generation=self.generation, dropped=self.dropped)
        try:
            self.events.put_nowait(message)
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def open(self, calibration):
        self.generation = uuid.uuid4().hex
        self.calibration = calibration
        self.published_calibration = False

    def frame(self, cv2, stream, seq, stamp, image, meta):
        if not self.published_calibration:
            self.published_calibration = self.publish(dict(type='calibration', source=self.source,
                t_ns=stamp, calibration=self.calibration))
            if not self.published_calibration:
                return
        with self.episode.get_lock():
            episode = self.episode.value.decode('ascii') or None
        meta = dict(timing_metadata(meta, stamp), width=image.shape[1], height=image.shape[0])
        encoded = _encode(cv2, stream, image) if episode else None
        # Raw encoding and timestamps do not depend on the display preview.
        thumbnail = None
        if stream != 'depth' and self.preview_until.value >= stamp and stamp >= self.next_thumbnail:
            self.next_thumbnail = (stamp // PREVIEW_PERIOD_NS + 1) * PREVIEW_PERIOD_NS
            self.last_thumbnail = stamp
            try:
                thumbnail = _thumbnail(cv2, image)
            except Exception:
                # A UI preview encoder failure must not interrupt raw recording.
                thumbnail = None
        self.publish(dict(type='frame', stream=stream, seq=seq, t_ns=stamp,
                          episode=episode, bytes=encoded, thumbnail=thumbnail, meta=meta))


def _read_head(url, out, stop, cv2):
    import av
    with av.open(url, mode='r', options={'rtsp_transport': 'tcp', 'fflags': 'nobuffer'},
                 timeout=(5., 3.)) as container:
        stream = container.streams.video[0]
        codec = stream.codec_context
        out.open(dict(codec=codec.name, width=codec.width, height=codec.height,
                      advertised_fps=float(stream.average_rate) if stream.average_rate else None,
                      intrinsics=None, mount_extrinsics=None, timestamp='RTSP PTS / host decoded-image availability',
                      source_clock_domain='rtsp_pts', source_host_mapping=None, hardware_sync_verified=False))
        for seq, frame in enumerate(container.decode(stream)):
            decoded_ns = time.monotonic_ns()
            if stop.is_set():
                break
            time_base = frame.time_base or stream.time_base
            meta = dict(pts=frame.pts, time_base=([time_base.numerator, time_base.denominator]
                                                  if time_base is not None else None))
            image = frame.to_ndarray(format='bgr24')
            stamp = time.monotonic_ns()
            meta.update(source_timestamp_raw=frame.pts, source_timestamp_unit='pts_ticks',
                        source_clock_domain='rtsp_pts', source_clock_id='head_rtsp',
                        host_decode_completed_ns=decoded_ns,
                        color_conversion_latency_ns=stamp-decoded_ns)
            out.frame(cv2, 'head', seq, stamp, image, meta)
        if not stop.is_set():
            raise EOFError('RTSP stream ended')


def _intrinsics(profile):
    intr = profile.as_video_stream_profile().get_intrinsics()
    return dict(width=intr.width, height=intr.height, fx=intr.fx, fy=intr.fy,
                ppx=intr.ppx, ppy=intr.ppy, distortion=str(intr.model), coeffs=list(intr.coeffs),
                fps=profile.fps(), format=str(profile.format()))


def _read_wrist(serial, out, stop, cv2):
    if os.environ.get("M20_WRIST_BACKEND") == "odin":
        from m20_record_odin import read_wrist
        return read_wrist(out, stop, cv2)
    import numpy as np
    import pyrealsense2 as rs
    candidates = [dev for dev in rs.context().query_devices()
                  if '515' in dev.get_info(rs.camera_info.name)]
    if serial:
        serial_key = serial.lower().lstrip('0')
        candidates = [d for d in candidates
                      if d.get_info(rs.camera_info.serial_number).lower().lstrip('0') == serial_key]
    if len(candidates) != 1:
        raise RuntimeError('expected exactly one matching RealSense L515 (found %d)' % len(candidates))
    selected = candidates[0]
    actual_serial = selected.get_info(rs.camera_info.serial_number)
    config = rs.config()
    config.enable_device(actual_serial)
    config.enable_stream(rs.stream.color, 960, 540, rs.format.bgr8, 30)
    config.enable_stream(rs.stream.depth, 640, 480, rs.format.z16, 30)
    pipeline = rs.pipeline()
    # pyrealsense2 built from source may omit Python package metadata. Read the public native API version.
    native = ctypes.CDLL(rs.__file__)
    native.rs2_get_api_version.argtypes = [ctypes.c_void_p]
    native.rs2_get_api_version.restype = ctypes.c_int
    api = native.rs2_get_api_version(None)
    profile = pipeline.start(config)
    try:
        color = profile.get_stream(rs.stream.color)
        depth = profile.get_stream(rs.stream.depth)
        extr = depth.get_extrinsics_to(color)
        device = profile.get_device()
        out.open(dict(model=device.get_info(rs.camera_info.name), serial=actual_serial,
            firmware=device.get_info(rs.camera_info.firmware_version),
            sdk='%d.%d.%d' % (api // 10000, api // 100 % 100, api % 100),
            intrinsics=dict(wrist=_intrinsics(color), depth=_intrinsics(depth)),
            depth_scale_m=device.first_depth_sensor().get_depth_scale(), depth_zero_invalid=True,
            extrinsics=dict(from_frame='depth', to_frame='wrist_rgb', rotation=list(extr.rotation),
                            order='column-major', translation_m=list(extr.translation)),
            mount_extrinsics=None))
        last = {}
        while not stop.is_set():
            frames = pipeline.wait_for_frames(1600)
            stamp = time.monotonic_ns()
            for name, frame in [('wrist', frames.get_color_frame()), ('depth', frames.get_depth_frame())]:
                if not frame:
                    continue
                seq = int(frame.get_frame_number())
                if seq == last.get(name):
                    continue  # A frameset can repeat one stream when sensor rates differ.
                last[name] = seq
                image = np.asanyarray(frame.get_data())
                out.frame(cv2, name, seq, stamp, image, dict(
                    device_timestamp_ms=frame.get_timestamp(),
                    timestamp_domain=str(frame.get_frame_timestamp_domain()),
                    source_timestamp_raw=frame.get_timestamp(), source_timestamp_unit='ms',
                    source_clock_domain='realsense:'+str(frame.get_frame_timestamp_domain()),
                    source_clock_id='realsense:'+actual_serial))
    finally:
        pipeline.stop()


def _worker(source, config, events, episode, preview, stop):
    out = _Output(source, events, episode, preview)
    while not stop.is_set():
        try:
            import cv2
            cv2.setNumThreads(1)
            if source == 'wrist':
                _read_wrist(config, out, stop, cv2)
            else:
                _read_head(config, out, stop, cv2)
        except Exception as exc:
            message = str(exc).replace(config, '<source>') if config else str(exc)
            message = re.sub(r'\x1b\[[0-9;]*m', '', message)
            # SDK startup chatter can precede the actual failure by kilobytes.
            # Keep diagnostics in the journal and the useful tail in /status.
            print('camera_error '+source+' '+type(exc).__name__+': '+message[-4096:], file=sys.stderr, flush=True)
            out.publish(dict(type='error', source=source, error=type(exc).__name__+': '+message[-700:],
                             t_ns=time.monotonic_ns()))
        stop.wait(1.)


class CameraHub:
    """One spawned process per physical camera. All disk I/O belongs to the recorder."""
    def __init__(self, head_url, serial=None):
        self.config = {'head': head_url, 'wrist': serial}
        self.ctx = mp.get_context('spawn')
        self.events = self.ctx.Queue(maxsize=64)
        self.episode = self.ctx.Array(ctypes.c_char, 128)
        self.stop = self.ctx.Event()
        self.processes = {}
        self.previews = {name: self.ctx.Value('q', 0) for name in self.config}
        self.thumbs = {}
        self.cals = {}
        self.lock = threading.Lock()

    def start(self):
        for source in self.config:
            self._start_source(source)

    def _start_source(self, source):
        process = self.ctx.Process(target=_worker, name='m20-record-'+source,
            args=(source, self.config[source], self.events, self.episode,
                  self.previews[source], self.stop), daemon=True)
        process.start()
        self.processes[source] = process

    def record(self, episode_id):
        value = (episode_id or '').encode('ascii')
        if len(value) >= 128:
            raise ValueError('episode ID too long')
        with self.episode.get_lock():
            self.episode.value = value

    def calibration(self):
        with self.lock:
            return dict(self.cals)

    def poll(self, timeout=0):
        try:
            event = self.events.get(timeout=timeout)
        except queue.Empty:
            return None
        kind = event['type']
        with self.lock:
            if kind == 'calibration':
                self.cals[event['source']] = event['calibration']
                self.thumbs.pop(event['source'], None)
            elif kind == 'error':
                self.cals.pop(event['source'], None)
                self.thumbs.pop(event['source'], None)
            elif kind == 'frame':
                thumbnail = event.pop('thumbnail', None)
                if thumbnail:
                    self.thumbs[event['stream']] = event['t_ns'], thumbnail
        return event

    def preview(self, stream):
        now = time.monotonic_ns()
        self.previews[stream].value = now + 2*10**9
        with self.lock:
            stamp, image = self.thumbs.get(stream, (0, None))
        return image if now-stamp < PREVIEW_MAX_AGE_NS else None

    def close(self):
        self.stop.set()
        for process in self.processes.values():
            grace = 12 if os.environ.get("M20_WRIST_BACKEND") == "odin" and process.name == "m20-record-wrist" else 1.5
            process.join(grace)
            if process.is_alive():
                process.terminate()
                process.join(2)
        self.events.close()
        self.events.cancel_join_thread()


def probe():
    """Commission a camera outside the recorder, with bounded time and no files."""
    import argparse
    from collections import Counter
    import json
    parser = argparse.ArgumentParser(description="Camera-only live decode and encoding check")
    parser.add_argument('--head-url', default='rtsp://10.21.31.103:8554/video1')
    parser.add_argument('--wrist-serial', default='00000000F1380095')
    parser.add_argument('--source', choices=('head', 'wrist', 'both'), default='both')
    parser.add_argument('--seconds', type=float, default=12.)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error('seconds must be 1..600')
    hub = CameraHub(args.head_url, args.wrist_serial)
    if args.source != 'both':
        hub.config = {args.source: hub.config[args.source]}
    counts = Counter()
    byte_counts = Counter()
    dropped = Counter()
    info = {}
    errors = {}
    start = time.monotonic()
    span = {}
    try:
        hub.record('diagnostic')
        hub.start()
        while time.monotonic()-start < args.seconds:
            item = hub.poll(.2)
            if item is None:
                continue
            if item['type'] == 'error':
                errors[item['source']] = item['error']
            if item['type'] != 'frame':
                continue
            name = item['stream']
            if item['bytes']:
                counts[name] += 1
                byte_counts[name] += len(item['bytes'])
                first = span.get(name, (item['t_ns'],))[0]
                span[name] = (first, item['t_ns'])
            info.setdefault(name, item['meta'])
            dropped[name] = max(dropped[name], item['dropped'])
            errors.pop('wrist' if name == 'depth' else name, None)
    finally:
        hub.close()
    fps = {name:round((counts[name]-1)*1e9/(last-first),2) for name,(first,last) in span.items() if last > first}
    print(json.dumps(dict(frames=counts, encoded_bytes=byte_counts, delivered_fps=fps, metadata=info, camera_calibration=hub.calibration(),
                          dropped=dropped, errors=errors), indent=2))
    required = {'head'} if args.source == 'head' else {'wrist', 'depth'}
    if args.source == 'both':
        required.add('head')
    return 0 if all(counts[n] >= 2 for n in required) and not errors else 1


if __name__ == '__main__':
    raise SystemExit(probe())
