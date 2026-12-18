#!/usr/bin/env python3
"""Offline teleoperation reference state machine. Python 3.8+, no dependencies.

NO UDP/SSH, robot SDK, controller launch, or hardware adapter is included.
Outputs are intentions, NOT proof that a real robot stopped or holds position.
Base-frame twist order: wx, wy, wz [rad/s], vx, vy, vz [m/s].
G20 button binding, authenticated leases, real feedback/interlocks, frame
conversion, IK, joint/workspace/collision limits and hardware watchdogs remain
required before deployment. Existing g20_probe_v1 is diagnostic, not accepted as
a control protocol here. Do not pipe output into a real controller.

Run: python3 teleop_offline.py --demo
Test: python3 -m unittest discover -s tools -p 'test_teleop_offline.py' -v
"""
import argparse
from dataclasses import dataclass, replace
import math
from typing import Optional, Tuple

ZERO6 = (0.0,) * 6
MODES = ("ARM_TRANSLATE", "ARM_ROTATE", "DOG")
ACTIONS = ("NONE", "ARM_TRANSLATE", "ARM_ROTATE", "DOG", "HOME", "CANCEL", "RESET")


@dataclass(frozen=True)
class Input:
    session: str
    seq: int
    axes: Tuple[float, float, float, float] = (0., 0., 0., 0.)  # lx,ly,rx,ry
    enable: bool = False
    normal_speed: bool = False
    gripper: int = 0  # -1 close / +1 open: final hardware signs NOT yet verified
    action: str = "NONE"  # Logical UI event, not a guessed physical button.
    valid: bool = True
    sample_age: float = 0.0  # seconds; not a substitute for authenticated freshness


@dataclass(frozen=True)
class Feedback:
    at: float
    q: Tuple[float, ...] = ZERO6
    healthy: bool = False
    stopped: bool = False
    dog_stationary: bool = False
    arm_stowed: bool = False
    payload_clear: bool = False
    cartesian_ready: bool = False  # IK/limits/workspace gate; must come from adapter


@dataclass(frozen=True)
class Route:
    name: str
    waypoints: Tuple[Tuple[float, ...], ...]
    # Only the demo/test fixtures create approved SIMULATED routes.
    approved_in_simulation: bool = False
    speed: float = math.radians(0.5)


@dataclass(frozen=True)
class Output:
    state: str
    mode: Optional[str]
    reason: str
    arm_twist_base: Tuple[float, ...] = ZERO6
    dog_velocity: Tuple[float, ...] = (0., 0., 0.)
    gripper_velocity: float = 0.0
    joint_target: Optional[Tuple[float, ...]] = None
    hold_arm: bool = True
    stop_dog: bool = True
    # Never changes to PASSIVE, calibrates, or invokes backToStart().
    simulation_only: bool = True


def finite_vector(values, length):
    return (isinstance(values, (tuple, list)) and len(values) == length
            and all(type(v) in (int, float) and math.isfinite(v) for v in values))


def shaped(value):
    deadzone = 0.12
    if abs(value) <= deadzone:
        return 0.0
    x = (abs(value) - deadzone) / (1 - deadzone)
    return math.copysign(x*x, value)


def limited_vector(values, speed):
    scale = speed / max(1., math.sqrt(sum(v*v for v in values)))
    return tuple(v*scale for v in values)


