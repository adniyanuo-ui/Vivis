"""Standalone distribution checks: actual bundled resources, no camera/serial I/O."""
from pathlib import Path
import time
import unittest

import numpy as np

from vivis.paths import ROOT
from vivis.runtime.assets import verify_assets, verify_model
from vivis.runtime.robot import Robot


class DistributionTests(unittest.TestCase):
    def test_bundle_has_real_media_and_local_sdk_without_legacy_directories(self):
        from vivis.hardware.feetech.sdk import PortHandler
        import inspect
        for name in ('xiaobai', 'mojia', 'exmple', 'docs/history', 'tools/xiaobai_runtime'):
            self.assertFalse((ROOT / name).exists(), name)
        sdk_path = Path(inspect.getfile(PortHandler)).resolve()
        self.assertTrue(sdk_path.is_relative_to(ROOT / 'src/vivis/hardware/feetech/_vendor'))
        robot = Robot()
        self.assertTrue({'0001','wz2','Face_ControlBoard_CtrlRig'}.issubset(robot.works['works']))
        rows = verify_assets(robot)
        expected = [(name,kind) for name,work in robot.works['works'].items()
                    for kind in ('audio','targets',*(k for k in ('source_clip','inference_audio','inference_alignment','neck_score') if k in work))]
        self.assertCountEqual([(row['work'],row['kind']) for row in rows],expected)
        self.assertTrue(all(Path(row['path']).stat().st_size > 1000 for row in rows))
        self.assertEqual(verify_model().stat().st_size, 232589)

    def test_bundled_model_runs_on_a_synthetic_image_without_a_camera(self):
        from vivis.vision.detection import FaceVision
        from vivis.vision.policy import VERSION
        detector = FaceVision(Robot().tracking(), ROOT)
        packet, jpeg, metrics = detector.detect((1, time.monotonic(), np.zeros((480, 640, 3), dtype=np.uint8)))
        self.assertEqual(packet['schema_version'], VERSION)
        self.assertIsNone(packet['target'])
        self.assertGreater(len(jpeg), 100)


if __name__ == '__main__':
    unittest.main()
