import json
import unittest

from udp_probe_receiver import decode_packet


class DecodeTests(unittest.TestCase):
    def packet(self, **changes):
        value = dict(type="g20_probe_v1", session="test", seq=1, valid=True,
                     axes=dict(lx=0, ly=1, rx=-1, ry=0.25),
                     pressed=["L1"], channels=[1500] * 16)
        value.update(changes)
        return json.dumps(value).encode()

    def test_valid(self):
        self.assertEqual(decode_packet(self.packet())["axes"]["ly"], 1)

    def test_invalid_heartbeat_needs_no_channels(self):
        self.assertFalse(decode_packet(self.packet(valid=False, channels=None, axes=None))["valid"])

    def test_reject_bad_packets(self):
        for data in (b"[]", b"not json", b"\xff",
                     self.packet(type="move"), self.packet(seq=True),
                     self.packet(valid="true"), self.packet(channels=[]),
                     self.packet(axes=dict(lx=float("nan"), ly=0, rx=0, ry=0)),
                     self.packet(axes=dict(lx=2, ly=0, rx=0, ry=0)),
                     self.packet(pressed=123)):
            with self.subTest(data=data):
                with self.assertRaises((ValueError, UnicodeError)):
                    decode_packet(data)


if __name__ == "__main__":
    unittest.main()
