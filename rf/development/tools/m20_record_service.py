#!/usr/bin/env python3
"""Local-only VLA recorder. The IPC endpoint receives telemetry and has no control channel."""
import argparse
import contextlib
from collections import Counter, deque
import datetime
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import threading
import time
import uuid
from m20_dataset_calibration import LEGACY_MODEL_FILES, model_sources
from m20_battery_status import battery_status
from teleop_mapping import TeleopMapping
from m20_preview_policy import PreviewBudget

NS = 1_000_000_000
GIB = 1024 ** 3
GAP = 2 * NS
STREAMS = ('head', 'wrist', 'depth')
DEBUG_STREAMS = {'head': ('head',), 'wrist': ('wrist', 'depth'), 'all': STREAMS}
MODEL_FILES = LEGACY_MODEL_FILES  # historical recordings/tests retain these paths
SOURCE_MODULES = (
    'm20_record_service', 'm20_record_camera', 'm20_record_odin', 'm20_record_events', 'm20_dataset_calibration',
    'm20_battery_status', 'm20_preview_policy', 'm20_odin_usb_recovery',
    'm20_posture_service', 'm20_dual_control', 'm20_arm_touch_control', 'm20_continuous_teleop', 'm20_posture_test',
    'm20_stick_trial', 'm20_wake', 'm20_status', 'm20_control_lease', 'g20_mode_switch',
    'realman_motion_backend', 'realman_shadow_backend', 'realman_stow',
    'realman_command_gate', 'realman_feedback_backend', 'realman_state',
    'realman_teleop', 'realman_gripper', 'realman_tracking', 'realman_speed',
    'realman_cartesian', 'realman_planning_runtime', 'realman_model_profile',
    'realman_pose_follow', 'realman_pose_gate',
    'teleop_mapping',
)


def mapping_snapshot(value):
    """Validate and copy only versioned mapping fields; absent metadata is unknown."""
    if not isinstance(value, dict) or type(value.get('schema')) is not int or value['schema'] != 1:
        return None
    try:
        snapshot = TeleopMapping(value['name'], value['dog_signs'], value['arm_signs']).snapshot()
    except (KeyError, ValueError, TypeError):
        return None
    if any(value.get(key) != snapshot[key] for key in
           ('hash', 'dog_axis_order', 'arm_axis_order', 'input_axis_order')):
        return None
    # Rebuilding prevents mutable input aliasing and copying unrelated fields
    # (credentials, paths, or an arbitrary payload) into recorded metadata.
    return snapshot


