"""Feedback precision and strict command conversion; no transport or motion.

The device reports whole millidegrees. Half of that reporting unit is the
maximum rounding uncertainty, not an extension of an allowable command range.
Keep the reported value for diagnostics, recording and collision checks.
"""
import math


FEEDBACK_QUANTIZATION_RAD = math.radians(.0005)
# Normal follow commands stop short of the exact model edge. This fixed target
# envelope does not scale speed with distance and never enlarges feedback limits.
COMMAND_LIMIT_MARGIN_RAD = math.radians(.5)
# Explicit recovery eligibility is separate from the ordinary command range.
# Its current 0.5-degree band is smaller than the recovery target's 1-degree inset.
RECOVERY_TRIGGER_MARGIN_RAD = math.radians(.5)
_FLOAT_EPSILON = 1e-12


class FollowMarginBlocked(ValueError):
    """A normal direction stop, not a transport or hard-model failure."""


def command_bounds(lower, upper):
    """Return one joint's ordinary follow-target range with a fixed 0.5° inset."""
    if not all(math.isfinite(v) for v in (lower, upper)) or lower >= upper:
        raise ValueError('invalid joint model bounds')
    low, high = lower+COMMAND_LIMIT_MARGIN_RAD, upper-COMMAND_LIMIT_MARGIN_RAD
    if low >= high or math.ceil(math.degrees(low)*1000.) > math.floor(math.degrees(high)*1000.):
        raise ValueError('joint range too narrow for follow-command margin')
    return low, high


def validate_follow_target(target, measured, previous, model_lower, model_upper,
                           command_lower, command_upper):
    """Check both raw and encoded commands, including deliberate inward exit.

    Normal targets stay in the inset range. Feedback can settle outside that
    range while still inside the unchanged model. In that case, a target may
    remain in the reserve only if it moves strictly inward from BOTH the latest
    measurement and previous target. This never grants a lease or creates motion.
    """
    values = []
    for vector in (target, measured, previous, model_lower, model_upper,
                   command_lower, command_upper):
        try:
            vector = tuple(float(v) for v in vector)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError('invalid follow target vector') from exc
        if len(vector) != 6 or not all(math.isfinite(v) for v in vector):
            raise ValueError('expected six finite follow values')
        values.append(vector)
    target, measured, previous, lower, upper, soft_low, soft_high = values
    for i, (q, m, p, lo, hi, sl, sh) in enumerate(zip(
            target, measured, previous, lower, upper, soft_low, soft_high)):
        if not lo <= sl < sh <= hi:
            raise ValueError('invalid follow command bounds')
        if not feedback_inside(m, lo, hi) or not lo <= p <= hi:
            raise ValueError('J%d feedback or reference exceeds model limits' % (i+1))
        encoded = math.radians(round(math.degrees(q)*1000.)/1000.)
        for value in (q, encoded):
            if not lo <= value <= hi:
                raise ValueError('J%d target exceeds strict model limits' % (i+1))
            if value > sh:
                if not (m > sh and p > sh and value < min(m, p)-_FLOAT_EPSILON):
                    raise FollowMarginBlocked('J%d 接近上限，保护余量内仅允许向内退出' % (i+1))
            elif value < sl:
                if not (m < sl and p < sl and value > max(m, p)+_FLOAT_EPSILON):
                    raise FollowMarginBlocked('J%d 接近下限，保护余量内仅允许向内退出' % (i+1))


def feedback_inside(value, lower, upper):
    """Whether a raw feedback value is within range at its reporting precision."""
    if not all(math.isfinite(v) for v in (value, lower, upper)) or lower > upper:
        return False
    return (lower-FEEDBACK_QUANTIZATION_RAD-_FLOAT_EPSILON <= value <=
            upper+FEEDBACK_QUANTIZATION_RAD+_FLOAT_EPSILON)


def inward_mdeg(value, lower, upper):
    """Round a readable held joint into an integer target strictly in bounds.

    Reject genuine excess before rounding. The caller must independently check
    speed, collision and command ownership; this is only a unit conversion.
    """
    if not feedback_inside(value, lower, upper):
        raise ValueError('joint feedback exceeds reporting precision or bounds are invalid')
    low = math.ceil(math.degrees(lower)*1000.)
    high = math.floor(math.degrees(upper)*1000.)
    # Resolve float conversion on exact integer-degree boundaries against the
    # same radian comparisons used for commands, without a command tolerance.
    if math.radians((low-1)/1000.) >= lower:
        low -= 1
    if math.radians(low/1000.) < lower:
        low += 1
    if math.radians((high+1)/1000.) <= upper:
        high += 1
    if math.radians(high/1000.) > upper:
        high -= 1
    if low > high:
        raise ValueError('joint range has no representable millidegree target')
    result = max(low, min(high, int(round(math.degrees(value)*1000.))))
    if not lower <= math.radians(result/1000.) <= upper:
        raise ValueError('encoded joint target outside strict model bounds')
    return result
