"""Families, independent copies and persisted model descriptions. No real devices."""
import base64
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser

HELPERS = r"""
globalThis.$=id=>document.getElementById(id);
globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));globalThis.confirm=()=>true;
globalThis.waitFor=async f=>{for(let i=0;i<400;i++){if(f())return;await pause(10)}throw Error('Wait expired')};
globalThis.C=CalibratorCore;globalThis.M=CalibratorAnimationMath;
globalThis.rejected=fn=>{try{fn();return ''}catch(e){return e.message}};
globalThis.load=async(p,name='表情库.json',field='import')=>{const dt=new DataTransfer();dt.items.add(new File([JSON.stringify(p)],name));$(field).files=dt.files;$(field).dispatchEvent(new Event('change'));await pause(80)};
globalThis.edit=(id,value,event='change')=>{$(id).value=value;$(id).dispatchEvent(new Event(event,{bubbles:true}))};
globalThis.files=[];URL.createObjectURL=blob=>{files.push({blob});return 'blob:offline-download'};HTMLAnchorElement.prototype.click=function(){files.at(-1).name=this.download};
globalThis.content=async i=>JSON.parse(await files[i].blob.text());
globalThis.described=()=>{const p=C.blankLibrary();p.name='测试库';for(const e of p.expressions)C.describe(p,e.id,e.name+'的动作与适用场景');return p};
globalThis.small=()=>{const p=described();for(const e of p.expressions.slice(1))C.deleteChild(p,e.id);p.limits=[{id:2,min:1000,max:3000}];C.setEntry(p,'pose_1',2,true,2200);C.saveShape(p,'pose_1',new Map(p.limits.map(l=>[l.id,l])));return p};
if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real serial forbidden')};
"""


class FamilyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder=ROOT/'outputs/calibration_tests/families_0_5_0'
        cls.folder.mkdir(parents=True,exist_ok=True)
        cls.package=cls.folder/'client';build(cls.package);cls.b=Browser(cls.folder)

    @classmethod
    def tearDownClass(cls):cls.b.close()

    def setUp(self):
        self.b.open((self.package/'标定工具.html').as_uri());self.b.evaluate(HELPERS)

    def test_01_every_expression_requires_description_but_draft_is_lossless(self):
        r=self.b.evaluate(r"""(()=>{const p=C.blankLibrary();p.name='未完成';const current=rejected(()=>C.saveShape(p,'pose_1',new Map())),formal=rejected(()=>C.libraryFile(p));C.describe(p,'pose_1','  \n ');const whitespace=rejected(()=>C.saveShape(p,'pose_1',new Map()));const draft=C.libraryFile(p,{draft:true}),reopen=C.importData(JSON.stringify(draft),'未完成.草稿.json');return {current,formal,whitespace,draft,equal:JSON.stringify(C.projectFile(reopen))===JSON.stringify(draft)}})()""")
        for k in ['current','formal','whitespace']:self.assertIn('描述',r[k])
        self.assertTrue(r['equal']);self.assertEqual(r['draft']['expressions'][0]['description'],'  \n ')
        self.assertEqual(len(r['draft']['families']),5);self.assertNotIn('name',r['draft'])

    def test_02_description_text_and_ids_survive_save_reopen(self):
        r=self.b.evaluate(r"""(()=>{const p=described(),text='微微低头，害羞地笑。\n用于拍照："321茄子"，不宜庆祝。';C.describe(p,'pose_1',text);C.saveShape(p,'pose_1',new Map());const file=C.libraryFile(p),q=C.importData(JSON.stringify(file),'更名.json');return {text,actual:q.expressions[0].description,id:q.expressions[0].id,familyId:q.expressions[0].familyId,saved:q.savedExpressions,unchanged:JSON.stringify(C.projectFile(q))===JSON.stringify(file),intensity:Object.hasOwn(file.expressions[0],'intensity')}})()""")
        self.assertEqual(r['actual'],r['text']);self.assertEqual(r['id'],'pose_1');self.assertEqual(r['familyId'],'family_1');self.assertEqual(r['saved'],['pose_1']);self.assertTrue(r['unchanged']);self.assertFalse(r['intensity'])

    def test_03_legacy_migrates_without_rewriting_input_or_fabricating_description(self):
        r=self.b.evaluate("""(()=>{const old={schema:C.LEGACY_LIBRARY_SCHEMA,version:'1.0.0',name:'旧名',expressions:[{id:'family_1',name:'微笑',posSize:2,positions:[{id:5,position:2300},{id:2,position:2047}]},{id:'p2',name:'大笑',description:'原有描述',posSize:0,positions:[]}],savedExpressions:['family_1'],limits:[{id:5,min:1000,max:3000},{id:2,min:1000,max:3000}]},before=JSON.stringify(old),a=C.importData(before,'历史.json'),b=C.importData(before,'历史.json');return {source:JSON.stringify(old)===before,a,repeat:JSON.stringify(a)===JSON.stringify(b),formal:rejected(()=>C.libraryFile(a)),draft:C.libraryFile(a,{draft:true})}})()""")
        self.assertTrue(r['source']);self.assertTrue(r['repeat']);self.assertIn('描述',r['formal']);p=r['a']
        self.assertEqual(p['schema'],'yinao-expression-library-2.0');self.assertEqual(p['expressions'][0]['id'],'family_1');self.assertNotEqual(p['families'][0]['id'],'family_1');self.assertEqual(p['expressions'][0]['description'],'');self.assertEqual(p['expressions'][1]['description'],'原有描述');self.assertEqual(p['savedExpressions'],['family_1']);self.assertEqual(p['expressions'][0]['positions'],[dict(id=2,position=2047),dict(id=5,position=2300)])

    def test_04_single_parent_child_names_sync_and_multiple_children_are_independent(self):
        r=self.b.evaluate("""(()=>{const p=described();C.rename(p,'pose_1','温和');const single=[C.family(p,'pose_1').name,C.shape(p,'pose_1').name];const id=C.addChild(p,'family_1');C.rename(p,id,'羞涩');C.renameFamily(p,'family_1','微笑家族');const names=C.children(p,'family_1').map(e=>e.name);const duplicate=rejected(()=>C.rename(p,id,'温和')),other=C.addChild(p,'family_2');C.rename(p,other,'羞涩');return {single,names,duplicate,labels:C.children(p,'family_1').map(e=>C.expressionLabel(p,e)),id,other,valid:!!C.validate(p)}})()""")
        self.assertEqual(r['single'],['温和','温和']);self.assertEqual(r['names'],['温和','羞涩']);self.assertIn('同名',r['duplicate']);self.assertEqual(r['labels'],['微笑家族 / 温和','微笑家族 / 羞涩']);self.assertTrue(r['valid']);self.assertNotEqual(r['id'],r['other'])

    def test_05_copy_within_and_between_families_clones_axes_and_metadata_without_overwrite(self):
        r=self.b.evaluate("""(()=>{const p=small(),source=JSON.stringify(p.expressions[0]),same=C.copyChild(p,'pose_1','family_1'),target=C.addExpression(p,'关切'),fid=C.family(p,target).id,other=C.copyChild(p,'pose_1',fid);C.setEntry(p,same,2,true,2300);C.describe(p,same,'另一种笑容');C.rename(p,other,'柔和');return {source:JSON.stringify(p.expressions[0])===source,same:C.shape(p,same),other:C.shape(p,other),saved:p.savedExpressions,unique:new Set(p.expressions.map(e=>e.id)).size===p.expressions.length,missing:rejected(()=>C.copyChild(p,'missing',fid)),valid:!!C.validate(p)}})()""")
        self.assertTrue(r['source']);self.assertTrue(r['unique']);self.assertTrue(r['valid']);self.assertEqual(r['saved'],['pose_1']);self.assertEqual(r['same']['positions'],[dict(id=2,position=2300)]);self.assertEqual(r['other']['positions'],[dict(id=2,position=2200)]);self.assertEqual(r['other']['description'],'微笑的动作与适用场景');self.assertTrue(r['missing'])

    def test_06_delete_single_child_syncs_remaining_and_last_expression_is_retained(self):
        r=self.b.evaluate("""(()=>{const p=small(),id=C.addChild(p,'family_1');C.rename(p,id,'浅笑');C.deleteChild(p,'pose_1');const name=p.expressions[0].name,last=rejected(()=>C.deleteChild(p,id)),other=C.addExpression(p,'临时');C.deleteChild(p,other);return {name,last,families:p.families.length,saved:p.savedExpressions,valid:!!C.validate(p)}})()""")
        self.assertEqual(r['name'],'微笑');self.assertIn('至少',r['last']);self.assertEqual(r['families'],1);self.assertEqual(r['saved'],[]);self.assertTrue(r['valid'])

    def test_07_invalid_metadata_or_associations_are_rejected(self):
        r=self.b.evaluate("""(()=>{const mutations=[p=>p.expressions[0].description=null,p=>delete p.expressions[0].description,p=>p.expressions[0].description=42,p=>p.expressions[0].description='x'.repeat(2001),p=>p.expressions[0].familyId='absent',p=>p.families[0].id='pose_1',p=>p.families.push({...p.families[0]}),p=>p.expressions[0].name='不一致',p=>p.families.push({id:'orphan',name:'无子表情'}),p=>p.expressions[0].positions=[{id:2,position:2200}],p=>p.expressions[0].intensity=1];return mutations.map(fn=>{const p=described();fn(p);return rejected(()=>C.importData(JSON.stringify(p),'无效.json'))})})()""")
        self.assertEqual(len(r),11);self.assertTrue(all(r))

    def test_08_description_edits_invalidate_save_but_do_not_change_endpoints_or_limits(self):
        r=self.b.evaluate("""(()=>{const p=small(),positions=JSON.stringify(p.expressions[0].positions),limits=JSON.stringify(p.limits);C.describe(p,'pose_1','更加温暖的笑容');const cleared=p.savedExpressions.length===0;C.saveShape(p,'pose_1',new Map(p.limits.map(l=>[l.id,l])));C.setEntry(p,'pose_1',2,true,3001);const bounds=rejected(()=>C.saveShape(p,'pose_1',new Map(p.limits.map(l=>[l.id,l]))));return {cleared,limits:JSON.stringify(p.limits)===limits,positions:positions==='[{"id":2,"position":2200}]',bounds,draft:C.libraryFile(p,{draft:true}).expressions[0].positions[0].position}})()""")
        self.assertTrue(r['cleared']);self.assertTrue(r['limits']);self.assertTrue(r['positions']);self.assertIn('超出',r['bounds']);self.assertEqual(r['draft'],3001)

    def test_09_ui_missing_description_blocks_current_and_formal_but_not_draft(self):
        r=self.b.evaluate("""(async()=>{$('mode-library').click();await pause(50);edit('name','待补充');$('save-shape').click();await pause(20);const current=$('error').textContent;$('export').click();await pause(20);const formal=$('error').textContent,none=files.length;$('save-draft').click();await waitFor(()=>files.length===1);return {current,formal,none,file:files[0].name,data:await content(0),shown:!$('expression-description').hidden&&!!$('expression-description').labels.length,bus:!!CalibratorApp.ctrl.bus}})()""")
        self.assertIn('描述',r['current']);self.assertIn('描述',r['formal']);self.assertEqual(r['none'],0);self.assertEqual(r['file'],'待补充.草稿.json');self.assertEqual(r['data']['expressions'][0]['description'],'');self.assertTrue(r['shown']);self.assertFalse(r['bus'])

    def test_10_ui_single_description_then_add_copy_cross_family_and_draft_reopen(self):
        r=self.b.evaluate("""(async()=>{await load(described());edit('expression-description','浅笑，适合轻松问候。','input');$('save-shape').click();await pause(30);const saved=CalibratorApp.project.savedExpressions.slice();$('add-child').click();await pause(30);const child=CalibratorApp.shape;edit('expression-name','羞涩微笑');edit('expression-description','微微低头，适合被夸奖时。','input');$('save-shape').click();await pause(30);$('copy-family').value='family_2';$('copy-child').click();await pause(40);const copy=CalibratorApp.shape;edit('expression-name','收敛的大笑');edit('expression-description','浅笑式大笑的另一种版本。','input');$('save-draft').click();await waitFor(()=>files.length===1);const draft=await content(0);await load(draft,'继续.草稿.json');return {saved,child,copy,draft,restored:C.projectFile(CalibratorApp.project),groups:[...document.querySelectorAll('#shapes .family-heading')].map(n=>n.textContent),familyField:!$('family-name-label').hidden,bus:!!CalibratorApp.ctrl.bus,images:document.querySelectorAll('img').length}})()""")
        self.assertEqual(r['saved'],['pose_1']);self.assertNotEqual(r['child'],r['copy']);self.assertEqual(r['draft'],r['restored']);self.assertEqual(r['groups'],['微笑（2）','大笑（2）']);self.assertTrue(r['familyField']);self.assertFalse(r['bus']);self.assertEqual(r['images'],0)
        by_id={e['id']:e for e in r['draft']['expressions']};self.assertEqual(by_id[r['child']]['description'],'微微低头，适合被夸奖时。');self.assertEqual(by_id[r['copy']]['familyId'],'family_2')

    def test_11_ui_description_safely_persists_and_library_exports_formally(self):
        r=self.b.evaluate("""(async()=>{await load(described());const text='<img src=x onerror=alert(1)> 开心，不用于悲伤话题。';edit('expression-description',text,'input');$('save-shape').click();await pause(20);$('export').click();await waitFor(()=>files.length===1);const file=await content(0);await load(file,'重开.json');return {text,description:$('expression-description').value,file,images:document.querySelectorAll('img').length,saved:CalibratorApp.project.savedExpressions,name:$('name').value}})()""")
        self.assertEqual(r['text'],r['description']);self.assertEqual(r['images'],0);self.assertEqual(r['saved'],['pose_1']);self.assertNotIn('name',r['file']);self.assertEqual(r['name'],'重开')

    def test_12_ui_motion_ownership_disables_all_family_edits_and_basic_mode_stays_plain(self):
        r=self.b.evaluate("""(async()=>{await load(described());const c=CalibratorApp.ctrl;c.busy=true;c.changed();const ids=['family-name','expression-description','add-child','copy-child','copy-family','delete-child','expression-name','add-expression'];const disabled=ids.every(id=>$(id).disabled);c.busy=false;c.changed();const enabled=ids.every(id=>!$(id).disabled);$('mode-calibration').click();await pause(30);return {disabled,enabled,details:$('library-details').hidden,shapes:document.querySelectorAll('#shapes button').length,search:!$('shape-search').hidden,description:C.entries(CalibratorApp.project).some(s=>Object.hasOwn(s,'description'))}})()""")
        self.assertEqual(r,dict(disabled=True,enabled=True,details=True,shapes=52,search=True,description=False))

    def test_13_ui_delete_confirmation_can_cancel_without_data_loss(self):
        r=self.b.evaluate("""(async()=>{await load(described());globalThis.confirm=()=>false;$('delete-child').click();await pause(30);const canceled=CalibratorApp.project.expressions.length===5;globalThis.confirm=()=>true;$('delete-child').click();await pause(30);return {canceled,count:CalibratorApp.project.expressions.length,families:CalibratorApp.project.families.length,selected:CalibratorApp.shape}})()""")
        self.assertEqual(r,dict(canceled=True,count=4,families=4,selected='pose_2'))

    def test_14_animation_uses_concrete_subexpression_and_preserves_description_snapshot(self):
        r=self.b.evaluate("""(()=>{const p=small(),id=C.addChild(p,'family_1');C.rename(p,id,'害羞');C.describe(p,id,'微微低头，害羞的微笑。');C.setEntry(p,id,2,true,2100);C.saveShape(p,id,new Map(p.limits.map(l=>[l.id,l])));const source=M.source('微笑.json',JSON.stringify(C.libraryFile(p))),merged=M.merge([source]),poses=[...merged.poses.values()],a=M.blank();a.sources=[source];a.timeline.push(...poses.map(x=>({pose:x.token,transitionFrames:60,holdFrames:6,strength:100})));const w=M.compile(a),bytes=CalibratorVerifyMath.decode(w.targets);return {names:poses.map(x=>x.name),keys:poses.map(x=>x.token),first:[...M.targetAt(w,bytes,1)],last:[...M.targetAt(w,bytes,w.duration)],description:M.validate(a).sources[0].data.expressions.find(e=>e.id===id).description,errors:merged.errors}})()""")
        self.assertEqual(r['names'],['微笑 / 微笑','微笑 / 害羞']);self.assertEqual(len(set(r['keys'])),2);self.assertTrue(all(x.startswith('@pose:') for x in r['keys']));self.assertEqual(r['first'],[[2,2200]]);self.assertEqual(r['last'],[[2,2100]]);self.assertEqual(r['description'],'微微低头，害羞的微笑。');self.assertEqual(r['errors'],[])

    def test_15_animation_same_child_names_in_different_families_remain_distinct(self):
        r=self.b.evaluate("""(()=>{const p=described(),a=C.addChild(p,'family_1'),b=C.addChild(p,'family_2');C.rename(p,a,'自然');C.rename(p,b,'自然');C.describe(p,a,'自然微笑');C.describe(p,b,'自然大笑');const q=M.merge([M.source('库.json',JSON.stringify(C.libraryFile(p)))]);return {errors:q.errors,names:[...q.poses.values()].filter(x=>x.identity[1]==='自然').map(x=>x.name),keys:[...q.poses.values()].filter(x=>x.identity[1]==='自然').map(x=>x.token)}})()""")
        self.assertEqual(r['errors'],[]);self.assertEqual(r['names'],['微笑 / 自然','大笑 / 自然']);self.assertEqual(len(set(r['keys'])),2)

    def test_16_animation_conflict_checks_axes_but_keeps_different_source_descriptions(self):
        r=self.b.evaluate("""(()=>{const a=small(),b=C.clone(a);C.describe(b,'pose_1','相同动作，另一份描述');b.savedExpressions=['pose_1'];const sources=[M.source('a.json',JSON.stringify(C.libraryFile(a))),M.source('b.json',JSON.stringify(C.libraryFile(b)))],q=M.merge(sources),descriptions=M.resolve(q,'微笑').descriptions;b.expressions[0].positions[0].position++;const bad=M.merge([sources[0],M.source('b.json',JSON.stringify(C.libraryFile(b)))]);return {errors:q.errors,descriptions,bad:bad.errors}})()""")
        self.assertEqual(r['errors'],[]);self.assertEqual([x['source'] for x in r['descriptions']],['a.json','b.json']);self.assertEqual(r['descriptions'][1]['description'],'相同动作，另一份描述');self.assertTrue(any('表情冲突' in e and 'ID2' in e for e in r['bad']))

    def test_17_old_animation_snapshot_import_keeps_exact_compiled_targets(self):
        r=self.b.evaluate("""(()=>{const old={schema:C.LEGACY_LIBRARY_SCHEMA,version:'1.0.0',expressions:[{id:'p1',name:'微笑',posSize:1,positions:[{id:2,position:2200}]}],savedExpressions:['p1'],limits:[{id:2,min:1000,max:3000}]},raw=M.blank();raw.sources=[{filename:'旧库.json',data:old}];raw.timeline.push({pose:'微笑',transitionFrames:60,holdFrames:60,strength:100});const original=JSON.stringify(raw),w=M.compile(raw),q=M.validate(raw),roundtrip=M.compile(q);return {same:JSON.stringify(w)===JSON.stringify(roundtrip),original:JSON.stringify(raw)===original,description:q.sources[0].data.expressions[0].description,schema:q.sources[0].data.schema,pose:q.timeline[1].pose}})()""")
        self.assertEqual(r,dict(same=True,original=True,description='',schema='yinao-expression-library-2.0',pose='微笑'))

    def test_18_animation_ambiguous_display_names_and_reserved_family_names_fail(self):
        r=self.b.evaluate("""(()=>{const p=small();C.rename(p,'pose_1','A / B');const id=C.addExpression(p,'A'),child=C.addChild(p,C.family(p,id).id);C.rename(p,child,'B');C.describe(p,id,'A');C.describe(p,child,'B');let q=M.merge([M.source('歧义.json',JSON.stringify(C.libraryFile(p)))]);const ambiguous=q.errors;const a=small();C.rename(a,'pose_1','@neutral');return {ambiguous,reserved:M.merge([M.source('保留.json',JSON.stringify(C.libraryFile(a)))]).errors}})()""")
        self.assertTrue(any('歧义' in e for e in r['ambiguous']));self.assertTrue(any('保留' in e for e in r['reserved']))

    def test_19_animation_ui_lists_children_and_embeds_descriptions_in_saved_file(self):
        r=self.b.evaluate("""(async()=>{const p=small(),id=C.addChild(p,'family_1');C.rename(p,id,'害羞');C.describe(p,id,'微微低头，害羞微笑。');$('mode-animation').click();await pause(30);await load(C.libraryFile(p),'子表情库.json','animation-libraries');const buttons=[...$('animation-materials').children].filter(b=>b.dataset.pose!=='@neutral'),labels=buttons.map(b=>b.textContent),titles=buttons.map(b=>b.title);buttons[1].click();$('animation-generate').click();$('animation-save').click();await waitFor(()=>files.length===1);const full=await content(0);await load(full,'动画重开.json','animation-import');return {labels,titles,description:full.sources[0].data.expressions.find(e=>e.id===id).description,poses:CalibratorAnimation.project.timeline.map(k=>k.pose),ready:!!CalibratorAnimation.work,error:$('animation-message').textContent}})()""")
        self.assertTrue(any('微笑 / 害羞' in s for s in r['labels']));self.assertTrue(any('害羞微笑' in s for s in r['titles']));self.assertEqual(r['description'],'微微低头，害羞微笑。');self.assertTrue(r['ready']);self.assertTrue(r['poses'][1].startswith('@pose:'));self.assertIn('已核验',r['error'])

    def test_20_visual_layout_has_description_and_no_horizontal_overflow(self):
        self.b.call('Emulation.setDeviceMetricsOverride',dict(width=1366,height=900,deviceScaleFactor=1,mobile=False))
        self.b.evaluate("""(async()=>{await load(described());$('add-child').click();await pause(30);edit('expression-name','微微低头');edit('expression-description','微微低头，害羞地微笑；适合被夸奖或拍照。','input')})()""")
        r=self.b.evaluate("""({width:innerWidth,scroll:document.documentElement.scrollWidth,box:$('expression-description').getBoundingClientRect().toJSON(),visible:!$('library-details').hidden,caption:$('expression-description').labels[0].textContent})""")
        self.assertLessEqual(r['scroll'],r['width']);self.assertTrue(r['visible']);self.assertIn('必填',r['caption']);self.assertGreater(r['box']['width'],400)
        screenshot=self.b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False))
        (self.folder/'family-editor.png').write_bytes(base64.b64decode(screenshot['data']))
        self.b.call('Emulation.clearDeviceMetricsOverride')

    def test_21_copy_while_connected_never_sends_motion_and_requires_valid_current_bounds(self):
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1900,max:2500}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl;c.options.probeTimeoutMs=1;const port=new CalibratorDemo.DemoPort();await c.connect(port);await load(small());$('copy-child').click();await pause(40);const id=CalibratorApp.shape,zero=port.writes.length===0,source=C.clone(C.shape(CalibratorApp.project,'pose_1'));edit('expression-description','副本，保留小行程。','input');$('save-shape').click();await pause(20);const saved=CalibratorApp.project.savedExpressions.includes(id);C.setEntry(CalibratorApp.project,id,2,true,2600);$('save-shape').click();await pause(20);const error=$('error').textContent;await c.disconnect();return {zero,saved,error,source,current:C.shape(CalibratorApp.project,id),writes:port.writes.length}})()""")
        self.assertTrue(r['zero']);self.assertTrue(r['saved']);self.assertIn('1900—2500',r['error']);self.assertEqual(r['writes'],0);self.assertEqual(r['source']['positions'],[dict(id=2,position=2200)]);self.assertEqual(r['current']['positions'],[dict(id=2,position=2600)])

    def test_22_animation_identity_roundtrips_escaped_names_at_the_library_length_limit(self):
        r=self.b.evaluate(r"""(()=>{const p=small();C.renameFamily(p,'family_1','\u0001'.repeat(60));const id=C.addChild(p,'family_1');C.rename(p,id,'\u0002'.repeat(60));C.describe(p,id,'完整名称的子表情');const a=M.blank();a.sources=[M.source('库.json',JSON.stringify(C.libraryFile(p)))];const q=M.merge(a.sources),pose=[...q.poses.values()].find(e=>e.identity[1]==='\u0002'.repeat(60));a.timeline.push({pose:pose.token,transitionFrames:60,holdFrames:6,strength:100});return {length:pose.token.length,errors:q.errors,equal:M.validate(a).timeline[1].pose===pose.token,work:!!M.compile(a)}})()""")
        self.assertGreater(r['length'],512);self.assertEqual(r['errors'],[]);self.assertTrue(r['equal']);self.assertTrue(r['work'])


if __name__=='__main__':unittest.main()
