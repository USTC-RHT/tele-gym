#!/usr/bin/env bash
set -e
# Same-machine ROS with omni_ws. Robot UDP still uses the 192.168.1.0/24 NIC.
export ROS_MASTER_URI="${ROS_MASTER_URI:-http://127.0.0.1:11311}"
export ROS_IP="${ROS_IP:-127.0.0.1}"
exec bash "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/start.sh" \
  --confirm-empty --m20-demo --udp-ip 192.168.1.10 "$@"
