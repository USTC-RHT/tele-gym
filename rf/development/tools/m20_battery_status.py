"""Read-only UI projection of existing AOS Type 1002 / Command 5 telemetry.

BatteryStatus levels are percentages, per the saved vendor software guide.
Reports are nominally 2 Hz. This display expires after 3 seconds; it does not
change the stricter motion-health gates or any recorded original event.
"""
import math

FRESH_NS = 3_000_000_000


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _side(items, side):
    if items is None:
        return dict(percent=None, status='unknown')
    if not isinstance(items, dict):
        return dict(percent=None, status='invalid')
    level, voltage = items.get('BatteryLevel'+side), items.get('Voltage'+side)
    if voltage is not None and (not _finite(voltage) or voltage < 0):
        return dict(percent=None, status='invalid')
    if voltage == 0:
        # Zero voltage is no powered reading, not evidence of a depleted pack.
        # A nonzero SOC alongside it is inconsistent; never display it as live.
        state = 'unpowered' if level is None or type(level) in (int, float) and level == 0 else 'invalid'
        return dict(percent=None, status=state)
    if level is None:
        return dict(percent=None, status='unknown')
    if not _finite(level) or not 0 <= level <= 100:
        return dict(percent=None, status='invalid')
    return dict(percent=level, status='ok')


def battery_status(event, now_ns):
    """Return JSON-safe display state without modifying the source event.

    ``fresh`` describes report age; each side still needs status ``ok``. Missing,
    invalid, unpowered and stale readings have null percent. A valid powered
    pack reporting zero percent remains a genuine 0%.
    """
    result = dict(left=dict(percent=None, status='unknown'),
                  right=dict(percent=None, status='unknown'), age_s=None, fresh=False)
    if not isinstance(event, dict):
        return result
    stamp, data = event.get('t_ns'), event.get('data')
    if (type(now_ns) is not int or type(stamp) is not int or not 0 < stamp <= now_ns
            or event.get('kind') != 'dog_feedback' or not isinstance(data, dict)
            or type(data.get('cmd')) is not int or data['cmd'] != 5):
        return result
    age = now_ns-stamp
    result.update(age_s=round(age/1e9, 3), fresh=age <= FRESH_NS)
    if not result['fresh']:
        for side in ('left', 'right'):
            result[side]['status'] = 'stale'
        return result
    items = data.get('items')
    battery = items.get('BatteryStatus') if isinstance(items, dict) else None
    result.update(left=_side(battery, 'Left'), right=_side(battery, 'Right'))
    return result
