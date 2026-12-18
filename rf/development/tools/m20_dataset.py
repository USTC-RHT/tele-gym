"""Offline 20 Hz alignment, inspection, LeRobot export and local readback."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import tempfile

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

PERIOD = 50_000_000
CAMERAS = ("head", "wrist")
FEEDBACK_SOURCES = ["dog_motion", "dog_basic", "arm", "gripper"]
ACTION = ["hold", "dog", "arm", "dog_x_norm", "dog_y_norm", "dog_yaw_norm",
          "tcp_dx_m", "tcp_dy_m", "tcp_dz_m", "tcp_drx_rad", "tcp_dry_rad", "tcp_drz_rad", "gripper_event"]
JOINTS = ["j%d_rad" % i for i in range(1, 7)]
STATE = ["dog_vx_m_s", "dog_vy_m_s", "dog_yaw_rad_s", "dog_height_m", "dog_roll_rad",
         "dog_pitch_rad", "dog_motion_state", *JOINTS, "gripper_actpos_raw", "gripper_force_raw"]
POSTURES = {"stand", "lie-down", "wake"}


def camera_selection(cameras):
    cameras = tuple(cameras)
    if not cameras or len(set(cameras)) != len(cameras) or any(k not in CAMERAS for k in cameras):
        raise ValueError("cameras must be head, wrist, or head wrist, without duplicates")
    return cameras


def event_transport_report(events):
    """Validate recorded wire order, not timestamp order; seed snapshots are historical."""
    previous = None
    checked = missing = gaps = producer_changes = drop_changes = 0
    for event in events:
        if event.get("seed") is True:
            continue
        producer, seq, dropped = (event.get(k) for k in ("producer", "seq", "dropped"))
        if (not isinstance(producer, str) or not producer or type(seq) is not int or seq < 0
                or type(dropped) is not int or dropped < 0):
            missing += 1
            previous = None
            continue
        checked += 1
        if previous:
            if producer != previous[0]:
                producer_changes += 1
            else:
                gaps += int(seq != previous[1] + 1)
                drop_changes += int(dropped != previous[2])
        previous = producer, seq, dropped
    return dict(checked=checked, missing_envelopes=missing, sequence_breaks=gaps,
                producer_changes=producer_changes, dropped_counter_changes=drop_changes,
                verified=bool(checked and not (missing or gaps or producer_changes or drop_changes)))


def clock_boundary(a, b):
    if a.get("generation") != b.get("generation"):
        return True
    previous, current = a.get("meta", {}), b.get("meta", {})
    if previous.get("timestamp_domain") != current.get("timestamp_domain"):
        return True
    for key in ("device_timestamp_ms", "pts"):
        first, second = previous.get(key), current.get(key)
        if isinstance(first, (int, float)) and isinstance(second, (int, float)) and second < first:
            return True
    return False


def inside(folder, name):
    path = (folder / name).resolve()
    path.relative_to(folder.resolve())
    return path


def lines(path, allow_partial=False):
    if allow_partial and not path.exists():
        return
    with path.open("rb") as stream:
        for i, line in enumerate(stream, 1):
            try:
                yield json.loads(line)
            except (UnicodeError, ValueError) as e:
                if allow_partial and not line.endswith(b"\n"):
                    return
                raise ValueError(f"{path}:{i}: invalid JSON") from e


class Series:
    def __init__(self, rows=()):
        self.rows = sorted(rows, key=lambda r: r["t_ns"])
        self.times = [r["t_ns"] for r in self.rows]

    def before(self, t, age=None, floor=None):
        i = bisect_right(self.times, t) - 1
        if i < 0 or (age is not None and t - self.times[i] > age) or (floor is not None and self.times[i] < floor):
            return None
        return self.rows[i]

    def window(self, start, end):
        return self.rows[bisect_right(self.times, start):bisect_right(self.times, end)]


class FrozenFK:
    def __init__(self, model):
        self.chain = model["chain"]
        self.offset = np.asarray(model["offsets"], float)
        self.tcp = np.asarray(model["flange_tcp"], float)
        if sorted(s["index"] for s in self.chain if s["index"] is not None) != list(range(6)):
            raise ValueError("calibration must contain exactly J1 to J6")
        for ref in model["reference_fk"]:
            if not np.allclose(self.pose(ref["q"]), ref["tcp"], atol=1e-8, rtol=0):
                raise ValueError("offline FK disagrees with controller FK")

    def pose(self, q):
        joints = np.asarray(q, float) + self.offset
        out = np.eye(4)
        for step in self.chain:
            out = out @ np.asarray(step["origin"])
            if step["index"] is not None:
                axis = np.asarray(step["axis"], float)
                r = Rotation.from_rotvec(axis / np.linalg.norm(axis) * joints[step["index"]])
                out[:3, :3] = out[:3, :3] @ r.as_matrix()
        return out @ self.tcp


def relative_pose(begin, end):
    delta = end[:3, 3] - begin[:3, 3]
    rot = Rotation.from_matrix(end[:3, :3] @ begin[:3, :3].T).as_rotvec()
    return np.r_[delta, rot]


def valid_numbers(values, width):
    if not isinstance(values, (list, tuple)) or len(values) != width or not all(
            type(v) in (int, float) and math.isfinite(v) for v in values):
        raise ValueError("invalid recorded numeric vector")
    return np.asarray(values, float)


class Episode:
    def __init__(self, folder, cameras=CAMERAS):
        self.cameras = camera_selection(cameras)
        self.folder = Path(folder)
        self.manifest = json.loads((self.folder / "manifest.json").read_text())
        if self.manifest.get("schema_version") != 1:
            raise ValueError("unsupported raw dataset schema")
        self.quality = {}
        report = self.folder / "quality.json"
        if report.exists():
            self.quality = json.loads(report.read_text())
        partial = self.manifest["result"] in ("incomplete", "recording")
        raw_events = list(lines(self.folder / "events.jsonl", partial))
        self.transport = event_transport_report(raw_events)
        self.events = Series(raw_events)
        frame_rows = defaultdict(list)
        for r in lines(self.folder / "frames.jsonl", partial):
            frame_rows[r["stream"]].append(r)
        self.frames = {k: Series(frame_rows[k]) for k in (*CAMERAS, "depth")}
        self.start = self.manifest["start_ns"]
        self.end = self.manifest.get("end_ns") or max(
            [self.start] + [s.times[-1] for s in [self.events, *self.frames.values()] if s.times])

        grouped = defaultdict(list)
        cuts = {self.start}
        inhibit = []
        last_mode = None
        uncertain = set()
        interruptions = []
        dog_by_seq = {}
        pending_gripper = None
        self.confirmed_gripper_sends = set()
        nacks = []
        for e in self.events.rows:
            kind, data, t = e["kind"], e["data"], e["t_ns"]
            grouped[kind].append(e)
            if kind == "dog_feedback":
                grouped["dog_%s" % data["cmd"]].append(e)
            if kind == "dog_sent" and type(data.get("seq")) is int:
                dog_by_seq[data["seq"]] = t
            elif kind == "boundary":
                dog_by_seq.clear()
            elif kind == "dog_rejected":
                sent_at = dog_by_seq.get(data.get("seq"))
                if sent_at is not None:
                    cuts.add(sent_at)
                    nacks.append((sent_at, t))
            # The gripper protocol permits one outstanding action and has no sequence number.
            # A new dispatch or a reconnect ends the previous acknowledgement window.
            if kind in ("gripper_sent", "gripper_ack", "gripper_failed", "boundary"):
                if pending_gripper is not None:
                    if kind == "gripper_ack" and data.get("accepted") is True:
                        self.confirmed_gripper_sends.add(pending_gripper)
                    else:
                        cuts.update((pending_gripper, t))
                        nacks.append((pending_gripper, t))
                pending_gripper = t if kind == "gripper_sent" else None
            unresolved = set(uncertain)
            if kind.endswith("_failed") or kind == "dog_rejected":
                uncertain.add(kind.split("_", 1)[0])
            elif kind in ("arm_sent", "arm_stop_ack"):
                uncertain.discard("arm")
            elif kind == "dog_sent":
                uncertain.discard("dog")
            elif kind == "gripper_feedback" and data.get("mode") in (1, 2, 3, 6) and not data.get("error"):
                uncertain.discard("gripper")
            elif kind == "request_result" and data.get("phase") == "STABLE":
                uncertain.discard("posture")
            if unresolved != uncertain:
                interruptions.append(dict(t_ns=t, blocked=bool(uncertain)))
                cuts.add(t)
            if kind == "mode":
                mode = tuple(data.get(k) for k in ("mode", "epoch", "active", "pending"))
                if mode != last_mode:
                    cuts.add(t)
                last_mode = mode
                # Explicit re-arming also ends an inhibited interval after a failed posture.
                if data.get("active") and inhibit and inhibit[-1]["blocked"]:
                    inhibit.append(dict(t_ns=t, blocked=False))
            elif kind in ("boundary", "arm_stop", "arm_stop_ack", "posture_attempt", "posture_sent",
                          "calibration_changed", "dog_rejected") or kind.endswith("_failed"):
                cuts.add(t)
                if kind in ("posture_attempt", "posture_sent"):
                    inhibit.append(dict(t_ns=t, blocked=True))
            elif kind == "request_result" and data.get("action") in POSTURES:
                cuts.add(t)
                if data.get("phase") in ("STABLE", "REJECTED"):
                    inhibit.append(dict(t_ns=t, blocked=False))
        if pending_gripper is not None:
            cuts.add(pending_gripper)
            nacks.append((pending_gripper, self.end))
        for stream in self.frames.values():
            for a, b in zip(stream.rows, stream.rows[1:]):
                if clock_boundary(a, b):
                    cuts.add(b["t_ns"])
        self.cuts = sorted(cuts)
        self.inhibit = Series(inhibit)
        self.uncertain = Series(interruptions)
        rejected = []
        for start, end in sorted(nacks):
            if rejected and start <= rejected[-1]["end_ns"]:
                rejected[-1]["end_ns"] = max(end, rejected[-1]["end_ns"])
            else:
                rejected.append(dict(t_ns=start, end_ns=end))
        self.rejected = Series(rejected)
        self.series = defaultdict(Series, ((k, Series(v)) for k, v in grouped.items()))
        self.fk = None
        self.fk_metadata = None
        self.pose_cache = {}
        self.calibration = self.manifest.get("calibration", {}).get("files", {})

    def load_fk(self):
        spec = self.calibration.get("fk.json")
        if not spec:
            raise ValueError("missing frozen FK calibration in " + str(self.folder))
        def checked(key):
            record = self.calibration[key]
            raw = inside(self.folder, record["path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != record["sha256"]:
                raise ValueError(f"calibration hash mismatch: {key}")
            return raw
        model = json.loads(checked("fk.json"))
        for path, sha in model["source_hashes"].items():
            checked(path)
            if sha != self.calibration[path]["sha256"]:
                raise ValueError("frozen FK was made from different configuration: " + path)
        self.fk = FrozenFK(model)
        self.fk_metadata = {key: model.get(key) for key in (
            "product", "fk_kind", "tcp_reference", "base_frame", "flange_frame", "flange_tcp",
            "gripper", "wrist_camera", "provenance")}

    def target(self, event):
        return np.deg2rad(valid_numbers(event["data"]["joint_mdeg"], 6) / 1000.)

    def pose(self, e):
        key = tuple(e["data"]["joint_mdeg"])
        if key not in self.pose_cache:
            if self.fk is None:
                self.load_fk()
            self.pose_cache[key] = self.fk.pose(self.target(e))
        return self.pose_cache[key]

    def obs(self, t):
        state = np.zeros(len(STATE))
        mask = np.zeros(len(STATE))
        ages = []
        groups = (("dog_4", 300, "MotionStatus", ("LinearX", "LinearY", "OmegaZ", "Height", "Roll", "Pitch")),
                  ("dog_6", 2000, "BasicStatus", ("MotionState",)),
                  ("arm_feedback", 150, "", JOINTS),
                  ("gripper_feedback", 750, "", ("actpos", "current_force")))
        offset = 0
        for kind, max_ms, name, keys in groups:
            e = self.series[kind].before(t)
            age_ms = -1
            if e:
                # First filter by availability on the host, then measure the age
                # of the actual UDP sample using its monotonic receive time.
                rx = e["data"].get("rx_mono_ns", e["t_ns"])
                if type(rx) is int and 0 < rx <= e["t_ns"]:
                    age_ms = (t - rx) / 1e6
            ages.append(age_ms)
            if e and 0 <= age_ms <= max_ms:
                d = e["data"]
                if kind == "arm_feedback":
                    values = d.get("q") or []
                else:
                    if name:
                        d = d["items"].get(name, {})
                    values = [d.get(k) for k in keys]
                for i, v in enumerate(values[:len(keys)]):
                    if type(v) in (float, int) and math.isfinite(v):
                        state[offset+i] = v
                        mask[offset+i] = 1.
            offset += len(keys)
        return state, mask, ages

    def row(self, t, replay=False):
        """Observation available at t; label for (t, t + 50 ms]."""
        end = t + PERIOD
        cut_index = bisect_right(self.cuts, t) - 1
        floor = self.cuts[cut_index]
        future_cut = cut_index + 1 < len(self.cuts) and self.cuts[cut_index + 1] <= end
        modes = self.series["mode"]
        mode_event = modes.before(t, 300_000_000)
        m = mode_event["data"] if mode_event else {}
        mode = m.get("mode") if m.get("active") else "HOLD"
        images = {k: self.frames[k].before(t, 100_000_000) for k in self.cameras}
        state, state_mask, ages = self.obs(t)
        inhibit = self.inhibit.before(t)
        unresolved = self.uncertain.before(t)
        nack = self.rejected.before(end)
        blocked = ((unresolved and unresolved["blocked"]) or (inhibit and inhibit["blocked"])
                   or (nack and nack["end_ns"] >= t)
                   or m.get("pending") or m.get("dog_phase") in ("EXECUTING", "UNKNOWN"))
        eligible = bool(mode_event and not future_cut and not blocked and all(images.values())
                        and state_mask[0:3].all() and state_mask[7:13].all())
        act, amask = np.zeros(13), np.zeros(13)
        sends = self.series["gripper_sent"].window(t, end)
        if sends:
            eligible &= m.get("mode") == "ARM"
            mode = "ARM"
        # A dispatch can precede the supervisor's next mode snapshot. Keep it out
        # of HOLD labels during that transition.
        if mode != "ARM" and self.series["arm_sent"].window(t, end):
            eligible = False
        if mode != "DOG" and any(any(e["data"]["axes"]) for e in self.series["dog_sent"].window(t, end)):
            eligible = False
        act[{"DOG": 1, "ARM": 2}.get(mode, 0)] = 1.
        amask[:3] = float(bool(mode_event))
        gripper = sends[-1]["data"].get("action") if sends else None
        act[12] = {"gripper-close": -1, "gripper-open": 1, "gripper-initialize": 1}.get(gripper, 0)
        amask[12] = float(not sends or (len(sends) == 1 and act[12] != 0
                          and sends[0]["t_ns"] in self.confirmed_gripper_sends))
        eligible &= bool(amask[12])
        q_target = np.zeros(6)
        target_ok = False
        if mode == "DOG":
            dog = self.series["dog_sent"].before(end, 100_000_000, floor)
            if dog:
                act[3:6] = valid_numbers(dog["data"]["axes"], 3)
                amask[3:6] = 1
            else:
                eligible = False
        if mode == "ARM":
            seq = self.series["arm_sent"]
            prev, final = seq.before(t, floor=floor), seq.before(end, floor=floor)
            if final:
                q_target, target_ok = self.target(final), True
            if prev and final:
                if prev is final:
                    amask[6:12] = 1
                elif not future_cut and (not replay or "fk.json" in self.calibration):
                    act[6:12] = relative_pose(self.pose(prev), self.pose(final))
                    amask[6:12] = 1
            elif final is not None:
                eligible = False  # first dispatched target becomes the next interval's baseline
            else:
                # No motion command in this interval. Safe zero displacement for an open/close.
                amask[6:12] = 1
        # Uncertain transport results close their segment; no later label uses them as a baseline.
        return dict(t_ns=t, segment=cut_index, trainable=eligible,
                    mode=mode, action=act, action_valid=amask, state=state, state_valid=state_mask,
                    feedback_age_ms=ages, joint_target=q_target, joint_target_valid=target_ok,
                    images=images)

    def rows(self, replay=False):
        for t in range(self.start, self.end - PERIOD + 1, PERIOD):
            yield self.row(t, replay)

    def report(self):
        streams = {}
        for k, s in self.frames.items():
            gaps = []
            resets = jumps = lost = 0
            for a, b in zip(s.rows, s.rows[1:]):
                gaps.append((b["t_ns"] - a["t_ns"])/1e6)
                if a.get("generation") != b.get("generation"):
                    resets += 1
                else:
                    if isinstance(a.get("seq"), int) and isinstance(b.get("seq"), int):
                        lost += max(0, b["seq"]-a["seq"]-1)
                    ma, mb = a.get("meta", {}), b.get("meta", {})
                    for key in ("device_timestamp_ms", "pts", "timestamp_ms"):
                        if key in ma and key in mb and ma[key] is not None and mb[key] is not None:
                            jumps += int(mb[key] < ma[key])
                            break
            streams[k] = dict(frames=len(s.rows), max_host_gap_ms=max(gaps, default=None),
                              inferred_sequence_gaps=lost, generation_changes=resets,
                              source_clock_backsteps=jumps)
        skew, feedback = [], defaultdict(list)
        for t in range(self.start, self.end - PERIOD + 1, PERIOD):
            a, b = (self.frames[k].before(t, 100_000_000) for k in CAMERAS)
            if a and b:
                skew.append(abs(a["t_ns"]-b["t_ns"])/1e6)
            for key, age in zip(FEEDBACK_SOURCES, self.obs(t)[2]):
                if age >= 0:
                    feedback[key].append(age)
        timing = {}
        for kind in ("dog_sent", "arm_sent"):
            gaps = np.diff(self.series[kind].times)/1e6
            if len(gaps):
                # Preserve all gaps, including a legitimate operator pause.
                timing[kind] = dict(samples=len(gaps), p50=float(np.percentile(gaps,50)),
                                    p95=float(np.percentile(gaps,95)), p99=float(np.percentile(gaps,99)),
                                    max=float(gaps.max()), above_200ms=int((gaps>200).sum()))
        return dict(id=self.manifest["id"], result=self.manifest["result"], raw_quality=self.quality,
                    event_transport=self.transport, selected_cameras=list(self.cameras),
                    streams=streams, max_feedback_age_ms={k:max(v) for k,v in feedback.items()},
                    median_rgb_host_skew_ms=statistics.median(skew) if skew else None,
                    dispatch_intervals_ms=timing, boundaries=len(self.cuts),
                    events=Counter(e["kind"] for e in self.events.rows))


def features(shapes):
    names = {"action": ACTION, "action_valid": ACTION, "observation.state": STATE,
             "observation.state_valid": STATE, "sent_joint_target_rad": JOINTS,
             "rgb_age_ms": list(shapes), "feedback_age_ms": FEEDBACK_SOURCES,
             "sent_joint_target_valid": ["valid"], "raw_offset_s": ["time_from_task_start_s"]}
    result = {key: dict(dtype="float32", shape=(len(columns),), names=columns) for key, columns in names.items()}
    result["raw_episode_id"] = dict(dtype="string", shape=(1,), names=None)
    for stream, shape in shapes.items():
        result["observation.images."+stream] = dict(dtype="video", shape=shape, names=["height","width","channels"])
    return result


def lerobot():
    from importlib.metadata import version
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    if version("lerobot") != "0.7.0":
        raise ValueError("requires lerobot[dataset]==0.7.0")
    from lerobot.datasets import LeRobotDataset
    return LeRobotDataset


def verify(root):
    sidecar = json.loads((root / "m20_segments.json").read_text())
    ds = lerobot()(repo_id="local/m20_rml63", root=root, video_backend="pyav")
    n = 0
    if ds.num_episodes != len(sidecar["segments"]):
        raise ValueError("exported episode count mismatch")
    for index, s in enumerate(sidecar["segments"]):
        for i in sorted({n, n+s["frames"]-1}):
            row = ds[i]
            if (row["action"].shape[-1] != len(ACTION) or row["observation.state"].shape[-1] != len(STATE)
                    or row["task"] != s["task"] or row["raw_episode_id"] != s["raw_id"]
                    or int(row["episode_index"]) != index):
                raise ValueError(f"readback failed at row {i}")
            for k, shape in sidecar["rgb_shapes"].items():
                if tuple(row["observation.images."+k].shape) != (3, *shape[:2]):
                    raise ValueError(f"decoded image dimensions differ: {k}")
        n += s["frames"]
    if n != len(ds):
        raise ValueError("readback length mismatch")
    return dict(episodes=ds.num_episodes, frames=n, validated=True)


def read_images(ep, row):
    rgb = {}
    for name, frame in row["images"].items():
        with Image.open(inside(ep.folder, frame["path"])) as img:
            rgb[name] = np.asarray(img.convert("RGB"))
    return rgb


def training_frame(ep, row, rgb):
    fields = {"action":row["action"], "action_valid":row["action_valid"],
              "observation.state":row["state"], "observation.state_valid":row["state_valid"],
                          "rgb_age_ms":[(row["t_ns"] - row["images"][k]["t_ns"]) / 1e6 for k in ep.cameras],
                          "feedback_age_ms":row["feedback_age_ms"],
              "sent_joint_target_rad":row["joint_target"], "sent_joint_target_valid":[row["joint_target_valid"]],
              "raw_offset_s":[(row["t_ns"]-ep.start)/1e9]}
    return {**{"observation.images."+k:v for k,v in rgb.items()},
            **{k:np.asarray(v,dtype=np.float32) for k,v in fields.items()},
            "task":ep.manifest["task"], "raw_episode_id":ep.manifest["id"]}


def source_folders(raw):
    raw = Path(raw)
    if not raw.is_dir():
        raise ValueError(f"raw directory does not exist: {raw}")
    source = [raw] if (raw / "manifest.json").is_file() else sorted(
        x.parent for x in raw.glob("*/manifest.json"))
    if not source:
        raise ValueError(f"no raw episodes with manifest.json in {raw}")
    return source


def export_blockers(ep, include_debug=False):
    """Debug opt-in changes camera eligibility, never loss/incomplete provenance."""
    m, q = ep.manifest, ep.quality
    reasons = []
    if m.get("result") != "success":
        reasons.append("result is %s, requires success" % m.get("result"))
    if type(m.get("end_ns")) is not int or m["end_ns"] <= ep.start:
        reasons.append("missing or invalid terminal timestamp")
    if not isinstance(m.get("task"), str) or not m["task"].strip():
        reasons.append("missing task text")
    if m.get("debug") is True:
        if not include_debug:
            reasons.append("debug recording: explicitly use --include-debug")
        # Debug writers deliberately set passed=False and do not count every
        # transport discontinuity. Independently inspect the non-seed envelopes.
        if type(q.get("command_events_lost")) is not int or q["command_events_lost"] != 0:
            reasons.append("debug command loss report is missing or nonzero")
        if not ep.transport["verified"]:
            reasons.append("debug event producer/seq/dropped continuity is unverified")
    elif m.get("debug") is not False:
        reasons.append("missing debug/formal classification")
    elif q.get("passed") is not True:
        reasons.append("raw quality check did not pass")
    if q.get("command_events_lost", 0) != 0 or ep.series["telemetry_lost"].rows:
        reasons.append("critical telemetry events were lost")
    if any(ep.transport[k] for k in ("sequence_breaks", "producer_changes", "dropped_counter_changes")):
        reasons.append("recorded event transport has gaps or a producer change")
    missing = [k for k in ep.cameras if not ep.frames[k].rows]
    if missing:
        reasons.append("missing selected RGB streams: " + ", ".join(missing))
    return reasons


def inspect(raw, cameras=CAMERAS, include_debug=False):
    """Read-only preflight; does not encode images or import LeRobot."""
    cameras = camera_selection(cameras)
    reports = []
    for folder in source_folders(raw):
        item = dict(directory=str(folder), selected_cameras=list(cameras), exportable=False)
        try:
            ep = Episode(folder, cameras)
            item.update(id=ep.manifest["id"], task=ep.manifest.get("task"),
                        result=ep.manifest.get("result"), debug=ep.manifest.get("debug"),
                        duration_s=(ep.end-ep.start)/1e9, event_transport=ep.transport,
                        frames={k:len(v.rows) for k,v in ep.frames.items()})
            reasons = export_blockers(ep, include_debug)
            if not reasons:
                ep.load_fk()
                missing_files = sum(not inside(ep.folder, frame["path"]).is_file()
                                    for k in cameras for frame in ep.frames[k].rows)
                item["missing_image_files"] = missing_files
                if missing_files:
                    reasons.append(f"{missing_files} indexed RGB files missing; copy the whole episode directory")
                eligible = total = 0
                for row in ep.rows():
                    total += 1
                    eligible += int(row["trainable"])
                item.update(windows=total, eligible_windows=eligible, excluded_windows=total-eligible)
                if not eligible:
                    reasons.append("no aligned windows with valid feedback, selected RGB and dispatched actions")
            item["reasons"] = reasons
            item["exportable"] = not reasons
        except (OSError, ValueError, KeyError, TypeError) as exc:
            item["reasons"] = [str(exc)]
        reports.append(item)
    return dict(selected_cameras=list(cameras), include_debug=include_debug, episodes=reports,
                exportable_episodes=sum(item["exportable"] for item in reports))


def export(raw, output, cameras=CAMERAS, include_debug=False):
    raw, output = Path(raw), Path(output)
    cameras = camera_selection(cameras)
    if output.exists():
        raise ValueError("output path already exists")
    dataset_type = lerobot()
    source = source_folders(raw)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".m20-export-") as temp:
        staging = Path(temp)/"dataset"
        ds = None
        shapes = {}
        segments, skipped, skip_reasons, sources = [], [], {}, []
        for folder in source:
            ep = Episode(folder, cameras)
            m = ep.manifest
            reasons = export_blockers(ep, include_debug)
            if reasons:
                skipped.append(str(folder.name))
                skip_reasons[str(folder.name)] = reasons
                continue
            ep.load_fk()
            segment_count = len(segments)
            current = None
            for row in ep.rows():
                if not row["trainable"] or (current and current["cut"] != row["segment"]):
                    if current:
                        ds.save_episode(parallel_encoding=False)
                        current = None
                    if not row["trainable"]:
                        continue
                rgb = read_images(ep, row)
                geometry = {k:v.shape for k,v in rgb.items()}
                if ds is None:
                    shapes = geometry
                    ds = dataset_type.create(repo_id="local/m20_rml63", root=staging, fps=20,
                          robot_type="m20_rml63", features=features(shapes), video_backend="pyav",
                          encoder_threads=2)
                elif geometry != shapes:
                    raise ValueError(f"camera profile changed across frames/episodes: {folder}")
                if not current:
                    current = dict(raw_id=m["id"], task=m["task"], cut=row["segment"], start_ns=row["t_ns"],
                                   frames=0, calibration_sha256=ep.calibration["fk.json"]["sha256"],
                                   raw_debug=m["debug"], selected_cameras=list(cameras))
                    segments.append(current)
                ds.add_frame(training_frame(ep,row,rgb))
                current["frames"] += 1
            if current:
                ds.save_episode(parallel_encoding=False)
            if len(segments) == segment_count:
                skipped.append(str(folder.name))
                skip_reasons[str(folder.name)] = ["no aligned windows with valid feedback, selected RGB and dispatched actions"]
            else:
                sources.append(dict(raw_id=m["id"], debug=m["debug"], raw_result=m["result"],
                                    raw_quality_passed=ep.quality.get("passed"), event_transport=ep.transport,
                                    recorded_streams=m.get("streams"), boot_id=m.get("boot_id"),
                                    kinematics=ep.fk_metadata,
                                    calibration_sha256=ep.calibration["fk.json"]["sha256"],
                                    manifest_sha256=hashlib.sha256((folder/"manifest.json").read_bytes()).hexdigest(),
                                    quality_sha256=hashlib.sha256((folder/"quality.json").read_bytes()).hexdigest()))
        if ds is None:
            raise ValueError("no complete, labeled, trainable intervals; " + json.dumps(skip_reasons, ensure_ascii=False))
        ds.finalize()
        (staging/"m20_segments.json").write_text(json.dumps(dict(
            rgb_shapes=shapes, selected_cameras=list(cameras), include_debug=include_debug,
            contains_debug=any(s["debug"] for s in sources), sources=sources,
            fps=20, action_names=ACTION, state_names=STATE,
            segments=segments, skipped=skipped, skip_reasons=skip_reasons), indent=2, ensure_ascii=False))
        result = verify(staging)
        if output.exists():
            raise ValueError("destination already exists")
        staging.rename(output)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("quality").add_argument("episode", type=Path)
    play = sub.add_parser("replay")
    play.add_argument("episode", type=Path)
    play.add_argument("html", type=Path)
    conv = sub.add_parser("export")
    conv.add_argument("raw", type=Path)
    conv.add_argument("output", type=Path)
    check = sub.add_parser("inspect", help="read-only export eligibility and raw data inspection")
    check.add_argument("raw", type=Path)
    for command in (conv, check):
        command.add_argument("--cameras", nargs="+", choices=CAMERAS, default=list(CAMERAS),
                             help="RGB streams to export, e.g. --cameras head; default: head wrist")
        command.add_argument("--include-debug", action="store_true",
                             help="explicitly include successful debug recordings with verified telemetry continuity")
    sub.add_parser("verify").add_argument("dataset", type=Path)
    args = parser.parse_args()
    if args.command == "quality":
        result = Episode(args.episode).report()
    elif args.command == "replay":
        from m20_dataset_replay import replay
        result = replay(Episode(args.episode), args.html)
    elif args.command == "export":
        result = export(args.raw, args.output, args.cameras, args.include_debug)
    elif args.command == "inspect":
        result = inspect(args.raw, args.cameras, args.include_debug)
    else:
        result = verify(args.dataset)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
