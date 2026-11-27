#!/usr/bin/env bash
# Run on mini PC as the service owner. The source directory contains the staged release.
set -euo pipefail
src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root="$HOME/M20_TELEOP_SYSTEM"
live="$root/control"
project="$root/arm/RML63"
record_config="$root/config/record"
launcher="$root/bin/start-record.sh"
canonical_unit="$root/services/user/m20-record.service"
units="$HOME/.config/systemd/user"
case "${1:-}" in
  prepare|activate) ;;
  *) echo "usage: bash install-recording.sh prepare|activate" >&2; exit 2 ;;
esac
test -d "$live"
test -s "$project/devel/setup.bash"
mkdir -p "$units" "$record_config" "$root/bin" "$root/services/user" "$root/backups"
if [[ -f "$src/SHA256SUMS" ]]; then (cd "$src"; sha256sum --quiet --check SHA256SUMS); fi
hooks=(m20_posture_service.py m20_dual_control.py realman_motion_backend.py realman_command_gate.py realman_feedback_backend.py)
recorder=(m20_record_events.py m20_record_service.py m20_record_camera.py m20_dataset_calibration.py)
for file in "${hooks[@]}" "${recorder[@]}" m20-record.service start-record.sh; do test -s "$src/$file"; done
python3 -m py_compile "${hooks[@]/#/$src/}" "${recorder[@]/#/$src/}"
if [[ $1 == prepare ]]; then
    (set +u
     # Do not inherit a shell's other ROS workspace or user-site packages.
     unset ROS_PACKAGE_PATH CMAKE_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH
     export PYTHONNOUSERSITE=1
     if [[ -f "$root/config/control.env" ]]; then
         set -a
         source "$root/config/control.env"
         set +a
     fi
     source /opt/ros/noetic/setup.bash
     source "$project/devel/setup.bash"
     PYTHONPATH="$live:${PYTHONPATH:-}" python3 "$src/m20_dataset_calibration.py" \
         --project "$project" --output "$record_config/fk.json")
    echo "标定已准备。可在现场停稳后执行 activate。"
    exit
fi
test -s "$record_config/fk.json"
camera_python="$root/runtime/camera/venv/bin/python"
PYTHONNOUSERSITE=1 PYTHONPATH= LD_LIBRARY_PATH="$root/runtime/camera/sdk/lib" "$camera_python" -c 'import cv2, numpy, av, pyrealsense2'
backup=$(mktemp -d "$root/backups/record-update-XXXXXXXX")
exec 9>"$record_config/deploy.lock"
flock -n 9 || { echo "已有采集部署正在进行" >&2; exit 1; }
for file in "${hooks[@]}" "${recorder[@]}"; do
    if [[ -f "$live/$file" ]]; then cp -p "$live/$file" "$backup/$file"; fi
done
if [[ -e "$units/m20-record.service" || -L "$units/m20-record.service" ]]; then
    cp -a "$units/m20-record.service" "$backup/installed-unit"
fi
if [[ -f "$canonical_unit" ]]; then cp -p "$canonical_unit" "$backup/canonical-unit"; fi
if [[ -f "$launcher" ]]; then cp -p "$launcher" "$backup/start-record.sh"; fi
echo "部署前备份 $backup"
control_active=false
record_active=false
record_enabled=false
systemctl --user is-active --quiet m20-dual-live.service && control_active=true
systemctl --user is-active --quiet m20-record.service && record_active=true
systemctl --user is-enabled --quiet m20-record.service && record_enabled=true
rollback() {
    trap - ERR INT TERM
    set +e
    systemctl --user stop m20-record.service m20-dual-live.service || true
    for file in "${hooks[@]}" "${recorder[@]}"; do
        if [[ -f "$backup/$file" ]]; then cp -p "$backup/$file" "$live/$file"
        else rm -f -- "$live/$file"; fi
    done
    systemctl --user disable m20-record.service
    if [[ -f "$backup/canonical-unit" ]]; then cp -p "$backup/canonical-unit" "$canonical_unit"
    else rm -f -- "$canonical_unit"; fi
    if [[ -f "$backup/start-record.sh" ]]; then cp -p "$backup/start-record.sh" "$launcher"
    else rm -f -- "$launcher"; fi
    rm -f -- "$units/m20-record.service"
    if [[ -e "$backup/installed-unit" || -L "$backup/installed-unit" ]]; then
        cp -a "$backup/installed-unit" "$units/m20-record.service"
    fi
    systemctl --user daemon-reload
    if $record_enabled; then systemctl --user enable m20-record.service; fi
    if $record_active; then systemctl --user start m20-record.service; fi
    if $control_active; then systemctl --user start m20-dual-live.service; fi
    echo "部署失败，控制源码已恢复。备份保留于 $backup" >&2
    exit 1
}
trap rollback ERR INT TERM
systemctl --user stop m20-dual-live.service
if $record_active; then systemctl --user stop m20-record.service; fi
for file in "${recorder[@]}" "${hooks[@]}"; do install -m 644 "$src/$file" "$live/$file"; done
install -m 755 "$src/start-record.sh" "$launcher"
install -m 644 "$src/m20-record.service" "$canonical_unit"
rm -f -- "$units/m20-record.service"
ln -s "$canonical_unit" "$units/m20-record.service"
systemctl --user daemon-reload
systemctl --user enable --now m20-record.service
systemctl --user start m20-dual-live.service
for attempt in {1..60}; do
    if ss -Hltn 'sport = :5006' | grep -q '192.168.11.1:5006' &&
       ss -Hltn 'sport = :5007' | grep -q '192.168.11.1:5007'; then
        echo "控制与采集服务端口均已就绪"
        exit 0
    fi
    sleep 1
done
false  # trigger rollback if either service never bound its port
