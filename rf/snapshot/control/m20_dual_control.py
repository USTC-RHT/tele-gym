"""Two-device supervisor around the proven M20 Controller.

All callbacks share dog.lock. Backend methods must only touch local state;
hardware I/O belongs to its own worker with an independent output lease.
The included backend is explicitly PREVIEW ONLY. It cannot move an arm.
"""
from g20_mode_switch import ModeGesture, GestureResult, finite
from m20_posture_service import neutral
from m20_continuous_teleop import ContinuousTeleop
from m20_stick_trial import blocker as touch_walking_blocker
from realman_teleop import ArmTeleop, ZERO
from collections import deque
import time

CAPABILITY = "m20-realman-dual-v1"
GRIPPER_ACTIONS = ("gripper-open", "gripper-close", "gripper-initialize")


class PreviewArmBackend:
    simulation = True

    def __init__(self):
        self.twist = ZERO
        self.valid_until = -1.

    def submit(self, twist, valid_until):
        self.twist, self.valid_until = tuple(twist), valid_until

    def request_stop(self):
        self.twist, self.valid_until = ZERO, -1.

    def snapshot(self, now):
        if now > self.valid_until:
            self.twist = ZERO
        return dict(ready=True, fault=None, stop_complete=not any(self.twist),
                    simulation=True, name="PREVIEW — 不发送机械臂命令", twist=list(self.twist))


from m20_record_events import emit


