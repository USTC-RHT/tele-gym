"""Production v2 over a local socketpair; simulated feedback/output, no devices."""
import contextlib
import json
import socket
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

if sys.platform == 'win32':
    sys.modules.setdefault('fcntl',types.SimpleNamespace(LOCK_EX=2,LOCK_NB=4,flock=lambda *a:None))
    sys.modules.setdefault('termios',types.SimpleNamespace())

import m20_posture_service as service
from m20_dual_control import DualController, PreviewArmBackend, TOUCH_CAPABILITY
from test_m20_posture_service import fresh


TOKEN='a'*64


class FeedbackDual(DualController):
    """Supply fake AOS reports at each status tick, retaining production dispatch."""
    def status(self,now):
        fresh(self.dog,now,17,.55)
        self.dog.connected=self.dog.trial_worker_ready=True
        self.dog.check.reports[6][1]['BasicStatus'].update(Gait=4097,ControlUsageMode=0)
        self.tick(now)
        return super().status(now)


class TouchServiceTransportTests(unittest.TestCase):
    @contextlib.contextmanager
    def connection(self):
        server,client=socket.socketpair()
        self.c=FeedbackDual(service.Controller(True,False,True),PreviewArmBackend())
        self.errors=[]
        self.inbound=b''
        stop=threading.Event()
        def run():
            try:
                service.serve_connection(server,self.c,TOKEN,stop)
            except Exception as exc:
                self.errors.append(exc)
            finally:
                server.close()
        with contextlib.ExitStack() as stack:
            if sys.platform=='win32':
                # TIOCOUTQ is Linux-only; only this kernel queue introspection
                # is replaced. Actual framing/handshake/socket I/O stays live.
                stack.enter_context(patch.object(service,'status_in_flight',return_value=False))
            thread=threading.Thread(target=run,daemon=True)
            client.settimeout(1.)
            thread.start()
            try:
                yield client
            finally:
                stop.set()
                client.close()
                thread.join(1.)
                self.assertFalse(thread.is_alive())

    def send(self,client,packet):
        client.sendall(json.dumps(packet).encode()+b'\n')

    def read_until(self,client,predicate):
        deadline=time.monotonic()+1.
        while time.monotonic()<deadline:
            data=client.recv(65536)
            if not data:
                self.fail('service closed before expected status')
            self.inbound+=data
            while b'\n' in self.inbound:
                line,self.inbound=self.inbound.split(b'\n',1)
                reply=json.loads(line)
                if predicate(reply):
                    return reply
        self.fail('expected status not received')

    def input(self,status,request=None):
        dual=status['dual']
        return dict(type='m20_posture_input_v1',session=status['session'],ticket=status['ticket'],
            valid=True,sample_age_ms=0,axes=[0.]*4,pressed=[],mode=dual['mode'],
            mode_epoch=dual['mode_epoch'],request=request)

    def test_v2_handshake_touch_selection_new_epoch_and_disconnect_stop(self):
        with self.connection() as client:
            self.send(client,dict(type='m20_posture_hello_v1',token=TOKEN,control_protocol=TOUCH_CAPABILITY))
            status=self.read_until(client,lambda s:bool(s.get('session')))
            self.assertEqual(status['dual']['protocol'],TOUCH_CAPABILITY)
            self.assertEqual(status['dual']['mode_switch_policy'],'touch-v1')
            self.assertFalse(status['dual']['control_enabled'])
            request=dict(id=1,action='select-arm',mode=status['dual']['mode'],mode_epoch=status['dual']['mode_epoch'])
            self.send(client,self.input(status,request))
            selected=self.read_until(client,lambda s:s['dual']['pending_mode']=='ARM')
            self.assertGreater(selected['dual']['mode_epoch'],status['dual']['mode_epoch'])
            self.assertEqual(selected['request_id'],1)
            self.assertEqual(selected['action'],'select-arm')
            self.send(client,self.input(selected))
            active=self.read_until(client,lambda s:s['dual']['control_enabled'])
            self.assertEqual(active['dual']['mode'],'ARM')
            self.assertIsNone(active['dual']['pending_mode'])
            self.assertFalse(any(self.c.backend.twist))
            # Mirror the real App: STOP stays available when the SDK sample is
            # absent, and may carry the mode epoch preceding the latest ACK.
            stop_request=dict(id=2,action='teleop-stop',mode=None,mode_epoch=active['dual']['mode_epoch']-1)
            stop_packet=self.input(active,stop_request)
            stop_packet.update(valid=False,sample_age_ms=None,axes=None,mode_epoch=stop_request['mode_epoch'])
            self.send(client,stop_packet)
            stopped=self.read_until(client,lambda s:s.get('request_id')==2)
            self.assertEqual(stopped['phase'],'STABLE')
            self.assertFalse(stopped['dual']['control_enabled'])
            self.assertIsNone(stopped['dual']['pending_mode'])
            self.send(client,self.input(stopped))
            idle=self.read_until(client,lambda s:s['input_fresh'])
            self.assertFalse(idle['dual']['control_enabled'])
        self.assertFalse(self.c._active())
        self.assertFalse(any(self.c.backend.twist))
        self.assertFalse(self.errors)

    def test_legacy_and_absent_capability_rejected_before_attach(self):
        for capability in ('m20-realman-dual-v1',None):
            with self.subTest(capability=capability):
                with self.connection() as client:
                    hello=dict(type='m20_posture_hello_v1',token=TOKEN)
                    if capability is not None:
                        hello['control_protocol']=capability
                    self.send(client,hello)
                    self.assertEqual(client.recv(4096),b'')
                self.assertIsNone(self.c.session)
                self.assertEqual(len(self.errors),1)
                self.assertIsInstance(self.errors[0],ValueError)
                self.assertFalse(any(self.c.backend.twist))


if __name__=='__main__':
    unittest.main()
