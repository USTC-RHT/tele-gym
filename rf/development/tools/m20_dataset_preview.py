#!/usr/bin/env python3
"""Generate one small MP4 on demand from a finished raw recording; never a service."""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile


def manifest(folder):
    value = json.loads((folder / "manifest.json").read_text())
    if value.get("schema_version") != 1:
        raise ValueError("unsupported raw schema: " + str(folder))
    return value


def latest(root):
    rows = []
    for path in root.glob("*/manifest.json"):
        try:
            m = manifest(path.parent)
        except (OSError, ValueError):
            continue
        if m.get("result") in ("success", "failure", "discard", "discarded", "incomplete"):
            stamp = str(m.get("start_utc", ""))
            if stamp:
                rows.append((stamp, path.parent))
    if not rows:
        raise ValueError("no finished recordings in " + str(root))
    return max(rows)[1]


def source_frames(folder, info, camera):
    records = []
    with (folder / "frames.jsonl").open("rb") as stream:
        for number, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
            except (UnicodeError, ValueError):
                if info.get("result") == "incomplete" and not line.endswith(b"\n"):
                    break
                raise ValueError("invalid frames.jsonl line %d" % number)
            if row.get("stream") != camera:
                continue
            stamp = row.get("t_ns")
            if type(stamp) is not int:
                raise ValueError("invalid frame timestamp")
            path = (folder / row["path"]).resolve()
            path.relative_to(folder)
            if not path.is_file():
                raise ValueError("indexed image is missing: " + str(path))
            if any(c in str(path) for c in "\r\n"):
                raise ValueError("newline in image path is unsupported")
            records.append((stamp, path))
    # Equal host timestamps have no distinct display interval. Keep the last frame.
    by_time = dict(records)
    ordered = sorted(by_time.items())
    end = info.get("end_ns")
    if type(end) is int:
        ordered = [item for item in ordered if item[0] <= end]
    if not ordered:
        raise ValueError("no recorded RGB frames for " + camera)
    return ordered


def concat_quote(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def generate(folder, output_dir, camera="head", width=640, fps=10, crf=28, threads=1):
    folder, output_dir = folder.resolve(), output_dir.resolve()
    if output_dir == folder or folder in output_dir.parents:
        raise ValueError("output directory must be outside the original episode")
    info = manifest(folder)
    if info.get("result") == "recording":
        raise ValueError("finish the recording before generating a preview")
    frames = source_frames(folder, info, camera)
    first, last = frames[0][0], frames[-1][0]
    end = info.get("end_ns")
    if type(end) is not int or end <= last:
        end = last + round(1e9 / fps)
    duration = (end - first) / 1e9
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("invalid recording duration")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise ValueError("install ffmpeg (including ffprobe) before running this script")
    output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stem = "%s-%s-preview-%s" % (folder.name, camera, now)
    output, sidecar = output_dir / (stem + ".mp4"), output_dir / (stem + ".json")
    with tempfile.TemporaryDirectory(prefix=".preview-", dir=str(output_dir)) as temp:
        temp = Path(temp)
        index = temp / "frames.ffconcat"
        with index.open("w") as stream:
            stream.write("ffconcat version 1.0\n")
            for i, (stamp, image) in enumerate(frames):
                following = frames[i + 1][0] if i + 1 < len(frames) else end
                stream.write("file %s\nduration %.9f\n" %
                             (concat_quote(image), (following - stamp) / 1e9))
            # The concat demuxer needs a final repeated file to honor last duration.
            stream.write("file %s\n" % concat_quote(frames[-1][1]))
        encoded = temp / "preview.mp4"
        # fps keeps wall-clock gaps (holding the previous image); -t trims the
        # repeated terminal image. JPEG input timing may be quantized by FFmpeg.
        scale = "fps=%s,scale=w='min(%d,iw)':h=-2:flags=bilinear,setsar=1" % (fps, width)
        command = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "warning", "-n",
                   "-threads", str(threads), "-f", "concat", "-safe", "0", "-i", str(index),
                   "-vf", scale, "-filter_threads", "1", "-an", "-c:v", "libx264",
                   "-threads", str(threads), "-preset", "veryfast", "-crf", str(crf),
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-t", "%.9f" % duration,
                   str(encoded)]
        print("Encoding on demand: " + shlex.join(command), flush=True)
        subprocess.run(command, check=True)
        probe = json.loads(subprocess.check_output([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=codec_name,width,height,nb_frames,avg_frame_rate:format=duration,size",
            "-of", "json", str(encoded)], text=True))
        streams = probe.get("streams", [])
        actual_duration = float(probe.get("format", {}).get("duration", 0))
        if (not streams or streams[0].get("codec_name") != "h264" or actual_duration <= 0
                or abs(actual_duration - duration) > max(.2, 2 / fps)):
            raise ValueError("encoded video failed duration/codec validation: " + json.dumps(probe))
        result = dict(preview_only=True, training_data=False, episode_id=info.get("id", folder.name),
                      task=info.get("task"), result=info.get("result"), source_episode=str(folder),
                      camera=camera, source_frames=len(frames), source_first_mono_ns=first,
                      source_last_mono_ns=last, source_end_mono_ns=end,
                      source_duration_s=duration, video_duration_s=actual_duration,
                      video_time_zero="first recorded camera frame, not task start",
                      timeline="host monotonic frame intervals; missing intervals hold previous image",
                      timestamp_precision="software timing; CFR preview quantized at output fps",
                      target_fps=fps, crf=crf, threads=threads, source_images_unchanged=True,
                      video=str(output), metadata=str(sidecar), bytes=encoded.stat().st_size,
                      encoded_stream=streams[0])
        metadata = temp / "preview.json"
        metadata.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        # Atomic no-overwrite publishing on the output filesystem.
        os.link(metadata, sidecar)
        try:
            os.link(encoded, output)
        except BaseException:
            sidecar.unlink()
            raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--latest", action="store_true", help="newest finished recording by start_utc")
    mode.add_argument("--episode", type=Path, help="specific raw episode directory")
    parser.add_argument("--root", type=Path, default=Path("/home/lw/M20_TELEOP_SYSTEM/data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("/home/lw/M20_TELEOP_SYSTEM/data/previews"))
    parser.add_argument("--camera", choices=("head", "wrist"), default="head")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--crf", type=int, default=28)
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()
    if args.width < 2 or args.width % 2 or not 1 <= args.fps <= 60 or not 0 <= args.crf <= 51 or args.threads < 1:
        parser.error("width must be positive/even; fps 1..60; crf 0..51; threads >= 1")
    try:
        episode = latest(args.root) if args.latest else args.episode
        result = generate(episode, args.output_dir, args.camera, args.width, args.fps, args.crf, args.threads)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, "Preview failed: %s\n" % exc)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
