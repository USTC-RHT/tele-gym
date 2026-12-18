"""Leased arm execution with separate feedback, planner and nonblocking I/O.

Default is shadow mode: the same gate runs, but no TCP socket is created.
Live construction requires explicit calibration verification and allow_motion.
No clear-error, enable, zero-setting or home commands exist here. Gripper
commands are explicit one-shot requests; startup only queries its state.
"""
import errno
import json
import math
from m20_record_events import emit
import socket
import threading
import time
import uuid

from realman_command_gate import ArmCommandGate, STOP_FRAME
from realman_feedback_backend import FeedbackPreviewBackend
from realman_speed import SPEED, STREAM_COMMAND, verify_device_limits, verify_stream_firmware
from realman_gripper import GripperControl, MAX_MODEL_POSITION
from realman_recovery_backend import LimitRecoveryBackendMixin
from realman_stow import (StowConfig, StowControl, plan_stow, valid_lease,
                          SPEED_PERCENT as STOW_SPEED_PERCENT, JOINT_MAX_DEG_S,
                          BOX_TOLERANCE, LIMIT_TOLERANCE)
from realman_tracking import (TrackingLeadLimited, CartesianDirectionBlocked,
                              PlanningDeadlineExpired, TARGET_LEAD, TRACKING_DIVERGENCE)

STOW_TASK_SECONDS = 180.
STOW_RETRY_BACKOFF = .5
STOW_RECOVERY_SECONDS = 5.
STOW_RETRY_CODES = frozenset(('START_DRIFT', 'IO_DELAY', 'MOTION_TIMEOUT', 'IDLE_QUERY_TIMEOUT'))
STOW_IDLE_QUERY = b'{"command":"get_arm_current_trajectory"}\r\n'


