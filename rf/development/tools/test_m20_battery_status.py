import copy
import json
import unittest

from m20_battery_status import battery_status, FRESH_NS


def event(left=71, right=54, **extra):
    values = dict(BatteryLevelLeft=left, BatteryLevelRight=right,
                  VoltageLeft=51.2, VoltageRight=50.1)
    values.update(extra)
    return dict(t_ns=10_000_000_000, kind='dog_feedback',
                data=dict(cmd=5, items=dict(BatteryStatus=values)))


class BatteryStatusTests(unittest.TestCase):
    def test_live_independent_percentages_without_source_mutation(self):
        report=event()
        before=copy.deepcopy(report)
        status=battery_status(report,10_500_000_000)
        self.assertEqual(status['left'],dict(percent=71,status='ok'))
        self.assertEqual(status['right'],dict(percent=54,status='ok'))
        self.assertEqual(status['age_s'],.5)
        self.assertTrue(status['fresh'])
        self.assertEqual(report,before)

    def test_missing_report_or_clock_does_not_become_zero(self):
        for report, now in ((None,11_000_000_000), ({},11_000_000_000),
                            (event(),9_000_000_000), (event(),None)):
            status=battery_status(report,now)
            self.assertFalse(status['fresh'])
            self.assertIsNone(status['left']['percent'])
            self.assertIsNone(status['age_s'])

    def test_stale_clears_percent_and_boundary_is_explicit(self):
        self.assertTrue(battery_status(event(),10_000_000_000+FRESH_NS)['fresh'])
        result=battery_status(event(),10_000_000_001+FRESH_NS)
        self.assertFalse(result['fresh'])
        self.assertEqual(result['right'],dict(percent=None,status='stale'))

    def test_invalid_values_are_not_coerced_or_serialized_as_nan(self):
        for value in (True,False,'80',-1,101,float('nan'),float('inf')):
            result=battery_status(event(left=value),10_000_000_000)
            self.assertEqual(result['left'],dict(percent=None,status='invalid'))
            self.assertEqual(result['right']['percent'],54)
            json.dumps(result,allow_nan=False)

    def test_single_unpowered_side_is_not_displayed_as_empty_pack(self):
        result=battery_status(event(left=0,VoltageLeft=0),10_000_000_000)
        self.assertEqual(result['left'],dict(percent=None,status='unpowered'))
        self.assertEqual(result['right']['percent'],54)

    def test_real_powered_empty_battery_is_zero_percent(self):
        self.assertEqual(battery_status(event(left=0),10_000_000_000)['left'],
                         dict(percent=0,status='ok'))

    def test_inconsistent_or_invalid_voltage_is_not_a_valid_soc(self):
        for voltage in (0,-1,True,float('nan')):
            result=battery_status(event(VoltageLeft=voltage),10_000_000_000)
            self.assertEqual(result['left']['status'],'invalid')
            self.assertIsNone(result['left']['percent'])

    def test_missing_fields_or_bad_container_does_not_hide_other_side(self):
        report=event()
        del report['data']['items']['BatteryStatus']['BatteryLevelLeft']
        self.assertEqual(battery_status(report,10_000_000_000)['left']['status'],'unknown')
        self.assertEqual(battery_status(report,10_000_000_000)['right']['percent'],54)
        report['data']['items']['BatteryStatus']=[]
        self.assertEqual(battery_status(report,10_000_000_000)['right']['status'],'invalid')


if __name__ == '__main__':
    unittest.main()
