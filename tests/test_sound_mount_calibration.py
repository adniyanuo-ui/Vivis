"""Measured DOA references stay separate from motor signs and other bodies."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.interaction.sound_attention import configuration,bearing

spec=importlib.util.spec_from_file_location('sound_mount_tool',ROOT/'tools/calibrate_sound_direction_mount.py')
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)


class SoundMountTests(unittest.TestCase):
    def test_all_twelve_zeroes_and_both_numbering_directions(self):
        for front in range(12):
            for sign in (-1,1):
                left=(front+sign*3)%12;right=(front-sign*3)%12
                mount=tool.proposal(front,left,right);c=configuration(mount=mount)
                self.assertEqual(bearing(front,c),0)
                self.assertEqual(bearing(left,c),90)
                self.assertEqual(bearing(right,c),-90)
                self.assertEqual(bearing((front+6)%12,c),-180)

    def test_guessing_only_the_sign_cannot_correct_the_saved_rear_request(self):
        for sign in (-1,1):
            c=configuration(mount=dict(front_sector=8,sector_sign=sign,calibrated=False,allow_provisional=True))
            self.assertEqual(bearing(2,c),-180)
        with self.assertRaisesRegex(ValueError,'相差3格'):tool.proposal(8,8)
        with self.assertRaisesRegex(ValueError,'右侧读数'):tool.proposal(8,11,11)

    def test_three_rough_positions_allow_one_sector_error_but_need_both_sides(self):
        mount=tool.proposal(8,0,6);c=configuration(mount=mount)
        self.assertEqual(bearing(8,c),0);self.assertEqual(bearing(0,c),120);self.assertEqual(bearing(6,c),-60)
        with self.assertRaisesRegex(ValueError,'相差3格'):tool.proposal(8,0)
        with self.assertRaisesRegex(ValueError,'右侧读数'):tool.proposal(8,0,0)

    def test_body_override_is_shared_with_tracking_without_mutating_other_bodies(self):
        robot=Robot(ROOT/'configs/robots/mojia2/robot.json');original=configuration()
        mount=tool.proposal(2,11,5)
        robot.definition.setdefault('reception',{})['sound_direction_mount']=mount
        tracking=robot.tracking(reception=True)
        self.assertEqual(configuration(mount=tracking['sound_direction_mount'])['mount'],mount)
        self.assertEqual(configuration()['mount'],original['mount'])
        self.assertNotIn('sound_direction_mount',Robot(ROOT/'configs/robots/xiaoshuai/robot.json').tracking())
        for invalid in (dict(mount,sector_sign=0),dict(mount,front_sector=12),False):
            with self.assertRaises(ValueError):configuration(mount=invalid)

    def test_dry_run_changes_no_configuration_or_service(self):
        path=ROOT/'configs/robots/mojia2/robot.json';before=path.read_bytes()
        with patch.object(tool.subprocess,'run',side_effect=AssertionError('service change')),contextlib.redirect_stdout(io.StringIO()) as output:
            tool.main(['--robot','mojia2','--front-sector','2','--left-sector','11'])
        report=json.loads(output.getvalue());self.assertFalse(report['configuration_saved'])
        self.assertFalse(report['hardware_opened']);self.assertEqual(path.read_bytes(),before)

    def test_explicit_save_is_local_atomic_and_refuses_running_service(self):
        mount=tool.proposal(2,11)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'robot.json';path.write_text(json.dumps(dict(reception={'parallel_neck_enabled':True},calibration='unchanged')))
            before=path.read_bytes()
            with patch.object(tool.subprocess,'run',return_value=Mock(stdout='123')):
                with self.assertRaisesRegex(RuntimeError,'先停止'):tool.apply_mount(path,mount,dict(front=2,left=11))
            self.assertEqual(path.read_bytes(),before)
            with patch.object(tool.subprocess,'run',return_value=Mock(stdout='0')):
                tool.apply_mount(path,mount,dict(front=2,left=11))
            result=json.loads(path.read_text());self.assertEqual(result['calibration'],'unchanged')
            self.assertTrue(result['reception']['parallel_neck_enabled'])
            self.assertEqual(result['reception']['sound_direction_mount'],mount)
            self.assertEqual(list(path.parent.iterdir()),[path])


if __name__=='__main__':unittest.main()
