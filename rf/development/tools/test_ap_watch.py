"""Exercise hotspot recovery decisions with command stubs; no host networking."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ApWatchTests(unittest.TestCase):
    def run_once(self, state):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = (Path(__file__).resolve().parents[1] / 'deploy/ap/m20-ap-watch.sh').read_text()
            script = root / 'watch.sh'
            script.write_text(source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                'export PATH="'+tmp+':/usr/bin:/bin"'))
            stubs = {
                'timeout': '#!/bin/sh\nshift\nexec "$@"\n',
                'sleep': '#!/bin/sh\nkill -TERM "$PPID"\n',
                'nmcli': '''#!/bin/sh
case "$*" in
  *'device show'*)
    [ "$AP_TEST_STATE" = timeout ] && exit 124
    echo "GENERAL.STATE:$AP_TEST_STATE (state)"
    echo "GENERAL.CONNECTION:M20-Hotspot"
    echo 'IP4.ADDRESS[1]:192.168.11.1/24'
    ;;
  *) echo "$*" >> "$AP_TEST_ACTIONS" ;;
esac
'''}
            for name, body in stubs.items():
                p = root / name
                p.write_text(body)
                p.chmod(0o755)
            actions = root / 'actions'
            env = dict(os.environ, AP_TEST_STATE=str(state), AP_TEST_ACTIONS=str(actions))
            result = subprocess.run(['/bin/bash', str(script)], env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
            self.assertEqual(result.returncode, -15, result.stderr.decode())
            return actions.read_text() if actions.exists() else ''

    def test_query_timeout_cannot_restart_healthy_hotspot(self):
        self.assertEqual(self.run_once('timeout'), '')

    def test_connected_or_activating_hotspot_is_never_reactivated(self):
        for state in (100, 40, 50, 60, 70):
            with self.subTest(state=state):
                self.assertEqual(self.run_once(state), '')

    def test_explicit_disconnection_can_activate_only_dedicated_ap(self):
        self.assertIn('connection up M20-Hotspot ifname wlxea4e06b0b1fe', self.run_once(30))


if __name__ == '__main__':
    unittest.main()
