"""Production touch arm modifier, layered over the posture/mode supervisor.

The explicit desired state is idempotent. Changing coordinate mapping expires
the old vector and epoch, requests a real stop, and waits for new-epoch neutral
input and backend stop acknowledgement. Physical L1 no longer selects a mapping.
"""
from m20_dual_control import DualController as PostureController, TouchInput, GRIPPER_ACTIONS, SELECT_ACTIONS
from m20_posture_service import neutral
from m20_record_events import emit
from realman_teleop import ZERO

ACTION = "set-arm-orientation"
STOW_ACTION = "arm-stow"


class DualController(PostureController):
    request_actions = (*PostureController.request_actions, ACTION, STOW_ACTION)

    def __init__(self, dog, arm_backend):
        super().__init__(dog, arm_backend)
        self.arm.touch_orientation = False
        self.orientation_handoff = False
        self.stow_request = None

    def attach(self):
        with self.lock:
            session = super().attach()
            self.arm.touch_orientation = False
            self.orientation_handoff = False
            self.stow_request = None
            return session

    def _reset_orientation(self, reason):
        if self.arm.touch_orientation:
            emit("arm_orientation", enabled=False, epoch=self.mode_epoch, reason=reason)
        self.arm.touch_orientation = False
        self.arm.modifier = False
        self.orientation_handoff = False

    def _stop_all(self, now, reason):
        pending = getattr(self, "stow_request", None)
        if pending is not None:
            emit("arm_stow_authorization", state="cancelled", request_id=pending["id"],
                 session=pending['session'], mode_epoch=pending['epoch'],
                 task_id=pending.get('task_id'), reason=reason)
        self.stow_request = None
        super()._stop_all(now, reason)
        self._reset_orientation(reason)

    def detach(self, session):
        with self.lock:
            if session == self.session:
                self._reset_orientation("G20连接断开")
            super().detach(session)

    def _orientation_blocker(self, now):
        if self._stow_state(now).get("active"):
            return "机械臂正在收纳，请先停止或等待完成"
        if self.mode != "ARM" or self.pending_mode is not None or self.arm.phase != "ACTIVE":
            return "请先开启机械臂控制"
        backend = self.backend.snapshot(now)
        return (self._dog_health(now) or backend.get("fault") or
                ("机械臂后端未就绪" if not backend.get("ready") else None) or
                ("等待夹爪动作结束" if self._gripper_state(now).get("busy") else None))

    def _stow_state(self, now):
        read = getattr(self.backend, "stow_snapshot", None)
        if read is None:
            return dict(available=False, active=False, phase="IDLE", reason="当前后端未提供机械臂收纳",
                        progress=0., target_deg=None, can_start=False)
        return read(now)

    def _accepted_arm_sample(self, packet, now):
        # Parent session/epoch/ticket checks and ArmTeleop.receive have already
        # accepted this physical sample under the same control lock. Stop the
        # prior manual intent now instead of waiting for the 50 ms supervisor.
        # A direction reversal is not physical neutral. Stow uses real neutral
        # packets to renew its short lease and must never enter this stop path.
        if (self.mode != "ARM" or self.pending_mode is not None or self.arm.phase != "ACTIVE" or
                not any(self.arm.vector) or any(abs(axis) > .12 for axis in self.arm.axes) or
                self.stow_request is not None or self._stow_state(now).get("active")):
            return
        self.arm.vector = ZERO
        # This invalidates pending/in-flight plans without revoking the selected
        # mode or authorizing future motion. Only fresh stick input can resume.
        self.backend.request_stop()
        emit("arm_neutral_stop", received_monotonic_s=now, mode_epoch=self.mode_epoch)

    def pause_buffered_input(self, now, packets):
        with self.lock:
            if self.stow_request is not None or self._stow_state(now).get("active"):
                # The service's existing reject_buffered_input path revokes the
                # epoch and pending request IDs. A trajectory may not use the
                # ordinary manual-control pause/recenter recovery shortcut.
                return False
            return super().pause_buffered_input(now, packets)

    def _gripper_blocker(self, now, backend=None, gripper=None, action=None):
        if self._stow_state(now).get("active"):
            return "机械臂正在收纳，夹爪操作未接受"
        return super()._gripper_blocker(now, backend, gripper, action)

    def _stow_blocker(self, now, state=None):
        state = self._stow_state(now) if state is None else state
        reason = self._orientation_blocker(now)
        if reason:
            return reason
        if (self.session is None or self.last_tick is None or not 0 <= now-self.last_tick <= .15 or
                self.touch_sample_at is None or not 0 <= now-self.touch_sample_at <= .15 or
                now > self.arm.valid_until or not self.dog.input_ok(now)):
            return "请摇杆回中并等待新鲜控制输入"
        if self.orientation_handoff or self.arm.input_paused or self.arm.recenter or any(self.arm.vector):
            return "请等待当前控制停止并保持摇杆回中"
        if not self.backend.snapshot(now).get("stop_complete"):
            return "等待机械臂停止应答和反馈"
        if not state.get("available") or not state.get("can_start"):
            return state.get("reason") or "机械臂收纳当前不可用"
        return None

    def _accept_stow(self, packet, now, epoch_ok, new):
        request = packet["request"]
        if not new:
            return super().accept(dict(packet, request=None), now)
        self.dog.last_id = request["id"]
        valid, ticket_at = self._packet_fresh(packet, now)
        reason = ("请求属于旧模式" if not epoch_ok or request.get("mode") != self.mode or
                  type(request.get("mode_epoch")) is not int or request["mode_epoch"] != self.mode_epoch else
                  "请摇杆回中、松开按键并等待新鲜控制输入" if not valid or not neutral(packet) else None)
        # The parent receives the actual axes, keys and ticket, including on a
        # rejected action. No synthetic neutral sample can keep a lease alive.
        super().accept(dict(packet, request=None), now)
        reason = reason or self._stow_blocker(now)
        if reason:
            self._ack(request, "REJECTED", reason)
            return
        accepted, reason = self.backend.request_stow(min(self.arm.valid_until, now+.15, ticket_at+.25), now)
        if accepted:
            task_id = self._stow_state(now).get('task_id')
            self.stow_request = dict(id=request["id"], session=self.session, epoch=self.mode_epoch,
                                     task_id=task_id)
            emit("arm_stow_authorization", state="accepted", request_id=request["id"],
                 session=self.session, mode_epoch=self.mode_epoch, task_id=task_id, reason=reason)
        # STABLE is the reliable request ACK, not physical completion. The UI
        # displays the independently observed backend phase/progress below.
        self._ack(request, "STABLE" if accepted else "REJECTED", reason)

    def _advance_touch(self, packet, now, ticket_at):
        # A new explicit ARM tap can recover directly; DOG is not a reset step.
        # Do not finish that handoff while the old stow still owns STOP cleanup.
        grant = self.touch_grant
        if grant is not None and self.mode == 'ARM' and self._stow_state(now).get('active'):
            self.reason = '等待收纳停止确认；保持摇杆回中'
            return
        super()._advance_touch(packet, now, ticket_at)
        if (grant is not None and self.touch_grant is None and self.mode == 'ARM' and
                self.pending_mode is None and self.arm.phase == 'ACTIVE' and neutral(packet)):
            # This exact physical neutral sample was accepted by the parent.
            # Synchronously release the backend's post-stow neutral latch, rather
            # than depending on another neutral packet before a later UI tick.
            self.backend.submit(ZERO, min(self.arm.valid_until, now+.15, ticket_at+.25))

    def accept(self, packet, now):
        with self.lock:
            request = packet.get("request")
            keys = packet.get("pressed")
            # STOP has the exact parent priority, even with invalid axes, old
            # epoch or a simultaneous modifier request.
            if isinstance(keys, (list, tuple)) and "STOP" in keys:
                return super().accept(packet, now)
            if isinstance(request, dict) and request.get("action") == "teleop-stop":
                return super().accept(packet, now)
            if self.session is None or packet.get("session") != self.session:
                raise ValueError("wrong session")
            if request is not None and (not isinstance(request, dict) or
                    type(request.get("id")) is not int or request["id"] < 1 or
                    request.get("action") not in self.request_actions):
                raise ValueError("invalid touch-control request")
            epoch_ok = (type(packet.get("mode_epoch")) is int and
                        packet["mode_epoch"] == self.mode_epoch and packet.get("mode") == self.mode)
            new = request is not None and request["id"] > self.dog.last_id
            stow_active = self._stow_state(now).get("active")
            if stow_active:
                valid, _ = self._packet_fresh(packet, now)
                if not epoch_ok or not valid or not neutral(packet):
                    self._stop_all(now, "收纳已取消：控制输入过期、模式变化或摇杆未回中")
                elif new and request["action"] in SELECT_ACTIONS:
                    self._stop_all(now, "触摸控制对象已取消机械臂收纳")
                if request is not None and request["action"] in (ACTION, STOW_ACTION, *GRIPPER_ACTIONS):
                    super().accept(dict(packet, request=None), now)
                    if new:
                        self.dog.last_id = request["id"]
                        self._ack(request, "REJECTED", "机械臂收纳期间未接受其它机械臂动作")
                    return
            if isinstance(request, dict) and request.get("action") == STOW_ACTION:
                return self._accept_stow(packet, now, epoch_ok, new)
            if self.orientation_handoff and not epoch_ok:
                # In-flight old mapping samples cannot renew any output lease.
                # The explicit switch remains zero while its ACK travels back.
                if new:
                    self.dog.last_id = request["id"]
                    self._ack(request, "REJECTED", "等待当前机械臂映射反馈")
                return
            if not isinstance(request, dict) or request.get("action") != ACTION:
                return super().accept(packet, now)
            if not new:
                return super().accept(dict(packet, request=None), now)
            self.dog.last_id = request["id"]
            valid, _ = self._packet_fresh(packet, now)
            reason = ("姿态开关值必须为布尔值" if type(request.get("enabled")) is not bool else
                      "请求属于旧模式" if not epoch_ok or request.get("mode") != self.mode or
                      type(request.get("mode_epoch")) is not int or request["mode_epoch"] != self.mode_epoch else
                      "等待新鲜摇杆输入" if not valid or keys not in ([], ["L1"]) else
                      self._orientation_blocker(now))
            if reason:
                # Rejecting this UI action must not hide a stale epoch, invalid
                # sample or occupied physical key from the existing watchdog.
                super().accept(dict(packet, request=None), now)
                self._ack(request, "REJECTED", reason)
                return
            # Preserve the authenticated physical sample and its diagnostics.
            super().accept(dict(packet, request=None), now)
            reason = self._orientation_blocker(now)
            if reason:
                self._ack(request, "REJECTED", reason)
                return
            enabled = request["enabled"]
            if enabled == self.arm.touch_orientation:
                self._ack(request, "STABLE", "机械臂姿态开关已处于所选状态")
                return
            self.arm.touch_orientation = self.arm.modifier = enabled
            self.arm.vector = ZERO
            self.arm.valid_until = -1.
            self.arm.input_paused = self.arm.recenter = True
            self.arm.recenter_reason = "映射已切换，摇杆回中后可继续控制"
            self.backend.request_stop()
            self.mode_epoch += 1
            self.orientation_handoff = True
            self.touch_sample_at = None
            self.gesture = TouchInput()
            self.gesture.last_rx = now
            emit("arm_orientation", enabled=enabled, epoch=self.mode_epoch, reason="触摸切换")
            self._ack(request, "STABLE", "姿态控制已开启" if enabled else "已恢复平移控制")

    def tick(self, now):
        with self.lock:
            pending = self.stow_request
            if pending is not None:
                state = self._stow_state(now)
                if (pending["session"] != self.session or pending["epoch"] != self.mode_epoch or
                        self.mode != "ARM" or self.pending_mode is not None or self.arm.phase != "ACTIVE" or
                        self.arm.input_paused or self.arm.recenter or self.touch_sample_at is None or
                        not 0 <= now-self.touch_sample_at <= .15 or now > self.arm.valid_until or
                        any(abs(axis) > .12 for axis in self.arm.axes)):
                    self._stop_all(now, "收纳控制授权已失效，请重新触摸控制对象")
                elif not state.get("active"):
                    if state.get("phase") == "COMPLETED":
                        self.stow_request = None
                        emit("arm_stow_authorization", state="completed", request_id=pending["id"],
                             session=pending['session'], mode_epoch=pending['epoch'],
                             task_id=pending.get('task_id'), reason=state.get("reason"))
                    else:
                        self._stop_all(now, state.get("reason") or "机械臂收纳已停止")
            super().tick(now)
            if self.mode != "ARM" or self.arm.phase != "ACTIVE":
                self._reset_orientation("机械臂控制已停止")
            elif self.orientation_handoff and not self.arm.input_paused and not self.arm.recenter:
                self.orientation_handoff = False

    def status(self, now):
        with self.lock:
            value = super().status(now)
            fresh = self.touch_sample_at is not None and 0 <= now-self.touch_sample_at <= .15
            supervisor = self.last_tick is not None and 0 <= now-self.last_tick <= .15
            value["can_set_arm_orientation"] = bool(fresh and supervisor and self._orientation_blocker(now) is None)
            stow = self._stow_state(now)
            value["can_arm_stow"] = bool(fresh and supervisor and self._stow_blocker(now, stow) is None)
            value["dual"]["stow"] = stow
            if stow.get("active"):
                for action in ("can_set_arm_orientation", "can_gripper_open", "can_gripper_close", "can_teleop"):
                    value[action] = False
                value["can_stop_teleop"] = True
            value["dual"]["arm"].update(orientation_policy="touch-v1",
                orientation_enabled=bool(self.arm.touch_orientation),
                orientation_pending_neutral=self.orientation_handoff)
            return value
