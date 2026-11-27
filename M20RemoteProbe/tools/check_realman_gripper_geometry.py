"""Explicit mini PC CAD proof and read-only MoveIt queries; no robot commands."""
import copy
import json
import math
import os
import time
import numpy as np

from realman_gripper_geometry import (load_geometry, build_boxes, attachment_from_boxes,
    MAX_MODEL_POSITION, MAX_MODEL_OPENING_M)


def main(max_width=None, joint_millidegrees=None):
    geometry = load_geometry("/home/lw/RML63")
    began = time.monotonic()
    boxes = build_boxes(geometry) if max_width is None else build_boxes(geometry, max_width)
    max_angle = boxes[0]["max_angle_rad"]
    smallest_margin = math.inf
    for box in boxes:
        vertices = np.unique(geometry.meshes[box["link"]]["vertices"].reshape(-1, 3), axis=0)
        lo, hi = np.asarray(box["lower"]), np.asarray(box["upper"])
        # Independent dense points include interval interiors (not just builder samples).
        for angle in np.linspace(0., max_angle, 451):
            transform = geometry.link(box["link"], float(angle))
            positions = vertices @ transform[:3, :3].T + transform[:3, 3]
            margin = float(min(np.min(positions-lo), np.min(hi-positions)))
            smallest_margin = min(smallest_margin, margin)
            assert margin >= -1e-10, (box["link"], float(angle), margin)
    geometry_seconds = time.monotonic()-began
    attachment = attachment_from_boxes(boxes)
    assert set(attachment.touch_links) == {"link6", "fixed_plate_link", *geometry.meshes}
    os.environ["ROS_MASTER_URI"] = "http://127.0.0.1:11321"
    os.environ["ROS_HOSTNAME"] = "127.0.0.1"
    import rospy
    from moveit_msgs.srv import GetStateValidity, GetStateValidityRequest, GetPlanningScene, GetPlanningSceneRequest
    from moveit_msgs.msg import PlanningSceneComponents
    from realman_cartesian import load_frozen_planner, JOINTS
    rospy.init_node("g20_gripper_envelope_readonly_check", anonymous=True, disable_signals=True)
    assert rospy.get_param("/move_group/allow_trajectory_execution") is False
    service = rospy.ServiceProxy("/check_state_validity", GetStateValidity, persistent=True)
    scenes = rospy.ServiceProxy("/get_planning_scene", GetPlanningScene)
    def scene_ids():
        request = GetPlanningSceneRequest()
        request.components.components = PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        return sorted(a.object.id for a in scenes(request).scene.robot_state.attached_collision_objects)
    before_ids = scene_ids()
    def check(q, tool=None):
        request = GetStateValidityRequest()
        request.group_name = "arm"
        request.robot_state.is_diff = True
        request.robot_state.joint_state.name = JOINTS
        request.robot_state.joint_state.position = q
        if tool is not None:
            request.robot_state.attached_collision_objects = [tool]
        return service(request)
    planner = load_frozen_planner("/home/lw/RML63", lambda q: check(q, attachment).valid is True)
    # Caller supplies a separate read-only get_current_arm_state sample.
    if joint_millidegrees is None:
        raise ValueError("current six-joint millidegree feedback required")
    measured = np.radians(np.asarray(joint_millidegrees)/1000.)
    assert measured.shape == (6,) and np.isfinite(measured).all()
    checks = []
    for label, q in (("measured", measured), ("calibrated", measured+planner.ik.offsets)):
        for variant, tool in (("original", None), ("full_opening_envelope", attachment)):
            t = time.monotonic()
            response = check(q, tool)
            checks.append(dict(pose=label, variant=variant, valid=response.valid,
                elapsed_ms=(time.monotonic()-t)*1000,
                contacts=[(c.contact_body_1, c.contact_body_2) for c in response.contacts]))
    # Negative control proves query-local attachment participates in collision checks.
    giant = copy.deepcopy(attachment)
    giant.object.primitives = giant.object.primitives[:1]
    giant.object.primitive_poses = giant.object.primitive_poses[:1]
    giant.object.primitives[0].dimensions = [10., 10., 10.]
    giant.object.primitive_poses[0].position.x = 0.
    giant.object.primitive_poses[0].position.y = 0.
    giant.object.primitive_poses[0].position.z = 0.
    response = check(measured, giant)
    assert not response.valid, "query-local attached geometry was ignored"
    assert scene_ids() == before_ids, "read-only queries modified scene attachments"
    sweep = None
    try:
        sweep = planner.check_gripper_sweep(measured, time.monotonic()+.06)
    except Exception as exc:
        sweep = {"error": type(exc).__name__, "detail": str(exc)}
    result = dict(no_robot_commands=True, max_width_m=boxes[0]["max_width_m"], box_count=len(boxes),
        max_model_opening_m=MAX_MODEL_OPENING_M, max_model_position=MAX_MODEL_POSITION,
        joint_millidegrees=list(joint_millidegrees),
        dense_sample_count=451, smallest_containment_margin_m=smallest_margin,
        geometry_seconds=geometry_seconds, boxes=boxes, checks=checks,
        giant_attachment_rejected=True, scene_ids_unchanged=before_ids,
        check_gripper_sweep=sweep)
    print(json.dumps(result, indent=2), flush=True)
    assert all(item["valid"] for item in checks), "current pose collision; inspect contacts above"
    assert sweep is True, "gripper sweep check failed; inspect result above"


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--joint-millidegrees", type=int, nargs=6, required=True)
    parser.add_argument("--max-width", type=float)
    args = parser.parse_args()
    main(args.max_width, args.joint_millidegrees)
