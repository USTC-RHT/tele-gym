"""Measured EG2 linkage display and operator-selected aperture presets."""
from functools import partial
import threading

import numpy as np
import rospy
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from sensor_msgs.msg import JointState
from visualization_msgs.msg import InteractiveMarker, InteractiveMarkerControl, Marker

from backend import Gripper, geometry


def measured_width_mm(state):
    position = state.get('actpos')
    if (state.get('status') != 1 or state.get('enable') != 1 or state.get('error') != 0
            or type(position) not in (float, int) or not 0 <= position <= 1000):
        raise ValueError('invalid gripper position feedback')
    return 70.0 * position / 1000.0


class RvizGripper:
    def __init__(self, owner, config, allow_execution):
        self.owner = owner
        self.allow_execution = allow_execution
        self.io = Gripper(config, self.check_running)
        cad = geometry(config)
        self.angles = np.linspace(0.0, 0.82, 101)
        self.widths = [1000 * cad.opening(angle) for angle in self.angles]
        if not np.all(np.diff(self.widths) > 0):
            raise ValueError('EG2 CAD opening must increase with linkage angle')
        self.states = rospy.Publisher('/rml63/model_joint_states', JointState, queue_size=1)
        self.markers = InteractiveMarkerServer('/rml63/gripper_control')
        self.menu = MenuHandler()
        self.marker = InteractiveMarker()
        self.marker.header.frame_id = '4C2_baselink'
        self.marker.name = 'eg2_aperture'
        self.marker.scale = 0.065
        self.marker.pose.orientation.w = 1.0
        self.marker.pose.position.y = 0.095
        self.marker.pose.position.z = 0.07
        control = InteractiveMarkerControl()
        control.name = 'width'
        control.always_visible = True
        control.interaction_mode = InteractiveMarkerControl.MENU
        sphere = Marker(type=Marker.SPHERE)
        sphere.pose.orientation.w = 1.0
        sphere.scale.x = sphere.scale.y = sphere.scale.z = 0.035
        sphere.color.r, sphere.color.g, sphere.color.b, sphere.color.a = 0.0, 0.85, 0.85, 1.0
        control.markers.append(sphere)
        self.marker.controls.append(control)
        if allow_execution and not owner.m20_enabled:
            for width in (0, 20, 35, 50, 70):
                self.menu.insert('Set real gripper to %d mm' % width,
                                 callback=partial(self.select_width, width))
        self.status = ''
        self.set_display('EG2: waiting for feedback')
        self.timer = rospy.Timer(rospy.Duration(0.25), self.poll)

    @staticmethod
    def check_running():
        if rospy.is_shutdown():
            raise RuntimeError('ROS shutting down')

    def set_display(self, text):
        if text != self.marker.description:
            self.marker.description = text
            self.markers.insert(self.marker)
            self.menu.apply(self.markers, self.marker.name)
            self.markers.applyChanges()

    def poll(self, _event):
        try:
            width = measured_width_mm(self.io.query('get_gripper_state'))
            # The linkage model ends at ~66.2 mm; retain true encoder width in the label.
            angle = float(np.interp(width, self.widths, self.angles))
            msg = JointState()
            msg.header.stamp = rospy.Time.now()
            msg.name = ['4C2_Joint1']
            msg.position = [angle]
            self.states.publish(msg)
            text = 'EG2 %.1f mm' % width
        except Exception as error:
            rospy.logwarn_throttle(5, 'Gripper feedback unavailable: %s' % error)
            text = 'EG2: feedback unavailable'
        self.set_display(text + (' | ' + self.status if self.status else ''))

    def select_width(self, width, _feedback):
        with self.owner.lock:
            if (not self.allow_execution or self.owner.m20_enabled or self.owner.needs_recovery
                    or self.owner.active is not None or self.owner.manual_gripper_busy):
                self.status = 'Manual control unavailable'
                return
            self.owner.manual_gripper_busy = True
            self.status = 'Setting %d mm' % width
        threading.Thread(target=self.move, args=(width,), daemon=True).start()

    def move(self, width):
        try:
            state = self.io.query('get_gripper_state')
            measured_width_mm(state)
            if state.get('mode') not in (1, 2, 3) or not abs(state.get('current_force', float('inf'))) < 50:
                raise RuntimeError('gripper loaded or moving')
            self.io.open(width / 1000.0)
            self.status = ''
        except Exception as error:
            self.status = 'Command failed: see ROS log'
            rospy.logwarn('RViz gripper request for %s mm failed: %s', width, error)
        finally:
            with self.owner.lock:
                self.owner.manual_gripper_busy = False
