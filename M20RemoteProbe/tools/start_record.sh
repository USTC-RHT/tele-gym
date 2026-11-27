#!/usr/bin/env bash
# Recording only; no robot command or second feedback connection is opened here.
set -euo pipefail
M20_SYSTEM_ROOT="${M20_SYSTEM_ROOT:-/home/lw/M20_TELEOP_SYSTEM}"
set -a
source "$M20_SYSTEM_ROOT/config/control.env"
set +a
unset PYTHONPATH ROS_PACKAGE_PATH CMAKE_PREFIX_PATH ROSLISP_PACKAGE_DIRECTORIES
export PYTHONNOUSERSITE=1
export LD_LIBRARY_PATH="$M20_SYSTEM_ROOT/runtime/camera/sdk/lib"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1
cd "$M20_SYSTEM_ROOT/control"
exec "$M20_SYSTEM_ROOT/runtime/camera/venv/bin/python" -u m20_record_service.py \
    --root "$M20_SYSTEM_ROOT/data/raw" \
    --project "$M20_SYSTEM_ROOT/arm/RML63" \
    --fk-file "$M20_SYSTEM_ROOT/config/record/fk.json" \
    --token-file "$M20_SYSTEM_ROOT/legacy/dog/posture.token" "$@"
