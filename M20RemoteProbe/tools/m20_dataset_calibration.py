"""Freeze the exact controller FK chain for offline dataset conversion (no I/O to robots)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


LEGACY_MODEL_FILES = (
    'src/usr/fixed_grasp/config/runtime_kinematics.yaml',
    'src/usr/fixed_grasp/config/waypoints.yaml',
    'src/rml63_tools_description/config/measured_mount.yaml',
    'src/rml63_tools_description/config/rml63_with_gripper.srdf',
    'src/rml63_tools_description/urdf/fixed_runtime.urdf',
)


def model_sources(project, profile=None):
    """Snapshot only the selected model, never a replacement's predecessor.

    Paths are relative archive names; profile sources remain inside their root.
    This helper uses only stdlib so the isolated recorder need not import ROS.
    """
    selected = os.environ.get('M20_ARM_MODEL_PROFILE', '') if profile is None else profile
    if not selected:
        return {name: Path(project)/name for name in LEGACY_MODEL_FILES}, None
    root = Path(selected)
    if not root.is_absolute():
        raise ValueError('M20_ARM_MODEL_PROFILE must be an absolute path')
    root = root.resolve()
    manifest = json.loads((root/'manifest.json').read_text())
    if not isinstance(manifest, dict):
        raise ValueError('invalid arm profile manifest')
    files = manifest.get('files')
    if manifest.get('schema') != 1 or not isinstance(files, dict) or not files:
        raise ValueError('invalid arm profile manifest')
    sources = {'profile/manifest.json': root/'manifest.json'}
    for name, digest in files.items():
        relative = Path(name)
        if (not name or relative.is_absolute() or '..' in relative.parts or
                name == 'manifest.json' or name != relative.as_posix() or
                not isinstance(digest, str) or len(digest) != 64 or
                any(c not in '0123456789abcdef' for c in digest)):
            raise ValueError('invalid arm profile source: '+str(name))
        source = (root/relative).resolve()
        if root not in source.parents:
            raise ValueError('arm profile source escapes profile root')
        sources['profile/'+name] = source
    return sources, manifest


def freeze(project, output):
    import numpy as np
    from realman_cartesian import load_frozen_planner

    def no_planning(*args):
        raise RuntimeError("calibration snapshot is FK-only")

    planner = load_frozen_planner(project, no_planning)
    ik = planner.ik
    chain = []
    for origin, axis, index in ik.source.chain:
        chain.append(dict(origin=np.asarray(origin).tolist(),
                          axis=None if index is None else np.asarray(axis).tolist(),
                          index=None if index is None else int(index)))
    probes = []
    for q in (np.zeros(6), np.array([.16, -.27, .33, .12, -.21, .13])):
        probes.append(dict(q=q.tolist(), tcp=(ik.fk(q) @ planner.tcp).tolist()))
    sources, profile = model_sources(project)
    model = dict(version=1, base_frame="rml_base_link", flange_frame="link6",
                 chain=chain, offsets=ik.offsets.tolist(), flange_tcp=planner.tcp.tolist(),
                 reference_fk=probes, source_hashes={})
    if profile is not None:
        model.update(base_frame=profile['base_frame'], flange_frame=profile['flange_frame'],
                     product=profile['product'],
                     fk_kind=('nominal_model_derived' if np.allclose(ik.offsets, 0)
                              else 'calibrated_model_derived'),
                     tcp_reference='flange' if np.allclose(planner.tcp, np.eye(4)) else 'configured_tool',
                     gripper=profile.get('gripper'), wrist_camera=profile.get('wrist_camera'),
                     provenance=profile.get('provenance'))
        if (not np.allclose(planner.tcp, profile['flange_tcp']) or
                not np.allclose(np.degrees(ik.offsets), profile['joint_offsets_deg'])):
            raise ValueError('planner disagrees with selected arm profile')
    for relative, source in sources.items():
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if profile is not None and relative != 'profile/manifest.json':
            if digest != profile['files'][relative[len('profile/'):]]:
                raise ValueError('arm profile changed while freezing: '+relative)
        model['source_hashes'][relative] = digest
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=output.parent, delete=False) as temp:
        json.dump(model, temp, allow_nan=False, indent=2)
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    freeze(args.project, args.output)
    print(args.output, hashlib.sha256(args.output.read_bytes()).hexdigest())
