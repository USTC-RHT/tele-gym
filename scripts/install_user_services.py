#!/usr/bin/env python3
"""Install reviewed user-service links without enabling or starting services."""
import argparse
import datetime
import os
from pathlib import Path
import shutil
import subprocess

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root',type=Path,default=Path('/home/lw/M20_TELEOP_SYSTEM'))
args=parser.parse_args()
root=args.root.resolve()
if root != Path('/home/lw/M20_TELEOP_SYSTEM') or Path.home() != Path('/home/lw') or os.geteuid()==0:
    parser.error('Run as lw on the mini PC with the documented canonical root; templates use absolute paths.')
for f in ['control/start_dual.sh','bin/start-record.sh','bin/m20-hotspot-wait.sh',
          'config/control.env','legacy/dog/posture.token','arm/RML63/devel/setup.bash',
          'runtime/camera/venv/bin/python']:
    if not (root/f).is_file(): parser.error('Missing prerequisite: '+str(root/f))
for name in ('m20-dual-live.service','m20-record.service'):
    state=subprocess.check_output(['systemctl','--user','show',name,'-p','ActiveState','--value'],text=True).strip()
    if state not in ('inactive','failed',''):parser.error(name+' is active; do not replace running service definitions.')
units=Path.home()/'.config/systemd/user'
units.mkdir(parents=True,exist_ok=True)
names=('m20-dual-live.service','m20-dual-live.service.d','m20-record.service','m20-hotspot.service')
for name in names:
    if not (root/'services/user'/name).exists():parser.error('Missing canonical service: '+name)
backup=root/'backups'/('service-links-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
backup.mkdir(parents=True)
for name in names:
    source=root/'services/user'/name
    if not source.exists():parser.error('Missing canonical service: '+str(source))
    target=units/name
    if target.exists() or target.is_symlink():shutil.move(str(target),str(backup/name))
    target.symlink_to(source,target_is_directory=source.is_dir())
subprocess.run(['systemctl','--user','daemon-reload'],check=True)
print('User units installed; no service started. Previous links retained:',backup)
