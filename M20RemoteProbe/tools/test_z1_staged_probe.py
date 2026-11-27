"""In-memory controller simulation. Never contacts or starts hardware."""
import contextlib
import io
import math
import struct
import types
import unittest
from unittest.mock import patch

import z1_staged_probe as probe


class Simulation:
    def __init__(self, inject_fault=False):
        self.now = 0.0
        self.q = [0.0203, 0.00141, 0.00892, -0.00796, 0.09218, 0.01404, 0.00094]
        self.baseline = list(self.q)
        self.target = list(self.q)
        self.state = 1
        self.commands = []
        self.inject_fault = inject_fault
        self.fault_at = None
        self.killed = False

    def recvfrom(self, size):
        self.now += 0.004
        self.q = [a + 0.25*(b-a) for a, b in zip(self.q, self.target)]
        fault = False
        if self.inject_fault and self.fault_at is None and self.q[1]-self.baseline[1] > probe.RAD:
            self.fault_at = self.now
            fault = True
        if self.fault_at is not None and self.now-self.fault_at > 0.3:
            raise SystemExit("simulation finished observing latched fault")
        data = b"\xfe\xff" + struct.pack("<i", self.state)
        for i, q in enumerate(self.q):
            data += struct.pack("<ffffbBBbBB", 0, 0, 0, q, 30,
                                1 if fault and i == 1 else 64, 0, 0, 0, 0)
        return data + bytes(48), probe.PEER

    def sendto(self, data, peer):
        assert peer == probe.PEER
        self.state, track = struct.unpack_from("<i?", data, 2)
        assert self.state in (1, 2)
        assert track == (self.state == 2)
        q = [struct.unpack_from("<5f", data, 7+i*20)[2] for i in range(7)]
        self.commands.append((self.now, self.state, q))
        if self.state == 2:
            self.target = q

    def bind(self, address):
        assert address == ("127.0.0.1", 8072)

    def settimeout(self, value):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def run(self):
        sim = self

        class Event:
            def wait(self, seconds):
                sim.now += seconds
                return False
            def is_set(self):
                return False
            def set(self):
                pass

        process = types.SimpleNamespace(
            pid=123, stdout=[], poll=lambda: 0 if self.killed else None,
            wait=lambda **kw: 0)
        config = types.SimpleNamespace(getroot=lambda: types.SimpleNamespace(
            findtext=lambda _: "192.168.123.110"))
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(probe.socket, "socket", return_value=self))
            stack.enter_context(patch.object(probe.time, "monotonic", side_effect=lambda: self.now))
            stack.enter_context(patch.object(probe.threading, "Event", Event))
            stack.enter_context(patch.object(probe.threading, "Thread"))
            stack.enter_context(patch.object(probe.signal, "signal"))
            stack.enter_context(patch.object(probe.ET, "parse", return_value=config))
            stack.enter_context(patch.object(probe.subprocess, "run",
                                            return_value=types.SimpleNamespace(returncode=1)))
            stack.enter_context(patch.object(probe.subprocess, "Popen", return_value=process))
            stack.enter_context(patch.object(probe.os, "killpg",
                                            side_effect=lambda *args: setattr(self, "killed", True)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            probe.execute()


class StagedTest(unittest.TestCase):
    def tearDown(self):
        probe.configure_travel(5)

    def test_10_degree_normal_and_fault_sequences(self):
        probe.configure_travel(10)
        self.test_offline_profile()
        self.test_full_normal_sequence()
        self.test_fault_latches_without_return_or_passive()

    def test_disallowed_amplitude(self):
        for degrees in (-1, 0, 6, 15, 86, float("nan")):
            with self.assertRaises(ValueError):
                probe.configure_travel(degrees)

    def test_offline_profile(self):
        with contextlib.redirect_stdout(io.StringIO()):
            probe.offline_test()

    def test_full_normal_sequence(self):
        sim = Simulation()
        sim.run()
        self.assertTrue(sim.killed)
        self.assertEqual(sim.state, 1)
        self.assertLess(max(abs(a-b) for a, b in zip(sim.q, sim.baseline)), probe.RAD)
        motion = [(t, q) for t, state, q in sim.commands if state == 2]
        self.assertAlmostEqual(max(q[1]-sim.baseline[1] for _, q in motion),
                               probe.MAX_TRAVEL, places=6)
        for (t0, q0), (t1, q1) in zip(motion, motion[1:]):
            self.assertLessEqual(max(abs(a-b) for a, b in zip(q1, q0))/(t1-t0),
                                 probe.SPEED+1e-5)
        for _, q in motion:
            for i in (0, 4, 5, 6):
                self.assertAlmostEqual(q[i], sim.baseline[i], places=7)

    def test_fault_latches_without_return_or_passive(self):
        sim = Simulation(inject_fault=True)
        with self.assertRaises(SystemExit):
            sim.run()
        self.assertFalse(sim.killed)
        after = [(state, q) for t, state, q in sim.commands if t > sim.fault_at]
        self.assertTrue(after)
        self.assertTrue(all(state == 2 for state, _ in after))
        self.assertTrue(all(q == after[0][1] for _, q in after))


if __name__ == "__main__":
    unittest.main()
