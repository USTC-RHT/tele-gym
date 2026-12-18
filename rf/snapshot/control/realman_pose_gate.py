"""Pose target specialization of the existing lease/STOP transport gate.

No inverse kinematics. A PoseTarget is never interpreted as a joint vector.
Controller-selected joint trajectories are not prevalidated by this gate.
"""
from realman_command_gate import ArmCommandGate
from realman_pose_follow import (PoseTarget, pose_from_fk, pose_error, pose_frame,
                                 POSITION_LEAD, ROTATION_LEAD)


class PoseCommandGate(ArmCommandGate):
    def __init__(self, fk, calibration_verified=False, position_blocker=None):
        super().__init__(calibration_verified=calibration_verified)
        self.fk = fk
        self.position_blocker = position_blocker

    def health(self, now):
        reason = super().health(now)
        if reason is None and self.position_blocker is not None:
            reason = self.position_blocker(self.feedback.joints)
        return reason

    def reference_from_measured(self, measured):
        return pose_from_fk(self.fk, measured)

    def copy_target(self, target):
        if not isinstance(target, PoseTarget):
            raise ValueError('expected an encoded pose target')
        return target

    def target_values(self, target):
        return None if target is None else tuple(target.pose_quat)

    def frame(self, target, measured, previous, dt):
        return pose_frame(target, self.reference_from_measured(measured), previous, dt)

    def tracking_error(self, target, measured):
        position, rotation = pose_error(target, self.reference_from_measured(measured))
        return max(position/POSITION_LEAD, rotation/ROTATION_LEAD)

    def tracking_diverged(self, error):
        return error > 1.5

    def tracking_progress_threshold(self):
        return .005

    def tracking_diagnostic(self, now, error, stalled_for):
        return dict(at=now, pose_lead_ratio=error, no_progress_s=stalled_for)

    def tracking_message(self, error, stalled_for):
        return ("末端目标跟随暂停：领先比例 %.2f，%.2f 秒未收敛；"
                "已请求停止，请摇杆回中后重试" % (error, stalled_for))
