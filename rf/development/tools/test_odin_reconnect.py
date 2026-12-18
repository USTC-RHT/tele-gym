"""Odin lifecycle regression tests; no USB, SDK, or robot I/O."""
import collections
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import m20_record_odin as odin


class BridgeDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.process = SimpleNamespace(stdout=Mock(), stderr=Mock())
        self.process.stdout.fileno.return_value = 10
        self.process.stderr.fileno.return_value = 11
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.selector = Mock()
        self.selector.__enter__ = Mock(return_value=self.selector)
        self.selector.__exit__ = Mock(return_value=False)

    def key(self, kind):
        pipe = self.process.stdout if kind == 'data' else self.process.stderr
        return SimpleNamespace(fileobj=pipe, data=kind), 1

    def run_packets(self, reads, selected, clocks):
        pending = {fd: collections.deque(items) for fd, items in reads.items()}

        def read(fd, size):
            item = pending[fd].popleft()
            if isinstance(item, Exception):
                raise item
            return item

        self.selector.select.side_effect = selected
        with patch.object(odin.selectors, 'DefaultSelector', return_value=self.selector), \
                patch.object(odin.os, 'set_blocking', create=True), patch.object(odin.os, 'read', side_effect=read), \
                patch.object(odin.time, 'monotonic', side_effect=clocks):
            return list(odin._packets(self.process, self.stop))

    def test_stdout_eof_before_stderr_event_keeps_actual_failure(self):
        with self.assertRaisesRegex(RuntimeError, 'Expected serial not discovered'):
            self.run_packets({10: [b''], 11: [b'odin_capture: Expected serial not discovered\n', b'']},
                             [[self.key('data'), self.key('log')]], [0, 0])

    def test_timeout_includes_sdk_failure_not_just_generic_deadline(self):
        with self.assertRaisesRegex(TimeoutError, 'cannot init libusb'):
            self.run_packets({11: [b'xfer_init: cannot init libusb\n', BlockingIOError()]},
                             [[self.key('log')]], [0, 0, 16])

    def test_partial_frame_failure_also_retains_disconnect_diagnostic(self):
        with self.assertRaisesRegex(RuntimeError, 'inside a frame: USB disconnected'):
            self.run_packets({10: [b'\x00\x00', b''], 11: [b'USB disconnected', b'']},
                             [[self.key('data')], [self.key('data')]], [0, 0, 0])

    def test_nonblocking_read_race_does_not_restart_camera(self):
        with self.assertRaisesRegex(RuntimeError, 'later failure'):
            self.run_packets({10: [BlockingIOError(), b''], 11: [b'later failure', b'']},
                             [[self.key('data')], [self.key('data')]], [0, 0, 0])

    def test_diagnostics_drain_is_bounded_even_with_noisy_sdk(self):
        logs = collections.deque(maxlen=32)
        with patch.object(odin.os, 'read', return_value=b'x' * 65536) as reader:
            diagnostic = odin._drain_diagnostics(self.process, logs)
        self.assertEqual(reader.call_count, 16)
        self.assertEqual(len(diagnostic), 4096)

    def test_diagnostics_drain_does_not_wait_for_stalled_sdk(self):
        with patch.object(odin.os, 'read', side_effect=BlockingIOError()) as reader:
            diagnostic = odin._drain_diagnostics(self.process, [b'last known failure'])
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(diagnostic, 'last known failure')


if __name__ == '__main__':
    unittest.main()
