"""RF half-millidegree feedback regressions; pure task logic, no device I/O."""
import hashlib
import itertools
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from realman_limit_recovery import RecoveryConfig, RecoveryControl, diagnose_limits, plan_recovery
from realman_joint_limits import COMMAND_LIMIT_MARGIN_RAD, feedback_inside
from realman_stow import StowConfig, plan_stow


LOWER = (-3.106,)*5+(-6.28,)
UPPER = (3.106, 3.106, 2.5307, 3.106, 3.106, 6.28)
HARD_LOW = (-178000,)*5+(-360000,)
HARD_HIGH = (178000, 178000, 145000, 178000, 178000, 360000)


def radians_mdeg(values):
    return tuple(math.radians(v/1000.) for v in values)


def feedback(q, at):
    return SimpleNamespace(joints=tuple(q), at=at, joint_speed_deg_s=(0.,)*6,
                           blocker=lambda now: None)


class RecoveryFeedbackPrecisionTests(unittest.TestCase):
    def setUp(self):
        self.config = RecoveryConfig(LOWER, UPPER, radians_mdeg(HARD_LOW),
                                     radians_mdeg(HARD_HIGH), 'fixture')
        self.seen = []
        self.planner = SimpleNamespace(ik=SimpleNamespace(offsets=(0.,)*6),
            collision_check=lambda q: self.seen.append(q) or True)

    def mixed_start(self):
        q = [0.]*6
        q[2] = LOWER[2]-math.radians(.2)
        q[3] = math.radians(177.961)
        return tuple(q)

    def moving(self, q=None):
        q = self.mixed_start() if q is None else tuple(q)
        c = RecoveryControl(self.config)
        self.assertTrue(c.request(10.15, 10., feedback(q, 10.), True)[0])
        for t in (10.01, 10.09, 10.17):
            self.assertTrue(c.renew(t+.15, t))
            c.poll(t, feedback(q, t), stop_complete=True)
        self.assertEqual(c.phase, 'PLANNING')
        job = c.plan_job(feedback(q, 10.18), 10.18)
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertTrue(c.accept_plan(job, plan, feedback(q, 10.19), 10.19))
        self.assertTrue(c.prepare_dispatch(feedback(q, 10.20), 10.20, True))
        return c, job, plan

    def poll(self, control, t, q):
        self.assertTrue(control.renew(t+.15, t))
        control.poll(t, feedback(q, t))

    def test_half_lsb_is_boundary_candidate_but_never_automatically_requests_motion(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                q = [0.]*6
                bound = LOWER[index] if side < 0 else UPPER[index]
                q[index] = bound+side*math.radians(.0004)
                result = diagnose_limits(q, self.config)
                self.assertTrue(result['eligible'])
                self.assertTrue(result['boundary_only'])
                self.assertEqual(result['joint_indices'], [index])
                self.assertIn('处于反馈波动边界区', result['reason'])
                self.assertNotIn('超出', result['reason'])
                self.assertTrue(feedback_inside(q[index], LOWER[index], UPPER[index]))
                control = RecoveryControl(self.config)
                control.poll(10., feedback(q, 10.), stop_complete=True)
                self.assertEqual(control.phase, 'IDLE')
                self.assertEqual(control.command_count, 0)
                self.assertIsNone(control.next_frame())
                self.assertTrue(control.request(10.15, 10., feedback(q, 10.), True)[0])
                self.assertEqual(control.phase, 'WAITING_STOP')
                self.assertIsNone(control.next_frame())

    def test_real_excess_is_still_recoverable_on_all_six_axes_and_both_sides(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                q = [0.]*6
                bound = LOWER[index] if side < 0 else UPPER[index]
                q[index] = bound+side*math.radians(.001)
                result = diagnose_limits(q, self.config)
                self.assertTrue(result['eligible'])
                self.assertFalse(result['boundary_only'])
                self.assertEqual(result['joint_indices'], [index])
                self.assertTrue(self.config.in_bounds(radians_mdeg(result['target_mdeg'])))
                self.assertIn('%.6f' % result['excess_deg'], result['reason'])

    def test_recorded_j4_edge_and_next_integer_feedback_are_distinguished(self):
        q = [0.]*6
        q[3] = math.radians(177.961)
        self.assertTrue(diagnose_limits(q, self.config)['eligible'])
        self.assertTrue(diagnose_limits(q, self.config)['boundary_only'])
        self.assertFalse(self.config.in_bounds(q))  # Command policy stays exact.
        self.assertTrue(self.config.in_controller_bounds(q))
        q[3] = math.radians(177.962)
        self.assertEqual(diagnose_limits(q, self.config)['joint_indices'], [3])
        self.assertFalse(diagnose_limits(q, self.config)['boundary_only'])

    def test_hardware_bounds_are_not_relaxed_when_model_and_controller_coincide(self):
        config = RecoveryConfig(LOWER, UPPER)
        q = [0.]*6
        q[3] = UPPER[3]+math.radians(.0003)
        self.assertFalse(config.in_bounds(q))
        self.assertFalse(config.in_controller_bounds(q))
        self.assertEqual(diagnose_limits(q, config)['joint_indices'], [3])
        self.assertFalse(diagnose_limits(q, config)['boundary_only'])

    def test_mixed_true_violation_and_rounding_edge_preserve_raw_path_and_strict_target(self):
        control, job, plan = self.moving()
        self.assertEqual(job['joint_indices'], [2, 3])
        self.assertEqual(control.stage_count, 2)
        self.assertEqual(plan['active_joint_index'], 2)
        self.assertEqual(plan['measured'], self.mixed_start())
        self.assertIn(self.mixed_start(), self.seen)
        self.assertEqual(control.stage_target_mdeg[3], 177960)
        self.assertTrue(self.config.in_bounds(control.target))
        self.assertLessEqual(abs(control.target[3]-self.mixed_start()[3]), math.radians(.001)+1e-12)
        wire = json.loads(control.next_frame()[1])
        self.assertEqual(wire['joint'][3], 177960)
        self.assertEqual(wire['v'], 3)
        self.assertEqual(control.command_count, 0)

    def test_pending_boundary_axis_jitter_allows_remaining_explicit_recovery_stage(self):
        control, unused_job, unused_plan = self.moving()
        control.mark_attempt('motion', 10.20)
        control.receive({'command':'movej', 'receive_state':True}, 10.21)
        control.receive({'state':'current_trajectory_state', 'device':0, 'trajectory_state':True}, 10.22)
        q = list(control.target)
        q[3] = math.radians(177.961)
        for t in (10.24, 10.25, 10.26):
            self.poll(control, t, q)
            self.assertEqual(control.phase, 'MOVING')
        self.assertEqual(control.next_frame()[0], 'query')
        control.mark_attempt('query', 10.27)
        control.receive({'command':'get_arm_current_trajectory', 'type':'none'}, 10.28)
        self.poll(control, 10.29, q)
        self.assertEqual(control.phase, 'WAITING_STOP')
        self.assertEqual(control.command_count, 1)
        self.assertEqual(control.stage_index, 1)
        self.assertTrue(control.stop_required)
        control.stopped()
        for t in (10.30, 10.38, 10.46):
            self.assertTrue(control.renew(t+.15, t))
            control.poll(t, feedback(q, t), stop_complete=True)
        self.assertEqual(control.phase, 'PLANNING')
        job = control.plan_job(feedback(q, 10.47), 10.47)
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.47)
        self.assertEqual(plan['active_joint_index'], 3)
        self.assertTrue(control.accept_plan(job, plan, feedback(q, 10.48), 10.48))
        self.assertTrue(control.prepare_dispatch(feedback(q, 10.49), 10.49, True))
        self.assertEqual(control.stage_target_mdeg[3], 176960)
        control.mark_attempt('motion', 10.49)
        control.receive({'command':'movej', 'receive_state':True}, 10.50)
        control.receive({'state':'current_trajectory_state', 'device':0, 'trajectory_state':True}, 10.51)
        for t in (10.53, 10.54, 10.55):
            self.poll(control, t, control.target)
        control.mark_attempt('query', 10.56)
        control.receive({'command':'get_arm_current_trajectory', 'type':'none'}, 10.57)
        self.poll(control, 10.58, control.target)
        self.assertEqual(control.phase, 'COMPLETED')
        self.assertEqual(control.command_count, 2)
        self.assertFalse(diagnose_limits(control.target, self.config)['eligible'])

    def test_new_true_excess_in_non_candidate_joint_still_cancels(self):
        start = list(self.mixed_start())
        start[4] = UPPER[4]-math.radians(.015)
        control, unused_job, unused_plan = self.moving(start)
        control.mark_attempt('motion', 10.20)
        control.receive({'command':'movej', 'receive_state':True}, 10.21)
        q = list(control.target)
        q[4] = math.radians(177.962)
        self.poll(control, 10.22, q)
        self.assertEqual(control.phase, 'FAILED')
        self.assertIn('J5', control.reason)
        self.assertTrue(control.stop_required)
        self.assertIsNone(control.next_frame())

    def test_raw_quantized_start_collision_is_not_suppressed(self):
        control, job, unused_plan = self.moving()
        self.planner.collision_check = lambda q: q[3] <= UPPER[3]
        with self.assertRaisesRegex(ValueError, '碰撞'):
            plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertEqual(control.command_count, 0)

    def test_inside_boundary_band_on_all_six_axes_both_sides_offers_explicit_retreat(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                q = [0.]*6
                bound = LOWER[index] if side < 0 else UPPER[index]
                q[index] = bound-side*COMMAND_LIMIT_MARGIN_RAD*.5
                result = diagnose_limits(q, self.config)
                self.assertTrue(result['eligible'])
                self.assertTrue(result['boundary_only'])
                self.assertEqual(result['joint_indices'], [index])
                self.assertEqual(result['directions'], [-side])
                self.assertEqual(result['excess_deg'], 0.)
                self.assertIn('接近下限' if side < 0 else '接近上限', result['reason'])
                self.assertNotIn('超出', result['reason'])
                goal = radians_mdeg(result['target_mdeg'])
                self.assertGreaterEqual(-side*(goal[index]-bound), math.radians(1.)-1e-12)
                control, job, unused = self.moving(q)
                self.assertEqual(job['measured'], tuple(q))
                self.assertIn(tuple(q), self.seen)
                self.assertEqual(json.loads(control.next_frame()[1])['v'], 3)
                self.assertEqual(control.command_count, 0)

    def test_boundary_band_is_exactly_shared_command_margin_not_a_wider_region(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            bound = LOWER[index] if side < 0 else UPPER[index]
            q = [0.]*6
            q[index] = bound-side*COMMAND_LIMIT_MARGIN_RAD
            self.assertEqual(diagnose_limits(q, self.config)['joint_indices'], [index])
            q[index] -= side*math.radians(.0001)
            self.assertFalse(diagnose_limits(q, self.config)['eligible'])
            q[index] = bound-side*math.radians(1.)
            self.assertFalse(diagnose_limits(q, self.config)['eligible'])

    def test_recorded_j4_jitter_keeps_same_candidate_and_target_across_preflight(self):
        for degrees in (177.956, 177.957, 177.958, 177.959, 177.960, 177.961, 177.962, 177.963):
            q = [0.]*6
            q[3] = math.radians(degrees)
            result = diagnose_limits(q, self.config)
            self.assertTrue(result['eligible'])
            self.assertEqual(result['joint_indices'], [3])
            self.assertEqual(result['directions'], [-1])
            self.assertEqual(result['target_mdeg'][3], 176960)
            self.assertAlmostEqual(result['excess_deg'], max(0., degrees-math.degrees(UPPER[3])))
        control = RecoveryControl(self.config)
        def q(degrees):
            return (0., 0., 0., math.radians(degrees), 0., 0.)
        self.assertTrue(control.request(10.15, 10., feedback(q(177.959), 10.), True)[0])
        for t, degrees in ((10.01, 177.956), (10.09, 177.963), (10.17, 177.959)):
            control.renew(t+.15, t)
            control.poll(t, feedback(q(degrees), t), stop_complete=True)
        self.assertEqual(control.phase, 'PLANNING')
        job = control.plan_job(feedback(q(177.956), 10.18), 10.18)
        self.assertEqual(job['measured'], q(177.956))
        plan = plan_recovery(self.planner, self.config, job, clock=lambda: 10.18)
        self.assertIn(q(177.956), self.seen)
        self.assertTrue(control.accept_plan(job, plan, feedback(q(177.963), 10.19), 10.19))
        self.assertTrue(control.prepare_dispatch(feedback(q(177.959), 10.20), 10.20, True))
        self.assertEqual(control.command_count, 0)
        self.assertEqual(control.stage_target_mdeg[3], 176960)

    def test_over_one_degree_still_rejects_entire_request_with_boundary_candidate(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            q = [0.]*6
            bound = LOWER[index] if side < 0 else UPPER[index]
            q[index] = bound+side*math.radians(1.001)
            other = (index+1) % 6
            q[other] = UPPER[other]-math.radians(.005)
            result = diagnose_limits(q, self.config)
            self.assertFalse(result['eligible'])
            self.assertEqual(result['joint_indices'], sorted((index, other)))
            self.assertIn('超过1°恢复范围', result['reason'])
            control = RecoveryControl(self.config)
            self.assertFalse(control.request(10.15, 10., feedback(q, 10.), True)[0])
            self.assertEqual(control.command_count, 0)
            self.assertIsNone(control.next_frame())

    def test_completed_boundary_retreat_needs_no_further_recovery_and_stays_explicit(self):
        q = [0.]*6
        q[3] = math.radians(177.959)
        control, unused_job, unused_plan = self.moving(q)
        self.assertTrue(control.snapshot()['boundary_only'])
        control.mark_attempt('motion', 10.20)
        control.receive({'command':'movej', 'receive_state':True}, 10.21)
        control.receive({'state':'current_trajectory_state', 'device':0, 'trajectory_state':True}, 10.22)
        for t in (10.24, 10.25, 10.26):
            self.poll(control, t, control.target)
        control.mark_attempt('query', 10.27)
        control.receive({'command':'get_arm_current_trajectory', 'type':'none'}, 10.28)
        self.poll(control, 10.29, control.target)
        self.assertEqual(control.phase, 'COMPLETED')
        self.assertTrue(control.snapshot()['requires_recenter'])
        self.assertEqual(control.command_count, 1)
        self.assertFalse(diagnose_limits(control.target, self.config)['eligible'])
        self.assertFalse(control.request(10.45, 10.30, feedback(control.target, 10.30), True)[0])
        self.assertEqual(control.command_count, 1)

    def test_new_boundary_candidate_during_preflight_still_requires_new_explicit_request(self):
        q = [0.]*6
        q[3] = math.radians(177.959)
        q[4] = UPPER[4]-math.radians(.015)
        control, unused_job, unused_plan = self.moving(q)
        q[4] = UPPER[4]-math.radians(.008)
        self.assertFalse(control.prepare_dispatch(feedback(q, 10.21), 10.21, True))
        self.assertEqual(control.phase, 'FAILED')
        self.assertEqual(control.command_count, 0)
        self.assertIsNone(control.next_frame())


class StowFeedbackPrecisionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        manifest = b'{"fixture":"feedback-precision"}'
        (root/'manifest.json').write_bytes(manifest)
        profile = SimpleNamespace(root=root, data=dict(product='RML63III-6FB',
            controller_joint_limits_mdeg=dict(lower=list(HARD_LOW), upper=list(HARD_HIGH))))
        self.seen = []
        self.planner = SimpleNamespace(model_profile=profile,
            ik=SimpleNamespace(lower=LOWER, upper=UPPER, offsets=(0.,)*6),
            collision_check=lambda q: self.seen.append(q) or True)
        self.data = dict(schema=1, product='RML63III-6FB', source='user_adjusted_current_pose',
            captured_at='fixture', command_speed_percent=80,
            model_manifest_sha256=hashlib.sha256(manifest).hexdigest(), joint_mdeg=[0]*6)

    def config(self):
        return StowConfig(self.data, self.planner, 'fixture')

    def plan(self, start, config=None):
        return plan_stow(self.planner, self.config() if config is None else config,
            dict(measured=tuple(start), deadline=20., serial=1), clock=lambda: 10.)

    def test_all_axes_allow_quantized_start_but_preserve_raw_collision_path(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                bound = LOWER[index] if side < 0 else UPPER[index]
                q = [0.]*6
                q[index] = bound+side*math.radians(.0004)
                self.data['joint_mdeg'] = [0]*6
                self.data['joint_mdeg'][index] = round(math.degrees(bound-side*math.radians(1.))*1000)
                self.seen.clear()
                result = self.plan(q)
                self.assertEqual(result['measured'], tuple(q))
                self.assertEqual(self.seen[0], tuple(q))
                self.assertEqual(result['points'], (tuple(self.data['joint_mdeg']),))

    def test_recorded_j4_start_is_allowed_but_next_integer_is_rejected(self):
        self.data['joint_mdeg'][3] = 176960
        q = [0.]*6
        q[3] = math.radians(177.961)
        self.plan(q)
        self.assertEqual(self.seen[0], tuple(q))
        q[3] = math.radians(177.962)
        with self.assertRaisesRegex(ValueError, '模型限位'):
            self.plan(q)

    def test_quantized_outside_value_is_never_accepted_as_saved_target(self):
        self.data['joint_mdeg'][3] = 177961
        with self.assertRaisesRegex(ValueError, '模型限位'):
            self.config()
        self.data['joint_mdeg'][3] = 176960
        config = self.config()
        config.target = tuple(math.radians(177.961) if i == 3 else 0. for i in range(6))
        with self.assertRaisesRegex(ValueError, '模型限位'):
            self.plan((0.,)*6, config)
        self.assertEqual(self.seen, [])

    def test_real_model_excess_and_hardware_excess_still_reject_start(self):
        for index, side in itertools.product(range(6), (-1, 1)):
            with self.subTest(joint=index+1, side=side):
                q = [0.]*6
                bound = LOWER[index] if side < 0 else UPPER[index]
                q[index] = bound+side*math.radians(.001)
                with self.assertRaisesRegex(ValueError, '模型限位'):
                    self.plan(q)
                hard = HARD_LOW[index] if side < 0 else HARD_HIGH[index]
                q[index] = math.radians((hard+side)/1000.)
                with self.assertRaisesRegex(ValueError, '控制器限位'):
                    self.plan(q)

    def test_quantization_tolerance_does_not_skip_collision_failure(self):
        self.data['joint_mdeg'][3] = 176960
        q = [0.]*6
        q[3] = math.radians(177.961)
        self.planner.collision_check = lambda q: q[3] <= UPPER[3]
        with self.assertRaisesRegex(ValueError, '碰撞'):
            self.plan(q)


if __name__ == '__main__':
    unittest.main()
