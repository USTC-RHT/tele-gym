import fcntl
import os
from pathlib import Path
import tempfile
import unittest

from m20_control_lease import controller_lease


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_cwd = os.getcwd()
        os.chdir(str(self.root))
        self.global_path = str(self.root/"global.lock")

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.temp.cleanup()

    def test_independent_deployment_folders_cannot_control_together(self):
        other = self.root/"other"
        other.mkdir()
        with controller_lease(global_path=self.global_path):
            os.chdir(str(other))
            with self.assertRaises(RuntimeError):
                with controller_lease(global_path=self.global_path):
                    self.fail("second controller obtained the global lease")

    def test_legacy_program_lock_is_respected(self):
        legacy = self.root/"legacy.lock"
        with open(legacy, "a") as old:
            fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(RuntimeError):
                with controller_lease([str(legacy)], global_path=self.global_path):
                    self.fail("legacy process was not excluded")
        # Acquisition failure must release the other leases too.
        with controller_lease([str(legacy)], global_path=self.global_path):
            pass

    def test_aliases_of_same_lock_do_not_self_deadlock(self):
        with controller_lease([str(self.root/".m20_posture_test.lock")], global_path=self.global_path):
            pass


if __name__ == "__main__":
    unittest.main()
