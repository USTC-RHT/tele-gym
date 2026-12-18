from dataclasses import FrozenInstanceError
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from teleop_mapping import LEGACY_MAPPING, TeleopMapping, load_mapping


EXAMPLE = Path(__file__).resolve().parents[1] / 'config/teleop-mapping/factory-rear-example.json'


class TeleopMappingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'mapping.json'

    def test_legacy_and_immutable_signs(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIs(load_mapping(), LEGACY_MAPPING)
        dog = (0.5, -0.25, 0.0)
        arm = (-0.5, 0.25, 0.0, 0.2, -0.1, 1.0)
        self.assertEqual(LEGACY_MAPPING.dog_vector(dog), dog)
        self.assertEqual(LEGACY_MAPPING.arm_vector(arm), arm)
        signs = [1, 1, 1]
        mapping = TeleopMapping("test", signs, (1,) * 6)
        signs[0] = -1
        self.assertEqual(mapping.dog_signs, (1, 1, 1))
        with self.assertRaises(FrozenInstanceError):
            mapping.name = 'edited'

    def test_factory_example_only_changes_dog_side_and_yaw(self):
        with patch.dict(os.environ, {'M20_TELEOP_MAPPING': str(EXAMPLE)}):
            mapping = load_mapping()
        self.assertIn('arm-unreviewed', mapping.name)
        self.assertEqual(mapping.dog_vector((.625, -.25, .375)), (.625, .25, -.375))
        self.assertEqual(mapping.arm_signs, (1,) * 6)

    def test_arm_signs_apply_to_each_body_axis_and_preserve_zeros_in_l1(self):
        arm = (.5, -.25, .375, -.125, .75, -.0625)
        for i in range(6):
            signs = tuple(-1 if j == i else 1 for j in range(6))
            mapping = TeleopMapping('one-axis', (1, 1, 1), signs)
            out = list(arm)
            out[i] = -out[i]
            self.assertEqual(mapping.arm_vector(arm), tuple(out))
            self.assertEqual(mapping.arm_vector((0, 0, 0) + arm[3:]), (0, 0, 0) + tuple(out[3:]))

    def test_rejects_invalid_config_and_targets(self):
        good = json.loads(EXAMPLE.read_text())
        for defect in ({'schema': True}, {'schema': 1.0}, {'schema': 2}, {'name': ''},
                       {'name': 'with/slash'}, {'name': 'x' * 81}, {'unknown': 0},
                       {'dog_signs': [1, 1]}, {'dog_signs': [True, 1, 1]},
                       {'arm_signs': [1, 1, 1, 1, 1, 1.0]}, {'arm_signs': [float('nan')] * 6},
                       {'dog_signs': [1, 2, 1]}):
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                self.path.write_text(json.dumps(dict(good, **defect)))
                load_mapping(self.path)
        for text in ('[]', '{}', '{"schema":1,' + json.dumps(good)[1:]):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.path.write_text(text)
                load_mapping(self.path)
        with patch.dict(os.environ, {'M20_TELEOP_MAPPING': str(self.path.with_name('missing'))}):
            with self.assertRaises(FileNotFoundError):
                load_mapping()
            self.assertEqual(load_mapping(EXAMPLE).name, good['name'])
        with patch.dict(os.environ, {'M20_TELEOP_MAPPING': ''}), self.assertRaises(ValueError):
            load_mapping()
        for target in ((1, 1), (True, 0, 0), ('0', 0, 0), (0, float('nan'), 0), (0, 0, float('inf'))):
            with self.subTest(target=target), self.assertRaises(ValueError):
                LEGACY_MAPPING.dog_vector(target)

    def test_snapshot_roundtrip_and_canonical_hash(self):
        mapping = load_mapping(EXAMPLE)
        snap = mapping.snapshot()
        config = {k: snap[k] for k in ('arm_signs', 'dog_signs', 'name', 'schema')}
        canonical = json.dumps(config, sort_keys=True, separators=(',', ':'))
        self.assertEqual(snap['hash'], hashlib.sha256(canonical.encode('utf-8')).hexdigest())
        self.path.write_text(json.dumps(config, indent=4))
        self.assertEqual(load_mapping(self.path).snapshot(), snap)
        self.assertEqual(snap['input_axis_order'], ['LX', 'LY', 'RX', 'RY'])
        self.assertEqual(snap['dog_axis_order'], ['x', 'y', 'yaw'])
        self.assertEqual(snap['arm_axis_order'], ['x', 'y', 'z', 'roll', 'pitch', 'yaw'])
        config['arm_signs'][0] = -1
        self.path.write_text(json.dumps(config))
        self.assertNotEqual(load_mapping(self.path).fingerprint, mapping.fingerprint)
        self.assertEqual(mapping.arm_signs[0], 1)


if __name__ == '__main__':
    unittest.main()
