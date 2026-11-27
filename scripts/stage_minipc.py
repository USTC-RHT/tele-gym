#!/usr/bin/env python3
"""Stage a source-only mini PC restore. Does not install services or contact robots."""
import argparse
from pathlib import Path
import shutil


def stage(destination):
    repo = Path(__file__).resolve().parents[1]
    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('Destination already exists; preserve it and choose a new empty path: '+str(destination))
    destination.mkdir(parents=True, mode=0o700)
    shutil.copytree(repo/'minipc', destination, dirs_exist_ok=True, symlinks=True)
    project = repo/'M20RemoteProbe'
    control = destination/'control'
    shutil.copytree(project/'tools', control, symlinks=True,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in ('models', 'config', 'deploy'):
        shutil.copytree(project/name, control/name, symlinks=True)
    for name in ('MINIPC_STARTUP_GUIDE.md', 'REALMAN_INTEGRATION.md'):
        shutil.copy2(project/name, control/name)
    for source, target in [('start_record.sh','start-record.sh'),('teleop.sh','teleop.sh')]:
        shutil.copy2(project/'tools'/source, destination/'bin'/target)
        (destination/'bin'/target).chmod(0o750)
    shutil.copy2(project/'deploy/ap/m20-hotspot-wait.sh', destination/'bin/m20-hotspot-wait.sh')
    (destination/'bin/m20-hotspot-wait.sh').chmod(0o750)
    for name in ('data/raw', 'runtime', 'installers', 'backups'):
        (destination/name).mkdir(parents=True, exist_ok=True)
    print('Source tree staged:', destination)
    print('Private credentials, ROS build and camera runtime still need restoration; see docs/RESTORE.md.')
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=Path('/home/lw/M20_TELEOP_SYSTEM'))
    args = parser.parse_args()
    try:
        stage(args.destination)
    except ValueError as e:
        parser.error(str(e))
