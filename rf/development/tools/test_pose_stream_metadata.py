"""Pose-stream startup/telemetry identity; fake sockets only, no robot access."""
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import m20_record_events as events


def isolated_speed(command):
    """Import the immutable startup choice without replacing live modules."""
    name = '_pose_metadata_speed_fixture'
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name('realman_speed.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {'M20_ARM_SPEED_PROFILE': 'slow'}), patch.dict(sys.modules, {name: module}):
        if command is None:
            os.environ.pop('M20_ARM_STREAM_COMMAND', None)
        else:
            os.environ['M20_ARM_STREAM_COMMAND'] = command
        spec.loader.exec_module(module)
    return module


class PoseStreamMetadataTests(unittest.TestCase):
    def wire(self, payload, ok=True):
        outlet = events.Outlet('/unused/fake-events.sock')
        seen = []

        class Socket:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def settimeout(self, *args): pass
            def sendto(self, blob, path):
                seen.append(json.loads(blob))
                outlet.stopped.set()

        outlet.offer('arm_wire', dict(wire=json.dumps(payload).encode(), ok=ok,
                                     generation=17, deadline=20.5))
        with patch.object(events.socket, 'AF_UNIX', 1, create=True), \
                patch.object(events.socket, 'socket', return_value=Socket()):
            outlet.run()
        return seen[0]

    def test_pose_wire_preserves_original_values_without_fake_joints(self):
        # Position and wxyz quaternion remain in the controller's micro-units.
        pose = [123456, -234567, 345678, 500000, -500000, 500000, -500000]
        for ok, kind in ((True, 'arm_sent'), (False, 'arm_failed')):
            with self.subTest(ok=ok):
                event = self.wire(dict(command='movep_follow', pose_quat=pose), ok)
                self.assertEqual(event['kind'], kind)
                self.assertEqual(event['data']['command_type'], 'movep_follow')
                self.assertEqual(event['data']['pose_quat'], pose)
                self.assertNotIn('joint_mdeg', event['data'])
                self.assertEqual(event['data']['generation'], 17)
                self.assertEqual(event['data']['deadline'], 20.5)
                self.assertGreater(event['t_ns'], 0)

    def test_joint_modes_and_stop_keep_existing_event_schema(self):
        for command in ('movej_canfd', 'movej_follow'):
            event = self.wire(dict(command=command, joint=[1, 2, 3, 4, 5, 6]))
            self.assertEqual(event['kind'], 'arm_sent')
            self.assertEqual(event['data']['joint_mdeg'], [1, 2, 3, 4, 5, 6])
            self.assertEqual(event['data']['command_type'], command)
            self.assertNotIn('pose_quat', event['data'])
        event = self.wire(dict(command='set_arm_stop'))
        self.assertEqual(event['kind'], 'arm_stop')
        self.assertNotIn('joint_mdeg', event['data'])
        self.assertNotIn('pose_quat', event['data'])

    def test_unknown_or_incomplete_pose_frame_is_dropped_not_labelled_motion(self):
        for payload in (dict(command='unknown', pose_quat=[0]*7),
                        dict(command='movep_follow', joint=[0]*6)):
            event = self.wire(payload)
            self.assertEqual(event['kind'], 'heartbeat')
            self.assertEqual(event['dropped'], 1)

    def test_explicit_pose_choice_preserves_both_legacy_choices_and_speed_limits(self):
        for choice in (None, 'movej_canfd', 'movej_follow', 'movep_follow'):
            speed = isolated_speed(choice)
            self.assertEqual(speed.STREAM_COMMAND, choice or 'movej_canfd')
            self.assertEqual((speed.PROFILES['device'].linear, speed.PROFILES['device'].angular,
                              speed.PROFILES['device'].joint), (.25, .6, 1.))
            self.assertEqual((speed.SPEED.linear, speed.SPEED.angular, speed.SPEED.joint), (.03, .12, .15))
        for bad in ('', 'movep_canfd', 'MoveP_Follow', 'unlimited'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                isolated_speed(bad)

    def test_both_follow_modes_require_exact_reviewed_product_and_firmware(self):
        good = dict(Product_version='RML63III-6FB', ctrl_info=dict(version='V1.7.5'),
                    plan_info=dict(version='V1.7.5'))
        for choice in ('movej_follow', 'movep_follow'):
            speed = isolated_speed(choice)
            self.assertEqual(speed.validate_stream_firmware(good)['stream_command'], choice)
            bad = [None, {}, dict(good, Product_version='RML63')]
            for key in ('ctrl_info', 'plan_info'):
                for value in (None, {}, dict(version='V1.7.4'), dict(version='V1.7.6')):
                    changed = copy.deepcopy(good)
                    changed[key] = value
                    bad.append(changed)
            for reply in bad:
                with self.subTest(choice=choice, reply=reply), self.assertRaises(ValueError):
                    speed.validate_stream_firmware(reply)

    def test_follow_preflight_sends_only_readonly_identity_query_and_canfd_opens_no_socket(self):
        for choice in ('movej_follow', 'movep_follow'):
            speed = isolated_speed(choice)
            sent, endpoints = [], []
            reply = dict(command='arm_software_info', Product_version='RML63III-6FB',
                         ctrl_info=dict(version='V1.7.5'), plan_info=dict(version='V1.7.5'))

            class Socket:
                def __enter__(self): return self
                def __exit__(self, *args): pass
                def settimeout(self, *args): pass
                def bind(self, endpoint): endpoints.append(('bind', endpoint))
                def connect(self, endpoint): endpoints.append(('connect', endpoint))
                def makefile(self, mode): return io.BytesIO(json.dumps(reply).encode()+b'\r\n')
                def sendall(self, blob): sent.append(blob)

            with patch.object(speed.socket, 'socket', return_value=Socket()), patch('builtins.print'):
                result = speed.verify_stream_firmware('192.0.2.1', '192.0.2.2')
            self.assertEqual(sent, [b'{"command":"get_arm_software_info"}\r\n'])
            self.assertEqual(endpoints, [('bind', ('192.0.2.1', 0)), ('connect', ('192.0.2.2', 8080))])
            self.assertEqual(result['stream_command'], choice)
        speed = isolated_speed(None)
        with patch.object(speed.socket, 'socket') as socket:
            self.assertIsNone(speed.verify_stream_firmware('unused', 'unused'))
            socket.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec('fcntl'), 'record service imports Linux fcntl')
    def test_recording_provenance_hashes_both_pose_modules_without_importing_them(self):
        from m20_record_service import installed_hashes
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            empty = installed_hashes(root)
            for name in ('realman_pose_follow.py', 'realman_pose_gate.py'):
                self.assertIn(name, empty)
                self.assertIsNone(empty[name])
                # This would fail immediately if provenance imported the file.
                (root/name).write_bytes(('raise RuntimeError('+repr(name)+')\n').encode())
            (root/'credential.token').write_text('test secret')
            actual = installed_hashes(root)
            for name in ('realman_pose_follow.py', 'realman_pose_gate.py'):
                self.assertEqual(actual[name], hashlib.sha256((root/name).read_bytes()).hexdigest())
            self.assertNotIn('credential.token', actual)


if __name__ == '__main__':
    unittest.main()