class LegacyDualController:
    # A pending choice grants no motion permission. Keep it briefly through
    # transport jitter; confirmation still requires fresh input and feedback.
    PENDING_INPUT_GRACE = .75
    required_capability = CAPABILITY
    request_actions = ("stand", "lie-down", "wake", "teleop-start", "teleop-stop", "confirm-stopped", *GRIPPER_ACTIONS)

    def __init__(self, dog, arm_backend):
        self.dog, self.backend = dog, arm_backend
        self.dog.recover_dog_input_jitter = True
        self.lock = dog.lock
        self.gesture, self.arm = ModeGesture(), ArmTeleop(mapping=dog.teleop_mapping)
        self.mode = None
        self.mode_epoch = 0
        self.pending_mode = None
        self.reason = "回中后按 L1+R1 选择机器狗，L2+R2 选择机械臂"
        self.last_tick = None
        self.ack_id = 0
        self.ack_action = None
        self.ack_phase = "STABLE"
        self.gate_blocker = None
        self.switch_cancel_reason = None
        self.input_diagnostics = {}
        self.cancel_diagnostics = None
        self.last_input_at = None
        self.arm_stop_diagnostics = None
        self.paused_tickets = deque(maxlen=32)

    @property
    def session(self):
        return self.dog.session

    def attach(self):
        with self.lock:
            self._stop_all(time.monotonic(), "新会话：不恢复旧输出")
            self.gesture, self.arm = ModeGesture(), ArmTeleop(mapping=self.dog.teleop_mapping)
            self.mode = self.pending_mode = None
            self.mode_epoch += 1
            self.ack_id = 0
            self.ack_action = None
            self.last_tick = None
            self.switch_cancel_reason = None
            self.cancel_diagnostics = None
            self.input_diagnostics = {}
            self.last_input_at = None
            self.arm_stop_diagnostics = None
            self.paused_tickets.clear()
            reconnect = getattr(self.backend, 'request_reconnect', None)
            if callable(reconnect):
                reconnect()
            return self.dog.attach()

    def _cancel_switch(self, reason, now):
        if self.pending_mode is not None:
            self.switch_cancel_reason = reason
            self.cancel_diagnostics = dict(self.input_diagnostics,
                receive_age_ms=None if self.last_input_at is None else round((now-self.last_input_at)*1000, 1))
            self.reason = "切换已取消："+reason+"；回中后重新按组合键"
            self.pending_mode = None
            self.mode_epoch += 1  # Invalidate an already open confirmation dialog.

    def detach(self, session):
        with self.lock:
            if session == self.session:
                self.arm.stop("G20连接断开")
                self.backend.request_stop()
                self._cancel_gripper_pending()
                self._cancel_switch("G20连接断开", time.monotonic())
                self.dog.detach(session)

    def reject_buffered_input(self, now, requests=()):
        with self.lock:
            reason = "输入积压，已停止遥控；请回中并重新确认"
            self._stop_all(now, reason)
            previous_epoch = self.mode_epoch
            self._cancel_switch("输入积压", now)
            if self.mode_epoch == previous_epoch:
                self.mode_epoch += 1  # Invalidate dialogs already open in the App.
            self.gesture = ModeGesture()
            self.arm.valid_until = -1.
            self.last_input_at = None
            rejected = self.dog.reject_buffered_input(now, requests)
            if rejected is not None:
                self._ack(rejected, "REJECTED", "输入积压，未执行该请求；请回中后重新操作")

    def pause_buffered_input(self, now, packets):
        """Discard a pure motion burst without revoking the operator's mode.

        Revoked tickets remain recognizable ONLY for zero-output recovery.
        No old burst can refresh a lease, confirm a stop or execute a request.
        """
        with self.lock:
            arm = self._arm_input_recoverable()
            dog = self._dog_input_recoverable()
            shape = self.arm.timing_sample if arm else ContinuousTeleop.timing_sample
            if (not (arm or dog) or not packets or
                    any(p.get("request") is not None or not shape(p) for p in packets)):
                return False
            self.paused_tickets.extend(self.dog.tickets)
            if arm:
                self._pause_arm_input(now)
            else:
                self.dog.trial.pause_input(now)
            self.dog.reject_buffered_input(now, preserve_trial=dog)
            self.gesture = ModeGesture()
            self.reason = "输入短暂积压已丢弃；等待新鲜反馈票据，回中后可继续"
            return True

    def _stop_all(self, now, reason):
        self.paused_tickets.clear()
        was_active = self.arm.phase == "ACTIVE"
        self.arm.stop(reason)
        if was_active:
            self._record_arm_stop(now, reason)
        self.backend.request_stop()
        self._cancel_gripper_pending()
        if self.dog.trial:
            self.dog.trial.cancel(now, reason)
        if self.dog.phase == "CHECKING":
            self.dog.finish("REJECTED", "切换/停止取消尚未发送的请求")

    def _arm_input_recoverable(self):
        return self.mode == "ARM" and self.pending_mode is None and self.arm.phase == "ACTIVE"

    def _dog_input_recoverable(self):
        return (self.mode == "DOG" and self.pending_mode is None and
                isinstance(self.dog.trial, ContinuousTeleop) and
                self.dog.trial.recover_input_jitter and self.dog.trial.phase in ("ARMED", "ACTIVE"))

    def _pending_input_recoverable(self, now):
        return (self.pending_mode is not None and self.gesture.last_rx is not None and
                0 <= now-self.gesture.last_rx <= self.PENDING_INPUT_GRACE)

    def _pause_arm_input(self, now):
        self.arm.pause_input(now)
        self.backend.request_stop()
        self._cancel_gripper_pending()
        if self.arm.phase == "STOPPING":
            self._record_arm_stop(now, self.arm.reason)

    def _accepted_arm_sample(self, packet, now):
        """Extension after the arm has accepted an authentic, fresh sample."""
        pass

    def _cancel_gripper_pending(self):
        cancel = getattr(self.backend, "cancel_gripper_pending", None)
        if cancel:
            cancel()

    def _gripper_state(self, now):
        read = getattr(self.backend, "gripper_snapshot", None)
        return read(now) if read else dict(available=False, ready=False, busy=False,
            state="OFFLINE", reason="当前后端未提供夹爪控制")

    def _gripper_blocker(self, now, backend=None, gripper=None, action=None):
        if self.mode != "ARM" or self.pending_mode is not None:
            return "请先切换到机械臂模式"
        if (self.last_tick is None or not 0 <= now-self.last_tick <= .15 or
                not self.dog.input_ok(now)):
            return "请摇杆回中、松开按键并等待新鲜输入"
        if self.arm.phase not in ("READY", "ACTIVE"):
            return "请先完成机械臂停稳确认"
        backend = backend if backend is not None else self.backend.snapshot(now)
        reason = self._dog_health(now) or backend.get("fault")
        if reason or not backend.get("ready") or not backend.get("stop_complete"):
            return reason or "等待机械臂停止应答和反馈"
        gripper = gripper if gripper is not None else self._gripper_state(now)
        usable = gripper.get("can_initialize") if action == "gripper-initialize" else gripper.get("ready")
        if not gripper.get("available") or not usable or gripper.get("busy"):
            return gripper.get("reason") or "夹爪尚未就绪"
        return None

    def _record_arm_stop(self, now, reason, backend=None):
        self.arm_stop_diagnostics = dict(self.input_diagnostics, reason=reason,
            receive_age_ms=None if self.last_input_at is None else round((now-self.last_input_at)*1000, 1))
        if backend is not None:
            self.arm_stop_diagnostics["backend"] = {key: backend.get(key) for key in
                ("fault", "io_age_s", "snapshot_delay_s", "feedback_age_s", "command_count")}
        self.reason = "机械臂遥控已停止："+reason

    def _dog_health(self, now, selecting=False):
        if self.dog.phase == "UNKNOWN":
            return "机器狗动作结果未知，请现场检查"
        if not self.dog.connected:
            return "机器狗反馈离线"
        arm_target = (self.pending_mode or self.mode) == "ARM"
        if arm_target:
            basic = self.dog.check.reports.get(6, (0, {}))[1].get("BasicStatus", {})
            if not (self.dog.check.resting_base_reported() or
                    type(basic.get("MotionState")) is int and basic["MotionState"] == 17):
                return "机械臂模式要求底座处于已确认的趴下或站立状态"
            if self.dog.phase in ("CHECKING", "EXECUTING"):
                return "机器狗姿态动作尚未结束"
        # Selecting DOG does not send a command. Permit selecting a resting dog
        # so the operator can explicitly wake it; posture/walking still reject Sleep=1.
        return self.dog.check.common_blocker(now,
            allow_sleeping_lying=arm_target or (selecting and self.pending_mode == "DOG"))

    def _confirmation_blocker(self, now):
        if self.pending_mode is not None and (self.gesture.last_rx is None or
                not 0 <= now-self.gesture.last_rx <= self.gesture.INPUT_TIMEOUT):
            return "输入短暂延迟：保留待切换选择；请回中并等待新鲜输入"
        if not self.dog.input_ok(now):
            return "请将摇杆回中、松开按键并等待新鲜输入"
        if self.dog.phase in ("CHECKING", "EXECUTING"):
            return "机器狗动作执行中或结果未知"
        if self.dog.has_posture_confirmation_context():
            health = self.dog.posture_confirmation_blocker(now)
        elif self.dog.phase == "UNKNOWN":
            # Only typed observation failures or an observed completed posture
            # have a recovery route. Unknown send/transport failures stay latched.
            return "机器狗动作执行中或结果未知"
        else:
            health = self._dog_health(now, selecting=True)
        if health:
            return health
        t = self.dog.trial
        if t and t.busy:
            if not isinstance(t, ContinuousTeleop) or t.phase != "STOPPING":
                return "机器狗尚未进入停止确认状态"
            reason = self.dog.confirmation_blocker(now)
            if reason:
                return reason
        arm = self.backend.snapshot(now)
        gripper = self._gripper_state(now)
        if gripper.get("busy"):
            return gripper.get("reason") or "等待夹爪单次动作结束"
        recoverable = arm.get("can_confirm_fault") is True
        if (arm.get("fault") and not recoverable or not arm.get("ready") and not recoverable
                or not arm.get("stop_complete")):
            return arm.get("fault") or "机械臂停止过程/反馈未就绪"
        return None

    def _ack(self, request, phase, reason):
        self.ack_id, self.ack_action = request["id"], request["action"]
        self.ack_phase, self.reason = phase, reason
        emit("request_result", request_id=self.ack_id, action=self.ack_action, phase=phase, reason=reason)

    def accept(self, packet, now):
        with self.lock:
            if self.session is None or packet.get("session") != self.session:
                raise ValueError("wrong session")
            ticket_at = next((at for t, at in self.dog.tickets if t == packet.get("ticket")), None)
            # Recognizing a revoked ticket may keep a zero-output pause alive;
            # only current tickets below can authorize fresh input or requests.
            timing_ticket_at = ticket_at
            if timing_ticket_at is None:
                timing_ticket_at = next((at for t, at in self.paused_tickets
                                         if t == packet.get("ticket")), None)
            fresh = finite(ticket_at) and 0 <= now-ticket_at <= .25
            age = packet.get("sample_age_ms")
            supervisor_fresh = self.last_tick is not None and 0 <= now-self.last_tick <= .15
            valid = (supervisor_fresh and fresh and packet.get("valid") is True and finite(age) and 0 <= age <= 150)
            self.input_diagnostics = dict(sample_age_ms=age if finite(age) else None,
                ticket_age_ms=round((now-ticket_at)*1000, 1) if finite(ticket_at) else None,
                receive_gap_ms=None if self.last_input_at is None else round((now-self.last_input_at)*1000, 1),
                supervisor_age_ms=None if self.last_tick is None else round((now-self.last_tick)*1000, 1),
                sample_valid=packet.get("valid") is True, accepted=valid)
            self.last_input_at = now
            arm_recovery = (valid and self._arm_input_recoverable() and
                self.arm.sample_valid(packet) and
                (self.arm.input_paused or now > self.arm.valid_until))
            if arm_recovery:
                self._pause_arm_input(now)
                arm_recovery = self.arm.phase == "ACTIVE"
            input_jitter = (not valid and supervisor_fresh and self._arm_input_recoverable() and
                self.arm.timing_sample(packet) and finite(timing_ticket_at) and now >= timing_ticket_at)
            dog_jitter = (not valid and supervisor_fresh and self._dog_input_recoverable() and
                self.dog.trial.timing_sample(packet) and finite(timing_ticket_at) and now >= timing_ticket_at)
            pending_jitter = (not valid and supervisor_fresh and self._pending_input_recoverable(now) and
                self.arm.sample_valid(packet) and neutral(packet) and finite(ticket_at) and now >= ticket_at)
            if pending_jitter:
                self._stop_all(now, "待切换时输入短暂延迟")
                gesture = GestureResult(inhibit_motion=True, reason="pending input timing pause")
            elif dog_jitter:
                self.dog.trial.pause_input(now)
                gesture = GestureResult(inhibit_motion=True, reason="dog input timing pause")
            elif input_jitter:
                # Do not treat an aged network ticket as a malformed joystick
                # or a mode request. No old input refreshes the motion lease.
                self._pause_arm_input(now)
                gesture = GestureResult(inhibit_motion=True, reason="input timing pause")
            elif arm_recovery:
                gesture = self.gesture.recover_arm_input(packet.get("axes"), packet.get("pressed"), now)
            else:
                gesture = self.gesture.update(packet.get("axes"), packet.get("pressed"), now,
                    valid=valid, allow_arm_modifier=self.mode == "ARM" and self.pending_mode is None)
            if not (input_jitter or arm_recovery) and (gesture.stop_requested or gesture.inhibit_motion):
                # Even the first shoulder button suppresses the previous target.
                # A neutral baseline on initial attach has nothing to cancel.
                if packet.get("pressed") or gesture.stop_requested:
                    self._stop_all(now, gesture.reason)
            if gesture.stop_requested:
                self._cancel_switch(gesture.reason, now)
            # Dog continues to see authentic input, so its independent watchdog
            # cannot be satisfied by synthesized neutral packets in arm mode.
            # No arm command/request is forwarded into the dog request dispatcher.
            base = dict(packet, request=None, valid=valid)
            if dog_jitter:
                # Preserve sample validity only; the trial independently rejects
                # this old ticket and never extends its output lease.
                base["valid"] = True
            if not (dog_jitter and ticket_at is None):
                self.dog.accept(base, now)
            if gesture.requested_mode:
                self._stop_all(now, "模式切换：等待现场停稳确认")
                # Validate the actual release packet's neutral input, not the
                # preceding held shoulder buttons. Selection grants no motion.
                recovering_posture = (self.dog.phase == "UNKNOWN" and
                    self.dog.posture_timeout_pending and
                    self.dog.posture_confirmation_blocker(now) is None)
                if self.dog.phase == "EXECUTING" or (self.dog.phase == "UNKNOWN" and not recovering_posture):
                    self.reason = "当前动作执行中或结果未知，未接受切换"
                else:
                    self.pending_mode = gesture.requested_mode
                    self.switch_cancel_reason = self.cancel_diagnostics = None
                    self.mode_epoch += 1
                    self.reason = "请确认狗和臂均已停稳；切到狗前还需确认臂姿态适合行走/起趴"
            recovering = self.arm.input_paused and valid and not gesture.stop_requested
            if self.mode == "ARM" and self.pending_mode is None and (not gesture.inhibit_motion or recovering):
                if self.arm.receive(packet, now, ticket_at):
                    self._accepted_arm_sample(packet, now)
            elif self.arm.phase == "ACTIVE" and not input_jitter:
                self.arm.stop("切换或输入无效")
                self.backend.request_stop()
            request = packet.get("request")
            if request is None:
                return
            allowed = self.request_actions
            if (not isinstance(request, dict) or type(request.get("id")) is not int or
                    request["id"] < 1 or request.get("action") not in allowed):
                raise ValueError("invalid dual-control request")
            if request["id"] <= self.dog.last_id:
                return
            action = request["action"]
            if action != "teleop-stop" and (type(request.get("mode_epoch")) is not int or
                                            request.get("mode_epoch") != self.mode_epoch or
                                            request.get("mode") != self.mode):
                self.dog.last_id = request["id"]
                self._ack(request, "REJECTED", "请求属于旧模式，请等待当前模式反馈")
                return
            # Never forward an arm tool command into the dog request parser.
            if action in GRIPPER_ACTIONS:
                self.dog.last_id = request["id"]
                reason = ("请求输入或票据已过期" if not valid else
                          "先回中并松开所有按键" if not neutral(packet) else
                          self._gripper_blocker(now, action=action))
                if reason:
                    self._ack(request, "REJECTED", reason)
                    return
                accepted, reason = self.backend.request_gripper(action, min(now+.15, ticket_at+.25), now)
                if accepted:
                    self.arm.vector = ZERO
                    self.arm.recenter = True
                    self.arm.recenter_reason = "夹爪动作结束后请摇杆回中再移动机械臂"
                # This ACK confirms receipt only. Physical progress/completion
                # is independently exposed in dual.gripper, never inferred here.
                self._ack(request, "STABLE" if accepted else "REJECTED", reason)
                return
            if (self.mode == "DOG" and self.pending_mode is None and
                    action not in ("teleop-stop", "confirm-stopped") and not gesture.inhibit_motion):
                backend = self.backend.snapshot(now)
                if (backend.get("fault") or not backend.get("ready") or not backend.get("stop_complete")
                        or self._gripper_state(now).get("busy")):
                    self.dog.last_id = request["id"]
                    self._ack(request, "REJECTED", "机械臂未确认停止或反馈异常")
                    return
                self.ack_id = 0
                self.dog.accept(packet, now)
                return
            self.dog.last_id = request["id"]
            if not valid:
                self._ack(request, "REJECTED", "请求输入或票据已过期")
                return
            if action == "teleop-stop":
                self._stop_all(now, "操作员停止遥控")
                self._cancel_switch("操作员停止遥控", now)
                self._ack(request, "STABLE", "已请求停止；请现场确认停稳")
                return
            if not neutral(packet):
                self._ack(request, "REJECTED", "先回中并松开所有按键")
                return
            if action == "confirm-stopped":
                reason = self._confirmation_blocker(now)
                if reason:
                    self._ack(request, "REJECTED", reason)
                    return
                if self.backend.snapshot(now).get("can_confirm_fault"):
                    if not self.backend.acknowledge_fault(now):
                        self._ack(request, "REJECTED", "机械臂恢复条件已变化，请重新检查")
                        return
                if self.dog.has_posture_confirmation_context():
                    try:
                        self.dog.confirm_posture_stopped(now)
                    except ValueError as exc:
                        self._ack(request, "REJECTED", str(exc))
                        return
                if isinstance(self.dog.trial, ContinuousTeleop) and self.dog.trial.phase == "STOPPING":
                    self.dog.trial.confirm_stopped(now)
                    self.dog.finish("STABLE", "双设备现场停稳确认已接受")
                self.arm.confirm_stopped()
                if self.pending_mode:
                    self.mode, self.pending_mode = self.pending_mode, None
                    self.mode_epoch += 1
                self.dog.manual_still_until = now+15.
                self._ack(request, "STABLE", "模式已确认；请单独开启遥控，不自动运动")
                return
            if self.pending_mode or self.mode is None:
                self._ack(request, "REJECTED", "请先完成模式选择和现场停稳确认")
                return
            if self.mode == "ARM" and action == "teleop-start":
                state = self.backend.snapshot(now)
                reason = self._dog_health(now) or state.get("fault") or state.get("position_blocker")
                if self._gripper_state(now).get("busy"):
                    reason = "请等待夹爪动作结束后再开启机械臂遥控"
                if reason or not state.get("ready") or self.arm.phase != "READY":
                    self._ack(request, "REJECTED", reason or "机械臂未就绪或需要停稳确认")
                    return
                try:
                    self.arm.start(now)
                except ValueError as exc:
                    self._ack(request, "REJECTED", str(exc))
                else:
                    self.arm_stop_diagnostics = None
                    self._ack(request, "TRIAL", "机械臂遥控已开启" +
                              ("（预览：不发送机械臂命令）" if self.backend.simulation else ""))
                return
            self._ack(request, "REJECTED", "起立/趴下只允许在已确认的机器狗模式中请求")

    def tick(self, now):
        with self.lock:
            dt = None if self.last_tick is None else now-self.last_tick
            self.last_tick = now
            gesture = self.gesture.tick(now)
            loop_bad = dt is not None and not 0 <= dt <= .15
            if gesture.stop_requested and gesture.reason == "input timeout" and self._dog_input_recoverable() and not loop_bad:
                self.dog.trial.pause_input(now)
            elif gesture.stop_requested and gesture.reason == "input timeout" and self._arm_input_recoverable() and not loop_bad:
                self._pause_arm_input(now)
            elif gesture.stop_requested or loop_bad:
                self._stop_all(now, "控制输入或监督循环超时")
                keep_pending = (not loop_bad and gesture.reason == "input timeout" and
                                self._pending_input_recoverable(now))
                if not keep_pending:
                    self._cancel_switch(gesture.reason if gesture.stop_requested else "监督循环超时", now)
            backend = self.backend.snapshot(now)
            gripper = self._gripper_state(now)
            if self.mode == "DOG" and (backend.get("fault") or not backend.get("ready") or
                                        not backend.get("stop_complete") or gripper.get("busy")):
                self._stop_all(now, "机械臂状态异常，停止机器狗遥控")
            health = self._dog_health(now) or backend.get("fault")
            if not backend.get("ready"):
                health = health or "机械臂后端未就绪"
            recovery_tick = getattr(self, '_tick_limit_recovery', None)
            if recovery_tick is not None and recovery_tick(now, backend, health):
                return
            was_active = self.arm.phase == "ACTIVE"
            if was_active and backend.get('position_blocker'):
                self.arm.stop(backend['position_blocker'])
            if gripper.get("busy"):
                self.arm.recenter = True
                self.arm.recenter_reason = "等待夹爪动作结束；随后请摇杆回中"
            if was_active and backend.get("motion_blocked"):
                # A bounded workspace stop stays ACTIVE, but requires actual
                # physical stick recentering (not a slew-generated zero vector).
                self.arm.recenter = True
                self.arm.recenter_reason = backend["motion_blocked"]
            vector = self.arm.tick(now, health, stop_complete=backend.get("stop_complete", False))
            if was_active and self.arm.phase != "ACTIVE":
                self._cancel_gripper_pending()
                self._record_arm_stop(now, self.arm.reason, backend)
            if self.mode == "ARM" and self.pending_mode is None and self.arm.phase == "ACTIVE" and not self.arm.input_paused:
                emit("arm_intent", twist=tuple(vector))
                self.backend.submit(vector, min(self.arm.valid_until, now+.15))
            else:
                self.backend.request_stop()

    def status(self, now):
        with self.lock:
            status = self.dog.status(now)
            backend = self.backend.snapshot(now)
            gripper = self._gripper_state(now)
            blocker = self._confirmation_blocker(now)
            status["dual"] = dict(protocol=CAPABILITY, mode=self.mode, mode_epoch=self.mode_epoch, pending_mode=self.pending_mode,
                reason=self.reason, arm=self.arm.snapshot(), backend=backend, gripper=gripper,
                switch_cancel_reason=self.switch_cancel_reason, cancel_diagnostics=self.cancel_diagnostics,
                arm_stop_diagnostics=self.arm_stop_diagnostics,
                confirmation_blocker=blocker, base_blocker=self._dog_health(now))
            # One immutable mapping per status is sufficient. Keep full snapshots
            # in local diagnostics and dataset mode events, not three wire copies.
            status["dual"]["arm"].pop("teleop_mapping", None)
            if status.get("trial"):
                status["trial"].pop("teleop_mapping", None)
            if self.arm.phase == "READY" and backend.get("position_blocker"):
                status["dual"]["arm"]["reason"] = backend["position_blocker"]
            if self.ack_id > status["request_id"]:
                status.update(request_id=self.ack_id, action=self.ack_action,
                              phase=self.ack_phase, reason=self.reason)
            status["can_trial"] = False
            status["can_gripper_open"] = self._gripper_blocker(now, backend, gripper,
                "gripper-initialize" if gripper.get("can_initialize") else "gripper-open") is None
            status["can_gripper_close"] = self._gripper_blocker(now, backend, gripper, "gripper-close") is None
            if self.mode == "DOG" and (backend.get("fault") or not backend.get("ready") or
                                        not backend.get("stop_complete") or gripper.get("busy")):
                for flag in ("can_stand", "can_lie", "can_teleop", "can_wake"):
                    status[flag] = False
            if self.mode != "DOG" or self.pending_mode:
                for flag in ("can_stand", "can_lie", "can_teleop", "can_wake"):
                    status[flag] = False
                status["can_confirm_stopped"] = bool(blocker is None and
                    (self.pending_mode or self.arm.phase == "STOPPING" or backend.get("can_confirm_fault")))
            elif backend.get("can_confirm_fault"):
                status["can_confirm_stopped"] = blocker is None
            if self.dog.has_posture_confirmation_context():
                # Includes a freshly reconnected session with mode=None. This
                # only exposes human confirmation; no start flag is enabled.
                status["can_confirm_stopped"] = blocker is None
            if self.mode == "ARM" and self.pending_mode is None:
                status["can_teleop"] = bool(self.dog.input_ok(now) and not self._dog_health(now) and
                    backend.get("ready") and not backend.get("fault") and
                    not backend.get("position_blocker") and not gripper.get("busy") and self.arm.phase == "READY")
                status["can_stop_teleop"] = self.arm.phase == "ACTIVE"
            if self.pending_mode:
                status["can_stop_teleop"] = True
            if self.last_tick is None or not 0 <= now-self.last_tick <= .15:
                for flag in ("can_stand", "can_lie", "can_teleop", "can_wake", "can_confirm_stopped"):
                    status[flag] = False
            return status


