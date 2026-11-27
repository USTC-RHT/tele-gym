#!/usr/bin/env bash
# Own only m20ap0. Leave wlo1, its MCC connection, and robot Ethernet intact.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
ap=m20ap0
host_pid=
dhcp_pid=
cleanup() {
    trap - EXIT TERM INT
    [[ -z "$host_pid" ]] || kill "$host_pid" 2>/dev/null || true
    [[ -z "$dhcp_pid" ]] || kill "$dhcp_pid" 2>/dev/null || true
    # systemd also terminates remaining children in this service's cgroup.
    timeout 5 iw dev "$ap" del 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 0' TERM INT
for ((i=0; i<45; i++)); do
    [[ ! -e /sys/class/net/wlo1/phy80211 ]] || break
    sleep 1
done
[[ -e /sys/class/net/wlo1/phy80211 ]] || { echo 'Internal Wi-Fi missing'; exit 1; }
# Never steal an unexpected interface from another network service.
[[ ! -e /sys/class/net/$ap ]] || { echo 'm20ap0 already exists; stop the old AP first'; trap - EXIT; exit 1; }
iw dev wlo1 interface add "$ap" type __ap
timeout 8 nmcli device set "$ap" managed no
ip address add 192.168.11.1/24 dev "$ap"
mkdir -p /run/m20-ap
hostapd /etc/m20-ap/hostapd.conf &
host_pid=$!
ready=0
for ((i=0; i<30; i++)); do
    kill -0 "$host_pid" 2>/dev/null || { wait "$host_pid"; exit 1; }
    if timeout 2 hostapd_cli -p /run/m20-hostapd -i "$ap" status 2>/dev/null | grep -Fxq 'state=ENABLED'; then
        ready=1
        break
    fi
    sleep 1
done
(( ready == 1 )) || { echo 'AP did not become enabled'; exit 1; }
dnsmasq --keep-in-foreground --conf-file=/etc/m20-ap/dnsmasq.conf &
dhcp_pid=$!
sleep 1
kill -0 "$dhcp_pid"
systemd-notify --ready --status='M20-AP ready on m20ap0 / 192.168.11.1; wlo1 retained for MCC'
echo 'M20-AP READY (internal Wi-Fi, 2.4 GHz, channel 6)'
# Any daemon exit is a service failure, including an unexpected clean exit.
wait -n || true
exit 1
