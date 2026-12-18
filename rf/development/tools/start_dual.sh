#!/usr/bin/env bash
# Explicit modes only. No automatic arm enabling, fault clearing, or homing.
set -eo pipefail
if [ "$#" -lt 3 ]; then
    echo "Usage: bash start_dual.sh {shadow|live} MINIPC_IP G20_IP [service options]" >&2
    exit 2
fi
M20_DUAL_MODE="$1"
M20_DUAL_BIND="$2"
M20_DUAL_SOURCE="$3"
shift 3
case "$M20_DUAL_MODE" in
    shadow) M20_DUAL_FLAG="--arm-cartesian-shadow" ;;
    live) M20_DUAL_FLAG="--arm-live" ;;
    *) echo "Mode must be shadow or live" >&2; exit 2 ;;
esac
M20_DUAL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
M20_SYSTEM_ROOT="${M20_SYSTEM_ROOT:-/home/lw/M20_TELEOP_SYSTEM}"
if [[ -f "$M20_SYSTEM_ROOT/config/control.env" ]]; then
    set -a
    source "$M20_SYSTEM_ROOT/config/control.env"
    set +a
fi
M20_ARM_PROJECT="${M20_ARM_PROJECT:-$M20_SYSTEM_ROOT/arm/RML63}"
M20_LEGACY_DIR="${M20_LEGACY_DIR:-$M20_SYSTEM_ROOT/legacy/dog}"
# A login/user-manager environment may have sourced somebody else's workspace.
# Build this process's ROS chain from the OS and our own rebuilt copy only.
unset ROS_PACKAGE_PATH CMAKE_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH ROSLISP_PACKAGE_DIRECTORIES
export PYTHONNOUSERSITE=1
export ROS_HOME="$M20_SYSTEM_ROOT/runtime/ros"
source /opt/ros/noetic/setup.bash
source "$M20_ARM_PROJECT/devel/setup.bash"
cd "$M20_DUAL_DIR"
exec /usr/bin/python3 -u m20_posture_service.py \
    --bind "$M20_DUAL_BIND" --source-ip "$M20_DUAL_SOURCE" \
    --token-file "$M20_LEGACY_DIR/posture.token" \
    --legacy-dog-dir "$M20_LEGACY_DIR" --arm-project "$M20_ARM_PROJECT" \
    "$M20_DUAL_FLAG" "$@"
