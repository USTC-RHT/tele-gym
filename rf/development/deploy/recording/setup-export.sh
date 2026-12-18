#!/usr/bin/env bash
# Development workstation only. Keep training dependencies outside the robot software.
set -euo pipefail
cd "$(dirname "$0")/../.."
env_dir=.venv-export
if [[ ! -x $env_dir/bin/python ]]; then
    python3.12 -m venv "$env_dir"
fi
"$env_dir/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 12), "Python 3.12 required"'
if ! "$env_dir/bin/python" -m pip --version >/dev/null 2>&1; then
    "$env_dir/bin/python" -m ensurepip
fi
"$env_dir/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu \
    'torch==2.10.0+cpu' 'torchvision==0.25.0+cpu'
"$env_dir/bin/python" -m pip install -r deploy/recording/requirements-export.txt
"$env_dir/bin/python" tools/m20_dataset.py --help
