"""Startup configuration for G20 teleoperation axes on the mini PC."""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re


DOG_AXIS_ORDER = ('x', 'y', 'yaw')
ARM_AXIS_ORDER = ('x', 'y', 'z', 'roll', 'pitch', 'yaw')
INPUT_AXIS_ORDER = ('LX', 'LY', 'RX', 'RY')


def _axis_signs(values, width, name):
    if (not isinstance(values, (tuple, list)) or len(values) != width or
            any(type(v) is not int or v not in (-1, 1) for v in values)):
        raise ValueError(f"{name} must contain {width} integer signs (+1 or -1)")
    return tuple(values)


def _apply_signs(target, signs):
    if not isinstance(target, (tuple, list)) or len(target) != len(signs):
        raise ValueError(f"expected a vector of length {len(signs)}")
    if any(type(x) not in (float, int) or (type(x) is float and not math.isfinite(x))
           for x in target):
        raise ValueError("axis targets must be finite numbers")
    return tuple(x * sign for x, sign in zip(target, signs))


@dataclass(frozen=True)
class TeleopMapping:
    name: str
    dog_signs: tuple
    arm_signs: tuple
    fingerprint: str = field(init=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}', self.name):
            raise ValueError("name must be a simple ASCII identifier of 1 to 80 characters")
        object.__setattr__(self, 'dog_signs', _axis_signs(self.dog_signs, 3, 'dog_signs'))
        object.__setattr__(self, 'arm_signs', _axis_signs(self.arm_signs, 6, 'arm_signs'))
        canonical = json.dumps(self._config(), sort_keys=True, separators=(',', ':')).encode('utf-8')
        object.__setattr__(self, 'fingerprint', hashlib.sha256(canonical).hexdigest())

    def _config(self):
        return dict(schema=1, name=self.name, dog_signs=list(self.dog_signs), arm_signs=list(self.arm_signs))

    def dog_vector(self, target):
        return _apply_signs(target, self.dog_signs)

    def arm_vector(self, target):
        return _apply_signs(target, self.arm_signs)

    def snapshot(self):
        return dict(self._config(), hash=self.fingerprint, dog_axis_order=list(DOG_AXIS_ORDER),
                    arm_axis_order=list(ARM_AXIS_ORDER), input_axis_order=list(INPUT_AXIS_ORDER))


LEGACY_MAPPING = TeleopMapping('legacy', (1, 1, 1), (1, 1, 1, 1, 1, 1))


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate teleoperation mapping field: " + key)
        obj[key] = value
    return obj


def load_mapping(path=None):
    """Use the legacy mapping only when no path was configured."""
    if path is None:
        path = os.environ.get('M20_TELEOP_MAPPING')
    if path is None:
        return LEGACY_MAPPING
    if not path:
        raise ValueError("empty teleoperation mapping path")
    config = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique_keys)
    if (not isinstance(config, dict) or set(config) != {'schema', 'name', 'dog_signs', 'arm_signs'} or
            type(config['schema']) is not int or config['schema'] != 1):
        raise ValueError("expected schema 1 teleoperation mapping with name, dog_signs and arm_signs")
    return TeleopMapping(config['name'], config['dog_signs'], config['arm_signs'])
