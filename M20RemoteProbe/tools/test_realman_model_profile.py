"""Replacement model identity checks; no robot I/O."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from realman_model_profile import ModelProfile

ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'models/rml63iii_6fb_flange'

class ReplacementModel(unittest.TestCase):
    def setUp(self):
        self.profile=ModelProfile(PROFILE)
        self.replies={r['command']:r['response'] for r in json.loads(
            (ROOT/'validation/20261125/new-arm/device_readonly.json').read_text())}
    def test_current_controller_identity_and_arm_only_model(self):
        self.profile.verify_replies(self.replies)
        self.assertEqual(len(self.profile.xml.findall('link')),7)
        self.assertEqual(len(self.profile.xml.findall('joint')),6)
        xml=self.profile.rendered_urdf()
        self.assertNotIn('4C2',xml)
        self.assertNotIn('camera',xml)
        self.assertIn(PROFILE.as_uri(),xml)
    def test_other_arm_is_not_accepted(self):
        self.replies['get_arm_software_info']['Product_version']='RML63-BI'
        with self.assertRaisesRegex(ValueError,'differs'): self.profile.verify_replies(self.replies)
    def test_tool_or_limits_changes_require_profile_update(self):
        for command,key,value in [('get_current_tool_frame','pose',[0,0,137000,0,0,0]),
                                  ('get_current_work_frame','pose',[0,1,0,0,0,0]),
                                  ('get_joint_min_pos','min_pos',[-170000]*6)]:
            replies=copy.deepcopy(self.replies); replies[command][key]=value
            with self.assertRaises(ValueError): self.profile.verify_replies(replies)
    def test_modified_geometry_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profile'; shutil.copytree(PROFILE,p)
            with (p/'meshes/link6_6fb.STL').open('ab') as f: f.write(b'changed')
            with self.assertRaisesRegex(ValueError,'mismatch'): ModelProfile(p)
    def test_old_offsets_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profile'; shutil.copytree(PROFILE,p)
            m=json.loads((p/'manifest.json').read_text());m['joint_offsets_deg'][2]=.324
            (p/'manifest.json').write_text(json.dumps(m))
            with self.assertRaises(ValueError): ModelProfile(p)

    def test_verified_gripper_protocol_has_explicit_scope(self):
        g = self.profile.data['gripper']
        self.assertTrue(g['available'])
        self.assertEqual(g['model'], 'EG2-4C2')
        self.assertEqual(g['action_precheck'], 'arm_only')
        self.assertIsNone(g['mount_transform'])
        for field, value in [('model','unknown'),('interface','generic_modbus'),
                             ('action_precheck','gripper_sweep')]:
            with tempfile.TemporaryDirectory() as d:
                p=Path(d)/'profile'; shutil.copytree(PROFILE,p)
                m=json.loads((p/'manifest.json').read_text());m['gripper'][field]=value
                (p/'manifest.json').write_text(json.dumps(m))
                with self.assertRaises(ValueError): ModelProfile(p)

    def test_unknown_mount_cannot_claim_full_sweep_check(self):
        try:
            from realman_cartesian import CartesianPlanner
        except ImportError:
            self.skipTest('requires scientific Python environment')
        planner=CartesianPlanner.__new__(CartesianPlanner)
        planner.model_profile=self.profile
        with self.assertRaisesRegex(ValueError,'not modeled'):
            planner.check_gripper_sweep([0]*6,100)

if __name__=='__main__': unittest.main()