class Supervisor:
    """Pure deterministic logic. Caller must tick even without incoming input.

    A session is explicitly selected at construction; packets cannot replace it.
    Time is caller-supplied monotonic time for offline testing. No hardware path.
    """
    INPUT_TIMEOUT = 0.30
    FEEDBACK_TIMEOUT = 0.10
    MAX_SAMPLE_AGE = 0.20
    HOME_START_TOL = math.radians(0.5)
    HOME_END_TOL = math.radians(0.2)
    HOME_TRACK_TOL = math.radians(1.0)
    QMIN = tuple(map(math.radians, (-150, 0, -165.333, -87, -77, -160)))
    QMAX = tuple(map(math.radians, (150, 165, 0, 87, 77, 160)))

    def __init__(self, session, route=None):
        if not isinstance(session, str) or not session:
            raise ValueError("Explicit session required")
        self.session, self.route = session, route
        self.state, self.mode, self.reason = "DISARMED", None, "startup"
        self.last_seq = 0
        self.last_rx = None
        self.last_action = "NONE"
        self.frame = None
        self.clock = None
        self.route_index = None
        self.segment_start = None
        self.home_target = None
        self._last_feedback = None

    def stop(self, reason, fault=False):
        self.state = "FAULT" if fault or self.state == "FAULT" else "DISARMED"
        self.reason = reason
        self.route_index = self.segment_start = self.home_target = None

    def _neutral(self, frame):
        return max(abs(v) for v in frame.axes) <= 0.12 and frame.gripper == 0

    def _feedback_ok(self, fb, now):
        return (isinstance(fb, Feedback) and type(fb.at) in (int, float)
                and math.isfinite(fb.at) and 0 <= now-fb.at <= self.FEEDBACK_TIMEOUT
                and finite_vector(fb.q, 6)
                and all(type(getattr(fb, k)) is bool for k in
                        ("healthy", "stopped", "dog_stationary", "arm_stowed", "payload_clear"))
                and fb.healthy)

    def _check_clock_feedback(self, fb, now):
        if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
            self.stop("invalid clock", fault=True)
            return False
        if self.clock is not None and now < self.clock:
            self.stop("clock moved backwards", fault=True)
            return False
        self.clock = now
        if not self._feedback_ok(fb, now):
            self.stop("feedback stale/invalid/unhealthy", fault=True)
            return False
        self._last_feedback = fb
        if self.last_rx is not None and now-self.last_rx > self.INPUT_TIMEOUT:
            if self.state != "FAULT":
                self.stop("input timeout; release and recenter before rearming")
        if self.mode and self.mode.startswith("ARM") and not fb.dog_stationary:
            self.stop("dog not stationary", fault=True)
            return False
        if self.mode == "DOG" and not fb.arm_stowed:
            self.stop("arm not confirmed stowed", fault=True)
            return False
        return True

    def _valid_frame(self, frame):
        return (isinstance(frame, Input) and type(frame.seq) is int and frame.seq > 0
                and finite_vector(frame.axes, 4) and all(abs(x) <= 1 for x in frame.axes)
                and all(type(getattr(frame, k)) is bool for k in ("enable", "valid", "normal_speed"))
                and type(frame.gripper) is int and frame.gripper in (-1, 0, 1)
                and frame.action in ACTIONS
                and type(frame.sample_age) in (int, float) and math.isfinite(frame.sample_age)
                and 0 <= frame.sample_age <= self.MAX_SAMPLE_AGE)

    def receive(self, frame, fb, now):
        healthy = self._check_clock_feedback(fb, now)
        # Wrong sessions / replayed packets do not refresh the watchdog.
        if isinstance(frame, Input) and frame.session != self.session:
            return self._output(fb, now)
        if not self._valid_frame(frame):
            self.stop("invalid input", fault=True)
            return self._zero()
        if frame.seq <= self.last_seq:
            return self._output(fb, now)
        previous_frame = self.frame
        frame = replace(frame, axes=tuple(frame.axes))
        self.last_seq, self.last_rx, self.frame = frame.seq, now, frame
        action = frame.action if frame.action != self.last_action else "NONE"
        self.last_action = frame.action
        if not frame.valid:
            self.stop("controller sample invalid")
            return self._zero()
        if not healthy:
            return self._zero()
        if action == "CANCEL":
            self.stop("operator cancel")
            return self._zero()
        if self.state == "FAULT":
            if action == "RESET" and not frame.enable and self._neutral(frame) and fb.stopped:
                self.mode = None
                self.state = "DISARMED"
                self.stop("fault reset; select mode explicitly")
            return self._zero()
        if action in MODES:
            # No automatic switching whilst moving, even if commanded velocity is zero.
            if frame.enable or not self._neutral(frame) or not fb.stopped:
                self.stop("mode change blocked; release/recenter and wait for stop")
                return self._zero()
            if (action.startswith("ARM") and not fb.dog_stationary
                    or action == "DOG" and not fb.arm_stowed):
                self.stop("mode interlock not satisfied")
                return self._zero()
            self.mode, self.state, self.reason = action, "READY", "mode accepted in simulation"
            self.route_index = self.segment_start = self.home_target = None
            return self._zero()
        if action == "HOME":
            return self._start_home(frame, fb, now)
        if self.state == "HOMING":
            if not frame.enable or not self._neutral(frame):
                self.stop("home cancelled by release or stick input; no auto-resume")
                return self._zero()
            return self._output(fb, now)
        if not frame.enable:
            if self.mode and self._neutral(frame) and fb.stopped:
                self.state, self.reason = "READY", "neutral and released"
            else:
                self.stop("release; wait for neutral and stopped feedback")
            return self._zero()
        if self.state == "READY":
            self.state, self.reason = "ACTIVE", "enabled"
        elif (self.state == "ACTIVE" and previous_frame is not None
              and previous_frame.normal_speed != frame.normal_speed):
            self.stop("speed change requires release and recenter")
            return self._zero()
        return self._output(fb, now)

    def tick(self, fb, now):
        if not self._check_clock_feedback(fb, now):
            return self._zero()
        return self._output(fb, now)

    def _zero(self):
        return Output(self.state, self.mode, self.reason)

    def _start_home(self, frame, fb, now):
        if not (self.state == "READY" and self.mode and self.mode.startswith("ARM")
                and frame.enable and self._neutral(frame) and fb.stopped
                and fb.dog_stationary and fb.payload_clear):
            self.stop("home requires ready, enable, neutral, stopped dog and cleared payload")
            return self._zero()
        route = self.route
        if not (isinstance(route, Route) and route.approved_in_simulation is True
                and isinstance(route.waypoints, (tuple, list)) and len(route.waypoints) >= 2
                and type(route.speed) in (int, float) and math.isfinite(route.speed)
                and 0 < route.speed <= math.radians(0.5)):
            self.stop("no approved simulated return route; hardware return disabled")
            return self._zero()
        for q in route.waypoints:
            if not finite_vector(q, 6) or any(not lo <= x <= hi for x, lo, hi in
                                              zip(q, self.QMIN, self.QMAX)):
                self.stop("return waypoint invalid/outside joint limits", fault=True)
                return self._zero()
        if max(abs(a-b) for a, b in zip(fb.q, route.waypoints[0])) > self.HOME_START_TOL:
            self.stop("not at route entrance; no straight-line shortcut")
            return self._zero()
        self.route = replace(route, waypoints=tuple(tuple(q) for q in route.waypoints))
        self.state, self.reason = "HOMING", "simulated route running; keep enable held"
        self.route_index, self.segment_start = 1, now
        self.home_target = tuple(fb.q)
        # Start from measured q, never jump to the nearby route entrance.
        self.segment_origin = tuple(fb.q)
        return Output(self.state, self.mode, self.reason, joint_target=self.home_target, hold_arm=False)

    def _home_output(self, fb, now):
        if not self.frame or not self.frame.enable:
            self.stop("home enable lost")
            return self._zero()
        if not fb.payload_clear:
            self.stop("payload interlock changed", fault=True)
            return self._zero()
        if max(abs(a-b) for a, b in zip(fb.q, self.home_target)) > self.HOME_TRACK_TOL:
            self.stop("home tracking error", fault=True)
            return self._zero()
        goal = self.route.waypoints[self.route_index]
        distance = max(abs(a-b) for a, b in zip(self.segment_origin, goal))
        duration = max(0.1, math.pi * distance / (2*self.route.speed))
        elapsed = now-self.segment_start
        if elapsed > duration + 2.0:
            self.stop("return waypoint arrival timeout", fault=True)
            return self._zero()
        if elapsed >= duration and fb.stopped and max(abs(a-b) for a, b in zip(fb.q, goal)) <= self.HOME_END_TOL:
            if self.route_index == len(self.route.waypoints)-1:
                self.stop("simulated return complete; hold, do not relax")
                return self._zero()
            self.route_index += 1
            self.segment_origin, self.segment_start = tuple(fb.q), now
            self.home_target = tuple(fb.q)
            return Output(self.state, self.mode, "next simulated waypoint",
                          joint_target=tuple(fb.q), hold_arm=False)
        u = min(1.0, elapsed/duration)
        s = (1-math.cos(math.pi*u))/2
        self.home_target = tuple(a+(b-a)*s for a, b in zip(self.segment_origin, goal))
        return Output(self.state, self.mode, self.reason, joint_target=self.home_target, hold_arm=False)

    def _output(self, fb, now):
        if self.state == "HOMING":
            return self._home_output(fb, now)
        if self.state != "ACTIVE" or not self.frame or not self.frame.enable:
            return self._zero()
        lx, ly, rx, ry = map(shaped, self.frame.axes)
        if self.mode == "DOG":
            # Only a simulation intention; no M20 basic_server integration.
            xy = limited_vector((ly, lx), 0.10 if self.frame.normal_speed else 0.03)
            return Output(self.state, self.mode, self.reason,
                          dog_velocity=xy+(rx*0.1,), stop_dog=False)
        if self.mode == "ARM_TRANSLATE":
            v = limited_vector((ly, lx, ry), 0.02 if self.frame.normal_speed else 0.005)
            twist = (0., 0., 0.) + v
        elif self.mode == "ARM_ROTATE":
            w = limited_vector((ry, ly, lx), math.radians(5 if self.frame.normal_speed else 2))
            twist = w + (0., 0., 0.)
        else:
            return self._zero()
        if fb.cartesian_ready is not True:
            self.stop("Cartesian IK/workspace/limits gate not ready", fault=True)
            return self._zero()
        return Output(self.state, self.mode, self.reason, arm_twist_base=twist,
                      gripper_velocity=self.frame.gripper*0.1,
                      hold_arm=not any(twist) and self.frame.gripper == 0)


def demo():
    """Small deterministic simulated example; does not claim Z1 physics fidelity."""
    supervisor = Supervisor("demo")
    seq = 0
    def send(now, **kwargs):
        nonlocal seq
        seq += 1
        fb = Feedback(now, healthy=True, stopped=True, dog_stationary=True,
                      payload_clear=True, arm_stowed=True, cartesian_ready=True)
        out = supervisor.receive(Input("demo", seq, **kwargs), fb, now)
        print(out)
    print("SIMULATION ONLY -- NO NETWORK / SDK / ROBOT COMMANDS")
    send(0.0, action="ARM_TRANSLATE")
    send(0.05, enable=True, axes=(0., 1., 0., 0.))
    send(0.10)  # release -> zero + HOLD intention
    send(0.15, action="ARM_ROTATE")
    send(0.20, enable=True, axes=(1., 0., 0., 0.))
    print(supervisor.tick(Feedback(0.60, healthy=True, stopped=True,
                                  dog_stationary=True), 0.60))
    send(0.65, enable=True, axes=(1., 0., 0., 0.))  # cannot auto-resume
    send(0.70)
    send(0.75, enable=True, action="HOME")  # no approved route -> blocked


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if args.demo:
        demo()
    else:
        parser.print_help()
