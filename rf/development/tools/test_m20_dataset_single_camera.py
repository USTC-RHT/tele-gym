"""Explicit head-only export, loss detection and real LeRobot readback."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from test_m20_dataset import fixture
from m20_dataset import Episode, export, inspect, lerobot, verify


def head_fixture(folder):
    manifest = fixture(folder)
    manifest.update(debug=True, streams=["head"], reason="")
    (folder / "manifest.json").write_text(json.dumps(manifest))
    (folder / "quality.json").write_text(json.dumps(dict(
        passed=False, command_events_lost=0, reason="",
        event_and_frame_counts={"head": 21})))
    frames = list(map(json.loads, (folder / "frames.jsonl").read_text().splitlines()))
    (folder / "frames.jsonl").write_text("".join(
        json.dumps(r) + "\n" for r in frames if r["stream"] == "head"))
    events = sorted(map(json.loads, (folder / "events.jsonl").read_text().splitlines()),
                    key=lambda e: e["t_ns"])
    for i, e in enumerate(events):
        e.update(v=1, producer="synthetic-test-producer", seq=100 + i, dropped=0)
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return manifest


class SingleCameraExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = self.root / "raw"
        head_fixture(self.raw)

    def change_json(self, name, **changes):
        path = self.raw / name
        value = json.loads(path.read_text())
        value.update(changes)
        path.write_text(json.dumps(value))

    def test_explicit_head_export_round_trip_preserves_raw(self):
        hashes = {p.relative_to(self.raw): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in self.raw.rglob("*") if p.is_file()}
        self.assertFalse(any(r["trainable"] for r in Episode(self.raw).rows()))
        self.assertTrue(any(r["trainable"] for r in Episode(self.raw, cameras=("head",)).rows()))
        target = self.root / "head-dataset"
        result = export(self.raw, target, cameras=("head",), include_debug=True)
        self.assertTrue(result["validated"])
        self.assertEqual(result, verify(target))
        ds = lerobot()(repo_id="local/m20_rml63", root=target, video_backend="pyav")
        self.assertEqual(tuple(ds[0]["observation.images.head"].shape), (3, 32, 48))
        self.assertNotIn("observation.images.wrist", ds.features)
        # LeRobot returns scalar features as scalar tensors; metadata keeps width 1.
        self.assertEqual(ds[0]["rgb_age_ms"].numel(), 1)
        self.assertEqual(list(ds.features["rgb_age_ms"]["shape"]), [1])
        self.assertEqual(tuple(ds[0]["action"].shape), (13,))
        self.assertEqual(tuple(ds[0]["observation.state"].shape), (15,))
        sidecar = json.loads((target / "m20_segments.json").read_text())
        self.assertEqual(list(sidecar["rgb_shapes"]), ["head"])
        self.assertTrue(sidecar["contains_debug"])
        self.assertTrue(all(s["raw_debug"] for s in sidecar["segments"]))
        self.assertFalse(sidecar["sources"][0]["raw_quality_passed"])
        self.assertEqual(hashes, {p.relative_to(self.raw): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in self.raw.rglob("*") if p.is_file()})

    def test_default_and_unavailable_camera_rejected(self):
        for kwargs in ({}, {"cameras": ("head",)}, {"cameras": ("wrist",), "include_debug": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                export(self.raw, self.root / "denied", **kwargs)
            self.assertFalse((self.root / "denied").exists())

    def test_bad_terminal_results_and_reported_loss_rejected(self):
        for result in ("failure", "discard", "incomplete", "recording"):
            self.change_json("manifest.json", result=result)
            with self.subTest(result=result), self.assertRaises(ValueError):
                export(self.raw, self.root / "denied", cameras=("head",), include_debug=True)
        self.change_json("manifest.json", result="success")
        self.change_json("quality.json", command_events_lost=1)
        with self.assertRaises(ValueError):
            export(self.raw, self.root / "denied", cameras=("head",), include_debug=True)

    def test_hidden_debug_event_loss_rejected(self):
        path = self.raw / "events.jsonl"
        original = list(map(json.loads, path.read_text().splitlines()))
        for fault in ("gap", "producer", "dropped", "missing_transport"):
            events = json.loads(json.dumps(original))
            if fault == "gap":
                del events[10]
            elif fault == "producer":
                events[10]["producer"] = "replacement-process"
            elif fault == "dropped":
                for event in events[10:]:
                    event["dropped"] = 1
            else:
                events[10].pop("seq")
            path.write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                export(self.raw, self.root / "denied", cameras=("head",), include_debug=True)
            self.assertFalse((self.root / "denied").exists())

    def test_inspection_reports_eligibility_and_missing_copy(self):
        report = inspect(self.raw, cameras=("head",), include_debug=True)
        self.assertEqual(report["exportable_episodes"], 1)
        self.assertGreater(report["episodes"][0]["eligible_windows"], 0)
        self.assertEqual(report["episodes"][0]["frames"]["wrist"], 0)
        (self.raw / "head_3.jpg").unlink()
        report = inspect(self.raw, cameras=("head",), include_debug=True)
        self.assertEqual(report["exportable_episodes"], 0)
        self.assertEqual(report["episodes"][0]["missing_image_files"], 1)
        self.assertIn("copy the whole episode", report["episodes"][0]["reasons"][0])


if __name__ == "__main__":
    unittest.main()
