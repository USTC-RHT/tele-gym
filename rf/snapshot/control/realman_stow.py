"""Explicit, leased joint stow operation. No sockets, threads or robot I/O.

The backend owns this state under its command lock. Geometry calculations run
outside that lock and their result is accepted only for the same request.
A lost lease requests STOP; a broken command connection cannot guarantee that
the controller stops a previously accepted native MOVEJ immediately.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import time
from realman_joint_limits import feedback_inside

PRODUCT = 'RML63III-6FB'
SPEED_PERCENT = 80
# Existing verified RML63III-6FB velocity references; this does not rewrite
# the controller's own limits or global speed setting.
JOINT_MAX_DEG_S = (180., 180., 225., 225., 225., 225.)
MIN_MOTION_TIMEOUT = 8.
MAX_MOTION_TIMEOUT = 60.
SAMPLE_MDEG = 250
REACHED = math.radians(.04)
START_DRIFT = math.radians(.1)
LIMIT_TOLERANCE = math.radians(.01)
BOX_TOLERANCE = math.radians(.2)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def valid_device_speed(speed):
    return (isinstance(speed, (tuple, list)) and len(speed) == 6 and
            all(finite(v) for v in speed))


def valid_lease(until, now):
    return finite(now) and finite(until) and 0 < until-now <= .151


def motion_timeout(start, goal):
    """Bound time for one native MOVEJ, allowing acceleration and settling.

    Three times nominal travel plus five seconds, capped at one minute. This
    is a local cancellation deadline, not a controller-side disconnect stop.
    """
    if (len(start) != 6 or len(goal) != 6 or
            any(not finite(v) for v in tuple(start)+tuple(goal))):
        raise ValueError('收纳超时计算需要六个有效起终点角度')
    nominal = max(abs(math.degrees(b-a))/(speed*SPEED_PERCENT/100.)
                  for a, b, speed in zip(start, goal, JOINT_MAX_DEG_S))
    return min(MAX_MOTION_TIMEOUT, max(MIN_MOTION_TIMEOUT, nominal*3.+5.))


class StowConfig:
    def __init__(self, data, planner, identity):
        profile = getattr(planner, 'model_profile', None)
        if profile is None or profile.data.get('product') != PRODUCT:
            raise ValueError('收纳仅支持已核对的 RML63III-6FB 模型')
        if (not isinstance(data, dict) or data.get('schema') != 1 or
                data.get('product') != PRODUCT or
                data.get('source') not in ('user_adjusted_current_pose', 'limit_margin_adjusted_saved_pose') or
                not isinstance(data.get('captured_at'), str) or not data['captured_at'] or
                type(data.get('command_speed_percent')) is not int or
                data.get('command_speed_percent') != SPEED_PERCENT):
            raise ValueError('收纳配置身份或速度不匹配')
        expected_model = data.get('model_manifest_sha256')
        actual_model = hashlib.sha256((profile.root/'manifest.json').read_bytes()).hexdigest()
        if not isinstance(expected_model, str) or expected_model != actual_model:
            raise ValueError('收纳姿态与当前机械臂模型身份不匹配')
        target = data.get('joint_mdeg')
        if (not isinstance(target, list) or len(target) != 6 or
                any(type(v) is not int or abs(v) > 360000 for v in target)):
            raise ValueError('收纳配置必须包含六个有效毫度关节角')
        limits = profile.data['controller_joint_limits_mdeg']
        low, high = limits['lower'], limits['upper']
        if (len(low) != 6 or len(high) != 6 or
                any(type(a) is not int or type(b) is not int or a >= b for a, b in zip(low, high))):
            raise ValueError('当前机械臂限位身份无效')
        self.lower = tuple(math.radians(v/1000.) for v in low)
        self.upper = tuple(math.radians(v/1000.) for v in high)
        self.target_mdeg = tuple(target)
        self.target = tuple(math.radians(v/1000.) for v in target)
        self.identity = str(identity)
        self.source = data['source']
        self.scope = 'arm_only'
        self.near_limit = min(min(v-a, b-v) for a, v, b in zip(low, target, high))/1000.
        self.warning = ('目标距关节限位仅 %.3f°，保留原始角度；路径不通过将拒绝执行' % self.near_limit
                        if self.near_limit < 1. else '按保存的关节角执行一次原厂轨迹')
        self.check_bounds(self.target)
        self.check_model_bounds(planner, self.target)
        if self.source == 'limit_margin_adjusted_saved_pose':
            self._check_margin_adjustment(data, planner)
        if not callable(getattr(planner, 'collision_check', None)):
            raise ValueError('收纳碰撞检查不可用')

    def _check_margin_adjustment(self, data, planner):
        """Validate an explicit edit of one saved joint, not a new measurement."""
        parent_hash, parent = data.get('parent_pose_sha256'), data.get('parent_joint_mdeg')
        index, adjusted_at = data.get('adjusted_joint'), data.get('adjusted_at')
        degrees = data.get('joint_deg')
        if (not isinstance(parent_hash, str) or len(parent_hash) != 64 or
                any(c not in '0123456789abcdefABCDEF' for c in parent_hash) or
                not isinstance(parent, list) or len(parent) != 6 or
                any(type(v) is not int or abs(v) > 360000 for v in parent) or
                type(index) is not int or not 0 <= index < 6 or
                not isinstance(adjusted_at, str) or not adjusted_at.strip()):
            raise ValueError('收纳限位余量调整缺少有效的原姿态来源记录')
        if (not isinstance(degrees, list) or len(degrees) != 6 or
                any(not finite(v) or abs(v-m/1000.) > 1e-9 for v,m in zip(degrees,self.target_mdeg))):
            raise ValueError('调整后收纳角度与毫度目标不一致')
        changed = [j for j,(old,new) in enumerate(zip(parent,self.target_mdeg)) if old != new]
        if changed != [index] or abs(self.target_mdeg[index]-parent[index]) > 2000:
            raise ValueError('收纳限位调整仅允许指定一个关节变化且不超过2度')
        low, high = float(planner.ik.lower[index]), float(planner.ik.upper[index])
        previous = math.radians(parent[index]/1000.)
        margin = min(self.target[index]-low, high-self.target[index])
        old_margin = min(previous-low, high-previous)
        if margin < math.radians(1.)-1e-12 or margin <= old_margin+1e-12:
            raise ValueError('调整后的收纳关节必须保留至少1度模型余量并严格改善')
        # The parent hash identifies the archived source file. The source label
        # deliberately distinguishes this target edit from captured feedback.
        self.parent_pose_sha256 = parent_hash
        self.parent_joint_mdeg = tuple(parent)
        self.adjusted_joint, self.adjusted_at = index, adjusted_at

    @classmethod
    def from_environment(cls, planner):
        name = os.environ.get('M20_ARM_STOW_CONFIG')
        if not name:
            return None, '尚未配置收纳姿态'
        try:
            data = Path(name).expanduser().resolve().read_bytes()
            if len(data) > 65536:
                raise ValueError('收纳配置过大')
            return cls(json.loads(data), planner, hashlib.sha256(data).hexdigest()), None
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return None, '收纳配置不可用：'+str(exc)[:160]

    def check_bounds(self, joints, tolerance=0.):
        if (len(joints) != 6 or any(not finite(v) for v in joints) or
                any(v < a-tolerance-1e-12 or v > b+tolerance+1e-12
                    for a, v, b in zip(self.lower, joints, self.upper))):
            raise ValueError('收纳关节角超出当前控制器限位')

    @staticmethod
    def check_model_bounds(planner, joints):
        low, high = planner.ik.lower, planner.ik.upper
        if (len(low) != 6 or len(high) != 6 or
                any(not math.isfinite(float(a)) or not math.isfinite(float(b)) or
                    not float(a)-1e-12 <= v <= float(b)+1e-12
                    for a, v, b in zip(low, joints, high))):
            raise ValueError('收纳目标或路径超出当前规划模型限位')

    @staticmethod
    def check_feedback_model_bounds(planner, joints):
        """Account for feedback resolution, never for a saved command target."""
        low, high = planner.ik.lower, planner.ik.upper
        if (len(joints) != 6 or len(low) != 6 or len(high) != 6 or
                any(not feedback_inside(v, float(a), float(b))
                    for a, v, b in zip(low, joints, high))):
            raise ValueError('收纳反馈或起点路径超出当前规划模型限位')


def plan_stow(planner, config, job, clock=time.monotonic):
    """Check the full joint path before authorizing one native MOVEJ target.

    This checks the loaded geometry only. It does not invent dog/tool/cable
    geometry, change a planning scene, or claim continuous collision proof.
    """
    start, end = tuple(job['measured']), config.target
    # Validate the exact command before considering feedback uncertainty. The
    # entire raw measured-to-target path still reaches the collision checker.
    config.check_bounds(end)
    config.check_model_bounds(planner, end)
    config.check_bounds(start)
    config.check_feedback_model_bounds(planner, start)
    offsets = tuple(float(v) for v in planner.ik.offsets)
    if len(offsets) != 6 or any(not finite(v) for v in offsets):
        raise ValueError('收纳模型零位参数无效')
    span = max(abs(math.degrees(b-a)*1000.) for a, b in zip(start, end))
    samples = max(1, math.ceil(span/SAMPLE_MDEG))
    for i in range(samples+1):
        if clock() >= job['deadline']:
            raise TimeoutError('收纳路径检查超时')
        q = tuple(a+(b-a)*i/samples for a, b in zip(start, end))
        config.check_bounds(q)
        config.check_feedback_model_bounds(planner, q)
        for check in (q, tuple(a+b for a, b in zip(q, offsets))):
            if planner.collision_check(check) is not True:
                raise ValueError('收纳路径碰撞或模型检查未通过（%d/%d）' % (i, samples))
            if clock() >= job['deadline']:
                raise TimeoutError('收纳路径检查超时')
    # The exact saved millidegrees are already the sampled endpoint. Do not
    # synthesize intermediate MOVEJ goals: the controller owns interpolation.
    config.check_bounds(end)
    config.check_model_bounds(planner, end)
    return dict(points=(config.target_mdeg,), samples=samples+1, measured=start,
                motion_timeout_s=motion_timeout(start, end),
                serial=job['serial'], config_id=config.identity, scope=config.scope)


class StowControl:
    ACK_TIMEOUT = .5
    TOTAL_TIMEOUT = 180.
    PLAN_TIMEOUT = 10.

    def __init__(self, config, unavailable=None):
        self.config = config
        self.unavailable = unavailable or '收纳配置不可用'
        self.phase = 'IDLE'
        self.reason = config.warning if config else self.unavailable
        self.serial = 0
        self.until = -1.
        self.started = None
        self.last_tick = None
        self.job_taken = False
        self.plan = None
        self.index = 0
        self.sent_at = None
        self.accepted = self.arrived = False
        self.query_at = None
        self.trajectory_none = False
        self.stop_required = False
        self.last_feedback = None
        self.near_samples = 0
        self.motion_start = None
        self.motion_timeout_s = MIN_MOTION_TIMEOUT
        self.sent_point = None
        self.command_count = 0
        self.failure_code = None
        self.retryable = False

    @property
    def active(self):
        return self.phase in ('PLANNING', 'MOVING') or self.stop_required

    def request(self, until, now, feedback):
        if self.config is None:
            return False, self.unavailable
        if self.active:
            return False, '正在收纳或等待停止反馈'
        if not valid_lease(until, now):
            return False, '收纳请求已过期'
        if not valid_device_speed(getattr(feedback, 'joint_speed_deg_s', None)):
            return False, '收纳需要控制器原生关节速度反馈'
        self.config.check_bounds(feedback.joints, LIMIT_TOLERANCE)
        self.serial += 1
        self.phase, self.reason = 'PLANNING', '正在检查收纳路径；'+self.config.warning
        self.until, self.started, self.last_tick = until, now, now
        self.job_taken = False
        self.plan = None
        self.index = 0
        self.sent_at = self.query_at = None
        self.accepted = self.arrived = self.trajectory_none = False
        self.stop_required = False
        self.last_feedback = feedback
        self.near_samples = 0
        self.command_count = 0
        self.failure_code = None
        self.retryable = False
        self.motion_start = None
        self.motion_timeout_s = MIN_MOTION_TIMEOUT
        self.sent_point = None
        return True, '已受理收纳，等待路径检查'

    def renew(self, until, now):
        if not self.active:
            return False
        if not valid_lease(until, now) or now >= self.until:
            self.cancel('收纳控制输入过期')
            return False
        self.until = until
        return True

    def cancel(self, reason, failed=False, code=None, retryable=False):
        if not self.active or self.phase == 'FAILED':
            # STOP cleanup may call cancel repeatedly after a failure. Keep
            # the first failure visible until an explicit new request; cleanup
            # must neither disguise it as user cancellation nor replace why.
            return False
        self.stop_required = self.stop_required or self.command_count > 0
        self.phase = 'FAILED' if failed else 'CANCELLED'
        self.reason = str(reason)
        self.failure_code = code
        self.retryable = bool(failed and retryable)
        self.plan = None
        self.job_taken = True
        return True

    def stopped(self):
        self.stop_required = False

    def plan_job(self, feedback, now):
        if self.phase != 'PLANNING' or self.job_taken:
            return None
        self.job_taken = True
        return dict(serial=self.serial, measured=tuple(feedback.joints),
                    deadline=self.started+self.PLAN_TIMEOUT)

    def accept_plan(self, job, plan, feedback, now):
        if self.phase != 'PLANNING' or job['serial'] != self.serial:
            return False
        if now >= self.until:
            self.cancel('收纳控制输入过期', code='LEASE_EXPIRED')
            return False
        if now >= job['deadline']:
            self.cancel('收纳路径检查超时', failed=True, code='PLAN_TIMEOUT')
            return False
        if max(abs(a-b) for a, b in zip(feedback.joints, job['measured'])) > START_DRIFT:
            self.cancel('收纳预检后起点发生变化', failed=True,
                        code='START_DRIFT', retryable=True)
            return False
        if plan['config_id'] != self.config.identity or plan['serial'] != self.serial:
            self.cancel('收纳规划身份不匹配', failed=True)
            return False
        if plan.get('points') != (self.config.target_mdeg,):
            self.cancel('收纳规划必须只包含原始保存目标', failed=True)
            return False
        self.plan = plan
        self.motion_start = tuple(feedback.joints)
        self.motion_timeout_s = motion_timeout(self.motion_start, self.config.target)
        if max(abs(a-b) for a, b in zip(feedback.joints, self.config.target)) <= REACHED:
            self.phase, self.reason = 'COMPLETED', '已在保存的收纳姿态，未发送运动指令'
            self.index = len(plan['points'])
            return True
        self.phase, self.reason = 'MOVING', ('原厂关节轨迹收纳中（%d%%）；拨动摇杆或点击停止将取消' % SPEED_PERCENT)
        self.last_feedback = feedback
        return True

    def receive(self, reply, now):
        if not isinstance(reply, dict) or self.phase != 'MOVING' or self.sent_at is None:
            return False
        if reply.get('command') == 'movej':
            # Manufacturer replies have no request IDs. An old success cannot
            # suppress a later rejection of the current move.
            if reply.get('receive_state') is not True:
                self.cancel('控制器拒绝收纳关节运动', failed=True)
            else:
                self.accepted = True
            return True
        if reply.get('state') == 'current_trajectory_state' and reply.get('device') == 0:
            if reply.get('trajectory_state') is not True:
                self.cancel('控制器报告收纳轨迹失败', failed=True)
            elif self.accepted:
                self.arrived = True
            return True
        if (reply.get('state') == 'arm_current_trajectory' or
                reply.get('command') == 'get_arm_current_trajectory'):
            if self.query_at is not None:
                self.trajectory_none = reply.get('type') == 'none'
                if not self.trajectory_none:
                    self.cancel('收纳到位后控制器仍在执行轨迹', failed=True)
            return True
        return False

    def poll(self, now, feedback, health):
        if not self.active:
            return
        if self.phase not in ('PLANNING', 'MOVING'):
            return
        if health:
            self.cancel(health, failed=True)
            return
        if self.phase == 'MOVING':
            try:
                self.config.check_bounds(feedback.joints, LIMIT_TOLERANCE)
            except ValueError as exc:
                self.cancel(str(exc), failed=True)
                return
            # UDP receive spacing is not the controller's sample interval. Bursts
            # must not turn a normal joint step into a false velocity violation.
            # Use the gen3 controller's native 0.01 deg/s measurement instead.
            speed = getattr(feedback, 'joint_speed_deg_s', None)
            if not valid_device_speed(speed):
                self.cancel('收纳缺少有效的控制器关节速度反馈', failed=True,
                            code='SPEED_UNAVAILABLE')
                return
            maximum = [v*SPEED_PERCENT/100.*1.5+1. for v in JOINT_MAX_DEG_S]
            if any(abs(v) > limit for v, limit in zip(speed, maximum)):
                self.cancel('收纳控制器关节速度异常', failed=True,
                            code='DEVICE_OVERSPEED')
                return
            if self.sent_at is not None:
                q, goal = feedback.joints, tuple(math.radians(v/1000.) for v in self.sent_point)
                near = max(abs(a-b) for a, b in zip(q, goal)) <= REACHED
                if any(not min(a, b)-BOX_TOLERANCE <= v <= max(a, b)+BOX_TOLERANCE
                       for a, v, b in zip(self.motion_start, q, goal)):
                    self.cancel('收纳运动偏离已检查的关节范围', failed=True)
                    return
        if self.last_tick is not None and not 0 <= now-self.last_tick <= .15:
            self.cancel('收纳发送监控超时', failed=True, code='IO_DELAY', retryable=True)
            return
        self.last_tick = now
        if now >= self.until:
            self.cancel('收纳控制输入过期')
            return
        if now-self.started > self.TOTAL_TIMEOUT:
            self.cancel('收纳总时长超时', failed=True, code='TASK_TIMEOUT')
            return
        if self.phase == 'PLANNING':
            if now-self.started >= self.PLAN_TIMEOUT:
                self.cancel('收纳路径检查超时', failed=True)
            return
        if self.sent_at is None:
            return
        if not self.accepted and now-self.sent_at > self.ACK_TIMEOUT:
            self.cancel('收纳指令应答超时，禁止重发', failed=True, code='ACK_UNKNOWN')
            return
        if now-self.sent_at > self.motion_timeout_s:
            self.cancel('收纳运动未在 %.1f 秒内到位' % self.motion_timeout_s, failed=True,
                        code='MOTION_TIMEOUT', retryable=True)
            return
        if self.query_at is not None and not self.trajectory_none and now-self.query_at > self.ACK_TIMEOUT:
            self.cancel('收纳结束状态查询超时', failed=True, code='IDLE_QUERY_TIMEOUT', retryable=True)
            return
        if self.last_feedback is None or feedback.at > self.last_feedback.at:
            self.last_feedback = feedback
            self.near_samples = self.near_samples+1 if near else 0
        if not near:
            # Even a reordered sample cannot borrow three previously near
            # samples to authorize completion.
            self.near_samples = 0
        if (self.accepted and self.arrived and self.near_samples >= 3 and near and
                self.last_feedback is not None and feedback.at >= self.last_feedback.at):
            if self.trajectory_none:
                self.phase, self.reason = 'COMPLETED', '已到达保存的收纳姿态'
                self.index = 1

    def next_frame(self):
        if self.phase != 'MOVING' or self.plan is None:
            return None
        if self.sent_at is None and self.command_count == 0:
            point = self.config.target_mdeg
            payload = dict(command='movej', joint=list(point), v=SPEED_PERCENT, r=0, trajectory_connect=0)
            return 'motion', (json.dumps(payload, separators=(',', ':'))+'\r\n').encode()
        if (self.sent_at is not None and self.accepted and self.arrived and
                self.near_samples >= 3 and self.query_at is None):
            return 'query', b'{"command":"get_arm_current_trajectory"}\r\n'
        return None

    def mark_attempt(self, kind, now):
        # Called BEFORE the only nonblocking write. Unknown writes are not replayed.
        if kind == 'motion':
            if self.command_count != 0 or self.sent_at is not None:
                raise RuntimeError('同一收纳请求禁止再次发送运动指令')
            self.sent_point = self.config.target_mdeg
            self.sent_at = now
            self.command_count += 1
        else:
            self.query_at = now

    def snapshot(self):
        progress = 0.
        if self.plan and self.motion_start is not None and self.last_feedback is not None:
            span = max(abs(a-b) for a, b in zip(self.motion_start, self.config.target))
            remaining = max(abs(a-b) for a, b in zip(self.last_feedback.joints, self.config.target))
            if span > REACHED:
                # Measured distance progress is not proof of final idle/arrival.
                progress = min(.99, max(0., 1.-remaining/span))
        if self.phase == 'COMPLETED':
            progress = 1.
        return dict(available=self.config is not None, active=self.active,
                    phase=self.phase, reason=self.reason, progress=progress,
                    failure_code=self.failure_code, retryable=self.retryable,
                    speed_feedback_source='controller_udp_gen3_0.01_deg_s',
                    command_speed_percent=SPEED_PERCENT, execution_mode='controller_movej',
                    target_deg=None if self.config is None else [v/1000. for v in self.config.target_mdeg],
                    can_start=False, request_id=self.serial,
                    config_id=None if self.config is None else self.config.identity,
                    collision_scope=None if self.config is None else self.config.scope)
