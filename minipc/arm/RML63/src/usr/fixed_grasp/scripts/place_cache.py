"""One-shot place trajectory cache. Planning only; never authorizes motion."""
from copy import deepcopy
import threading

import numpy as np


HOME_TOLERANCE_RAD = np.radians(.5)


def joints_match(actual, expected, tolerance_rad=HOME_TOLERANCE_RAD):
    try:
        actual = np.asarray(actual, float)
        expected = np.asarray(expected, float)
    except (TypeError, ValueError):
        return False
    return (actual.shape == expected.shape and np.isfinite(actual).all() and
            np.isfinite(expected).all() and np.max(np.abs(actual-expected)) <= tolerance_rad)


class PlaceCache:
    def __init__(self):
        self.lock = threading.Lock()
        self.record = None

    def store(self, grasp, names, start_joints, plans, waypoints_sha256, scene_mode):
        with self.lock:
            self.record = dict(grasp=grasp, names=list(names), start_joints=list(start_joints),
                               plans={name: deepcopy(plans[name]) for name in names},
                               waypoints_sha256=waypoints_sha256, scene_mode=scene_mode)

    def peek(self, grasp=None):
        with self.lock:
            if self.record is None:
                return None
            if grasp is not None and self.record['grasp'] != grasp:
                return None
            return dict(self.record)

    def clear(self):
        with self.lock:
            self.record = None

    def take(self, backend, names, grasp, joints=None, tolerance_rad=HOME_TOLERANCE_RAD):
        with self.lock:
            record = self.record
            if record is None:
                return None
            self.record = None
        if record['grasp'] != grasp or list(record['names']) != list(names):
            return None
        if record['waypoints_sha256'] != getattr(backend, 'waypoints_sha256', None):
            return None
        scene = backend.config.get('scene_mode') if getattr(backend, 'config', None) else None
        if record['scene_mode'] != scene:
            return None
        if joints is None:
            try:
                joints, _ = backend.s.measured()
            except (AttributeError, TypeError, ValueError):
                return None
        if not joints_match(joints, record['start_joints'], tolerance_rad):
            return None
        return record['plans']
