#!/usr/bin/env bash
# Build a portable mini PC release, without credentials, recordings, or SDK binaries.
set -euo pipefail
base=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:?用法: bash bundle.sh /path/to/m20-recording.tar.gz}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cp "$base"/tools/{m20_posture_service,m20_dual_control,realman_motion_backend,realman_command_gate,realman_feedback_backend,m20_record_events,m20_record_service,m20_record_camera,m20_dataset_calibration}.py "$stage/"
cp "$base"/deploy/recording/{m20-record.service,70-m20-l515.rules,install-recording.sh,install_camera.sh} "$stage/"
cp "$base/tools/start_record.sh" "$stage/start-record.sh"
cp "$base/MINIPC_STARTUP_GUIDE.md" "$stage/"
(cd "$stage"; sha256sum -- *.py *.md *.service *.rules *.sh > SHA256SUMS)
tar -czf "$out" -C "$stage" .