TOUCH_CAPABILITY = "m20-realman-dual-v2-touch"
SELECT_ACTIONS = {"select-dog": "DOG", "select-arm": "ARM"}


class TouchInput(ModeGesture):
    """Keep input freshness/STOP/L1 mapping; physical chords never select a mode."""
    def update(self, axes, pressed, now, valid=True, allow_arm_modifier=False):
        if isinstance(pressed, (list, tuple)) and pressed and list(pressed) not in (["L1"], ["STOP"]):
            # Reuse the existing unsupported-input stop path, without ever
            # entering a physical mode chord or synthesizing neutral sticks.
            return super().update(axes, ["UNSUPPORTED_TOUCH_MODE_BUTTON"], now,
                                  valid=valid, allow_arm_modifier=allow_arm_modifier)
        return super().update(axes, pressed, now, valid=valid,
                              allow_arm_modifier=allow_arm_modifier)


class DualController(LegacyDualController):
    """Production touch-only handoff; an explicit tap grants one bounded start.

    Selection acknowledges the target immediately. Motion waits for the previous
    output stop protocol and an actual neutral sample carrying the new epoch.
    No human-stillness assertion is manufactured and no old request is replayed.
    """
    required_capability = TOUCH_CAPABILITY
    request_actions = (*LegacyDualController.request_actions, *SELECT_ACTIONS)
    PENDING_INPUT_GRACE = .25
    TOUCH_HANDOFF_TIMEOUT = 2.
    POSTURE_INPUT_RECOVERY_SECONDS = 2.

    def __init__(self, dog, arm_backend):
        super().__init__(dog, arm_backend)
        self.dog.touch_posture_control = True
        self.gesture = TouchInput()
        self.touch_grant = None
        self.posture_activation = None
        self.posture_activation_diagnostics = None
        self._posture_timing_scope = None
        self.touch_sample_at = None
        self.reason = "触摸选择机器狗或机械臂"

    def attach(self):
        session = super().attach()
        self.gesture = TouchInput()
        self.touch_grant = None
        self.touch_sample_at = None
        self.posture_activation_diagnostics = None
        self._posture_timing_scope = None
        self.reason = "已连接，触摸选择控制对象"
        return session

    def _cancel_switch(self, reason, now):
        was_pending = self.pending_mode is not None
        super()._cancel_switch(reason, now)
        self.touch_grant = None
        if not self._keep_posture_for_timing(reason, now):
            self._cancel_posture_activation(reason, now)
        if was_pending:
            self.reason = reason + "；请重新触摸控制对象"

    def _stop_all(self, now, reason):
        # A stop/fault/input loss also revokes any future start after a posture.
        # An already transmitted posture is still observed, never replayed.
        if self._keep_posture_for_timing(reason, now):
            self._posture_diagnostic("input_timing_pause",
                "起立执行中：输入短暂延迟，保持零输出并等待新鲜输入", now)
        else:
            self._cancel_posture_activation(reason, now)
        super()._stop_all(now, reason)

    def _posture_diagnostic(self, state, reason, now, request=None):
        continuation = self.posture_activation
        request = request or (continuation["request"] if continuation else None)
        previous = self.posture_activation_diagnostics
        request_id = request["id"] if request else previous.get("request_id") if previous else None
        value = dict(state=state, reason=reason, request_id=request_id, mode_epoch=self.mode_epoch)
        if previous and all(previous.get(k) == v for k, v in value.items()):
            return
        self.posture_activation_diagnostics = dict(value, at_mono_s=now)
        emit("posture_continuation", **value)

    def _cancel_posture_activation(self, reason, now):
        if getattr(self, "posture_activation", None) is not None:
            self._posture_diagnostic("cancelled", reason, now)
            self.posture_activation = None

    def _posture_input_recoverable(self, now):
        continuation = getattr(self, "posture_activation", None)
        return bool(continuation and self.dog.phase == "EXECUTING" and self.mode == "DOG" and
            self.pending_mode is None and self.session == continuation["session"] and
            self.mode_epoch == continuation["epoch"] and self.dog.request_action == "stand" and
            self.dog.request_id == continuation["request"]["id"] and
            0 <= now-continuation["last_fresh_input_at"] < self.POSTURE_INPUT_RECOVERY_SECONDS)

    def _keep_posture_for_timing(self, reason, now):
        scope = getattr(self, "_posture_timing_scope", None)
        return bool(self._posture_input_recoverable(now) and
            (scope == "sample" and reason == "invalid controller sample" or
             scope == "timeout" and reason in ("input timeout", "控制输入或监督循环超时")))

    def reject_buffered_input(self, now, requests=()):
        with self.lock:
            super().reject_buffered_input(now, requests)
            self.gesture = TouchInput()
            self.touch_sample_at = None
            self.reason = "输入积压已停止控制；请重新触摸控制对象"

    def pause_buffered_input(self, now, packets):
        with self.lock:
            paused = super().pause_buffered_input(now, packets)
            if paused:
                self.gesture = TouchInput()
            return paused

    def _active(self):
        return bool(self.pending_mode is None and
            (self.mode == "ARM" and self.arm.phase == "ACTIVE" or
             self.mode == "DOG" and isinstance(self.dog.trial, ContinuousTeleop) and
             self.dog.phase == "TRIAL" and self.dog.trial.phase in ("ARMED", "ACTIVE")))

    def _packet_fresh(self, packet, now):
        ticket_at = next((at for ticket, at in self.dog.tickets if ticket == packet.get("ticket")), None)
        age = packet.get("sample_age_ms")
        axes, keys = packet.get("axes"), packet.get("pressed")
        valid = (self.last_tick is not None and 0 <= now-self.last_tick <= .15 and
            finite(ticket_at) and 0 <= now-ticket_at <= .25 and packet.get("valid") is True and
            finite(age) and 0 <= age <= 150 and isinstance(axes, (list, tuple)) and len(axes) == 4 and
            all(finite(v) and abs(v) <= 1 for v in axes) and isinstance(keys, (list, tuple)) and
            all(isinstance(key, str) for key in keys))
        return valid, ticket_at

    def _selection_blocker(self, now):
        if self.dog.phase in ("CHECKING", "EXECUTING") and self.dog.request_action in ("stand", "lie-down", "wake"):
            return "姿态动作正在执行，暂不能切换"
        if self.dog.phase == "UNKNOWN" and not self.dog.has_posture_confirmation_context():
            return "设备动作结果未知，需先恢复设备状态"
        if not self.dog.enabled or not self.dog.connected or not self.dog.trial_worker_ready:
            return "机器狗控制连接未就绪"
        health = self.dog.check.common_blocker(now, allow_sleeping_lying=True)
        if health:
            return health
        backend = self.backend.snapshot(now)
        if backend.get("fault") and not backend.get("can_confirm_fault"):
            return backend["fault"]
        if self._gripper_state(now).get("busy"):
            return "夹爪动作尚未结束"
        return None

    def _finish_normal_stops(self, now):
        """Release zero-output bookkeeping; never grant motion or clear faults."""
        backend = self.backend.snapshot(now)
        if self.arm.phase == "STOPPING" and backend.get("stop_complete") and backend.get("ready") and not backend.get("fault"):
            self.arm.complete_output_stop()
            self.arm.reason = "停止指令已完成，触摸控制对象可重新开启"
        trial = self.dog.trial
        if (isinstance(trial, ContinuousTeleop) and trial.phase == "STOPPING" and
                trial.last_zero_sent_at is not None and trial.last_zero_sent_at >= trial.stopped_at and
                0 <= now-trial.last_zero_sent_at <= .15 and self.dog.phase != "UNKNOWN" and
                self.dog.check.common_blocker(now, allow_sleeping_lying=True) is None):
            trial.complete_output_stop(now)
            trial.reason = "零指令已发出，触摸控制对象可重新开启"
            if self.dog.phase == "TRIAL":
                self.dog.finish("STABLE", trial.reason)
        self.dog.manual_still_until = -1.

    def _abort_touch(self, reason, now):
        grant = self.touch_grant
        self._stop_all(now, reason)
        self._cancel_switch(reason, now)
        self.reason = reason
        if grant is not None:
            if grant.get("completion_ack") == "STABLE":
                self._posture_diagnostic("cancelled", reason, now, grant["request"])
                # Posture already succeeded. Failure to arm its continuation
                # must not rewrite that physical outcome as a rejected stand.
                self._ack(grant["request"], "STABLE", "起立已完成；连续控制未开启："+reason)
            else:
                self._ack(grant["request"], "REJECTED", reason)

    def _advance_posture_activation(self, now):
        continuation = self.posture_activation
        if continuation is None:
            return
        request = continuation["request"]
        if (self.session != continuation["session"] or self.mode != "DOG" or
                self.mode_epoch != continuation["epoch"] or self.dog.request_id != request["id"] or
                self.dog.request_action != "stand" or now > continuation["until"]):
            self._cancel_posture_activation("起立连续授权的会话、模式、请求或时限已改变", now)
            return
        backend = self.backend.snapshot(now)
        health = self._dog_health(now) or backend.get("fault")
        if (health or not backend.get("ready") or
                self.dog.phase in ("UNKNOWN", "REJECTED")):
            self._cancel_posture_activation(health or self.dog.reason, now)
            self.reason = health or self.dog.reason
            return
        if self.dog.phase != "STABLE":
            return
        if self.dog.check.result(now) != "TARGET_OBSERVED":
            self._cancel_posture_activation("起立结果尚未确认", now)
            self.reason = "起立结果尚未确认；未开启连续控制"
            return
        # The explicit stand request authorizes this one continuation. A new
        # epoch requires a genuinely new neutral sample after posture success.
        self.posture_activation = None
        self.mode_epoch += 1
        self.pending_mode = "DOG"
        self.gesture = TouchInput()
        self.gesture.last_rx = now
        self.touch_grant = dict(request=request, until=now+self.TOUCH_HANDOFF_TIMEOUT,
                                initial_fault=None, completion_ack="STABLE")
        self.reason = "起立已完成；摇杆回中后连续控制自动就绪"
        self._posture_diagnostic("waiting_neutral", self.reason, now, request)

    def _advance_touch(self, packet, now, ticket_at):
        grant = self.touch_grant
        if grant is None:
            return
        if now > grant["until"]:
            self._abort_touch("切换未完成，请回中后重新触摸控制对象", now)
            return
        if not neutral(packet):
            self.reason = "已切换控制对象，摇杆回中后可控制"
            return
        if self.dog.has_posture_confirmation_context():
            reason = self.dog.posture_confirmation_blocker(now)
            if reason:
                self._abort_touch(reason, now)
                return
            self.dog.finish("STABLE", "触摸授权已接受，目标姿态反馈已就绪")
            self.dog.posture_confirmation_consumed = True
            self.dog.manual_still_until = -1.
        backend = self.backend.snapshot(now)
        if backend.get("fault"):
            if (backend.get("fault") != grant["initial_fault"] or not backend.get("can_confirm_fault") or
                    not self.backend.acknowledge_fault(now)):
                self._abort_touch(backend["fault"], now)
                return
            backend = self.backend.snapshot(now)
        health = self._dog_health(now, selecting=True)
        if health:
            self._abort_touch(health, now)
            return
        if not backend.get("ready") or not backend.get("stop_complete"):
            self.reason = "控制对象已选择，正在清除上一模式输出"
            return
        self._finish_normal_stops(now)
        if self.dog.trial and self.dog.trial.busy:
            self.reason = "控制对象已选择，正在发送上一模式零指令"
            return
        if self._gripper_state(now).get("busy"):
            self._abort_touch("夹爪动作尚未结束", now)
            return
        if self.mode == "ARM":
            if backend.get("position_blocker"):
                # Selecting ARM remains useful for explicit recovery. It must
                # not falsely enable Cartesian motion from an invalid seed.
                self.arm.complete_output_stop()
                self.arm.reason = backend['position_blocker']
                self.pending_mode = None
                self.touch_grant = None
                self._ack(grant['request'], 'STABLE', '已选择机械臂；'+backend['position_blocker'])
                return
            self.arm.complete_output_stop()
            self.arm.reason = "触摸授权已接受"
            if not self.arm.receive(packet, now, ticket_at):
                self._abort_touch("等待新鲜摇杆输入", now)
                return
            self.arm.start(now)
        else:
            # Keep reported health, posture/gait/height and finite-velocity checks;
            # no standstill duration or low-speed threshold gates a touch switch.
            if not self.dog.continuous_enabled:
                self._abort_touch("机器狗已选择；服务尚未开放连续遥控", now)
                return
            reason = touch_walking_blocker(self.dog.check, now, stationary=False, velocity_limits=None)
            if reason:
                self._abort_touch("机器狗已选择，行走暂不可用："+reason, now)
                return
            trial = ContinuousTeleop(self.dog.continuous_feedback_envelope,
                self.dog.recover_dog_input_jitter, mapping=self.dog.teleop_mapping)
            trial.receive(packet, now, ticket_at)
            trial.arm(now)
            self.dog.trial = trial
            self.dog.job = None
            self.dog.phase = "TRIAL"
            self.dog.reason = "机器狗触摸遥控已开启"
            self.dog.event += 1
        self.pending_mode = None
        self.touch_grant = None
        self._ack(grant["request"], grant.get("completion_ack", "TRIAL"),
                  "机器狗遥控已开启" if self.mode == "DOG" else "机械臂遥控已开启")
        if grant.get("completion_ack") == "STABLE":
            self._posture_diagnostic("active", "起立完成后的连续控制已就绪", now, grant["request"])

    def accept(self, packet, now):
        with self.lock:
            if self.session is None or packet.get("session") != self.session:
                raise ValueError("wrong session")
            request = packet.get("request")
            if request is not None and (not isinstance(request, dict) or type(request.get("id")) is not int or
                    request["id"] < 1 or request.get("action") not in self.request_actions):
                raise ValueError("invalid touch-control request")
            valid, ticket_at = self._packet_fresh(packet, now)
            new_request = request is not None and request["id"] > self.dog.last_id
            action = request.get("action") if request else None
            pressed = packet.get("pressed")
            physical_stop = isinstance(pressed, (list, tuple)) and "STOP" in pressed
            if physical_stop or new_request and action == "teleop-stop":
                # Stopping must remain possible when the SDK has no valid axes.
                # UI requests retain transport/session/ID freshness, independent
                # of actuator epoch, input sampling or the supervisor's health.
                # An authenticated physical STOP also takes precedence over a
                # selection in the same packet: it can revoke, never grant.
                if new_request:
                    self.dog.last_id = request["id"]
                ticket_fresh = finite(now) and finite(ticket_at) and 0 <= now-ticket_at <= .25
                if not physical_stop and not ticket_fresh:
                    self._ack(request, "REJECTED", "停止请求已过期")
                    return
                previous_epoch = self.mode_epoch
                self._stop_all(now, "操作员停止遥控")
                self._cancel_switch("操作员停止遥控", now)
                if self.mode_epoch == previous_epoch:
                    self.mode_epoch += 1
                self.gesture = TouchInput()
                self.reason = "遥控已停止；触摸控制对象可重新开启"
                if new_request:
                    self._ack(request, "STABLE" if action == "teleop-stop" else "REJECTED",
                        self.reason if action == "teleop-stop" else "STOP 优先：已停止，未接受同包操作请求")
                return
            epoch_ok = (type(packet.get("mode_epoch")) is int and packet["mode_epoch"] == self.mode_epoch and
                        packet.get("mode") == self.mode)
            if not epoch_ok:
                # Packets sent before the target ACK never become input for a new
                # actuator. A pending handoff stays zero; active output is stopped.
                if self._active():
                    self._stop_all(now, "旧模式输入已丢弃")
                if new_request:
                    self.dog.last_id = request["id"]
                    self._ack(request, "REJECTED", "请求属于旧模式，等待当前模式反馈")
                return
            if valid:
                self.touch_sample_at = now
                if self.posture_activation is not None:
                    self.posture_activation["last_fresh_input_at"] = now
                    if (self.posture_activation_diagnostics or {}).get("state") == "input_timing_pause":
                        self._posture_diagnostic("waiting_posture", "输入已恢复，继续等待起立完成", now)
            if new_request and action in SELECT_ACTIONS:
                self.dog.last_id = request["id"]
                if (type(request.get("mode_epoch")) is not int or request["mode_epoch"] != self.mode_epoch or
                        request.get("mode") != self.mode or not valid):
                    self._ack(request, "REJECTED", "请求模式或输入时效已变化")
                    return
                target = SELECT_ACTIONS[action]
                if target == self.mode and (self._active() or self.touch_grant is not None):
                    self._ack(request, "STABLE", "当前控制对象已选择")
                    # An idempotent tap is still a fresh controller sample. It
                    # neither renews the handoff deadline nor discards watchdog
                    # input while the operator taps the already selected target.
                    if self.touch_grant is not None:
                        self.touch_grant["request"] = dict(request)
                    current = dict(packet, request=None)
                    super().accept(current, now)
                    if self.touch_grant is not None:
                        self._advance_touch(current, now, ticket_at)
                    return
                reason = self._selection_blocker(now)
                if reason:
                    self._ack(request, "REJECTED", reason)
                    return
                initial_fault = self.backend.snapshot(now).get("fault")
                self._stop_all(now, "触摸切换控制对象")
                self.mode, self.pending_mode = target, target
                self.mode_epoch += 1
                self.gesture = TouchInput()
                self.gesture.last_rx = now
                self.touch_grant = dict(request=dict(request), until=now+self.TOUCH_HANDOFF_TIMEOUT,
                                        initial_fault=initial_fault)
                self.switch_cancel_reason = self.cancel_diagnostics = None
                self._ack(request, "STABLE", "已选择控制对象，等待新模式回中输入")
                return
            if new_request and action in ("teleop-start", "confirm-stopped"):
                self.dog.last_id = request["id"]
                self._ack(request, "REJECTED", "请直接触摸机器狗或机械臂控制按钮")
                return
            if new_request and action in ("stand", "lie-down", "wake"):
                reason = None
                if (request.get("mode") != self.mode or type(request.get("mode_epoch")) is not int or
                        request["mode_epoch"] != self.mode_epoch or not valid or not neutral(packet)):
                    reason = "姿态请求需要当前模式的新鲜回中输入"
                elif self.mode != "DOG" or self.pending_mode is not None:
                    reason = "请先选择机器狗控制"
                elif self.dog.phase in ("CHECKING", "EXECUTING", "UNKNOWN"):
                    reason = "姿态动作正在执行或结果未知，未接受新的姿态请求"
                elif (self.dog.trial and self.dog.trial.busy and not
                        (action == "lie-down" and self.dog.phase == "TRIAL" and
                         isinstance(self.dog.trial, ContinuousTeleop) and
                         self.dog.trial.phase in ("ARMED", "ACTIVE"))):
                    reason = "正在结束上一项控制，暂不能执行姿态请求"
                if reason:
                    self.dog.last_id = request["id"]
                    self._ack(request, "REJECTED", reason)
                    return
            if action in SELECT_ACTIONS:
                # Consumed request IDs cannot create a new grant after STOP.
                packet = dict(packet, request=None)
            # The App accepts SDK samples up to 200 ms; output leases remain
            # stricter at 150 ms. During an ALREADY SENT stand, a short known
            # timing gap only keeps outputs at zero. It must not silently erase
            # the one explicit continuation (observed field sample: 159 ms).
            # No stale packet refreshes last_fresh_input_at or a motion lease.
            timing_pause = (not valid and request is None and self._posture_input_recoverable(now) and
                self.last_tick is not None and 0 <= now-self.last_tick <= .15 and
                self.arm.timing_sample(packet) and packet.get("pressed") == [] and
                finite(ticket_at) and 0 <= now-ticket_at and
                (packet["sample_age_ms"] > 150 or now-ticket_at > .25))
            self._posture_timing_scope = "sample" if timing_pause else None
            try:
                super().accept(packet, now)
            finally:
                self._posture_timing_scope = None
            if (new_request and action == "stand" and self.mode == "DOG" and
                    self.dog.phase == "CHECKING" and self.dog.request_id == request["id"] and
                    self.dog.request_action == "stand"):
                self.posture_activation = dict(request=dict(request), session=self.session,
                    epoch=self.mode_epoch, until=now+25., last_fresh_input_at=now)
                self._posture_diagnostic("waiting_posture", "本次起立成功后将等待新鲜回中并开启连续控制", now)
            if valid and self.touch_grant is not None:
                self._advance_touch(packet, now, ticket_at)

    def tick(self, now):
        with self.lock:
            # Keep the existing output watchdog stop. Only a bounded input gap
            # during an executing stand retains its zero-output continuation;
            # a stalled supervisor, STOP, hardware fault or disconnect does not.
            input_gap = (self._posture_input_recoverable(now) and self.last_tick is not None and
                0 <= now-self.last_tick <= .15 and self.gesture.last_rx is not None and
                now-self.gesture.last_rx > self.gesture.INPUT_TIMEOUT)
            self._posture_timing_scope = "timeout" if input_gap else None
            try:
                super().tick(now)
            finally:
                self._posture_timing_scope = None
            self._finish_normal_stops(now)
            self._advance_posture_activation(now)
            if self.touch_grant is not None:
                # A fault that appears while the operator is recentering must
                # revoke this tap, even if it clears before the next input.
                backend = self.backend.snapshot(now)
                blocker = self._selection_blocker(now)
                if backend.get("fault") and backend["fault"] != self.touch_grant["initial_fault"]:
                    blocker = backend["fault"]
                if blocker:
                    self._abort_touch(blocker, now)
                elif now > self.touch_grant["until"]:
                    self._abort_touch("切换等待超时，请重新触摸控制对象", now)

    def status(self, now):
        with self.lock:
            result = super().status(now)
            fresh = self.touch_sample_at is not None and 0 <= now-self.touch_sample_at <= .25
            selecting = bool(fresh and self.last_tick is not None and 0 <= now-self.last_tick <= .15 and
                             self._selection_blocker(now) is None)
            result.update(can_select_dog=selecting, can_select_arm=selecting,
                          can_confirm_stopped=False, confirmation_blocker=None, manual_still_valid=False,
                          can_teleop=False, walking_profile="xyz-continuous-v5-touch" if self.dog.continuous_enabled else result["walking_profile"])
            result["dual"].update(protocol=TOUCH_CAPABILITY, mode_switch_policy="touch-v1",
                touch_activation_pending=self.touch_grant is not None or self.posture_activation is not None,
                control_enabled=self._active(),
                confirmation_blocker=None,
                posture_continuation=self.posture_activation_diagnostics)
            # A standing DOG may accept an explicit lie request while its
            # continuous session is active. Controller queues only zero output
            # before the existing single-send posture worker proceeds.
            backend = self.backend.snapshot(now)
            if (self.mode == "DOG" and self.pending_mode is None and self._active() and fresh and
                    self.dog.input_ok(now) and not self._dog_health(now) and
                    backend.get("ready") and not backend.get("fault") and backend.get("stop_complete") and
                    not self._gripper_state(now).get("busy") and result.get("state") == 17):
                result["can_lie"] = True
            # Posture completion is a STABLE result even when that explicit
            # request has also enabled continuous control. Keep its ACK visible
            # so clients cannot stay waiting forever on an internal TRIAL phase.
            if (self._active() and self.ack_action == "stand" and self.ack_phase == "STABLE" and
                    self.ack_id == self.dog.request_id):
                result.update(request_id=self.ack_id, action="stand", phase="STABLE", reason=self.reason)
            if result.get("trial"):
                result["trial"].update(needs_stop_confirmation=False, operator_confirmed_at=None)
            if self.pending_mode is not None or self.posture_activation is not None:
                result["can_stop_teleop"] = True
            return result
