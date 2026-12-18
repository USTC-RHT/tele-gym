"""Explicit replacement-arm identity, geometry and flange control point.

Files are hash-checked. This profile is arm-only: an unknown replacement gripper
is not represented by the former EG2 or wrist-camera collision geometry.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sys
import xml.etree.ElementTree as ET


def configured_profile():
    value = os.environ.get('M20_ARM_MODEL_PROFILE')
    return ModelProfile(value) if value else None


class ModelProfile:
    def __init__(self, path):
        self.root = Path(path).expanduser().resolve()
        self.data = json.loads((self.root/'manifest.json').read_text())
        m = self.data
        if (m.get('schema') != 1 or m.get('product') != 'RML63III-6FB' or
                m.get('base_frame') != 'rml_base_link' or m.get('flange_frame') != 'link6' or
                m.get('joint_offsets_deg') != [0]*6 or
                m.get('flange_tcp') != [[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]] or
                m.get('gripper', {}).get('collision_geometry') != 'unknown'):
            raise ValueError('unsupported replacement-arm profile')
        gripper = m.get('gripper', {})
        if gripper.get('available') is True:
            if (gripper.get('model') != 'EG2-4C2' or
                    gripper.get('interface') != 'realman_native_rs485' or
                    gripper.get('action_precheck') != 'arm_only' or
                    gripper.get('mount_transform') is not None):
                raise ValueError('unsupported replacement gripper configuration')
        elif gripper.get('available') is not False or gripper.get('model') is not None:
            raise ValueError('invalid disabled replacement gripper configuration')
        files = m.get('files', {})
        if not {'robot.urdf','robot.srdf','planning.launch'}.issubset(files):
            raise ValueError('incomplete replacement-arm profile')
        for relative, digest in files.items():
            file = (self.root/relative).resolve()
            if self.root not in file.parents or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError('replacement model file mismatch: '+relative)
        xml = ET.fromstring((self.root/'robot.urdf').read_text())
        movable = [j for j in xml.findall('joint') if j.get('type') != 'fixed']
        if sorted(j.get('name') for j in movable) != ['joint%d'%i for i in range(1,7)]:
            raise ValueError('expected six replacement arm joints')
        limits = m.get('controller_joint_limits_mdeg', {})
        low, high = limits.get('lower'), limits.get('upper')
        if (not isinstance(low,list) or not isinstance(high,list) or len(low)!=6 or len(high)!=6 or
                any(type(a) is not int or type(b) is not int or a>=b for a,b in zip(low,high))):
            raise ValueError('invalid replacement controller limits')
        for j in movable:
            i = int(j.get('name')[5:])-1
            limit = j.find('limit')
            if (limit is None or not all(math.isfinite(float(limit.get(k))) for k in ('lower','upper','velocity')) or
                    float(limit.get('lower')) < math.radians(low[i]/1000)-1e-10 or
                    float(limit.get('upper')) > math.radians(high[i]/1000)+1e-10):
                raise ValueError('model limits exceed recorded controller limits')
        for mesh in xml.iter('mesh'):
            relative = mesh.get('filename')
            if relative not in files or not relative.startswith('meshes/'):
                raise ValueError('unfrozen replacement collision mesh')
        self.xml = xml

    def rendered_urdf(self):
        xml = ET.fromstring((self.root/'robot.urdf').read_text())
        for mesh in xml.iter('mesh'):
            mesh.set('filename', (self.root/mesh.get('filename')).as_uri())
        return ET.tostring(xml, encoding='unicode')

    def verify_replies(self, replies, fk=None):
        if replies['get_arm_software_info'].get('Product_version') != self.data['product']:
            raise ValueError('connected arm differs from selected model')
        for command, key, expected in (
                ('get_joint_min_pos','min_pos','lower'),('get_joint_max_pos','max_pos','upper')):
            if replies[command].get(key) != self.data['controller_joint_limits_mdeg'][expected]:
                raise ValueError('controller joint limits changed; review replacement profile')
        tool, work = replies['get_current_tool_frame'], replies['get_current_work_frame']
        if (tool.get('tool_name') != 'Arm_Tip' or tool.get('pose') != [0]*6 or
                work.get('frame_name') != 'World' or work.get('pose') != [0]*6):
            raise ValueError('replacement profile requires the verified Arm_Tip / World frames')
        state = replies['get_current_arm_state'].get('arm_state', {})
        q, pose = state.get('joint'), state.get('pose')
        if (not isinstance(q,list) or len(q)!=6 or not isinstance(pose,list) or len(pose)!=6 or
                any(type(v) is not int for v in q+pose)):
            raise ValueError('invalid controller model reference state')
        if fk is not None:
            import numpy as np
            from scipy.spatial.transform import Rotation
            actual = fk(np.radians(np.asarray(q)/1000))
            expected = Rotation.from_euler('xyz', np.asarray(pose[3:])/1000)
            make = getattr(Rotation,'from_matrix',None) or Rotation.from_dcm
            delta = expected.inv()*make(actual[:3,:3])
            pos_error = float(np.linalg.norm(actual[:3,3]-np.asarray(pose[:3])/1e6))
            rot_error = float(np.linalg.norm(delta.as_rotvec()))
            # Protocol pose quantization is 1 um / 1 mrad. These are identity
            # cross-check tolerances, not claimed absolute robot accuracy.
            if pos_error > .002 or rot_error > math.radians(.5):
                raise ValueError('replacement FK disagrees with current controller pose')
            return dict(position_error_m=pos_error, rotation_error_rad=rot_error)
        return {}

    def verify_device(self, bind, peer, fk):
        commands = ['get_arm_software_info','get_current_tool_frame','get_current_work_frame',
                    'get_joint_min_pos','get_joint_max_pos','get_current_arm_state']
        replies = {}
        with socket.socket() as connection:
            connection.settimeout(3.)
            connection.bind((bind,0)); connection.connect((peer,8080))
            with connection.makefile('rb') as reader:
                for command in commands:
                    connection.sendall((json.dumps({'command':command})+'\r\n').encode())
                    raw = reader.readline(16385)
                    if len(raw)>16384 or not raw.endswith(b'\n'):
                        raise ValueError('invalid replacement identity response')
                    replies[command] = json.loads(raw)
        result = self.verify_replies(replies, fk)
        print(json.dumps(dict(event='arm_model_verified', product=self.data['product'],
                             control_point='flange', gripper_geometry='unknown',
                             gripper_model=self.data['gripper'].get('model'), **result)),flush=True)


def load_profile_planner(project, profile, collision_check, clock):
    import numpy as np
    from realman_cartesian import CartesianPlanner, JOINTS
    # Reuse the already installed, tested generic KDL solver. No calibration,
    # taught points, camera extrinsics or former tool transform are loaded.
    sys.path.insert(0,str(Path(project)/'src/usr/fixed_grasp/scripts'))
    from kinematics_chain import RobotChain
    from fast_ik import CalibratedIK
    chain = RobotChain(profile.rendered_urdf(), profile.data['base_frame'], profile.data['flange_frame'])
    nodes = {j.get('name'):j for j in profile.xml.findall('joint')}
    limits = [nodes[name].find('limit') for name in JOINTS]
    bounds = [[float(j.get('lower')),float(j.get('upper'))] for j in limits]
    speeds = [float(j.get('velocity')) for j in limits]
    ik = CalibratedIK(chain, np.zeros(6), bounds)
    planner = CartesianPlanner(ik, profile.data['flange_tcp'], collision_check, speeds, clock)
    planner.model_profile = profile
    planner.verify_device_identity = lambda bind,peer: profile.verify_device(bind,peer,ik.fk)
    return planner
