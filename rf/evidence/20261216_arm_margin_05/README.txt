RF ordinary arm follow target margin: 0.5 degrees (2026-12-16)

Baseline: RF_MODE/runtime/joint_limit_guard_20261216. AP unchanged.
Runtime: RF_MODE/runtime/arm_margin_05_20261216
Backup: RF_MODE/backups/20261216_before_arm_margin_05
Release: RF_MODE/updates/20261216_arm_margin_05

All six ordinary movej_follow target ranges are inset 0.5 degrees from the
unchanged model limits. This is a fixed target envelope, not a speed reduction
near limits or a measured guarantee of stopping distance under every load.
Device speeds, model/hardware limits, calibration and feedback precision stay
unchanged. Actual model violations still require explicit limited recovery.

If measured joints settle outside the ordinary range but inside the model,
real small IK steps may leave that band inward. Both raw and millidegree
commands must move inward from BOTH latest measurement and previous target.
A joint already inside the ordinary range cannot be commanded back outside it.
All outside-band joints must move inward, so not every Cartesian direction is
feasible for multi-joint cases. FK accuracy, lead, joint rate and collision
checks remain active. The explicit joint recovery is available when required.

A stale pending command that becomes outward against newer feedback causes
a normal direction pause and STOP, not a permanent fault. Resume needs a STOP
acknowledgement, fresh feedback and neutral joystick; held input cannot restart.

Explicit recovery eligibility has an independent 0.5-degree margin. It retains
the existing 1-degree inward target, 3% speed and per-joint checked staging.
The user-approved stow pose (J3 -176.960 degrees) and 80% speed are unchanged.
Recorder and shared ROS camera services are not restarted or altered.

Validation: only test_margin05_planner, test_margin05_gate and
test_margin05_recovery; real-model replay uses loopback-only ROS collision
checks with trajectory execution disabled and sends no robot commands.
Physical acceptance is a separate operator test; software checks do not prove
that 0.5 degrees covers all high-speed overshoot.

Development tools may contain independent local edits. This release is archived
separately under validation, without overwriting that development working tree.
