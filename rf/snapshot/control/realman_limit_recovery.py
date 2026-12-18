"""Explicit small joint-limit recovery; pure planning/state, no robot transport.

Only the existing owner may send frames and confirm STOP. Normal joint limits
are unchanged. A real out-of-bounds start is inspected, never clipped away.
"""
import hashlib
import json
import math
from pathlib import Path
from realman_joint_limits import RECOVERY_TRIGGER_MARGIN_RAD, feedback_inside, inward_mdeg

PRODUCT = 'RML63III-6FB'
SPEED_PERCENT = 3
MAX_EXCESS = math.radians(1.)
TARGET_MARGIN = math.radians(1.)
START_DRIFT = math.radians(.01)
REACHED = math.radians(.04)
SAMPLE_STEP = math.radians(.05)
MONOTONIC_TOLERANCE = math.radians(.01)  # Live feedback only, not planned path.
HOLD_TOLERANCE = math.radians(.02)
STOP_SPEED_DEG_S = .5
JOINT_MAX_DEG_S = (180., 180., 225., 225., 225., 225.)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def vector(value):
    if not isinstance(value, (tuple, list)) or len(value) != 6 or any(not finite(v) for v in value):
        raise ValueError('需要六个有效关节角')
    return tuple(value)


def valid_lease(until, now):
    return finite(until) and finite(now) and 0 < until-now <= .151


class RecoveryConfig:
    def __init__(self, lower, upper, controller_lower=None, controller_upper=None, identity=''):
        self.lower, self.upper = vector(tuple(lower)), vector(tuple(upper))
        self.controller_lower = vector(tuple(controller_lower if controller_lower is not None else lower))
        self.controller_upper = vector(tuple(controller_upper if controller_upper is not None else upper))
        if any(a >= b or b-a <= 2*TARGET_MARGIN or a < ca-1e-12 or b > cb+1e-12
               for a, b, ca, cb in zip(self.lower, self.upper, self.controller_lower, self.controller_upper)):
            raise ValueError('恢复模型限位必须位于已核实控制器限位内')
        self.identity = str(identity) or hashlib.sha256(json.dumps([self.lower, self.upper,
            self.controller_lower, self.controller_upper]).encode()).hexdigest()

    @classmethod
    def from_planner(cls, planner):
        profile = getattr(planner, 'model_profile', None)
        if profile is None or profile.data.get('product') != PRODUCT:
            raise ValueError('限位恢复仅支持已核实的 RML63III-6FB 模型')
        if list(planner.ik.offsets) != [0.]*6:
            raise ValueError('限位恢复需要已核实的零偏模型')
        limits = profile.data['controller_joint_limits_mdeg']
        lower, upper = limits['lower'], limits['upper']
        if len(lower) != 6 or len(upper) != 6 or any(type(v) is not int for v in lower+upper):
            raise ValueError('控制器限位身份无效')
        return cls(tuple(float(v) for v in planner.ik.lower), tuple(float(v) for v in planner.ik.upper),
            tuple(math.radians(v/1000.) for v in lower), tuple(math.radians(v/1000.) for v in upper),
            hashlib.sha256((Path(profile.root)/'manifest.json').read_bytes()).hexdigest())

    def in_bounds(self, q):
        return all(a-1e-12 <= v <= b+1e-12 for a, v, b in zip(self.lower, q, self.upper))

    def in_controller_bounds(self, q):
        return all(a-1e-12 <= v <= b+1e-12
                   for a, v, b in zip(self.controller_lower, q, self.controller_upper))


