import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from place_cache import PlaceCache, joints_match
import numpy as np


class Backend:
    def __init__(self, digest='teach', scene='existing', joints=None):
        self.waypoints_sha256 = digest
        self.config = {'scene_mode': scene}
        self.s = type('S', (), {'measured': staticmethod(lambda: (joints if joints is not None else [0.]*6, None))})()


class PlaceCacheTests(unittest.TestCase):
    def names(self):
        return ['Pregrasp', 'Grasp', 'Lift', 'Preplace', 'Place', 'Retreat', 'ReturnHome']

    def test_joints_match_half_degree(self):
        home = [0.]*6
        self.assertTrue(joints_match(home, home))
        near = [0.]*6; near[0] = np.radians(.49)
        self.assertTrue(joints_match(near, home))
        far = [0.]*6; far[0] = np.radians(.51)
        self.assertFalse(joints_match(far, home))

    def test_take_requires_grasp_names_hash_scene_and_start(self):
        cache = PlaceCache()
        names = self.names()
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        self.assertIsNotNone(cache.peek(1))
        self.assertIsNone(cache.take(Backend(digest='other'), names, 1, [0.]*6))
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        self.assertIsNone(cache.take(Backend(), names, 2, [0.]*6))
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        self.assertIsNone(cache.take(Backend(), names[:-1], 1, [0.]*6))
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        self.assertIsNone(cache.take(Backend(scene='measured'), names, 1, [0.]*6))
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        self.assertIsNone(cache.take(Backend(), names, 1, [1.]*6))
        cache.store(1, names, [0.]*6, dict.fromkeys(names, 'p'), 'teach', 'existing')
        plans = cache.take(Backend(), names, 1, [0.]*6)
        self.assertEqual(set(plans), set(names))
        self.assertIsNone(cache.peek(1))


if __name__ == '__main__':
    unittest.main()
