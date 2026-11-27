"""A bounded tracking queue being full is flow control, not an IK failure."""


class TrackingLeadLimited(ValueError):
    """No additional target fits; retain the last target and retry fresh feedback."""


class CartesianDirectionBlocked(ValueError):
    """No bounded IK step in this direction; stop and await neutral input."""


class PlanningDeadlineExpired(TimeoutError):
    """This planning sample expired; discard it without extending its lease."""


from realman_speed import SPEED

# The low-follow device controller needs a finite lookahead to avoid starving
# its own interpolation. Keep commissioning unchanged; live device targets have
# at most 0.12 rad (6.88 deg) outstanding per joint. This is also a residual
# target budget if a stop cannot be delivered, not a new joint speed or range.
TARGET_LEAD = .12 if SPEED.name == "device" else .025
TRACKING_DIVERGENCE = .16 if SPEED.name == "device" else .05