def diagnose_limits(joints, config):
    q = vector(joints)
    # Offer explicit low-speed recovery throughout its independently configured
    # boundary band. This is eligibility, not a motion request or an enlarged
    # feedback tolerance: a hand-held button must still authorize every task.
    # Keeping near-inside and slightly outside samples in the same candidate
    # set prevents millidegree jitter from making that button flicker/disable.
    outside = [i for i, (a, v, b) in enumerate(zip(config.lower, q, config.upper))
               if v <= a+RECOVERY_TRIGGER_MARGIN_RAD+1e-12 or
               v >= b-RECOVERY_TRIGGER_MARGIN_RAD-1e-12 or
               not config.controller_lower[i]-1e-12 <= v <= config.controller_upper[i]+1e-12]
    value = dict(eligible=False, joint_index=None, current_deg=[math.degrees(v) for v in q],
                 joint_indices=outside, directions=[], violations=[], recovery_order=[],
                 target_deg=None, target_mdeg=None, limit_deg=None, excess_deg=0., direction=0,
                 boundary_only=False)
    if not outside:
        return dict(value, reason='关节均在模型限位内，无需超限恢复')
    target = [int(round(math.degrees(v)*1000)) if i in outside else
              inward_mdeg(v, config.lower[i], config.upper[i]) for i, v in enumerate(q)]
    details = []
    over_range = []
    for i in outside:
        direction = 1 if q[i] <= config.lower[i]+RECOVERY_TRIGGER_MARGIN_RAD+1e-12 else -1
        limit = config.lower[i] if direction == 1 else config.upper[i]
        excess = max(0., direction*(limit-q[i]))
        boundary_only = (feedback_inside(q[i], config.lower[i], config.upper[i]) and
                         config.controller_lower[i]-1e-12 <= q[i] <= config.controller_upper[i]+1e-12)
        inner = math.degrees(limit+direction*TARGET_MARGIN)*1000
        target[i] = math.ceil(inner) if direction == 1 else math.floor(inner)
        item = dict(joint='J%d' % (i+1), index=i, current_deg=math.degrees(q[i]),
                    limit_deg=math.degrees(limit), excess_deg=math.degrees(excess),
                    direction=direction, target_deg=target[i]/1000., boundary_only=boundary_only)
        value['violations'].append(item)
        value['directions'].append(direction)
        if boundary_only:
            details.append('%s 当前 %.3f°，接近%s %.6f°，处于反馈波动边界区' %
                           (item['joint'], item['current_deg'], '下限' if direction == 1 else '上限',
                            item['limit_deg']))
        else:
            details.append('%s 当前 %.3f°，%s %.6f°，超出 %.6f°' %
                           (item['joint'], item['current_deg'], '下限' if direction == 1 else '上限',
                            item['limit_deg'], item['excess_deg']))
        if excess > MAX_EXCESS+1e-12:
            over_range.append(item['joint'])
    # Legacy scalar fields identify the first offender only. All decisions and
    # displays use the complete arrays, including when one joint is ineligible.
    first = value['violations'][0]
    value.update(joint_index=first['index'], limit_deg=first['limit_deg'],
                 excess_deg=first['excess_deg'], direction=first['direction'],
                 boundary_only=all(item['boundary_only'] for item in value['violations']))
    detail = '；'.join(details)
    if over_range:
        return dict(value, reason=detail+'；'+ '、'.join(over_range)+'超过1°恢复范围，请使用原厂控制检查')
    target_q = tuple(math.radians(v/1000.) for v in target)
    if (not config.in_bounds(target_q) or
        any(abs(a-b) > math.radians(.001)+1e-12 for j, (a, b) in enumerate(zip(q, target_q)) if j not in outside)):
        return dict(value, reason=detail+'；反馈量化或目标限位检查失败')
    hardware_outside = [i for i in outside if not config.controller_lower[i]-1e-12 <= q[i] <= config.controller_upper[i]+1e-12]
    # Native MOVEJ must receive a valid full six-joint target. If two axes are
    # outside controller bounds, moving only one leaves another illegal target.
    # Never replace this with an unchecked simultaneous multi-axis motion.
    if len(hardware_outside) > 1:
        return dict(value, reason=detail+'；'+ '、'.join('J%d' % (i+1) for i in hardware_outside)+
                    '同时超出控制器硬限，无法生成安全的逐关节恢复中间目标，请使用原厂控制检查')
    order = hardware_outside + [i for i in outside if i not in hardware_outside]
    intermediate = [int(round(math.degrees(v)*1000)) if i in outside else target[i]
                    for i, v in enumerate(q)]
    for index in order:
        intermediate[index] = target[index]
        if not config.in_controller_bounds(tuple(math.radians(v/1000.) for v in intermediate)):
            return dict(value, reason=detail+'；逐关节恢复中间目标超过控制器硬限，请使用原厂控制检查')
    return dict(value, eligible=True, target_mdeg=target,
                recovery_order=order, target_deg=[v/1000. for v in target],
                reason=detail+'；可显式申请，低速逐关节退回限位内1°')


def _axes(value):
    """Explicit ordered joint identities; do not silently use first-offender fields."""
    indices, directions = value.get('joint_indices'), value.get('directions')
    if (not isinstance(indices, (tuple, list)) or not isinstance(directions, (tuple, list)) or
        not 1 <= len(indices) <= 6 or len(indices) != len(directions) or
        any(type(i) is not int or not 0 <= i < 6 for i in indices) or
        list(indices) != sorted(set(indices)) or
        any(type(d) is not int or d not in (-1, 1) for d in directions)):
        raise ValueError('超限恢复关节集合或方向无效')
    return tuple(zip(indices, directions))


