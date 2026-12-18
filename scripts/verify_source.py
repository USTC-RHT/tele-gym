#!/usr/bin/env python3
"""Verify the reviewed source snapshot without importing hardware/SDK modules."""
import argparse
import hashlib
import json
import os
from pathlib import Path


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024), b''):h.update(block)
    return h.hexdigest()


def verify():
    root=Path(__file__).resolve().parents[1]
    manifest=json.loads((root/'SOURCE_MANIFEST.json').read_text())
    for item in manifest['files']:
        relative=Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid manifest path')
        p=root/relative
        if p.is_symlink() or not p.is_file():raise ValueError('Missing regular file: '+str(relative))
        if p.stat().st_size!=item['bytes'] or digest(p)!=item['sha256']:raise ValueError('File differs: '+str(relative))
    for item in manifest['symlinks']:
        relative=Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid symlink path')
        p=root/relative
        if not p.is_symlink() or os.readlink(p)!=item['target']:raise ValueError('Symlink differs: '+str(relative))
    print('Source snapshot verified:',len(manifest['files']),'files,',len(manifest['symlinks']),'symlinks')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:verify()
    except (OSError,ValueError,KeyError) as e:parser.exit(1,str(e)+'\n')
