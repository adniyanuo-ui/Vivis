"""Filtering preserves authorship and never hides invalid calibration or scan data."""
import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vivis.paths import ROOT
from tools import audit_calibration_file as tool


class CalibrationFileAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        with (ROOT/'configs/schemas/blendshape_channels_61.csv').open(encoding='utf-8-sig') as stream:
            names = next(csv.reader(stream))[2:54]
        self.calibration = dict(version='1.0.0',shapeSize=52,
            blendShapes=[dict(shape=n,posSize=0,positions=[]) for n in names])
        self.calibration['blendShapes'][0].update(posSize=5,positions=[
            dict(id=sid,position=2047+offset) for sid,offset in zip(range(2,7),(-6,-5,0,5,6))])
        self.scan = dict(register_writes=0,motion_commands=0,read_failures=[],
            corrupt_responses=[],servo_status_notifications=[],timestamp='test fixture',
            axes=[dict(id=sid,model_raw=10760 if 31<=sid<=35 else 521,
                       mode=0,status_register=0,configured_min=1000,configured_max=3000)
                  for sid in range(2,37)])

    def write(self):
        cal, scan = self.folder/'input.json', self.folder/'readback.json'
        cal.write_text(json.dumps(self.calibration))
        scan.write_text(json.dumps(self.scan))
        return cal, scan

    def test_inclusive_filter_retains_small_intentional_motion_and_original_bytes(self):
        cal, scan = self.write()
        before = cal.read_bytes()
        filtered, report, _ = tool.audit(cal,scan)
        self.assertEqual(cal.read_bytes(),before)
        self.assertEqual(filtered['blendShapes'][0]['positions'],[
            dict(id=2,position=2041),dict(id=6,position=2053)])
        self.assertEqual(filtered['blendShapes'][0]['posSize'],2)
        self.assertEqual(report['filtered_entries'],2)
        self.assertEqual([r['delta'] for r in report['removed']],[-5,0,5])
        self.assertEqual(report['removed_axis_ids'],[3,4,5])
        self.assertEqual(filtered['shapeSize'],52)

    def test_neutral_is_explicit_not_inferred_from_an_endpoint(self):
        cal,scan = self.write()
        filtered, report, _ = tool.audit(cal,scan,neutral=2100)
        self.assertFalse(report['removed'])
        self.assertEqual(filtered,self.calibration)

    def test_out_of_limit_endpoint_is_rejected_even_if_filter_would_remove_it(self):
        self.scan['axes'][2]['configured_min']=2047
        self.calibration['blendShapes'][0]['positions'][2]['position']=2046
        cal,scan=self.write()
        with self.assertRaisesRegex(ValueError,'exceed EEPROM'):
            tool.audit(cal,scan)

    def test_count_mismatch_rejected_instead_of_silently_repaired(self):
        self.calibration['blendShapes'][0]['posSize']=4
        with self.assertRaisesRegex(ValueError,'posSize mismatch'):
            tool.audit(*self.write())

    def test_duplicate_axis_and_noninteger_position_are_rejected(self):
        baseline=copy.deepcopy(self.calibration)
        for item in (dict(id=2,position=2100),dict(id=12,position=2100.5)):
            with self.subTest(item=item):
                self.calibration=copy.deepcopy(baseline)
                self.calibration['blendShapes'][0]['positions'][-1]=item
                with self.assertRaisesRegex(ValueError,'Invalid/duplicate endpoint'):
                    tool.audit(*self.write())

    def test_duplicate_or_missing_shape_rejected(self):
        self.calibration['blendShapes'][1]['shape']=self.calibration['blendShapes'][0]['shape']
        with self.assertRaisesRegex(ValueError,'unique supported'):
            tool.audit(*self.write())

    def test_missing_axis_or_errorful_readback_rejected(self):
        baseline=copy.deepcopy(self.scan)
        for kind in ('missing','duplicate','read_error','alarm','wrong_model'):
            with self.subTest(kind=kind):
                self.scan=copy.deepcopy(baseline)
                if kind=='missing':self.scan['axes'].pop()
                elif kind=='duplicate':self.scan['axes'][-1]=copy.deepcopy(self.scan['axes'][0])
                elif kind=='read_error':self.scan['read_failures']=[dict(id=2,error='timeout')]
                elif kind=='alarm':self.scan['axes'][0]['status_register']=4
                else:self.scan['axes'][0]['model_raw']=11272
                with self.assertRaises(ValueError):tool.audit(*self.write())

    def test_cli_refuses_input_overwrite_before_creating_other_output(self):
        cal,scan=self.write();before=cal.read_bytes();report=self.folder/'report.json'
        with patch('sys.argv',['audit','--calibration',str(cal),'--eeprom',str(scan),
                               '--filtered-output',str(cal),'--report',str(report)]):
            with self.assertRaisesRegex(ValueError,'Output must be new'):tool.main()
        self.assertEqual(cal.read_bytes(),before)
        self.assertFalse(report.exists())


if __name__=='__main__':unittest.main()
