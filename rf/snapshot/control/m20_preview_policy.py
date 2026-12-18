"""Bound display traffic without changing acquisition or raw training frames."""
import threading
import time

MAX_JPEG_BYTES = 32 * 1024
# Permit one frame from each camera in a short burst, rather than triggering
# a 429 backoff when two valid frames happen to be requested close together.
BURST_BYTES = 2 * MAX_JPEG_BYTES
# Permit the restored main-view target (8 fps) plus a 2 fps PiP without removing
# the shared payload cap or per-frame cap. Client pressure still lowers
# previews, and the user's master display switch cancels both image streams.
BYTES_PER_SECOND = 256 * 1024


class PreviewBudget:
    """One shared token bucket for both cameras and all preview HTTP clients."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.updated = clock()
        self.tokens = float(BURST_BYTES)
        self.sent_bytes = self.sent_frames = self.throttled = 0

    def allow(self, size):
        with self.lock:
            now = self.clock()
            self.tokens = min(float(BURST_BYTES), self.tokens + max(0., now-self.updated)*BYTES_PER_SECOND)
            self.updated = now
            if type(size) is not int or not 0 < size <= MAX_JPEG_BYTES or size > self.tokens:
                self.throttled += 1
                return False
            self.tokens -= size
            self.sent_frames += 1
            self.sent_bytes += size
            return True

    def snapshot(self):
        with self.lock:
            return dict(bytes_per_second=BYTES_PER_SECOND, max_frame_bytes=MAX_JPEG_BYTES, burst_bytes=BURST_BYTES,
                        sent_bytes=self.sent_bytes, sent_frames=self.sent_frames, throttled=self.throttled)
