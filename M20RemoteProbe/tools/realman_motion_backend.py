"""Leased arm execution with separate feedback, planner and nonblocking I/O.

Default is shadow mode: the same gate runs, but no TCP socket is created.
Live construction requires explicit calibration verification and allow_motion.
No clear-error, enable, zero-setting or home commands exist here. Gripper
commands are explicit one-shot requests; startup only queries its state.
"""
import errno
import json
from m20_record_events import emit
import socket
import threading
import time

from realman_command_gate import ArmCommandGate
from realman_feedback_backend import FeedbackPreviewBackend
from realman_speed import SPEED, verify_device_limits
from realman_gripper import GripperControl, MAX_MODEL_POSITION
from realman_tracking import (TrackingLeadLimited, CartesianDirectionBlocked,
                              PlanningDeadlineExpired, TARGET_LEAD, TRACKING_DIVERGENCE)


class RealmanMotionBackend:
    def __init__(self, planner, *, allow_motion=False, calibration_verified=False,
                 bind="192.168.1.10", peer="192.168.1.18", feedback=None, gripper_disabled=False):
        if allow_motion and calibration_verified is not True:
            raise ValueError("live motion requires verified hardware zero and model")
        self.simulation = not allow_motion
        self.planner = planner
        self.bind, self.peer = bind, peer
        self.receiver = feedback if feedback is not None else FeedbackPreviewBackend(bind=bind, peer=peer)
        self.gate = ArmCommandGate(calibration_verified=calibration_verified)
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
        self._last_scale = None
        self._last_plan_time = None
        self._last_plan_dt = None
        self._shadow_stop_reply = False
        self._started = False
        self._closing = False
        self._metrics_at = None
        self._metrics_count = 0
        self._reported_tracking_stalls = 0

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
        verify_device_limits(self.bind, self.peer)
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
                if self._closing or self._stop.is_set() or not self._io.is_alive():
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

    def submit(self, twist, valid_until):
        with self._lock:
            if not self._stop.is_set() and not self._closing:
                now = time.monotonic()
                if self._apply_gripper_model_guard():
                    return
                if self.gripper.snapshot(now)['busy'] and any(twist):
                    self.gate.request_stop()
                    return
                self.gate.submit(twist, valid_until, now)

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
                now = time.monotonic()
                if self.gate.receive_stop_reply(reply, now):
                    emit("arm_stop_ack")
                if self.gripper.receive(reply, now):
                    if self.gripper.feedback_at == now and self.gripper.feedback is not None:
                        emit("gripper_feedback", collision_scope=self.gripper_collision_scope, **self.gripper.feedback)
                    elif reply.get("command") == "set_gripper":
                        emit("gripper_ack", accepted=self.gripper.ack, collision_scope=self.gripper_collision_scope)

    def _gripper_io(self, now, arm_sent=None):
        """One nonblocking write at most, after the arm's priority stop/motion."""
        if not self.gripper.enabled or self._closing or arm_sent is not None or not self.gate.connected:
            return None
        if (self.gate.moving or self.gate.need_stop or self.gate.stop_sent_at is not None or
                any(self.gate.twist) or self.gate.pending is not None):
            return None
        arm_ready = (self.gate.health(now) is None and self.gate.stop_complete(now) and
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
                    sent = self.gate.transmit(now, self._send, observe_wire=not self.simulation)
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
                            command_count=self.gate.command_count, target=self.gate.previous,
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
                                command_hz=(self.gate.command_count-self._metrics_count)/(now-self._metrics_at),
                                command_count=self.gate.command_count,
                                tracking_wait_count=self.gate.tracking_wait_count,
                                tracking_stall_count=self.gate.tracking_stall_count,
                                tracking_wait=self.gate.tracking_since is not None,
                                target_lead_rad=TARGET_LEAD,
                                step_scale=self._last_scale, planning_s=self._last_plan_time,
                                integration_s=self._last_plan_dt,
                                measured=self.gate.feedback.joints if self.gate.feedback else None,
                                target=self.gate.previous, twist=self.gate.twist))
                        self._metrics_at, self._metrics_count = now, self.gate.command_count
                    if not self.gate.connected and self._socket:
                        self._socket.close()
                        self._socket = None
                        self._reconnect_at = now+1.
                        emit('boundary', reason='arm transport disconnected')
                        events.append(dict(event='arm_transport_disconnected',
                            detail=self._transport_error, reconnect_after_s=1.))
                for event in events:
                    print(json.dumps(event), flush=True)
                # Connection setup and speed queries run on a separate worker.
                # Recovery only sends stop/query frames and retains the fault
                # latch; previous motion/gripper requests are never replayed.
                self.request_reconnect(automatic=True)
                self._stop.wait(.005)
        except Exception as exc:
            with self._lock:
                self.gate.connected = False
                self.gate.fail("机械臂发送线程退出："+type(exc).__name__)
                self.gripper.disconnect()
            # No restart or replay. Every sent position target has a bounded lead.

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
                    print(json.dumps(dict(event="arm_direction_blocked", detail=detail,
                        measured=job.measured, previous=job.previous, twist=job.twist,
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
                measured=job.measured, previous=job.previous, twist=job.twist,
                dt=job.dt, command_count=self.gate.command_count)), flush=True)

    def _plan_loop(self):
        while not self._stop.is_set():
            with self._lock:
                now = time.monotonic()
                job = self.gate.plan_job(now)
                gripper_job = self._gripper_plan_job(now) if job is None else None
            if gripper_job is not None:
                self._run_gripper_plan(gripper_job)
                self._stop.wait(.001)
                continue
            if job is None:
                self._stop.wait(.005)
                continue
            try:
                result = self.planner.step(job.measured, job.previous, job.twist, job.dt, job.deadline)
            except Exception as exc:
                self._handle_plan_exception(job, exc)
            else:
                with self._lock:
                    if self.gate.accept_plan(job, result.joints, time.monotonic()):
                        emit("arm_plan", joints=tuple(result.joints), step_scale=result.scale, dt=job.dt)
                        self._last_target = list(result.joints)
                        self._last_scale = result.scale
                        self._last_plan_time = result.elapsed_s
                        self._last_plan_dt = job.dt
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
            position_blocker = None
            if f is not None and fault is None:
                check_position = getattr(self.planner, "position_blocker", None)
                if check_position is not None:
                    position_blocker = check_position(f.joints)
            return dict(ready=fault is None, fault=fault,
                gripper_model_blocker=model_blocker,
                position_blocker=position_blocker,
                can_confirm_fault=bool(self.gate.fault and self.gate.calibration_verified and
                    self.gate.stop_complete(now) and self._last_io is not None and 0 <= now-self._last_io <= .15),
                stop_complete=self.gate.stop_complete(now), simulation=self.simulation,
                name=("笛卡尔影子执行 — 不发送命令" if self.simulation else
                      "RML63III-6FB 法兰遥控" if getattr(self.planner, "model_profile", None) else
                      "RML63 笛卡尔实控"),
                twist=list(self.gate.twist), joint_target=self._last_target,
                step_scale=self._last_scale, planning_s=self._last_plan_time,
                integration_s=self._last_plan_dt,
                command_count=self.gate.command_count,
                speed_profile=SPEED.name,
                target_lead_rad=TARGET_LEAD, tracking_divergence_rad=TRACKING_DIVERGENCE,
                tracking_wait=self.gate.tracking_since is not None,
                motion_blocked=self.gate.motion_blocked,
                tracking_wait_count=self.gate.tracking_wait_count,
                tracking_stall_count=self.gate.tracking_stall_count,
                last_tracking_stall=self.gate.last_tracking_stall,
                last_send_interval_s=self.gate.last_send_interval,
                transport_connected=self.gate.connected,
                transport_error=self._transport_error,
                reconnect_in_s=None if self._reconnect_at is None else max(0., self._reconnect_at-now),
                io_age_s=None if self._last_io is None else round(now-self._last_io, 6),
                snapshot_delay_s=round(now-caller_now, 6),
                feedback_age_s=None if f is None else round(now-f.at, 4),
                joint_enabled=None if f is None else list(f.enabled),
                joint_errors=None if f is None else list(f.joint_errors))

    def close(self):
        with self._lock:
            self._closing = True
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
