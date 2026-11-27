#!/usr/bin/env bash
# Only act on a confirmed disconnected AP. Query timeout is NOT disconnection.
set -u
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
AP_IFACE=wlxea4e06b0b1fe
AP_PROFILE=M20-Hotspot
announced=0
while true; do
    if ! report=$(timeout 6 nmcli -t -f GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS device show "$AP_IFACE" 2>/dev/null); then
        echo 'Waiting for USB AP / NetworkManager state; no reactivation on query failure'
        sleep 5
        continue
    fi
    state=$(sed -n 's/^GENERAL.STATE:\([0-9]*\).*/\1/p' <<< "$report")
    case "$state" in
        100)
            if grep -Fxq 'GENERAL.CONNECTION:M20-Hotspot' <<< "$report" &&
               grep -Eq '^IP4.ADDRESS\[[0-9]+\]:192\.168\.11\.1/24$' <<< "$report"; then
                if (( announced == 0 )); then
                    echo 'M20-AP ready: 192.168.11.1/24'
                    announced=1
                fi
            fi
            ;;
        30|120)
            announced=0
            echo 'AP confirmed disconnected; activating saved M20-Hotspot profile'
            timeout 35 nmcli --wait 30 connection up "$AP_PROFILE" ifname "$AP_IFACE" || true
            ;;
        *)
            # Initializing, activating, or unavailable: wait, do not interrupt.
            announced=0
            ;;
    esac
    sleep 5
done
