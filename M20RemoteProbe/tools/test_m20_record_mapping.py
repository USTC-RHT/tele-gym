"""Mapping provenance tests; no cameras, robot SDK, network, or motion."""
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from m20_record_service import GIB, NS, Recorder, installed_hashes, mapping_snapshot, read_json
from teleop_mapping import TeleopMapping


class FakeCameras:
    def record(self, episode):
        self.active = episode


class RecordingMappingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.now = 100 * NS
        self.seq = 0
        self.rec = Recorder(self.base / 'episodes', FakeCameras(), self.base / 'model',
                            self.base / 'fk.json', clock=lambda: self.now,
                            disk_free=lambda _: 20 * GIB, model_profile='')
        self.addCleanup(lambda: self.rec.fail('test complete'))
        self.mapping = TeleopMapping('dog-rear-arm-unreviewed', (1, -1, -1), (1,) * 6)

    def mode(self, **data):
        self.seq += 1
        event = dict(v=1, producer='test', seq=self.seq, dropped=0, t_ns=self.now,
                     kind='mode', data=dict(mode='DOG', epoch=1, **data))
        self.rec.event(event)
        return event

    def start(self):
        self.rec.camera(dict(type='calibration', source='head', generation='A', calibration={}))
        self.rec.camera(dict(type='frame', stream='head', generation='A',
                             t_ns=self.now, seq=1, episode=None, bytes=None, meta={}))
        ident = str(uuid.uuid4())
        self.rec.start(dict(id=ident, task='mapping provenance', debug=True, camera='head'))
        return self.base / 'episodes' / ident

    def test_fresh_mapping_frozen_in_manifest_and_seed(self):
        supplied = self.mapping.snapshot()
        supplied['token'] = 'must not be recorded'
        event = self.mode(teleop_mapping=supplied)
        # Mutable source objects must not rewrite the cached provenance.
        supplied['dog_signs'][1] = 1
        path = self.start()
        self.assertEqual(read_json(path / 'manifest.json')['teleop_mapping'], self.mapping.snapshot())
        self.assertEqual(self.rec.active.manifest['teleop_mapping_event_ns'], self.now)
        self.rec.active.events.flush()
        seeds = [json.loads(line) for line in (path / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(seeds[0]['data']['teleop_mapping'], self.mapping.snapshot())
        self.assertTrue(seeds[0]['seed'])
        self.assertNotIn('must not be recorded', (path / 'events.jsonl').read_text())
        # Metadata sanitation must not mutate the incoming event itself.
        self.assertIn('token', event['data']['teleop_mapping'])

    def test_missing_and_stale_metadata_are_unknown(self):
        self.mode()
        path = self.start()
        self.assertIsNone(read_json(path / 'manifest.json')['teleop_mapping'])
        self.rec.fail('end first test episode')
        self.mode(teleop_mapping=self.mapping.snapshot())
        self.now += 2 * NS
        path = self.start()
        manifest = read_json(path / 'manifest.json')
        self.assertIsNone(manifest['teleop_mapping'])
        self.assertIsNone(manifest['teleop_mapping_event_ns'])

    def test_invalid_hash_or_axis_metadata_cannot_claim_a_mapping(self):
        good = self.mapping.snapshot()
        for defect in ({'hash': 'wrong'}, {'schema': True}, {'dog_signs': [True, -1, -1]},
                       {'arm_axis_order': ['roll', 'pitch', 'yaw', 'x', 'y', 'z']}):
            with self.subTest(defect=defect):
                self.assertIsNone(mapping_snapshot(dict(good, **defect)))
        self.mode(teleop_mapping=dict(good, hash='wrong', password='never copy'))
        path = self.start()
        self.rec.active.events.flush()
        self.assertIsNone(read_json(path / 'manifest.json')['teleop_mapping'])
        self.assertNotIn('never copy', (path / 'events.jsonl').read_text())

    def test_later_modes_do_not_overwrite_episode_start_mapping(self):
        self.mode(teleop_mapping=self.mapping.snapshot())
        path = self.start()
        changed = TeleopMapping('new-config', (1, 1, -1), (1,) * 6)
        self.now += NS // 10
        self.mode(teleop_mapping=changed.snapshot())
        self.assertEqual(self.rec.active.manifest['teleop_mapping'], self.mapping.snapshot())
        self.rec.active.events.flush()
        events = [json.loads(line) for line in (path / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(events[-1]['data']['teleop_mapping'], changed.snapshot())

    def test_installed_source_hash_includes_mapping_implementation(self):
        hashes = installed_hashes(Path(__file__).resolve().parent)
        self.assertEqual(len(hashes['teleop_mapping.py']), 64)


if __name__ == '__main__':
    unittest.main()
