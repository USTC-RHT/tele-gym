#!/usr/bin/env bash
# Run as lw on the deployed mini PC. No robot motion is requested by this script.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
AP_IFACE=m20ap0
AP_IP=192.168.11.1
G20_IP=192.168.11.2
UNIT=m20-dual-live.service
M20_SYSTEM_ROOT="${M20_SYSTEM_ROOT:-/home/lw/M20_TELEOP_SYSTEM}"
ROOT="$M20_SYSTEM_ROOT/control"

fail() { echo "ERROR: $*" >&2; exit 1; }
wait_ap() {
    local deadline=$((SECONDS + 45))
    while (( SECONDS < deadline )); do
        if systemctl is-active --quiet m20-ap.service &&
           ip -4 -o address show dev "$AP_IFACE" 2>/dev/null | grep -Fq "inet $AP_IP/24 "; then
            echo "AP ready: M20-AP / $AP_IP ($AP_IFACE)"
            return
        fi
        sleep 2
    done
    fail "M20-AP not ready. Run: sudo systemctl start m20-ap; journalctl -u m20-ap -n 30"
}
check_routes() {
    /usr/bin/python3 - "$M20_ARM_IFACE" <<'PY'
import json, subprocess, sys
from pathlib import Path
arm_iface = sys.argv[1]
arm_device = Path("/sys/class/net") / arm_iface
# Require the configured physical Ethernet adapter; never accept the MCC Wi-Fi
# route merely because it also reaches the arm's 192.168.1.x subnet.
if (not (arm_device / "device").exists() or
        (arm_device / "wireless").exists() or (arm_device / "phy80211").exists() or
        not (arm_device / "type").is_file() or (arm_device / "type").read_text().strip() != "1"):
    raise SystemExit("ERROR: arm interface must be a present physical Ethernet adapter: " + arm_iface)
for target, device, source in (
    ("192.168.11.2", "m20ap0", "192.168.11.1"),
    ("10.21.31.103", "enp2s0", "10.21.31.100"),
    ("192.168.1.18", arm_iface, "192.168.1.10"),
):
    routes = json.loads(subprocess.check_output(["ip", "-j", "route", "get", target], timeout=5))
    route = routes[0]
    if route.get("dev") != device or route.get("prefsrc", route.get("src")) != source or route.get("gateway"):
        raise SystemExit("ERROR: unexpected route to {}: {}".format(target, route))
    print("Route OK: {} via {} src {}".format(target, device, source))
PY
}
check() {
    wait_ap
    # At boot NetworkManager may finish configuring the wired NICs after the AP.
    local route_deadline=$((SECONDS + 90))
    until check_routes; do
        (( SECONDS < route_deadline )) || fail "Wired/AP routes did not become ready."
        sleep 3
    done
    for file in "$ROOT/start_dual.sh" "$ROOT/m20_posture_service.py" \
        /opt/ros/noetic/setup.bash "$M20_ARM_PROJECT/devel/setup.bash" \
        "$M20_LEGACY_DIR/posture.token"; do
        [[ -s "$file" ]] || fail "Missing/empty dependency: $file"
    done
}

[[ $(id -un) == lw ]] || fail "Run inside a login session of mini PC user lw (do not use sudo)."
# Use the same trusted assignment file for manual startup and systemd startup.
# Keep its entries shell-compatible: NAME=value (quote values when needed).
if [[ -f "$M20_SYSTEM_ROOT/config/control.env" ]]; then
    set -a
    source "$M20_SYSTEM_ROOT/config/control.env"
    set +a
fi
M20_ARM_PROJECT="${M20_ARM_PROJECT:-$M20_SYSTEM_ROOT/arm/RML63}"
M20_LEGACY_DIR="${M20_LEGACY_DIR:-$M20_SYSTEM_ROOT/legacy/dog}"
M20_ARM_IFACE=${M20_ARM_IFACE:-enxec1ac31435e4}
[[ "$M20_ARM_IFACE" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$ ]] || fail "Invalid M20_ARM_IFACE"
case "${1:-help}" in
    ap)
        systemctl is-active --quiet m20-ap.service || sudo systemctl start m20-ap.service
        systemctl --user start --no-block m20-hotspot.service
        wait_ap
        ;;
    check) check ;;
    start)
        systemctl is-active --quiet m20-ap.service || sudo systemctl start m20-ap.service
        fragment=$(systemctl --user show "$UNIT" -p FragmentPath --value)
        [[ "$(readlink -f -- "$fragment")" == "$M20_SYSTEM_ROOT/services/user/$UNIT" ]] ||
            fail "Persistent AP unit not installed, or an old transient unit is loaded: $fragment"
        systemctl --user start --no-block m20-hotspot.service
        check
        systemctl --user start "$UNIT"
        systemctl --user --no-pager -l status "$UNIT"
        echo "Service started; verify device feedback in G20. No motion is automatically enabled."
        ;;
    stop)
        systemctl --user stop "$UNIT"
        echo "Control service stopped; M20-AP stays available."
        ;;
    status)
        systemctl --no-pager -l status m20-ap.service || true
        systemctl --user --no-pager -l status m20-hotspot.service "$UNIT" || true
        timeout 5 nmcli -f GENERAL.DEVICE,GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS device show "$AP_IFACE" || true
        ss -ltn 'sport = :5006'
        journalctl --user -u "$UNIT" -n 15 --no-pager
        ;;
    *) echo "Usage: bash start_ap_control.sh {ap|check|start|status|stop}"; exit 2 ;;
esac
