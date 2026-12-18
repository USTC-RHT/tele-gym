"""Last-mile arm command state machine, independent of ROS and sockets.

One owner must serialize all methods and the actual nonblocking write. Planning
runs outside that lock. A planning result is usable only for the same input
generation, command revision and short lease. This module never opens a socket.
"""
import math
from m20_record_events import emit
from dataclasses import dataclass

from g20_mode_switch import finite
from realman_state import ArmFeedback, joint_frame
from realman_teleop import ZERO
from realman_speed import SPEED
from realman_tracking import TrackingLeadLimited, TRACKING_DIVERGENCE
from realman_joint_limits import validate_follow_target, FollowMarginBlocked

STOP_FRAME = b'{"command":"set_arm_stop"}\r\n'


@dataclass(frozen=True)
class PlanJob:
    number: int
    generation: int
    revision: int
    measured: tuple
    previous: object  # Joint tuple, or the pose gate's explicitly typed PoseTarget.
    twist: tuple
    dt: float
    created_at: float
    deadline: float


class ArmCommandGate:
    PERIOD = .02
    PLAN_LEASE = .06
    STOP_ACK_TIMEOUT = .3
    TRACKING_STALL_TIMEOUT = 1.

    def reference_from_measured(self, measured):
        return self.reference_seed(measured) if self.reference_seed is not None else measured

    def copy_target(self, target):
        return tuple(target)

    def target_values(self, target):
        return None if target is None else tuple(target)

    def frame(self, target, measured, previous, dt):
        if self.joint_model_bounds is not None:
            validate_follow_target(target, measured, previous,
                *self.joint_model_bounds, *self.joint_bounds)
        elif self.joint_bounds is not None:
            if (not isinstance(target, (tuple, list)) or len(target) != 6 or
                    not all(finite(v) for v in target)):
                raise ValueError('invalid joint target')
            # Feedback resolution never widens command limits. Recheck both
            # the planner result and the exact integer values sent on the wire.
            lower, upper = self.joint_bounds
            for i, (value, low, high) in enumerate(zip(target, lower, upper)):
                encoded = math.radians(round(math.degrees(value)*1000)/1000.)
                if not low <= value <= high or not low <= encoded <= high:
                    raise ValueError('J%d target exceeds strict model limits' % (i+1))
        return joint_frame(target, measured, previous, dt)

    def tracking_error(self, target, measured):
        return max(abs(a-b) for a, b in zip(target, measured))

    def tracking_diverged(self, error):
        return error > TRACKING_DIVERGENCE

    def tracking_progress_threshold(self):
        return .0005

    def tracking_diagnostic(self, now, error, stalled_for):
        return dict(at=now, lead_rad=error, no_progress_s=stalled_for)

    def tracking_message(self, error, stalled_for):
        return ("机械臂跟随暂停：目标差 %.3f rad，%.2f 秒未收敛；"
                "已请求停止，请摇杆回中后重试" % (error, stalled_for))

    def __init__(self, calibration_verified=False, joint_bounds=None, reference_seed=None,
                 joint_model_bounds=None):
        self.joint_bounds = None
        if joint_bounds is not None:
            lower, upper = (tuple(float(v) for v in values) for values in joint_bounds)
            if (len(lower) != 6 or len(upper) != 6 or
                    not all(math.isfinite(a) and math.isfinite(b) and a < b
                            for a, b in zip(lower, upper))):
                raise ValueError('invalid joint command limits')
            self.joint_bounds = (lower, upper)
        self.joint_model_bounds = None
        if joint_model_bounds is not None:
            lower, upper = (tuple(float(v) for v in values) for values in joint_model_bounds)
            if (self.joint_bounds is None or len(lower) != 6 or len(upper) != 6 or
                    not all(math.isfinite(a) and math.isfinite(b) and
                            a <= sl < sh <= b for a, sl, sh, b in
                            zip(lower, *self.joint_bounds, upper))):
                raise ValueError('invalid model/command bounds')
            self.joint_model_bounds = (lower, upper)
        if reference_seed is not None and not callable(reference_seed):
            raise ValueError('invalid measured joint reference')
        self.reference_seed = reference_seed
        self.calibration_verified = calibration_verified is True
        self.connected = False
        self.feedback = None
        self.generation = self.revision = self.job_number = 0
        self.twist, self.until = ZERO, -1.
        self.previous = None
        self.last_send = None
        self.last_poll = None
        self.moving = False
        self.need_stop = False
        self.stop_sent_at = None
        self.stop_ack_at = None
        self.fault = None
        self.pending = None
        self.command_count = 0
        self.last_plan_activity = None
        self.retry_at = 0.
        self.tracking_since = None
        self.tracking_progress_at = None
        self.tracking_reference = None
        self.tracking_wait_count = 0
        self.tracking_stall_count = 0
        self.last_tracking_stall = None
        self.last_send_interval = None
        self.motion_blocked = None

    def _clear_tracking(self):
        self.tracking_since = self.tracking_progress_at = None
        self.tracking_reference = None
        self.retry_at = 0.

    def receive_feedback(self, feedback):
        if not isinstance(feedback, ArmFeedback):
            raise ValueError("expected decoded arm feedback")
        self.feedback = feedback

    def health(self, now):
        if self.fault:
            return self.fault
        if not self.calibration_verified:
            return "机械臂零位/标定尚未核对"
        if not self.connected:
            return "机械臂命令连接未就绪"
        if self.feedback is None:
            return "等待机械臂反馈"
        return self.feedback.blocker(now)

    def _invalidate(self):
        self.generation += 1
        self.pending = None
        self.twist, self.until = ZERO, -1.

    def request_stop(self):
        self._clear_tracking()
        if any(self.twist) or self.pending is not None:
            self._invalidate()
        if self.moving:
            self.need_stop = True
        self.previous = None

    def fail(self, reason):
        self.fault = str(reason)
        self.request_stop()

    def transport_reconnected(self):
        """A new transport proves neither a stop nor permission to move."""
        self._invalidate()
        self.revision += 1
        self._clear_tracking()
        self.previous = self.last_send = None
        self.feedback = None
        self.stop_sent_at = self.stop_ack_at = None
        self.connected = True
        self.need_stop = True
        self.fault = "机械臂通信已恢复，等待停止应答及新的触摸授权"

    def submit(self, twist, until, now):
        if (not isinstance(twist, (tuple, list)) or len(twist) != 6 or
                not all(finite(v) for v in twist) or not finite(now) or
                not finite(until) or not 0 < until-now <= .151 or
                math.sqrt(sum(v*v for v in twist[:3])) > SPEED.linear_guard+1e-9 or
                math.sqrt(sum(v*v for v in twist[3:])) > SPEED.angular_guard+1e-9):
            self.fail("机械臂指令无效或过期")
            return False
        if not any(twist):
            self.request_stop()
            if self.stop_complete(now):
                self.motion_blocked = None
            return True
        if self.motion_blocked:
            return False
        if (self.health(now) or self.need_stop or self.stop_sent_at is not None or
                self.stop_ack_at is not None and self.feedback.at < self.stop_ack_at):
            self.request_stop()
            return False
        # Refreshing an identical live vector must not discard a valid in-flight
        # calculation. Changed vectors and expired leases still invalidate it.
        if tuple(twist) != self.twist or now >= self.until:
            self.generation += 1
            self.pending = None
        self.twist, self.until = tuple(twist), until
        return True

    def poll(self, now, io_tick=True):
        if not finite(now):
            self.fail("机械臂发送时钟无效")
            return
        if io_tick and self.last_poll is not None and not 0 <= now-self.last_poll <= .15:
            if self.moving or any(self.twist):
                self.fail("机械臂发送线程超时")
        if io_tick:
            self.last_poll = now
        reason = self.health(now)
        if reason and (self.moving or any(self.twist)):
            self.fail(reason)
        if now >= self.until:
            self.request_stop()
        activity = max(self.last_send or -1., self.last_plan_activity or -1.)
        if self.moving and any(self.twist) and now-activity > .15:
            self.fail("机械臂规划输出超时")
        if self.tracking_since is not None and self.feedback is not None:
            lead = self.tracking_error(self.previous, self.feedback.joints)
            if lead < self.tracking_reference-self.tracking_progress_threshold():
                self.tracking_reference, self.tracking_progress_at = lead, now
            if now-self.tracking_progress_at > self.TRACKING_STALL_TIMEOUT:
                stalled_for = now-self.tracking_progress_at
                self.tracking_stall_count += 1
                self.last_tracking_stall = self.tracking_diagnostic(now, lead, stalled_for)
                if SPEED.name == "device":
                    # Healthy feedback without progress is a bounded motion
                    # pause, not a failed connection. Discard the old target;
                    # the same stop ACK / fresh feedback / neutral contract as
                    # an infeasible direction is required before moving again.
                    self.request_stop()
                    self.motion_blocked = self.tracking_message(lead, stalled_for)
                else:
                    self.fail("机械臂持续未跟上目标：等待反馈推进超过 1 秒")
        if self.stop_sent_at is not None and now-self.stop_sent_at > self.STOP_ACK_TIMEOUT:
            self.fault = "机械臂停止应答超时，停止结果未知"

    def plan_job(self, now):
        self.poll(now, io_tick=False)
        if (self.health(now) or self.need_stop or self.stop_sent_at is not None or
                not any(self.twist) or self.pending is not None or
                now < self.retry_at):
            return None
        try:
            previous = (self.previous if self.previous is not None else
                        self.reference_from_measured(self.feedback.joints))
        except ValueError as exc:
            # A fresh real violation must stop planning, not kill its worker.
            self.request_stop()
            self.motion_blocked = str(exc)
            return None
        self.job_number += 1
        # Integrate time already elapsed, never accumulated missing motion or
        # a prediction based on the previous send interval. Plan-ahead remains
        # 20 ms; a delayed device-profile retry can use up to 50 ms. Since this
        # interval has already elapsed, the final rate check remains valid.
        dt = self.PERIOD
        if SPEED.name == "device" and self.moving and self.last_send is not None:
            dt = min(.05, max(self.PERIOD, now-self.last_send))
        return PlanJob(self.job_number, self.generation, self.revision,
            self.feedback.joints, previous,
            self.twist, dt, now, min(self.until, now+self.PLAN_LEASE))

    def defer_tracking(self, job, now):
        """A completed current plan found no room. Send nothing and retry.

        Only this explicit planner result refreshes the planner watchdog; stale
        results, expired input, missing feedback and stuck hardware still stop.
        The previously transmitted finite target is never extended or replayed.
        """
        self.poll(now, io_tick=False)
        if not self._current(job, now):
            return False
        reference = self.previous if self.previous is not None else job.previous
        if self.tracking_diverged(self.tracking_error(reference, self.feedback.joints)):
            self.fail("previous command too far ahead of measured state")
            return False
        if self.previous is None:
            return False
        if self.tracking_since is None:
            self.tracking_since = self.tracking_progress_at = now
            self.tracking_reference = self.tracking_error(self.previous, self.feedback.joints)
        self.last_plan_activity = now
        self.retry_at = now+self.PERIOD
        self.tracking_wait_count += 1
        return True

    def block_direction(self, job, now):
        """Stop this infeasible direction without disarming teleoperation.

        Neutral input AFTER stop acknowledgement and fresh feedback is needed
        before another direction. Held input cannot restart automatically.
        """
        self.poll(now, io_tick=False)
        if not self._current(job, now):
            return False
        self.request_stop()
        self.motion_blocked = "当前方向无可行小步：请摇杆回中后换方向"
        return True

    def _current(self, job, now):
        return (job.number == self.job_number and job.generation == self.generation and
                job.revision == self.revision and job.created_at <= now < job.deadline and
                now < self.until and any(self.twist) and not self.need_stop and
                self.stop_sent_at is None and self.health(now) is None)

    def accept_plan(self, job, target, now):
        self.poll(now, io_tick=False)
        if not isinstance(job, PlanJob) or not self._current(job, now):
            return False
        try:
            # Check against the latest measurement, not the older planning sample.
            self.frame(target, self.feedback.joints, job.previous, job.dt)
        except FollowMarginBlocked as exc:
            self.request_stop()
            self.motion_blocked = str(exc)+'；请摇杆回中后重试向内移动'
            return False
        except TrackingLeadLimited:
            self.defer_tracking(job, now)
            return False
        except ValueError as exc:
            self.fail(str(exc))
            return False
        self.pending = (job, self.copy_target(target))
        return True

    def transmit(self, now, send, observe_wire=False):
        """Call under the owner lock with a nonblocking send(bytes)->byte_count.

        Partial writes are never retried as a motion command. The transport must
        close on connected=False; an incomplete JSON frame must not be extended
        by another command or replayed on a new connection.
        """
        self.poll(now)
        is_stop = self.need_stop and self.stop_sent_at is None
        if not self.connected:
            return None
        if is_stop:
            frame = STOP_FRAME
        else:
            if self.pending is None:
                return None
            job, target = self.pending
            if not self._current(job, now):
                self.pending = None
                return None
            # Plan the next point while waiting for its send slot, instead of
            # waiting a whole period and only then starting IK/collision checks.
            if self.last_send is not None and now-self.last_send < self.PERIOD:
                return None
            dt = job.dt if self.last_send is None else min(job.dt, now-self.last_send)
            if dt <= 0:
                return None
            try:
                frame = self.frame(target, self.feedback.joints, job.previous, dt)
            except FollowMarginBlocked as exc:
                self.request_stop()
                self.motion_blocked = str(exc)+'；请摇杆回中后重试向内移动'
                return None
            except TrackingLeadLimited:
                self.pending = None
                self.defer_tracking(job, now)
                return None
            except ValueError as exc:
                self.fail(str(exc))
                return None
        try:
            written = send(frame)
            if type(written) is not int or written != len(frame):
                raise OSError("partial command write")
        except OSError:
            if observe_wire:
                emit("arm_wire", wire=frame, ok=False, generation=self.generation, revision=self.revision)
            # Even a failed write may have reached the controller. Do not infer rest.
            self.moving, self.need_stop, self.connected = True, True, False
            self.fail("机械臂命令发送失败，执行/停止结果未知")
            return None
        if observe_wire:
            emit("arm_wire", wire=frame, ok=True, generation=self.generation, revision=self.revision)
        if is_stop:
            self.stop_sent_at = now
            return "stop"
        self.previous = target
        self._clear_tracking()
        self.pending = None
        self.revision += 1
        self.last_send_interval = None if self.last_send is None else now-self.last_send
        self.last_send = self.last_plan_activity = now
        self.stop_ack_at = None
        self.moving = True
        self.command_count += 1
        return "motion"

    def receive_stop_reply(self, reply, now):
        if self.stop_sent_at is None or not finite(now) or not self.stop_sent_at <= now <= self.stop_sent_at+self.STOP_ACK_TIMEOUT:
            return False
        if not isinstance(reply, dict) or reply.get("command") != "set_arm_stop":
            return False
        if reply.get("arm_stop") is not True:
            self.fault = "机械臂停止请求未成功"
            return False
        self.stop_ack_at = now
        self.stop_sent_at = None
        self.need_stop = self.moving = False
        self.previous = None
        self.last_send = None
        self.revision += 1
        self._invalidate()
        return True

    def stop_complete(self, now):
        if self.need_stop or self.moving or self.stop_sent_at is not None or not self.connected:
            return False
        if self.feedback is None or self.feedback.blocker(now):
            return False
        return self.stop_ack_at is None or self.feedback.at >= self.stop_ack_at

    def acknowledge_fault(self, now):
        """Only for an explicit operator request after stop ACK/health; never poll()."""
        if not self.stop_complete(now) or not self.calibration_verified:
            return False
        self.fault = None
        self.motion_blocked = None
        self._invalidate()
        return True
