"""Deployment wrapper; shadow by default, explicit live construction supported."""
from realman_motion_backend import RealmanMotionBackend
from realman_planning_runtime import PlanningRuntime


class CartesianBackend:
    def __init__(self, project, model_reviewed=False, bind="192.168.1.10", peer="192.168.1.18", port=8089,
                 allow_motion=False, gripper_disabled=False):
        if allow_motion and model_reviewed is not True:
            raise ValueError("live backend requires physical zero/model review")
        self.simulation = not allow_motion
        self.runtime = PlanningRuntime(project)
        self.backend = None
        self.model_reviewed = model_reviewed
        self.gripper_disabled = gripper_disabled
        self.bind, self.peer, self.port = bind, peer, port

    def start(self):
        from realman_feedback_backend import FeedbackPreviewBackend
        from realman_model_profile import configured_profile
        profile = configured_profile()
        if profile is not None and not profile.data['gripper']['available'] and not self.gripper_disabled:
            raise ValueError("replacement flange profile requires --gripper-disabled")
        try:
            planner = self.runtime.start()
            feedback = FeedbackPreviewBackend(bind=self.bind, port=self.port, peer=self.peer)
            self.backend = RealmanMotionBackend(planner, feedback=feedback,
                calibration_verified=self.model_reviewed, bind=self.bind, peer=self.peer,
                allow_motion=not self.simulation, gripper_disabled=self.gripper_disabled)
            self.backend.start()
        except BaseException:
            self.close()
            raise

    def submit(self, twist, valid_until):
        if self.backend:
            self.backend.submit(twist, valid_until)

    def request_stop(self):
        if self.backend:
            self.backend.request_stop()

    def request_reconnect(self):
        return bool(self.backend and self.backend.request_reconnect())

    def gripper_snapshot(self, now):
        if self.backend:
            return self.backend.gripper_snapshot(now)
        return dict(available=False, ready=False, busy=False, state="OFFLINE",
                    reason="夹爪后端未启动")

    def request_gripper(self, action, valid_until, now):
        if self.backend:
            return self.backend.request_gripper(action, valid_until, now)
        return False, "夹爪后端未启动"

    def stow_snapshot(self, now):
        if self.backend is not None and not self.simulation:
            return self.backend.stow_snapshot(now)
        return dict(available=False, active=False, phase="IDLE", progress=0.,
                    target_deg=None, can_start=False,
                    reason="影子模式不执行收纳" if self.simulation else "机械臂后端未启动")

    def request_stow(self, valid_until, now):
        if self.simulation:
            return False, "影子模式不执行收纳"
        if self.backend is not None:
            return self.backend.request_stow(valid_until, now)
        return False, "机械臂后端未启动"

    def cancel_gripper_pending(self):
        if self.backend:
            self.backend.cancel_gripper_pending()

    def limit_recovery_snapshot(self, now):
        if self.backend is not None:
            return self.backend.limit_recovery_snapshot(now)
        return dict(available=False, active=False, phase='IDLE', can_start=False,
                    reason='机械臂后端未启动', requires_recenter=False, progress=0.)

    def request_limit_recovery(self, valid_until, now):
        if self.backend is None or self.simulation:
            return False, '机械臂实控后端未启动'
        return self.backend.request_limit_recovery(valid_until, now)

    def renew_limit_recovery(self, valid_until, now):
        return bool(self.backend and self.backend.renew_limit_recovery(valid_until, now))

    def confirm_limit_recovery_neutral(self, sample_at, valid_until, now):
        return bool(self.backend and self.backend.confirm_limit_recovery_neutral(sample_at, valid_until, now))

    def acknowledge_fault(self, now):
        return bool(self.backend and self.backend.acknowledge_fault(now))

    def snapshot(self, now):
        if self.backend:
            return self.backend.snapshot(now)
        return dict(ready=False, fault="笛卡尔后端未启动", stop_complete=False,
                    simulation=self.simulation, name="笛卡尔后端", twist=[0.]*6)

    def close(self):
        try:
            if self.backend:
                self.backend.close()
        finally:
            self.runtime.close()


class CartesianShadowBackend(CartesianBackend):
    """Compatibility entry point that cannot be configured for live motion."""
    def __init__(self, project, model_reviewed=False, bind="192.168.1.10", peer="192.168.1.18", port=8089):
        super().__init__(project, model_reviewed, bind, peer, port, allow_motion=False)
