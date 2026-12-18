"""Finite EG2-4C2 commands and read-only polling; no sockets or worker threads.

The owner serializes these methods with the arm transport lock. A command ACK
means accepted, never mechanically complete. There is deliberately no power,
enable, clear-error, continuous-force, retry-motion or automatic-release command.
"""
import json
import math

from realman_gripper_geometry import MAX_MODEL_POSITION


def frame(command, **fields):
    return (json.dumps(dict(command=command, **fields), separators=(",", ":"))+"\r\n").encode()


class GripperControl:
    OPEN_POSITION = 714  # Existing installation: 50 mm / 70 mm * 1000.
    SPEED, FORCE = 100, 200
    FEEDBACK_AGE, VOLTAGE_AGE = 1., 10.
    QUERY_TIMEOUT, ACTION_TIMEOUT = .8, 12.
    # Project tolerance for the observed -2 closed-position offset; this is
    # not a manufacturer-specified range. Only healthy fully-closed idle
    # feedback (mode 2) may use it, never moving/contact/open feedback.
    CLOSED_ZERO_TOLERANCE = 5
    # Site-observed full-open actpos=1003. This bounded encoder allowance is
    # not a manufacturer range; only healthy fully-open idle mode 1 may use it.
    FULL_OPEN_TOLERANCE = 5

    def __init__(self, enabled=True, replacement=False, max_model_position=MAX_MODEL_POSITION):
        self.enabled = enabled and not replacement
        self.max_model_position = max_model_position
        self.disabled_reason = "替换夹爪型号和控制协议尚未确认，开合已停用" if replacement else "预览模式不发送夹爪命令"
        self.state = "IDLE"
        self.reason = "等待夹爪状态" if self.enabled else self.disabled_reason
        self.feedback = None
        self.feedback_at = self.voltage_at = None
        self.voltage = None
        self.pending = None
        self.action = None
        self.sent_at = None
        self.ack = None
        self.samples = []
        self.query = {}  # At most one outstanding request per reply type.
        self.next_state = self.next_voltage = 0.
        self.command_count = 0
        self.request_serial = 0
        self.connected = True
        self.observed_moving = False
        self.idle_samples = 0
        # Preserve a known opening outside the collision model across missing,
        # stale, disabled or all-zero feedback. Only a fresh valid online
        # observation inside the model can restore its collision guarantee.
        self.out_of_model_position = None

    @property
    def model_blocker(self):
        if not self.enabled or self.max_model_position is None or self.out_of_model_position is None:
            return None
        return ("夹爪开度反馈 %d 超出碰撞模型范围 0..%d；请在原厂控制台低速恢复到50mm以内，等待新鲜反馈" %
                (self.out_of_model_position, self.max_model_position))

    @staticmethod
    def _fresh(at, now, age):
        return at is not None and math.isfinite(now) and 0 <= now-at <= age

    def _blocker(self, now):
        if not self.enabled:
            return self.disabled_reason
        if self.model_blocker:
            return self.model_blocker
        if not self.connected:
            return "夹爪命令连接已断开"
        if not self._fresh(self.voltage_at, now, self.VOLTAGE_AGE):
            return "等待末端供电状态"
        if self.voltage != 3:
            return "末端不是24V；请通过原厂配置检查供电"
        if not self._fresh(self.feedback_at, now, self.FEEDBACK_AGE):
            return "夹爪反馈未就绪或过期"
        s = self.feedback
        if s['status'] != 1 or s['enable'] != 1:
            return "夹爪离线或未使能；请检查原厂控制台"
        if s['error']:
            return "夹爪故障码：%d" % s['error']
        if s['mode'] not in (1, 2, 3, 4, 5, 6):
            return "夹爪工作状态未知"
        return None

    def _physical_busy(self, now):
        # Missing feedback cannot turn an observed moving gripper into idle.
        return self.observed_moving

    def _can_initialize(self, now):
        # Existing installation returns all zero until its first explicitly
        # requested empty-gripper opening. Never infer this from partial data.
        return bool(self.enabled and self.connected and not self.model_blocker and self.voltage == 3 and
            self._fresh(self.voltage_at, now, self.VOLTAGE_AGE) and
            self._fresh(self.feedback_at, now, self.FEEDBACK_AGE) and
            all(self.feedback[k] == 0 for k in
                ('status', 'enable', 'error', 'mode', 'actpos', 'current_force')))

    def snapshot(self, now):
        self.poll(now)
        blocker = self._blocker(now)
        busy = self.pending is not None or self.sent_at is not None or self._physical_busy(now)
        can_initialize = not busy and self._can_initialize(now)
        state = self.state
        reason = self.reason
        if self.observed_moving and self.pending is None and self.sent_at is None:
            state, reason = "EXECUTING", "夹爪正在开合，等待实际停止反馈"
        if blocker and not busy:
            state = "UNINITIALIZED" if can_initialize else "OFFLINE"
        if self.model_blocker:
            state = "OUT_OF_MODEL"
        return dict(available=self.enabled, ready=blocker is None and not busy,
            busy=busy, state=state, can_initialize=can_initialize,
            reason=("夹爪返回初始全零状态；空载确认后可初始化并打开" if can_initialize else blocker or reason),
            position=None if self.feedback is None else self.feedback['actpos'],
            position_raw=None if self.feedback is None else self.feedback['position_raw'],
            position_adjusted=False if self.feedback is None else self.feedback['position_adjusted'],
            current_force=None if self.feedback is None else self.feedback['current_force'],
            error=None if self.feedback is None else self.feedback['error'],
            mode=None if self.feedback is None else self.feedback['mode'],
            feedback_age_s=None if self.feedback_at is None else round(now-self.feedback_at, 3),
            action=self.action, command_count=self.command_count,
            open_position=self.OPEN_POSITION if self.enabled else None,
            speed=self.SPEED if self.enabled else None, force=self.FORCE if self.enabled else None,
            model_blocker=self.model_blocker, max_model_position=self.max_model_position if self.enabled else None)

    def request(self, action, valid_until, now):
        if (action not in ('gripper-open', 'gripper-close', 'gripper-initialize') or
                not all(isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v)
                        for v in (now, valid_until)) or not 0 < valid_until-now <= .151):
            return False, "夹爪请求无效或过期"
        status = self.snapshot(now)
        permitted = status['can_initialize'] if action == 'gripper-initialize' else status['ready']
        if not permitted:
            return False, "夹爪动作尚未结束" if status['busy'] else status['reason']
        self.pending = (action, valid_until)
        self.request_serial += 1
        self.action, self.state, self.reason = action, "QUEUED", "夹爪请求已排队，尚未发送"
        self.samples = []
        return True, self.reason

    def cancel_pending(self, reason="未发送的夹爪请求已取消"):
        if self.pending is not None:
            self.pending = None
            self.state, self.reason = "REJECTED", reason

    def disconnect(self):
        self.connected = False
        self.cancel_pending()
        if self.sent_at is not None:
            self.state, self.reason = "UNKNOWN", "连接已断开，夹爪结果未知；不会自动松开或重发"

    def transport_reconnected(self):
        # Retain uncertain dispatched actions and the collision-model latch.
        # Only fresh queries may resolve these; never replay an old action.
        self.disconnect()
        self.query.clear()
        self.samples = []
        self.idle_samples = 0
        self.feedback_at = self.voltage_at = None
        self.next_state = self.next_voltage = 0.
        self.ack = None
        self.connected = True

    def poll(self, now):
        if self.pending is not None and now >= self.pending[1]:
            self.pending = None
            self.state, self.reason = "REJECTED", "夹爪请求过期，未发送"
        if self.sent_at is not None and now-self.sent_at > self.ACTION_TIMEOUT:
            self.state, self.reason = "UNKNOWN", "夹爪到位等待超时，继续查询实际状态，不重发"

    def next_frame(self, now, arm_ready):
        """Return a candidate, then call sent only after one complete write."""
        self.poll(now)
        if not self.enabled or not self.connected:
            return None
        if self.pending is not None:
            if not arm_ready:
                return None
            initializing = self.pending[0] == 'gripper-initialize'
            reason = ((None if self._can_initialize(now) else "夹爪初始状态已变化，请重新检查")
                      if initializing else self._blocker(now))
            reason = reason or ("夹爪仍在运动，请等待停止反馈" if self.observed_moving else None)
            if reason:
                self.pending = None
                self.state, self.reason = "REJECTED", reason
            elif 'get_gripper_state' not in self.query:
                action = self.pending[0]
                payload = (frame('set_gripper_position', position=self.OPEN_POSITION, block=False)
                           if action in ('gripper-open', 'gripper-initialize') else
                           frame('set_gripper_pick', speed=self.SPEED, force=self.FORCE, block=False))
                return 'action', payload
        # Never overlap queries of the same type. If a query times out, its late
        # reply is drained and discarded before issuing another query. It cannot
        # become fresh feedback for a newer motion request on this untagged API.
        if 'get_tool_voltage' not in self.query and now >= self.next_voltage:
            return 'get_tool_voltage', frame('get_tool_voltage')
        if 'get_gripper_state' not in self.query and now >= self.next_state:
            return 'get_gripper_state', frame('get_gripper_state')
        return None

    def sent(self, kind, now):
        if kind == 'action':
            self.pending = None
            self.sent_at, self.ack = now, None
            self.state, self.reason = "EXECUTING", "已发送单次夹爪动作，等待实际反馈"
            self.command_count += 1
            self.samples = []
            self.next_state = now+.1
        else:
            self.query[kind] = now
            if kind == 'get_tool_voltage': self.next_voltage = now+5.
            else: self.next_state = now+(.1 if self.sent_at is not None else .5)

    def send_uncertain(self, kind, now):
        # A partial action may already be on the wire. Never replay it or append
        # another frame; the owner must close this transport immediately.
        if kind == 'action':
            self.sent_at, self.pending = now, None
        self.disconnect()

    def receive(self, reply, now):
        if not self.enabled or not isinstance(reply, dict):
            return False
        command = reply.get('command')
        if command == 'set_gripper' and self.sent_at is not None:
            if type(reply.get('state')) is not bool:
                self.state, self.reason = "UNKNOWN", "夹爪返回无效应答，等待实际状态"
            else:
                self.ack = reply['state']
                if self.ack is False:
                    self.state, self.reason = "UNKNOWN", "控制器拒绝夹爪动作，等待状态确认"
            self.next_state = now
            return True
        kind = ('get_tool_voltage' if reply.get('state') == 'tool_voltage_state'
                else 'get_gripper_state' if command == 'get_gripper_state' else None)
        if kind is None or kind not in self.query:
            return False
        requested_at = self.query.pop(kind)
        if not 0 <= now-requested_at <= self.QUERY_TIMEOUT:
            if kind == 'get_tool_voltage': self.next_voltage = now
            else: self.next_state = now
            return True
        if kind == 'get_tool_voltage':
            value = reply.get('voltage_type')
            if type(value) is int and value in (0, 1, 2, 3):
                self.voltage, self.voltage_at = value, now
            return True
        fields = ('status', 'enable', 'error', 'mode', 'actpos', 'current_force')
        valid_types = all(type(reply.get(key)) is int for key in fields)
        closed_adjusted = bool(valid_types and
            reply['status'] == reply['enable'] == 1 and reply['error'] == 0 and
            reply['mode'] == 2 and -self.CLOSED_ZERO_TOLERANCE <= reply['actpos'] < 0)
        open_adjusted = bool(valid_types and
            reply['status'] == reply['enable'] == 1 and reply['error'] == 0 and
            reply['mode'] == 1 and 1000 < reply['actpos'] <= 1000+self.FULL_OPEN_TOLERANCE)
        adjusted = closed_adjusted or open_adjusted
        if (not valid_types or
                reply['status'] not in (0, 1) or reply['enable'] not in (0, 1) or
                not (0 <= reply['actpos'] <= 1000 or adjusted) or reply['error'] < 0):
            self.feedback_at = None
            if self.sent_at is not None:
                self.state, self.reason = "UNKNOWN", "夹爪反馈格式无效，结果未知"
            return True
        self.feedback, self.feedback_at = {key: reply[key] for key in fields}, now
        # Keep the actual controller reading in telemetry, even when the
        # bounded endpoint offset is normalized for existing checks. Collision
        # limits and requested-action completion checks still run below.
        self.feedback.update(position_raw=reply['actpos'], position_adjusted=adjusted)
        if adjusted:
            self.feedback['actpos'] = 0 if closed_adjusted else 1000
        if self.feedback['status'] == self.feedback['enable'] == 1:
            if self.max_model_position is not None and self.feedback['actpos'] > self.max_model_position:
                self.out_of_model_position = self.feedback['actpos']
                self.cancel_pending(self.model_blocker)
            elif self.feedback['error'] == 0 and self.feedback['mode'] in (1, 2, 3, 4, 5, 6):
                self.out_of_model_position = None
        if self.feedback['mode'] in (4, 5):
            self.observed_moving, self.idle_samples = True, 0
        elif (self.feedback['status'] == self.feedback['enable'] == 1 and
              self.feedback['error'] == 0 and self.feedback['mode'] in (1, 2, 3, 6)):
            self.idle_samples += 1
            if self.idle_samples >= 3:
                self.observed_moving = False
        else:
            self.idle_samples = 0
        if self.sent_at is None:
            if self.state == 'IDLE': self.reason = "夹爪就绪，等待单次开合请求"
            return True
        # Only samples requested AFTER dispatch may prove this action complete.
        if requested_at <= self.sent_at or self._blocker(now):
            self.samples = []
            return True
        s = self.feedback
        if s['mode'] in (4, 5):
            self.samples = []
            return True
        self.samples = (self.samples+[dict(s)])[-3:]
        if len(self.samples) < 3 or max(x['actpos'] for x in self.samples)-min(x['actpos'] for x in self.samples) >= 15:
            return True
        expected = (all(x['mode'] in (1, 2, 3) and abs(x['actpos']-self.OPEN_POSITION) < 35 for x in self.samples)
                    if self.action in ('gripper-open', 'gripper-initialize') else
                    all((x['mode'] == 6) or (x['mode'] in (1, 2, 3) and x['actpos'] <= 30) for x in self.samples))
        if self.ack is True and expected:
            self.state = "SUCCEEDED"
            self.reason = ("夹爪已打开" if self.action in ('gripper-open', 'gripper-initialize') else
                           "夹爪已力控停止" if s['mode'] == 6 else "夹爪已闭合，未检测到夹持物")
            self.sent_at = None
        elif self.ack is False or self.state == "UNKNOWN":
            # Fresh stable idle feedback resolves motion uncertainty, but is not
            # evidence that a refused/unacknowledged requested goal succeeded.
            self.state, self.reason = "REJECTED", "夹爪已停止，未确认请求目标完成；可重新单次操作"
            self.sent_at = None
        return True