class RealmanMotionBackend(LimitRecoveryBackendMixin):
    def __init__(self, planner, *, allow_motion=False, calibration_verified=False,
                 bind="192.168.1.10", peer="192.168.1.18", feedback=None, gripper_disabled=False):
        if allow_motion and calibration_verified is not True:
            raise ValueError("live motion requires verified hardware zero and model")
        self.simulation = not allow_motion
        self.planner = planner
        self.bind, self.peer = bind, peer
        self.receiver = feedback if feedback is not None else FeedbackPreviewBackend(bind=bind, peer=peer)
        ik = getattr(planner, 'ik', None)
        self.gate = ArmCommandGate(calibration_verified=calibration_verified,
            joint_bounds=(getattr(planner, 'command_lower', ik.lower),
                          getattr(planner, 'command_upper', ik.upper)) if ik is not None else None,
            joint_model_bounds=(ik.lower, ik.upper) if ik is not None else None,
            reference_seed=getattr(planner, 'feedback_seed', None))
        self._pose_follow = STREAM_COMMAND == 'movep_follow'
        self._teleop_planner = planner
        if self._pose_follow:
            if getattr(planner, 'model_profile', None) is None:
                raise ValueError('pose follow requires the verified replacement flange profile')
            from realman_pose_follow import PoseFollowPlanner
            from realman_pose_gate import PoseCommandGate
            # Stateless source FK uses measured joints only; no IK and no shared
            # mutable KDL solver in the I/O thread. Native stow stays unchanged.
            source = planner.ik.source
            offsets = planner.ik.offsets.copy()
            fk = lambda q: source.fk(q, offsets)
            self._teleop_planner = PoseFollowPlanner(fk)
            self.gate = PoseCommandGate(fk, calibration_verified=calibration_verified,
                position_blocker=planner.position_blocker)
        profile = getattr(planner, "model_profile", None)
        self.gripper_collision_scope = "gripper_sweep"
        if profile is not None:
            # ModelProfile validates the selected tool and frames before creating the planner.
            tool = profile.data["gripper"]
            if tool.get("available") is True and tool.get("action_precheck") == "arm_only":
                self.gripper_collision_scope = "arm_only"
            elif gripper_disabled or not allow_motion:
                self.gripper_collision_scope = None
            else:
                raise ValueError("replacement-arm profile has no supported gripper action precheck")
        self.gripper = GripperControl(enabled=allow_motion, replacement=gripper_disabled,
            max_model_position=MAX_MODEL_POSITION if self.gripper_collision_scope == "gripper_sweep" else None)
        if gripper_disabled and self.gripper_collision_scope == "arm_only":
            self.gripper.disabled_reason = self.gripper.reason = "EG2-4C2 开合已在服务配置中停用"
        self._gripper_proof = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._socket = None
        self._io = self._planner = None
        self._reconnector = None
        self._reconnect_at = None
        self._reconnect_failures = 0
        self._transport_error = None
        self._buffer = b""
        self._last_io = None
        self._receiver_fault = None
        self._last_target = None
        self._last_pose_target = None
        self._last_scale = None
        self._last_plan_time = None
        self._last_plan_dt = None
        self._last_plan_sample = None
        self._shadow_stop_reply = False
        self._started = False
        self._closing = False
        self._metrics_at = None
        self._metrics_count = 0
        self._reported_tracking_stalls = 0
        config, unavailable = StowConfig.from_environment(planner)
        self.stow = StowControl(config, unavailable)
        self._stow_neutral_required = False
        self._stow_reported_phase = None
        self._stow_stop_recovery_serial = None
        self._stow_stop_recovery_active = False
        self._stow_stop_recovery_result = None
        self._stow_task = None
        self._stow_speed_setup_error = None
        self._init_limit_recovery()

    def _stow_owned(self):
        return self.stow.active or bool(self._stow_task and self._stow_task['active'])

    def _native_stow_speed(self, now):
        feedback = self.gate.feedback
        if feedback is None or feedback.blocker(now):
            return None
        speed = getattr(feedback, 'joint_speed_deg_s', None)
        if (not isinstance(speed, (tuple, list)) or len(speed) != 6 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in speed)):
            return None
        return tuple(speed)

    def _stow_event(self, state, **extra):
        task = self._stow_task
        emit('arm_stow_task', task_id=task['id'], state=state,
             attempt=task['attempt'], attempt_id=self.stow.serial,
             task_started_monotonic_s=task['started'], task_deadline_monotonic_s=task['deadline'],
             **extra)

    def _finish_stow_task(self, phase, reason):
        task = self._stow_task
        if task and task['active']:
            task.update(active=False, phase=phase, reason=str(reason), recovery=None)
            self._stow_event(phase, reason=str(reason))

    def _stow_retry_blocker(self, now):
        # A scheduling/timeout label must never mask a simultaneous hard fault.
        if self.gate.health(now):
            return self.gate.health(now)
        speed = self._native_stow_speed(now)
        if speed is None:
            return '收纳缺少有效的控制器关节速度反馈'
        if any(abs(v) > maximum*STOW_SPEED_PERCENT/100.*1.5+1.
               for v, maximum in zip(speed, JOINT_MAX_DEG_S)):
            return '收纳控制器关节速度异常'
        try:
            self.stow.config.check_bounds(self.gate.feedback.joints, LIMIT_TOLERANCE)
        except ValueError as exc:
            return str(exc)
        if self.stow.command_count and not self.stow.accepted:
            return '收纳中断且运动应答未知，禁止自动重试'
        if self.stow.motion_start is not None and self.stow.sent_point is not None:
            goal = tuple(math.radians(v/1000.) for v in self.stow.sent_point)
            if any(not min(a, b)-BOX_TOLERANCE <= q <= max(a, b)+BOX_TOLERANCE
                   for a, q, b in zip(self.stow.motion_start, self.gate.feedback.joints, goal)):
                return '收纳运动偏离已检查的关节范围'
        return None

    def _begin_stow_recovery(self, now):
        task = self._stow_task
        task.update(phase='RECOVERING', reason='收纳暂时中断，正在停止并检查后重新规划',
                    recovery=dict(started=now, last_feedback=None, stable_from=None,
                                  stable_q=None, samples=0, query_at=None, idle=False,
                                  old_query_pending=(self.stow.query_at is not None and
                                                     not self.stow.trajectory_none)))
        self._stow_neutral_required = True
        # Even a planning-only interruption requires a NEW STOP acknowledgement.
        # Do not acknowledge/clear a fault or infer idle from a previous request.
        self.gate.request_stop()
        self.gate.need_stop = True
        self.gate.stop_ack_at = None
        self.gate.last_poll = now
        self._stow_event('RECOVERING', failure_code=self.stow.failure_code,
                         reason=self.stow.reason)

    def _stow_recovery_reply(self, reply, now):
        task = self._stow_task
        recovery = task.get('recovery') if task and task['active'] else None
        if (not recovery or not isinstance(reply, dict) or not (
                    reply.get('state') == 'arm_current_trajectory' or
                    reply.get('command') == 'get_arm_current_trajectory')):
            return False
        if recovery['old_query_pending']:
            # The controller does not echo request IDs. Drain the one old query
            # before issuing another; its late reply can never prove new idle.
            recovery['old_query_pending'] = False
            self._stow_event('OLD_IDLE_REPLY_DRAINED')
            return True
        if recovery['query_at'] is None or now < recovery['query_at']:
            return False
        if now-recovery['query_at'] > self.stow.ACK_TIMEOUT:
            self._cancel_stow('收纳恢复空闲状态回复过期，任务已停止', failed=True)
            return True
        if reply.get('type') != 'none':
            self._cancel_stow('收纳恢复检查发现控制器仍有轨迹，任务已停止', failed=True)
        else:
            recovery['idle'] = True
        return True

    def _stow_recovery_io(self, now):
        task = self._stow_task
        recovery = task['recovery']
        health = self._stow_retry_blocker(now)
        if health or now-recovery['started'] > STOW_RECOVERY_SECONDS:
            self._cancel_stow(health or ('收纳旧状态查询未排空，任务已停止' if recovery['old_query_pending']
                                        else '收纳恢复停止确认超时'), failed=True)
            return None
        self.gate.last_poll = now
        sent = self.gate.transmit(now, self._send, observe_wire=not self.simulation)
        if (not self.gate.stop_complete(now) or self.gate.stop_ack_at is None or
                self.gate.stop_ack_at < recovery['started']):
            return sent
        self.stow.stopped()
        feedback = self.gate.feedback
        if feedback.at <= self.gate.stop_ack_at:
            return sent
        speed = getattr(feedback, 'joint_speed_deg_s', None)
        if (not isinstance(speed, (tuple, list)) or len(speed) != 6 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in speed)):
            self._cancel_stow('收纳恢复缺少原生关节速度反馈', failed=True)
            return sent
        previous = recovery['last_feedback']
        if previous is not None and feedback.at < previous:
            recovery.update(stable_from=None, stable_q=None, samples=0, idle=False)
            return sent
        if previous is None or feedback.at > previous:
            recovery['last_feedback'] = feedback.at
            q = tuple(feedback.joints)
            stationary = max(abs(v) for v in speed) <= .5
            within = (recovery['stable_q'] is not None and
                      max(abs(a-b) for a, b in zip(q, recovery['stable_q'])) <= math.radians(.05))
            if not stationary:
                recovery.update(stable_from=None, stable_q=None, samples=0, idle=False)
            elif not within:
                recovery.update(stable_from=feedback.at, stable_q=q, samples=1, idle=False)
            else:
                recovery['samples'] += 1
        stable = (recovery['samples'] >= 3 and recovery['stable_from'] is not None and
                  feedback.at-recovery['stable_from'] >= .15 and
                  max(abs(v) for v in speed) <= .5 and recovery['stable_q'] is not None and
                  max(abs(a-b) for a, b in zip(feedback.joints, recovery['stable_q'])) <= math.radians(.05))
        if not stable or now-recovery['started'] < STOW_RETRY_BACKOFF:
            return sent
        if recovery['old_query_pending']:
            return sent
        if recovery['query_at'] is None:
            if sent is not None:
                return sent
            # Mark before write; an uncertain write is terminal, never appended/retried.
            recovery['query_at'] = now
            try:
                written = self._send(STOW_IDLE_QUERY)
                if type(written) is not int or written != len(STOW_IDLE_QUERY):
                    raise OSError('partial recovery idle query')
            except OSError:
                self.gate.connected = False
                self._cancel_stow('收纳恢复状态查询写入结果未知，任务已停止', failed=True)
                return None
            self._stow_event('WAIT_IDLE')
            return 'stow_query'
        if not recovery['idle']:
            if now-recovery['query_at'] > self.stow.ACK_TIMEOUT:
                self._cancel_stow('收纳恢复空闲状态查询超时，任务已停止', failed=True)
            return sent
        # Idle reply + current post-ACK stable feedback + live neutral lease are
        # all required. Start a new attempt from THIS measured pose, never replay.
        accepted, reason = self.stow.request(task['until'], now, feedback)
        if not accepted:
            self._cancel_stow('收纳恢复重规划未受理：'+reason, failed=True)
            return sent
        task.update(attempt=task['attempt']+1, phase='RUNNING', recovery=None,
                    reason='已确认停止和控制器空闲，正在从实测姿态重新规划')
        self.gate.generation += 1
        self.gate.job_number += 1
        self.gate.pending = self.gate.previous = None
        self._last_pose_target = self._gripper_proof = None
        self._stow_event('ATTEMPT_STARTED', measured_joints=list(feedback.joints))
        return sent

    def start(self):
        if self._started:
            raise RuntimeError("arm backend already started")
        self._started = True
        try:
            if not self.simulation:
                try:
                    self._socket = self._open_transport()
                except OSError as exc:
                    # A powered-down/booting controller must not take down the
                    # G20 status service. Invalid limits and local configuration
                    # errors still fail startup rather than being retried here.
                    if not self._transient_transport_error(exc):
                        raise
                    self._record_reconnect_failure(exc, startup=True)
            self.receiver.start()
            with self._lock:
                self.gate.connected = self.simulation or self._socket is not None
            self._io = threading.Thread(target=self._io_loop, daemon=True, name="rml63-command-io")
            self._planner = threading.Thread(target=self._plan_loop, daemon=True, name="rml63-cartesian-plan")
            self._io.start()
            self._planner.start()
        except BaseException:
            self.close()
            raise

    def _open_transport(self):
        verify_identity = getattr(self.planner, "verify_device_identity", None)
        if verify_identity is not None:
            verify_identity(self.bind, self.peer)
        verify_stream_firmware(self.bind, self.peer)
        verify_device_limits(self.bind, self.peer)
        if self.stow.config is not None:
            try:
                from realman_stow_telemetry import ensure_joint_speed_feedback
                ensure_joint_speed_feedback(self.bind, self.peer, port=8089)
                self._stow_speed_setup_error = None
            except Exception as exc:
                # This optional telemetry setup must not disable ordinary manual
                # teleoperation. Stow itself requires the actual native speeds.
                self._stow_speed_setup_error = type(exc).__name__+': '+str(exc)[:180]
            emit('arm_stow_telemetry', available=self._stow_speed_setup_error is None,
                 error=self._stow_speed_setup_error)
        candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            candidate.settimeout(3.)
            candidate.bind((self.bind, 0))
            candidate.connect((self.peer, 8080))
            candidate.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            candidate.setblocking(False)
            return candidate
        except BaseException:
            candidate.close()
            raise

    @staticmethod
    def _transient_transport_error(exc):
        # socket.timeout is separate from TimeoutError on deployed Python 3.8.
        return (isinstance(exc, (TimeoutError, socket.timeout, ConnectionRefusedError,
                                 ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) or
                isinstance(exc, OSError) and exc.errno in (
                    errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED,
                    errno.ETIMEDOUT, errno.EHOSTUNREACH, errno.ENETUNREACH,
                    errno.ENETDOWN, errno.EHOSTDOWN, errno.EPIPE))

    def _record_reconnect_failure(self, exc, startup=False):
        retryable = self._transient_transport_error(exc)
        with self._lock:
            if self._closing:
                return
            if retryable:
                self._reconnect_failures += 1
                retry_s = min(30., 3.*2**min(self._reconnect_failures-1, 4))
                self._reconnect_at = time.monotonic()+retry_s
                reason = (("机械臂启动时尚未连接：" if startup else "机械臂重连失败：")+
                    type(exc).__name__+"；检查线缆和供电，服务会自动重试连接")
            else:
                self._reconnect_at = None
                reason = ("机械臂重连配置或速度校验失败："+type(exc).__name__+
                    "；自动重试已停止，请检查配置后重启控制服务")
            self._transport_error = dict(error=type(exc).__name__,
                errno=getattr(exc, 'errno', None))
            self.gate.fail(reason)
            self.gripper.disconnect()
        event = ("arm_transport_startup_deferred" if startup else
                 "arm_transport_reconnect_failed" if retryable else "arm_transport_reconnect_blocked")
        print(json.dumps(dict(event=event, error=type(exc).__name__,
            errno=getattr(exc, 'errno', None), retry_at=self._reconnect_at)), flush=True)

    def _feedback(self):
        feedback, fault = self.receiver.read_feedback()
        self._receiver_fault = fault
        if feedback is not None:
            self.gate.receive_feedback(feedback)
        if fault:
            self.gate.fail(fault)

    def request_reconnect(self, automatic=False):
        """One bounded transport attempt, with backoff for automatic recovery.

        Socket connect/limit queries run outside the control lock. Recovery
        retains a fault latch until fresh stop evidence and human confirmation.
        """
        with self._lock:
            now = time.monotonic()
            if (self.simulation or self._closing or self._stop.is_set() or
                    not self._started or self.gate.connected or
                    self._stow_stop_recovery_active or
                    (self._reconnector is not None and self._reconnector.is_alive())):
                return False
            if automatic and (self._reconnect_at is None or now < self._reconnect_at):
                return False
            if self._io is None or not self._io.is_alive():
                self.gate.fail("机械臂发送线程已退出，请重启 mini PC 控制服务")
                return False
            self.gate.fail("正在重建机械臂通信；恢复后请回中并确认停稳")
            self.gripper.disconnect()
            self._gripper_proof = None
            if self._socket is not None:
                self._socket.close()
                self._socket = None
            self._buffer = b""
            self._reconnector = threading.Thread(target=self._reconnect_transport,
                daemon=True, name="rml63-transport-reconnect")
            self._reconnector.start()
            return True

    def _reconnect_transport(self):
        candidate = None
        try:
            candidate = self._open_transport()
            with self._lock:
                if (self._closing or self._stop.is_set() or not self._io.is_alive() or
                        self._stow_stop_recovery_active):
                    return
                self._socket, candidate = candidate, None
                self._buffer = b""
                self.gate.transport_reconnected()
                self.gripper.transport_reconnected()
                self._gripper_proof = None
                self._reconnect_at = None
                self._reconnect_failures = 0
                self._transport_error = None
            emit("boundary", reason="arm transport reconnected")
            print(json.dumps(dict(event="arm_transport_reconnected",
                manual_confirmation_required=True)), flush=True)
        except Exception as exc:
            self._record_reconnect_failure(exc)
        finally:
            if candidate is not None:
                candidate.close()

    def _recover_stow_stop(self, recovery=False):
        """I/O thread only, called OUTSIDE _lock after a failed transport.

        One short-lived STOP-only connection per attempted stow request. This
        bypasses normal reconnect backoff/identity queries, not motion gates.
        Even an ACK here does not prove physical rest or authorize recovery.
        """
        with self._lock:
            operation = self.limit_recovery if recovery else self.stow
            serial_key = ('limit', operation.serial) if recovery else operation.serial
            if (self.simulation or not self._started or self.gate.connected or
                    not operation.command_count or not operation.active or
                    self._stow_stop_recovery_active or
                    self._stow_stop_recovery_serial == serial_key):
                return None
            serial = operation.serial
            self._stow_stop_recovery_serial = serial_key
            self._stow_stop_recovery_active = True
            if recovery:
                self._cancel_limit_recovery(self.gate.fault or '限位恢复连接失效，停止结果未知', failed=True)
            else:
                self._cancel_stow(self.gate.fault or '收纳连接失效，停止结果未知', failed=True)
            old, self._socket = self._socket, None
            self._buffer = b''
            generation, revision = self.gate.generation, self.gate.revision
            config_id = operation.config.identity if operation.config else None
        # The state lock is released for ALL socket operations. A partial old
        # JSON frame must never be extended with STOP on that same connection.
        started = time.monotonic()
        deadline = started + .75
        candidate = None
        sent = acknowledged = False
        error = None
        old_close_error = None
        stage = 'close_old'

        def set_timeout():
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise TimeoutError('STOP recovery deadline')
            candidate.settimeout(min(.25, remaining))

        try:
            if old is not None:
                try:
                    old.close()
                except OSError as exc:
                    # A previously broken/closed descriptor must not prevent
                    # the independent STOP attempt on the new connection.
                    old_close_error = type(exc).__name__
            stage = 'connect'
            candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            set_timeout()
            candidate.bind((self.bind, 0))
            candidate.connect((self.peer, 8080))
            stage = 'send'
            set_timeout()
            written = candidate.send(STOP_FRAME)
            if type(written) is not int or written != len(STOP_FRAME):
                raise OSError('partial STOP recovery frame')
            sent = True
            stage = 'ack'
            buffer = b''
            for _ in range(8):
                set_timeout()
                chunk = candidate.recv(2048)
                if not chunk:
                    raise ConnectionError('STOP recovery connection closed')
                buffer += chunk
                if len(buffer) > 16384:
                    raise ValueError('oversized STOP recovery reply')
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    try:
                        reply = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        continue
                    if isinstance(reply, dict) and reply.get('command') == 'set_arm_stop':
                        if reply.get('arm_stop') is not True:
                            raise ValueError('STOP recovery rejected')
                        acknowledged = True
                        break
                if acknowledged:
                    break
            if not acknowledged:
                raise TimeoutError('STOP recovery ACK unavailable')
        except Exception as exc:
            error = type(exc).__name__
        finally:
            if candidate is not None:
                try:
                    candidate.close()
                except Exception:
                    pass
            result = dict(request_id=serial, config_id=config_id, sent=sent,
                          acknowledged=acknowledged, physical_stop_confirmed=False,
                          elapsed_s=round(time.monotonic()-started, 6),
                          stage=stage, error=error, old_close_error=old_close_error)
            if recovery:
                result['operation'] = 'limit_recovery'
            with self._lock:
                if recovery:
                    self._limit_stop_recovery_result = result
                else:
                    self._stow_stop_recovery_result = result
                self._stow_stop_recovery_active = False
                # Deliberately retain disconnected/fault/stop_required state.
                # Normal verified reconnect and its fresh STOP handshake remain
                # necessary. This private socket is never adopted by the gate.
            try:
                if stage in ('send', 'ack'):
                    emit('arm_wire', wire=STOP_FRAME, ok=sent, generation=generation,
                         revision=revision, source='limit_stop_recovery' if recovery else 'stow_stop_recovery')
                emit('arm_limit_stop_recovery' if recovery else 'arm_stow_stop_recovery', **result)
            except Exception:
                # Logging failures must not trigger another network attempt.
                pass
        return result

    def submit(self, twist, valid_until):
        with self._lock:
            if not self._stop.is_set() and not self._closing:
                now = time.monotonic()
                if self._limit_owned() or self._limit_neutral_required:
                    # Recovery leases come only from authentic neutral packets
                    # checked by the supervisor; ordinary vector submission
                    # cannot renew or finish this separate operation.
                    if any(twist):
                        self._cancel_limit_recovery('摇杆输入改变，限位恢复已取消')
                    return
                if self._stow_owned():
                    if (not isinstance(twist, (tuple, list)) or len(twist) != 6 or
                            any(type(v) not in (int, float) or not math.isfinite(v)
                                for v in twist) or any(twist)):
                        self._cancel_stow('摇杆输入改变，收纳已取消')
                    elif self._stow_task and self._stow_task['active']:
                        task = self._stow_task
                        if now >= task['deadline']:
                            self._cancel_stow('收纳任务达到180秒总时限，已停止', failed=True)
                        elif now >= task['until'] or not valid_lease(valid_until, now):
                            self._cancel_stow('收纳任务控制输入过期，已取消')
                        else:
                            task['until'] = valid_until
                            if self.stow.phase in ('PLANNING', 'MOVING') and not self.stow.renew(valid_until, now):
                                self._cancel_stow('收纳控制输入过期')
                    elif not self.stow.renew(valid_until, now):
                        self._cancel_stow('收纳控制输入过期')
                    return
                if self._stow_neutral_required:
                    if (isinstance(twist, (tuple, list)) and len(twist) == 6 and
                            all(type(v) in (int, float) and v == 0 for v in twist) and
                            valid_lease(valid_until, now) and self.gate.stop_complete(now)):
                        self._stow_neutral_required = False
                        self.gate.submit(twist, valid_until, now)
                    return
                if self._apply_gripper_model_guard():
                    return
                if self.gripper.snapshot(now)['busy'] and any(twist):
                    self.gate.request_stop()
                    return
                self.gate.submit(twist, valid_until, now)

    def _stow_blocker(self, now):
        if self._limit_owned() or self._limit_neutral_required:
            return '限位恢复或回中交接尚未结束'
        if self.stow.config is None:
            return self.stow.unavailable
        if self.simulation:
            return '影子模式不执行收纳'
        if self._closing or self._stop.is_set():
            return '服务正在停止'
        if self._last_io is None or not 0 <= now-self._last_io <= .15:
            return '机械臂发送监控未就绪'
        speed_ready = self._native_stow_speed(now) is not None
        return (self.gate.health(now) or
                ('收纳速度遥测配置未核实：'+self._stow_speed_setup_error if self._stow_speed_setup_error else None) or
                ('收纳等待原生关节速度反馈' if not speed_ready else None) or self.gripper.model_blocker or
                ('夹爪动作尚未结束' if self.gripper.snapshot(now)['busy'] else None) or
                ('请先回中并等待停止反馈' if (not self.gate.stop_complete(now) or
                    any(self.gate.twist) or self.gate.pending is not None or self._stow_neutral_required) else None))

    def request_stow(self, valid_until, now):
        with self._lock:
            now = time.monotonic()
            if self._stow_owned():
                return False, '正在收纳或等待停止反馈'
            reason = self._stow_blocker(now)
            if reason:
                return False, reason
            try:
                accepted, reason = self.stow.request(valid_until, now, self.gate.feedback)
            except (ValueError, TypeError) as exc:
                return False, str(exc)
            if accepted:
                self._stow_task = dict(id=uuid.uuid4().hex, active=True, phase='RUNNING',
                    reason=reason, started=now, deadline=now+STOW_TASK_SECONDS,
                    until=valid_until, attempt=1, recovery=None)
                # Invalidate any old Cartesian planner result without changing
                # the shared gate's normal teleoperation implementation.
                self.gate.generation += 1
                self.gate.job_number += 1
                self.gate.pending = None
                self.gate.previous = None
                self._last_pose_target = None
                self._gripper_proof = None
                emit('arm_stow_request', request_id=self.stow.serial,
                     task_id=self._stow_task['id'], attempt=1,
                     config_id=self.stow.config.identity,
                     target_mdeg=list(self.stow.config.target_mdeg), speed_percent=STOW_SPEED_PERCENT,
                     execution_mode='controller_movej')
                self._stow_event('STARTED')
            return accepted, reason

    def stow_snapshot(self, now):
        with self._lock:
            now = time.monotonic()
            state = self.stow.snapshot()
            state['telemetry_setup_error'] = self._stow_speed_setup_error
            speed = self._native_stow_speed(now)
            state.update(native_joint_speed_available=speed is not None,
                         joint_speed_deg_s=None if speed is None else list(speed))
            blocker = self._stow_blocker(now)
            state['start_blocker'] = blocker
            state['can_start'] = not self._stow_owned() and blocker is None
            task = self._stow_task
            if task:
                state.update(task_id=task['id'], task_phase=task['phase'], attempt=task['attempt'],
                             attempt_id=self.stow.serial, task_deadline_monotonic_s=task['deadline'],
                             task_remaining_s=max(0., task['deadline']-now))
                if task['active']:
                    state['active'] = True
                    if task['phase'] == 'RECOVERING':
                        state.update(phase='PLANNING', reason=task['reason'],
                                     attempt_phase=self.stow.phase, progress=0.)
                elif task['phase'] in ('FAILED', 'CANCELLED'):
                    state.update(phase=task['phase'], reason=task['reason']+
                        '；停止确认后保持摇杆回中，再点机械臂可恢复手动控制')
            if not self._stow_owned() and self.stow.phase == 'IDLE' and blocker:
                state['reason'] = blocker
            elif (not self._stow_owned() and blocker and
                  (speed is None or self._stow_speed_setup_error)):
                state['reason'] = state['reason']+'；'+blocker
            return state

    def _cancel_stow(self, reason, failed=False):
        was_active = self._stow_owned()
        task_was_active = bool(self._stow_task and self._stow_task['active'])
        self._finish_stow_task('FAILED' if failed else 'CANCELLED', reason)
        self.stow.cancel(reason, failed=failed)
        if task_was_active and self.stow.command_count:
            # A new cancellation/hard fault after a recovery STOP still needs a
            # real stop handshake; the earlier ACK cannot authorize handoff.
            self.stow.stop_required = True
            self.gate.need_stop = True
        if was_active or self.stow.stop_required:
            self._stow_neutral_required = True
            self.gate.request_stop()
            if failed:
                self.gate.fail(reason)

    def _run_stow_plan(self, job):
        try:
            result = plan_stow(self.planner, self.stow.config, job)
            error = None
        except Exception as exc:
            result = None
            error = type(exc).__name__+': '+str(exc).replace('\n', ' ')[:180]
        with self._lock:
            now = time.monotonic()
            if self.stow.phase != 'PLANNING' or self.stow.serial != job['serial']:
                return
            if error:
                self.stow.cancel('收纳路径拒绝：'+error, failed=True)
                self._stow_neutral_required = True
                self.gate.request_stop()
            elif self.gate.health(now):
                self._cancel_stow(self.gate.health(now), failed=True)
            elif self.stow.accept_plan(job, result, self.gate.feedback, now):
                emit('arm_stow_plan', request_id=self.stow.serial, config_id=self.stow.config.identity,
                     task_id=None if self._stow_task is None else self._stow_task['id'],
                     attempt=None if self._stow_task is None else self._stow_task['attempt'],
                     start_rad=job['measured'], target_mdeg=list(self.stow.config.target_mdeg),
                     segment_count=len(result['points']), samples=result['samples'],
                     collision_scope=result['scope'])

    def _stow_io(self, now):
        """Existing I/O thread only. Ordinary gate owns every stop handshake."""
        task = self._stow_task
        if task and task['active']:
            if now >= task['deadline']:
                self._cancel_stow('收纳任务达到180秒总时限，已停止', failed=True)
            elif now >= task['until']:
                self._cancel_stow('收纳任务控制输入过期，已取消')
            elif self.gate.health(now):
                self._cancel_stow(self.gate.health(now), failed=True)
            elif task['recovery'] is not None:
                return self._stow_recovery_io(now)
        old_phase = self.stow.phase
        self.stow.poll(now, self.gate.feedback, self.gate.health(now))
        if task and task['active'] and self.stow.phase == 'FAILED':
            retry_blocker = self._stow_retry_blocker(now)
            if (getattr(self.stow, 'retryable', False) and
                    getattr(self.stow, 'failure_code', None) in STOW_RETRY_CODES and
                    retry_blocker is None):
                self._begin_stow_recovery(now)
                return self._stow_recovery_io(now)
            self._cancel_stow(retry_blocker or self.stow.reason, failed=True)
        elif task and task['active'] and self.stow.phase == 'CANCELLED':
            self._finish_stow_task('CANCELLED', self.stow.reason)
        if self.stow.phase in ('CANCELLED', 'FAILED') and old_phase in ('PLANNING', 'MOVING'):
            self._stow_neutral_required = True
            self.gate.request_stop()
            if self.stow.phase == 'FAILED' and not self.gate.fault:
                self.gate.fail(self.stow.reason)
        if self.stow.stop_required:
            if self.stow.phase == 'FAILED' and not self.gate.fault:
                self.gate.fail(self.stow.reason)
            self.gate.request_stop()
            sent = self.gate.transmit(now, self._send, observe_wire=not self.simulation)
            if self.gate.stop_complete(now):
                self.stow.stopped()
            return sent
        if self.stow.phase == 'COMPLETED' and task and task['active']:
            self.gate.moving = False
            self.gate.previous = self.gate.last_send = None
            self.gate.revision += 1
            # The one task retains the original authentic neutral lease. Hand it
            # to manual control synchronously so no hidden neutral latch remains.
            self.gate.submit((0.,)*6, task['until'], now)
            self._stow_neutral_required = False
            self._finish_stow_task('COMPLETED', self.stow.reason)
        # Gate.poll() interprets a zero twist as a STOP. While stow owns motion,
        # it has its own fresh-input/feedback/I/O watchdog and never calls poll.
        self.gate.last_poll = now
        candidate = self.stow.next_frame()
        if candidate is None:
            return None
        kind, frame = candidate
        self.stow.mark_attempt(kind, now)
        if kind == 'motion':
            self.gate.moving = True
            self.gate.stop_ack_at = None
        try:
            written = self._send(frame)
            if type(written) is not int or written != len(frame):
                raise OSError('partial stow frame')
        except OSError:
            if kind == 'motion':
                emit('arm_stow_wire', wire=frame, ok=False, request_id=self.stow.serial,
                     task_id=None if task is None else task['id'], attempt=None if task is None else task['attempt'],
                     config_id=self.stow.config.identity, segment=self.stow.index)
            self.gate.connected = False
            self._cancel_stow('收纳发送结果未知，禁止自动重发；请确认停止', failed=True)
            return None
        if kind == 'motion':
            self.gate.command_count += 1
            self.gate.revision += 1
            emit('arm_stow_wire', wire=frame, ok=True, request_id=self.stow.serial,
                 task_id=None if task is None else task['id'], attempt=None if task is None else task['attempt'],
                 config_id=self.stow.config.identity, segment=self.stow.index)
            self._last_target = [math.radians(v/1000.) for v in self.stow.sent_point]
            return 'stow_motion'
        return 'stow_query'

    def gripper_snapshot(self, now):
        with self._lock:
            state = self.gripper.snapshot(time.monotonic())
            state["collision_scope"] = self.gripper_collision_scope if self.gripper.enabled else None
            if state["collision_scope"] == "arm_only":
                state["reason"] += "；仅检查机械臂本体，夹爪安装位姿未标定，请现场确认开合空间"
            return state

    def request_gripper(self, action, valid_until, now):
        with self._lock:
            now = time.monotonic()
            if self._limit_owned() or self._limit_neutral_required:
                return False, '限位恢复或回中交接期间不接受夹爪操作'
            if self._stow_owned():
                self._cancel_stow('夹爪请求取消收纳；停止后请重新操作夹爪')
                return False, '收纳已取消，等待停止后请重新操作夹爪'
            if not self.gripper.enabled:
                return False, self.gripper.disabled_reason
            if self._closing or self._stop.is_set():
                return False, "服务正在停止"
            model_blocker = self._apply_gripper_model_guard()
            if model_blocker:
                return False, model_blocker
            if (self.gate.health(now) or not self.gate.stop_complete(now) or
                    any(self.gate.twist) or self.gate.pending is not None):
                return False, "请先将摇杆回中，等待机械臂停止反馈"
            accepted, reason = self.gripper.request(action, valid_until, now)
            if accepted:
                self._gripper_proof = None
            return accepted, reason

    def cancel_gripper_pending(self):
        with self._lock:
            self.gripper.cancel_pending()
            self._gripper_proof = None

    def _apply_gripper_model_guard(self):
        """Under _lock: invalidate arm work before the next transport write."""
        blocker = self.gripper.model_blocker
        if blocker:
            self._cancel_limit_recovery(blocker, failed=True)
            if self._stow_owned():
                self._cancel_stow(blocker, failed=True)
            self.gate.request_stop()
            self.gripper.cancel_pending(blocker)
            self._gripper_proof = None
        return blocker

    def _gripper_plan_job(self, now):
        """Plan the configured collision check for this single operator request."""
        self.gripper.poll(now)
        if (self.gripper.pending is None or self.gripper.model_blocker or not self.gripper.enabled or self._closing or
                self.gate.health(now) or not self.gate.stop_complete(now) or
                any(self.gate.twist) or self.gate.pending is not None):
            return None
        serial = self.gripper.request_serial
        if self._gripper_proof is not None and self._gripper_proof['serial'] == serial:
            return None
        return dict(serial=serial, pending=self.gripper.pending,
                    measured=self.gate.feedback.joints,
                    generation=self.gate.generation, revision=self.gate.revision,
                    deadline=min(self.gripper.pending[1], now+self.gate.PLAN_LEASE))

    def _run_gripper_plan(self, job):
        """ROS/model work outside the transport lock; never sends a command."""
        error = None
        try:
            if self.gripper_collision_scope == 'arm_only':
                check = getattr(self.planner, 'check_stationary_arm', None)
                invalid = '机械臂本体静止姿态预检不可用或未通过'
            else:
                check = getattr(self.planner, 'check_gripper_sweep', None)
                invalid = '夹爪开合碰撞预检不可用或未通过'
            if not callable(check) or check(job['measured'], job['deadline']) is not True:
                raise ValueError(invalid)
        except Exception as exc:
            error = type(exc).__name__+': '+str(exc).replace('\n', ' ')[:150]
        with self._lock:
            now = time.monotonic()
            if (self.gripper.pending != job['pending'] or
                    self.gripper.request_serial != job['serial']):
                return
            if error or now >= job['deadline']:
                reason = '夹爪开合预检失败，未发送：'+(error or '计算已过期')
                self.gripper.cancel_pending(reason)
                self._gripper_proof = None
            else:
                self._gripper_proof = dict(job, checked_at=now)
                reason = None
        if reason:
            print(json.dumps(dict(event='gripper_preflight_rejected', reason=reason,
                                  collision_scope=self.gripper_collision_scope)), flush=True)

    def _gripper_proof_valid(self, now):
        proof = self._gripper_proof
        return bool(proof is not None and self.gripper.pending == proof['pending'] and
                    self.gripper.request_serial == proof['serial'] and
                    self.gate.generation == proof['generation'] and
                    self.gate.revision == proof['revision'] and
                    0 <= now-proof['checked_at'] <= .15 and
                    self.gate.feedback is not None and
                    max(abs(a-b) for a, b in zip(self.gate.feedback.joints, proof['measured'])) <= .003)

    def request_stop(self):
        with self._lock:
            self._cancel_limit_recovery('收到停止请求，限位恢复已取消')
            self._cancel_stow('收到停止请求，收纳已取消')
            self.gate.request_stop()

    def acknowledge_fault(self, now):
        with self._lock:
            return self.gate.acknowledge_fault(time.monotonic())

    def _send(self, frame):
        if self.simulation:
            payload = json.loads(frame)
            if payload["command"] == "set_arm_stop":
                self._shadow_stop_reply = True
            return len(frame)
        try:
            return self._socket.send(frame)
        except OSError as exc:
            self._transport_error = dict(error=type(exc).__name__,
                errno=getattr(exc, 'errno', None), operation='send')
            raise

    def _normal_limit_guard(self, now):
        """Final latest-feedback check for Cartesian commands only."""
        if self._limit_owned() or self._stow_owned():
            return True
        check = (getattr(self.planner, 'feedback_position_blocker', None) or
                 getattr(self.planner, 'strict_position_blocker', None))
        feedback = self.gate.feedback
        reason = check(feedback.joints) if check is not None and feedback is not None else None
        if reason:
            if self.gate.moving or any(self.gate.twist) or self.gate.pending is not None:
                self.gate.request_stop()
                self.gate.motion_blocked = reason
            # Idle measurements are exposed by position_blocker. Do not turn
            # one transient idle sample into a historical movement lock.
            # Existing movement/following locks are NEVER cleared here.
            return False
        return True

    def _read_replies(self):
        if self.simulation:
            if self._shadow_stop_reply:
                self._shadow_stop_reply = False
                self.gate.receive_stop_reply(dict(command="set_arm_stop", arm_stop=True), time.monotonic())
            return
        # Bounded receive work so a controller reply flood cannot starve the watchdog.
        for _ in range(4):
            try:
                chunk = self._socket.recv(4096)
            except BlockingIOError:
                return
            if not chunk:
                raise ConnectionError("controller closed connection")
            self._buffer += chunk
            if len(self._buffer) > 16384:
                raise ConnectionError("oversized controller reply")
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                try:
                    reply = json.loads(line)
                except (ValueError, UnicodeError, RecursionError):
                    self.gate.fail("机械臂返回无效 JSON")
                    continue
                if not isinstance(reply, dict):
                    self.gate.fail("机械臂返回无效对象")
                    continue
                now = time.monotonic()
                if self.limit_recovery.receive(reply, now):
                    emit('arm_limit_recovery_reply', request_id=self.limit_recovery.serial, reply=reply)
                if self._stow_recovery_reply(reply, now) or self.stow.receive(reply, now):
                    emit('arm_stow_reply', request_id=self.stow.serial, reply=reply,
                         task_id=None if self._stow_task is None else self._stow_task['id'])
                if self.gate.receive_stop_reply(reply, now):
                    emit("arm_stop_ack")
                if self.gripper.receive(reply, now):
                    if self.gripper.feedback_at == now and self.gripper.feedback is not None:
                        emit("gripper_feedback", collision_scope=self.gripper_collision_scope, **self.gripper.feedback)
                    elif reply.get("command") == "set_gripper":
                        emit("gripper_ack", accepted=self.gripper.ack, collision_scope=self.gripper_collision_scope)

    def _gripper_io(self, now, arm_sent=None):
        """One nonblocking write at most, after the arm's priority stop/motion."""
        if self._limit_owned() or self._limit_neutral_required:
            return None
        if not self.gripper.enabled or self._closing or arm_sent is not None or not self.gate.connected:
            return None
        stow_readonly = self.stow.phase == 'MOVING' and not self.stow.stop_required
        if ((self.gate.moving and not stow_readonly) or self.gate.need_stop or self.gate.stop_sent_at is not None or
                any(self.gate.twist) or self.gate.pending is not None):
            return None
        arm_ready = (not self._stow_owned() and self.gate.health(now) is None and self.gate.stop_complete(now) and
                     not any(self.gate.twist) and self.gate.pending is None)
        if self.gripper.pending is not None:
            if self._gripper_proof is None:
                arm_ready = False
            elif not self._gripper_proof_valid(now):
                self.gripper.cancel_pending('夹爪预检后姿态/请求发生变化或证明过期，请回中后重新操作')
                self._gripper_proof = None
                arm_ready = False
        candidate = self.gripper.next_frame(now, arm_ready)
        if candidate is None:
            return None
        kind, payload = candidate
        if self._stow_owned() and kind == 'action':
            # Only voltage/gripper-state queries may coexist with a stow.
            self.gripper.cancel_pending('收纳运行中不能执行夹爪动作')
            return None
        try:
            written = self._send(payload)
            if type(written) is not int or written != len(payload):
                raise OSError("partial gripper/query frame")
        except OSError:
            if kind == "action":
                emit("gripper_wire", wire=payload, action=self.gripper.action, ok=False,
                     collision_scope=self.gripper_collision_scope)
            self.gripper.send_uncertain(kind, now)
            # A truncated JSON frame must not be extended by another command.
            self.gate.connected = False
            self.gate.fail("机械臂命令连接写入失败，夹爪结果需现场确认")
            return dict(event="gripper_transport_failure", kind=kind, collision_scope=self.gripper_collision_scope)
        self.gripper.sent(kind, now)
        if kind == 'action':
            emit('gripper_wire', wire=payload, action=self.gripper.action, ok=True,
                 collision_scope=self.gripper_collision_scope)
            self._gripper_proof = None
            return dict(event="gripper_command_sent", action=self.gripper.action,
                        command_count=self.gripper.command_count, collision_scope=self.gripper_collision_scope)
        return None

    def _io_loop(self):
        try:
            while not self._stop.is_set():
                events = []
                with self._lock:
                    self._feedback()
                    previous_ack = self.gate.stop_ack_at
                    try:
                        if self.gate.connected:
                            self._read_replies()
                    except OSError as exc:
                        self._transport_error = dict(error=type(exc).__name__,
                            errno=getattr(exc, 'errno', None), operation='recv')
                        self.gate.connected = False
                        self.gate.fail("机械臂命令连接断开，停止结果需现场确认")
                        self.gripper.disconnect()
                    if self.gate.stop_ack_at is not None and self.gate.stop_ack_at != previous_ack:
                        events.append(dict(event="arm_stop_ack", simulation=self.simulation,
                            command_count=self.gate.command_count,
                            joints=None if self.gate.feedback is None else self.gate.feedback.joints))
                    now = time.monotonic()
                    self._last_io = now
                    was_moving = self.gate.moving
                    self._apply_gripper_model_guard()
                    if not self._limit_owned() and not self._stow_owned():
                        self._normal_limit_guard(now)
                    sent = (self._limit_recovery_io(now) if self._limit_owned() else
                            self._stow_io(now) if self._stow_owned() else
                            self.gate.transmit(now, self._send, observe_wire=not self.simulation))
                    if self.limit_recovery.phase != self._limit_reported_phase:
                        self._limit_reported_phase = self.limit_recovery.phase
                        recovery_state = self.limit_recovery_snapshot(now)
                        emit('arm_limit_recovery_phase', **recovery_state)
                        events.append(dict(event='arm_limit_recovery_phase',
                            command_attempts=self.limit_recovery.command_count, **recovery_state))
                    if self.stow.phase != self._stow_reported_phase:
                        self._stow_reported_phase = self.stow.phase
                        emit('arm_stow_phase', **self.stow_snapshot(now))
                    if (self.gate.connected and self.gate.stop_sent_at is not None and
                            now-self.gate.stop_sent_at > self.gate.STOP_ACK_TIMEOUT):
                        # Re-establish a stop handshake rather than leaving an
                        # apparently connected socket permanently unconfirmable.
                        # The new transport still cannot authorize any motion.
                        self._transport_error = dict(error='StopAckTimeout',
                            errno=None, operation='stop_handshake')
                        self.gate.connected = False
                        self.gripper.disconnect()
                    if self.gate.tracking_stall_count != self._reported_tracking_stalls:
                        self._reported_tracking_stalls = self.gate.tracking_stall_count
                        events.append(dict(event='arm_tracking_paused',
                            command_count=self.gate.command_count,
                            diagnostic=self.gate.last_tracking_stall))
                    if sent == "motion" and not was_moving:
                        events.append(dict(event="arm_motion_start", simulation=self.simulation,
                            command_count=self.gate.command_count, target=self.gate.target_values(self.gate.previous),
                            target_space='pose_quat' if self._pose_follow else 'joint_rad',
                            joints=self.gate.feedback.joints))
                    elif sent == "stop":
                        events.append(dict(event="arm_stop_sent", simulation=self.simulation,
                            command_count=self.gate.command_count))
                    gripper_event = self._gripper_io(time.monotonic(), sent)
                    if gripper_event:
                        events.append(gripper_event)
                    if self._metrics_at is None:
                        self._metrics_at = now
                    elif now-self._metrics_at >= 1.:
                        if self.gate.moving:
                            events.append(dict(event="arm_motion_metrics",
                                stream_command=STREAM_COMMAND,
                                command_hz=(self.gate.command_count-self._metrics_count)/(now-self._metrics_at),
                                command_count=self.gate.command_count,
                                tracking_wait_count=self.gate.tracking_wait_count,
                                tracking_stall_count=self.gate.tracking_stall_count,
                                tracking_wait=self.gate.tracking_since is not None,
                                target_lead_rad=None if self._pose_follow else TARGET_LEAD,
                                target_space='pose_quat' if self._pose_follow else 'joint_rad',
                                step_scale=self._last_scale, planning_s=self._last_plan_time,
                                integration_s=self._last_plan_dt,
                                sample_monotonic_s=now,
                                feedback_monotonic_s=self.gate.feedback.at if self.gate.feedback else None,
                                last_send_monotonic_s=self.gate.last_send,
                                planning_sample=self._last_plan_sample,
                                measured=self.gate.feedback.joints if self.gate.feedback else None,
                                target=self.gate.target_values(self.gate.previous), twist=self.gate.twist))
                        self._metrics_at, self._metrics_count = now, self.gate.command_count
                    if not self.gate.connected and self._socket:
                        self._socket.close()
                        self._socket = None
                        self._reconnect_at = now+1.
                        emit('boundary', reason='arm transport disconnected')
                        events.append(dict(event='arm_transport_disconnected',
                            detail=self._transport_error, reconnect_after_s=1.))
                # Priority STOP rescue runs in this same I/O thread, outside
                # the state lock and before normal reconnect/logging work.
                self._recover_stow_stop()
                self._recover_stow_stop(recovery=True)
                for event in events:
                    print(json.dumps(event), flush=True)
                # Connection setup and speed queries run on a separate worker.
                # Recovery only sends stop/query frames and retains the fault
                # latch; previous motion/gripper requests are never replayed.
                self.request_reconnect(automatic=True)
                self._stop.wait(.005)
        except Exception as exc:
            with self._lock:
                # A stow target can last longer than a Cartesian lead. If the
                # existing I/O thread fails, make one best-effort STOP on its
                # still-valid socket before exiting. Never append to a socket
                # invalidated by a partial write, or infer a confirmed stop.
                self._cancel_stow("机械臂发送线程异常，收纳已取消", failed=True)
                self._cancel_limit_recovery('机械臂发送线程异常，限位恢复已取消', failed=True)
                self.gate.fail("机械臂发送线程退出："+type(exc).__name__)
                if self.gate.connected:
                    try:
                        self.gate.transmit(time.monotonic(), self._send,
                                           observe_wire=not self.simulation)
                    except Exception:
                        pass
                self.gate.connected = False
                self.gripper.disconnect()
            self._recover_stow_stop()
            self._recover_stow_stop(recovery=True)
            # No restart or replay. A native MOVEJ may continue on the controller
            # if STOP cannot reach it; a host fault is not proof of physical stop.

    def _handle_plan_exception(self, job, exc):
        with self._lock:
            # Canceled or superseded work must not affect the current input.
            if (job.number != self.gate.job_number or
                    job.generation != self.gate.generation or
                    job.revision != self.gate.revision or not any(self.gate.twist)):
                return
            now = time.monotonic()
            detail = str(exc).replace("\n", " ")[:180]
            if isinstance(exc, PlanningDeadlineExpired) and now >= job.deadline:
                # An expired calculation has no target to send. Retry from fresh
                # feedback, without refreshing either output watchdog timestamp.
                # poll still stops stale input/feedback or >150 ms without output.
                self.gate.poll(now, io_tick=False)
                print(json.dumps(dict(event="arm_plan_expired", detail=detail,
                    job=job.number, elapsed_s=now-job.created_at,
                    command_count=self.gate.command_count, fault=self.gate.fault)), flush=True)
                return
            if isinstance(exc, CartesianDirectionBlocked):
                if self.gate.block_direction(job, now):
                    feedback_check = (getattr(self.planner, 'feedback_position_blocker', None) or
                                      getattr(self.planner, 'strict_position_blocker', lambda q: None))
                    strict = feedback_check(job.measured)
                    if strict:
                        self.gate.motion_blocked = strict
                    print(json.dumps(dict(event="arm_direction_blocked", detail=detail,
                        measured=job.measured, previous=self.gate.target_values(job.previous), twist=job.twist,
                        command_count=self.gate.command_count)), flush=True)
                return
            if isinstance(exc, TrackingLeadLimited) and not self.simulation:
                first_wait = self.gate.tracking_since is None
                if self.gate.defer_tracking(job, now) and first_wait:
                    print(json.dumps(dict(event="arm_tracking_wait",
                        command_count=self.gate.command_count)), flush=True)
                return
            if isinstance(exc, TrackingLeadLimited) and self.simulation:
                self.gate.fail("影子目标达到超前上限：实体未运动，回中并确认停稳后可重新预览")
            else:
                self.gate.fail("机械臂笛卡尔规划失败："+type(exc).__name__+": "+detail)
            print(json.dumps(dict(event="arm_plan_failure", error=type(exc).__name__,
                detail=detail, simulation=self.simulation,
                measured=job.measured, previous=self.gate.target_values(job.previous), twist=job.twist,
                dt=job.dt, command_count=self.gate.command_count)), flush=True)

    def _plan_loop(self):
        while not self._stop.is_set():
            with self._lock:
                now = time.monotonic()
                recovery_job = (self.limit_recovery.plan_job(self.gate.feedback, now)
                                if self._limit_owned() and self.gate.feedback is not None else None)
                stow_job = (self.stow.plan_job(self.gate.feedback, now)
                            if not self._limit_owned() and self._stow_owned() and self.gate.feedback is not None else None)
                owned = self._limit_owned() or self._limit_neutral_required or self._stow_owned()
                job = None if owned else self.gate.plan_job(now)
                gripper_job = self._gripper_plan_job(now) if job is None and not owned else None
            if recovery_job is not None:
                self._run_limit_recovery_plan(recovery_job)
                self._stop.wait(.001)
                continue
            if stow_job is not None:
                self._run_stow_plan(stow_job)
                self._stop.wait(.001)
                continue
            if gripper_job is not None:
                self._run_gripper_plan(gripper_job)
                self._stop.wait(.001)
                continue
            if job is None:
                self._stop.wait(.005)
                continue
            try:
                if self._pose_follow:
                    # Observation of current arm geometry only. Controller IK
                    # and its future path are NOT prechecked by host collision IK.
                    self.planner.check_stationary_arm(job.measured, job.deadline)
                result = self._teleop_planner.step(job.measured, job.previous, job.twist, job.dt, job.deadline)
            except Exception as exc:
                self._handle_plan_exception(job, exc)
            else:
                with self._lock:
                    target = result.target if self._pose_follow else result.joints
                    now = time.monotonic()
                    if self._normal_limit_guard(now) and self.gate.accept_plan(job, target, now):
                        values = self.gate.target_values(target)
                        integration_dt = min(job.dt, .02) if self._pose_follow else job.dt
                        if self._pose_follow:
                            emit("arm_plan", pose_quat=values, step_scale=result.scale, dt=integration_dt,
                                 job_dt=job.dt,
                                 command_type='movep_follow', host_ik=False,
                                 collision_scope='measured_arm_only')
                            self._last_target = None
                            self._last_pose_target = list(values)
                        else:
                            emit("arm_plan", joints=tuple(result.joints), step_scale=result.scale, dt=job.dt)
                            self._last_target = list(result.joints)
                        self._last_scale = result.scale
                        self._last_plan_time = result.elapsed_s
                        self._last_plan_dt = integration_dt
                        # Keep one coherent accepted PlanJob for offline replay.
                        # The periodic metric's live feedback/target may already
                        # belong to a later command. Accepted is not proof sent.
                        self._last_plan_sample = dict(job=job.number,
                            generation=job.generation, revision=job.revision,
                            created_monotonic_s=job.created_at,
                            measured=tuple(job.measured), previous=self.gate.target_values(job.previous),
                            twist=tuple(job.twist), dt=integration_dt, job_dt=job.dt,
                            target=values, scale=result.scale,
                            target_space='pose_quat' if self._pose_follow else 'joint_rad',
                            planning_s=result.elapsed_s, accepted_not_sent=True)
            self._stop.wait(.001)

    def snapshot(self, now):
        with self._lock:
            # The caller timestamp predates acquiring this lock. I/O may have
            # published a newer heartbeat/feedback meanwhile. Observe time and
            # protected state together, without clamping genuine invalid ages.
            caller_now = now
            now = time.monotonic()
            model_blocker = self._apply_gripper_model_guard()
            fault = self.gate.health(now) or model_blocker
            if self._last_io is None or not 0 <= now-self._last_io <= .15:
                fault = fault or "机械臂发送监视线程未就绪或超时"
            f = self.gate.feedback
            native_speed = self._native_stow_speed(now)
            position_blocker = None
            if f is not None and fault is None:
                check_position = (getattr(self.planner, 'feedback_position_blocker', None) or
                                  getattr(self.planner, 'strict_position_blocker', None) or
                                  getattr(self.planner, "position_blocker", None))
                if check_position is not None:
                    position_blocker = check_position(f.joints)
            return dict(ready=fault is None, fault=fault,
                gripper_model_blocker=model_blocker,
                position_blocker=position_blocker,
                joint_limit_status=(self.planner.feedback_limit_status(f.joints)
                    if f is not None and hasattr(self.planner, 'feedback_limit_status') else None),
                limit_recovery_active=self._limit_owned(),
                limit_recovery_neutral_required=self._limit_neutral_required,
                can_confirm_fault=bool(self.gate.fault and self.gate.calibration_verified and
                    self.gate.stop_complete(now) and self._last_io is not None and 0 <= now-self._last_io <= .15),
                stop_complete=self.gate.stop_complete(now) and not self._limit_owned(), simulation=self.simulation,
                name=("笛卡尔影子执行 — 不发送命令" if self.simulation else
                      "RML63III-6FB 法兰遥控" if getattr(self.planner, "model_profile", None) else
                      "RML63 笛卡尔实控"),
                twist=list(self.gate.twist), joint_target=self._last_target,
                pose_target_quat=self._last_pose_target,
                host_inverse_kinematics=not self._pose_follow,
                teleop_collision_scope='measured_arm_only' if self._pose_follow else 'sampled_joint_target_path',
                step_scale=self._last_scale, planning_s=self._last_plan_time,
                integration_s=self._last_plan_dt,
                command_count=self.gate.command_count,
                speed_profile=SPEED.name,
                stream_command=STREAM_COMMAND,
                target_lead_rad=None if self._pose_follow else TARGET_LEAD,
                tracking_divergence_rad=None if self._pose_follow else TRACKING_DIVERGENCE,
                tracking_wait=self.gate.tracking_since is not None,
                motion_blocked=self.gate.motion_blocked,
                tracking_wait_count=self.gate.tracking_wait_count,
                tracking_stall_count=self.gate.tracking_stall_count,
                last_tracking_stall=self.gate.last_tracking_stall,
                last_send_interval_s=self.gate.last_send_interval,
                transport_connected=self.gate.connected,
                transport_error=self._transport_error,
                stow_stop_recovery=self._stow_stop_recovery_result,
                limit_stop_recovery=getattr(self, '_limit_stop_recovery_result', None),
                stow_neutral_required=self._stow_neutral_required,
                native_joint_speed_available=native_speed is not None,
                joint_speed_deg_s=None if native_speed is None else list(native_speed),
                reconnect_in_s=None if self._reconnect_at is None else max(0., self._reconnect_at-now),
                io_age_s=None if self._last_io is None else round(now-self._last_io, 6),
                snapshot_delay_s=round(now-caller_now, 6),
                feedback_age_s=None if f is None else round(now-f.at, 4),
                joint_enabled=None if f is None else list(f.enabled),
                joint_errors=None if f is None else list(f.joint_errors))

    def close(self):
        with self._lock:
            self._closing = True
            self._cancel_limit_recovery('服务关闭，限位恢复已取消')
            self._cancel_stow('服务关闭，收纳已取消')
            self.gate.request_stop()
            self.gripper.cancel_pending()
        # Let the independent I/O loop send stop and receive its reply before shutdown.
        deadline = time.monotonic()+.4
        while self._io and self._io.is_alive() and time.monotonic() < deadline:
            with self._lock:
                if self.gate.stop_complete(time.monotonic()):
                    break
            self._stop.wait(.01)
        self._stop.set()
        for thread in (self._io, self._planner):
            if thread:
                thread.join(.2)
        if self._socket:
            self._socket.close()
            self._socket = None
        self.receiver.close()
        with self._lock:
            stopped = self.gate.stop_complete(time.monotonic())
            self.gate.connected = False
            self.gripper.disconnect()
        return stopped
