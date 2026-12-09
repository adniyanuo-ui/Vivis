"""Filename/UI/metadata consistency. Local browser files only; no devices."""
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser


class FilenameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder=ROOT/'outputs/calibration_tests/filename_0_3_6';cls.folder.mkdir(parents=True,exist_ok=True)
        cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)

    @classmethod
    def tearDownClass(cls):cls.b.close()

    def setUp(self):
        self.b.open((self.package/'标定工具.html').as_uri())
        self.b.evaluate("""(()=>{
          globalThis.$=id=>document.getElementById(id);globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));globalThis.confirm=()=>true;
          globalThis.waitFor=async f=>{for(let i=0;i<200;i++){if(f())return;await pause(10)}throw Error('Wait expired')};
          globalThis.files=[];URL.createObjectURL=blob=>{files.push({blob});return 'blob:offline-download'};HTMLAnchorElement.prototype.click=function(){files.at(-1).name=this.download};
          globalThis.load=async(data,name)=>{const dt=new DataTransfer(),file=new File([JSON.stringify(data)],name);dt.items.add(file);$('import').files=dt.files;$('import').dispatchEvent(new Event('change'));await pause(40);return JSON.parse(await file.text())};
          globalThis.content=async i=>JSON.parse(await files[i].blob.text());
          globalThis.describeAll=p=>{if(CalibratorCore.isLibrary(p))for(const e of p.expressions)CalibratorCore.describe(p,e.id,'用于文件名测试的表情描述');return p};
          if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real serial forbidden')};
        })()""")

    def test_01_disk_filename_overrides_library_metadata_without_changing_expressions_or_source(self):
        r=self.b.evaluate("""(async()=>{
          const C=CalibratorCore,p=C.blankLibrary();p.name='11111';C.setEntry(p,'pose_1',5,true,2238);p.savedExpressions=['pose_1'];p.limits=[{id:5,min:1987,max:2277}];
          const original=await load(p,'12.06.json'),loaded=structuredClone(CalibratorApp.project);
          return {name:$('name').value,loaded,original,p,bus:!!CalibratorApp.ctrl.bus};
        })()""")
        self.assertEqual(r['name'],'12.06');self.assertEqual(r['loaded'],dict(r['p'],name='12.06'));self.assertEqual(r['original'],r['p']);self.assertFalse(r['bus'])

    def test_02_saved_library_name_matches_ui_and_download_even_without_blurring_name_field(self):
        r=self.b.evaluate("""(async()=>{
          const p=describeAll(CalibratorCore.blankLibrary());p.name='11111';await load(p,'12.06.json');
          $('name').value='新表情库12.8.json';$('export').click();await waitFor(()=>files.length===1);
          const saved=await content(0),ui=$('name').value;
          await load(saved,'在文件管理器改名.json');$('export').click();await waitFor(()=>files.length===2);
          return {ui,saved,file:files[0].name,reopened:$('name').value,resaved:await content(1),newFile:files[1].name};
        })()""")
        self.assertEqual(r['ui'],'新表情库12.8');self.assertNotIn('name',r['saved']);self.assertEqual(r['file'],r['ui']+'.json')
        self.assertEqual(r['reopened'],'在文件管理器改名');self.assertNotIn('name',r['resaved']);self.assertEqual(r['newFile'],r['reopened']+'.json')

    def test_03_repeated_drafts_keep_one_marker_and_all_data_for_both_editors(self):
        r=self.b.evaluate("""(async()=>{
          const C=CalibratorCore,out=[];
          for(const library of [false,true]){
            let p=describeAll(library?C.blankLibrary():C.blank());p.name='原名';const id=C.key(C.entries(p)[0]);C.setEntry(p,id,5,true,2238);p.limits=[{id:5,min:1987,max:2277}];C.saveShape(p,id,new Map([[5,p.limits[0]]]));
            await load(p,'固定名字.json');const original=C.projectFile(CalibratorApp.project);
            for(let i=0;i<3;i++){$('save-draft').click();await pause(30);const file=files.at(-1),saved=JSON.parse(await file.blob.text());out.push({name:file.name,hasInternalName:Object.hasOwn(saved,'name'),equal:JSON.stringify(saved)===JSON.stringify(original)});await load(saved,file.name)}
          }return out;
        })()""")
        self.assertEqual(len(r),6)
        for a in r:self.assertEqual(a,dict(name='固定名字.草稿.json',hasInternalName=False,equal=True))

    def test_04_browser_duplicate_suffix_is_preserved_when_removing_draft_marker(self):
        r=self.b.evaluate("""(async()=>{
          const p=CalibratorCore.blankLibrary();p.name='旧名';await load(p,'小翌.草稿 (1).json');const shown=$('name').value;
          $('save-draft').click();await pause(30);return {shown,file:files[0].name,hasInternalName:Object.hasOwn(await content(0),'name')};
        })()""")
        self.assertEqual(r,dict(shown='小翌 (1)',file='小翌 (1).草稿.json',hasInternalName=False))

    def test_05_download_normalization_is_visible_and_shared_by_metadata(self):
        r=self.b.evaluate("""(async()=>{
          const p=describeAll(CalibratorCore.blankLibrary());p.name='旧名';await load(p,'旧名.json');const out=[];
          for(const name of ['测试:新<>.json','x'.repeat(95)]){
            $('name').value=name;$('export').click();await pause(30);out.push({shown:$('name').value,file:files.at(-1).name,hasInternalName:Object.hasOwn(await content(files.length-1),'name')});
          }return out;
        })()""")
        self.assertEqual(r[0],dict(shown='测试_新__',file='测试_新__.json',hasInternalName=False))
        self.assertEqual(r[1],dict(shown='x'*80,file='x'*80+'.json',hasInternalName=False))

    def test_06_blank_names_and_invalid_library_structure_still_reject(self):
        r=self.b.evaluate("""(async()=>{
          $('mode-library').click();await pause(30);$('save-draft').click();await pause(30);const error=$('error').textContent;
          const C=CalibratorCore,bad=C.blankLibrary();bad.name='旧名';bad.expressions[0].posSize=1;let rejected=false;try{C.importData(JSON.stringify(bad),'有效文件名.json')}catch{rejected=true}
          return {count:files.length,error,rejected};
        })()""")
        self.assertEqual(r['count'],0);self.assertIn('先填写',r['error']);self.assertTrue(r['rejected'])

    def test_07_formal_calibration_export_keeps_its_schema_and_endpoints(self):
        r=self.b.evaluate("""(async()=>{
          const C=CalibratorCore,p=C.blank('11111');C.setEntry(p,C.names()[0],5,true,2238);p.limits=[{id:5,min:1987,max:2277}];p.savedShapes=C.names();
          await load(p,'标定实测.json');const importedName=$('name').value;$('export').click();await pause(30);const data=await content(0);
          await load(data,'再次改名.json');return {importedName,file:files[0].name,data,original:p.calibration,reopened:$('name').value};
        })()""")
        self.assertEqual(r['importedName'],'标定实测');self.assertEqual(r['file'],'标定实测.json');self.assertEqual(r['data'],r['original']);self.assertEqual(r['reopened'],'再次改名')

    def test_08_both_new_file_formats_omit_only_the_root_name_and_reopen_without_it(self):
        r=self.b.evaluate("""(()=>{
          const C=CalibratorCore,out=[];
          for(const library of [true,false]){
            const p=describeAll(library?C.blankLibrary():C.blank());p.name='页面文件名';const id=C.key(C.entries(p)[0]);C.setEntry(p,id,5,true,2238);p.limits=[{id:5,min:1987,max:2277}];C.saveShape(p,id,new Map([[5,p.limits[0]]]));
            const file=library?C.libraryFile(p):C.projectFile(p),copy=C.importData(JSON.stringify(file),'新文件名.json');
            out.push({hasName:Object.hasOwn(file,'name'),names:library?file.expressions.map(s=>s.name):null,copy,original:p,expected:{...p,name:'新文件名'}});
          }return out;
        })()""")
        for a in r:
            self.assertFalse(a['hasName']);self.assertEqual(a['copy'],a['expected']);self.assertEqual(a['original']['name'],'页面文件名')
        self.assertEqual(r[0]['names'],['微笑','大笑','悲伤','生气','担忧'])


if __name__=='__main__':unittest.main()
