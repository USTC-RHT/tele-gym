#!/usr/bin/env bash
# User service readiness dependency. Network changes belong to m20-ap.service.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
iface=m20ap0
trap 'exit 0' TERM INT
echo 'Waiting for M20-AP; control will start only after its address is ready'
while true; do
    if systemctl is-active --quiet m20-ap.service &&
       ip -4 -o address show dev "$iface" 2>/dev/null | grep -Fq 'inet 192.168.11.1/24 '; then
        echo 'M20-AP ready; releasing control-service startup dependency'
        exit 0
    fi
    sleep 3
done
