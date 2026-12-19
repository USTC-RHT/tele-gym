#!/usr/bin/env python3
"""Check a frozen RF backup and optionally assemble verified files offline.

Does not import controller modules, connect to hardware or replace installed files.
Python 3.8+ standard library.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RF = ROOT / 'rf'
EVIDENCE = RF / 'evidence'
SNAPSHOT = RF / 'snapshot'
STOW = 'config/arm-stow/user_pose.json'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected():
    files = read(EVIDENCE / 'baseline-hashes.json')
    files.update(read(EVIDENCE / '20261216_arm_margin_05' / 'spec.json')['files'])
    for name, digest in files.items():
        if not re.fullmatch(r'[A-Za-z0-9_]+[.]py', name) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('Invalid entry in RF file list')
    return files, read(EVIDENCE / 'final-verification.json')['stow_config_sha256']


def check_file(path, digest):
    if path.is_symlink() or not path.is_file() or sha(path) != digest:
        raise ValueError('Missing, linked or different SHA-256: ' + str(path))


def verify(apk=None):
    inventory = read(RF / 'inventory.json')
    files, stow_hash = expected()
    missing = sorted(set(inventory['missingPythonFiles']))
    if len(files) != inventory['expectedPythonFiles'] or not set(missing).issubset(files):
        raise ValueError('RF file counts or names do not match deployment records')
    control = SNAPSHOT / 'control'
    if {f.name for f in control.glob('*.py')} != set(files) - set(missing):
        raise ValueError('RF snapshot contents differ from inventory')
    for name in sorted(set(files) - set(missing)):
        check_file(control / name, files[name])
    stow = SNAPSHOT / STOW
    if inventory['missingStowConfig']:
        if stow.exists() or stow.is_symlink():
            raise ValueError('RF stow configuration differs from inventory')
    else:
        if inventory['stowConfig'] != STOW or inventory['stowConfigSha256'] != stow_hash:
            raise ValueError('RF stow inventory differs from deployment records')
        check_file(stow, stow_hash)
    sdk = ROOT / 'm20-android-sdk-main/ControllerSDK/libs/rcsdk-v1.9.2.aar'
    check_file(sdk, inventory['aarSha256'])
    if apk is not None:
        check_file(apk, inventory['apkSha256'])
        print('APK SHA-256 verified:', inventory['versionName'])
    print('RF archive verified: %d/%d Python files. Not a full installation.' %
          (len(files) - len(missing), len(files)))
    if missing:
        print('Missing programs:', ', '.join(n for n in missing if not n.startswith('test_')))
        print('Missing tests:', sum(n.startswith('test_') for n in missing))
    if inventory['missingStowConfig']:
        print('Missing stow configuration. Required SHA-256:', stow_hash)
    else:
        print('Stow configuration SHA-256 verified:', stow_hash)
    return files, stow_hash, missing


def assemble(control, stow, output, files, stow_hash, missing):
    # Only these named and hash-pinned files can leave the runtime directory.
    if output.exists() or output.is_symlink():
        raise ValueError('Use a new offline output directory')
    if not control.is_dir():
        raise ValueError('Expected an RF control directory containing Python files')
    if any(output.resolve() == p or p in output.resolve().parents
           for p in (control.resolve(), ROOT)):
        raise ValueError('Use an output directory outside the source and runtime trees')
    payloads = {}
    for name, digest in files.items():
        source = control / name if name in missing else SNAPSHOT / 'control' / name
        check_file(source, digest)
        payloads['control/' + name] = (source, digest)
    check_file(stow, stow_hash)
    payloads[STOW] = (stow, stow_hash)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, (source, digest) in payloads.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('File changed while reading: ' + str(source))
        with target.open('xb') as dest:
            dest.write(data)
        check_file(target, digest)
    with (output / 'SHA256SUMS').open('x', encoding='utf-8') as manifest:
        for name, (_, digest) in sorted(payloads.items()):
            manifest.write(digest + '  ' + name + '\n')
    print('Offline copy verified. No services or device settings changed:', output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apk', type=Path, help='Check a downloaded RF release APK')
    parser.add_argument('--control', type=Path, help='Source directory for the missing RF .py files')
    parser.add_argument('--stow', type=Path, help='Original deployed stow configuration')
    parser.add_argument('--output', type=Path, help='Export the verified snapshot to a new offline directory')
    args = parser.parse_args()
    if (args.control or args.stow) and not (args.control and args.stow and args.output):
        parser.error('Supply --control, --stow and --output together')
    try:
        verified = verify(args.apk)
        if args.output:
            assemble(args.control or SNAPSHOT / 'control', args.stow or SNAPSHOT / STOW,
                     args.output, *verified)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
