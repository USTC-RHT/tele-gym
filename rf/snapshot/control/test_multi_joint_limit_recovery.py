"""RF v200 recovery scenarios; no transport, ROS, SDK, or physical movement."""
import itertools
import json
import math
from types import SimpleNamespace
import unittest

from realman_limit_recovery import RecoveryConfig, RecoveryControl, diagnose_limits, plan_recovery
from test_realman_limit_recovery import feedback, radians


class MultiJointLimitRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.config = RecoveryConfig(radians((-178., -130., -178., -178., -120., -360.)),
                                     radians((178., 130., 145., 178., 120., 360.)),
                                     radians((-180., -132., -180., -180., -122., -362.)),
                                     radians((180.,132.,147.,180.,122.,362.)))
        self.q = (self.config.lower[0] - math.radians(.25), 0.,
                  self.config.upper[2] + math.radians(.35), 0., 0.,
                  self.config.lower[5] - math.radians(.15))
        self.seen = []
        self.planner = SimpleNamespace(ik=SimpleNamespace(offsets=(0.,)*6),
                                       collision_check=lambda q: self.seen.append(q) or True)

    def planning(self, q=None):
        q = self.q if q is None else q
        c = RecoveryControl(self.config)
        self.assertTrue(c.request(10.15, 10., feedback(q, 10.), True)[0])
        for t in (10.01, 10.09, 10.17):
            self.assertTrue(c.renew(t+.15, t))
            c.poll(t, feedback(q, t), stop_complete=True)
        self.assertEqual(c.phase, 'PLANNING')
        job = c.plan_job(feedback(q, 10.18), 10.18)
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        return c, job, plan

    def moving(self, q=None):
        q = self.q if q is None else q
        c, job, plan = self.planning(q)
        self.assertTrue(c.accept_plan(job, plan, feedback(q, 10.19), 10.19))
        self.assertTrue(c.prepare_dispatch(feedback(q, 10.20), 10.20, True))
        return c

    def poll(self, c, t, q):
        c.renew(t+.15, t)
        c.poll(t, feedback(q, t))

    def finish_stage(self, c, t):
        q = c.target
        c.mark_attempt('motion',t)
        c.receive({'command':'movej','receive_state':True},t+.01)
        c.receive({'state':'current_trajectory_state','device':0,'trajectory_state':True},t+.02)
        for dt in (.04,.05,.06): self.poll(c,t+dt,q)
        self.assertEqual(c.next_frame()[0],'query')
        c.mark_attempt('query',t+.07)
        c.receive({'command':'get_arm_current_trajectory','type':'none'},t+.08)
        self.poll(c,t+.09,q)
        return q

    def next_stage(self,c,q,t):
        self.assertEqual(c.phase,'WAITING_STOP')
        self.assertTrue(c.stage_pending)
        self.assertTrue(c.stop_required)
        self.assertTrue(c.active)
        self.assertFalse(c.snapshot()['requires_recenter'])
        c.stopped()
        self.assertFalse(c.stage_pending)
        for dt in (.10,.18,.26):
            c.renew(t+dt+.15,t+dt)
            c.poll(t+dt,feedback(q,t+dt),stop_complete=True)
        self.assertEqual(c.phase,'PLANNING')
        job = c.plan_job(feedback(q,t+.27),t+.27)
        plan = plan_recovery(self.planner,self.config,job,clock=lambda:t+.27)
        self.assertTrue(c.accept_plan(job,plan,feedback(q,t+.28),t+.28))
        self.assertTrue(c.prepare_dispatch(feedback(q,t+.29),t+.29,True))
        return job,plan

    def test_each_of_six_joints_both_limits_reaches_one_inward_target(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                q = [0.]*6
                bound = self.config.lower[index] if side == -1 else self.config.upper[index]
                q[index] = bound+side*math.radians(.2)
                c = self.moving(q)
                d = c.diagnostic
                self.assertEqual(d['joint_indices'], [index])
                self.assertEqual(d['directions'], [-side])
                self.assertEqual(d['violations'][0]['joint'], 'J%d' % (index+1))
                self.assertIn('J%d' % (index+1), d['reason'])
                self.assertGreaterEqual(-side*(c.target[index]-bound), math.radians(1.)-1e-12)
                self.assertEqual([c.target[i] for i in range(6) if i != index], [0.]*5)
                self.assertEqual(json.loads(c.next_frame()[1])['v'], 3)

    def test_all_six_mixed_limits_reported_and_recovered_under_one_request(self):
        q = tuple((self.config.lower[i] - math.radians(.2) if i % 2 == 0
                   else self.config.upper[i] + math.radians(.3)) for i in range(6))
        c, job, plan = self.planning(q)
        self.assertEqual(plan['checked_paths'], 7)
        self.assertEqual(job['joint_indices'], list(range(6)))
        self.assertEqual(job['directions'], [1,-1,1,-1,1,-1])
        self.assertTrue(c.accept_plan(job, plan, feedback(q, 10.19), 10.19))
        self.assertTrue(c.prepare_dispatch(feedback(q, 10.20), 10.20, True))
        s = c.snapshot()
        self.assertEqual(s['joint_indices'], list(range(6)))
        self.assertEqual(len(s['violations']), 6)
        for index, item in enumerate(s['violations']):
            self.assertEqual(item['index'], index)
            self.assertIn('J%d' % (index+1), c.diagnostic['reason'])
        serial = c.serial
        final_target = tuple(radians(c.diagnostic['target_deg']))
        t = 10.20
        for stage in range(6):
            wire = json.loads(c.next_frame()[1])
            self.assertEqual(wire['v'],3)
            self.assertEqual(c.snapshot()['active_joint_index'],stage)
            self.assertEqual(c.snapshot()['stage_count'],6)
            for index in range(6):
                if index != stage:
                    self.assertEqual(wire['joint'][index],round(math.degrees(q[index])*1000))
            q = self.finish_stage(c,t)
            self.assertEqual(c.command_count,stage+1)
            self.assertEqual(c.serial,serial)
            if stage<5:
                self.next_stage(c,q,t)
            t += .30
        self.assertEqual(c.phase,'COMPLETED')
        self.assertEqual(c.command_count,6)
        self.assertTrue(c.snapshot()['requires_recenter'])
        self.assertTrue(self.config.in_bounds(q))
        self.assertEqual(q,final_target)

    def test_one_ineligible_joint_blocks_entire_group_but_reports_every_offender(self):
        q = list(self.q); q[5] = self.config.lower[5]-math.radians(1.01)
        d = diagnose_limits(q, self.config)
        self.assertFalse(d['eligible'])
        self.assertEqual(d['joint_indices'], [0,2,5])
        self.assertEqual(len(d['violations']), 3)
        for name in ('J1','J3','J6'):
            self.assertIn(name, d['reason'])
        self.assertIn('J6超过1°', d['reason'])
        c = RecoveryControl(self.config)
        self.assertFalse(c.request(10.15,10.,feedback(q,10.),True)[0])
        self.assertIsNone(c.next_frame())

    def test_all_remaining_single_axis_paths_preflight_and_later_collision_rejects(self):
        c, job, plan = self.planning()
        self.assertEqual(plan['checked_paths'], 4)
        self.assertIn(job['checked_outer_start'],self.seen)
        final = radians(c.diagnostic['target_deg'])
        # Third joint's later path crosses this collision while first is already
        # inside; reject before the first MOVEJ, not after partially recovering.
        def collision(q):
            return not (abs(q[0]-final[0])<1e-8 and abs(q[2]-self.q[2])>math.radians(.1)
                        and abs(q[2]-final[2])>math.radians(.1))
        self.planner.collision_check = collision
        with self.assertRaisesRegex(ValueError, '碰撞'):
            plan_recovery(self.planner, self.config, job, clock=lambda:10.18)
        self.assertEqual(c.command_count,0)

    def test_diagonal_only_clearance_is_not_accepted_as_sequential_path_clearance(self):
        c,job,unused = self.planning()
        final = radians(c.diagnostic['target_deg'])
        def diagonal_only(q):
            progress = [(q[i]-self.q[i])/(final[i]-self.q[i]) for i in (0,2)]
            return abs(progress[0]-progress[1]) < .2
        self.assertTrue(diagonal_only(tuple((a+b)/2 for a,b in zip(self.q,final))))
        self.planner.collision_check = diagonal_only
        with self.assertRaisesRegex(ValueError,'碰撞'):
            plan_recovery(self.planner,self.config,job,clock=lambda:10.18)
        self.assertEqual(c.command_count,0)

    def test_outward_envelope_and_membership_checked_for_every_axis_before_send(self):
        for index in (0,2,5):
            with self.subTest(index=index):
                c, job, plan = self.planning()
                d = c.diagnostic['directions'][c.diagnostic['joint_indices'].index(index)]
                q = list(self.q); q[index] -= d*math.radians(.011)
                self.assertFalse(c.accept_plan(job,plan,feedback(q,10.19),10.19))
                self.assertEqual(c.command_count,0)
                c = self.moving()
                self.assertFalse(c.prepare_dispatch(feedback(q,10.21),10.21,True))
                self.assertTrue(c.stop_required)
        # A new small violation in an otherwise stationary joint cannot be
        # folded silently into the already checked multi-joint command.
        q = list(self.q); q[3] = self.config.upper[3]-math.radians(.001)
        c = self.moving(q)
        drift = list(q); drift[3] += math.radians(.002)
        self.assertFalse(c.prepare_dispatch(feedback(drift,10.21),10.21,True))
        self.assertEqual(c.command_count,0)

    def test_new_or_disappearing_violation_cancels_before_planning(self):
        for kind in ('new','gone','direction'):
            c = RecoveryControl(self.config)
            self.assertTrue(c.request(10.15,10.,feedback(self.q,10.),True)[0])
            q = list(self.q)
            if kind == 'new': q[3] = self.config.upper[3]+math.radians(.1)
            elif kind == 'gone': q[5] = 0.
            else: q[5] = self.config.upper[5]+math.radians(.1)
            for t in (10.01,10.09,10.17):
                c.renew(t+.15,t); c.poll(t,feedback(q,t),stop_complete=True)
            self.assertEqual(c.phase,'FAILED',kind)
            self.assertIsNone(c.next_frame())
            self.assertEqual(c.command_count,0)

    def test_active_axis_reversal_or_any_passive_motion_aborts_whole_operation(self):
        for index in (0,2,5):
            c = self.moving(); c.mark_attempt('motion',10.20)
            c.receive({'command':'movej','receive_state':True},10.21)
            midpoint = tuple((a+b)/2 for a,b in zip(self.q,c.target))
            self.poll(c,10.22,midpoint)
            self.assertEqual(c.phase,'MOVING')
            q = list(midpoint)
            q[index] -= math.radians(.03)
            self.poll(c,10.23,q)
            self.assertEqual(c.phase,'FAILED')
            self.assertIn('J%d' % (index+1),c.reason)
            self.assertTrue(c.stop_required)
            self.assertIsNone(c.next_frame())

    def test_partial_arrival_does_not_finish_and_first_stage_never_hands_control_back(self):
        c = self.moving()
        frame = json.loads(c.next_frame()[1])
        self.assertEqual(frame['joint'], list(c.stage_target_mdeg))
        c.mark_attempt('motion',10.20)
        c.receive({'command':'movej','receive_state':True},10.21)
        c.receive({'state':'current_trajectory_state','device':0,'trajectory_state':True},10.22)
        partial = list(c.target); partial[0] = self.q[0]
        for t in (10.24,10.25,10.26): self.poll(c,t,partial)
        self.assertEqual(c.phase,'MOVING')
        self.assertEqual(c.near_samples,0)
        self.assertEqual(c.snapshot()['progress'],0.)
        self.assertIsNone(c.next_frame())
        for t in (10.27,10.28,10.29): self.poll(c,t,c.target)
        self.assertEqual(c.next_frame()[0],'query')
        c.mark_attempt('query',10.30)
        c.receive({'command':'get_arm_current_trajectory','type':'none'},10.31)
        self.poll(c,10.32,c.target)
        self.assertEqual(c.phase,'WAITING_STOP')
        self.assertEqual(c.command_count,1)
        self.assertAlmostEqual(c.snapshot()['progress'],1./3)
        self.assertFalse(c.snapshot()['requires_recenter'])
        self.assertTrue(c.stage_pending)
        self.assertTrue(c.active)

    def test_plan_axis_identity_and_direction_proof_cannot_be_substituted(self):
        for mutation in ('missing','wrong_direction','subset'):
            c,job,plan = self.planning()
            if mutation == 'missing': plan.pop('joint_indices')
            elif mutation == 'wrong_direction': plan['directions'] = (1,1,1)
            else: plan['joint_indices'] = (0,2); plan['directions'] = (1,-1)
            self.assertFalse(c.accept_plan(job,plan,feedback(self.q,10.19),10.19))
            self.assertEqual(c.command_count,0)
            self.assertTrue(c.stop_required)

    def test_two_controller_hard_limit_violations_are_rejected_but_all_reported(self):
        config = RecoveryConfig(self.config.lower,self.config.upper)
        d = diagnose_limits(self.q,config)
        self.assertFalse(d['eligible'])
        self.assertEqual(d['joint_indices'],[0,2,5])
        self.assertEqual(len(d['violations']),3)
        self.assertIn('控制器硬限',d['reason'])
        c = RecoveryControl(config)
        self.assertFalse(c.request(10.15,10.,feedback(self.q,10.),True)[0])
        self.assertIsNone(c.next_frame())

    def test_single_hardware_violation_is_recovered_first_for_legal_native_targets(self):
        lower=list(self.config.controller_lower); lower[5]=self.config.lower[5]
        self.config=RecoveryConfig(self.config.lower,self.config.upper,lower,self.config.controller_upper)
        c,job,plan=self.planning()
        self.assertEqual(c.recovery_order,[5,0,2])
        self.assertEqual(plan['active_joint_index'],5)
        self.assertTrue(self.config.in_controller_bounds(c.target))
        self.assertAlmostEqual(c.target[0],self.q[0])
        self.assertAlmostEqual(c.target[2],self.q[2])

    def test_stage_replan_uses_fresh_start_and_stage_identity_blocks_previous_result(self):
        c=self.moving()
        first_plan=dict(c.plan)
        q=self.finish_stage(c,10.20)
        q=list(q); q[4]+=math.radians(.001)
        job,plan=self.next_stage(c,q,10.20)
        self.assertEqual(job['measured'],tuple(q))
        self.assertEqual(plan['stage_index'],1)
        self.assertEqual(c.stage_target_mdeg[4],1)
        c.plan=first_plan
        self.assertFalse(c.prepare_dispatch(feedback(q,10.50),10.50,True))
        self.assertEqual(c.command_count,1)
        self.assertTrue(c.stop_required)

    def test_failure_on_later_stage_never_replays_or_starts_remaining_joints(self):
        c=self.moving(); q=self.finish_stage(c,10.20)
        self.next_stage(c,q,10.20)
        c.mark_attempt('motion',10.50)
        c.receive({'command':'movej','receive_state':False},10.51)
        self.assertEqual(c.command_count,2)
        self.assertEqual(c.phase,'FAILED')
        self.assertFalse(c.stage_pending)
        self.assertIsNone(c.next_frame())
        c.stopped()
        self.assertFalse(c.active)

    def test_stop_during_between_stage_handshake_cancels_remaining_sequence(self):
        c=self.moving(); self.finish_stage(c,10.20)
        self.assertTrue(c.stage_pending)
        self.assertTrue(c.cancel('operator STOP'))
        self.assertFalse(c.stage_pending)
        self.assertEqual(c.phase,'CANCELLED')
        self.assertEqual(c.command_count,1)
        self.assertIsNone(c.next_frame())


if __name__ == '__main__':
    unittest.main()
