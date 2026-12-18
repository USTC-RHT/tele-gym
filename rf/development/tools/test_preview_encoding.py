"""Real OpenCV checks: display caps cannot resize/quantize recorded RGB-D."""
import unittest
import cv2
import numpy as np
from m20_record_camera import _encode, _thumbnail
from m20_preview_policy import MAX_JPEG_BYTES


class PreviewEncodingTests(unittest.TestCase):
    def test_textured_frame_fits_display_budget_without_changing_source(self):
        source = np.random.default_rng(123).integers(0,256,(1080,1920,3),dtype=np.uint8)
        before = source.copy()
        display = _thumbnail(cv2, source)
        self.assertIsNotNone(display)
        self.assertLessEqual(len(display), MAX_JPEG_BYTES)
        decoded = cv2.imdecode(np.frombuffer(display,dtype=np.uint8),cv2.IMREAD_COLOR)
        self.assertLessEqual(decoded.shape[1],640)
        np.testing.assert_array_equal(source,before)
        raw = _encode(cv2,'wrist',source)
        expected = cv2.imencode('.jpg',source,[cv2.IMWRITE_JPEG_QUALITY,95])[1].tobytes()
        self.assertEqual(raw,expected)
        raw_image = cv2.imdecode(np.frombuffer(raw,dtype=np.uint8),cv2.IMREAD_COLOR)
        self.assertEqual(raw_image.shape,source.shape)

    def test_native_depth_values_are_preserved(self):
        depth = np.array([[0,1,1000,65535],[123,456,789,4096]],dtype=np.uint16)
        encoded = _encode(cv2,'depth',depth)
        decoded = cv2.imdecode(np.frombuffer(encoded,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
        np.testing.assert_array_equal(decoded,depth)


if __name__ == '__main__': unittest.main()
