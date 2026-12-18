"""RF 0.5-degree margin recovery coverage; pure state machines, no device I/O."""
import itertools
import json
import math
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np

from realman_joint_limits import (COMMAND_LIMIT_MARGIN_RAD, RECOVERY_TRIGGER_MARGIN_RAD,
                                 command_bounds)
from realman_limit_recovery import (RecoveryConfig, RecoveryControl, diagnose_limits,
                                    plan_recovery, REACHED, SPEED_PERCENT, MAX_EXCESS)
from realman_recovery_backend import LimitRecoveryBackendMixin


LOWER = (-3.106,)*5+(-6.28,)
UPPER = (3.106, 3.106, 2.5307, 3.106, 3.106, 6.28)
HARD_LOW = (-178000,)*5+(-360000,)
HARD_HIGH = (178000, 178000, 145000, 178000, 178000, 360000)


def rad_mdeg(values):
    return tuple(math.radians(value/1000.) for value in values)


def feedback(q, at):
    return SimpleNamespace(joints=tuple(q), at=at, joint_speed_deg_s=(0.,)*6,
                           blocker=lambda now: None)


def configuration():
    return RecoveryConfig(LOWER, UPPER, rad_mdeg(HARD_LOW), rad_mdeg(HARD_HIGH), 'fixture')


def boundary_pose(index, side, distance_deg):
    q = [0.]*6
    bound = LOWER[index] if side < 0 else UPPER[index]
    q[index] = bound-side*math.radians(distance_deg)
    return tuple(q)


