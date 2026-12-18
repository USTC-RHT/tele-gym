"""No device I/O: identity, ownership, retry budgets, and bridge cleanup order."""
from contextlib import ExitStack
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import m20_odin_usb_recovery as recovery
import m20_record_odin as odin


DISCOVERY_ERROR = RuntimeError('Odin capture bridge stopped: odin_capture: Expected serial not discovered')


class RecoveryPolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = recovery.RecoveryPolicy()
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False
        self.reset = Mock(return_value='reset')
        self.now = 100.0
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, M20_ODIN_USB_SERIAL=recovery.USB_SERIAL))
        self.stack.enter_context(patch.object(recovery.time, 'monotonic', side_effect=lambda: self.now))
        self.stack.enter_context(patch.object(recovery, 'print', create=True))

    def fail(self, error=DISCOVERY_ERROR, serial=recovery.SDK_SERIAL):
        return self.policy.failed(error, serial, self.stop, self.reset)

    def fail_twice(self):
        self.fail()
        return self.fail()

    def test_two_consecutive_explicit_discovery_failures_are_required(self):
        self.assertIsNone(self.fail())
        self.reset.assert_not_called()
        self.assertEqual(self.fail(), 'reset')
        self.stop.wait.assert_called_once_with(2.0)
        self.assertEqual(self.reset.call_count, 1)

    def test_different_failure_breaks_discovery_streak(self):
        self.fail()
        self.fail(TimeoutError('frame timeout'))
        self.fail()
        self.reset.assert_not_called()

    def test_no_reset_for_invalid_frames_or_generic_sdk_failures(self):
        for error in (ValueError('invalid dimensions'), RuntimeError('already streaming'),
                      RuntimeError('LIBUSB_ERROR_BUSY'), RuntimeError('Expected serial not discovered')):
            for _ in range(4):
                self.fail(error)
        self.reset.assert_not_called()

    def test_configuration_must_bind_both_exact_serials(self):
        for usb_serial, sdk_serial in (('', recovery.SDK_SERIAL), ('another-usb', recovery.SDK_SERIAL),
                                       (recovery.USB_SERIAL, 'another-camera')):
            with patch.dict(os.environ, M20_ODIN_USB_SERIAL=usb_serial):
                for _ in range(3):
                    self.fail(serial=sdk_serial)
        self.reset.assert_not_called()

    def test_cooldown_and_rolling_window_survive_bridge_failures(self):
        self.fail_twice()
        self.now = 159.999
        for _ in range(4):
            self.fail()
        self.assertEqual(self.reset.call_count, 1)
        self.now = 160.0
        self.fail()
        self.assertEqual(self.reset.call_count, 2)
        self.now = 219.999
        for _ in range(20):
            self.fail()
        self.assertEqual(self.reset.call_count, 2)
        self.now = 220
        self.fail()
        self.assertEqual(self.reset.call_count, 3)
        self.assertEqual(list(self.policy.recent_attempts), [160.0, 220.0])

    def test_failed_busy_attempt_consumes_budget_and_cooldown(self):
        self.reset.side_effect = OSError(errno.EBUSY, 'claimed by another process')
        self.assertIn('skipped', self.fail_twice())
        self.fail_twice()
        self.assertEqual(self.reset.call_count, 1)
        self.now += 60
        self.fail_twice()
        self.assertEqual(self.policy.attempts, 2)

    def test_healthy_rgbd_replenishes_episode_but_preserves_global_cooldown(self):
        self.fail_twice()
        self.policy.healthy_rgbd()
        self.fail_twice()
        self.assertEqual(self.reset.call_count, 1)
        self.now += 60
        self.fail()
        self.assertEqual(self.reset.call_count, 2)
        self.assertEqual(self.policy.attempts, 1)

    def test_stop_before_or_during_backoff_never_resets(self):
        self.stop.is_set.return_value = True
        self.fail_twice()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = True
        self.assertEqual(self.fail(), 'cancelled')
        self.reset.assert_not_called()
        self.assertEqual(self.policy.attempts, 0)

    def test_cooldown_starts_when_attempt_finishes(self):
        def delayed_reset(stop):
            self.now = 110
            return 'reset'
        self.reset.side_effect = delayed_reset
        self.fail_twice()
        self.now = 169.9
        self.fail_twice()
        self.assertEqual(self.reset.call_count, 1)

    def test_minutes_without_camera_power_do_not_permanently_disable_recovery(self):
        times = []
        self.reset.side_effect = lambda stop: times.append(self.now) or 'reset'
        for second in range(0, 601, 10):
            self.now = 100 + second
            self.fail()
        self.assertGreater(len(times), 2)
        self.assertTrue(all(b-a >= 60 for a, b in zip(times, times[1:])))
        for end in times:
            self.assertLessEqual(sum(end-120 < t <= end for t in times), 2)
        self.policy.healthy_rgbd()
        self.assertEqual(self.policy.discovery_failures, 0)

    def test_disconnected_usb_is_waited_for_without_spending_reset_budget(self):
        self.reset.side_effect = recovery.DeviceAbsent('removed')
        self.assertEqual(self.fail_twice(), 'waiting_for_usb')
        self.assertEqual(self.policy.attempts, 0)
        self.assertEqual(list(self.policy.recent_attempts), [])

    def test_rate_limit_is_logged_as_temporary_throttling(self):
        self.fail_twice()
        self.fail_twice()
        self.assertIn('throttled', recovery.print.call_args.args[0])


class UsbIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = patch.object(recovery, 'USB_ROOT', self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def device(self, name='2-4.3', **changes):
        values = dict(idVendor='2207', idProduct='0019', serial=recovery.USB_SERIAL,
                      bNumConfigurations='1', bNumInterfaces='1', bConfigurationValue='1',
                      busnum='2', devnum='7')
        values.update(changes)
        p = self.root / name
        p.mkdir()
        for key, value in values.items():
            (p / key).write_text(value)
        return p

    def test_exact_device_is_found_without_touching_other_rockchip_device(self):
        self.device('1-2', idProduct='0000', serial='dog-seeker')
        p = self.device()
        identity = recovery._find_device()
        self.assertEqual(identity.sysfs, p.resolve())
        self.assertEqual(str(identity.node).replace('\\', '/'), '/dev/bus/usb/002/007')

    def test_missing_mismatched_and_duplicate_serials_are_refused(self):
        with self.assertRaises(RuntimeError):
            recovery._find_device()
        self.device('wrong', serial='other')
        with self.assertRaises(RuntimeError):
            recovery._find_device()
        self.device('one')
        self.device('two')
        with self.assertRaises(RuntimeError):
            recovery._find_device()

    def test_changed_composite_layout_or_configuration_is_refused(self):
        for key, value in (('bNumInterfaces', '2'), ('bConfigurationValue', '0'),
                           ('bNumConfigurations', '2'), ('busnum', '0'), ('devnum', '128')):
            with self.subTest(field=key):
                p = self.device(key, **{key: value})
                with self.assertRaises(RuntimeError):
                    recovery._identity(p)

    def test_reenumerated_node_or_usb_identity_is_not_reused(self):
        p = self.device()
        identity = recovery._find_device()
        (p / 'devnum').write_text('8')
        with self.assertRaisesRegex(RuntimeError, 'identity changed'):
            recovery._verify_open_identity(identity, 42)

    def test_opened_fd_must_still_match_the_device_node(self):
        identity = recovery.DeviceIdentity(Path('/sys/fake-odin'), 2, 7)
        opened = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=10, st_ino=1)
        replaced = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=10, st_ino=2)
        with patch.object(recovery, '_identity', return_value=identity), \
                patch.object(Path, 'stat', return_value=replaced), \
                patch.object(os, 'fstat', return_value=opened), \
                patch.object(os, 'major', return_value=189, create=True):
            with self.assertRaisesRegex(RuntimeError, 'node changed'):
                recovery._verify_open_identity(identity, 42)


class UsbResetTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.identity = recovery.DeviceIdentity(Path('/sys/fake-odin'), 2, 7)
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.fcntl = SimpleNamespace(flock=Mock(), ioctl=Mock(), LOCK_EX=2, LOCK_NB=4)
        self.stack.enter_context(patch.dict(sys.modules, fcntl=self.fcntl))
        self.stack.enter_context(patch.object(recovery, '_find_device', return_value=self.identity))
        self.owners = self.stack.enter_context(patch.object(recovery, '_visible_owners', return_value=[]))
        self.verify = self.stack.enter_context(patch.object(recovery, '_verify_open_identity'))
        self.open = self.stack.enter_context(patch.object(os, 'open', return_value=42))
        self.close = self.stack.enter_context(patch.object(os, 'close'))
        for name in ('O_CLOEXEC', 'O_NOFOLLOW'):
            self.stack.enter_context(patch.object(os, name, 0, create=True))

    def reset(self):
        return recovery.reset_commissioned_device(self.stop)

    def test_claim_precedes_reset_and_interface_is_released(self):
        self.assertEqual(self.reset(), 'reset')
        self.assertEqual([c.args[1] for c in self.fcntl.ioctl.call_args_list],
                         [recovery.CLAIM_INTERFACE, recovery.RESET, recovery.RELEASE_INTERFACE])
        self.assertEqual(self.verify.call_count, 2)
        self.close.assert_called_once_with(42)

    def test_busy_interface_never_resets_or_detaches_another_owner(self):
        self.fcntl.ioctl.side_effect = OSError(errno.EBUSY, 'busy')
        with self.assertRaises(OSError):
            self.reset()
        self.assertEqual([c.args[1] for c in self.fcntl.ioctl.call_args_list], [recovery.CLAIM_INTERFACE])
        self.close.assert_called_once_with(42)

    def test_existing_visible_owner_blocks_before_open(self):
        self.owners.return_value = [1234]
        with self.assertRaisesRegex(RuntimeError, 'owner'):
            self.reset()
        self.open.assert_not_called()
        self.fcntl.ioctl.assert_not_called()

    def test_owner_appearing_after_claim_blocks_reset(self):
        self.owners.side_effect = [[], [1234]]
        with self.assertRaisesRegex(RuntimeError, 'owner'):
            self.reset()
        self.assertEqual([c.args[1] for c in self.fcntl.ioctl.call_args_list],
                         [recovery.CLAIM_INTERFACE, recovery.RELEASE_INTERFACE])

    def test_identity_change_after_claim_releases_without_reset(self):
        self.verify.side_effect = [None, RuntimeError('identity changed')]
        with self.assertRaises(RuntimeError):
            self.reset()
        self.assertEqual([c.args[1] for c in self.fcntl.ioctl.call_args_list],
                         [recovery.CLAIM_INTERFACE, recovery.RELEASE_INTERFACE])

    def test_stop_after_claim_releases_without_reset(self):
        self.stop.is_set.side_effect = [False, False, True]
        self.assertEqual(self.reset(), 'cancelled')
        self.assertEqual([c.args[1] for c in self.fcntl.ioctl.call_args_list],
                         [recovery.CLAIM_INTERFACE, recovery.RELEASE_INTERFACE])

    def test_permission_failure_is_not_retried_on_another_node(self):
        self.open.side_effect = PermissionError('denied')
        with self.assertRaises(PermissionError):
            self.reset()
        self.assertEqual(self.open.call_count, 1)
        self.fcntl.ioctl.assert_not_called()


class AdapterRecoveryLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        factory = dict(serial=recovery.SDK_SERIAL, source_yaml='',
                       source_yaml_sha256=hashlib.sha256(b'').hexdigest(),
                       rgb_intrinsics=dict(width=640, height=480))
        self.stack.enter_context(patch.dict(os.environ, M20_ODIN_EXECUTABLE='/fake-bridge',
            M20_ODIN_SERIAL=recovery.SDK_SERIAL, M20_ODIN_DEPTH_FORMAT='uint32_mm',
            M20_ODIN_CALIBRATION='/fake-factory.json'))
        self.stack.enter_context(patch.object(Path, 'is_file', return_value=True))
        self.stack.enter_context(patch.object(Path, 'read_text', return_value=json.dumps(factory)))
        self.process = Mock()
        self.process.poll.return_value = 0
        self.stack.enter_context(patch.object(odin.subprocess, 'Popen', return_value=self.process))
        self.policy = self.stack.enter_context(patch.object(odin, '_USB_RECOVERY'))
        self.stack.enter_context(patch.object(odin, 'decode_frame', return_value=SimpleNamespace(shape=(480, 640, 3))))
        self.order = Mock()
        for name, fn in (('wait', self.process.wait), ('stdout_close', self.process.stdout.close),
                         ('stderr_close', self.process.stderr.close), ('recover', self.policy.failed)):
            self.order.attach_mock(fn, name)

    def packets(self, streams=()):
        yield dict(type='calibration', serial=recovery.SDK_SERIAL, sdk_commit=odin.SDK_COMMIT,
            firmware=dict(soc=[0, 14, 1], mcu=[1, 5, 2], daemon=[0, 6, 1]),
            host_capture_clock='monotonic_ns', payload_endianness='little'), b''
        for sequence, stream in enumerate(streams, 1):
            yield dict(type='frame', stream=stream, seq=sequence, device_timestamp_raw=sequence,
                       host_capture_ns=time.monotonic_ns()-100, format='raw32' if stream == 'depth' else 'nv12'), b'frame'
        raise DISCOVERY_ERROR

    def run_failure(self, streams=()):
        with patch.object(odin, '_packets', return_value=self.packets(streams)):
            odin.read_wrist(Mock(), threading.Event(), Mock())

    def test_reset_policy_only_runs_after_reap_and_both_pipes_close(self):
        with self.assertRaises(RuntimeError):
            self.run_failure()
        self.assertEqual([c[0] for c in self.order.mock_calls],
                         ['wait', 'stdout_close', 'stderr_close', 'recover'])

    def test_failed_cleanup_does_not_attempt_usb_recovery(self):
        self.process.wait.side_effect = subprocess.TimeoutExpired('bridge', 1)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_failure()
        self.policy.failed.assert_not_called()

    def test_metadata_or_only_rgb_does_not_replenish_reset_budget(self):
        for streams in ((), ('wrist', 'wrist')):
            with self.assertRaises(RuntimeError):
                self.run_failure(streams)
        self.policy.healthy_rgbd.assert_not_called()

    def test_actual_rgb_and_depth_replenish_once_per_capture_generation(self):
        with self.assertRaises(RuntimeError):
            self.run_failure(('wrist', 'depth', 'wrist', 'depth'))
        self.policy.healthy_rgbd.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
