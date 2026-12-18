"""Explicit one-shot wake, matching the installed M20 factory App.

CommandId.SLEEP_MODE_MSG_ID = (1101, 6); exitSleepMode sends Sleep=false.
Does not change Auto/Time, send posture commands, or retry a failed send.
"""
import datetime
import json

from m20_posture_test import PostureCheck
from m20_status import HEADER, MAGIC


def wake_frame(seq):
    if type(seq) is not int or not 0 <= seq <= 65535:
        raise ValueError("invalid wake frame ID")
    body = json.dumps({"PatrolDevice": {
        "Type": 1101, "Command": 6,
        "Time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Items": {"Sleep": False}}}, separators=(",", ":")).encode()
    return HEADER.pack(MAGIC, len(body), seq, 1)+body


class WakeCheck(PostureCheck):
    def __init__(self):
        super().__init__("stand")
        self.action = "wake"

    def observe(self, seq, packet, now):
        kind, cmd, items = packet["Type"], packet["Command"], packet["Items"]
        if kind == 1002 and cmd in (3, 4, 5, 6):
            self.reports[cmd] = (now, items)
        if kind == 1101 and cmd == 6:
            if self.command_id is None or seq != self.command_id:
                raise ValueError("unexpected wake acknowledgement")
            if "ErrorCode" in items and (type(items["ErrorCode"]) is not int or items["ErrorCode"] != 0):
                raise ValueError("AOS rejected wake request")
            # Factory RobotStatesManager handles 1101/6 as configuration,
            # sharing its response parser with 1101/7 (Auto/Time fields).
            # An acknowledgement alone never proves that wake completed.
            config_response = (
                type(items.get("Auto")) is bool or
                (type(items.get("Time")) is int and items["Time"] >= 0) or
                (type(items.get("Sleep")) in (int, bool) and items["Sleep"] in (0, 1)))
            self.ack = items.get("ErrorCode") == 0 or config_response
        if kind == 2 and cmd == 22:
            raise ValueError("unexpected posture response during wake")

    def preflight(self, now, require_stationary=True):
        reason = self.common_blocker(now, allow_sleeping_lying=True)
        basic = self.reports.get(6, (0, {}))[1].get("BasicStatus", {})
        if not self.resting_base_reported():
            reason = reason or "唤醒仅允许在趴下状态请求"
        if type(basic.get("Sleep")) is not int or basic["Sleep"] != 1:
            reason = reason or "机器狗当前未报告休眠，无需唤醒"
        if reason:
            self.still_since = None
            return reason
        if self.still_since is None:
            self.still_since = now
        if now-self.still_since < 1.:
            return "waiting for 1s continuous fresh wake preflight"
        return None

    def result(self, now):
        if self.sent_at is None:
            return "NOT_SENT"
        at, items = self.reports.get(6, (0, {}))
        basic = items.get("BasicStatus", {})
        if (self.ack and at > self.sent_at and self.common_blocker(now) is None
                and self.resting_base_reported()):
            return "TARGET_OBSERVED"
        return "WAITING_OR_UNKNOWN"
