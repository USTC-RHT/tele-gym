import json
import socket
import tempfile
import unittest
from pathlib import Path

import m20_record_events as rec
from realman_command_gate import ArmCommandGate
from realman_state import ArmFeedback


class TestEvents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "events.sock")
        self.rx = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(self.rx.close)
        self.rx.bind(path)
        self.rx.settimeout(1.)
        rec.start(path)
        self.addCleanup(rec.close)

    def event(self, kind):
        while True:
            event = json.loads(self.rx.recv(65536))
            if event["kind"] != "heartbeat":
                self.assertEqual(event["kind"], kind)
                return event

    def test_partial_write_cannot_be_a_motion_label(self):
        for count in (None, 2):
            gate = ArmCommandGate(calibration_verified=True)
            gate.connected = True
            gate.receive_feedback(ArmFeedback(10., (0.,)*6, (True,)*6, (0,)*6, (0,)))
            gate.submit((.01,0.,0.,0.,0.,0.),10.15,10.)
            job = gate.plan_job(10.)
            gate.accept_plan(job,(.001,)*6,10.001)
            sent = gate.transmit(10.002, lambda f: len(f) if count is None else count, observe_wire=True)
            self.assertEqual(sent, "motion" if count is None else None)
            event = self.event("arm_sent" if count is None else "arm_failed")
            self.assertEqual(event["data"]["joint_mdeg"], [57]*6)

    def test_fields_are_whitelisted(self):
        secret = "fake-transport-secret"
        rec.input_event(dict(token=secret, session=secret, ticket=secret, valid=True, axes=[0]*4,
                             pressed=["CAMERA",secret], request={"action":"stand","ticket":secret}))
        event = self.event("input")
        self.assertNotIn(secret, json.dumps(event))
        self.assertEqual(event["data"]["keys"], ["CAMERA"])
