"""Optional controller-follow wire/identity/recording tests; no device IO."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import m20_record_events as events
import realman_speed as speed

FIRMWARE = dict(command='arm_software_info', Product_version='RML63III-6FB',
                ctrl_info=dict(version='V1.7.5'), plan_info=dict(version='V1.7.5'))


class WireTests(unittest.TestCase):
    def run_mode(self, mode, code, profile='slow'):
        env=dict(os.environ,M20_ARM_SPEED_PROFILE=profile,PYTHONDONTWRITEBYTECODE='1')
        env.pop('M20_ARM_STREAM_COMMAND',None)
        if mode is not None:env['M20_ARM_STREAM_COMMAND']=mode
        return subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).resolve().parent,
                              env=env,capture_output=True,text=True,timeout=20)

    def test_default_and_explicit_legacy_wire_are_byte_identical(self):
        code='''
import math
from realman_state import joint_frame
expected=b'{"command":"movej_canfd","joint":[100,100,100,100,100,100],"follow":false,"trajectory_mode":0,"radio":0}\\r\\n'
assert joint_frame([math.radians(.1)]*6,[0.]*6,[0.]*6,.02)==expected
'''
        for mode in (None,'movej_canfd'):
            r=self.run_mode(mode,code);self.assertEqual(r.returncode,0,r.stderr)

    def test_follow_wire_has_exactly_command_and_quantized_joint(self):
        r=self.run_mode('movej_follow','''
import math,json
from realman_state import joint_frame
frame=joint_frame([math.radians(.1)]*6,[0.]*6,[0.]*6,.02)
assert frame==b'{"command":"movej_follow","joint":[100,100,100,100,100,100]}\\r\\n'
assert set(json.loads(frame))=={'command','joint'}
''');self.assertEqual(r.returncode,0,r.stderr)

    def test_follow_keeps_speed_lead_quantization_and_interval_guards(self):
        code='''
import math
from realman_state import joint_frame
from realman_speed import SPEED
from realman_tracking import TARGET_LEAD
def reject(target,measured,previous,dt):
 try:joint_frame(target,measured,previous,dt)
 except ValueError:pass
 else:raise AssertionError('motion guard removed')
zero=[0.]*6
for dt in (0.,-.01,.051,float('nan'),float('inf')):reject(zero,zero,zero,dt)
for value in (float('nan'),float('inf'),2*math.pi+.01):reject([value]*6,zero,zero,.02)
reject([0.]*5,zero,zero,.02)
reject([TARGET_LEAD+.001]*6,zero,[TARGET_LEAD+.001]*6,.02)
reject([SPEED.joint*.02+.001]*6,zero,zero,.02)
# Preserve rounding at the boundary: a requested target inside the limit can
# encode outside it and must still be rejected.
if SPEED.name=='slow':reject([.003]*6,zero,zero,.02)
step=math.floor(math.degrees(min(SPEED.joint*.02,TARGET_LEAD)) *1000)/1000
joint_frame([math.radians(step)]*6,zero,zero,.02)
'''
        for profile in ('slow','device'):
            r=self.run_mode('movej_follow',code,profile);self.assertEqual(r.returncode,0,r.stderr)

    def test_invalid_startup_modes_fail_closed(self):
        for mode in ('','MOVEJ_FOLLOW','movep_canfd','movev_canfd','movej','movej_follow '):
            r=self.run_mode(mode,'import realman_speed')
            self.assertNotEqual(r.returncode,0,mode)
            self.assertIn('M20_ARM_STREAM_COMMAND',r.stderr)

    def test_environment_change_does_not_switch_running_process(self):
        r=self.run_mode(None,'''import os,json
from realman_speed import STREAM_COMMAND
from realman_state import joint_frame
os.environ['M20_ARM_STREAM_COMMAND']='movej_follow'
assert STREAM_COMMAND=='movej_canfd'
assert json.loads(joint_frame([0.]*6,[0.]*6,[0.]*6,.02))['command']=='movej_canfd'
''');self.assertEqual(r.returncode,0,r.stderr)


class FirmwareTests(unittest.TestCase):
    def test_exact_reviewed_product_and_both_versions_required(self):
        self.assertEqual(speed.validate_stream_firmware(FIRMWARE)['controller_version'],'V1.7.5')
        for key,value in (('Product_version','RML63-BI'),('Product_version','RML63III-B'),
                          ('ctrl_info',None),('plan_info',{}),
                          ('ctrl_info',dict(version='V1.7.4')),('plan_info',dict(version='V1.7.6')),
                          ('ctrl_info',dict(version='1.7.5'))):
            bad=copy.deepcopy(FIRMWARE);bad[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                speed.validate_stream_firmware(bad)
        for bad in (None,[],{},'V1.7.5'):
            with self.assertRaises(ValueError):speed.validate_stream_firmware(bad)

    def query(self, raw):
        calls=[]
        class Socket:
            def __enter__(self):return self
            def __exit__(self,*args):calls.append(('close',))
            def settimeout(self,value):calls.append(('timeout',value))
            def bind(self,value):calls.append(('bind',value))
            def connect(self,value):calls.append(('connect',value))
            def sendall(self,value):calls.append(('send',value))
            def makefile(self,mode):return io.BytesIO(raw)
        with patch.object(speed,'STREAM_COMMAND','movej_follow'), \
             patch.object(speed.socket,'socket',return_value=Socket()), \
             patch('builtins.print'):
            result=speed.verify_stream_firmware('192.168.5.10','192.168.5.18')
        return result,calls

    def test_follow_verification_issues_only_software_info_read(self):
        result,calls=self.query((json.dumps(FIRMWARE)+'\r\n').encode())
        self.assertEqual(result['stream_command'],'movej_follow')
        self.assertEqual([v[1] for v in calls if v[0]=='send'],[b'{"command":"get_arm_software_info"}\r\n'])
        self.assertIn(('bind',('192.168.5.10',0)),calls)
        self.assertIn(('connect',('192.168.5.18',8080)),calls)

    def test_default_verification_does_not_create_connection(self):
        with patch.object(speed,'STREAM_COMMAND','movej_canfd'), \
             patch.object(speed.socket,'socket',side_effect=AssertionError('legacy extra query')):
            self.assertIsNone(speed.verify_stream_firmware('unused','unused'))

    def test_malformed_wrong_command_and_mismatched_firmware_are_rejected(self):
        wrong=copy.deepcopy(FIRMWARE);wrong['command']='set_arm_stop'
        old=copy.deepcopy(FIRMWARE);old['plan_info']['version']='V1.7.4'
        for raw in (b'[]\n',b'not-json\n',b'{}',b'x'*4097+b'\n',
                    (json.dumps(wrong)+'\n').encode(),(json.dumps(old)+'\n').encode()):
            with self.assertRaises(ValueError):self.query(raw)


class RecordingTests(unittest.TestCase):
    def wire(self,payload,ok=True):
        outlet=events.Outlet('/unused/mock.sock');seen=[]
        class Socket:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def settimeout(self,*args):pass
            def sendto(self,blob,path):seen.append(json.loads(blob));outlet.stopped.set()
        outlet.offer('arm_wire',dict(wire=json.dumps(payload).encode(),ok=ok,generation=4))
        with patch.object(events.socket,'AF_UNIX',1,create=True), \
             patch.object(events.socket,'socket',return_value=Socket()):outlet.run()
        return seen[0]

    def test_both_motion_types_keep_joint_and_true_command_type(self):
        for command in ('movej_canfd','movej_follow'):
            result=self.wire(dict(command=command,joint=[1,2,3,4,5,6]))
            self.assertEqual(result['kind'],'arm_sent')
            self.assertEqual(result['data']['command_type'],command)
            self.assertEqual(result['data']['joint_mdeg'],[1,2,3,4,5,6])
            self.assertEqual(result['data']['generation'],4)

    def test_stop_and_failed_motion_keep_correct_classification(self):
        result=self.wire(dict(command='set_arm_stop'))
        self.assertEqual(result['kind'],'arm_stop')
        self.assertEqual(result['data']['command_type'],'set_arm_stop')
        for command in ('movej_canfd','movej_follow'):
            result=self.wire(dict(command=command,joint=[0]*6),False)
            self.assertEqual(result['kind'],'arm_failed')
            self.assertEqual(result['data']['command_type'],command)

    def test_unknown_motion_is_dropped_instead_of_mislabelled_stop(self):
        for command in ('movej','movev_canfd','movep_canfd','unknown'):
            result=self.wire(dict(command=command,joint=[0]*6))
            self.assertEqual(result['kind'],'heartbeat')
            self.assertGreaterEqual(result['dropped'],1)


if __name__=='__main__':unittest.main()