def installed_hashes(directory):
    hashes = {}
    for module in SOURCE_MODULES:
        name = module + '.py'
        try:
            hashes[name] = hashlib.sha256((directory/name).read_bytes()).hexdigest()
        except OSError:
            hashes[name] = None
    return hashes


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def line(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'


def sync_dir(directory):
    fd = os.open(str(directory), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put_json(path, value):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as output:
        output.write(line(value))
        output.flush()
        os.fsync(output.fileno())
    tmp.replace(path)
    sync_dir(path.parent)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def valid_id(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise ValueError('无效的录制编号') from None
    return value


class NotReady(Exception):
    pass


class DispatchCadence:
    """Keep only inter-send durations while one actuator is under continuous control."""
    WINDOW = 4096
    BREAK_NS = 250_000_000

    def __init__(self):
        self.samples = {k: deque(maxlen=self.WINDOW) for k in ('dog_sent', 'arm_sent')}
        self.total = Counter()
        self.long_gaps = Counter()
        self.reset()

    def reset(self):
        self.mode = None
        self.previous = None

    def observe(self, kind, stamp, data):
        if kind == 'mode':
            mode = (data.get('mode'), data.get('epoch'), data.get('active') is True and not data.get('pending'))
            if mode != self.mode:
                self.previous = None
                self.mode = mode
            return
        if kind in ('boundary', 'arm_stop', 'arm_stop_ack', 'dog_rejected', 'posture_attempt',
                    'posture_sent', 'calibration_changed', 'gripper_sent',
                    'arm_stow_request', 'arm_stow_sent') or kind.endswith('_failed'):
            self.reset()
            return
        if kind not in self.samples or not self.mode or not self.mode[2]:
            return
        device = self.mode[0]
        axes = data.get('axes')
        if ((kind == 'arm_sent' and device != 'ARM') or
            (kind == 'dog_sent' and (device != 'DOG' or not isinstance(axes,(list,tuple))
                                     or len(axes) != 3 or not any(axes)))):
            self.previous = None
            return
        marker = data.get('seq' if kind == 'dog_sent' else 'generation')
        if self.previous:
            last_stamp, last_marker = self.previous
            delta = stamp - last_stamp
            if kind == 'dog_sent' and type(last_marker) is int:
                contiguous = marker == (last_marker+1) % 65536
            else:
                contiguous = marker == last_marker
            if delta > self.BREAK_NS:
                self.long_gaps[kind] += 1
            elif contiguous and delta > 0:
                self.samples[kind].append(delta)
                self.total[kind] += 1
        self.previous = stamp, marker

    def report(self):
        summary = {}
        for kind, samples in self.samples.items():
            ordered = sorted(samples)
            n = len(ordered)
            if not n:
                summary[kind] = None
                continue
            result = dict(n=n, total=self.total[kind])
            for p in (50, 95, 99):
                result['p%d_ms' % p] = ordered[math.ceil(n*p/100)-1]/1e6
            summary[kind] = result
        return dict(streams=summary, excluded_long_gaps=dict(self.long_gaps))


class Episode:
    """Write quality before the terminal manifest. A recording manifest always means unfinished."""
    def __init__(self, path, manifest):
        self.path, self.manifest = path, manifest
        self.last = {}
        self.counts = Counter()
        self.missing = Counter()
        self.max_gap = Counter()
        self.max_feedback_age = Counter()
        self.clock_resets = Counter()
        self.transport_frame_drops = Counter()
        self.max_camera_offset_change = Counter()
        self.max_camera_pipeline_latency = Counter()
        self.clock = {}
        self.utc_offset_ns = None
        self.camera_generation = {}
        self.inter_camera_skew = None
        self.last_image = {}
        self.requested = None
        self.finish_ns = None
        self.events = self.frames = None
        self.standby_dispatch = None
        self.dispatch = DispatchCadence()

    def open(self):
        # Reserve space for the terminal manifest and quality report following an ENOSPC.
        with (self.path / '.reserve').open('wb') as reserve:
            os.posix_fallocate(reserve.fileno(), 0, 128 * 1024)
        self.events = (self.path / 'events.jsonl').open('x', encoding='utf-8')
        self.frames = (self.path / 'frames.jsonl').open('x', encoding='utf-8')

    def report(self):
        return dict(passed=False, event_and_frame_counts=dict(self.counts),
                    missing_source_frames=dict(self.missing), camera_queue_drops=dict(self.transport_frame_drops),
                    max_gap_ms=dict(self.max_gap),
                    max_feedback_age_ms=dict(self.max_feedback_age),
                    source_clock_resets=dict(self.clock_resets),
                    max_source_to_host_offset_change_ms=dict(self.max_camera_offset_change),
                    max_nearest_previous_head_wrist_arrival_skew_ms=self.inter_camera_skew,
                    command_events_lost=self.counts['telemetry_lost'],
                    dispatch_cadence=dict(standby_before_start=self.standby_dispatch, recording=self.dispatch.report(),
                        window_intervals=self.dispatch.WINDOW, gap_above_ms_excluded=self.dispatch.BREAK_NS/1e6,
                        basis='producer_monotonic_ns; active mode; consecutive nonzero dog or arm dispatches; nearest-rank percentiles'),
                    sync_basis='mini_pc_monotonic_arrival_not_hardware_sync',
                    timing_schema=1, hardware_sync_verified=False,
                    # m20-async-restore: quality describes raw recording integrity.
                    recording_mode='raw_async', temporal_alignment_applied=False,
                    training_readiness='not_assessed', quality_scope='recording_integrity',
                    max_camera_pipeline_latency_ms=dict(self.max_camera_pipeline_latency))

    def observe(self, key, stamp):
        if key in self.last:
            self.max_gap[key] = max(self.max_gap[key], (stamp-self.last[key])/1e6)
        self.last[key] = max(self.last.get(key, 0), stamp)

    def event(self, event, seed=False):
        kind, stamp = event['kind'], event['t_ns']
        self.dispatch.observe(kind, stamp, event['data'])
        self.events.write(line(dict(event, seed=True) if seed else event))
        self.counts[kind] += 1
        if kind.endswith(('_feedback', '_sent')):
            self.observe(kind, stamp)
        if kind == 'heartbeat':
            realtime = event['data'].get('utc_ns')
            if type(realtime) is int:
                offset = realtime-stamp
                if self.utc_offset_ns is not None and abs(offset-self.utc_offset_ns) > 50_000_000:
                    self.clock_resets['mini_pc_realtime_step_gt_50ms'] += 1
                self.utc_offset_ns = offset

    def frame(self, item):
        stream, stamp = item['stream'], item['t_ns']
        data = item['bytes']
        seq, generation = item['seq'], item['generation']
        previous = self.last_image.get(stream)
        if previous and previous[0] == generation and seq > previous[1] + 1:
            self.missing[stream] += seq - previous[1] - 1
        self.last_image[stream] = (generation, seq)
        self.observe(stream, stamp)
        if stream in ('head', 'wrist') and 'head' in self.last and 'wrist' in self.last:
            skew = abs(self.last['head'] - self.last['wrist']) / 1e6
            self.inter_camera_skew = max(self.inter_camera_skew or 0, skew)
        index = self.counts[stream]
        suffix = 'png' if stream == 'depth' else 'jpg'
        rel = Path('images') / stream / ('%05d' % (index // 512)) / ('%09d.%s' % (index, suffix))
        target = self.path / rel
        if index % 512 == 0:
            target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as image:
            image.write(data)
        meta = item.get('meta', {})
        previous = self.clock.get(stream)
        source = meta.get('source_ts_ms', meta.get('device_timestamp_ms'))
        if meta.get('source_timestamp_unit') == 'ns' and type(meta.get('source_timestamp_raw')) is int:
            source = meta['source_timestamp_raw'] / 1e6
        latency = meta.get('pipeline_latency_ns')
        if type(latency) is int and latency >= 0:
            self.max_camera_pipeline_latency[stream] = max(self.max_camera_pipeline_latency[stream], latency / 1e6)
        if source is None and meta.get('pts') is not None and meta.get('time_base'):
            from fractions import Fraction
            tb = meta['time_base']
            if isinstance(tb, (tuple, list)):
                ratio = Fraction(*tb)
            else:
                ratio = Fraction(str(tb))
            source = float(ratio * meta['pts'] * 1000)
        if source is not None and math.isfinite(source):
            offset = stamp / 1e6 - source
            if previous and previous[0] == generation:
                if previous[1] >= source:
                    self.clock_resets[stream] += 1
                self.max_camera_offset_change[stream] = max(self.max_camera_offset_change[stream], abs(offset-previous[2]))
            base = previous[2] if previous and previous[0] == generation else offset
            self.clock[stream] = (generation, source, base)
        self.frames.write(line(dict(stream=stream, path=rel.as_posix(), t_ns=stamp, seq=seq,
                                    generation=generation, meta=meta)))
        self.counts[stream] += 1

    def finish(self, result, reason, stamp):
        with contextlib.suppress(FileNotFoundError):
            (self.path / '.reserve').unlink()
        for handle in (self.events, self.frames):
            if handle is not None:
                try:
                    handle.flush()
                    os.fsync(handle.fileno())
                finally:
                    handle.close()
        quality = self.report()
        quality.update(passed=(result != 'incomplete' and not self.manifest['debug']
                               and all(self.counts[stream] for stream in STREAMS)
                               and not self.counts['telemetry_lost']), reason=reason)
        put_json(self.path/'quality.json', quality)
        self.manifest.update(end_ns=stamp, end_utc=utc(), result=result, reason=reason)
        put_json(self.path/'manifest.json', self.manifest)


class Recorder:
    def __init__(self, root, cameras, model_root, fk_file, min_free=10*GIB,
                 clock=time.monotonic_ns, disk_free=lambda p: shutil.disk_usage(p).free,
                 model_profile=None):
        self.root, self.cameras = Path(root), cameras
        self.model_root, self.fk_file = Path(model_root), Path(fk_file)
        self.model_profile = (os.environ.get('M20_ARM_MODEL_PROFILE', '')
                              if model_profile is None else model_profile)
        self.min_free, self.clock, self.disk_free = min_free, clock, disk_free
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.active, self.last, self.last_error = None, None, ''
        self.device_state = {}
        # Display-only cache: do not add a new seeded/required recording stream.
        self.latest_battery_event = None
        self.seen = {}
        self.invalid_latest = set()
        self.recent = {s: deque(maxlen=60) for s in STREAMS}
        self.frame_generation = {}
        self.calibration = {}
        self.camera_drops = {}
        self.camera_error = {}
        self.transport = None
        self.boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        self.source_sha256 = installed_hashes(Path(__file__).resolve().parent)
        self.last_disk = self.clock()
        self.standby_since = self.last_disk
        self.standby_dispatch = DispatchCadence()
        self.free = self.disk_free(self.root)
        self.refresh_model_sources()
        self.recover()

    def refresh_model_sources(self):
        self.model_error = ''
        try:
            self.model_paths, _ = model_sources(self.model_root, self.model_profile)
        except (OSError, ValueError, TypeError) as exc:
            # A removed/broken replacement profile must not silently select the
            # old arm model; camera-only diagnostics can still be recorded.
            self.model_paths = {}
            self.model_error = '机械臂模型配置不可用：'+str(exc)
        self.model_paths['fk.json'] = self.fk_file
        self.missing_model = [k for k, path in self.model_paths.items() if not path.is_file()]

    def recover(self):
        last_stamp = 0
        for path in self.root.glob('*/manifest.json'):
            try:
                m = read_json(path)
                if m['result'] == 'recording':
                    with contextlib.suppress(FileNotFoundError):
                        (path.parent/'.reserve').unlink()
                    reason = '服务中断，已保留可读取的原始文件'
                    put_json(path.parent/'quality.json', dict(passed=False, reason=reason))
                    m.update(result='incomplete', reason=reason, end_ns=None, recovered_utc=utc())
                    put_json(path, m)
                stamp = path.stat().st_mtime_ns
                if stamp >= last_stamp:
                    self.last, last_stamp = self.summary(m), stamp
            except (ValueError, KeyError, OSError) as exc:
                self.last_error = '读取历史记录失败：%s (%s)' % (path.parent.name, type(exc).__name__)

    @staticmethod
    def summary(manifest):
        return {k: manifest.get(k) for k in ('id', 'task', 'debug', 'result', 'reason')}

    def age(self, key, now):
        return (now-self.seen[key])/NS if key in self.seen else None

    def camera_ready(self, stream):
        source = 'head' if stream == 'head' else 'wrist'
        calib = self.calibration.get(source)
        return (calib is not None and self.frame_generation.get(stream) == calib['generation'])

    def required(self, streams, debug, starting=False):
        if debug:
            return list(streams)
        return list(streams) + ['heartbeat', 'input', 'mode', 'dog_motion', 'dog_basic',
                                'arm_feedback', 'gripper_feedback']

    def last_required(self, key, starting):
        stamp = self.seen.get(key)
        if key == 'gripper_feedback' and stamp is not None and not starting:
            # The arm transport intentionally suppresses gripper queries while transmitting joints.
            # Allow one stale-data interval after the last joint command for polling to resume.
            return max(stamp, self.seen.get('arm_sent', 0), self.seen.get('arm_stow_sent', 0))
        return stamp

    def reason(self, streams, debug, now, starting=False):
        if self.free < self.min_free:
            return '磁盘可用空间低于 %.1f GiB' % (self.min_free/GIB)
        if starting and not debug and self.model_error:
            return self.model_error
        if starting and not debug and self.missing_model:
            return '缺少标定文件 ' + ', '.join(self.missing_model)
        for key in self.required(streams, debug, starting):
            if starting and key in self.invalid_latest:
                return '等待有效数据 '+key
            stamp = self.last_required(key, starting)
            age = (now-stamp)/NS if stamp is not None else None
            if age is None or age < 0 or age >= GAP/NS:
                source = 'wrist' if key == 'depth' else key
                return '等待数据 %s%s' % (key, '：'+self.camera_error[source] if source in self.camera_error else '')
            if starting and key in STREAMS and not self.camera_ready(key):
                return '等待相机参数 '+key
        if starting and not debug:
            gripper = self.device_state['gripper_feedback']['data']
            if gripper.get('status') != 1 or gripper.get('enable') != 1 or gripper.get('error') != 0:
                return '夹爪反馈未就绪'
        return ''

    def status(self):
        with self.lock:
            now = self.clock()
            reason = self.reason(STREAMS, False, now, True)
            debug_modes = {}
            for camera, required_streams in DEBUG_STREAMS.items():
                blocker = self.reason(required_streams, True, now, starting=True)
                debug_modes[camera] = dict(ready=not blocker, reason=blocker)
            streams = {}
            for s, times in self.recent.items():
                dt = (times[-1]-times[0])/NS if len(times) > 1 else 0
                age = self.age(s, now)
                fps = (len(times)-1)/dt if dt > 0 and age is not None and age < 2 else 0.
                streams[s] = dict(age_s=age, fps=round(fps, 1))
            active = None
            if self.active:
                m = self.active.manifest
                active = dict(self.summary(m), elapsed_s=round((now-m['start_ns'])/NS, 1),
                              finishing=self.active.finish_ns is not None)
            return dict(ready=not reason, reason=reason, debug_modes=debug_modes,
                        active=active, last=self.last, streams=streams,
                        battery=battery_status(self.latest_battery_event, now),
                        free_gib=round(self.free/GIB, 2), last_error=self.last_error)

    def start(self, body):
        ident = valid_id(body.get('id'))
        task = body.get('task')
        if not isinstance(task, str) or not task.strip() or len(task) > 512:
            raise ValueError('需要 1 至 512 字的任务描述')
        task = task.strip()
        debug = body.get('debug', False)
        if type(debug) is not bool:
            raise ValueError('无效的调试标记')
        camera = body.get('camera')
        if camera is not None and (not debug or camera not in DEBUG_STREAMS):
            raise ValueError('调试相机必须是 head、wrist 或 all')
        with self.lock:
            path = self.root / ident
            if path.exists():
                try:
                    existing = read_json(path/'manifest.json')
                except (OSError, ValueError) as exc:
                    raise NotReady('已存在无法恢复的相同编号') from exc
                if (existing['task'] != task or existing['debug'] != debug or
                    (camera and existing['streams'][0] != camera)):
                    raise NotReady('该编号已用于其他录制请求')
                return self.status()
            if self.active:
                raise NotReady('请先结束当前录制')
            now = self.clock()
            self.free = self.disk_free(self.root)
            self.refresh_model_sources()
            streams = STREAMS
            if debug:
                if camera is None:
                    camera = 'head' if not self.reason(DEBUG_STREAMS['head'], True, now, True) else 'wrist'
                streams = DEBUG_STREAMS[camera]
            reason = self.reason(streams, debug, now, True)
            if reason:
                raise NotReady(reason)
            path.mkdir(mode=0o700)
            metadata = dict(files={}, cameras={s:c['calibration'] for s,c in self.calibration.items()},
                            generations={s:{c['generation']:c['calibration']} for s,c in self.calibration.items()},
                            wrist_to_flange=None, head_to_base=None)
            mode = self.device_state.get('mode', {})
            mode_stamp = mode.get('t_ns')
            mapping = (mapping_snapshot(mode.get('data', {}).get('teleop_mapping'))
                       if type(mode_stamp) is int and 0 <= now-mode_stamp < GAP else None)
            m = dict(schema_version=1, id=ident, task=task, debug=debug, result='recording',
                     timing_schema=1, host_clock='minipc_monotonic_ns', hardware_sync_verified=False,
                     start_ns=now, start_utc=utc(), boot_id=self.boot, utc_anchor_ns=time.time_ns(),
                     mono_anchor_ns=self.clock(), streams=list(streams), calibration=metadata,
                     installed_source_sha256=self.source_sha256,
                     teleop_mapping=mapping,
                     teleop_mapping_event_ns=mode_stamp if mapping is not None else None)
            ep = Episode(path, m)
            ep.standby_dispatch = self.standby_dispatch.report()
            ep.camera_generation = {s:self.frame_generation[s] for s in streams}
            try:
                put_json(path/'manifest.json', m)
                for name, src in self.model_paths.items():
                    if name == 'fk.json':
                        continue  # validate against the selected sources before copying
                    if debug and name in self.missing_model:
                        continue
                    data = src.read_bytes()
                    target = path/'calibration'/name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    metadata['files'][name] = dict(path=target.relative_to(path).as_posix(),
                                                   sha256=hashlib.sha256(data).hexdigest())
                expected = {k:record['sha256'] for k,record in metadata['files'].items()}
                try:
                    data = self.fk_file.read_bytes()
                    fk = json.loads(data)
                    if (self.model_error or self.missing_model or
                            fk.get('source_hashes') != expected):
                        raise ValueError('model configuration does not match frozen FK')
                except (OSError, ValueError, TypeError, AttributeError):
                    if not debug:
                        raise NotReady('模型标定已更改，请重新生成 fk.json')
                    metadata['model_error'] = self.model_error or '缺少当前模型的 FK 快照，未附带旧臂标定'
                else:
                    target = path/'calibration/fk.json'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    metadata['files']['fk.json'] = dict(path='calibration/fk.json',
                                                        sha256=hashlib.sha256(data).hexdigest())
                put_json(path/'manifest.json', m)
                ep.open()
                for seed in sorted(self.device_state.values(), key=lambda e:e['t_ns']):
                    ep.event(seed, seed=True)
                self.cameras.record(ident)
                self.standby_dispatch.reset()
                self.active = ep
                self.last_error = ''
            except Exception as exc:
                ep.finish('incomplete', '启动录制失败：'+type(exc).__name__, self.clock())
                raise
            return self.status()

    def request_finish(self, ident, result):
        valid_id(ident)
        if result not in ('success', 'failure', 'discard'):
            raise ValueError('需要选择成功、失败或废弃')
        with self.lock:
            ep = self.active
            if not ep or ep.manifest['id'] != ident:
                path = self.root/ident/'manifest.json'
                if path.exists():
                    m = read_json(path)
                    if m['result'] == result:
                        return
                    if m['result'] == 'incomplete':
                        raise NotReady('录制已异常结束：'+str(m.get('reason') or ident))
                raise NotReady('该录制未进行或结束标记不同')
            if ep.requested == result:
                return
            if ep.requested:
                raise NotReady('已有不同的结束请求')
            ep.requested, ep.finish_ns = result, self.clock()
            self.cameras.record(None)

    def end(self, result, reason, stamp):
        ep = self.active
        if ep is None:
            return
        self.active = None
        self.standby_since = self.clock()
        self.standby_dispatch.reset()
        try:
            self.cameras.record(None)
            ep.finish(result, reason, stamp)
            self.last = self.summary(ep.manifest)
        except (OSError, ValueError) as exc:
            self.last_error = '写盘失败：'+str(exc)
            self.last = dict(self.summary(ep.manifest), result='incomplete', reason=self.last_error)
            for f in (ep.frames, ep.events):
                if f and not f.closed:
                    with contextlib.suppress(OSError):
                        f.close()
        finally:
            self.changed.notify_all()

    def fail(self, reason):
        with self.lock:
            self.last_error = reason
            self.end('incomplete', reason, self.clock())

    @staticmethod
    def is_usable(key, data):
        def finite(v):
            return type(v) in (int, float) and math.isfinite(v)
        if key == 'input':
            axes = data.get('axes')
            age = data.get('sample_age_ms')
            return (data.get('valid') is True and not data.get('backlog_discarded')
                    and isinstance(axes, (list,tuple)) and len(axes) == 4
                    and all(finite(a) and abs(a) <= 1 for a in axes)
                    and finite(age) and 0 <= age <= 200)
        if key in ('dog_motion', 'dog_basic'):
            items = data.get('items')
            if not isinstance(items, dict):
                return False
            if key == 'dog_basic':
                basic = items.get('BasicStatus')
                return isinstance(basic, dict) and type(basic.get('MotionState')) is int
            motion = items.get('MotionStatus')
            return isinstance(motion, dict) and all(
                finite(motion.get(k)) for k in ('Height','Roll','Pitch','LinearX','LinearY','OmegaZ'))
        if key == 'arm_feedback':
            q = data.get('q')
            return isinstance(q, (list,tuple)) and len(q) == 6 and all(finite(v) for v in q)
        if key == 'gripper_feedback':
            return (data.get('status') == 1 and data.get('enable') == 1 and data.get('error') == 0
                    and type(data.get('actpos')) is int and 0 <= data['actpos'] <= 1000)
        return True

    def event(self, e):
        now = self.clock()
        try:
            stamp, kind, data = e['t_ns'], e['kind'], e['data']
            producer, seq, lost = e['producer'], e['seq'], e['dropped']
            if (e.get('v') != 1 or not isinstance(kind,str) or not isinstance(data,dict)
                or type(stamp) is not int or not 0 < stamp <= now or type(seq) is not int
                or type(lost) is not int or lost<0 or seq<0 or not isinstance(producer,str)):
                raise ValueError('invalid event types')
        except (KeyError, ValueError, TypeError) as exc:
            self.fail('无效控制遥测：'+str(exc))
            return
        if kind == 'mode' and 'teleop_mapping' in data:
            data = dict(data, teleop_mapping=mapping_snapshot(data['teleop_mapping']))
            e = dict(e, data=data)
        with self.lock:
            previous = self.transport
            if previous and (producer != previous[0] or seq != previous[1]+1 or lost != previous[2]):
                self.standby_dispatch.reset()
                if self.active:
                    self.active.dispatch.reset()
                if self.active and not self.active.manifest['debug']:
                    self.active.counts['telemetry_lost'] += max(1,seq-previous[1]-1,lost-previous[2])
                    self.fail('控制遥测进程改变或事件丢失')
                if producer != previous[0]:
                    self.device_state.clear()
                    self.latest_battery_event = None
                    self.invalid_latest.clear()
                    self.seen = {k:v for k,v in self.seen.items() if k in STREAMS}
            self.transport = producer, seq, lost
            key = kind
            if kind == 'dog_feedback':
                key = {4:'dog_motion',6:'dog_basic'}.get(data.get('cmd'), 'dog_'+str(data.get('cmd')))
                if type(data.get('cmd')) is int and data['cmd'] == 5:
                    # Retain the newest report, even malformed: the UI must not
                    # keep showing an older healthy value after bad telemetry.
                    self.latest_battery_event = e
            if kind == 'g20_input':
                key = 'input'
            ep = self.active
            usable = self.is_usable(key, data)
            prior = self.last_required(key, starting=False)
            if (ep and prior and key in self.required(ep.manifest['streams'], ep.manifest['debug'])
                    and stamp - prior >= GAP):
                self.fail('必需数据流中断超过 2 秒：'+key)
            if usable:
                self.invalid_latest.discard(key)
                self.seen[key] = max(self.seen.get(key, 0), stamp)
                if key in ('mode', 'dog_basic', 'dog_motion', 'arm_feedback', 'gripper_feedback'):
                    self.device_state[key] = e
            else:
                self.invalid_latest.add(key)
            ep = self.active
            if ep is None and stamp >= self.standby_since:
                self.standby_dispatch.observe(kind, stamp, data)
            if ep and stamp >= ep.manifest['start_ns'] and (ep.finish_ns is None or stamp <= ep.finish_ns):
                ep.event(e)
                if key in ('arm_feedback', 'dog_basic', 'dog_motion', 'gripper_feedback'):
                    rx = data.get('rx_mono_ns', stamp)
                    if type(rx) is int and 0 < rx <= stamp:
                        ep.max_feedback_age[key] = max(ep.max_feedback_age[key], (now-rx)/1e6)

    def camera(self, item):
        with self.lock:
            kind = item['type']
            if kind == 'error':
                self.camera_error[item['source']] = item['error']
                self.calibration.pop(item['source'], None)
                return
            if kind == 'calibration':
                self.calibration[item['source']] = item
                return
            if kind != 'frame':
                return
            s, t = item['stream'], item['t_ns']
            if s not in STREAMS:
                return
            src = 'wrist' if s=='depth' else s
            count = item.get('dropped', 0)
            prefix = self.camera_drops.get(src, count)
            self.camera_drops[src] = count
            if self.active and count > prefix:
                self.active.transport_frame_drops[src] += count-prefix
            self.camera_error.pop(src, None)
            if self.frame_generation.get(s) != item['generation']:
                self.recent[s].clear()
            prior = self.seen.get(s)
            if self.active and prior and s in self.active.manifest['streams'] and t-prior >= GAP:
                self.fail('相机数据中断超过 2 秒：'+s)
            self.seen[s] = t
            self.recent[s].append(t)
            self.frame_generation[s] = item['generation']
            ep = self.active
            if not ep or s not in ep.manifest['streams']:
                return
            if t < ep.manifest['start_ns'] or (ep.finish_ns is not None and t > ep.finish_ns):
                return
            if ep.camera_generation[s] != item['generation']:
                if not self.camera_ready(s):
                    self.fail('相机重新连接后缺少标定：'+s)
                    return
                ep.camera_generation[s] = item['generation']
                generations = ep.manifest['calibration']['generations'].setdefault(src, {})
                generations[item['generation']] = self.calibration[src]['calibration']
                put_json(ep.path/'manifest.json', ep.manifest)
            if item.get('episode') != ep.manifest['id'] or item.get('bytes') is None:
                return
            ep.frame(item)

    def tick(self):
        with self.lock:
            now = self.clock()
            if now-self.last_disk >= NS:
                self.free = self.disk_free(self.root)
                self.last_disk = now
                if self.active:
                    self.active.events.flush()
                    self.active.frames.flush()
                elif self.missing_model or self.model_error:
                    self.refresh_model_sources()
            ep = self.active
            if not ep:
                return
            streams = ep.manifest['streams']
            reason = self.reason(streams, ep.manifest['debug'], now)
            if reason:
                self.fail(reason)
                return
            # Fresh metadata alone does not prove that an encoder or disk writer is progressing.
            if ep.finish_ns is None:
                for s in streams:
                    if now-ep.last.get(s,ep.manifest['start_ns']) >= GAP:
                        self.fail('未写入新图像 '+s)
                        return
            else:
                fence = list(streams) + ([] if ep.manifest['debug'] else ['heartbeat'])
                if all(self.seen.get(s,0) > ep.finish_ns for s in fence):
                    if all(ep.counts[s] for s in streams):
                        self.end(ep.requested, '', ep.finish_ns)
                    else:
                        self.fail('录制过短，缺少完整图像')
                elif now-ep.finish_ns >= GAP:
                    self.fail('等待末尾图像或控制事件超时')


class Handler(BaseHTTPRequestHandler):
    server_version = 'M20Recorder/1'

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, fmt, *args):
        # Routine status polling would fill the journal and includes user-controlled URLs.
        pass

    def reply(self, code, data, content_type='application/json; charset=utf-8'):
        body = data if isinstance(data, bytes) else line(data).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def authenticated(self):
        if self.client_address[0] != self.server.source_ip:
            self.reply(403, {'error':'请求来源地址未配对'})
            return False
        supplied = self.headers.get('Authorization', '').encode('utf-8')
        if not hmac.compare_digest(supplied, self.server.authorization):
            self.reply(401, {'error':'配对令牌无效'})
            return False
        return True

    def do_GET(self):
        if not self.authenticated():
            return
        recorder = self.server.recorder
        if self.path == '/status':
            self.reply(200, recorder.status())
            return
        name = self.path.rsplit('/', 1)[-1]
        if name in ('head', 'wrist') and self.path == '/preview/'+name:
            with recorder.lock:
                preview = recorder.cameras.preview(name)
                age = recorder.age(name, recorder.clock())
            if preview and age is not None and age < 2:
                if self.server.preview_budget.allow(len(preview)):
                    self.reply(200, preview, 'image/jpeg')
                else:
                    self.reply(429, {'error':'预览已限流，优先保持控制通信'})
            else:
                self.reply(503, {'error':'等待新预览图像'})
            return
        self.reply(404, {'error':'未知接口'})

    def do_POST(self):
        if not self.authenticated():
            return
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if not 0 < size <= 4096:
                raise ValueError('请求长度无效')
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('需要 JSON 对象')
            recorder = self.server.recorder
            if self.path == '/start':
                result = recorder.start(body)
            elif self.path == '/finish':
                ident, outcome = body.get('id'), body.get('result')
                recorder.request_finish(ident, outcome)
                with recorder.changed:
                    done = recorder.changed.wait_for(lambda: recorder.active is None or
                        recorder.active.manifest['id'] != ident, timeout=3.)
                    if not done:
                        raise NotReady('等待末尾数据写入，请稍后刷新状态')
                    # A disk or telemetry failure can also wake this waiter.
                    recorder.request_finish(ident, outcome)
                    result = recorder.status()
            else:
                self.reply(404, {'error':'未知接口'})
                return
        except (ValueError, TypeError, UnicodeError) as exc:
            self.reply(400, {'error':str(exc)})
        except NotReady as exc:
            self.reply(409, {'error':str(exc)})
        except OSError as exc:
            self.reply(503, {'error':'采集存储或输入输出失败：'+str(exc)})
        else:
            self.reply(200, result)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.preview_budget = PreviewBudget()
        super().__init__(*args, **kwargs)


def event_loop(recorder, ipc, stopping):
    # Alternate camera and telemetry batches so that one busy device cannot starve the other.
    while not stopping.is_set():
        try:
            had_work = False
            for _ in range(128):
                try:
                    data, _, flags, _ = ipc.recvmsg(65536)
                except BlockingIOError:
                    break
                had_work = True
                if flags & socket.MSG_TRUNC:
                    recorder.fail('控制遥测包被截断')
                    continue
                recorder.event(json.loads(data))
            for _ in range(24):
                msg = recorder.cameras.poll(0)
                if msg is None:
                    break
                had_work = True
                recorder.camera(msg)
            recorder.tick()
            if not had_work:
                select.select([ipc], [], [], .003)
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            recorder.fail('采集输入或存储失败：'+type(exc).__name__+' '+str(exc))
            stopping.wait(.02)


@contextlib.contextmanager
def telemetry_socket(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (path.parent/'recorder.lock').open('a') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_socket():
            path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024*1024)
            sock.bind(str(path))
            path.chmod(0o600)
            sock.setblocking(False)
            try:
                yield sock
            finally:
                path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', default='192.168.11.1')
    parser.add_argument('--port', type=int, default=5007)
    parser.add_argument('--source-ip', default='192.168.11.2')
    parser.add_argument('--token-file', type=Path, default=Path.home()/'m20_posture_test/posture.token')
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid()))) / 'm20-record'
    parser.add_argument('--socket', type=Path, default=runtime/'events.sock')
    parser.add_argument('--root', type=Path, default=Path.home()/'m20_datasets/raw')
    parser.add_argument('--project', type=Path, default=Path.home()/'RML63')
    parser.add_argument('--fk-file', type=Path, default=Path.home()/'.config/m20-record/fk.json')
    parser.add_argument('--wrist-serial', default=os.environ.get('M20_WRIST_SERIAL', '00000000F1380095'))
    parser.add_argument('--head-url', default='rtsp://10.21.31.103:8554/video1')
    args = parser.parse_args()
    token = args.token_file.read_text().strip()
    if len(token) != 64 or any(c not in '0123456789abcdef' for c in token):
        parser.error('需要已有控制服务配对令牌')
    from m20_record_camera import CameraHub
    cameras = CameraHub(args.head_url, args.wrist_serial)
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *unused: stopping.set())
    with telemetry_socket(args.socket) as ipc, Server((args.bind, args.port), Handler) as httpd:
        recorder = Recorder(args.root, cameras, args.project, args.fk_file)
        httpd.recorder, httpd.source_ip = recorder, args.source_ip
        httpd.authorization = ('Bearer '+token).encode('ascii')
        cameras.start()
        server_thread = threading.Thread(target=httpd.serve_forever, name='record-http', daemon=True)
        server_thread.start()
        try:
            event_loop(recorder, ipc, stopping)
        finally:
            httpd.shutdown()
            with recorder.lock:
                recorder.end('incomplete', '采集服务关闭', recorder.clock())
            cameras.close()
            server_thread.join(timeout=2)


if __name__ == '__main__':
    main()
