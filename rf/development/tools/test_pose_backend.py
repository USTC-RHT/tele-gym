"""Controller-IK integration without devices, IK, sockets or background IO."""
import json
import os
import time
import types
import unittest
from unittest.mock import Mock, patch

from realman_command_gate import STOP_FRAME
from realman_motion_backend import RealmanMotionBackend
from realman_state import ArmFeedback, joint_frame


class PoseBackendTests(unittest.TestCase):
    def make_backend(self):
        def fk(q, offsets):
            return [[1.,0.,0.,.3+q[0]], [0.,1.,0.,q[1]],
                    [0.,0.,1.,.5+q[2]], [0.,0.,0.,1.]]
        forbidden = Mock(side_effect=AssertionError('Host IK/planned-joint path must not run'))
        planner = types.SimpleNamespace(
            ik=types.SimpleNamespace(source=types.SimpleNamespace(fk=fk),
                offsets=[0.]*6, solutions=forbidden, fk=forbidden),
            step=forbidden, position_blocker=Mock(return_value=None),
            check_stationary_arm=Mock(return_value=True),
            model_profile=types.SimpleNamespace(data={'gripper':{'available':False}}))
        with patch('realman_motion_backend.STREAM_COMMAND','movep_follow'), \
                patch.dict(os.environ, {'M20_ARM_STOW_CONFIG':''}):
            b=RealmanMotionBackend(planner,calibration_verified=True,feedback=object())
        now=time.monotonic()
        b.gate.connected=True
        b.gate.receive_feedback(ArmFeedback(now,(0.,)*6,(True,)*6,(0,)*6,(0,)))
        return b,planner,forbidden

    def plan_once(self,b):
        now=time.monotonic()
        b.gate.submit((.01,0.,0.,0.,0.,0.),now+.15,now)
        b._stop.wait=lambda timeout: b._stop.set()
        with patch('realman_motion_backend.emit') as output:
            b._plan_loop()
        return output

    def test_pose_runs_without_host_inverse_solver_and_serializes_exact_target(self):
        b,p,forbidden=self.make_backend()
        output=self.plan_once(b)
        self.assertIsNotNone(b.gate.pending)
        frames=[]
        def write(frame):frames.append(frame);return len(frame)
        self.assertEqual(b.gate.transmit(time.monotonic(),write),'motion')
        packet=json.loads(frames[0])
        self.assertEqual(packet['command'],'movep_follow')
        self.assertEqual(set(packet),{'command','pose_quat'})
        self.assertGreater(packet['pose_quat'][0],300000)
        self.assertIsNone(b._last_target)
        self.assertEqual(packet['pose_quat'],b._last_pose_target)
        self.assertEqual(b._last_plan_sample['target_space'],'pose_quat')
        self.assertTrue(b._last_plan_sample['accepted_not_sent'])
        json.dumps(b._last_plan_sample)
        forbidden.assert_not_called()
        p.check_stationary_arm.assert_called_once()
        self.assertFalse(output.call_args.kwargs['host_ik'])
        self.assertEqual(output.call_args.kwargs['collision_scope'],'measured_arm_only')
        self.assertIsNone(b._socket)

    def test_stop_uses_existing_priority_path_and_clears_pose_reference(self):
        b,_,_=self.make_backend();self.plan_once(b)
        frames=[]
        def write(frame):frames.append(frame);return len(frame)
        self.assertEqual(b.gate.transmit(time.monotonic(),write),'motion')
        b.request_stop()
        self.assertIsNone(b.gate.previous)
        self.assertEqual(b.gate.transmit(time.monotonic(),write),'stop')
        self.assertEqual(frames[-1],STOP_FRAME)

    def test_pose_metadata_reports_effective_integration_without_late_catchup(self):
        b,_,_=self.make_backend()
        from dataclasses import replace
        make_job=b.gate.plan_job
        b.gate.plan_job=lambda now:replace(make_job(now),dt=.05)
        output=self.plan_once(b)
        self.assertEqual(b._last_plan_dt,.02)
        self.assertEqual(b._last_plan_sample['dt'],.02)
        self.assertEqual(b._last_plan_sample['job_dt'],.05)
        self.assertEqual(output.call_args.kwargs['dt'],.02)
        self.assertEqual(output.call_args.kwargs['job_dt'],.05)

    def test_stop_during_measured_check_rejects_inflight_pose_plan(self):
        b,p,forbidden=self.make_backend()
        p.check_stationary_arm.side_effect=lambda *args:b.gate.request_stop()
        self.plan_once(b)
        self.assertIsNone(b.gate.pending)
        self.assertIsNone(b._last_plan_sample)
        self.assertIsNone(b.gate.previous)
        forbidden.assert_not_called()

    def test_current_geometry_failure_does_not_publish_target(self):
        b,p,_=self.make_backend()
        p.check_stationary_arm.side_effect=ValueError('measured model state invalid')
        with patch('builtins.print'):
            self.plan_once(b)
        self.assertIsNone(b.gate.pending)
        self.assertIsNotNone(b.gate.fault)

    def test_snapshot_is_explicit_about_pose_units_and_guard_scope(self):
        b,_,_=self.make_backend();self.plan_once(b)
        b._last_io=time.monotonic()
        with patch('realman_motion_backend.STREAM_COMMAND','movep_follow'):
            data=b.snapshot(time.monotonic())
        self.assertEqual(data['stream_command'],'movep_follow')
        self.assertFalse(data['host_inverse_kinematics'])
        self.assertIsNone(data['joint_target'])
        self.assertEqual(data['pose_target_quat'],b._last_pose_target)
        self.assertEqual(data['teleop_collision_scope'],'measured_arm_only')
        self.assertIsNone(data['target_lead_rad'])
        json.dumps(data)

    def test_joint_encoder_never_silently_falls_back_to_canfd_in_pose_mode(self):
        with patch('realman_speed.STREAM_COMMAND','movep_follow'):
            with self.assertRaisesRegex(ValueError,'joint encoder'):
                joint_frame((0.,)*6,(0.,)*6,(0.,)*6,.02)

    def test_pose_mode_requires_verified_flange_profile(self):
        with patch('realman_motion_backend.STREAM_COMMAND','movep_follow'):
            with self.assertRaisesRegex(ValueError,'flange profile'):
                RealmanMotionBackend(types.SimpleNamespace(model_profile=None))


if __name__=='__main__':unittest.main()
