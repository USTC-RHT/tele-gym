"""Recorder integration uses the current devtools-ap recorder fixture; no devices."""
import copy
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

if sys.platform == 'win32':
    sys.modules.setdefault('fcntl',types.SimpleNamespace(LOCK_EX=2,LOCK_NB=4,flock=lambda *a:None))

import test_m20_record_service as fixtures
from m20_record_service import NS


class RecordBatteryStatusTests(unittest.TestCase):
    def setUp(self):
        if sys.platform == 'win32':
            # Only Linux host identity/directory fsync are substituted; all
            # recorder event/status and ordinary file writes remain production.
            read_text=Path.read_text
            def host_read(path,*args,**kwargs):
                if path.as_posix() == '/proc/sys/kernel/random/boot_id':
                    return 'mock-linux-boot-id'
                return read_text(path,*args,**kwargs)
            guard=patch.object(Path,'read_text',host_read)
            guard.start();self.addCleanup(guard.stop)
            guard=patch('m20_record_service.sync_dir',lambda directory:None)
            guard.start();self.addCleanup(guard.stop)
            guard=patch('m20_record_service.os.posix_fallocate',lambda *args:None,create=True)
            guard.start();self.addCleanup(guard.stop)
        self.f=fixtures.RecorderTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

    def battery(self,left=71,right=54,**extra):
        values=dict(BatteryLevelLeft=left,BatteryLevelRight=right,VoltageLeft=51,VoltageRight=50)
        values.update(extra)
        self.f.send('dog_feedback',cmd=5,items=dict(BatteryStatus=values))

    def test_preview_without_control_session_or_recording_shows_both_packs(self):
        self.battery()
        result=self.f.rec.status()
        self.assertIsNone(result['active'])
        self.assertNotIn('mode',self.f.rec.device_state)
        self.assertEqual(result['battery']['left']['percent'],71)
        self.assertEqual(result['battery']['right']['percent'],54)
        self.assertTrue(result['battery']['fresh'])

    def test_missing_stale_and_new_invalid_report_do_not_show_old_percentage(self):
        self.assertIsNone(self.f.rec.status()['battery']['left']['percent'])
        self.battery()
        self.f.now += 3*NS+1
        self.assertEqual(self.f.rec.status()['battery']['left']['status'],'stale')
        self.battery(left='invalid')
        self.assertEqual(self.f.rec.status()['battery']['left']['status'],'invalid')
        self.assertIsNone(self.f.rec.status()['battery']['left']['percent'])

    def test_changed_producer_clears_display_cache(self):
        self.battery()
        self.f.rec.event(dict(v=1,producer='new-process',seq=1,dropped=0,
            t_ns=self.f.now,kind='heartbeat',data={}))
        self.assertFalse(self.f.rec.status()['battery']['fresh'])
        self.assertIsNone(self.f.rec.latest_battery_event)

    def test_status_cache_does_not_add_recording_seeds_or_required_stream(self):
        self.battery()
        self.assertNotIn('dog_5',self.f.rec.device_state)
        self.assertNotIn('dog_5',self.f.rec.required(fixtures.STREAMS,False))
        original=copy.deepcopy(self.f.rec.latest_battery_event)
        self.f.rec.status()
        self.assertEqual(self.f.rec.latest_battery_event,original)

    def test_recorded_battery_event_is_still_saved_unchanged(self):
        self.f.ready()
        self.f.rec.start(self.f.request)
        self.f.now += NS//10
        self.battery()
        ep=self.f.rec.active
        ep.events.flush()
        import json
        lines=[json.loads(s) for s in (ep.path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
        saved=[e for e in lines if e.get('kind')=='dog_feedback' and e.get('data',{}).get('cmd')==5]
        self.assertEqual(len(saved),1)
        expected=self.f.rec.latest_battery_event
        for key in ('t_ns','data','producer','seq'):
            self.assertEqual(saved[0][key],expected[key])


if __name__ == '__main__':
    unittest.main()
