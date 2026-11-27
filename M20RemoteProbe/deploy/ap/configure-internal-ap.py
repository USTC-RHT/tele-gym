#!/usr/bin/env python3
"""Create root-only hostapd config, retaining the saved M20 hotspot password."""
import hashlib
import os
from pathlib import Path
import subprocess

if os.geteuid() != 0:
    raise SystemExit("Run with sudo on the mini PC")
secret = subprocess.check_output(
    ["nmcli", "--show-secrets", "-g", "802-11-wireless-security.psk",
     "connection", "show", "M20-Hotspot"], text=True, timeout=10).strip()
if len(secret) == 64 and all(c in "0123456789abcdefABCDEF" for c in secret):
    psk = secret
elif 8 <= len(secret) <= 63:
    psk = hashlib.pbkdf2_hmac("sha1", secret.encode(), b"M20-AP", 4096, 32).hex()
else:
    raise SystemExit("Saved hotspot password missing or invalid; no config written")
os.umask(0o077)
root = Path("/etc/m20-ap")
root.mkdir(mode=0o700, exist_ok=True)
config = root / "hostapd.conf"
config.write_text("""interface=m20ap0
driver=nl80211
ctrl_interface=/run/m20-hostapd
ssid=M20-AP
hw_mode=g
channel=6
ieee80211n=1
wmm_enabled=1
auth_algs=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
""" + "wpa_psk=" + psk + "\n")
config.chmod(0o600)
print("Installed root-only /etc/m20-ap/hostapd.conf; original SSID/password retained")
