"""Observed full-open encoder offset; fake time, no sockets or robot commands."""
import json
import unittest

from realman_gripper import GripperControl, MAX_MODEL_POSITION


def reply(**updates):
    result = dict(command='get_gripper_state', status=1, enable=1, error=0,
                  mode=1, actpos=1003, current_force=2, temperature=36)
    result.update(updates)
    return result


class OpenOffsetTests(unittest.TestCase):
    def sample(self, gripper, at, **updates):
        gripper.sent('get_gripper_state', at)
        self.assertTrue(gripper.receive(reply(**updates), at+.001))

    def powered(self, max_model_position=None):
        gripper = GripperControl(max_model_position=max_model_position)
        gripper.sent('get_tool_voltage', 9.98)
        gripper.receive(dict(state='tool_voltage_state', voltage_type=3), 9.981)
        return gripper

    def dispatched(self, action):
        gripper = self.powered()
        if action == 'gripper-initialize':
            self.sample(gripper, 10., status=0, enable=0, error=0, mode=0,
                        actpos=0, current_force=0)
        else:
            self.sample(gripper, 10., actpos=713)
        self.assertTrue(gripper.request(action, 10.15, 10.01)[0])
        kind, unused = gripper.next_frame(10.02, True)
        self.assertEqual(kind, 'action')
        gripper.sent(kind, 10.02)
        gripper.receive(dict(command='set_gripper', state=True), 10.03)
        self.sample(gripper, 10.04, actpos=800, mode=4)
        self.assertTrue(gripper.observed_moving)
        return gripper

    def test_observed_1003_is_ready_preserves_raw_and_allows_explicit_close(self):
        gripper = self.powered()
        source = reply()
        before = dict(source)
        gripper.sent('get_gripper_state', 10.)
        gripper.receive(source, 10.001)
        status = gripper.snapshot(10.002)
        self.assertTrue(status['ready'])
        self.assertEqual((status['position'], status['position_raw']), (1000, 1003))
        self.assertIs(status['position_adjusted'], True)
        self.assertEqual(source, before)
        self.assertEqual(gripper.feedback['current_force'], 2)
        self.assertEqual(gripper.command_count, 0)
        self.assertIsNone(gripper.next_frame(10.005, True))
        self.assertTrue(gripper.request('gripper-close', 10.15, 10.01)[0])
        kind, payload = gripper.next_frame(10.02, True)
        self.assertEqual(kind, 'action')
        self.assertEqual(json.loads(payload)['command'], 'set_gripper_pick')

    def test_only_five_bounded_open_offsets_are_normalized(self):
        for raw in range(1000, 1006):
            with self.subTest(raw=raw):
                gripper = self.powered()
                self.sample(gripper, 10., actpos=raw)
                status = gripper.snapshot(10.002)
                self.assertTrue(status['ready'])
                self.assertEqual(status['position'], 1000)
                self.assertEqual(status['position_raw'], raw)
                self.assertIs(status['position_adjusted'], raw != 1000)
                self.sample(gripper, 10.1, actpos=713)
                status = gripper.snapshot(10.102)
                self.assertEqual((status['position'], status['position_raw']), (713, 713))
                self.assertIs(status['position_adjusted'], False)

    def test_offset_does_not_override_collision_model_or_clear_its_latch(self):
        gripper = self.powered(MAX_MODEL_POSITION)
        self.sample(gripper, 10.)
        status = gripper.snapshot(10.002)
        self.assertEqual(status['state'], 'OUT_OF_MODEL')
        self.assertEqual(status['position_raw'], 1003)
        self.assertEqual(gripper.out_of_model_position, 1000)
        self.assertFalse(status['ready'])
        self.assertFalse(gripper.request('gripper-close', 10.15, 10.01)[0])
        for at, values in [(10.1, dict(status=0)), (10.2, dict(actpos=1006)),
                           (10.3, dict(mode=4))]:
            self.sample(gripper, at, **values)
            self.assertEqual(gripper.out_of_model_position, 1000)
            self.assertEqual(gripper.snapshot(at+.002)['state'], 'OUT_OF_MODEL')

    def test_invalid_modes_health_or_range_cannot_clear_busy_or_supply_feedback(self):
        invalid = ([dict(mode=mode) for mode in (-1, 0, 2, 3, 4, 5, 6, 7)] +
                   [dict(status=0), dict(enable=0), dict(error=1), dict(error=-1),
                    dict(status=2), dict(enable=2), dict(actpos=1006),
                    dict(actpos=2000)])
        for values in invalid:
            with self.subTest(values=values):
                gripper = self.dispatched('gripper-close')
                old = dict(gripper.feedback)
                for at in (10.1, 10.2, 10.3):
                    self.sample(gripper, at, **values)
                self.assertEqual(gripper.feedback, old)
                self.assertIsNone(gripper.feedback_at)
                self.assertTrue(gripper.observed_moving)
                self.assertTrue(gripper.snapshot(10.302)['busy'])
                self.assertEqual(gripper.state, 'UNKNOWN')
                self.assertEqual(gripper.command_count, 1)

    def test_missing_or_noninteger_fields_are_rejected(self):
        for field in ('status', 'enable', 'error', 'mode', 'actpos', 'current_force'):
            for bad in (None, True, '1', 1.0, 'missing'):
                with self.subTest(field=field, value=bad):
                    gripper = self.powered()
                    source = reply(**{field: bad})
                    if bad == 'missing':
                        source.pop(field)
                    gripper.sent('get_gripper_state', 10.)
                    gripper.receive(source, 10.001)
                    self.assertIsNone(gripper.feedback_at)
                    self.assertIsNone(gripper.feedback)
                    self.assertFalse(gripper.snapshot(10.002)['ready'])

    def test_full_open_feedback_cannot_complete_714_open_initialize_or_close(self):
        for action in ('gripper-open', 'gripper-initialize', 'gripper-close'):
            with self.subTest(action=action):
                gripper = self.dispatched(action)
                for at in (10.1, 10.2, 10.3):
                    self.sample(gripper, at)
                status = gripper.snapshot(10.302)
                self.assertEqual(status['state'], 'EXECUTING')
                self.assertTrue(status['busy'])
                self.assertFalse(gripper.observed_moving)
                self.assertIsNotNone(gripper.sent_at)
                self.assertEqual(status['position_raw'], 1003)
                self.assertEqual(gripper.command_count, 1)
                candidate = gripper.next_frame(10.4, True)
                self.assertTrue(candidate is None or candidate[0] != 'action')

    def test_unsolicited_and_expired_full_open_reply_do_not_become_fresh(self):
        gripper = self.powered()
        self.sample(gripper, 10., actpos=713)
        before = dict(gripper.feedback)
        at = gripper.feedback_at
        self.assertFalse(gripper.receive(reply(), 10.1))
        gripper.sent('get_gripper_state', 10.2)
        self.assertTrue(gripper.receive(reply(), 11.001))
        self.assertEqual(gripper.feedback, before)
        self.assertEqual(gripper.feedback_at, at)
        self.assertNotIn('get_gripper_state', gripper.query)
        self.assertFalse(gripper.snapshot(11.002)['ready'])


if __name__ == '__main__':
    unittest.main()
