"""Manual stage boundaries preserve new-frame evidence without moving a rig."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from vivis.paths import ROOT

with patch.object(sys,'path',[str(ROOT/'tools'),*sys.path]):
    spec=importlib.util.spec_from_file_location('sound_mount_sampling',ROOT/'tools/sample_sound_direction_mount.py')
    sampler=importlib.util.module_from_spec(spec);spec.loader.exec_module(sampler)


class SoundMountSamplingTests(unittest.TestCase):
    def test_duration_votes_do_not_let_brief_direction_jitter_win(self):
        events=[dict(sector=8,received_monotonic=1.)]
        events.extend(dict(sector=9+i%2,received_monotonic=7+i*.01) for i in range(5))
        events.append(dict(sector=8,received_monotonic=7.1))
        r=sampler.summarize_phase('front',events,0.,9.)
        self.assertEqual(r['candidate_sector'],8);self.assertTrue(r['usable'])
        self.assertLess(r['fresh_frame_counts'][8],r['new_frames']/2)

    def test_empty_stage_does_not_relabel_held_previous_direction_as_new(self):
        front=sampler.summarize_phase('front',[dict(sector=9,received_monotonic=1.)],0.,5.)
        left=sampler.summarize_phase('left',[],6.,12.)
        self.assertEqual(front['new_frames'],1);self.assertEqual(front['requested_phrases'],3)
        self.assertFalse(front['phrases_automatically_verified'])
        self.assertIsNone(left['candidate_sector']);self.assertFalse(left['usable'])

    def test_interactive_run_opens_one_receiver_never_writes_or_applies(self):
        receiver=Mock();receiver.in_waiting=0
        receiver.read.side_effect=[bytes([0x55,0xaa,s,0xff-s]) for s in (9,0,6)]
        stdin=Mock();stdin.isatty.return_value=True;stdin.readline.return_value='\n'
        ticks=iter(range(100));clock=SimpleNamespace(monotonic=lambda:float(next(ticks)))
        selector=SimpleNamespace(select=Mock(side_effect=[([],[],[]),([stdin],[],[])]*3))
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/'sample'
            with patch.object(sys,'stdin',stdin),patch('builtins.input',return_value=''),\
                 patch.object(sampler,'time',clock),patch.object(sampler,'select',selector),\
                 patch.object(sampler.subprocess,'run',return_value=Mock(stdout='0')) as service,\
                 patch.object(sampler,'select_port',return_value='/dev/fake-direction'),\
                 patch.object(sampler,'open_receiver',return_value=receiver) as opened,\
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sampler.main(['--robot','mojia2','--output',str(output)]),0)
            report=json.loads((output/'summary.json').read_text())
            self.assertEqual([p['candidate_sector'] for p in report['phases']],[9,0,6])
            self.assertEqual(report['proposed_mount']['front_sector'],9)
            self.assertFalse(report['configuration_saved']);self.assertFalse(report['hardware_motion'])
            self.assertFalse(report['audio_opened']);opened.assert_called_once();receiver.close.assert_called_once()
            receiver.write.assert_not_called();service.assert_called_once()
            self.assertEqual((output/'raw.bin').read_bytes(),bytes.fromhex('55aa09f655aa00ff55aa06f9'))


if __name__=='__main__':unittest.main()
