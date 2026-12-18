"""The real framed service accepts the new action; only loopback/fake devices."""
import contextlib
import unittest
from unittest.mock import patch

import test_touch_service_transport as transport
from test_arm_stow_supervisor import StowBackend
from m20_arm_touch_control import DualController


class FeedbackStow(DualController):
    def status(self, now):
        transport.fresh(self.dog, now, 17, .55)
        self.dog.connected = self.dog.trial_worker_ready = True
        self.dog.check.reports[6][1]['BasicStatus'].update(Gait=4097, ControlUsageMode=0)
        self.tick(now)
        return super().status(now)


class StowTransportTests(unittest.TestCase):
    send = transport.TouchServiceTransportTests.send
    input = transport.TouchServiceTransportTests.input
    read_until = transport.TouchServiceTransportTests.read_until

    @contextlib.contextmanager
    def connection(self):
        with patch.object(transport, 'FeedbackDual', FeedbackStow), \
                patch.object(transport, 'PreviewArmBackend', StowBackend):
            with transport.TouchServiceTransportTests.connection(self) as client:
                yield client

    def request(self, status, ident, action):
        dual = status['dual']
        return self.input(status, dict(id=ident, action=action,
            mode=dual['mode'], mode_epoch=dual['mode_epoch']))

    def test_arm_stow_and_priority_stop_use_the_actual_service_dispatch(self):
        with self.connection() as client:
            self.send(client, dict(type='m20_posture_hello_v1', token=transport.TOKEN,
                                  control_protocol=transport.TOUCH_CAPABILITY))
            status = self.read_until(client, lambda s: bool(s.get('session')))
            self.send(client, self.request(status, 1, 'select-arm'))
            selected = self.read_until(client, lambda s: s['dual']['pending_mode'] == 'ARM')
            self.send(client, self.input(selected))
            active = self.read_until(client, lambda s: s.get('can_arm_stow'))
            self.send(client, self.request(active, 2, 'arm-stow'))
            stowing = self.read_until(client, lambda s: s.get('request_id') == 2)
            self.assertEqual(stowing['action'], 'arm-stow')
            self.assertEqual(stowing['phase'], 'STABLE')
            self.assertTrue(stowing['dual']['stow']['active'])
            self.assertFalse(stowing['can_set_arm_orientation'])
            self.assertFalse(stowing['can_gripper_open'])
            self.send(client, self.request(stowing, 2, 'arm-stow'))
            refreshed = self.read_until(client, lambda s: s.get('request_id') == 2)
            self.assertEqual(len(self.c.backend.start_calls), 1)
            stop = self.request(refreshed, 3, 'teleop-stop')
            stop.update(axes=None, valid=False, sample_age_ms=None, mode_epoch=-1)
            self.send(client, stop)
            stopped = self.read_until(client, lambda s: s.get('request_id') == 3)
            self.assertEqual(stopped['phase'], 'STABLE')
            self.assertFalse(stopped['dual']['stow']['active'])
            self.assertFalse(stopped['dual']['control_enabled'])
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main()
