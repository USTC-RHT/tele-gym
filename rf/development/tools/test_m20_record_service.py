from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from m20_record_service import (GIB, NS, STREAMS, MODEL_FILES, DispatchCadence, Handler, NotReady,
                                Recorder, Server, event_loop, installed_hashes, read_json, telemetry_socket)


class FakeCameras:
    def __init__(self):
        self.active = None

    def record(self, episode):
        self.active = episode

    def preview(self, stream):
        return b'image'


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base/'records'
        self.project = base/'project'
        for name in MODEL_FILES:
            dest = self.project/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text('frozen '+name)
        self.fk = base/'fk.json'
        hashes = {k:hashlib.sha256((self.project/k).read_bytes()).hexdigest() for k in MODEL_FILES}
        self.fk.write_text(json.dumps(dict(source_hashes=hashes)))
        self.space = 20*GIB
        self.now = 100*NS
        self.cameras = FakeCameras()
        self.rec = self.new_recorder()
        self.seq = 0
        self.id = str(uuid.uuid4())
        self.request = dict(id=self.id, task='把瓶子放入盒子', debug=False)
        self.refs = dict(head='A', wrist='B', depth='B')
        self.frame_seq = {s:0 for s in STREAMS}

    def tearDown(self):
        self.rec.fail('test teardown')

    def new_recorder(self):
        return Recorder(self.root, self.cameras, self.project, self.fk, clock=lambda: self.now,
                        disk_free=lambda p: self.space)

    def send(self, kind, **fields):
        if kind == 'input':
            fields.setdefault('axes', [0.] * 4)
            fields.setdefault('sample_age_ms', 10)
        if kind == 'dog_feedback' and fields.get('cmd') == 4:
            fields.setdefault('items', {'MotionStatus':dict.fromkeys(('Height','Roll','Pitch','LinearX','LinearY','OmegaZ'), 0.0)})
        if kind == 'dog_feedback' and fields.get('cmd') == 6:
            fields.setdefault('items', {'BasicStatus':{'MotionState': 1}})
        self.seq += 1
        self.rec.event(dict(v=1, producer='test', seq=self.seq, dropped=0, t_ns=self.now,
                            kind=kind, data=fields))

    def camera(self, name, stamp=None, data=None):
        generation = self.refs[name]
        self.frame_seq[name] += 1
        self.rec.camera(dict(type='frame', stream=name, generation=generation,
                             t_ns=self.now if stamp is None else stamp,
                             seq=self.frame_seq[name], episode=self.id,
                             bytes=data, meta={'width':2, 'height':2}))

    def ready(self):
        for s in ('head', 'wrist'):
            self.rec.camera(dict(type='calibration',source=s,calibration={'test':1},
                                 generation=self.refs[s]))
        for s in STREAMS:
            self.camera(s)
        self.send('mode', mode='ARM', epoch=2)
        self.send('input', axes=[0,0,0,0], valid=True)
        self.send('arm_feedback', q=[0]*6)
        self.send('gripper_feedback', actpos=600, enable=1, status=1, error=0)
        self.send('dog_feedback', cmd=4)
        self.send('dog_feedback', cmd=6)
        self.send('heartbeat')
        self.assertTrue(self.rec.status()['ready'])

    def assert_debug_blocked(self, camera, expected_reason):
        mode = self.rec.status()['debug_modes'][camera]
        self.assertFalse(mode['ready'])
        self.assertIn(expected_reason, mode['reason'])
        with self.assertRaises(NotReady) as rejected:
            self.rec.start(dict(self.request, debug=True, camera=camera))
        self.assertEqual(str(rejected.exception), mode['reason'])
        self.assertIsNone(self.rec.active)

    def test_debug_head_ready_independently_of_offline_wrist(self):
        self.rec.camera(dict(type='calibration', source='head', calibration={}, generation='A'))
        self.camera('head')
        status = self.rec.status()
        self.assertFalse(status['ready'])
        self.assertEqual(status['debug_modes']['head'], dict(ready=True, reason=''))
        self.assert_debug_blocked('wrist', 'wrist')
        self.rec.start(dict(self.request, debug=True, camera='head'))
        self.assertEqual(self.rec.active.manifest['streams'], ['head'])

    def test_debug_wrist_needs_depth_of_matching_generation(self):
        self.rec.camera(dict(type='calibration', source='wrist', calibration={}, generation='B'))
        self.camera('wrist')
        self.assert_debug_blocked('wrist', '等待数据 depth')
        self.refs['depth'] = 'old'
        self.camera('depth')
        self.assert_debug_blocked('wrist', '等待相机参数 depth')
        self.refs['depth'] = 'B'
        self.camera('depth')
        self.assertEqual(self.rec.status()['debug_modes']['wrist'], dict(ready=True, reason=''))
        self.rec.start(dict(self.request, debug=True, camera='wrist'))
        self.assertEqual(self.rec.active.manifest['streams'], ['wrist', 'depth'])

    def test_debug_disk_shortage_blocks_both_modes(self):
        self.ready()
        self.space = 9*GIB
        self.now += NS
        self.rec.tick()
        for camera in ('head', 'wrist'):
            with self.subTest(camera=camera):
                self.assert_debug_blocked(camera, '磁盘可用空间')

    def test_formal_requires_both_and_tags_debug(self):
        self.rec.camera(dict(type='calibration',source='head',calibration={},generation='A'))
        self.camera('head')
        with self.assertRaises(NotReady):
            self.rec.start(self.request)
        self.request.update(debug=True, camera='head')
        self.rec.start(self.request)
        self.now += 50_000_000
        self.camera('head', data=b'jpeg')
        self.rec.request_finish(self.id,'success')
        self.now += 50_000_000
        self.camera('head')
        self.rec.tick()
        quality = read_json(self.root/self.id/'quality.json')
        self.assertFalse(quality['passed'])
        self.assertEqual(self.rec.last['result'], 'success')

    def test_retries_and_end_barrier_preserve_late_arrival(self):
        self.ready()
        self.rec.start(self.request)
        self.assertEqual(self.rec.start(self.request)['active']['id'],self.id)
        with self.assertRaises(NotReady):
            self.rec.start(dict(self.request, id=str(uuid.uuid4())))
        self.now += NS//10
        self.send('arm_sent', joint_mdeg=[1000]*6)
        for s in STREAMS:
            self.camera(s, data=b'image')
        self.now += NS//10
        cutoff = self.now
        self.rec.request_finish(self.id, 'success')
        self.now += NS//10
        self.camera('wrist', stamp=cutoff-1, data=b'late')
        self.rec.tick()
        self.assertIsNotNone(self.rec.active)
        for s in STREAMS:
            self.camera(s)
        self.send('heartbeat')
        self.rec.tick()
        self.assertIsNone(self.rec.active)
        self.rec.request_finish(self.id, 'success')
        with self.assertRaises(NotReady):
            self.rec.request_finish(self.id, 'failure')
        path = self.root / self.id
        m = read_json(path/'manifest.json')
        self.assertEqual(m['end_ns'],cutoff)
        self.assertEqual(m['result'],'success')
        self.assertTrue(read_json(path/'quality.json')['passed'])
        saved = [json.loads(l) for l in (path/'frames.jsonl').read_text().splitlines()]
        self.assertEqual(len(saved),4)
        self.assertEqual((path/saved[-1]['path']).read_bytes(), b'late')
        self.assertEqual(m['calibration']['files']['fk.json']['sha256'],
                         hashlib.sha256(self.fk.read_bytes()).hexdigest())
        self.assertEqual(self.new_recorder().start(self.request)['active'],None)

    def test_disconnect_or_missing_events_only_end_current_episode(self):
        self.ready()
        self.rec.start(self.request)
        self.seq += 1
        self.send('heartbeat')
        self.assertEqual(self.rec.last['result'],'incomplete')
        self.assertEqual(read_json(self.root/self.id/'quality.json')['command_events_lost'],1)
        self.assertIsNone(self.cameras.active)

    def test_write_failure_and_low_space(self):
        self.ready()
        self.rec.start(self.request)
        self.space = 9*GIB
        self.now += NS
        self.rec.tick()
        self.assertEqual(self.rec.last['result'],'incomplete')
        with self.assertRaises(NotReady):
            self.rec.start(dict(self.request, id=str(uuid.uuid4())))

    def test_crash_recovery_preserves_data(self):
        self.ready()
        self.rec.start(self.request)
        self.send('arm_failed', reason='partial_write')
        # Simulate the file handles closing during a crash before manifest finalization.
        self.rec.active.events.close()
        self.rec.active.frames.close()
        self.rec.active = None
        recovered = self.new_recorder()
        self.assertEqual(recovered.last['result'],'incomplete')
        self.assertFalse(read_json(self.root/self.id/'quality.json')['passed'])
        text = (self.root/self.id/'events.jsonl').read_text()
        self.assertIn('arm_failed', text)
        self.assertNotIn('arm_sent', text)

    def test_stale_image(self):
        self.ready()
        self.rec.start(self.request)
        self.now += 2*NS
        self.rec.tick()
        self.assertEqual(self.rec.last['result'],'incomplete')

    def test_missing_model_can_arrive_after_startup(self):
        fk = self.fk.read_bytes()
        self.fk.unlink()
        self.rec = self.new_recorder()
        self.assertIn('fk.json', self.rec.status()['reason'])
        self.fk.write_bytes(fk)
        self.now += NS
        self.rec.tick()
        self.ready()

    def test_installed_version_hash_only_reads_known_sources(self):
        source = self.project/'m20_posture_service.py'
        source.write_bytes(b'fixture')
        (self.project/'credential.token').write_text('test')
        result = installed_hashes(self.project)
        self.assertEqual(result[source.name], hashlib.sha256(b'fixture').hexdigest())
        self.assertIsNone(result['realman_command_gate.py'])
        self.assertNotIn('credential.token', result)

    def test_dispatch_cadence_compares_idle_and_recording_without_shared_intervals(self):
        self.ready()
        self.send('mode', mode='DOG', epoch=1, active=True)
        self.send('dog_sent', seq=65535, axes=[1,0,0])
        self.now += 50_000_000
        self.send('dog_sent', seq=0, axes=[1,0,0])
        self.now += 51_000_000
        self.send('dog_sent', seq=1, axes=[1,0,0])
        self.assertEqual(list(self.root.iterdir()), [])
        self.rec.start(self.request)
        self.now += 20_000_000
        self.send('dog_sent', seq=2, axes=[1,0,0])
        self.now += 45_000_000
        self.send('dog_sent', seq=3, axes=[1,0,0])
        self.now += 10_000_000
        self.send('dog_sent', seq=4, axes=[0,0,0])
        self.now += 50_000_000
        self.send('dog_sent', seq=5, axes=[1,0,0])
        self.now += 255_000_000
        self.send('dog_sent', seq=6, axes=[1,0,0])
        self.send('mode', mode='ARM', epoch=2, active=True)
        self.send('arm_sent', generation=10, joint_mdeg=[0]*6)
        self.now += 11_000_000
        self.send('arm_sent', generation=11, joint_mdeg=[0]*6)
        self.now += 39_000_000
        self.send('arm_sent', generation=11, joint_mdeg=[0]*6)
        self.send('boundary', reason='arm transport reconnected')
        self.now += 50_000_000
        self.send('arm_sent', generation=11, joint_mdeg=[0]*6)
        for s in STREAMS:
            self.camera(s, data=b'x')
        self.rec.request_finish(self.id, 'success')
        self.now += 10_000_000
        self.send('mode', mode='ARM', epoch=2, active=True)
        self.send('heartbeat')
        for s in STREAMS:
            self.camera(s)
        self.rec.tick()
        folder = self.root/self.id
        result = read_json(folder/'quality.json')['dispatch_cadence']
        baseline = result['standby_before_start']['streams']
        recorded = result['recording']['streams']
        self.assertEqual(baseline['dog_sent']['n'], 2)
        self.assertEqual(baseline['dog_sent']['p99_ms'], 51)
        self.assertIsNone(baseline['arm_sent'])
        self.assertEqual(recorded['dog_sent']['p95_ms'], 45)
        self.assertEqual(recorded['dog_sent']['n'], 1)
        self.assertEqual(recorded['arm_sent']['p50_ms'], 39)
        self.assertEqual(recorded['arm_sent']['total'], 1)
        self.assertEqual(result['recording']['excluded_long_gaps'], {'dog_sent':1})
        m = read_json(folder/'manifest.json')
        self.assertEqual(m['installed_source_sha256']['m20_record_service.py'],
                         hashlib.sha256(Path(__file__).with_name('m20_record_service.py').read_bytes()).hexdigest())

    def test_stow_commands_remain_raw_events_and_do_not_distort_stream_cadence(self):
        self.ready()
        self.rec.start(self.request)
        self.send('mode',mode='ARM',epoch=7,active=True)
        self.send('arm_sent',generation=4,joint_mdeg=[0]*6)
        self.now += 20_000_000
        target=[-4369,88740,-177911,30352,-9975,-31419]
        self.send('arm_stow_request',target_mdeg=target,config_id='pose-sha')
        self.send('arm_stow_sent',joint_mdeg=target,command_type='movej',speed_percent=3,segment=0)
        self.now += 20_000_000
        self.send('arm_sent',generation=4,joint_mdeg=target)
        self.assertIsNone(self.rec.active.dispatch.report()['streams']['arm_sent'])
        self.rec.active.events.flush()
        events=[json.loads(s) for s in (self.root/self.id/'events.jsonl').read_text().splitlines()]
        event=next(e for e in events if e['kind']=='arm_stow_sent')
        self.assertEqual(event['data']['joint_mdeg'],target)
        self.assertEqual(event['data']['speed_percent'],3)
        self.assertEqual(event['t_ns'],self.now-20_000_000)

    def test_stow_dispatch_does_not_fabricate_gripper_feedback(self):
        self.ready()
        original=self.rec.seen['gripper_feedback']
        self.now += 100_000_000
        self.send('arm_stow_sent',joint_mdeg=[0]*6,command_type='movej',speed_percent=3)
        self.assertEqual(self.rec.seen['gripper_feedback'],original)
        self.assertEqual(self.rec.last_required('gripper_feedback',starting=True),original)
        self.assertEqual(self.rec.last_required('gripper_feedback',starting=False),self.now)

    def test_cadence_resets_on_lost_packets_and_bounds_samples(self):
        self.send('mode', mode='DOG', epoch=1, active=True)
        self.send('dog_sent', seq=3, axes=[1,0,0])
        self.seq += 1
        self.now += 49_000_000
        self.send('dog_sent', seq=4, axes=[1,0,0])
        report = self.rec.standby_dispatch.report()
        self.assertIsNone(report['streams']['dog_sent'])
        meter = DispatchCadence()
        meter.observe('mode', 1, dict(mode='ARM', active=True))
        for tick in range(meter.WINDOW + 9):
            meter.observe('arm_sent', tick*50_000_000, dict(generation=1))
        data = meter.report()['streams']['arm_sent']
        self.assertEqual(data['n'], meter.WINDOW)
        self.assertEqual(data['total'], meter.WINDOW + 8)

    def test_malformed_dog_samples_and_kernel_age(self):
        self.ready()
        self.send('dog_feedback', cmd=4, items={'MotionStatus':[]})
        self.assertFalse(self.rec.status()['ready'])
        self.send('dog_feedback', cmd=4)
        self.rec.start(self.request)
        self.send('arm_feedback', q=[0]*6, rx_mono_ns=self.now - 42_000_000)
        self.assertEqual(self.rec.active.report()['max_feedback_age_ms']['arm_feedback'], 42.)

    def test_discarded_or_invalid_input_cannot_extend_readiness(self):
        self.ready()
        self.send('input', valid=True, backlog_discarded=True)
        self.assertFalse(self.rec.status()['ready'])
        self.send('input', valid=True)
        self.rec.start(self.request)
        for i in range(2):
            self.now += NS
            for s in STREAMS:
                self.camera(s, data=b'img')
            self.send('arm_feedback', q=[.1]*6)
            self.send('dog_feedback', cmd=4)
            self.send('dog_feedback', cmd=6)
            self.send('gripper_feedback', actpos=80,status=1,enable=1,error=0)
            self.send('mode', mode='DOG')
            self.send('heartbeat')
            self.send('input', valid=i==1, backlog_discarded=i==1)
            self.rec.tick()
        self.assertIsNone(self.rec.active)
        self.assertIn('input', self.rec.last['reason'])

    def test_calibrated_quick_camera_reconnect_is_an_indexed_generation(self):
        self.ready()
        self.rec.start(self.request)
        self.camera('head',data=b'first')
        self.now += NS//10
        self.rec.camera(dict(type='error',source='head',error='EOF'))
        self.refs['head'] = 'A2'
        self.rec.camera(dict(type='calibration',source='head',calibration={'version':2},generation='A2'))
        self.camera('head',data=b'second')
        self.assertIsNotNone(self.rec.active)
        m = read_json(self.root/self.id/'manifest.json')
        self.assertEqual(m['calibration']['generations']['head']['A2'], {'version':2})

    def test_calibration_mismatch_rejects_formal_and_preserves_diagnostics(self):
        self.ready()
        (self.project/MODEL_FILES[0]).write_text('updated mount')
        with self.assertRaisesRegex(NotReady, '标定'):
            self.rec.start(self.request)
        self.assertIsNone(self.cameras.active)
        m = read_json(self.root/self.id/'manifest.json')
        self.assertEqual(m['result'], 'incomplete')

    def replacement_profile(self):
        profile = Path(self.temp.name)/'new-arm'
        profile.mkdir()
        files = {}
        for name in ('robot.urdf', 'robot.srdf', 'planning.launch', 'meshes/link6.STL'):
            path = profile/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('new RML63III-6FB '+name)
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        (profile/'manifest.json').write_text(json.dumps(dict(schema=1,files=files)))
        return profile

    def test_replacement_snapshots_selected_profile_without_old_gripper(self):
        profile = self.replacement_profile()
        self.rec = Recorder(self.root, self.cameras, self.project, self.fk,
                            model_profile=str(profile), clock=lambda:self.now,
                            disk_free=lambda p:self.space)
        hashes = {k:hashlib.sha256(p.read_bytes()).hexdigest()
                  for k,p in self.rec.model_paths.items() if k != 'fk.json'}
        self.fk.write_text(json.dumps(dict(source_hashes=hashes)))
        self.ready()
        self.rec.start(self.request)
        metadata = read_json(self.root/self.id/'manifest.json')['calibration']
        self.assertEqual(set(metadata['files']), set(hashes)|{'fk.json'})
        self.assertIn('profile/meshes/link6.STL', metadata['files'])
        self.assertFalse(set(MODEL_FILES) & set(metadata['files']))
        self.assertEqual((self.root/self.id/'calibration/profile/robot.urdf').read_bytes(),
                         (profile/'robot.urdf').read_bytes())

    def test_replacement_debug_omits_legacy_fk_snapshot(self):
        profile = self.replacement_profile()
        self.rec = Recorder(self.root, self.cameras, self.project, self.fk,
                            model_profile=str(profile), clock=lambda:self.now,
                            disk_free=lambda p:self.space)
        self.rec.camera(dict(type='calibration',source='head',calibration={},generation='A'))
        self.camera('head')
        self.rec.start(dict(self.request, debug=True, camera='head'))
        metadata = read_json(self.root/self.id/'manifest.json')['calibration']
        self.assertNotIn('fk.json', metadata['files'])
        self.assertIn('model_error', metadata)
        self.assertFalse(set(MODEL_FILES) & set(metadata['files']))

    def test_broken_profile_never_falls_back_to_legacy_model(self):
        self.rec = Recorder(self.root, self.cameras, self.project, self.fk,
                            model_profile=str(Path(self.temp.name)/'missing-profile'),
                            clock=lambda:self.now, disk_free=lambda p:self.space)
        self.assertIn('模型配置不可用', self.rec.status()['reason'])
        self.assertEqual(set(self.rec.model_paths), {'fk.json'})

    def test_gripper_can_be_unpolled_during_arm_motion(self):
        self.ready()
        self.rec.start(self.request)
        for _ in range(3):
            self.now += NS
            for s in STREAMS:
                self.camera(s, data=b'image')
            self.send('mode', mode='ARM', active=True)
            self.send('arm_sent', joint_mdeg=[1000]*6)
            self.send('arm_feedback', q=[.1]*6)
            self.send('dog_feedback', cmd=4)
            self.send('dog_feedback', cmd=6)
            self.send('input', valid=True)
            self.send('heartbeat')
            self.rec.tick()
        self.assertIsNotNone(self.rec.active)
        self.assertGreater(self.rec.status()['active']['elapsed_s'],2)

    def test_short_disconnect_between_frames_marks_episode_incomplete(self):
        self.ready()
        self.rec.start(self.request)
        self.refs['wrist'] = 'reopened'
        self.camera('wrist',data=b'new frame')
        self.assertIsNone(self.rec.active)
        self.assertIn('重新连接后缺少标定', self.rec.last['reason'])

    def test_server_rejects_unpaired_and_returns_status(self):
        with Server(('127.0.0.1',0), Handler) as server:
            server.source_ip = '127.0.0.1'
            server.authorization = b'Bearer abc'
            server.recorder = self.rec
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                for method, url, headers, expected in [
                        ('GET','/status',{},401),('GET','/status',{'Authorization':'Bearer abc'},200),
                        ('POST','/stand',{'Authorization':'Bearer abc','Content-Length':'2'},404)]:
                    conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=1)
                    conn.request(method,url,'{}' if method=='POST' else None, headers)
                    resp = conn.getresponse()
                    self.assertEqual(resp.status,expected)
                    resp.read()
                    conn.close()
                self.ready()
                self.rec.start(self.request)
                finish = self.rec.request_finish
                def fail_while_flushing(ident, outcome):
                    finish(ident, outcome)
                    self.rec.fail('模拟写盘失败')
                with patch.object(self.rec, 'request_finish', side_effect=fail_while_flushing):
                    with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=1)) as conn:
                        conn.request('POST', '/finish', json.dumps(dict(id=self.id, result='success')),
                                     {'Authorization':'Bearer abc'})
                        resp = conn.getresponse()
                        self.assertEqual(resp.status,409)
                        self.assertIn('模拟写盘失败', json.loads(resp.read())['error'])
            finally:
                server.shutdown()
                thread.join()

    def test_storage_exception_does_not_stop_ipc_consumer(self):
        self.ready()
        self.rec.start(self.request)
        self.now += 100_000_000
        stopping = threading.Event()
        ipc_path = Path(self.temp.name)/'run'/'record.sock'
        calls = [dict(type='frame', stream='head', seq=10, t_ns=self.now,
                      generation='A',episode=self.id,bytes=b'x',meta={})]
        def poll(_):
            if calls:
                return calls.pop()
            stopping.set()
        self.cameras.poll = poll
        with telemetry_socket(ipc_path) as ipc, patch.object(self.rec.active,'frame',side_effect=OSError('ENOSPC')):
            event_loop(self.rec,ipc,stopping)
        self.assertEqual(self.rec.last['result'],'incomplete')
        self.assertFalse(ipc_path.exists())


if __name__ == '__main__':
    unittest.main()
