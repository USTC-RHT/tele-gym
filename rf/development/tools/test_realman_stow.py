import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

if os.name == 'nt':
    sys.modules.setdefault('fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None))

from realman_state import ArmFeedback
from realman_stow import (StowConfig, StowControl, plan_stow, PRODUCT,
                          SPEED_PERCENT, REACHED, motion_timeout,
                          MIN_MOTION_TIMEOUT, MAX_MOTION_TIMEOUT)
from realman_motion_backend import RealmanMotionBackend


LOW = [-178000]*5+[-360000]
HIGH = [178000,178000,145000,178000,178000,360000]
SAVED = [-4369,88740,-177911,30352,-9975,-31419]


def feedback(at, joints=None):
    return ArmFeedback(at, tuple(joints or [0.]*6), (True,)*6, (0,)*6, (0,))


class Planner:
    def __init__(self, root):
        data = dict(product=PRODUCT, controller_joint_limits_mdeg=dict(lower=LOW, upper=HIGH),
                    gripper=dict(available=False, collision_geometry='unknown'))
        self.model_profile = SimpleNamespace(root=root, data=data)
        self.ik = SimpleNamespace(lower=[math.radians(v/1000.) for v in LOW],
                                  upper=[math.radians(v/1000.) for v in HIGH], offsets=[0.]*6)
        self.calls = []
        self.collision_check = self.collision

    def collision(self, joints):
        self.calls.append(tuple(joints))
        return True


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        (self.root/'manifest.json').write_bytes(b'{"model":"fixture"}')
        self.model_hash = hashlib.sha256((self.root/'manifest.json').read_bytes()).hexdigest()
        self.planner = Planner(self.root)

    def data(self, target=None):
        return dict(schema=1, product=PRODUCT, source='user_adjusted_current_pose',
                    captured_at='2026-12-09T00:00:00+00:00', joint_mdeg=list(target or SAVED),
                    command_speed_percent=100, model_manifest_sha256=self.model_hash)

    def config(self, target=None):
        return StowConfig(self.data(target), self.planner, 'fixture-config-id')

    def started(self, target=None, now=10.):
        config = self.config(target or [1000,0,0,0,0,0])
        stow = StowControl(config)
        self.assertTrue(stow.request(now+.15, now, feedback(now))[0])
        job = stow.plan_job(feedback(now), now)
        plan = plan_stow(self.planner, config, job, clock=lambda: now)
        self.assertTrue(stow.accept_plan(job, plan, feedback(now), now))
        return stow


class ConfigPlanTests(Fixture):
    def test_preserves_exact_near_limit_saved_target(self):
        config = self.config()
        self.assertEqual(config.target_mdeg, tuple(SAVED))
        self.assertAlmostEqual(config.near_limit, .089)
        self.assertIn('0.089', config.warning)

    def test_rejects_changed_model_identity_and_bad_product(self):
        for change in ({'product':'RML63II'}, {'model_manifest_sha256':'0'*64},
                       {'command_speed_percent':3}, {'command_speed_percent':20},
                       {'command_speed_percent':101}, {'command_speed_percent':100.0}, {'joint_mdeg':[0]*5},
                       {'joint_mdeg':[0,0,-178001,0,0,0]}, {'joint_mdeg':[False]*6}):
            with self.subTest(change=change):
                data = self.data();data.update(change)
                with self.assertRaises(ValueError):
                    StowConfig(data, self.planner, 'bad')

    def test_model_limit_is_not_relaxed_to_reach_saved_pose(self):
        self.planner.ik.lower[2] = math.radians(-177.)
        with self.assertRaises(ValueError):
            self.config()

    def test_environment_missing_and_malformed_disable_only_stow(self):
        with patch.dict(os.environ, {}, clear=True):
            config, reason = StowConfig.from_environment(self.planner)
            self.assertIsNone(config)
        path = self.root/'pose.json';path.write_text('{broken')
        with patch.dict(os.environ, M20_ARM_STOW_CONFIG=str(path)):
            config, reason = StowConfig.from_environment(self.planner)
            self.assertIsNone(config)
            self.assertIn('不可用', reason)

    def test_complete_path_is_checked_but_only_exact_saved_target_is_commanded(self):
        config = self.config()
        job = dict(serial=1, measured=(0.,)*6, deadline=11.)
        result = plan_stow(self.planner, config, job, clock=lambda: 10.)
        self.assertEqual(result['points'], (tuple(SAVED),))
        self.assertGreater(result['samples'], 700)
        self.assertEqual(len(self.planner.calls), result['samples']*2)
        self.assertEqual(result['motion_timeout_s'], motion_timeout(job['measured'],config.target))

    def test_motion_timeout_scales_with_longest_joint_travel_and_is_finite(self):
        self.assertEqual(SPEED_PERCENT,100)
        self.assertEqual(motion_timeout((0.,)*6,(math.radians(1.),0,0,0,0,0)),MIN_MOTION_TIMEOUT)
        start=(0,0,0,0,0,math.radians(-360.))
        goal=(0,0,0,0,0,math.radians(360.))
        self.assertAlmostEqual(motion_timeout(start,goal),14.6)
        with patch('realman_stow.SPEED_PERCENT',20):
            self.assertAlmostEqual(motion_timeout(start,goal),53.)
        self.assertEqual(motion_timeout((0.,)*6,(10000.,0,0,0,0,0)),MAX_MOTION_TIMEOUT)
        for invalid in ((float('nan'),0,0,0,0,0),(0.,)*5):
            with self.assertRaises(ValueError):motion_timeout(invalid,(0.,)*6)

    def test_collision_in_middle_rejects_whole_request(self):
        self.planner.collision_check = lambda q: not (.004 < q[0] < .012)
        config = self.config([1000,0,0,0,0,0])
        with self.assertRaises(ValueError):
            plan_stow(self.planner, config, dict(serial=1,measured=(0.,)*6,deadline=11.),clock=lambda:10.)

    def test_planning_timeout_does_not_return_partial_path(self):
        with self.assertRaises(TimeoutError):
            plan_stow(self.planner, self.config(), dict(serial=1,measured=(0.,)*6,deadline=10.),clock=lambda:10.)


class StateTests(Fixture):
    def test_snapshot_exposes_native_strategy_speed_and_exact_saved_target(self):
        state=StowControl(self.config()).snapshot()
        self.assertTrue(state['available'])
        self.assertFalse(state['active'])
        self.assertEqual(state['execution_mode'],'controller_movej')
        self.assertEqual(state['command_speed_percent'],100)
        self.assertEqual(state['target_deg'],[value/1000. for value in SAVED])
        unavailable=StowControl(None).snapshot()
        self.assertFalse(unavailable['available'])
        self.assertIsNone(unavailable['target_deg'])
        self.assertEqual(unavailable['execution_mode'],'controller_movej')
        self.assertEqual(unavailable['command_speed_percent'],100)

    def test_already_at_saved_pose_still_checks_geometry_and_sends_nothing(self):
        config = self.config()
        stow = StowControl(config)
        current = feedback(10., config.target)
        self.assertTrue(stow.request(10.15,10.,current)[0])
        job = stow.plan_job(current,10.)
        plan = plan_stow(self.planner,config,job,clock=lambda:10.)
        self.assertTrue(stow.accept_plan(job,plan,current,10.))
        self.assertEqual(stow.phase,'COMPLETED')
        self.assertIsNone(stow.next_frame())
        self.assertGreater(len(self.planner.calls),0)
        self.assertEqual(stow.command_count,0)

    def test_duplicate_request_never_replaces_active_operation(self):
        stow = self.started()
        serial = stow.serial
        self.assertFalse(stow.request(10.15,10.,feedback(10.))[0])
        self.assertEqual(stow.serial,serial)

    def test_neutral_lease_renewal_does_not_cancel_motion(self):
        stow = self.started()
        self.assertTrue(stow.renew(10.2,10.05))
        stow.poll(10.1,feedback(10.1),None)
        self.assertEqual(stow.phase,'MOVING')

    def test_expired_lease_cannot_be_revived_by_late_packet(self):
        stow = self.started()
        self.assertFalse(stow.renew(10.31,10.16))
        self.assertEqual(stow.phase,'CANCELLED')
        self.assertIsNone(stow.next_frame())

    def test_late_plan_after_cancel_is_discarded(self):
        config = self.config()
        stow = StowControl(config)
        stow.request(10.15,10.,feedback(10.));job = stow.plan_job(feedback(10.),10.)
        result = plan_stow(self.planner,config,job,clock=lambda:10.)
        stow.cancel('STOP')
        self.assertFalse(stow.accept_plan(job,result,feedback(10.),10.))
        self.assertIsNone(stow.next_frame())

    def test_start_change_rejects_completed_plan(self):
        config=self.config();stow=StowControl(config)
        stow.request(10.15,10.,feedback(10.));job=stow.plan_job(feedback(10.),10.)
        result=plan_stow(self.planner,config,job,clock=lambda:10.)
        self.assertFalse(stow.accept_plan(job,result,feedback(10.,[.02,0,0,0,0,0]),10.))
        self.assertEqual(stow.phase,'FAILED')

    def test_ack_rejection_requires_stop_no_replay(self):
        stow=self.started();stow.mark_attempt('motion',10.)
        stow.receive(dict(command='movej',receive_state=False),10.01)
        self.assertEqual(stow.phase,'FAILED');self.assertTrue(stow.stop_required)
        self.assertIsNone(stow.next_frame())

    def test_late_success_ack_cannot_hide_current_segment_rejection(self):
        stow=self.started();stow.mark_attempt('motion',10.)
        stow.receive(dict(command='movej',receive_state=True),10.01)
        self.assertTrue(stow.accepted)
        stow.receive(dict(command='movej',receive_state=False),10.02)
        self.assertEqual(stow.phase,'FAILED')
        self.assertTrue(stow.stop_required)
        self.assertIsNone(stow.next_frame())

    def test_ack_timeout_and_feedback_fault_require_stop(self):
        for reason in ('timeout','fault'):
            stow=self.started();stow.mark_attempt('motion',10.)
            for i in range(1,7):
                now=10.+i*.1
                stow.renew(now+.15,now)
                stow.poll(now,feedback(now), 'joint fault' if reason=='fault' else None)
                if stow.phase=='FAILED':break
            self.assertEqual(stow.phase,'FAILED');self.assertTrue(stow.stop_required)

    def test_arrival_needs_ack_distinct_feedback_and_final_idle_query(self):
        stow=self.started();stow.mark_attempt('motion',10.)
        goal=stow.config.target
        stow.receive(dict(command='movej',receive_state=True),10.01)
        stow.receive(dict(state='current_trajectory_state',device=0,trajectory_state=True),10.02)
        # Repeated copies of one UDP sample cannot satisfy three-sample arrival.
        for _ in range(3):stow.poll(10.1,feedback(10.1,goal),None)
        self.assertEqual(stow.near_samples,1)
        for now in (10.11,10.12):stow.poll(now,feedback(now,goal),None)
        self.assertEqual(stow.phase,'MOVING')
        kind,frame=stow.next_frame();self.assertEqual(kind,'query')
        self.assertEqual(json.loads(frame)['command'],'get_arm_current_trajectory')
        stow.mark_attempt(kind,10.12)
        stow.receive(dict(state='arm_current_trajectory',type='none'),10.13)
        stow.poll(10.14,feedback(10.14,goal),None)
        self.assertEqual(stow.phase,'COMPLETED')

    def test_joint_error_or_outside_bounds_cannot_complete(self):
        stow=self.started();stow.mark_attempt('motion',10.)
        stow.poll(10.01,feedback(10.01,[4.,0,0,0,0,0]),None)
        self.assertEqual(stow.phase,'FAILED')

    def test_native_move_never_resends_while_ack_or_arrival_pending(self):
        stow=self.started([5000,0,0,0,0,0])
        self.assertEqual(stow.plan['points'],((5000,0,0,0,0,0),))
        kind,raw=stow.next_frame()
        self.assertEqual(kind,'motion')
        self.assertEqual(json.loads(raw),dict(command='movej',joint=[5000,0,0,0,0,0],v=100,r=0,trajectory_connect=0))
        stow.mark_attempt('motion',10.)
        self.assertIsNone(stow.next_frame())
        stow.receive(dict(command='movej',receive_state=True),10.01)
        self.assertIsNone(stow.next_frame())
        with self.assertRaises(RuntimeError):stow.mark_attempt('motion',10.02)
        self.assertEqual(stow.command_count,1)

    def test_old_arrival_midway_cannot_complete_or_create_another_motion(self):
        stow=self.started([90000,0,0,0,0,0]);stow.mark_attempt('motion',10.)
        ack=dict(command='movej',receive_state=True)
        arrival=dict(state='current_trajectory_state',device=0,trajectory_state=True)
        stow.receive(ack,10.01);stow.receive(arrival,10.02)
        # Arrival messages have no request ID, so they cannot replace measured
        # arrival at the complete target or the final trajectory-idle query.
        for now,degrees in ((10.1,15.),(10.2,30.),(10.3,45.),(10.4,60.)):
            stow.renew(now+.15,now)
            stow.poll(now,feedback(now,[math.radians(degrees),0,0,0,0,0]),None)
            self.assertIsNone(stow.next_frame())
            self.assertEqual(stow.command_count,1)
            self.assertEqual(stow.near_samples,0)
        self.assertEqual(stow.index,0)
        self.assertEqual(stow.phase,'MOVING')
        stow.cancel('STOP during native move')
        self.assertTrue(stow.stop_required)

    def test_speed_watchdog_uses_native_hundred_percent_but_rejects_spikes(self):
        stow=self.started([100000,0,0,0,0,0]);stow.mark_attempt('motion',10.)
        stow.receive(dict(command='movej',receive_state=True),10.01)
        stow.renew(10.25,10.1)
        stow.poll(10.1,feedback(10.1,[math.radians(15.),0,0,0,0,0]),None)
        self.assertEqual(stow.phase,'MOVING')
        stow.renew(10.35,10.2)
        stow.poll(10.2,feedback(10.2,[math.radians(55.),0,0,0,0,0]),None)
        self.assertEqual(stow.phase,'FAILED')
        self.assertIn('速度异常',stow.reason)
        self.assertTrue(stow.stop_required)

    def test_whole_move_still_rejects_motion_outside_start_target_joint_range(self):
        stow=self.started([90000,0,0,0,0,0]);stow.mark_attempt('motion',10.)
        stow.receive(dict(command='movej',receive_state=True),10.01)
        # These angles are inside controller limits, but joint 2 was not part
        # of the checked move and cannot leave its 0.2-degree feedback box.
        stow.poll(10.1,feedback(10.1,[math.radians(5.),math.radians(1.),0,0,0,0]),None)
        self.assertEqual(stow.phase,'FAILED')
        self.assertIn('偏离',stow.reason)
        self.assertTrue(stow.stop_required)

    def test_legacy_segmented_plan_cannot_authorize_a_partial_target(self):
        config=self.config([4000,0,0,0,0,0]);stow=StowControl(config)
        stow.request(10.15,10.,feedback(10.));job=stow.plan_job(feedback(10.),10.)
        plan=plan_stow(self.planner,config,job,clock=lambda:10.)
        plan['points']=((2000,0,0,0,0,0),(4000,0,0,0,0,0))
        self.assertFalse(stow.accept_plan(job,plan,feedback(10.),10.))
        self.assertEqual(stow.phase,'FAILED')
        self.assertIsNone(stow.next_frame())

    def test_reordered_away_sample_cannot_reuse_prior_near_count(self):
        stow=self.started();stow.mark_attempt('motion',10.)
        stow.receive(dict(command='movej',receive_state=True),10.01)
        stow.receive(dict(state='current_trajectory_state',device=0,trajectory_state=True),10.02)
        for now in (10.1,10.11,10.12):
            stow.poll(now,feedback(now,stow.config.target),None)
        self.assertEqual(stow.near_samples,3)
        stow.mark_attempt('query',10.12)
        stow.receive(dict(state='arm_current_trajectory',type='none'),10.13)
        stow.poll(10.14,feedback(10.11),None)
        self.assertEqual(stow.phase,'MOVING')
        self.assertEqual(stow.near_samples,0)


class BackendTests(Fixture):
    def backend(self, target=None):
        path=self.root/'pose.json';path.write_text(json.dumps(self.data(target or [1000,0,0,0,0,0])))
        with patch.dict(os.environ,M20_ARM_STOW_CONFIG=str(path)):
            b=RealmanMotionBackend(self.planner,allow_motion=True,calibration_verified=True,
                                   feedback=SimpleNamespace(),gripper_disabled=True)
        b.gate.connected=True;b.gate.feedback=feedback(10.);b._last_io=10.
        b.sent=[]
        b._send=lambda frame: b.sent.append(json.loads(frame)) or len(frame)
        return b

    def plan_backend(self,b):
        with patch('realman_motion_backend.time.monotonic',return_value=10.):
            self.assertTrue(b.request_stow(10.15,10.)[0])
        job=b.stow.plan_job(b.gate.feedback,10.)
        plan=plan_stow(self.planner,b.stow.config,job,clock=lambda:10.)
        self.assertTrue(b.stow.accept_plan(job,plan,b.gate.feedback,10.))

    def test_zero_refresh_owns_gate_without_premature_stop(self):
        b=self.backend();self.plan_backend(b)
        b._stow_io(10.)
        with patch('realman_motion_backend.time.monotonic',return_value=10.05):
            b.submit((0.,)*6,10.2)
        b.gate.feedback=feedback(10.05)
        b._stow_io(10.05)
        self.assertEqual([v['command'] for v in b.sent],['movej'])
        self.assertFalse(b.gate.need_stop)

    def test_single_native_move_progress_and_request_event_keep_one_identity(self):
        b=self.backend([90000,0,0,0,0,0])
        with patch('realman_motion_backend.emit') as emit:
            self.plan_backend(b);b._stow_io(10.)
            b.stow.receive(dict(command='movej',receive_state=True),10.01)
            b.stow.receive(dict(state='current_trajectory_state',device=0,trajectory_state=True),10.02)
            progress=[]
            for step in range(1,7):
                now=10.+step*.1
                with patch('realman_motion_backend.time.monotonic',return_value=now):
                    b.submit((0.,)*6,now+.15)
                b.gate.feedback=feedback(now,[math.radians(step*15.),0,0,0,0,0])
                b._stow_io(now)
                progress.append(b.stow.snapshot()['progress'])
                self.assertEqual([frame['command'] for frame in b.sent],['movej'])
                self.assertEqual(b.stow.phase,'MOVING')
            self.assertEqual(progress,sorted(progress))
            self.assertGreater(progress[0],0.)
            self.assertLess(progress[-1],1.)
            for now in (10.61,10.62):
                b.gate.feedback=feedback(now,b.stow.config.target);b._stow_io(now)
            self.assertEqual([frame['command'] for frame in b.sent],['movej','get_arm_current_trajectory'])
            self.assertEqual(b.stow.phase,'MOVING')
            b.stow.receive(dict(state='arm_current_trajectory',type='none'),10.63)
            b.gate.feedback=feedback(10.64,b.stow.config.target);b._stow_io(10.64)
            self.assertEqual(b.stow.phase,'COMPLETED')
            self.assertEqual(b.stow.snapshot()['progress'],1.)
            requests=[call.kwargs for call in emit.call_args_list if call.args[0]=='arm_stow_request']
            writes=[call.kwargs for call in emit.call_args_list if call.args[0]=='arm_stow_wire']
        self.assertEqual(len(requests),1);self.assertEqual(len(writes),1)
        request,write=requests[0],writes[0]
        wire=json.loads(write['wire'])
        self.assertEqual(request['execution_mode'],'controller_movej')
        self.assertEqual(request['speed_percent'],100)
        self.assertEqual(request['speed_percent'],wire['v'])
        self.assertEqual(request['target_mdeg'],wire['joint'])
        self.assertEqual(request['request_id'],write['request_id'])
        self.assertEqual(request['config_id'],write['config_id'])
        self.assertEqual(b.stow.command_count,1)

    def test_long_native_motion_timeout_sends_stop_without_reissuing_move(self):
        b=self.backend([178000,0,0,0,0,0])
        start=[math.radians(-178.),0,0,0,0,0]
        b.gate.feedback=feedback(10.,start)
        self.plan_backend(b);b._stow_io(10.)
        timeout=b.stow.motion_timeout_s
        self.assertGreater(timeout,MIN_MOTION_TIMEOUT)
        self.assertLessEqual(timeout,MAX_MOTION_TIMEOUT)
        b.stow.receive(dict(command='movej',receive_state=True),10.01)
        for step in range(1,math.ceil(timeout/.1)+2):
            now=10.+step*.1
            with patch('realman_motion_backend.time.monotonic',return_value=now):
                b.submit((0.,)*6,now+.15)
            b.gate.feedback=feedback(now,start);b._stow_io(now)
            if b.stow.phase=='FAILED':break
        self.assertEqual(b.stow.phase,'FAILED')
        self.assertIn('未在',b.stow.reason)
        self.assertEqual([frame['command'] for frame in b.sent],['movej','set_arm_stop'])
        self.assertTrue(b.stow.stop_required)
        self.assertEqual(b.stow.command_count,1)
        self.assertIsNone(b.stow.next_frame())

    def test_nonzero_cancels_and_requires_stop_then_new_neutral(self):
        b=self.backend();self.plan_backend(b);b._stow_io(10.)
        with patch('realman_motion_backend.time.monotonic',return_value=10.02):
            b.submit((.01,0,0,0,0,0),10.15)
        b.gate.feedback=feedback(10.02);b._stow_io(10.02)
        self.assertEqual([v['command'] for v in b.sent],['movej','set_arm_stop'])
        self.assertEqual(b.stow.phase,'CANCELLED')
        self.assertEqual(b.gate.twist,(0.,)*6)
        b.gate.receive_stop_reply(dict(command='set_arm_stop',arm_stop=True),10.03)
        b.gate.feedback=feedback(10.04);b._stow_io(10.04)
        with patch('realman_motion_backend.time.monotonic',return_value=10.05):
            b.submit((.01,0,0,0,0,0),10.15)
            self.assertEqual(b.gate.twist,(0.,)*6)
            b.submit((0.,)*6,10.15)
            self.assertFalse(b._stow_neutral_required)

    def test_stop_and_gripper_competition_cancel_without_gripper_action(self):
        for action in ('stop','gripper'):
            b=self.backend();self.plan_backend(b);b._stow_io(10.)
            with patch('realman_motion_backend.time.monotonic',return_value=10.02):
                if action=='stop':b.request_stop()
                else:self.assertFalse(b.request_gripper('gripper-open',10.15,10.02)[0])
            self.assertEqual(b.stow.phase,'CANCELLED')
            self.assertTrue(b.gate.need_stop)
            self.assertFalse(any(v['command'].startswith('set_gripper') for v in b.sent))

    def test_failed_reason_survives_repeated_stop_and_ack_cleanup(self):
        b=self.backend();self.plan_backend(b);b._stow_io(10.)
        b.stow.receive(dict(command='movej',receive_state=False),10.01)
        reason=b.stow.reason
        for _ in range(2):b.request_stop()
        with patch('realman_motion_backend.time.monotonic',return_value=10.02):
            state=b.stow_snapshot(10.02)
        self.assertEqual(state['phase'],'FAILED')
        self.assertEqual(state['reason'],reason)
        self.assertTrue(state['active'])
        b.gate.feedback=feedback(10.02);b._stow_io(10.02)
        self.assertEqual(b.sent[-1]['command'],'set_arm_stop')
        b.gate.receive_stop_reply(dict(command='set_arm_stop',arm_stop=True),10.03)
        b.gate.feedback=feedback(10.04);b._stow_io(10.04)
        with patch('realman_motion_backend.time.monotonic',return_value=10.04):
            state=b.stow_snapshot(10.04)
        self.assertEqual(state['phase'],'FAILED')
        self.assertEqual(state['reason'],reason)
        self.assertFalse(state['active'])
        self.assertEqual(sum(v['command']=='movej' for v in b.sent),1)

    def test_partial_motion_write_disconnects_and_never_replays(self):
        b=self.backend();self.plan_backend(b)
        b._send=lambda frame:len(frame)-1
        b._stow_io(10.)
        self.assertFalse(b.gate.connected)
        self.assertEqual(b.stow.phase,'FAILED')
        self.assertEqual(b.stow.command_count,1)
        self.assertIsNone(b.stow.next_frame())
        b.gate.transport_reconnected();b.gate.feedback=feedback(10.02)
        b._stow_io(10.02)
        self.assertEqual(b.stow.command_count,1)

    def test_health_fault_prevents_any_motion(self):
        b=self.backend();self.plan_backend(b);b.gate.fail('joint fault')
        b._stow_io(10.)
        self.assertFalse(any(v['command']=='movej' for v in b.sent))
        self.assertEqual(b.stow.phase,'FAILED')

    def test_non_object_reply_faults_without_crashing_io(self):
        b=self.backend();self.plan_backend(b);b._stow_io(10.)
        chunks=iter([b'[]\n',BlockingIOError()])
        def receive(_):
            value=next(chunks)
            if isinstance(value,Exception):raise value
            return value
        b._socket=SimpleNamespace(recv=receive)
        b._read_replies()
        self.assertIsNotNone(b.gate.fault)
        b.gate.feedback=feedback(10.01);b._stow_io(10.01)
        self.assertEqual(b.stow.phase,'FAILED')
        self.assertEqual(b.sent[-1]['command'],'set_arm_stop')

    def test_unexpected_io_failure_attempts_stop_on_intact_socket_only(self):
        for connected in (True,False):
            b=self.backend();self.plan_backend(b);b._stow_io(10.)
            b.gate.connected=connected
            b._feedback=lambda: (_ for _ in ()).throw(RuntimeError('injected'))
            with patch('realman_motion_backend.time.monotonic',return_value=10.01):
                b._io_loop()
            self.assertFalse(b.gate.connected)
            self.assertEqual(b.stow.phase,'FAILED')
            self.assertEqual(sum(v['command']=='movej' for v in b.sent),1)
            self.assertEqual(sum(v['command']=='set_arm_stop' for v in b.sent),int(connected))

    def test_stow_readonly_gripper_query_can_run_between_motion_packets(self):
        b=self.backend();self.plan_backend(b);b._stow_io(10.)
        b.gripper.enabled=True;b.gripper.connected=True
        b._gripper_io(10.01)
        self.assertIn(b.sent[-1]['command'],('get_tool_voltage','get_gripper_state'))
        self.assertEqual(sum(v['command']=='movej' for v in b.sent),1)

    def test_expired_plan_or_request_never_becomes_movement(self):
        b=self.backend()
        with patch('realman_motion_backend.time.monotonic',return_value=10.):
            self.assertFalse(b.request_stow(9.99,10.)[0])
        self.assertEqual(b.sent,[])


if __name__=='__main__':
    unittest.main()
