"""Conservative EG2 full-opening CAD boxes for read-only collision requests.

No publishers, robot sockets, model edits, or scene mutations. Each CAD link is
enclosed over the installed CAD linkage's full 0--0.82 rad range (66.2173385 mm
maximum opening). This is smaller than the hardware's nominal 70 mm travel.
Sampling is padded with a proved joint-chain displacement bound, so the intervals
between samples are included. Heavy geometry and ROS imports remain lazy.
"""
import importlib.util
import math
from pathlib import Path

MAX_MODEL_LINKAGE_ANGLE_RAD = .82
MAX_MODEL_OPENING_M = .0662173385106222
NOMINAL_FULL_OPENING_M = .070
# Exact floor is 945, not rounded 946: actpos 946 means 66.220 mm.
MAX_MODEL_POSITION = math.floor(MAX_MODEL_OPENING_M/NOMINAL_FULL_OPENING_M*1000)
SAMPLE_COUNT = 46
EXPECTED_LINKS = frozenset(["4C2_baselink"] + ["4C2_Link%d" % i for i in range(1, 7)])


def load_geometry(project):
    """Load the installed CAD helper without importing its robot/ROS backend."""
    import yaml
    root = Path(project).resolve()
    source = root/"src/usr/fixed_grasp/scripts/grasp_geometry.py"
    spec = importlib.util.spec_from_file_location("_g20_installed_gripper_cad", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    description = root/"src/rml63_tools_description"
    mount = yaml.safe_load((description/"config/measured_mount.yaml").read_text())["launch_defaults"]
    return module.GripperGeometry(description/"upstream/EG2-4C2.urdf",
        description/"meshes/eg2_4c2", mount["mount_xyz"], mount["mount_rpy"])


def displacement_bound(geometry, name, vertices):
    """Bound ||d(vertex position)/d(linkage angle)|| in metres/radian.

    For each revolute ancestor, its angular speed multiplier times a bound on
    downstream radius bounds its contribution. Translation lengths and vertex
    radii bound this distance for every possible downstream rotation. Summing
    ancestor contributions therefore remains valid for the coupled linkage.
    """
    import numpy as np
    radius = float(np.max(np.linalg.norm(vertices, axis=1)))
    bound = 0.
    visited = set()
    current = name
    while current != "4C2_baselink":
        if current in visited:
            raise ValueError("cycle in gripper CAD chain")
        visited.add(current)
        joint = geometry.parents[current]
        kind = joint.get("type")
        if kind not in ("fixed", "revolute", "continuous"):
            raise ValueError("unsupported gripper CAD joint: "+str(kind))
        if kind != "fixed":
            axis = np.fromstring(joint.find("axis").get("xyz"), sep=" ")
            mimic = joint.find("mimic")
            multiplier = float(mimic.get("multiplier", "1")) if mimic is not None else 1.
            if axis.shape != (3,) or not np.isfinite(axis).all() or not math.isfinite(multiplier):
                raise ValueError("invalid gripper CAD rotation")
            bound += abs(multiplier)*float(np.linalg.norm(axis))*radius
        origin = joint.find("origin")
        translation = np.fromstring(origin.get("xyz", "0 0 0"), sep=" ")
        if translation.shape != (3,) or not np.isfinite(translation).all():
            raise ValueError("invalid gripper CAD translation")
        radius += float(np.linalg.norm(translation))
        current = joint.find("parent").get("link")
    return bound


def build_boxes(geometry, max_width=None, samples=SAMPLE_COUNT):
    import numpy as np
    if type(samples) is not int or samples < 2:
        raise ValueError("invalid gripper envelope range or sample count")
    if set(geometry.meshes) != EXPECTED_LINKS:
        raise ValueError("expected the seven original EG2-4C2 CAD links")
    model_width = float(geometry.opening(MAX_MODEL_LINKAGE_ANGLE_RAD))
    if not math.isfinite(model_width) or abs(model_width-MAX_MODEL_OPENING_M) > 1e-9:
        raise ValueError("installed gripper CAD opening differs from validated model")
    # Validate the coupled endpoint angles against every original joint limit.
    for joint in geometry.parents.values():
        if joint.get("type") == "fixed":
            continue
        limit = joint.find("limit")
        mimic = joint.find("mimic")
        multiplier = float(mimic.get("multiplier", "1")) if mimic is not None else 1.
        offset = float(mimic.get("offset", "0")) if mimic is not None else 0.
        if joint.get("type") != "revolute" or limit is None:
            raise ValueError("expected bounded original gripper revolute joint")
        lower, upper = float(limit.get("lower")), float(limit.get("upper"))
        endpoints = (offset, offset+multiplier*MAX_MODEL_LINKAGE_ANGLE_RAD)
        if (not all(math.isfinite(v) for v in (lower, upper, *endpoints)) or
                min(endpoints) < lower-1e-12 or max(endpoints) > upper+1e-12):
            raise ValueError("gripper envelope exceeds original CAD joint limits")
    if max_width is None:
        max_width, end_angle = model_width, MAX_MODEL_LINKAGE_ANGLE_RAD
    else:
        if not math.isfinite(max_width) or not 0 < max_width <= model_width:
            raise ValueError("requested opening exceeds the installed CAD model")
        end_angle = float(geometry.at_width(max_width)["linkage_angle_rad"])
    if not math.isfinite(end_angle) or end_angle <= 0:
        raise ValueError("invalid maximum linkage angle")
    angles = np.linspace(0., end_angle, samples)
    half_spacing = end_angle/(samples-1)/2.
    boxes = []
    for name in sorted(geometry.meshes):
        vertices = np.asarray(geometry.meshes[name]["vertices"], dtype=float).reshape(-1, 3)
        if not vertices.size or not np.isfinite(vertices).all():
            raise ValueError("invalid gripper mesh: "+name)
        vertices = np.unique(vertices, axis=0)
        lower, upper = np.full(3, np.inf), np.full(3, -np.inf)
        for angle in angles:
            transform = np.asarray(geometry.link(name, float(angle)), float)
            if (transform.shape != (4, 4) or not np.isfinite(transform).all() or
                    not np.allclose(transform[3], [0, 0, 0, 1], atol=1e-9) or
                    not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=1e-7)):
                raise ValueError("invalid gripper link transform")
            positions = vertices @ transform[:3, :3].T + transform[:3, 3]
            lower = np.minimum(lower, positions.min(axis=0))
            upper = np.maximum(upper, positions.max(axis=0))
        derivative = displacement_bound(geometry, name, vertices)
        padding = derivative*half_spacing + 1e-8
        lower, upper = lower-padding, upper+padding
        boxes.append(dict(link=name, lower=lower.tolist(), upper=upper.tolist(),
            center=((lower+upper)/2.).tolist(), size=(upper-lower).tolist(),
            derivative_m_per_rad=derivative, padding_m=padding,
            max_width_m=max_width, max_angle_rad=end_angle))
    return boxes


def attachment_from_boxes(boxes):
    """Return an attached body for a GetStateValidity request, never publish it."""
    from geometry_msgs.msg import Pose
    from moveit_msgs.msg import AttachedCollisionObject, CollisionObject
    from shape_msgs.msg import SolidPrimitive
    if {box["link"] for box in boxes} != EXPECTED_LINKS or len(boxes) != 7:
        raise ValueError("incomplete gripper envelope")
    attachment = AttachedCollisionObject()
    attachment.link_name = "link6"
    attachment.touch_links = ["link6", "fixed_plate_link"] + sorted(EXPECTED_LINKS)
    attachment.object.header.frame_id = "link6"
    attachment.object.id = "g20_gripper_full_opening_envelope"
    attachment.object.operation = CollisionObject.ADD
    for box in boxes:
        pose = Pose()
        pose.position.x, pose.position.y, pose.position.z = box["center"]
        pose.orientation.w = 1.
        attachment.object.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX, dimensions=box["size"]))
        attachment.object.primitive_poses.append(pose)
    return attachment


def load_attachment(project):
    return attachment_from_boxes(build_boxes(load_geometry(project)))
