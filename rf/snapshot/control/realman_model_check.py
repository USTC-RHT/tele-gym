"""One-shot, isolated MoveIt + calibrated IK check. NO ROBOT COMMANDS.

Runs on the mini PC after sourcing ROS Noetic and RML63/devel/setup.bash.
Starts only the planning launch on a private ROS master, holds the existing
fixed_grasp locks, and shuts down its own ROS processes afterwards.
Uses recorded joint positions, not a claim that live hardware is healthy.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="/home/lw/RML63")
    args = parser.parse_args()
    os.environ["ROS_MASTER_URI"] = "http://127.0.0.1:11321"
    os.environ["ROS_HOSTNAME"] = "127.0.0.1"
    os.environ.pop("ROS_IP", None)
    import rosgraph
    import roslaunch
    import rospy
    import numpy as np
    from moveit_msgs.srv import GetStateValidity, GetStateValidityRequest
    from realman_cartesian import load_frozen_planner, JOINTS

    with open("/tmp/fixed_grasp_startup.lock", "a") as startup, open("/tmp/fixed_grasp_robot.lock", "a") as lease:
        fcntl.flock(startup, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if rosgraph.is_master_online():
            raise RuntimeError("private ROS master port already in use")
        uuid = roslaunch.rlutil.get_or_generate_uuid(None, False)
        roslaunch.configure_logging(uuid)
        launch = Path(args.project)/"src/rml63_tools_description/launch/moveit.launch"
        parent = roslaunch.parent.ROSLaunchParent(uuid, [(str(launch),
            ["allow_execution:=false", "use_rviz:=false"])], port=11321)
        try:
            parent.start()
            rospy.init_node("g20_model_check", disable_signals=True)
            rospy.wait_for_service("/check_state_validity", timeout=20.)
            if rospy.get_param("/move_group/allow_trajectory_execution", None) is not False:
                raise RuntimeError("planning-only mode was not established")
            service = rospy.ServiceProxy("/check_state_validity", GetStateValidity, persistent=True)

            def collision(q):
                request = GetStateValidityRequest()
                request.group_name = "arm"
                request.robot_state.is_diff = True
                request.robot_state.joint_state.name = JOINTS
                request.robot_state.joint_state.position = q
                response = service(request)
                return response.valid is True

            planner = load_frozen_planner(args.project, collision)
            desc = Path(args.project)/"src/rml63_tools_description"
            for param, file in (("/robot_description", desc/"urdf/fixed_runtime.urdf"),
                                ("/robot_description_semantic", desc/"config/rml63_with_gripper.srdf")):
                if rospy.get_param(param).strip() != file.read_text().strip():
                    raise RuntimeError("running collision model differs from frozen identity")
            # Recorded state, used solely for planning diagnostics. J6 has a fault;
            # this test deliberately cannot communicate with the physical arm.
            measured = (.005969026, 1.36027471, -3.06083626, .15901695, -.62981951, 0.)
            results = []
            for axis in range(6):
                for sign in (-1, 1):
                    twist = [0.]*6
                    twist[axis] = sign*(.01 if axis < 3 else .04)
                    began = time.monotonic()
                    try:
                        step = planner.step(measured, measured, twist, .02, began+.15)
                        results.append(dict(axis=axis, sign=sign, ok=True, scale=step.scale,
                            elapsed_s=step.elapsed_s,
                            max_joint_delta=float(np.max(abs(np.asarray(step.joints)-measured)))))
                    except (ValueError, TimeoutError) as exc:
                        results.append(dict(axis=axis, sign=sign, ok=False, reason=str(exc)))
            print("G20_MODEL_CHECK "+json.dumps(dict(no_robot_commands=True, results=results)), flush=True)
            return 0 if all(row["ok"] for row in results) else 1
        finally:
            parent.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
