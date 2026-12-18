"""Exercise the production facade; no ROS, socket, or hardware is started."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None))

from realman_shadow_backend import CartesianBackend, CartesianShadowBackend


class StowAdapterTests(unittest.TestCase):
    def test_live_not_started_is_unavailable_and_rejects_request(self):
        adapter = CartesianBackend('/unused', model_reviewed=True, allow_motion=True)
        state = adapter.stow_snapshot(10.)
        self.assertFalse(state['available'])
        self.assertFalse(state['active'])
        self.assertFalse(state['can_start'])
        self.assertEqual(state['phase'], 'IDLE')
        self.assertEqual(adapter.request_stow(10.15, 10.), (False, state['reason']))

    def test_live_delegates_exact_request_lease_and_snapshot(self):
        adapter = CartesianBackend('/unused', model_reviewed=True, allow_motion=True)
        backend = Mock()
        backend.request_stow.return_value = (True, 'accepted')
        state = dict(available=True, active=True, phase='PLANNING', reason='checking',
                     progress=0., target_deg=[-4.369,88.740,-177.911,30.352,-9.975,-31.419],
                     can_start=False, request_id=8, config_id='config-id', collision_scope='arm_only')
        backend.stow_snapshot.return_value = state
        adapter.backend = backend
        self.assertEqual(adapter.request_stow(10.15, 10.), (True, 'accepted'))
        backend.request_stow.assert_called_once_with(10.15, 10.)
        self.assertIs(adapter.stow_snapshot(10.01), state)
        backend.stow_snapshot.assert_called_once_with(10.01)

    def test_rejection_is_preserved_without_retry(self):
        adapter = CartesianBackend('/unused', model_reviewed=True, allow_motion=True)
        adapter.backend = Mock()
        adapter.backend.request_stow.return_value = (False, 'expired input')
        self.assertEqual(adapter.request_stow(9.99, 10.), (False, 'expired input'))
        self.assertEqual(adapter.backend.request_stow.call_count, 1)

    def test_shadow_never_delegates_even_with_ready_inner_backend(self):
        for adapter in (CartesianBackend('/unused'), CartesianShadowBackend('/unused')):
            adapter.backend = Mock()
            adapter.backend.request_stow.return_value = (True, 'must not reach')
            state = adapter.stow_snapshot(10.)
            self.assertFalse(state['available'])
            self.assertFalse(state['can_start'])
            self.assertFalse(state['active'])
            self.assertEqual(adapter.request_stow(10.15, 10.), (False, state['reason']))
            adapter.backend.request_stow.assert_not_called()
            adapter.backend.stow_snapshot.assert_not_called()

    def test_production_start_keeps_new_contract_through_real_facade(self):
        # Cover start() wiring as well as direct facade injection: ROS and
        # physical transports are replaced, but the production wrapper runs.
        adapter = CartesianBackend('/unused', model_reviewed=True, allow_motion=True,
                                   gripper_disabled=True)
        planner = object()
        adapter.runtime = Mock()
        adapter.runtime.start.return_value = planner
        inner = Mock()
        inner.request_stow.return_value = (True, 'accepted')
        inner.stow_snapshot.return_value = dict(available=True, active=True, phase='PLANNING')
        with patch('realman_model_profile.configured_profile', return_value=None), \
                patch('realman_feedback_backend.FeedbackPreviewBackend') as feedback, \
                patch('realman_shadow_backend.RealmanMotionBackend', return_value=inner) as factory:
            adapter.start()
        inner.start.assert_called_once_with()
        self.assertIs(factory.call_args.args[0], planner)
        self.assertTrue(factory.call_args.kwargs['allow_motion'])
        self.assertIs(factory.call_args.kwargs['feedback'], feedback.return_value)
        self.assertTrue(adapter.request_stow(10.15, 10.)[0])
        self.assertEqual(adapter.stow_snapshot(10.)['phase'], 'PLANNING')
        adapter.request_stop()
        inner.request_stop.assert_called_once_with()
        adapter.close()
        inner.close.assert_called_once_with()
        adapter.runtime.close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