class Margin05RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.config = configuration()
        self.seen = []
        self.planner = SimpleNamespace(ik=SimpleNamespace(offsets=(0.,)*6),
            collision_check=lambda q: self.seen.append(q) or True)
        for name in ('socket.socket', 'threading.Thread.start'):
            context = patch(name, side_effect=AssertionError('device I/O forbidden'))
            context.start()
            self.addCleanup(context.stop)

    def moving(self, q):
        control = RecoveryControl(self.config)
        self.assertTrue(control.request(10.15, 10., feedback(q, 10.), True)[0])
        for t in (10.01, 10.09, 10.17):
            self.assertTrue(control.renew(t+.15, t))
            control.poll(t, feedback(q, t), stop_complete=True)
        self.assertEqual(control.phase, 'PLANNING')
        job = control.plan_job(feedback(q, 10.18), 10.18)
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertTrue(control.accept_plan(job, plan, feedback(q, 10.19), 10.19))
        self.assertTrue(control.prepare_dispatch(feedback(q, 10.20), 10.20, True))
        return control, job, plan

    def poll(self, control, at, q):
        self.assertTrue(control.renew(at+.15, at))
        control.poll(at, feedback(q, at))

    def finish_stage(self, control, at, q):
        control.mark_attempt('motion', at)
        control.receive({'command':'movej', 'receive_state':True}, at+.01)
        control.receive({'state':'current_trajectory_state', 'device':0, 'trajectory_state':True}, at+.02)
        for delta in (.04, .05, .06):
            self.poll(control, at+delta, q)
        self.assertEqual(control.next_frame()[0], 'query')
        control.mark_attempt('query', at+.07)
        control.receive({'command':'get_arm_current_trajectory', 'type':'none'}, at+.08)
        self.poll(control, at+.09, q)

    def test_half_degree_candidates_on_all_six_axes_and_both_sides(self):
        self.assertAlmostEqual(math.degrees(RECOVERY_TRIGGER_MARGIN_RAD), .5)
        for index, side, distance in itertools.product(range(6), (-1, 1), (0., .1, .499, .5)):
            with self.subTest(joint=index+1, side=side, distance=distance):
                q = boundary_pose(index, side, distance)
                result = diagnose_limits(q, self.config)
                self.assertTrue(result['eligible'])
                self.assertTrue(result['boundary_only'])
                self.assertEqual(result['joint_indices'], [index])
                self.assertEqual(result['directions'], [-side])
                self.assertEqual(result['excess_deg'], 0.)
                self.assertIn('接近下限' if side < 0 else '接近上限', result['reason'])
                goal = rad_mdeg(result['target_mdeg'])
                bound = LOWER[index] if side < 0 else UPPER[index]
                self.assertGreaterEqual(-side*(goal[index]-bound), math.radians(1.)-1e-12)
                self.assertTrue(self.config.in_bounds(goal))

    def test_normal_region_has_no_candidate_and_does_not_request_motion(self):
        for index, side, distance in itertools.product(range(6), (-1, 1), (.5001, .75, 1.)):
            q = boundary_pose(index, side, distance)
            result = diagnose_limits(q, self.config)
            self.assertFalse(result['eligible'])
            self.assertEqual(result['joint_indices'], [])
            self.assertIsNone(result['target_mdeg'])
            control = RecoveryControl(self.config)
            control.poll(10., feedback(q, 10.), stop_complete=True)
            self.assertEqual(control.phase, 'IDLE')
            self.assertEqual(control.command_count, 0)
            self.assertIsNone(control.next_frame())
            self.assertFalse(control.request(10.15, 10., feedback(q, 10.), True)[0])

    def test_recovery_trigger_has_independent_semantics_from_follow_margin(self):
        self.assertAlmostEqual(math.degrees(COMMAND_LIMIT_MARGIN_RAD), .5)
        bounds_before = command_bounds(LOWER[3], UPPER[3])
        q = boundary_pose(3, 1, .25)
        self.assertTrue(diagnose_limits(q, self.config)['eligible'])
        with patch('realman_limit_recovery.RECOVERY_TRIGGER_MARGIN_RAD', math.radians(.125)):
            self.assertFalse(diagnose_limits(q, self.config)['eligible'])
            self.assertEqual(command_bounds(LOWER[3], UPPER[3]), bounds_before)
        self.assertTrue(diagnose_limits(q, self.config)['eligible'])

    def test_candidate_disappearing_across_half_degree_boundary_cancels_before_planning(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            q = boundary_pose(index, side, .499)
            control = RecoveryControl(self.config)
            self.assertTrue(control.request(10.15, 10., feedback(q, 10.), True)[0])
            changed = boundary_pose(index, side, .501)
            for t in (10.01, 10.09, 10.17):
                control.renew(t+.15, t)
                control.poll(t, feedback(changed, t), stop_complete=True)
            self.assertEqual(control.phase, 'FAILED')
            self.assertTrue(control.stop_required)
            self.assertEqual(control.command_count, 0)
            self.assertIsNone(control.next_frame())

    def test_new_candidate_crossing_half_degree_boundary_requires_new_request(self):
        q = list(boundary_pose(3, 1, .25))
        q[4] = boundary_pose(4, 1, .501)[4]
        control, unused_job, unused_plan = self.moving(q)
        q[4] = boundary_pose(4, 1, .499)[4]
        self.assertFalse(control.prepare_dispatch(feedback(q, 10.21), 10.21, True))
        self.assertEqual(control.phase, 'FAILED')
        self.assertEqual(control.command_count, 0)
        self.assertIsNone(control.next_frame())

    def test_band_start_checks_raw_path_and_retains_original_three_percent_motion(self):
        self.assertEqual(SPEED_PERCENT, 3)
        for index, side in itertools.product(range(6), (-1, 1)):
            q = boundary_pose(index, side, .49)
            self.seen.clear()
            control, job, plan = self.moving(q)
            self.assertEqual(job['measured'], q)
            self.assertEqual(plan['measured'], q)
            self.assertIn(q, self.seen)
            self.assertIn(job['checked_outer_start'], self.seen)
            wire = json.loads(control.next_frame()[1])
            self.assertEqual(wire['v'], 3)
            self.assertEqual(wire['command'], 'movej')
            self.assertEqual(control.command_count, 0)
            for j in range(6):
                if j != index:
                    self.assertEqual(wire['joint'][j], 0)

    def test_one_degree_target_plus_arrival_tolerance_is_follow_legal_and_not_candidate(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                control, unused_job, unused_plan = self.moving(boundary_pose(index, side, .25))
                goal = control.target
                q = list(goal)
                # Use the inward-adjacent float at the exact existing 0.04°
                # arrival tolerance; do not enlarge that comparison for tests.
                q[index] = float(np.nextafter(goal[index]+side*REACHED, goal[index]))
                self.assertAlmostEqual(math.degrees(abs(q[index]-goal[index])), .04)
                self.assertLessEqual(abs(q[index]-goal[index]), REACHED)
                for j, value in enumerate(q):
                    low, high = command_bounds(LOWER[j], UPPER[j])
                    self.assertLessEqual(low, value)
                    self.assertLessEqual(value, high)
                self.assertFalse(diagnose_limits(q, self.config)['eligible'])
                self.finish_stage(control, 10.20, q)
                self.assertEqual(control.phase, 'COMPLETED')
                self.assertEqual(control.command_count, 1)
                self.assertTrue(control.snapshot()['requires_recenter'])
                self.assertFalse(diagnose_limits(q, self.config)['eligible'])

    def test_saved_stow_joint3_and_observed_recovered_joint4_fit_half_degree_follow_bounds(self):
        q = rad_mdeg((-4369, 88740, -176960, 176967, -9975, -31419))
        for i, value in enumerate(q):
            low, high = command_bounds(LOWER[i], UPPER[i])
            self.assertTrue(low <= value <= high, 'J%d' % (i+1))
        self.assertFalse(diagnose_limits(q, self.config)['eligible'])
        self.assertGreater(math.degrees(q[2]-LOWER[2]), .5)
        self.assertGreater(math.degrees(UPPER[3]-q[3]), .5)

    def test_mixed_true_violation_and_near_boundary_use_separate_single_axis_stages(self):
        q = list(boundary_pose(3, 1, .3))
        q[2] = LOWER[2]-math.radians(.2)
        control, job, plan = self.moving(q)
        self.assertEqual(job['joint_indices'], [2, 3])
        self.assertEqual(job['recovery_order'], [2, 3])
        self.assertFalse(control.diagnostic['boundary_only'])
        self.assertEqual([item['boundary_only'] for item in control.diagnostic['violations']], [False, True])
        self.assertEqual(plan['active_joint_index'], 2)
        wire = json.loads(control.next_frame()[1])
        self.assertEqual(wire['joint'][3], round(math.degrees(q[3])*1000))
        first_goal = control.target
        self.finish_stage(control, 10.20, first_goal)
        self.assertEqual(control.phase, 'WAITING_STOP')
        self.assertEqual(control.stage_index, 1)
        self.assertTrue(control.stop_required)
        control.stopped()
        for t in (10.30, 10.38, 10.46):
            control.renew(t+.15, t)
            control.poll(t, feedback(first_goal, t), stop_complete=True)
        self.assertEqual(control.phase, 'PLANNING')
        next_job = control.plan_job(feedback(first_goal, 10.47), 10.47)
        next_plan = plan_recovery(self.planner, self.config, next_job, clock=lambda: 10.47)
        self.assertTrue(control.accept_plan(next_job, next_plan, feedback(first_goal, 10.48), 10.48))
        self.assertTrue(control.prepare_dispatch(feedback(first_goal, 10.49), 10.49, True))
        self.assertEqual(next_plan['active_joint_index'], 3)
        next_wire = json.loads(control.next_frame()[1])
        self.assertEqual(next_wire['joint'][2], wire['joint'][2])
        self.finish_stage(control, 10.49, control.target)
        self.assertEqual(control.phase, 'COMPLETED')
        self.assertEqual(control.command_count, 2)
        self.assertFalse(diagnose_limits(control.target, self.config)['eligible'])

    def test_larger_than_one_degree_real_excess_and_multiple_hard_excess_still_reject(self):
        self.assertAlmostEqual(math.degrees(MAX_EXCESS), 1.)
        for index, side in itertools.product(range(6), (-1, 1)):
            q = boundary_pose(index, side, -1.001)
            result = diagnose_limits(q, self.config)
            self.assertFalse(result['eligible'])
            self.assertIn('超过1°恢复范围', result['reason'])
            control = RecoveryControl(self.config)
            self.assertFalse(control.request(10.15, 10., feedback(q, 10.), True)[0])
            self.assertEqual(control.command_count, 0)
        q = rad_mdeg((0, 0, -178100, 178100, 0, 0))
        result = diagnose_limits(q, self.config)
        self.assertFalse(result['eligible'])
        self.assertIn('同时超出控制器硬限', result['reason'])

    def test_collision_rejection_and_expired_lease_remain_fail_closed(self):
        q = boundary_pose(3, 1, .25)
        control, job, unused = self.moving(q)
        self.planner.collision_check = lambda sample: sample != q
        with self.assertRaisesRegex(ValueError, '碰撞'):
            plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertEqual(control.command_count, 0)
        # Keep the independent I/O watchdog fresh while deliberately allowing
        # the input lease to expire; no renewal or motion attempt is made.
        control.poll(10.25, feedback(q, 10.25), stop_complete=True)
        control.poll(control.until, feedback(q, control.until), stop_complete=True)
        self.assertEqual(control.phase, 'CANCELLED')
        self.assertTrue(control.stop_required)
        self.assertIsNone(control.next_frame())


class SnapshotHarness(LimitRecoveryBackendMixin):
    def __init__(self, q):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.simulation = self._closing = False
        self._last_io = 10.
        self.limit_recovery = RecoveryControl(configuration())
        self._limit_neutral_required = False
        self._limit_completed_at = None
        self._stow_speed_setup_error = None
        self.gripper = SimpleNamespace(model_blocker=None, snapshot=lambda now: {'busy': False})
        self.gate = SimpleNamespace(feedback=feedback(q, 10.), health=lambda now: None,
            stop_complete=lambda now: True, twist=(0.,)*6, pending=None)

    def _native_stow_speed(self, now):
        return self.gate.feedback.joint_speed_deg_s

    def _stow_owned(self):
        return False


class Margin05RecoverySnapshotTests(unittest.TestCase):
    def setUp(self):
        context = patch('realman_recovery_backend.time.monotonic', return_value=10.)
        context.start()
        self.addCleanup(context.stop)
        for name in ('socket.socket', 'threading.Thread.start'):
            context = patch(name, side_effect=AssertionError('device I/O forbidden'))
            context.start()
            self.addCleanup(context.stop)

    def test_idle_snapshot_boundary_only_tracks_current_feedback_in_both_directions(self):
        b = SnapshotHarness((0.,)*6)
        b.limit_recovery.phase = 'COMPLETED'
        b.limit_recovery.diagnostic = diagnose_limits(boundary_pose(3, 1, -0.2), b.limit_recovery.config)
        b.gate.feedback = feedback(boundary_pose(3, 1, .25), 10.)
        state = b.limit_recovery_snapshot(10.)
        self.assertEqual(state['phase'], 'IDLE')
        self.assertTrue(state['can_start'])
        self.assertTrue(state['boundary_only'])
        self.assertTrue(state['violations'][0]['boundary_only'])
        self.assertEqual(state['excess_deg'], 0.)
        self.assertEqual(state['last_result']['phase'], 'COMPLETED')
        b.limit_recovery.diagnostic = diagnose_limits(boundary_pose(3, 1, .25), b.limit_recovery.config)
        b.gate.feedback = feedback(boundary_pose(3, 1, -.002), 10.)
        state = b.limit_recovery_snapshot(10.)
        self.assertTrue(state['can_start'])
        self.assertFalse(state['boundary_only'])
        self.assertFalse(state['violations'][0]['boundary_only'])
        self.assertGreater(state['excess_deg'], 0.)
        b.gate.feedback = feedback((0.,)*6, 10.)
        state = b.limit_recovery_snapshot(10.)
        self.assertFalse(state['can_start'])
        self.assertFalse(state['boundary_only'])
        self.assertEqual(state['joint_indices'], [])
        self.assertIsNone(state['target_deg'])

    def test_active_snapshot_keeps_authorized_identity_and_does_not_claim_second_request(self):
        q = boundary_pose(3, 1, .25)
        b = SnapshotHarness(q)
        self.assertTrue(b.limit_recovery.request(10.15, 10., feedback(q, 10.), True)[0])
        b.gate.feedback = feedback(boundary_pose(3, 1, -.002), 10.)
        state = b.limit_recovery_snapshot(10.)
        self.assertEqual(state['phase'], 'WAITING_STOP')
        self.assertTrue(state['boundary_only'])
        self.assertFalse(state['can_start'])
        self.assertEqual(state['joint_indices'], [3])
        self.assertEqual(state['target_deg'][3], 176.960)
        self.assertEqual(b.limit_recovery.command_count, 0)
        self.assertIsNone(b.limit_recovery.next_frame())


if __name__ == '__main__':
    unittest.main()
