"""RF recovery integration. Uses the existing serialized planner and transport."""
import math
import time

from m20_record_events import emit
from realman_limit_recovery import (RecoveryConfig, RecoveryControl, diagnose_limits, plan_recovery,
                                    valid_lease, STOP_SPEED_DEG_S, START_DRIFT)


class LimitRecoveryBackendMixin:
    def _init_limit_recovery(self):
        try:
            config, error = RecoveryConfig.from_planner(self.planner), None
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            config, error = None, '限位恢复不可用：'+str(exc)[:160]
        self.limit_recovery = RecoveryControl(config, error)
        self._limit_neutral_required = False
        self._limit_completed_at = None
        self._limit_reported_phase = None
        self._limit_stop_samples = []
        self._limit_stop_serial = None

    def _request_limit_stop_once(self):
        recovery = self.limit_recovery
        stop_key = (recovery.serial, recovery.stage_index, recovery.command_count)
        if getattr(self, '_limit_stop_serial', None) != stop_key:
            self._limit_stop_serial = stop_key
            self._limit_stop_samples = []
            self.gate.need_stop = True
            self.gate.stop_ack_at = None
        self.gate.request_stop()

    def _limit_stop_stable(self, now):
        feedback, ack = self.gate.feedback, self.gate.stop_ack_at
        speed = self._native_stow_speed(now)
        if (not self.gate.stop_complete(now) or feedback is None or ack is None or
                feedback.at <= ack or speed is None or any(abs(v) > STOP_SPEED_DEG_S for v in speed)):
            self._limit_stop_samples = []
            return False
        samples = getattr(self, '_limit_stop_samples', [])
        if samples and (feedback.at < samples[-1][0] or
                max(abs(a-b) for a,b in zip(feedback.joints, samples[0][1])) > START_DRIFT):
            samples = []
        if not samples or feedback.at > samples[-1][0]:
            samples.append((feedback.at, tuple(feedback.joints)))
        self._limit_stop_samples = samples[-64:]
        return len(samples) >= 3 and samples[-1][0]-samples[0][0] >= .15

    def _limit_owned(self):
        return self.limit_recovery.active

    def _limit_blocker(self, now):
        if self.limit_recovery.config is None:
            return self.limit_recovery.unavailable
        if self.simulation or self._closing or self._stop.is_set():
            return '影子模式或服务停止中，不执行限位恢复'
        if self._limit_owned() or self._stow_owned():
            return '正在执行关节任务或等待停止确认'
        if self._last_io is None or not 0 <= now-self._last_io <= .15:
            return '机械臂发送监控未就绪'
        problem = (self.gate.health(now) or self.gripper.model_blocker or
                   ('夹爪动作尚未结束' if self.gripper.snapshot(now)['busy'] else None) or
                   ('原生速度遥测配置未核实：'+self._stow_speed_setup_error if self._stow_speed_setup_error else None) or
                   ('等待原生关节速度反馈' if self._native_stow_speed(now) is None else None) or
                   ('请保持摇杆回中并等待停止反馈' if not self.gate.stop_complete(now) or
                    any(self.gate.twist) or self.gate.pending is not None else None))
        if problem:
            return problem
        diagnostic = diagnose_limits(tuple(self.gate.feedback.joints), self.limit_recovery.config)
        return None if diagnostic['eligible'] else diagnostic['reason']

    def limit_recovery_snapshot(self, now):
        with self._lock:
            now = time.monotonic()
            state = self.limit_recovery.snapshot()
            state['requires_recenter'] = self._limit_neutral_required
            state['completed_monotonic_s'] = self._limit_completed_at
            feedback = self.gate.feedback
            if feedback is not None and self.limit_recovery.config is not None:
                diagnostic = diagnose_limits(tuple(feedback.joints), self.limit_recovery.config)
                # Current feedback is live; target/identity of an active task remain frozen.
                state['current_deg'] = diagnostic['current_deg']
                if not self._limit_owned() and not self._limit_neutral_required:
                    if state['phase'] != 'IDLE':
                        state['last_result'] = dict(phase=state['phase'], reason=state['reason'],
                                                    request_id=state['request_id'])
                    # Once handed back, show the CURRENT eligibility instead
                    # of a historical joint/target from the previous operation.
                    state['phase'], state['progress'] = 'IDLE', 0.
                    for key in ('joint_index', 'joint_indices', 'directions', 'violations',
                                'target_deg', 'excess_deg', 'limit_deg', 'boundary_only'):
                        state[key] = diagnostic[key]
                    state['stage_index'], state['stage_count'] = 0, len(diagnostic['joint_indices'])
                    state['active_joint_index'], state['stage_pending'] = None, False
                    state['reason'] = diagnostic['reason']
            blocker = self._limit_blocker(now)
            state['can_start'] = blocker is None and not self._limit_neutral_required
            state['start_blocker'] = blocker
            return state

    def request_limit_recovery(self, valid_until, now):
        with self._lock:
            now = time.monotonic()
            blocker = self._limit_blocker(now)
            if blocker or self._limit_neutral_required:
                return False, blocker or '请先摇杆回中'
            accepted, reason = self.limit_recovery.request(valid_until, now, self.gate.feedback,
                                                         self.gate.stop_complete(now))
            if accepted:
                self.gate.generation += 1
                self.gate.revision += 1
                self.gate.pending = self.gate.previous = None
                self.gate.twist, self.gate.until = (0.,)*6, -1.
                self._gripper_proof = None
                self._limit_completed_at = None
                self._limit_stop_samples = []
                self._limit_stop_serial = None
                emit('arm_limit_recovery_request', request_id=self.limit_recovery.serial,
                     diagnostic=self.limit_recovery.diagnostic)
            return accepted, reason

    def renew_limit_recovery(self, valid_until, now):
        with self._lock:
            now = time.monotonic()
            return self.limit_recovery.renew(valid_until, now)

    def confirm_limit_recovery_neutral(self, sample_at, valid_until, now):
        """Supervisor supplies a conservative capture-time lower bound."""
        with self._lock:
            now = time.monotonic()
            if (self._limit_owned() or not self._limit_neutral_required or
                    self.gate.health(now) or not self._limit_stop_stable(now) or
                    not valid_lease(valid_until, now) or type(sample_at) not in (int, float) or
                    not math.isfinite(sample_at) or not 0 <= now-sample_at <= .40 or
                    self._limit_completed_at is not None and sample_at <= self._limit_completed_at):
                return False
            self._limit_neutral_required = False
            self.gate.motion_blocked = None
            self.gate.previous = self.gate.last_send = None
            self.gate.submit((0.,)*6, valid_until, now)
            return True

    def _cancel_limit_recovery(self, reason, failed=False):
        if self.limit_recovery.cancel(reason, failed):
            self._limit_neutral_required = True
            self._limit_completed_at = time.monotonic()
            self._limit_stop_samples = []
            self._request_limit_stop_once()
            # Rejection/geometry failures do not invent a hardware fault. Actual
            # transport and device faults remain latched by the existing gate.
            emit('arm_limit_recovery_cancelled', request_id=self.limit_recovery.serial,
                 reason=reason, failed=failed)

    def _run_limit_recovery_plan(self, job):
        try:
            result = plan_recovery(self.planner, self.limit_recovery.config, job)
            error = None
        except Exception as exc:
            result, error = None, type(exc).__name__+': '+str(exc).replace('\n', ' ')[:180]
        with self._lock:
            if (self.limit_recovery.phase != 'PLANNING' or self.limit_recovery.serial != job['serial'] or
                    self.limit_recovery.stage_index != job['stage_index']):
                return
            now = time.monotonic()
            if error or self.gate.health(now):
                self._cancel_limit_recovery(error or self.gate.health(now), failed=True)
            elif self.limit_recovery.accept_plan(job, result, self.gate.feedback, now):
                emit('arm_limit_recovery_plan', request_id=job['serial'], **result)

    def _limit_recovery_io(self, now):
        recovery = self.limit_recovery
        previous_phase = recovery.phase
        recovery.poll(now, self.gate.feedback, self.gate.health(now), self.gate.stop_complete(now))
        if recovery.phase in ('FAILED', 'CANCELLED') and previous_phase not in ('FAILED', 'CANCELLED'):
            self._limit_neutral_required = True
            self._limit_completed_at = now
            self._request_limit_stop_once()
        if recovery.stop_required:
            # Stage STOP is internal to the original one-button task. Only
            # terminal completion/cancellation hands ownership back to teleop.
            if not recovery.stage_pending:
                self._limit_neutral_required = True
                if self._limit_completed_at is None:
                    self._limit_completed_at = now
            self._request_limit_stop_once()
            sent = self.gate.transmit(now, self._send, observe_wire=not self.simulation)
            if self._limit_stop_stable(now):
                recovery.stopped()
            return sent
        if recovery.phase == 'COMPLETED' and self._limit_completed_at is None:
            # Require the ordinary STOP handshake after the native trajectory,
            # then a later authentic neutral sample before manual control.
            self._limit_neutral_required = True
            self._limit_completed_at = now
            self._limit_stop_samples = []
            recovery.stop_required = True
            self._request_limit_stop_once()
            return self.gate.transmit(now, self._send, observe_wire=not self.simulation)
        self.gate.last_poll = now
        candidate = recovery.next_frame()
        if candidate is None:
            return None
        kind, frame = candidate
        if kind == 'motion' and not recovery.prepare_dispatch(self.gate.feedback, now, self.gate.stop_complete(now)):
            self._limit_neutral_required = True
            self._limit_completed_at = now
            self._request_limit_stop_once()
            return None
        recovery.mark_attempt(kind, now)
        if kind == 'motion':
            self.gate.moving = True
            self.gate.stop_ack_at = None
        try:
            written = self._send(frame)
            if type(written) is not int or written != len(frame):
                raise OSError('partial limit recovery frame')
        except OSError:
            self.gate.connected = False
            self.gate.fail('限位恢复发送结果未知，已停止授权；禁止自动重发')
            self._cancel_limit_recovery(self.gate.fault, failed=True)
            if kind == 'motion':
                emit('arm_limit_recovery_wire', request_id=recovery.serial, wire=frame, ok=False)
            else:
                emit('arm_limit_recovery_query_failed', request_id=recovery.serial, reason=self.gate.fault)
            return None
        if kind == 'motion':
            self.gate.command_count += 1
            self.gate.revision += 1
            self._last_target = list(recovery.target)
            emit('arm_limit_recovery_wire', request_id=recovery.serial, wire=frame, ok=True)
            emit('arm_limit_recovery_dispatch', request_id=recovery.serial,
                 stage_index=recovery.stage_index, stage_count=recovery.stage_count,
                 measured_rad=recovery.motion_start, target_rad=recovery.target)
        return 'limit_recovery_'+kind
