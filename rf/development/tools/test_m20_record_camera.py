import queue
import time
import unittest
from unittest import mock

from m20_record_camera import CameraHub, _Output, _encode, _thumbnail

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None


class CameraIsolationTests(unittest.TestCase):
    def setUp(self):
        self.hub = CameraHub('rtsp://example.invalid/head', 'serial')
        self.events = queue.Queue(2)
        self.out = _Output('wrist', self.events, self.hub.episode, self.hub.previews['wrist'])
        self.out.open({'serial': 'serial'})
        self.image = mock.Mock(shape=(480, 640))
        self.addCleanup(self.hub.close)

    def emit(self, seq):
        self.out.frame(None, 'wrist', seq, time.monotonic_ns(), self.image, {})

    def test_delayed_frames_keep_the_original_episode(self):
        self.hub.record('episode-A')
        with mock.patch('m20_record_camera._encode', return_value=b'jpeg'):
            self.emit(10)
            self.hub.record('episode-B')
            self.assertEqual(self.events.get()['type'], 'calibration')
            old = self.events.get()
            self.assertEqual((old['episode'], old['bytes']), ('episode-A', b'jpeg'))
            self.emit(11)
            self.assertEqual(self.events.get()['episode'], 'episode-B')

    def test_failed_calibration_delivery_retried_and_idle_not_encoded(self):
        for _ in range(2):
            self.events.put({'test': True})
        self.emit(1)
        self.assertEqual(self.out.dropped, 1)
        self.events.get()
        self.events.get()
        self.emit(2)
        calibration, frame = self.events.get(), self.events.get()
        self.assertEqual(calibration['generation'], frame['generation'])
        self.assertEqual(frame['dropped'], 1)
        self.assertIsNone(frame['bytes'])

    @unittest.skipUnless(np is not None, 'requires camera Python environment')
    def test_native_depth_round_trip_and_preview_size(self):
        z16 = np.array([[0, 350, 65535], [24, 1024, 45000]], dtype=np.uint16)
        png = _encode(cv2, 'depth', z16)
        restored = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
        np.testing.assert_array_equal(z16, restored)
        self.assertEqual(restored.dtype, z16.dtype)
        image = np.zeros((540, 960, 3), np.uint8)
        small = cv2.imdecode(np.frombuffer(_thumbnail(cv2, image), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(small.shape, (540, 960, 3))


if __name__ == '__main__':
    unittest.main()