def _same_axes(a, b):
    try:
        return _axes(a) == _axes(b)
    except (TypeError, ValueError, AttributeError):
        return False


def _stage_identity(value):
    axes = _axes(value)
    order, stage = value.get('recovery_order'), value.get('stage_index')
    if (not isinstance(order, (tuple, list)) or any(type(i) is not int for i in order) or
        sorted(order) != [i for i, unused in axes] or
        type(stage) is not int or not 0 <= stage < len(order)):
        raise ValueError('超限恢复阶段身份无效')
    return tuple(order), stage, order[stage]


def _remaining_matches(diagnostic, value):
    try:
        order, stage, unused = _stage_identity(value)
        remaining = set(order[stage:])
        return diagnostic['eligible'] and _axes(diagnostic) == tuple(
            (i,d) for i,d in _axes(value) if i in remaining)
    except (TypeError, ValueError, KeyError, AttributeError):
        return False


def _path_bounds(config, start, target, point, index, direction):
    vector(tuple(point))
    if not min(start[index], target[index])-1e-12 <= point[index] <= max(start[index], target[index])+1e-12:
        raise ValueError('J%d 恢复路径越过已检查的回界区间' % (index+1))
    if direction*(point[index]-start[index]) < -1e-12:
        raise ValueError('J%d 恢复路径增加了越界程度' % (index+1))
    for j in range(6):
        if j != index and abs(point[j]-start[j]) > math.radians(.001)+1e-12:
            raise ValueError('逐关节恢复路径的 J%d 未保持原位' % (j+1))


def _sequence_targets(config, start, value):
    order, stage, unused = _stage_identity(value)
    final = value.get('final_target_mdeg')
    if (not isinstance(final, (tuple,list)) or len(final) != 6 or
            any(type(v) is not int for v in final)):
        raise ValueError('超限恢复最终目标身份无效')
    diagnostic = diagnose_limits(start, config)
    if not _remaining_matches(diagnostic,value):
        raise ValueError('恢复起点的剩余超限关节集合、方向或条件已改变')
    if any(final[i] != diagnostic['target_mdeg'][i] for i in order[stage:]):
        raise ValueError('超限恢复最终目标不再符合边界内裕量')
    q = tuple(start)
    steps = []
    for index in order[stage:]:
        # Pending real violations must retain their real positions until their
        # own stage. Other axes get a strictly representable hold target; only
        # feedback's half-LSB uncertainty can be rounded inward here.
        target = [inward_mdeg(v, config.lower[i], config.upper[i])
                  if feedback_inside(v, config.lower[i], config.upper[i]) else
                  int(round(math.degrees(v)*1000)) for i, v in enumerate(q)]
        target[index] = final[index]
        target_q = tuple(math.radians(v/1000.) for v in target)
        if not config.in_controller_bounds(target_q):
            raise ValueError('J%d 恢复阶段的中间目标超过控制器硬限' % (index+1))
        steps.append((index,q,tuple(target),target_q))
        q = target_q
    if not config.in_bounds(q):
        raise ValueError('超限恢复最终目标仍有模型越界')
    return steps


