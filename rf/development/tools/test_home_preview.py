"""No devices: preview demand/rate/failure must not alter raw frame recording."""
import importlib.util
from pathlib import Path
import threading
import types
import unittest
from unittest import mock

PATH=Path(__file__).resolve().parent/'m20_record_camera.py'
spec=importlib.util.spec_from_file_location('camera_under_test',PATH)
camera=importlib.util.module_from_spec(spec);spec.loader.exec_module(camera)


class Slot:
    def __init__(self,value): self.value=value
    def get_lock(self): return threading.Lock()


class Events:
    def __init__(self):self.rows=[]
    def put_nowait(self,value):self.rows.append(value)


class PreviewTests(unittest.TestCase):
    def output(self,recording=True,until=100*10**9):
        events=Events()
        out=camera._Output('wrist',events,Slot(b'episode' if recording else b''),Slot(until))
        out.open({'source':'fake'})
        return out,events

    def frame(self,out,seq,stamp,stream='wrist'):
        image=types.SimpleNamespace(shape=(720,1280,3))
        out.frame(None,stream,seq,stamp,image,{'source_timestamp_raw':seq+100,'source_clock_domain':'fake'})

    def test_preview_demand_expires_without_losing_raw_frames(self):
        out,events=self.output(until=0)
        with mock.patch.object(camera,'_thumbnail',return_value=b'preview') as thumbnail, mock.patch.object(camera,'_encode',return_value=b'raw'):
            self.frame(out,1,10**9)
            self.assertEqual(thumbnail.call_count,0)
            out.preview_until.value=2*10**9
            self.frame(out,2,1500000000)
            self.frame(out,3,3*10**9)
            self.assertEqual(thumbnail.call_count,1)
        frames=[r for r in events.rows if r['type']=='frame']
        self.assertEqual([r['bytes'] for r in frames],[b'raw']*3)
        self.assertEqual(frames[1]['meta']['host_available_ns'],1500000000)
        self.assertEqual(frames[1]['meta']['source_timestamp_raw'],102)

    def test_eight_slots_keep_all_raw_frames_and_no_depth_preview(self):
        out,events=self.output()
        with mock.patch.object(camera,'_thumbnail',return_value=b'preview') as thumbnail, mock.patch.object(camera,'_encode',return_value=b'raw'):
            for seq in range(100):self.frame(out,seq,10**9+seq*10000000)
            self.assertEqual(thumbnail.call_count,8)
            self.frame(out,101,2*10**9,'depth')
            self.assertEqual(thumbnail.call_count,8)
        self.assertEqual(sum(r['type']=='frame' for r in events.rows),101)

    def test_preview_failure_keeps_valid_raw_payload(self):
        out,events=self.output()
        with mock.patch.object(camera,'_thumbnail',side_effect=RuntimeError('display only')), mock.patch.object(camera,'_encode',return_value=b'raw'):
            self.frame(out,1,10**9)
        self.assertEqual(events.rows[-1]['bytes'],b'raw')
        self.assertIsNone(events.rows[-1]['thumbnail'])

    def test_no_recording_does_not_encode_raw(self):
        out,events=self.output(recording=False)
        with mock.patch.object(camera,'_thumbnail',return_value=b'preview'),mock.patch.object(camera,'_encode') as raw:
            self.frame(out,1,10**9)
            raw.assert_not_called()
        self.assertEqual(events.rows[-1]['thumbnail'],b'preview')
        self.assertIsNone(events.rows[-1]['bytes'])

    def test_cached_preview_expires(self):
        hub=object.__new__(camera.CameraHub)
        hub.previews={'head':Slot(0)};hub.lock=threading.Lock();hub.thumbs={'head':(10**9,b'jpeg')}
        with mock.patch.object(camera.time,'monotonic_ns',return_value=1600000000):
            self.assertIsNone(hub.preview('head'))
        with mock.patch.object(camera.time,'monotonic_ns',return_value=1100000000):
            self.assertEqual(hub.preview('head'),b'jpeg')

if __name__=='__main__':unittest.main()
