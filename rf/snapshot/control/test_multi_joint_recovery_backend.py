"""v200 multi-joint integration, memory-only transport and feedback."""
import math
import json
import unittest
import test_limit_recovery_backend as fixture


class MultiJointRecoveryBackendTests(unittest.TestCase):
    feedback = fixture.LimitRecoveryBackendTests.feedback
    tick = fixture.LimitRecoveryBackendTests.tick
    planning = fixture.LimitRecoveryBackendTests.planning
    moving = fixture.LimitRecoveryBackendTests.moving
    reply = fixture.LimitRecoveryBackendTests.reply
    commands = fixture.LimitRecoveryBackendTests.commands
    completed_waiting_stop = fixture.LimitRecoveryBackendTests.completed_waiting_stop

    def setUp(self):
        fixture.LimitRecoveryBackendTests.setUp(self)
        q = list(self.q)
        q[0] = self.config.lower[0]-math.radians(.01)
        q[4] = self.config.upper[4]+math.radians(.01)
        self.q = tuple(q)
        self.feedback()

    def test_live_snapshot_lists_every_offender_and_clears_all_after_handoff(self):
        state = self.b.limit_recovery_snapshot(self.now)
        self.assertTrue(state['can_start'])
        self.assertEqual(state['joint_indices'], [0, 2, 4])
        self.assertEqual(state['directions'], [1, 1, -1])
        self.assertEqual([v['joint'] for v in state['violations']], ['J1', 'J3', 'J5'])
        for item in state['violations']:
            self.assertIn(item['joint'], state['reason'])
        self.feedback(tuple(math.radians(v) for v in state['target_deg']))
        clean = self.b.limit_recovery_snapshot(self.now)
        self.assertEqual(clean['joint_indices'], [])
        self.assertEqual(clean['violations'], [])
        self.assertFalse(clean['can_start'])

    def test_single_request_sequential_movej_hands_back_only_after_all_stops(self):
        def send(frame):
            payload = json.loads(frame)
            if payload['command'] == 'movej':
                self.assertEqual(self.b.limit_recovery.stage_command_attempts, 1)
                self.assertEqual(self.b.limit_recovery.command_count,
                                 self.b.limit_recovery.stage_index+1)
            self.frames.append(payload)
            return len(frame)
        self.b._socket.send = send
        self.assertTrue(self.b.request_limit_recovery(10.15,10.)[0])
        q = self.q
        previous_targets = []
        for n in range(1,251):
            t=10.+n*.02
            response=self.tick(t,q)
            c=self.b.limit_recovery
            if c.phase=='PLANNING' and not c.job_taken:
                job=c.plan_job(self.b.gate.feedback,t)
                self.assertIsNotNone(job)
                self.b._run_limit_recovery_plan(job)
            if response=='limit_recovery_motion':
                previous_targets.append((q,c.target))
                q=tuple(c.target)
                self.reply(dict(command='movej',receive_state=True),t+.001)
                self.reply(dict(state='current_trajectory_state',device=0,trajectory_state=True),t+.002)
            elif response=='limit_recovery_query':
                self.reply(dict(state='arm_current_trajectory',type='none'),t+.001)
            elif response=='stop':
                self.reply(dict(command='set_arm_stop',arm_stop=True),t+.001)
            if c.stage_pending:
                self.assertFalse(self.b._limit_neutral_required)
                self.assertIsNone(self.b._limit_completed_at)
                self.assertTrue(self.b._limit_owned())
            if c.phase in ('FAILED','CANCELLED'):
                self.fail(c.reason)
            if c.phase=='COMPLETED' and not self.b._limit_owned():
                break
        else:
            self.fail('Recovery did not finish')
        self.assertEqual(self.b.limit_recovery.serial,1)
        self.assertEqual(len(self.commands('movej')),3)
        self.assertEqual(len(self.commands('set_arm_stop')),3)
        self.assertEqual(len(self.commands('get_arm_current_trajectory')),3)
        self.assertEqual(self.b.limit_recovery.recovery_order,[2,0,4])
        for index,(before,target) in zip([2,0,4],previous_targets):
            self.assertGreater(abs(target[index]-before[index]),math.radians(1.))
            for other in range(6):
                if other!=index:
                    self.assertLessEqual(abs(target[other]-before[other]),math.radians(.001))
        self.assertTrue(all(p['v']==3 for p in self.commands('movej')))
        self.assertTrue(self.config.in_bounds(q))
        self.assertTrue(self.b._limit_neutral_required)
        self.assertTrue(self.b.confirm_limit_recovery_neutral(self.now,self.now+.15,self.now))
        final=self.b.limit_recovery_snapshot(self.now)
        self.assertFalse(final['requires_recenter'])
        self.assertEqual(final['joint_indices'],[])
        self.assertEqual(final['last_result']['phase'],'COMPLETED')
        events=[data for kind,data in self.events if kind=='arm_limit_recovery_request']
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['diagnostic']['joint_indices'],[0,2,4])


if __name__ == '__main__':
    unittest.main()
