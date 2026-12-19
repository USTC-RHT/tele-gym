"""Explicit RF touch authorization for bounded joint-limit recovery."""
from m20_arm_touch_control import DualController as ArmTouchController
from m20_dual_control import SELECT_ACTIONS, GRIPPER_ACTIONS
from m20_posture_service import neutral
from m20_record_events import emit
from realman_teleop import ZERO

RECOVERY_ACTION = 'arm-limit-recover'


class DualController(ArmTouchController):
    request_actions = (*ArmTouchController.request_actions, RECOVERY_ACTION)

    def __init__(self, dog, arm_backend):
        super().__init__(dog, arm_backend)
        self.limit_request = None

    def attach(self):
        with self.lock:
            session = super().attach()
            self.limit_request = None
            return session

    def _limit_state(self, now):
        read = getattr(self.backend, 'limit_recovery_snapshot', None)
        return read(now) if read else dict(available=False, active=False, can_start=False,
            phase='IDLE', reason='当前后端未提供限位恢复', requires_recenter=False)

    def _limit_busy(self, now):
        state = self._limit_state(now)
        return state.get('active') or state.get('requires_recenter')

    def _stop_all(self, now, reason):
        pending = getattr(self, 'limit_request', None)
        if pending is not None:
            emit('arm_limit_recovery_authorization', state='cancelled', request_id=pending['id'],
                 session=pending['session'], mode_epoch=pending['epoch'], reason=reason)
        self.limit_request = None
        super()._stop_all(now, reason)

    def detach(self, session):
        with self.lock:
            if session == self.session:
                self.limit_request = None
            super().detach(session)

    def _accepted_arm_sample(self, packet, now):
        if self._limit_busy(now):
            return
        super()._accepted_arm_sample(packet, now)

    def pause_buffered_input(self, now, packets):
        if self._limit_busy(now):
            return False
        return super().pause_buffered_input(now, packets)

    def _orientation_blocker(self, now):
        if self._limit_busy(now):
            return '限位恢复或回中交接尚未完成'
        return super()._orientation_blocker(now)

    def _gripper_blocker(self, now, backend=None, gripper=None, action=None):
        if self._limit_busy(now):
            return '限位恢复或回中交接期间不接受夹爪操作'
        return super()._gripper_blocker(now, backend, gripper, action)

    def _recovery_blocker(self, now, state=None):
        state = self._limit_state(now) if state is None else state
        if self.mode != 'ARM' or self.pending_mode is not None or self.arm.phase not in ('READY', 'ACTIVE'):
            return '请先选择机械臂并等待停止反馈'
        backend = self.backend.snapshot(now)
        reason = (self._dog_health(now) or backend.get('fault') or
            ('机械臂后端未就绪' if not backend.get('ready') else None) or
            ('收纳尚未结束' if self._stow_state(now).get('active') else None) or
            ('夹爪动作尚未结束' if self._gripper_state(now).get('busy') else None))
        if reason:
            return reason
        if (self.session is None or self.last_tick is None or not 0 <= now-self.last_tick <= .15 or
                self.touch_sample_at is None or not 0 <= now-self.touch_sample_at <= .15 or
                now > self.arm.valid_until or not self.dog.input_ok(now) or
                any(abs(v) > .12 for v in self.arm.axes) or any(self.arm.vector) or
                not backend.get('stop_complete')):
            return '请保持摇杆回中并等待新鲜停止反馈'
        if not state.get('available') or not state.get('can_start'):
            return state.get('start_blocker') or state.get('reason') or '限位恢复当前不可用'
        return None

    def _complete_limit_neutral(self, packet, now, ticket_at):
        state = self._limit_state(now)
        if (not state.get('requires_recenter') or state.get('active') or self.mode != 'ARM' or
                self.pending_mode is not None or not neutral(packet)):
            return
        valid, _ = self._packet_fresh(packet, now)
        if not valid or self._dog_health(now):
            return
        until = min(self.arm.valid_until, now+.15, ticket_at+.25)
        # The ticket existed before this packet was assembled. Subtracting SDK
        # sample age from that SERVER timestamp is a conservative lower bound
        # on capture time, unlike receive-now minus age (network delay unknown).
        sample_lower_bound = ticket_at-packet['sample_age_ms']/1000.
        if not self.backend.confirm_limit_recovery_neutral(sample_lower_bound, until, now):
            return
        pending = self.limit_request
        resume = (pending is not None and pending['session'] == self.session and
                  pending['epoch'] == self.mode_epoch and state.get('phase') == 'COMPLETED')
        self.limit_request = None
        self._reset_orientation('限位恢复结束')
        # A later explicit ARM selection may already have completed in the
        # parent on this same real neutral packet. Do not consume that grant.
        keep_new_selection = pending is None and self.arm.phase == 'ACTIVE'
        if not keep_new_selection:
            self.arm.complete_output_stop()
            self.arm.reason = state.get('reason') or '限位恢复已结束'
        if resume:
            # This is the actual new physical sample, never synthesized neutral.
            if self.arm.receive(packet, now, ticket_at):
                self.arm.start(now)
                self.reason = '限位恢复完成，机械臂连续遥控已就绪'
                emit('arm_limit_recovery_authorization', state='completed',
                     request_id=pending['id'], session=self.session, mode_epoch=self.mode_epoch)

    def accept(self, packet, now):
        with self.lock:
            request = packet.get('request')
            keys = packet.get('pressed')
            if (isinstance(keys, (tuple, list)) and 'STOP' in keys or
                    isinstance(request, dict) and request.get('action') == 'teleop-stop'):
                return super().accept(packet, now)
            if self.session is None or packet.get('session') != self.session:
                raise ValueError('wrong session')
            if request is not None and (not isinstance(request, dict) or type(request.get('id')) is not int or
                    request['id'] < 1 or request.get('action') not in self.request_actions):
                raise ValueError('invalid limit-recovery request')
            valid, ticket_at = self._packet_fresh(packet, now)
            epoch_ok = (type(packet.get('mode_epoch')) is int and packet['mode_epoch'] == self.mode_epoch and
                        packet.get('mode') == self.mode)
            new = request is not None and request['id'] > self.dog.last_id
            action = request.get('action') if request else None
            state = self._limit_state(now)
            if state.get('active'):
                if not epoch_ok or not valid or not neutral(packet):
                    self._stop_all(now, '限位恢复已取消：输入过期、模式变化或摇杆离中')
                elif new and action in SELECT_ACTIONS:
                    self._stop_all(now, '切换控制对象已取消限位恢复')
                if action in (RECOVERY_ACTION, 'arm-stow', 'set-arm-orientation', *GRIPPER_ACTIONS):
                    super().accept(dict(packet, request=None), now)
                    if new:
                        self.dog.last_id = request['id']
                        self._ack(request, 'REJECTED', '限位恢复期间未接受其它机械臂动作或重复恢复')
                    return
            if action == RECOVERY_ACTION:
                # Consume the authentic packet through the normal watchdogs.
                super().accept(dict(packet, request=None), now)
                if not new:
                    return
                self.dog.last_id = request['id']
                reason = ('恢复请求属于旧模式' if not epoch_ok or request.get('mode') != self.mode or
                          type(request.get('mode_epoch')) is not int or request['mode_epoch'] != self.mode_epoch else
                          '恢复需要新鲜的摇杆回中输入' if not valid or not neutral(packet) else
                          self._recovery_blocker(now))
                if reason:
                    self._ack(request, 'REJECTED', reason)
                    return
                accepted, reason = self.backend.request_limit_recovery(
                    min(self.arm.valid_until, now+.15, ticket_at+.25), now)
                if accepted:
                    self.limit_request = dict(id=request['id'], session=self.session, epoch=self.mode_epoch)
                    self.arm.complete_output_stop()
                    self.arm.reason = reason
                    self._reset_orientation('开始限位恢复')
                    emit('arm_limit_recovery_authorization', state='accepted', request_id=request['id'],
                         session=self.session, mode_epoch=self.mode_epoch)
                self._ack(request, 'STABLE' if accepted else 'REJECTED', reason)
                return
            super().accept(packet, now)
            if epoch_ok and valid:
                self._complete_limit_neutral(packet, now, ticket_at)

    def _tick_limit_recovery(self, now, backend, health):
        state = self._limit_state(now)
        pending = self.limit_request
        if not state.get('active') and not state.get('requires_recenter'):
            return False
        self.arm.vector = ZERO
        self.arm.reason = state.get('reason') or '等待限位恢复结束'
        if health:
            self._stop_all(now, health)
            return True
        if state.get('active'):
            if (pending is None or pending['session'] != self.session or pending['epoch'] != self.mode_epoch or
                    self.mode != 'ARM' or self.pending_mode is not None or self.touch_sample_at is None or
                    not 0 <= now-self.touch_sample_at <= .15 or now >= self.arm.valid_until or
                    not self.dog.input_ok(now) or any(abs(v) > .12 for v in self.arm.axes)):
                self._stop_all(now, '限位恢复控制授权失效')
            elif state.get('phase') in ('WAITING_STOP', 'PLANNING', 'MOVING'):
                self.backend.renew_limit_recovery(min(self.arm.valid_until, now+.15), now)
        return True

    def status(self, now):
        with self.lock:
            value = super().status(now)
            state = self._limit_state(now)
            value['dual']['limit_recovery'] = state
            value['can_arm_limit_recover'] = self._recovery_blocker(now, state) is None
            if state.get('active') or state.get('requires_recenter') and self.mode == 'ARM':
                for name in ('can_set_arm_orientation', 'can_gripper_open', 'can_gripper_close',
                             'can_arm_stow', 'can_teleop', 'can_arm_limit_recover'):
                    value[name] = False
                value['can_stop_teleop'] = True
                value['dual']['control_enabled'] = False
                value['dual']['arm']['reason'] = state.get('reason')
            return value
