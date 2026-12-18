"""Own an isolated, execution-disabled MoveIt instance and its calibrated IK.

No driver, trajectory execution, gripper startup or robot network client is
created. Imports ROS only when start() is called on the configured mini PC.
"""
import fcntl
import os
from pathlib import Path
import tempfile


class PlanningRuntime:
    def __init__(self, project="/home/lw/RML63"):
        self.project = Path(project)
        self.parent = None
        self.locks = []
        self.planner = None
        self.service = None
        self.gripper_envelope = None
        self.profile = None
        self._rendered = None

    def start(self):
        if self.parent or self.locks:
            raise RuntimeError("planning runtime already started")
        os.environ["ROS_MASTER_URI"] = "http://127.0.0.1:11321"
        os.environ["ROS_HOSTNAME"] = "127.0.0.1"
        os.environ.pop("ROS_IP", None)
        import rosgraph
        import roslaunch
        import rospy
        from moveit_msgs.srv import GetStateValidity, GetStateValidityRequest
        from realman_cartesian import load_frozen_planner, JOINTS
        from realman_gripper_geometry import load_attachment
        from realman_model_profile import configured_profile
        try:
            for path in ("/tmp/fixed_grasp_startup.lock", "/tmp/fixed_grasp_robot.lock"):
                lease = open(path, "a")
                self.locks.append(lease)
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if rosgraph.is_master_online():
                raise RuntimeError("private ROS master already in use")
            uuid = roslaunch.rlutil.get_or_generate_uuid(None, False)
            roslaunch.configure_logging(uuid)
            desc = self.project/"src/rml63_tools_description"
            self.profile = configured_profile()
            if self.profile is None:
                launch = desc/"launch/moveit.launch"
                arguments = ["allow_execution:=false", "use_rviz:=false"]
                expected_urdf = (desc/"urdf/fixed_runtime.urdf").read_text()
                expected_srdf = (desc/"config/rml63_with_gripper.srdf").read_text()
            else:
                self._rendered = tempfile.TemporaryDirectory(prefix="m20-arm-model-")
                rendered = Path(self._rendered.name)
                expected_urdf = self.profile.rendered_urdf()
                expected_srdf = (self.profile.root/"robot.srdf").read_text()
                (rendered/"robot.urdf").write_text(expected_urdf)
                (rendered/"robot.srdf").write_text(expected_srdf)
                launch = self.profile.root/"planning.launch"
                arguments = ["model_dir:="+str(rendered)]
            self.parent = roslaunch.parent.ROSLaunchParent(uuid, [(str(launch), arguments)], port=11321)
            self.parent.start()
            rospy.init_node("g20_arm_planning", disable_signals=True)
            rospy.wait_for_service("/check_state_validity", timeout=20.)
            if rospy.get_param("/move_group/allow_trajectory_execution", None) is not False:
                raise RuntimeError("MoveIt trajectory execution is not disabled")
            if rospy.get_param("/move_group/controller_list", None) != []:
                raise RuntimeError("unexpected MoveIt controllers")
            for param, expected in (("/robot_description", expected_urdf),
                                    ("/robot_description_semantic", expected_srdf)):
                if rospy.get_param(param).strip() != expected.strip():
                    raise RuntimeError("running collision model differs from frozen files")
            self.service = rospy.ServiceProxy("/check_state_validity", GetStateValidity, persistent=True)
            self.gripper_envelope = load_attachment(self.project) if self.profile is None else None

            def collision(q):
                if rospy.is_shutdown() or self.parent.pm.is_shutdown:
                    raise RuntimeError("planning runtime stopped")
                request = GetStateValidityRequest()
                request.group_name = "arm"
                request.robot_state.is_diff = True
                request.robot_state.joint_state.name = JOINTS
                request.robot_state.joint_state.position = q
                # Add full-opening geometry to this query only. Keep the frozen
                # URDF/ACM and inherited environment; never mutate global scene.
                if self.gripper_envelope is not None:
                    request.robot_state.attached_collision_objects = [self.gripper_envelope]
                return self.service(request).valid is True

            self.planner = load_frozen_planner(str(self.project), collision)
            return self.planner
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.service:
            self.service.close()
            self.service = None
        if self.parent:
            self.parent.shutdown()
            self.parent = None
        for lease in reversed(self.locks):
            lease.close()
        self.locks = []
        self.gripper_envelope = None
        if self._rendered:
            self._rendered.cleanup()
            self._rendered = None
