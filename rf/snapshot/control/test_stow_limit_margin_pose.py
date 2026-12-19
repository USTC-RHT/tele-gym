"""Saved-pose provenance validation only; no hardware, ROS or SDK calls."""
import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from realman_stow import StowConfig, plan_stow


class StowLimitMarginPoseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        manifest = b'{"fixture":"RML63III-6FB"}'
        (root/'manifest.json').write_bytes(manifest)
        profile = SimpleNamespace(root=root, data=dict(product='RML63III-6FB',
            controller_joint_limits_mdeg=dict(lower=[-178000]*5+[-360000],
                upper=[178000,178000,145000,178000,178000,360000])))
        self.planner = SimpleNamespace(model_profile=profile,
            ik=SimpleNamespace(lower=(-3.106,)*5+(-6.28,),
                upper=(3.106,3.106,2.5307,3.106,3.106,6.28), offsets=(0.,)*6),
            collision_check=lambda q: True)
        self.original = [-4369,88740,-177911,30352,-9975,-31419]
        self.old = dict(schema=1,product='RML63III-6FB',source='user_adjusted_current_pose',
            captured_at='original-capture',command_speed_percent=80,
            model_manifest_sha256=hashlib.sha256(manifest).hexdigest(),joint_mdeg=self.original.copy())
        self.new = copy.deepcopy(self.old)
        self.new.update(source='limit_margin_adjusted_saved_pose',
            parent_pose_sha256=hashlib.sha256(json.dumps(self.old).encode()).hexdigest(),
            parent_joint_mdeg=self.original.copy(),adjusted_joint=2,adjusted_at='explicit-adjustment')
        self.new['joint_mdeg'][2] = -176960
        self.sync_degrees(self.new)

    @staticmethod
    def sync_degrees(data):
        data['joint_deg'] = [v/1000. for v in data['joint_mdeg']]

    def config(self, data):
        return StowConfig(data,self.planner,'fixture-config')

    def test_explicit_adjusted_source_preserves_other_five_joints_and_parent(self):
        config = self.config(self.new)
        self.assertEqual(config.target_mdeg,(-4369,88740,-176960,30352,-9975,-31419))
        self.assertEqual([i for i,(a,b) in enumerate(zip(config.target_mdeg,self.original)) if a != b],[2])
        self.assertEqual(config.parent_joint_mdeg,tuple(self.original))
        self.assertEqual(config.parent_pose_sha256,self.new['parent_pose_sha256'])
        self.assertEqual(config.source,'limit_margin_adjusted_saved_pose')
        self.assertEqual(config.adjusted_joint,2)
        self.assertEqual(config.adjusted_at,'explicit-adjustment')
        self.assertGreaterEqual(math.degrees(config.target[2]-self.planner.ik.lower[2]),1.)
        self.assertEqual(self.new['captured_at'],'original-capture')

    def test_original_captured_source_remains_compatible(self):
        self.assertEqual(self.config(self.old).target_mdeg,tuple(self.original))
        bad = copy.deepcopy(self.old)
        bad['source'] = 'unverified_source'
        with self.assertRaises(ValueError): self.config(bad)
        bad = copy.deepcopy(self.new)
        bad['command_speed_percent'] = 100
        with self.assertRaises(ValueError): self.config(bad)

    def test_new_source_requires_valid_parent_identity_and_consistent_degrees(self):
        changes = [('parent_pose_sha256','a'*63),('parent_pose_sha256','z'*64),
            ('parent_joint_mdeg',[0]*5),('parent_joint_mdeg',[True]+self.original[1:]),
            ('adjusted_joint',True),('adjusted_joint',6),('adjusted_at','   '),
            ('joint_deg',None),('joint_deg',[0.]*6),('joint_deg',[float('nan')]*6)]
        for key,value in changes:
            with self.subTest(field=key,value=value):
                bad = copy.deepcopy(self.new)
                bad[key] = value
                with self.assertRaises(ValueError): self.config(bad)
        accepted = copy.deepcopy(self.new)
        accepted['parent_pose_sha256'] = accepted['parent_pose_sha256'].upper()
        self.config(accepted)

    def test_only_declared_single_joint_may_change_by_at_most_two_degrees(self):
        for case in ('second_joint','wrong_index','unchanged','over_two_degrees'):
            with self.subTest(case=case):
                bad = copy.deepcopy(self.new)
                if case == 'second_joint': bad['joint_mdeg'][0] += 1
                elif case == 'wrong_index': bad['adjusted_joint'] = 3
                elif case == 'unchanged': bad['joint_mdeg'] = self.original.copy()
                else: bad['joint_mdeg'][2] = self.original[2]+2001
                self.sync_degrees(bad)
                with self.assertRaises(ValueError): self.config(bad)

    def test_margin_must_improve_and_existing_bounds_and_path_checks_remain(self):
        for case in ('below_one_degree','worse_margin','outside_controller','outside_model','wrong_model'):
            with self.subTest(case=case):
                bad = copy.deepcopy(self.new)
                if case == 'below_one_degree': bad['joint_mdeg'][2] = -177000
                elif case == 'worse_margin': bad['parent_joint_mdeg'][2] = -176500
                elif case == 'outside_controller': bad['joint_mdeg'][2] = -178100
                elif case == 'outside_model': bad['joint_mdeg'][2] = -177980
                else: bad['model_manifest_sha256'] = '0'*64
                self.sync_degrees(bad)
                with self.assertRaises(ValueError): self.config(bad)
        config = self.config(self.new)
        job = dict(measured=tuple(math.radians(v/1000.) for v in self.original),
            deadline=20.,serial=1)
        result = plan_stow(self.planner,config,job,clock=lambda:10.)
        self.assertEqual(result['points'],(config.target_mdeg,))
        self.planner.collision_check = lambda q: False
        with self.assertRaises(ValueError): plan_stow(self.planner,config,job,clock=lambda:10.)
        self.planner.collision_check = None
        with self.assertRaises(ValueError): self.config(self.new)


if __name__ == '__main__':
    unittest.main()
