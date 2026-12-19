"""Focused pure recovery tests; no ROS, sockets, SDK or device commands."""
import json
import math
from types import SimpleNamespace
import unittest

from realman_limit_recovery import (RecoveryConfig, RecoveryControl, diagnose_limits,
                                    plan_recovery, REACHED)


def radians(values):
    return tuple(math.radians(v) for v in values)


def feedback(q, at, speed=(0.,)*6):
    return SimpleNamespace(joints=tuple(q), at=at, joint_speed_deg_s=speed, blocker=lambda now: None)


class LimitRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.q = radians((-4.349, 88.786, -178.199, 30.677, -13.555, -31.418))
        self.config = RecoveryConfig((-3.106,)*5+(-6.28,), (3.106,3.106,2.5307,3.106,3.106,6.28),
            radians((-178.,)*5+(-360.,)), radians((178.,178.,145.,178.,178.,360.)), 'fixture-model')
        self.seen = []
        def check(q):
            self.seen.append(q)
            return True
        self.planner = SimpleNamespace(ik=SimpleNamespace(offsets=(0.,)*6), collision_check=check)

    def planning(self):
        c = RecoveryControl(self.config)
        self.assertTrue(c.request(10.15, 10., feedback(self.q, 10.), stop_complete=True)[0])
        for t in (10.01, 10.09, 10.17):
            self.assertTrue(c.renew(t+.15, t))
            c.poll(t, feedback(self.q, t), stop_complete=True)
        self.assertEqual(c.phase, 'PLANNING')
        return c

    def moving(self):
        c = self.planning()
        job = c.plan_job(feedback(self.q, 10.18), 10.18)
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertTrue(c.accept_plan(job, plan, feedback(self.q, 10.19), 10.19))
        return c

    def poll(self, c, t, q=None, **kwargs):
        c.renew(t+.15, t)
        c.poll(t, feedback(c.target if q is None else q, t), **kwargs)

    def test_dispatch_rechecks_checked_start_and_records_actual_feedback(self):
        for failure in ('outward', 'other_drift', 'moving', 'no_stop', 'stale', 'expired', 'identity'):
            with self.subTest(failure=failure):
                c = self.moving()
                q, speed, at, now, stopped = list(self.q), (0.,)*6, 10.20, 10.20, True
                if failure == 'outward': q[2] -= math.radians(.011)
                elif failure == 'other_drift': q[0] += math.radians(.011)
                elif failure == 'moving': speed = (.6,0.,0.,0.,0.,0.)
                elif failure == 'no_stop': stopped = False
                elif failure == 'stale': at = 10.01
                elif failure == 'expired': now = c.until
                elif failure == 'identity': c.plan['config_id'] = 'different-model'
                self.assertFalse(c.prepare_dispatch(feedback(q,at,speed),now,stopped))
                self.assertEqual(c.phase,'FAILED')
                self.assertTrue(c.stop_required)
                self.assertEqual(c.command_count,0)
                self.assertIsNone(c.next_frame())
        c = self.moving()
        q = list(self.q)
        q[2] -= math.radians(.006)
        q[0] += math.radians(.003)
        f = feedback(q,10.20)
        self.assertTrue(c.prepare_dispatch(f,10.20,True))
        self.assertEqual(c.motion_start,tuple(q))
        self.assertEqual(c.best_joint,q[2])
        self.assertIs(c.last_feedback,f)
        c.mark_attempt('motion',10.20)
        self.assertFalse(c.prepare_dispatch(f,10.20,True))
        self.assertEqual(c.command_count,1)

    def test_single_small_violation_target_only_changes_offending_joint(self):
        d = diagnose_limits(self.q, self.config)
        self.assertTrue(d['eligible'])
        self.assertEqual(d['joint_index'], 2)
        self.assertAlmostEqual(d['target_deg'][2], -176.96)
        self.assertEqual([d['target_mdeg'][j] for j in (0,1,3,4,5)], [-4349,88786,30677,-13555,-31418])
        for q in (radians((-179.1, 0, 0, 0, 0, 0)), (0.,)*6):
            self.assertFalse(diagnose_limits(q, self.config)['eligible'])
        high = radians((178.2, 0, 0, 0, 0, 0))
        self.assertEqual(diagnose_limits(high, self.config)['direction'], -1)

    def test_stopped_fresh_native_feedback_and_three_stable_samples_required(self):
        c = RecoveryControl(self.config)
        self.assertFalse(c.request(10.15, 10., feedback(self.q, 10.), False)[0])
        self.assertFalse(c.request(10.15, 10., feedback(self.q, 9.), True)[0])
        self.assertFalse(c.request(10.15, 10., feedback(self.q, 10., None), True)[0])
        self.assertTrue(c.request(10.15, 10., feedback(self.q, 10.), True)[0])
        for t in (10.01, 10.09):
            self.poll(c, t, self.q, stop_complete=True)
        self.assertEqual(c.phase, 'WAITING_STOP')
        c.renew(10.30, 10.16)
        c.poll(10.16, feedback(self.q, 10.09), stop_complete=True)
        self.assertEqual(c.phase, 'WAITING_STOP')
        self.poll(c, 10.17, self.q, stop_complete=True)
        self.assertEqual(c.phase, 'PLANNING')

    def test_real_start_not_clipped_and_all_collision_points_checked(self):
        c = self.planning()
        job = c.plan_job(feedback(self.q, 10.18), 10.18)
        result = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertEqual(self.seen[0], self.q)
        self.assertLess(self.seen[0][2], self.config.controller_lower[2])
        self.assertEqual(len(self.seen), result['samples'])
        outer_index = self.seen.index(job['checked_outer_start'])
        for path in (self.seen[:outer_index], self.seen[outer_index:]):
            self.assertTrue(all(a[2] <= b[2] for a,b in zip(path,path[1:])))
        self.assertTrue(self.config.in_bounds(self.seen[-1]))
        self.planner.collision_check = lambda q: False
        with self.assertRaisesRegex(ValueError, '碰撞'):
            plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        with self.assertRaises(TimeoutError):
            plan_recovery(self.planner, self.config, job, clock=lambda: job['deadline'])

    def test_plan_start_drift_or_increased_violation_rejected(self):
        for index, delta in ((0, .02), (2, -.011)):
            c = self.planning()
            job = c.plan_job(feedback(self.q, 10.18), 10.18)
            result = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
            q = list(self.q); q[index] += math.radians(delta)
            self.assertFalse(c.accept_plan(job, result, feedback(q, 10.19), 10.19))
            self.assertEqual(c.phase, 'FAILED')
            self.assertTrue(c.stop_required)
        # The actual planning snapshot, not an earlier stopped sample, seeds
        # the millidegree hold targets for all other joints.
        c = self.planning()
        q = list(self.q); q[0] += math.radians(.001)
        job = c.plan_job(feedback(q, 10.18), 10.18)
        result = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertTrue(c.accept_plan(job, result, feedback(q, 10.19), 10.19))

    def test_outward_noise_requires_checked_envelope_and_never_expands_one_degree_domain(self):
        c = self.planning()
        job = c.plan_job(feedback(self.q, 10.18), 10.18)
        result = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        q = list(self.q); q[2] -= math.radians(.006)
        self.assertIn(job['checked_outer_start'], self.seen)
        self.assertTrue(c.accept_plan(job, result, feedback(q,10.19),10.19))
        self.assertEqual(c.motion_start, tuple(q))
        c = self.planning()
        job = c.plan_job(feedback(self.q,10.18),10.18)
        result = plan_recovery(self.planner,self.config,job,clock=lambda:10.18)
        result.pop('checked_outer_start')
        self.assertFalse(c.accept_plan(job,result,feedback(q,10.19),10.19))
        near_domain = list(self.q); near_domain[2] = self.config.lower[2]-math.radians(.999)
        c = self.planning()
        job = c.plan_job(feedback(near_domain,10.18),10.18)
        self.assertAlmostEqual(job['checked_outer_start'][2], self.config.lower[2]-math.radians(1.))
        result = plan_recovery(self.planner,self.config,job,clock=lambda:10.18)
        outside = list(near_domain); outside[2] -= math.radians(.002)
        self.assertFalse(c.accept_plan(job,result,feedback(outside,10.19),10.19))

    def test_single_movej_three_percent_ack_arrival_idle_and_real_samples(self):
        c = self.moving()
        kind, wire = c.next_frame()
        frame = json.loads(wire)
        self.assertEqual((kind,frame['command'],frame['v']), ('motion','movej',3))
        c.mark_attempt(kind, 10.20)
        self.assertIsNone(c.next_frame())
        with self.assertRaises(RuntimeError): c.mark_attempt('motion', 10.21)
        c.receive({'command':'movej','receive_state':True}, 10.21)
        c.receive({'state':'current_trajectory_state','device':0,'trajectory_state':True}, 10.22)
        for t in (10.24,10.25): self.poll(c,t)
        self.assertIsNone(c.next_frame())
        self.poll(c,10.26)
        self.assertEqual(c.next_frame()[0], 'query')
        c.mark_attempt('query',10.27)
        self.assertEqual(c.phase,'MOVING')
        c.receive({'command':'get_arm_current_trajectory','type':'none'},10.28)
        self.poll(c,10.29)
        self.assertEqual(c.phase,'COMPLETED')
        self.assertTrue(c.snapshot()['requires_recenter'])
        self.assertEqual(c.command_count,1)

    def test_rejection_unknown_ack_and_cancellation_never_replay(self):
        for mode in ('negative','late_ack','no_ack','cancel','health','lease'):
            c = self.moving(); c.mark_attempt('motion',10.20)
            if mode=='negative':
                c.receive({'command':'movej','receive_state':True},10.21)
                c.receive({'command':'movej','receive_state':False},10.22)
            elif mode=='late_ack': c.receive({'command':'movej','receive_state':True},10.71)
            elif mode=='cancel': c.cancel('STOP')
            elif mode=='health': self.poll(c,10.22,self.q,health='transport lost')
            elif mode=='lease': c.poll(10.33,feedback(self.q,10.33),None)
            else:
                for t in (10.30,10.40,10.50,10.60,10.71): self.poll(c,t,self.q)
            self.assertIn(c.phase,('FAILED','CANCELLED'),mode)
            self.assertTrue(c.stop_required,mode)
            self.assertIsNone(c.next_frame(),mode)
            self.assertFalse(c.request(10.85,10.72,feedback(self.q,10.72),True)[0])
            c.stopped()
            self.assertFalse(c.active)

    def test_native_overspeed_other_joint_motion_or_outward_reversal_stops(self):
        for fault in ('speed','other','outward'):
            c=self.moving(); c.mark_attempt('motion',10.20)
            q=list(self.q); speed=[0.]*6
            if fault=='speed': speed[2]=20.
            elif fault=='other': q[0]+=math.radians(.03)
            else: q[2]-=math.radians(.02)
            c.poll(10.21,feedback(q,10.21,speed))
            self.assertEqual(c.phase,'FAILED')
            self.assertTrue(c.stop_required)

    def test_reordered_feedback_and_late_idle_cannot_complete(self):
        c=self.moving(); c.mark_attempt('motion',10.20)
        c.receive({'command':'movej','receive_state':True},10.21)
        c.receive({'state':'current_trajectory_state','device':0,'trajectory_state':True},10.22)
        for t in (10.24,10.25,10.26): self.poll(c,t)
        c.mark_attempt('query',10.27)
        c.receive({'command':'get_arm_current_trajectory','type':'none'},10.28)
        c.renew(10.44,10.29)
        c.poll(10.29,feedback(c.target,10.255))
        self.assertEqual(c.phase,'MOVING')
        self.assertEqual(c.near_samples,0)
        c.trajectory_none=False
        c.receive({'command':'get_arm_current_trajectory','type':'none'},10.78)
        self.assertEqual(c.phase,'FAILED')

    def test_loss_of_stationarity_during_plan_or_before_dispatch_cancels(self):
        c = self.planning()
        c.poll(10.18, feedback(self.q,10.18), stop_complete=False)
        self.assertEqual(c.phase,'FAILED')
        c = self.planning()
        job = c.plan_job(feedback(self.q,10.18),10.18)
        result = plan_recovery(self.planner,self.config,job,clock=lambda:10.18)
        self.assertFalse(c.accept_plan(job,result,feedback(self.q,10.19,(0.,0.,1.,0.,0.,0.)),10.19))
        c = self.moving()
        c.poll(10.20,feedback(self.q,10.20,(0.,0.,1.,0.,0.,0.)),stop_complete=True)
        self.assertEqual(c.phase,'FAILED')
        self.assertEqual(c.command_count,0)
        self.assertIsNone(c.next_frame())


if __name__ == '__main__':
    unittest.main()
