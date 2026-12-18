"""Preserve explicit stow actions without mislabelling them as STOP or streaming."""
import json
import unittest
from unittest.mock import Mock,patch
import m20_record_events as events


class StowEventTests(unittest.TestCase):
    def wire(self,kind,command,ok=True):
        outlet=events.Outlet('/unused/mock.sock');seen=[]
        class Socket:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def settimeout(self,*args):pass
            def sendto(self,blob,path):seen.append(json.loads(blob));outlet.stopped.set()
        outlet.offer(kind,dict(wire=json.dumps(command).encode(),ok=ok,config_id='test',segment=4))
        with patch.object(events.socket,'AF_UNIX',1,create=True), \
             patch.object(events.socket,'socket',return_value=Socket()):outlet.run()
        return seen[0]

    def test_stow_motion_keeps_target_speed_and_identity(self):
        e=self.wire('arm_stow_wire',dict(command='movej',joint=[1,2,3,4,5,6],v=3,trajectory_connect=0))
        self.assertEqual(e['kind'],'arm_stow_sent')
        self.assertEqual(e['data']['joint_mdeg'],[1,2,3,4,5,6])
        self.assertEqual(e['data']['command_type'],'movej')
        self.assertEqual(e['data']['speed_percent'],3)
        self.assertEqual(e['data']['config_id'],'test')
        self.assertGreater(e['t_ns'],0)

    def test_failed_stow_write_is_never_recorded_as_sent(self):
        e=self.wire('arm_stow_wire',dict(command='movej',joint=[0]*6,v=3,trajectory_connect=0),False)
        self.assertEqual(e['kind'],'arm_stow_failed')

    def test_original_stop_and_stream_are_unchanged(self):
        self.assertEqual(self.wire('arm_wire',dict(command='set_arm_stop'))['kind'],'arm_stop')
        self.assertEqual(self.wire('arm_wire',dict(command='movej_canfd',joint=[0]*6))['kind'],'arm_sent')

    def test_touch_request_is_retained_without_envelope_secrets(self):
        sink=Mock()
        with patch.object(events,'_sink',sink):
            events.input_event(dict(axes=[0]*4,pressed=[],valid=True,
                request=dict(action='arm-stow',token='secret'),token='secret'))
        kind,data=sink.offer.call_args.args
        self.assertEqual(kind,'input');self.assertEqual(data['request'],'arm-stow')
        self.assertNotIn('secret',json.dumps(data))


if __name__=='__main__':unittest.main()