def plan_recovery(planner, config, job, clock=None):
    if clock is None:
        import time
        clock = time.monotonic
    start = vector(tuple(job['measured']))
    if job['config_id'] != config.identity:
        raise ValueError('恢复模型身份改变')
    if list(planner.ik.offsets) != [0.]*6 or not callable(getattr(planner, 'collision_check', None)):
        raise ValueError('恢复碰撞检查或零偏身份不可用')
    order, stage, active = _stage_identity(job)
    directions = dict(_axes(job))
    steps = _sequence_targets(config,start,job)
    if tuple(job['target_mdeg']) != steps[0][2]:
        raise ValueError('恢复阶段目标身份改变')
    outer = vector(tuple(job.get('checked_outer_start',start)))
    direction = directions[active]
    if (not _remaining_matches(diagnose_limits(outer,config),job) or
        any(outer[j] != start[j] for j in range(6) if j != active) or
        not -START_DRIFT-1e-12 <= direction*(outer[active]-start[active]) <= 1e-12):
        raise ValueError('恢复起点验证裕量超过本阶段单关节1°范围或方向错误')
    # All remaining single-axis stages are preflighted before this stage sends.
    # Each future stage is independently replanned from its real stopped pose.
    # No simultaneous multi-axis interpolation or speed synchronization assumed.
    samples = paths = 0
    for offset, (index,stage_start,unused,stage_target) in enumerate(steps):
        path_starts = (stage_start,)
        if offset == 0 and outer != stage_start:
            path_starts += (outer,)
        for path_start in path_starts:
            paths += 1
            count = max(1,math.ceil(max(abs(a-b) for a,b in zip(path_start,stage_target))/SAMPLE_STEP))
            previous = path_start
            for n in range(count+1):
                if clock() >= job['deadline']:
                    raise TimeoutError('恢复路径检查超时')
                q = tuple(a+(b-a)*n/count for a,b in zip(path_start,stage_target))
                _path_bounds(config,path_start,stage_target,q,index,directions[index])
                if directions[index]*(q[index]-previous[index]) < -1e-12:
                    raise ValueError('恢复路径未单调回界')
                if planner.collision_check(q) is not True:
                    raise ValueError('恢复路径碰撞检查拒绝；不能将invalid当作单纯越界忽略')
                if clock() >= job['deadline']:
                    raise TimeoutError('恢复路径检查超时')
                previous = q
                samples += 1
    return dict(serial=job['serial'], config_id=config.identity, measured=start,
                checked_outer_start=outer, target_mdeg=tuple(job['target_mdeg']),
                final_target_mdeg=tuple(job['final_target_mdeg']),
                joint_indices=tuple(job['joint_indices']), directions=tuple(job['directions']),
                recovery_order=order, stage_index=stage, active_joint_index=active,
                samples=samples, checked_paths=paths, collision_scope='arm_only',
                geometry_check='sampled_sequential_single_joint_paths')


