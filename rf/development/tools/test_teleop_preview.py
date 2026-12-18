import json
import unittest

from teleop_preview import Preview


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.preview = Preview()
        self.seq = 0
        self.now = 10.
        self.peer = ("192.168.50.2", 12345)

    def send(self, buttons=(), ly=0., session="test", age=0, valid=True):
        self.seq += 1
        self.now += .05
        data = json.dumps(dict(
            type="g20_probe_v1", session=session, seq=self.seq, valid=valid,
            axes=dict(lx=0., ly=ly, rx=0., ry=0.), pressed=list(buttons),
            channels=[1500]*16, sample_age_ms=age)).encode()
        return self.preview.receive(data, self.peer, self.now)

    def activate(self):
        self.send()
        self.send(("L1",))
        return self.send(("R1",), ly=1.)

    def test_translation_and_release(self):
        output = self.activate()
        self.assertEqual(output.state, "ACTIVE")
        self.assertEqual(output.arm_twist_base[3], .005)
        self.assertTrue(output.simulation_only)
        self.assertEqual(self.send().arm_twist_base, (0.,)*6)

    def test_requires_neutral_to_claim_session(self):
        self.assertIsNone(self.send(("R1",), ly=1))
        self.assertIsNone(self.preview.identity)
        self.send()
        self.assertIsNotNone(self.preview.identity)

    def test_timeout_and_held_enable_no_resume(self):
        self.activate()
        self.now += .4
        self.assertEqual(self.preview.tick(self.now).state, "DISARMED")
        self.assertEqual(self.send(("R1",), ly=1).arm_twist_base, (0.,)*6)
        self.send()
        self.assertEqual(self.send(("R1",), ly=1).state, "ACTIVE")

    def test_other_session_cannot_refresh(self):
        self.activate()
        for _ in range(10):
            output = self.send(("R1",), ly=1, session="other")
        self.assertEqual(output.state, "DISARMED")
        self.assertEqual(self.preview.supervisor.session, "test")

    def test_stop_stays_zero_while_held(self):
        self.activate()
        for _ in range(3):
            output = self.send(("STOP", "R1"), ly=1)
            self.assertEqual(output.state, "DISARMED")
            self.assertEqual(output.arm_twist_base, (0.,)*6)

    def test_stale_and_invalid_samples_stop(self):
        self.activate()
        self.assertEqual(self.send(("R1",), ly=1, age=201).state, "DISARMED")
        self.send()
        self.assertEqual(self.send(valid=False).state, "DISARMED")

    def test_home_has_no_route(self):
        self.send()
        self.send(("L1",))
        output = self.send(("R1", "HOME"))
        self.assertIn("no approved", output.reason)
        self.assertIsNone(output.joint_target)

    def test_conflicting_modes_cancel(self):
        self.activate()
        self.assertEqual(self.send(("L1", "L2", "R1")).state, "DISARMED")

    def test_malformed_packets_do_not_refresh(self):
        self.activate()
        self.now += .4
        output = self.preview.receive(b"bad json", self.peer, self.now)
        self.assertEqual(output.state, "DISARMED")

    def test_duplicate_cannot_refresh(self):
        self.activate()
        for _ in range(10):
            self.seq -= 1
            output = self.send(("R1",), ly=1)
        self.assertEqual(output.state, "DISARMED")


if __name__ == "__main__":
    unittest.main()
