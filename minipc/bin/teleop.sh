#!/usr/bin/env bash
# Unified mini PC service entry. Starting services never enables motion.
set -euo pipefail
M20_SYSTEM_ROOT="${M20_SYSTEM_ROOT:-/home/lw/M20_TELEOP_SYSTEM}"
case "${1:-status}" in
    start)
        bash "$M20_SYSTEM_ROOT/control/start_ap_control.sh" start
        systemctl --user start m20-record.service
        systemctl --user --no-pager -l status m20-record.service
        ;;
    status)
        bash "$M20_SYSTEM_ROOT/control/start_ap_control.sh" status
        systemctl --user --no-pager -l status m20-record.service || true
        df -h "$M20_SYSTEM_ROOT/data"
        ;;
    stop)
        systemctl --user stop m20-dual-live.service m20-record.service
        echo 'Control and recording stopped; M20-AP stays available.'
        ;;
    *) echo 'Usage: teleop.sh {start|status|stop}' >&2; exit 2 ;;
esac