class RecoveryControl:
    ACK_TIMEOUT = .5
    TOTAL_TIMEOUT = 30.
    PLAN_TIMEOUT = 5.
    MOTION_TIMEOUT = 12.
    STOP_STABILITY_TIMEOUT = 3.
    FEEDBACK_AGE = .15

    def __init__(self, config, unavailable=None):
        self.config, self.unavailable = config, unavailable or '限位恢复未配置'
        self.phase, self.reason = 'IDLE', self.unavailable if config is None else '等待明确的限位恢复请求'
        self.serial = 0
        self.until = -1.
        self.started = self.last_tick = None
        self.diagnostic = None
        self.stop_required = False
        self.command_count = 0
        self.stage_command_attempts = 0
        self.stage_index = 0
        self.stage_count = 0
        self.recovery_order = []
        self.stage_pending = False
        self.wait_started = None
        self.stage_target_mdeg = None
        self.plan = None
        self.job_taken = False
        self.plan_started = None
        self.sent_at = self.query_at = None
        self.accepted = self.arrived = self.trajectory_none = False
        self.last_feedback = None
        self.stable = []
        self.near_samples = 0
        self.motion_start = self.target = None
        self.best_joint = None
        self.best_joints = None

    @property
    def active(self):
        return self.phase in ('WAITING_STOP', 'PLANNING', 'MOVING') or self.stop_required

    def _feedback_problem(self, feedback, now):
        if feedback is None or not finite(getattr(feedback, 'at', None)) or not 0 <= now-feedback.at <= self.FEEDBACK_AGE:
            return '恢复关节反馈缺失或过期'
        try:
            vector(tuple(feedback.joints))
            vector(getattr(feedback, 'joint_speed_deg_s', None))
        except (TypeError, ValueError, AttributeError):
            return '恢复需要有效关节位置和控制器原生速度反馈'
        blocker = getattr(feedback, 'blocker', None)
        if not callable(blocker):
            return '恢复反馈健康检查不可用'
        return blocker(now)

    def request(self, until, now, feedback, stop_complete=False):
        if self.config is None:
            return False, self.unavailable
        if self.active:
            return False, '恢复正在执行或等待停止确认'
        if not valid_lease(until, now):
            return False, '恢复控制授权过期'
        problem = self._feedback_problem(feedback, now)
        if problem:
            return False, problem
        diagnostic = diagnose_limits(tuple(feedback.joints), self.config)
        if not diagnostic['eligible']:
            return False, diagnostic['reason']
        if stop_complete is not True or any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
            return False, '请先确认机械臂停止并保持摇杆回中'
        old_serial = self.serial
        self.__init__(self.config, self.unavailable)
        self.serial = old_serial+1
        self.diagnostic = diagnostic
        self.recovery_order = list(diagnostic['recovery_order'])
        self.stage_count = len(self.recovery_order)
        self.phase, self.reason = 'WAITING_STOP', '正在确认新鲜稳定的停止反馈'
        self.until, self.started, self.last_tick = until, now, now
        self.wait_started = now
        return True, self.reason

    def _stage_identity(self):
        return dict(joint_indices=self.diagnostic['joint_indices'],
                    directions=self.diagnostic['directions'],
                    recovery_order=self.recovery_order, stage_index=self.stage_index,
                    final_target_mdeg=self.diagnostic['target_mdeg'])

    def renew(self, until, now):
        if self.phase not in ('WAITING_STOP', 'PLANNING', 'MOVING'):
            return False
        if not valid_lease(until, now) or now >= self.until:
            self.cancel('恢复输入授权失效')
            return False
        self.until = until
        return True

    def cancel(self, reason, failed=False):
        if self.phase not in ('WAITING_STOP', 'PLANNING', 'MOVING'):
            return False
        self.phase = 'FAILED' if failed else 'CANCELLED'
        self.reason = str(reason)
        self.stop_required = True
        self.stage_pending = False
        self.plan = None
        return True

    def stopped(self):
        self.stop_required = False
        self.stage_pending = False

    def plan_job(self, feedback, now):
        if self.phase != 'PLANNING' or self.job_taken:
            return None
        problem = self._feedback_problem(feedback, now)
        if problem:
            self.cancel(problem, failed=True)
            return None
        diagnostic = diagnose_limits(tuple(feedback.joints), self.config)
        if not _remaining_matches(diagnostic, self._stage_identity()):
            self.cancel('恢复规划起点的超限关节集合、方向或轻微越界条件已改变', failed=True)
            return None
        self.job_taken = True
        if self.stage_index == 0:
            self.diagnostic = diagnostic
        identity = self._stage_identity()
        try:
            steps = _sequence_targets(self.config, tuple(feedback.joints), identity)
        except ValueError as exc:
            self.cancel(str(exc), failed=True)
            return None
        index, unused, self.stage_target_mdeg, self.target = steps[0]
        direction = dict(_axes(self.diagnostic))[index]
        outer = list(feedback.joints)
        outer[index] = (max(outer[index]-START_DRIFT, self.config.lower[index]-MAX_EXCESS) if direction == 1
                        else min(outer[index]+START_DRIFT, self.config.upper[index]+MAX_EXCESS))
        return dict(serial=self.serial, measured=tuple(feedback.joints), config_id=self.config.identity,
                    joint_index=self.diagnostic['joint_index'], direction=self.diagnostic['direction'],
                    **identity,
                    checked_outer_start=tuple(outer),
                    target_mdeg=tuple(self.stage_target_mdeg),
                    deadline=min(self.started+self.TOTAL_TIMEOUT, self.plan_started+self.PLAN_TIMEOUT))

    def accept_plan(self, job, plan, feedback, now):
        if (self.phase != 'PLANNING' or job['serial'] != self.serial or
                job.get('stage_index') != self.stage_index):
            return False
        problem = self._feedback_problem(feedback, now)
        if problem or now >= self.until or now >= job['deadline']:
            self.cancel(problem or '恢复路径检查或授权已过期', failed=True)
            return False
        if any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
            self.cancel('恢复预检后机械臂不再静止', failed=True)
            return False
        index = self.recovery_order[self.stage_index]
        direction = dict(_axes(self.diagnostic))[index]
        outer = tuple(job.get('checked_outer_start', job['measured']))
        if (max(abs(a-b) for a, b in zip(feedback.joints, job['measured'])) > START_DRIFT or
            direction*(feedback.joints[index]-outer[index]) < -1e-12):
            self.cancel('恢复预检后起点漂移或越界程度增加', failed=True)
            return False
        try:
            latest = diagnose_limits(tuple(feedback.joints), self.config)
            if not _remaining_matches(latest,self._stage_identity()):
                raise ValueError('恢复预检后超限关节集合或方向已改变')
            # Passive feedback jitter is limited here; sampled planning points
            # retain those axes apart from unavoidable millidegree quantization.
            if not min(outer[index],self.target[index])-1e-12 <= feedback.joints[index] <= max(outer[index],self.target[index])+1e-12:
                raise ValueError('恢复预检后本阶段关节越过已检查区间')
        except ValueError as error:
            self.cancel(str(error), failed=True)
            return False
        if (plan.get('serial') != self.serial or plan.get('config_id') != self.config.identity or
            not _same_axes(plan, self.diagnostic) or not _same_axes(job, self.diagnostic) or
            plan.get('stage_index') != self.stage_index or
            tuple(plan.get('recovery_order',())) != tuple(self.recovery_order) or
            plan.get('active_joint_index') != index or
            tuple(plan.get('final_target_mdeg',())) != tuple(self.diagnostic['target_mdeg']) or
            tuple(plan.get('target_mdeg', ())) != tuple(self.stage_target_mdeg) or
            tuple(plan.get('measured', ())) != tuple(job['measured']) or
            tuple(plan.get('checked_outer_start', ())) != outer):
            self.cancel('恢复规划身份或目标不匹配', failed=True)
            return False
        self.plan, self.motion_start = plan, tuple(feedback.joints)
        self.best_joints = list(self.motion_start)
        self.best_joint = self.motion_start[index]
        self.last_feedback = feedback
        self.phase, self.reason = 'MOVING', '正在以3%%原厂速度恢复 J%d（%d/%d）；停止或输入失效将取消' % (index+1,self.stage_index+1,self.stage_count)
        return True

    def poll(self, now, feedback, health=None, stop_complete=False):
        if self.phase not in ('WAITING_STOP', 'PLANNING', 'MOVING'):
            return
        problem = health or self._feedback_problem(feedback, now)
        if problem:
            self.cancel(problem, failed=True)
            return
        if not finite(now) or self.last_tick is not None and not 0 <= now-self.last_tick <= .15:
            self.cancel('恢复发送监控超时', failed=True)
            return
        self.last_tick = now
        if now >= self.until:
            self.cancel('恢复输入授权过期')
            return
        if now-self.started >= self.TOTAL_TIMEOUT:
            self.cancel('恢复任务超时', failed=True)
            return
        if self.phase == 'WAITING_STOP':
            if now-self.wait_started >= self.STOP_STABILITY_TIMEOUT:
                self.cancel('恢复停止反馈未稳定', failed=True)
                return
            if self.stop_required:
                return
            if stop_complete is not True or any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
                self.stable = []
                return
            if self.stable and max(abs(a-b) for a, b in zip(feedback.joints, self.stable[0][1])) > START_DRIFT:
                self.stable = []
            if feedback.at > self.wait_started and (not self.stable or feedback.at > self.stable[-1][0]):
                self.stable.append((feedback.at, tuple(feedback.joints)))
            if len(self.stable) >= 3 and self.stable[-1][0]-self.stable[0][0] >= .15:
                diagnostic = diagnose_limits(tuple(feedback.joints), self.config)
                if not _remaining_matches(diagnostic,self._stage_identity()):
                    self.cancel('恢复起点的超限关节集合、方向或轻微越界条件已改变', failed=True)
                    return
                if self.stage_index == 0:
                    self.diagnostic = diagnostic
                self.phase, self.reason = 'PLANNING', '正在检查原始起点到界内目标的路径'
                self.plan_started = now
            return
        if self.phase == 'PLANNING':
            if stop_complete is not True or any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
                self.cancel('恢复规划期间机械臂不再确认静止', failed=True)
            elif now-self.plan_started >= self.PLAN_TIMEOUT:
                self.cancel('恢复路径检查超时', failed=True)
            return
        index = self.recovery_order[self.stage_index]
        direction = dict(_axes(self.diagnostic))[index]
        pending_indices = set(self.recovery_order[self.stage_index+1:])
        q = tuple(feedback.joints)
        for j, v in enumerate(q):
            if j != index and (abs(v-self.motion_start[j]) > HOLD_TOLERANCE or
                               j not in pending_indices and
                               (not feedback_inside(v, self.config.lower[j], self.config.upper[j]) or
                                not self.config.controller_lower[j]-1e-12 <= v <= self.config.controller_upper[j]+1e-12)):
                self.cancel('恢复期间 J%d 移动或出现新的越界' % (j+1), failed=True)
                return
        if (direction*(q[index]-self.best_joint) < -MONOTONIC_TOLERANCE-1e-12 or
            not min(self.motion_start[index], self.target[index])-REACHED <= q[index] <= max(self.motion_start[index], self.target[index])+REACHED):
            self.cancel('J%d 恢复关节偏离已检查路径或再次向界外移动' % (index+1), failed=True)
            return
        self.best_joint = max(self.best_joint,q[index]) if direction == 1 else min(self.best_joint,q[index])
        self.best_joints[index] = self.best_joint
        if any(abs(v) > cap*SPEED_PERCENT/100.*1.5+1. for v, cap in zip(feedback.joint_speed_deg_s, JOINT_MAX_DEG_S)):
            self.cancel('恢复控制器原生关节速度异常', failed=True)
            return
        if self.sent_at is None:
            if any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
                self.cancel('恢复发送前机械臂不再静止', failed=True)
            return
        if not self.accepted and now-self.sent_at > self.ACK_TIMEOUT:
            self.cancel('恢复指令应答未知，禁止重发', failed=True)
            return
        if now-self.sent_at > self.MOTION_TIMEOUT:
            self.cancel('恢复运动到位超时', failed=True)
            return
        if self.query_at is not None and not self.trajectory_none and now-self.query_at > self.ACK_TIMEOUT:
            self.cancel('恢复结束状态查询超时', failed=True)
            return
        near = (max(abs(a-b) for a, b in zip(q, self.target)) <= REACHED and
                all(feedback_inside(v, self.config.lower[j], self.config.upper[j]) and
                    self.config.controller_lower[j]-1e-12 <= v <= self.config.controller_upper[j]+1e-12
                    for j,v in enumerate(q) if j not in pending_indices) and
                all(abs(v) <= STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s))
        newer = self.last_feedback is None or feedback.at > self.last_feedback.at
        if newer:
            self.last_feedback = feedback
            self.near_samples = self.near_samples+1 if near else 0
        elif not near or self.last_feedback is not None and feedback.at < self.last_feedback.at:
            self.near_samples = 0
        if self.accepted and self.arrived and self.trajectory_none and near and newer and self.near_samples >= 3:
            if self.stage_index+1 == self.stage_count:
                self.phase, self.reason = 'COMPLETED', '全部待恢复关节已回到限位内；请摇杆回中后继续控制'
            else:
                self.stage_index += 1
                self.phase, self.reason = 'WAITING_STOP', '本关节已恢复，正在停止确认后继续下一超限关节'
                self.stop_required = self.stage_pending = True
                self.wait_started = now
                self.stable = []
                self.plan = None
                self.job_taken = False
                self.plan_started = None
                self.sent_at = self.query_at = None
                self.accepted = self.arrived = self.trajectory_none = False
                self.near_samples = self.stage_command_attempts = 0
                self.motion_start = self.target = self.stage_target_mdeg = None
                self.best_joint = self.best_joints = None

    def prepare_dispatch(self, feedback, now, stop_complete=False):
        """Recheck the checked start envelope immediately before the first wire.

        The planning thread may accept a result before the I/O thread gets its
        next turn. Live movement tolerances must not enlarge that checked start
        envelope. This check sends nothing and never grants a second attempt.
        """
        if self.phase != 'MOVING' or self.plan is None or self.sent_at is not None or self.stage_command_attempts:
            return False
        problem = self._feedback_problem(feedback, now)
        if (problem or now >= self.until or now-self.started >= self.TOTAL_TIMEOUT or
                now-self.plan_started >= self.PLAN_TIMEOUT):
            self.cancel(problem or '恢复发送前授权或路径检查已过期', failed=True)
            return False
        if stop_complete is not True or any(abs(v) > STOP_SPEED_DEG_S for v in feedback.joint_speed_deg_s):
            self.cancel('恢复发送前未确认机械臂静止', failed=True)
            return False
        try:
            measured = vector(self.plan.get('measured'))
            outer = vector(self.plan.get('checked_outer_start'))
            q = vector(tuple(feedback.joints))
            index = self.recovery_order[self.stage_index]
            direction = dict(_axes(self.diagnostic))[index]
            if (self.plan.get('serial') != self.serial or self.plan.get('config_id') != self.config.identity or
                    not _same_axes(self.plan, self.diagnostic) or
                    self.plan.get('stage_index') != self.stage_index or
                    self.plan.get('active_joint_index') != index or
                    tuple(self.plan.get('recovery_order',())) != tuple(self.recovery_order) or
                    tuple(self.plan.get('final_target_mdeg',())) != tuple(self.diagnostic['target_mdeg']) or
                    tuple(self.plan.get('target_mdeg', ())) != tuple(self.stage_target_mdeg)):
                raise ValueError('恢复发送前规划身份或目标不匹配')
            if (max(abs(a-b) for a, b in zip(q, measured)) > START_DRIFT+1e-12 or
                    direction*(q[index]-outer[index]) < -1e-12):
                raise ValueError('恢复发送前起点超出已检查的漂移范围')
            latest = diagnose_limits(q, self.config)
            if not _remaining_matches(latest,self._stage_identity()):
                raise ValueError('恢复发送前超限关节集合或方向已改变')
            if not min(outer[index],self.target[index])-1e-12 <= q[index] <= max(outer[index],self.target[index])+1e-12:
                raise ValueError('恢复发送前本阶段关节越过已检查区间')
            if not self.config.in_controller_bounds(self.target):
                raise ValueError('恢复发送前本阶段目标超过控制器硬限')
        except (TypeError, ValueError, KeyError) as exc:
            self.cancel(str(exc), failed=True)
            return False
        self.motion_start, self.best_joints = q, list(q)
        self.best_joint = q[index]
        self.last_feedback = feedback
        return True

    def next_frame(self):
        if self.phase != 'MOVING' or self.plan is None:
            return None
        if self.sent_at is None and self.stage_command_attempts == 0:
            payload = dict(command='movej', joint=self.stage_target_mdeg, v=SPEED_PERCENT, r=0, trajectory_connect=0)
            return 'motion', (json.dumps(payload, separators=(',', ':'))+'\r\n').encode()
        if self.accepted and self.arrived and self.near_samples >= 3 and self.query_at is None:
            return 'query', b'{"command":"get_arm_current_trajectory"}\r\n'
        return None

    def mark_attempt(self, kind, now):
        if self.phase != 'MOVING':
            raise RuntimeError('恢复当前不允许发送')
        if kind == 'motion':
            if self.stage_command_attempts or self.sent_at is not None:
                raise RuntimeError('恢复运动禁止重发')
            self.command_count += 1
            self.stage_command_attempts = 1
            self.sent_at = now
        elif kind == 'query' and self.query_at is None:
            self.query_at = now
        else:
            raise RuntimeError('恢复状态查询禁止重叠或重发')

    def receive(self, reply, now):
        if self.phase != 'MOVING' or self.sent_at is None or not isinstance(reply, dict):
            return False
        if not finite(now):
            self.cancel('恢复应答时钟无效', failed=True)
            return True
        if reply.get('command') == 'movej':
            if reply.get('receive_state') is not True:
                self.cancel('控制器拒绝限位恢复；禁止改限位或自动重发', failed=True)
            elif not self.accepted and not 0 <= now-self.sent_at <= self.ACK_TIMEOUT:
                self.cancel('恢复指令应答过期，结果未知', failed=True)
            else:
                self.accepted = True
            return True
        if reply.get('state') == 'current_trajectory_state' and reply.get('device') == 0:
            if reply.get('trajectory_state') is not True:
                self.cancel('控制器报告恢复轨迹失败', failed=True)
            elif self.accepted:
                self.arrived = True
            return True
        if reply.get('state') == 'arm_current_trajectory' or reply.get('command') == 'get_arm_current_trajectory':
            if self.query_at is not None:
                if not 0 <= now-self.query_at <= self.ACK_TIMEOUT or reply.get('type') != 'none':
                    self.cancel('恢复空闲轨迹回复过期或控制器仍在运动', failed=True)
                else:
                    self.trajectory_none = True
            return True
        return False

    def snapshot(self):
        diagnostic = self.diagnostic or {}
        progress = self.stage_index/self.stage_count if self.stage_count else 0.
        if self.motion_start is not None and self.last_feedback is not None:
            index = self.recovery_order[self.stage_index]
            span = abs(self.target[index]-self.motion_start[index])
            if span:
                partial = min(.99,max(0.,1.-abs(self.target[index]-self.last_feedback.joints[index])/span))
                progress = (self.stage_index+partial)/self.stage_count
        if self.phase == 'COMPLETED':
            progress = 1.
        return dict(available=self.config is not None, can_start=False, active=self.active,
            phase=self.phase, reason=self.reason, request_id=self.serial, progress=progress,
            stage_index=self.stage_index, stage_count=self.stage_count,
            stage_pending=self.stage_pending, stage_command_attempts=self.stage_command_attempts,
            active_joint_index=self.recovery_order[self.stage_index] if self.stage_count else None,
            current_deg=([math.degrees(v) for v in self.last_feedback.joints] if self.last_feedback is not None
                         else diagnostic.get('current_deg')), target_deg=diagnostic.get('target_deg'),
            joint_index=diagnostic.get('joint_index'), excess_deg=diagnostic.get('excess_deg'),
            boundary_only=diagnostic.get('boundary_only', False),
            joint_indices=list(diagnostic.get('joint_indices', [])),
            directions=list(diagnostic.get('directions', [])),
            violations=[dict(item) for item in diagnostic.get('violations', [])],
            limit_deg=diagnostic.get('limit_deg'), command_speed_percent=SPEED_PERCENT,
            config_id=None if self.config is None else self.config.identity, collision_scope='arm_only',
            retryable=False, requires_recenter=self.phase == 'COMPLETED')
