"""Closed-position offset recovery with fake time only; no sockets or robot IO."""
import json
import unittest

from realman_gripper import GripperControl, MAX_MODEL_POSITION


def reply(**updates):
    result = dict(command='get_gripper_state', status=1, enable=1, error=0,
                  mode=2, actpos=-2, current_force=139, temperature=36)
    result.update(updates)
    return result


class ClosedOffsetTests(unittest.TestCase):
    def sample(self, gripper, at, **updates):
        gripper.sent('get_gripper_state', at)
        self.assertTrue(gripper.receive(reply(**updates), at + .001))

    def voltage(self, gripper, at):
        gripper.sent('get_tool_voltage', at)
        self.assertTrue(gripper.receive(
            dict(state='tool_voltage_state', voltage_type=3), at + .001))

    def ready(self):
        gripper = GripperControl()
        self.voltage(gripper, 9.98)
        self.sample(gripper, 10., actpos=714, mode=3, current_force=0)
        self.assertTrue(gripper.snapshot(10.005)['ready'])
        return gripper

    def dispatched(self, action='gripper-close', ack=None):
        gripper = self.ready()
        self.assertTrue(gripper.request(action, 10.15, 10.01)[0])
        kind, payload = gripper.next_frame(10.02, True)
        self.assertEqual(kind, 'action')
        self.assertEqual(json.loads(payload)['command'],
                         'set_gripper_pick' if action == 'gripper-close' else
                         'set_gripper_position')
        gripper.sent(kind, 10.02)
        if ack is not None:
            gripper.receive(dict(command='set_gripper', state=ack), 10.03)
        # This reproduces the retained moving observation in the incident.
        self.sample(gripper, 10.04, mode=4, actpos=24, current_force=3)
        self.assertTrue(gripper.observed_moving)
        return gripper

    def assert_no_replay(self, gripper, at):
        candidate = gripper.next_frame(at, True)
        self.assertTrue(candidate is None or candidate[0] != 'action')
        self.assertEqual(gripper.command_count, 1)

    def test_real_minus_two_close_requires_ack_and_three_new_idle_samples(self):
        gripper = self.dispatched(ack=True)
        for at in (10.1, 10.2):
            self.sample(gripper, at)
            status = gripper.snapshot(at + .002)
            self.assertTrue(status['busy'])
            self.assertFalse(status['ready'])
            self.assertEqual(status['state'], 'EXECUTING')
            self.assertTrue(gripper.observed_moving)
            self.assertIsNotNone(gripper.sent_at)
        self.sample(gripper, 10.3)
        status = gripper.snapshot(10.302)
        self.assertEqual(status['state'], 'SUCCEEDED')
        self.assertTrue(status['ready'])
        self.assertFalse(status['busy'])
        self.assertFalse(gripper.observed_moving)
        self.assertIsNone(gripper.sent_at)
        self.assertEqual(status['position'], 0)
        self.assertEqual(status['position_raw'], -2)
        self.assertIs(status['position_adjusted'], True)
        self.assertEqual(gripper.feedback['position_raw'], -2)
        self.assertEqual(gripper.feedback['current_force'], 139)
        self.assert_no_replay(gripper, 10.4)

    def test_timeout_without_ack_recovers_rejected_after_three_idle_samples(self):
        gripper = self.dispatched()
        gripper.poll(22.1)
        self.assertEqual(gripper.state, 'UNKNOWN')
        self.voltage(gripper, 22.11)
        for at in (22.2, 22.3):
            self.sample(gripper, at)
            self.assertTrue(gripper.snapshot(at + .002)['busy'])
            self.assertEqual(gripper.state, 'UNKNOWN')
        self.sample(gripper, 22.4)
        status = gripper.snapshot(22.402)
        self.assertEqual(status['state'], 'REJECTED')
        self.assertTrue(status['ready'])
        self.assertFalse(status['busy'])
        self.assertIsNone(gripper.sent_at)
        self.assertIsNone(gripper.ack)
        self.assert_no_replay(gripper, 22.5)

    def test_missing_or_negative_ack_never_reports_success(self):
        for ack in (None, False):
            with self.subTest(ack=ack):
                gripper = self.dispatched(ack=ack)
                for at in (10.1, 10.2, 10.3):
                    self.sample(gripper, at)
                status = gripper.snapshot(10.302)
                self.assertNotEqual(status['state'], 'SUCCEEDED')
                self.assertEqual(status['busy'], ack is None)
                self.assertEqual(status['state'], 'EXECUTING' if ack is None else 'REJECTED')
                self.assert_no_replay(gripper, 10.4)

    def test_closed_offset_cannot_complete_open_or_initialize(self):
        for action in ('gripper-open', 'gripper-initialize'):
            with self.subTest(action=action):
                gripper = self.ready()
                if action == 'gripper-initialize':
                    self.sample(gripper, 10.006, status=0, enable=0, error=0,
                                mode=0, actpos=0, current_force=0)
                self.assertTrue(gripper.request(action, 10.15, 10.01)[0])
                kind, _ = gripper.next_frame(10.02, True)
                self.assertEqual(kind, 'action')
                gripper.sent(kind, 10.02)
                gripper.receive(dict(command='set_gripper', state=True), 10.03)
                for at in (10.1, 10.2, 10.3):
                    self.sample(gripper, at)
                self.assertEqual(gripper.state, 'EXECUTING')
                self.assertTrue(gripper.snapshot(10.302)['busy'])
                self.assertIsNotNone(gripper.sent_at)
                self.assert_no_replay(gripper, 10.4)

    def test_all_five_allowed_offsets_preserve_raw_and_normalize_only_position(self):
        for raw in range(-5, 0):
            with self.subTest(raw=raw):
                gripper = self.ready()
                source = reply(actpos=raw)
                original = dict(source)
                gripper.sent('get_gripper_state', 10.1)
                self.assertTrue(gripper.receive(source, 10.101))
                self.assertEqual(source, original)
                status = gripper.snapshot(10.102)
                self.assertEqual(status['position'], 0)
                self.assertEqual(status['position_raw'], raw)
                self.assertIs(status['position_adjusted'], True)
                self.assertEqual(gripper.feedback['mode'], 2)
                self.assertEqual(gripper.feedback['current_force'], 139)
                self.assertTrue(status['ready'])

    def test_normal_range_retains_exact_raw_and_resets_adjusted_flag(self):
        gripper = self.ready()
        self.sample(gripper, 10.1)
        self.assertTrue(gripper.snapshot(10.102)['position_adjusted'])
        for index, raw in enumerate((0, 1, 714, MAX_MODEL_POSITION, 1000)):
            with self.subTest(raw=raw):
                at = 10.2 + index * .1
                self.sample(gripper, at, actpos=raw)
                status = gripper.snapshot(at + .002)
                self.assertEqual(status['position'], raw)
                self.assertEqual(status['position_raw'], raw)
                self.assertIs(status['position_adjusted'], False)
                self.assertEqual(gripper.feedback['position_raw'], raw)

    def test_no_feedback_has_no_raw_position_and_boolean_false_adjustment(self):
        status = GripperControl().snapshot(10.)
        self.assertIsNone(status['position'])
        self.assertIsNone(status['position_raw'])
        self.assertIs(status['position_adjusted'], False)

    def test_negative_offset_rejected_for_other_modes_offline_fault_or_range(self):
        invalid = ([dict(mode=mode) for mode in (-1, 0, 1, 3, 4, 5, 6, 7)] +
                   [dict(status=0), dict(enable=0), dict(error=1), dict(error=-1),
                    dict(status=2), dict(enable=2), dict(actpos=-6),
                    dict(actpos=-1000), dict(actpos=1001)])
        for update in invalid:
            with self.subTest(update=update):
                gripper = self.dispatched(ack=True)
                old = dict(gripper.feedback)
                for at in (10.1, 10.2, 10.3):
                    self.sample(gripper, at, **update)
                self.assertEqual(gripper.feedback, old)
                self.assertIsNone(gripper.feedback_at)
                self.assertTrue(gripper.observed_moving)
                self.assertEqual(gripper.idle_samples, 0)
                self.assertEqual(gripper.samples, [])
                self.assertIsNotNone(gripper.sent_at)
                self.assertTrue(gripper.snapshot(10.302)['busy'])
                self.assertEqual(gripper.state, 'UNKNOWN')
                self.assert_no_replay(gripper, 10.4)

    def test_offset_does_not_bypass_exact_integer_types_or_missing_fields(self):
        fields = ('status', 'enable', 'error', 'mode', 'actpos', 'current_force')
        for field in fields:
            for bad in (None, True, '1', 1.0):
                with self.subTest(field=field, bad=bad):
                    gripper = self.dispatched(ack=True)
                    old = dict(gripper.feedback)
                    self.sample(gripper, 10.1, **{field: bad})
                    self.assertEqual(gripper.feedback, old)
                    self.assertIsNone(gripper.feedback_at)
                    self.assertTrue(gripper.snapshot(10.102)['busy'])
            with self.subTest(missing=field):
                gripper = self.dispatched(ack=True)
                source = reply()
                del source[field]
                gripper.sent('get_gripper_state', 10.1)
                gripper.receive(source, 10.101)
                self.assertIsNone(gripper.feedback_at)
                self.assertTrue(gripper.snapshot(10.102)['busy'])

    def test_unsolicited_reply_cannot_update_raw_or_clear_busy(self):
        gripper = self.dispatched(ack=True)
        old, at = dict(gripper.feedback), gripper.feedback_at
        for now in (10.1, 10.2, 10.3):
            self.assertFalse(gripper.receive(reply(), now))
        self.assertEqual(gripper.feedback, old)
        self.assertEqual(gripper.feedback_at, at)
        self.assertEqual(gripper.samples, [])
        self.assertTrue(gripper.observed_moving)
        self.assertTrue(gripper.snapshot(10.302)['busy'])

    def test_expired_reply_is_drained_without_unlocking_or_normalizing(self):
        gripper = self.dispatched(ack=True)
        old, at = dict(gripper.feedback), gripper.feedback_at
        for requested in (10.1, 11.1, 12.1):
            gripper.sent('get_gripper_state', requested)
            self.assertTrue(gripper.receive(reply(), requested + .801))
            self.assertNotIn('get_gripper_state', gripper.query)
            self.assertEqual(gripper.feedback, old)
            self.assertEqual(gripper.feedback_at, at)
            self.assertEqual(gripper.samples, [])
            self.assertTrue(gripper.observed_moving)
            self.assertTrue(gripper.snapshot(requested + .802)['busy'])

    def test_query_from_before_dispatch_does_not_complete_action(self):
        for requested in (10.019, 10.02):
            with self.subTest(requested=requested):
                gripper = self.dispatched(ack=True)
                gripper.sent('get_gripper_state', requested)
                self.assertTrue(gripper.receive(reply(), 10.1))
                self.assertEqual(gripper.feedback['position_raw'], -2)
                self.assertEqual(gripper.samples, [])
                self.assertTrue(gripper.snapshot(10.102)['busy'])
                self.assertIsNotNone(gripper.sent_at)

    def test_model_latch_requires_valid_fresh_closed_feedback(self):
        gripper = self.ready()
        self.sample(gripper, 10.1, actpos=MAX_MODEL_POSITION + 1)
        self.assertIsNotNone(gripper.model_blocker)
        for index, update in enumerate((dict(mode=6), dict(status=0),
                                        dict(error=1), dict(actpos=-6))):
            self.sample(gripper, 10.2 + index * .1, **update)
            self.assertIsNotNone(gripper.model_blocker)
        self.assertFalse(gripper.receive(reply(), 10.6))
        self.assertIsNotNone(gripper.model_blocker)
        gripper.sent('get_gripper_state', 10.7)
        self.assertTrue(gripper.receive(reply(), 11.501))
        self.assertIsNotNone(gripper.model_blocker)
        self.sample(gripper, 11.6)
        self.assertIsNone(gripper.model_blocker)
        self.assertEqual(gripper.snapshot(11.602)['position_raw'], -2)
        # The existing positive-position model guard remains unchanged.
        self.sample(gripper, 11.7, actpos=MAX_MODEL_POSITION + 1)
        self.assertIsNotNone(gripper.model_blocker)


if __name__ == '__main__':
    unittest.main()
