"""Replacement models must never inherit the predecessor's tool calibration."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from m20_dataset_calibration import freeze, model_sources


class ProfileSourcesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile = self.root/'profile'
        self.profile.mkdir()
        self.robot = self.profile/'robot.urdf'
        self.robot.write_text('new robot')
        self.manifest = dict(schema=1, product='RML63III-6FB', base_frame='rml_base_link',
                             flange_frame='link6', joint_offsets_deg=[0.]*6,
                             flange_tcp=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],
                             gripper=dict(available=False, model=None, collision_geometry='unknown'),
                             wrist_camera=None, files={'robot.urdf': hashlib.sha256(self.robot.read_bytes()).hexdigest()})
        self.write_manifest()

    def write_manifest(self):
        (self.profile/'manifest.json').write_text(json.dumps(self.manifest))

    def test_profile_sources_do_not_use_old_project(self):
        sources, manifest = model_sources(self.root/'absent-old-project', self.profile)
        self.assertEqual(set(sources), {'profile/manifest.json', 'profile/robot.urdf'})
        self.assertEqual(manifest['gripper']['collision_geometry'], 'unknown')

    def test_profile_sources_reject_path_escape_and_symlink(self):
        for name in ('../outside', '/etc/passwd', './robot.urdf', 'manifest.json'):
            with self.subTest(name=name):
                self.manifest['files'] = {name:'0'*64}
                self.write_manifest()
                with self.assertRaises(ValueError):
                    model_sources(self.root, self.profile)
        (self.root/'outside').write_text('outside')
        (self.profile/'link').symlink_to(self.root/'outside')
        self.manifest['files'] = {'link':'0'*64}
        self.write_manifest()
        with self.assertRaises(ValueError):
            model_sources(self.root, self.profile)

    def test_freeze_uses_current_profile_and_verifies_sources(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('freeze requires numpy, use .venv-export')
        eye = np.eye(4)
        source = SimpleNamespace(chain=[(eye, [0,0,1], i) for i in range(6)])
        ik = SimpleNamespace(source=source, offsets=np.zeros(6), fk=lambda q:eye.copy())
        planner = SimpleNamespace(ik=ik, tcp=eye)
        fake_module = SimpleNamespace(load_frozen_planner=lambda *args:planner)
        output = self.root/'frozen/fk.json'
        with patch.dict(os.environ, {'M20_ARM_MODEL_PROFILE':str(self.profile)}), \
                patch.dict('sys.modules', {'realman_cartesian':fake_module}):
            freeze(self.root/'missing-old', output)
            result = json.loads(output.read_text())
            self.assertEqual(result['tcp_reference'], 'flange')
            self.assertEqual(result['fk_kind'], 'nominal_model_derived')
            self.assertIsNone(result['wrist_camera'])
            self.assertEqual(result['offsets'], [0]*6)
            self.assertEqual(set(result['source_hashes']), {'profile/manifest.json','profile/robot.urdf'})
            before = output.read_bytes()
            self.robot.write_text('changed robot')
            with self.assertRaisesRegex(ValueError, 'changed while freezing'):
                freeze(self.root, output)
            self.assertEqual(output.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
