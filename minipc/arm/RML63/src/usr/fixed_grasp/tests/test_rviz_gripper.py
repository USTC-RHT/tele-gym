"""EG2 feedback and manual commands, with no robot transport."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import sys
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import rviz_gripper as rviz


class RvizGripperTests(TestCase):
    def setUp(self):
        self.control = rviz.RvizGripper.__new__(rviz.RvizGripper)
        self.control.owner = SimpleNamespace(lock=threading.RLock(), needs_recovery=False,
                                             m20_enabled=False, active=None, manual_gripper_busy=False)
        self.control.io = Mock()
        self.control.allow_execution = True
        self.control.status = ''
        self.state = dict(actpos=712, status=1, enable=1, error=0, mode=2, current_force=0)

    def test_feedback_uses_encoder_and_rejects_faults(self):
        self.assertAlmostEqual(rviz.measured_width_mm(self.state), 49.84)
        for changes in [dict(actpos=-1), dict(actpos=float('nan')), dict(enable=0), dict(error=1)]:
            with self.assertRaises(ValueError):
                rviz.measured_width_mm(dict(self.state, **changes))

    def test_menu_does_not_dispatch_when_unavailable(self):
        for field, value in [('active', object()), ('needs_recovery', True),
                             ('m20_enabled', True), ('manual_gripper_busy', True)]:
            with patch.object(self.control.owner, field, value), patch.object(rviz.threading, 'Thread') as thread:
                self.control.select_width(20, None)
                thread.assert_not_called()
        self.control.allow_execution = False
        with patch.object(rviz.threading, 'Thread') as thread:
            self.control.select_width(50, None)
            thread.assert_not_called()

    def test_menu_dispatches_selected_width_only_after_feedback(self):
        self.control.io.query.return_value = self.state
        with patch.object(rviz.threading, 'Thread') as worker:
            self.control.select_width(20, None)
            self.assertTrue(self.control.owner.manual_gripper_busy)
            worker.return_value.start.assert_called_once()
            self.control.move(20)
        self.control.io.open.assert_called_once_with(.020)
        self.assertFalse(self.control.owner.manual_gripper_busy)

    def test_loaded_gripper_receives_no_command(self):
        self.control.io.query.return_value = dict(self.state, mode=6, current_force=100)
        with patch.object(rviz.rospy, 'logwarn'):
            self.control.move(50)
        self.control.io.open.assert_not_called()
