#!/usr/bin/env python3
"""Create hostapd credentials from a hidden prompt; never print the secret."""
import argparse
import getpass
import hashlib
import os
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
password=getpass.getpass('M20-AP password (8-63 ASCII characters): ')
if not 8<=len(password)<=63 or not password.isascii() or any(ord(c)<32 or ord(c)>126 for c in password):
    parser.error('Use 8-63 printable ASCII characters.')
if password != getpass.getpass('Repeat password: '):parser.error('Passwords differ.')
repo=Path(__file__).resolve().parents[1]
template=(repo/'minipc/system/etc/m20-ap/hostapd.conf.example').read_text()
psk=hashlib.pbkdf2_hmac('sha1',password.encode(),b'M20-AP',4096,32).hex()
lines=[line for line in template.splitlines() if not line.startswith(('wpa_psk=','wpa_passphrase='))]
text='\n'.join(lines)+'\nwpa_psk='+psk+'\n'
if '<REQUIRED_PRIVATE_VALUE>' in text:parser.error('An unresolved template value remains.')
os.umask(0o077)
# O_EXCL avoids overwriting an existing installation or following a symlink.
fd=os.open(str(args.output),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,'w') as f:f.write(text)
print('Private hostapd file written:',args.output)
