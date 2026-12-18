"""Causal synchronization, transport boundaries and genuine LeRobot v3 round trip."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

try:
    import numpy as np
    from PIL import Image
    from m20_dataset import Episode, PERIOD, export, verify
except ImportError as exc:
    raise unittest.SkipTest(f"offline dataset tests need the export venv: {exc}")


def fixture(root):
    root.mkdir()
    (root/"calibration").mkdir()
    eye = np.eye(4).tolist()
    tcp = np.eye(4)
    tcp[0,3] = .1
    model = dict(chain=[dict(origin=eye, axis=[0.,0.,1.],index=i) for i in range(6)],
                 offsets=[0.]*6,flange_tcp=tcp.tolist(),reference_fk=[dict(q=[0]*6,tcp=tcp.tolist())],source_hashes={})
    cal=json.dumps(model).encode()
    (root/"calibration/fk.json").write_bytes(cal)
    manifest=dict(schema_version=1,id="sample",task="将瓶子放入盒子",debug=False,result="success",
                  start_ns=10**9,end_ns=2*10**9,calibration=dict(files={"fk.json":dict(
                      path="calibration/fk.json",sha256=hashlib.sha256(cal).hexdigest())}))
    (root/"manifest.json").write_text(json.dumps(manifest))
    (root/"quality.json").write_text('{"passed":true}')
    frames,events=[],[]
    for t in range(0,21):
        n=10**9+t*PERIOD
        for stream in ("head","wrist","depth"):
            file=f"{stream}_{t}.{'png' if stream=='depth' else 'jpg'}"
            shape=(32,48) if stream=="depth" else (32,48,3)
            img=np.full(shape,t,dtype=np.uint16 if stream=="depth" else np.uint8)
            Image.fromarray(img).save(root/file)
            frames.append(dict(t_ns=n,stream=stream,seq=t,path=file,generation=1))
        def event(kind, delay=0, **data):
            events.append(dict(t_ns=n+delay,kind=kind,data=data))
        arm=t>=10
        event("mode",mode="ARM" if arm else "DOG",active=True,epoch=int(arm),pending=None)
        event("arm_feedback", q=[t/100]*6)
        event("dog_feedback",cmd=4,items=dict(MotionStatus=dict(LinearX=t/100,LinearY=0.,OmegaZ=0.,Height=.45,Roll=0.,Pitch=0.)))
        if arm:
            event("arm_sent",1_000_000,joint_mdeg=[0,0,0,0,0,t*1000])
        else:
            event("dog_sent",1_000_000,axes=[t/100,0,0])
    events.extend([dict(kind="gripper_sent",t_ns=10**9+15*PERIOD+200_000,data=dict(action="gripper-close")),
                   dict(kind="gripper_ack",t_ns=10**9+15*PERIOD+900_000,data=dict(accepted=True)),
                   dict(kind="arm_failed",t_ns=10**9+16*PERIOD+200_000,data=dict(joint_mdeg=[90000]*6))])
    for name,rows in (("events",events),("frames",frames)):
        (root/(name+".jsonl")).write_text("".join(json.dumps(r)+"\n" for r in rows))
    return manifest


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.raw=self.root/"raw"
        fixture(self.raw)

    def test_causality_and_boundaries(self):
        ep=Episode(self.raw); rows=list(ep.rows())
        self.assertAlmostEqual(rows[3]["state"][0],.03)
        self.assertEqual(rows[3]["images"]["head"]["seq"],3)
        self.assertFalse(rows[9]["trainable"])
        self.assertFalse(rows[10]["trainable"])
        self.assertAlmostEqual(rows[12]["action"][11], np.pi/180)
        self.assertEqual(rows[15]["action"][12],-1)
        self.assertFalse(rows[16]["trainable"])
        self.assertLess(np.linalg.norm(rows[17]["action"][6:]),.05)
        self.assertEqual(ep.report()["streams"]["wrist"]["frames"],21)

    def test_hash_mismatch(self):
        (self.raw/"calibration/fk.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError,"hash mismatch"):
            Episode(self.raw).load_fk()

    def test_replay(self):
        from m20_dataset_replay import replay
        page=self.root/"play.html"
        replay(Episode(self.raw),page)
        self.assertIn("raw/head_3.jpg",page.read_text())

    def test_transport_rejection_and_source_time(self):
        path = self.raw / "events.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        dog = next(e for e in events if e["kind"] == "dog_sent" and e["t_ns"] > 10**9 + 3*PERIOD)
        dog["data"]["seq"] = 42
        events.append(dict(kind="dog_rejected", t_ns=dog["t_ns"] + 2*PERIOD, data=dict(seq=42)))
        for e in events:
            if e["kind"] == "arm_feedback" and e["t_ns"] == 10**9 + 7*PERIOD:
                e["data"]["rx_mono_ns"] = e["t_ns"] - 160_000_000
        path.write_text("".join(json.dumps(e)+"\n" for e in events))
        rows = list(Episode(self.raw).rows())
        self.assertTrue(rows[2]["trainable"])
        self.assertFalse(any(r["trainable"] for r in rows[3:6]))
        self.assertFalse(rows[7]["state_valid"][7])
        self.assertEqual(rows[7]["feedback_age_ms"][2], 160.)

    def test_gripper_acknowledgements_are_bound_to_one_dispatch(self):
        path = self.raw / "events.jsonl"
        original = [e for e in map(json.loads, path.read_text().splitlines())
                    if not e["kind"].startswith("gripper_")]
        def event(index, kind, **data):
            return dict(t_ns=10**9+index*PERIOD+100_000, kind=kind, data=data)
        for verdict in (False, None, "missing", "disconnected"):
            with self.subTest(verdict=verdict):
                events = original + [event(11, "gripper_sent", action="gripper-open")]
                if verdict == "disconnected":
                    events.extend((event(12, "boundary"), event(13, "gripper_ack", accepted=True)))
                elif verdict != "missing":
                    events.append(event(13, "gripper_ack", accepted=verdict))
                events.extend((event(15, "gripper_sent", action="gripper-close"),
                               event(16, "gripper_ack", accepted=True)))
                path.write_text("".join(json.dumps(e)+"\n" for e in events))
                episode = Episode(self.raw)
                rows = list(episode.rows())
                self.assertEqual(len(episode.series["gripper_sent"].rows), 2)
                self.assertFalse(rows[11]["trainable"])
                self.assertFalse(rows[11]["action_valid"][12])
                self.assertEqual(rows[15]["action_valid"][12], 1)
                if verdict != "missing":
                    self.assertTrue(rows[15]["trainable"])
                if verdict in (False, None):
                    self.assertFalse(rows[12]["trainable"])
                    self.assertTrue(rows[14]["trainable"])
        path.write_text("".join(json.dumps(e)+"\n" for e in
                                original + [event(15, "gripper_sent", action="gripper-close")]))
        self.assertFalse(Episode(self.raw).row(10**9+15*PERIOD)["trainable"])

    @unittest.skipUnless(importlib.util.find_spec("lerobot"),"offline LeRobot env needed")
    def test_real_writer_stationary_round_trip(self):
        from m20_record_service import Episode as Writer, MODEL_FILES

        # Exercise the acquisition service's real event, frame-index and terminal
        # manifest writers on a stationary recording with no dispatched commands.
        ref = Episode(self.raw)
        raw = self.root / "stationary"
        raw.mkdir()
        manifest = dict(ref.manifest, result="recording", end_ns=None, id="stationary")
        (raw / "calibration").mkdir()
        frozen = json.loads((self.raw / "calibration/fk.json").read_text())
        for name in MODEL_FILES:
            relative = "calibration/" + name
            target = raw / relative
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_text("fixture " + name)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            frozen["source_hashes"][name] = digest
            manifest["calibration"]["files"][name] = dict(path=relative, sha256=digest)
        fk = raw / "calibration/fk.json"
        fk.write_text(json.dumps(frozen))
        manifest["calibration"]["files"]["fk.json"]["sha256"] = hashlib.sha256(fk.read_bytes()).hexdigest()
        writer = Writer(raw, manifest)
        writer.open()
        for e in ref.events.rows:
            if e["kind"] == "mode":
                writer.event(dict(e, data=dict(mode=None, epoch=0, active=False, pending=None,
                                               arm_phase="DISARMED", dog_phase="IDLE")))
            elif e["kind"].endswith("_feedback"):
                writer.event(e)
        for stream, source in ref.frames.items():
            for frame in source.rows:
                writer.frame(dict(frame, bytes=(self.raw/frame["path"]).read_bytes(), meta=dict(height=32,width=48)))
        writer.finish("success", "stationary round trip", ref.end)
        rows = list(Episode(raw).rows())
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(r["trainable"] and r["mode"]=="HOLD" for r in rows))
        self.assertTrue(all(not r["joint_target_valid"] and np.count_nonzero(r["action"])==1 for r in rows))
        self.assertEqual(export(raw,self.root/"static-dataset"), dict(episodes=1,frames=20,validated=True))

    @unittest.skipUnless(importlib.util.find_spec("lerobot"),"offline LeRobot env needed")
    def test_round_trip_and_failed_episode_exclusion(self):
        ignored=self.root/"ignored"
        m=fixture(ignored);m["result"]="failure"
        (ignored/"manifest.json").write_text(json.dumps(m))
        target=self.root/"export"
        result=export(self.root,target)
        self.assertTrue(result["validated"])
        self.assertGreaterEqual(result["episodes"],3)
        self.assertEqual(verify(target),result)
        mapping=json.loads((target/"m20_segments.json").read_text())
        self.assertEqual(mapping["skipped"],["ignored"])
        from m20_dataset import lerobot
        ds=lerobot()(repo_id="local/m20_rml63",root=target,video_backend="pyav")
        source=Episode(self.raw)
        grasp_count=0
        for i in range(len(ds)):
            stored=ds[i]
            segment=mapping["segments"][int(stored["episode_index"])]
            t=segment["start_ns"]+int(stored["frame_index"])*PERIOD
            original=source.row(t)
            self.assertTrue(original["trainable"])
            np.testing.assert_allclose(stored["action"].numpy(),original["action"],atol=1e-6)
            np.testing.assert_equal(stored["action_valid"].numpy(),original["action_valid"])
            np.testing.assert_allclose(stored["rgb_age_ms"].numpy(),
                [(t-original["images"][k]["t_ns"])/1e6 for k in ("head","wrist")])
            np.testing.assert_allclose(stored["feedback_age_ms"].numpy(),original["feedback_age_ms"])
            np.testing.assert_allclose(stored["sent_joint_target_rad"].numpy(),original["joint_target"],atol=1e-6)
            grasp_count+=int(stored["action"][-1] == -1)
        self.assertEqual(grasp_count,1)


if __name__=="__main__":
    unittest.main()
