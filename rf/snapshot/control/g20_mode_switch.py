"""Pure G20 mode-request gesture detection; no ROS, sockets or robot commands.

This module is NOT yet wired into m20_posture_service.py.
Call only after the service validates session, server ticket and sample freshness.
Call tick() even if packets stop. A request selects no actuator by itself: the
future supervisor must stop the old output, complete the handoff, and report the
accepted mode to the App. inhibit_motion=False is NOT permission to start.
Recreate this object for each authenticated client session.
"""
from dataclasses import dataclass
import math
from typing import Optional


CHORDS = {
    frozenset(("L1", "R1")): "DOG",
    frozenset(("L2", "R2")): "ARM",
}
SHOULDERS = frozenset(("L1", "L2", "R1", "R2"))


@dataclass(frozen=True)
class GestureResult:
    requested_mode: Optional[str] = None
    inhibit_motion: bool = True
    stop_requested: bool = False
    reason: str = ""


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


class ModeGesture:
    HOLD_SECONDS = .6
    INPUT_TIMEOUT = .25
    DEADZONE = .12

    def __init__(self):
        self.clock = None
        self.last_rx = None
        self.ready = False
        self.blocked = True
        self.chord = None
        self.started_at = None
        self.qualified = False

    def _clear(self):
        self.ready = False
        self.blocked = True
        self.chord = self.started_at = None
        self.qualified = False

    def _time(self, now):
        if not finite(now) or now < 0 or (self.clock is not None and now < self.clock):
            self._clear()
            return False
        self.clock = now
        return True

    def tick(self, now):
        if not self._time(now):
            return GestureResult(stop_requested=True, reason="invalid/backward clock")
        if self.last_rx is None or now-self.last_rx > self.INPUT_TIMEOUT:
            self._clear()
            return GestureResult(stop_requested=True, reason="input timeout")
        return GestureResult(inhibit_motion=self.blocked,
                             reason="gesture state only; supervisor owns motion permission")

    def recover_arm_input(self, axes, pressed, now):
        """Rebuild gesture baseline during an already-active zero-output pause.

        Only the supervisor may call this, after fresh input validation. A held
        ARM orientation modifier is not a mode chord. It may remain held while
        the sticks return to neutral; the arm still waits for its stop ACK.
        """
        if (not self._time(now) or pressed not in ([], ["L1"]) or
                not isinstance(axes, (list, tuple)) or len(axes) != 4 or
                not all(finite(v) and abs(v) <= 1 for v in axes)):
            self._clear()
            return GestureResult(stop_requested=True, reason="invalid recovery input")
        self._clear()
        self.last_rx = now
        self.ready = all(abs(v) <= self.DEADZONE for v in axes)
        self.blocked = not self.ready
        return GestureResult(inhibit_motion=self.blocked, reason="ARM input recovery; recenter first")

    def update(self, axes, pressed, now, valid=True, allow_arm_modifier=False):
        self.blocked = True
        if not self._time(now):
            return GestureResult(stop_requested=True, reason="invalid/backward clock")
        if self.last_rx is not None and now-self.last_rx > self.INPUT_TIMEOUT:
            self._clear()
        good = (valid is True and isinstance(axes, (list, tuple)) and len(axes) == 4
                and all(finite(v) and abs(v) <= 1 for v in axes)
                and isinstance(pressed, (list, tuple))
                and all(isinstance(v, str) for v in pressed))
        if not good:
            self._clear()
            return GestureResult(stop_requested=True, reason="invalid controller sample")
        self.last_rx = now
        keys = frozenset(pressed)
        neutral = all(abs(v) <= self.DEADZONE for v in axes)
        if "STOP" in keys:
            self._clear()
            return GestureResult(stop_requested=True, reason="operator STOP")
        # Only the supervisor's already accepted ARM mode may grant this.
        # The arm mapper separately requires recentering on press AND release.
        if (allow_arm_modifier and keys == frozenset(("L1",)) and
                self.chord is None and self.ready):
            self.blocked = False
            return GestureResult(inhibit_motion=False, reason="ARM orientation modifier")
        if not keys:
            if self.chord is not None:
                requested = CHORDS[self.chord] if self.qualified and neutral else None
                self._clear()
                self.ready = neutral
                return GestureResult(requested_mode=requested,
                                     reason="mode request; handoff required" if requested else "gesture cancelled")
            if not self.ready:
                self.ready = neutral
                return GestureResult(reason="neutral baseline" if neutral else "recenter first")
            self.blocked = False
            return GestureResult(inhibit_motion=False, reason="no gesture")
        # A chord never turns an already deflected stick into a new target command.
        if not neutral or not self.ready:
            self._clear()
            return GestureResult(stop_requested=True, reason="release all buttons and recenter")
        if keys in CHORDS:
            if self.chord is None:
                self.chord, self.started_at = keys, now
            elif self.chord != keys:
                self._clear()
                return GestureResult(stop_requested=True, reason="ambiguous chord; release first")
            if self.started_at is None:
                self.started_at = now
            self.qualified = self.qualified or now-self.started_at >= self.HOLD_SECONDS
            return GestureResult(reason="release to request mode" if self.qualified else "hold chord")
        if keys <= SHOULDERS and len(keys) == 1:
            # Buttons need not be pressed/released in the same SDK sample.
            if self.chord is None or keys <= self.chord:
                if not self.qualified:
                    self.started_at = None  # Require a continuous full-chord hold.
                return GestureResult(reason="partial shoulder chord")
        self._clear()
        return GestureResult(stop_requested=True, reason="unsupported button combination")


def demo():
    g = ModeGesture()
    neutral = (0.,) * 4
    g.update(neutral, [], 0.)
    for i in range(1, 16):
        result = g.update(neutral, ["L2", "R2"], i*.05)
    print("SIMULATION ONLY: no network, ROS or robot commands")
    print("Holding:", result)
    print("Released:", g.update(neutral, [], .8))
    print("Lost input:", g.tick(1.1))


if __name__ == "__main__":
    demo()
