"""Replay the actual ID12 ID-byte damage. No real serial or motion."""
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser

class DamagedIdentityTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.folder=ROOT/'outputs/calibration_tests/id12_0_3_2';cls.folder.mkdir(parents=True,exist_ok=True);cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)
 @classmethod
 def tearDownClass(cls):cls.b.close()
 def setUp(self):
  self.b.open((self.package/'标定工具.html').as_uri());self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:12,model:521,min:1000,max:3000}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())
 def test_01_bad_id_and_checksum_need_fresh_query_not_repaired_data(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();p.dropNext=true;const result=b.read(12,58,2);await new Promise(r=>setTimeout(r,3));b.feed(Uint8Array.from([255,255,8,4,0,44,1,194]));const value=I.u16(await result,0),out={value,broken:b.broken,ids:p.tx.map(r=>r[2]),queries:p.tx.length,writes:p.writes.length,mismatch:b.history.find(e=>e.type==='response_mismatch')};await b.close();return out})()""")
  self.assertEqual(r['value'],0);self.assertFalse(r['broken']);self.assertEqual(r['ids'],[12,12]);self.assertEqual(r['queries'],2);self.assertEqual(r['writes'],0);self.assertFalse(r['mismatch']['checksum_ok']);self.assertEqual(r['mismatch']['received_id'],8)
 def test_02_valid_other_id_is_still_fatal_without_retry(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();p.dropNext=true;let rejected=false;const result=b.read(12,58,2).catch(()=>rejected=true);await new Promise(r=>setTimeout(r,3));b.feed(I.packet(8,0,[44,1]));await result;const out={rejected,broken:b.broken,queries:p.tx.length,retries:b.history.filter(e=>e.type==='read_retry').length,mismatch:b.history.find(e=>e.type==='response_mismatch')};await b.close();return out})()""")
  self.assertTrue(r['rejected']);self.assertTrue(r['broken']);self.assertEqual(r['queries'],1);self.assertEqual(r['retries'],0);self.assertTrue(r['mismatch']['checksum_ok'])
 def test_03_id_and_length_damage_does_not_rebind_identity(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();p.dropNext=true;const result=b.read(12,42,2);await new Promise(r=>setTimeout(r,3));b.feed(Uint8Array.from([255,255,8,0,0,255,7,233]));const out={value:I.u16(await result,0),ids:p.tx.map(x=>x[2]),writes:p.writes.length};await b.close();return out})()""")
  self.assertEqual(r['value'],2047);self.assertEqual(r['ids'],[12,12]);self.assertEqual(r['writes'],0)
 def test_04_repeated_damage_faults_after_only_two_reads(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:20});await b.open();p.command=async input=>{p.tx.push([...input]);setTimeout(()=>p.rx?.enqueue(Uint8Array.from([255,255,8,4,0,44,1,194])),1)};let rejected=false;await b.read(12,58,2).catch(()=>rejected=true);const out={rejected,broken:b.broken,queries:p.tx.length,writes:p.writes.length};await b.close();return out})()""")
  self.assertTrue(r['rejected']);self.assertTrue(r['broken']);self.assertEqual(r['queries'],2);self.assertEqual(r['writes'],0)
 def test_05_cancel_during_quarantine_prevents_second_read(self):
  r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort({echo:false}),b=new I.Bus(p,{timeoutMs:30});await b.open();let permit=true,rejected=false;p.dropNext=true;const result=b.read(12,58,2,()=>permit).catch(()=>rejected=true);await new Promise(r=>setTimeout(r,3));b.feed(Uint8Array.from([255,255,8,4,0,44,1,194]));permit=false;await result;const out={rejected,queries:p.tx.length,writes:p.writes.length};await b.close();return out})()""")
  self.assertTrue(r['rejected']);self.assertEqual(r['queries'],1);self.assertEqual(r['writes'],0)

if __name__=='__main__':unittest.main()
