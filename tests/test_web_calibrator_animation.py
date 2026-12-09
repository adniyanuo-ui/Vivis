"""Animation data, browser workflows and virtual serial. Never opens real devices."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_web_calibrator import build
from web_calibrator_browser import Browser

HELPERS = r"""
globalThis.$=id=>document.getElementById(id);
globalThis.pause=ms=>new Promise(r=>setTimeout(r,ms));
globalThis.waitFor=async f=>{for(let i=0;i<1500;i++){if(f())return;await pause(10)}throw Error('Wait expired')};
globalThis.confirm=()=>true;
globalThis.playAnimation=async(c,work,settings,held,action={})=>{try{await c.prepareAnimation(work,settings,held,action);return await c.animate(work,settings,held,action)}catch(e){if(!(e instanceof CalibratorIO.Cancelled))throw e}};
globalThis.lib=(entries=[['微笑',[[2,2227]]],['倾听',[[5,1927]]]])=>{
 const C=CalibratorCore,p={schema:C.LEGACY_LIBRARY_SCHEMA,version:'1.0.0',name:'',expressions:[],savedExpressions:[],limits:[]};p.expressions=entries.map(([name,axes],i)=>({id:'p'+i,name,posSize:axes.length,positions:axes.map(([id,position])=>({id,position}))}));
 p.savedExpressions=p.expressions.map(e=>e.id);p.limits=[...new Set(entries.flatMap(e=>e[1].map(a=>a[0])))].map(id=>({id,min:1000,max:3000}));return C.projectFile(p);
};
globalThis.anim=()=>{
 const M=CalibratorAnimationMath,p=M.blank();p.sources=[M.source('表情库.json',JSON.stringify(lib()))];
 p.timeline=[{pose:'微笑',transitionFrames:0,holdFrames:6,strength:100},{pose:'倾听',transitionFrames:60,holdFrames:6,strength:50}];return p;
};
globalThis.putFiles=async(id,entries)=>{const dt=new DataTransfer();for(const [name,data] of entries)dt.items.add(new File([typeof data==='string'?data:JSON.stringify(data)],name));$(id).files=dt.files;$(id).dispatchEvent(new Event('change'));await pause(100)};
globalThis.files=[];URL.createObjectURL=blob=>{files.push({blob});return 'blob:offline-download'};HTMLAnchorElement.prototype.click=function(){files.at(-1).name=this.download};
globalThis.content=async i=>JSON.parse(await files[i].blob.text());
if(navigator.serial)navigator.serial.requestPort=()=>{throw Error('Real serial forbidden')};
"""


class AnimationBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = ROOT / 'outputs/calibration_tests' / cls.__name__
        cls.folder.mkdir(parents=True, exist_ok=True)
        cls.package = cls.folder / 'client'
        build(cls.package)
        cls.b = Browser(cls.folder)

    @classmethod
    def tearDownClass(cls):
        cls.b.close()

    def setUp(self):
        self.b.open((self.package / '标定工具.html').as_uri())
        self.b.evaluate(HELPERS)


class AnimationDataTests(AnimationBase):
    def test_01_identical_names_deduplicate_sorted_ids(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,a=lib([['微笑',[[5,2200],[2,2100]]]]),b=lib([['微笑',[[2,2100],[5,2200]]]]),q=M.merge([M.source('a.json',JSON.stringify(a)),M.source('b.json',JSON.stringify(b))]);return {size:q.poses.size,errors:q.errors,sources:M.resolve(q,'微笑').sources}})()""")
        self.assertEqual(r,dict(size=1,errors=[],sources=['a.json','b.json']))

    def test_02_conflicts_include_name_source_id_and_limits(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,a=lib(),b=lib();b.expressions[0].positions[0].position++;b.limits[0].min++;return M.merge([M.source('a.json',JSON.stringify(a)),M.source('b.json',JSON.stringify(b))]).errors})()""")
        self.assertTrue(any('微笑' in s and 'ID2' in s and 'a.json' in s and 'b.json' in s for s in r))
        self.assertTrue(any('标定范围冲突' in s for s in r))

    def test_03_nonempty_unconfirmed_or_missing_bounds_not_playable(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,out=[];for(const type of ['unsaved','bounds']){const p=anim(),d=p.sources[0].data;if(type==='unsaved')d.savedExpressions=[];if(type==='bounds')d.limits=[];try{M.compile(p)}catch(e){out.push(e.message)}}return out})()""")
        self.assertEqual(len(r),2)
        self.assertIn('保存确认',r[0]);self.assertIn('物理限位',r[1])

    def test_04_sparse_strength_union_and_exact_keyframes(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=anim();p.sources[0].data.families.push({id:'f_unused',name:'未使用'});p.sources[0].data.expressions.push({id:'unused',familyId:'f_unused',name:'未使用',description:'',posSize:1,positions:[{id:9,position:2400}]});p.sources[0].data.savedExpressions.push('unused');p.sources[0].data.limits.push({id:9,min:1000,max:3000});const w=M.compile(p),b=CalibratorVerifyMath.decode(w.targets);return {ids:w.ids,first:[...M.targetAt(w,b,0)],boundary:[...M.targetAt(w,b,66/60)],last:[...M.targetAt(w,b,w.duration)],frames:w.frames,duration:w.duration}})()""")
        self.assertEqual(r['ids'],[2,5]);self.assertEqual(r['first'],[[2,2227],[5,2047]])
        self.assertEqual(r['boundary'],[[2,2047],[5,1987]]);self.assertEqual(r['last'],r['boundary']);self.assertEqual(r['frames'],73)

    def test_05_velocity_acceleration_and_fit_respect_authored_times(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=anim();p.timeline[1].transitionFrames=1;let refused=false;try{M.compile(p)}catch{refused=true}const q=M.fit(p),minimum=M.minFrames([2227,2047],[2047,1987],600,128),t=minimum/60,d=180;const before=q.timeline[1].transitionFrames;q.timeline[1].transitionFrames=300;return {refused,minimum,fitted:before,long:M.fit(q).timeline[1].transitionFrames,peakSpeed:1.875*d/t,peakAcc:(10/Math.sqrt(3))*d/t/t,zero:M.minFrames([1000],[3000],600,0)}})()""")
        self.assertTrue(r['refused']);self.assertEqual(r['minimum'],r['fitted']);self.assertEqual(r['long'],300)
        self.assertLessEqual(r['peakSpeed'],600);self.assertLessEqual(r['peakAcc'],12800);self.assertGreater(r['zero'],0)

    def test_06_loop_has_exact_closed_return_and_shared_boundary(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=anim();p.settings.loop=true;const w=M.compile(M.fit(p)),b=CalibratorVerifyMath.decode(w.targets);let exact=true;for(let f=0;f<w.frames;f++){const view=new DataView(b.buffer);if([...M.targetAt(w,b,f/60)].some(([id,p],j)=>p!==view.getUint16((f*w.ids.length+j)*2,true)))exact=false}return {closure:w.closure,equal:JSON.stringify([...M.targetAt(w,b,0)])===JSON.stringify([...M.targetAt(w,b,w.duration)]),exact,marks:w.marks}})()""")
        self.assertTrue(r['closure']);self.assertTrue(r['equal']);self.assertTrue(r['exact']);self.assertEqual(len(r['marks']),3)

    def test_07_bounds_bad_frames_and_duration_caps(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,out=[];for(const type of ['bound','fraction','huge','parameter']){const p=anim();if(type==='bound')p.sources[0].data.limits[0].min=2100;if(type==='fraction')p.timeline[1].transitionFrames=.5;if(type==='huge')p.timeline=Array.from({length:20},(_,i)=>({...p.timeline[i%2],transitionFrames:i?3600:0,holdFrames:3600}));if(type==='parameter')p.settings.speed=500;try{M.compile(p)}catch(e){out.push(e.message)}}return out})()""")
        self.assertEqual(len(r),4);self.assertTrue(any('10分钟' in s for s in r))

    def test_08_empty_pose_means_all_neutral_including_other_connected_ids(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=anim(),empty=lib([['平静',[]]]);empty.savedExpressions=[];p.sources.push(M.source('空表情.json',JSON.stringify(empty)));p.timeline[1].pose='平静';const w=M.compile(p),expanded=M.expandNeutral(w,new Map([2,5,9].map(id=>[id,{min:1000,max:3000}]))),b=CalibratorVerifyMath.decode(expanded.targets);return {all:w.neutralAll,stored:w.ids,ids:expanded.ids,first:[...M.targetAt(expanded,b,0)],last:[...M.targetAt(expanded,b,w.duration)],reason:M.resolve(M.merge(p.sources),'平静').reason}})()""")
        self.assertEqual(r,dict(all=True,stored=[2],ids=[2,5,9],first=[[2,2227],[5,2047],[9,2047]],last=[[2,2047],[5,2047],[9,2047]],reason=''))

    def test_09_neutral_only_compiles_offline_and_expands_at_playback(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=M.blank();p.timeline[0].holdFrames=60;const w=M.compile(p),x=M.expandNeutral(w,new Map([[5,{min:1000,max:3000}],[2,{min:1000,max:3000}]])),b=CalibratorVerifyMath.decode(x.targets);return {default:p.timeline[0],ids:w.ids,all:w.neutralAll,targets:w.targets,expanded:x.ids,first:[...M.targetAt(x,b,0)],last:[...M.targetAt(x,b,x.duration)]}})()""")
        self.assertEqual(r['default'],dict(pose='@neutral',transitionFrames=0,holdFrames=60,strength=100));self.assertEqual(r['ids'],[]);self.assertTrue(r['all']);self.assertEqual(r['targets'],'');self.assertEqual(r['expanded'],[2,5]);self.assertEqual(r['first'],[[2,2047],[5,2047]]);self.assertEqual(r['last'],r['first'])

    def test_10_neutral_expansion_rejects_bad_frames_and_excess_ids(self):
        r=self.b.evaluate("""(()=>{const M=CalibratorAnimationMath,p=M.blank();p.timeline[0].holdFrames=6;const w=M.compile(p),errors=[];for(const [q,inv] of [[{...w,frames:1},new Map([[2,{}]])],[w,new Map(Array.from({length:36},(_,i)=>[i,{}]))],[{...w,targets:'AAAA'},new Map([[2,{}]])]])try{M.expandNeutral(q,inv)}catch(e){errors.push(e.message)}return errors})()""")
        self.assertEqual(len(r),3)


class AnimationUITests(AnimationBase):
    def setUp(self):
        super().setUp()
        self.b.evaluate("$('mode-animation').click();pause(60)")

    def test_01_import_multiple_add_repeat_reorder_and_edit(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-libraries',[['a.json',lib()],['b.json',lib([['惊喜',[[2,2300]]]])]]);const add=pose=>[...$('animation-materials').children].find(b=>b.dataset.pose===pose).click();add('微笑');add('倾听');add('微笑');$('animation-keys').children[2].lastChild.children[0].click();const input=$('animation-keys').children[1].querySelector('[data-field=transitionFrames]');input.value=2;input.dispatchEvent(new Event('change'));$('animation-generate').click();return {visible:!$('animation-page').hidden,sources:CalibratorAnimation.project.sources.length,poses:CalibratorAnimation.project.timeline.map(k=>k.pose),first:CalibratorAnimation.project.timeline[0].transitionFrames,second:CalibratorAnimation.project.timeline[1].transitionFrames,work:!!CalibratorAnimation.work,disabled:$('animation-play').disabled}})()""")
        self.assertTrue(r['visible']);self.assertEqual(r['sources'],2);self.assertEqual(r['poses'],['@neutral','倾听','微笑','微笑']);self.assertEqual(r['first'],0);self.assertEqual(r['second'],120);self.assertTrue(r['work']);self.assertTrue(r['disabled'])

    def test_02_conflicts_stay_disabled_after_status_refresh(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-libraries',[['a.json',lib()],['b.json',lib([['微笑',[[2,2300]]]])]]);CalibratorApp.ctrl.changed();return {error:$('animation-conflicts').textContent,disabled:[...$('animation-materials').children].every(b=>b.disabled),n:CalibratorAnimation.project.timeline.length}})()""")
        self.assertIn('微笑',r['error']);self.assertTrue(r['disabled']);self.assertEqual(r['n'],1)

    def test_03_draft_full_download_reopen_self_contained_and_name(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['原动画.json',anim()]]);$('animation-name').value='实测动画.json';$('animation-draft').click();const draft=await content(0);$('animation-generate').click();$('animation-save').click();const full=await content(1);await putFiles('animation-import',[['改名.json',full]]);const loaded=!!CalibratorAnimation.work;$('animation-save').click();return {draft,full,loaded,file:files[0].name,fullFile:files[1].name,reopened:$('animation-name').value,last:files.at(-1).name}})()""")
        self.assertNotIn('name',r['draft']);self.assertNotIn('generated',r['draft']);self.assertIn('generated',r['full']);self.assertTrue(r['loaded']);self.assertEqual(r['file'],'实测动画.草稿.json');self.assertEqual(r['fullFile'],'实测动画.json');self.assertEqual(r['reopened'],'改名');self.assertEqual(r['last'],'改名.json');self.assertEqual(len(r['full']['sources']),1)

    def test_04_tampered_compiled_file_rejected_atomically(self):
        r=self.b.evaluate("""(async()=>{const p=anim();p.generated=CalibratorAnimationMath.compile(p);p.generated.targets='AAAA';await putFiles('animation-import',[['错误.json',p]]);return {error:$('animation-message').textContent,n:CalibratorAnimation.project.timeline.length}})()""")
        self.assertIn('不一致',r['error']);self.assertEqual(r['n'],1)

    def test_05_seconds_insert_delete_fit_and_invalidation(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);$('animation-generate').click();const before=!!CalibratorAnimation.work,seconds=$('animation-keys').children[1].querySelector('.animation-time input');seconds.value=2;seconds.dispatchEvent(new Event('change'));const f=CalibratorAnimation.project.timeline[1].transitionFrames;$('animation-keys').children[1].children[1].click();[...$('animation-materials').children].find(b=>b.dataset.pose==='微笑').click();$('animation-keys').children[2].lastChild.children[2].click();return {before,after:!!CalibratorAnimation.work,frames:f,n:CalibratorAnimation.project.timeline.length}})()""")
        self.assertEqual(r,dict(before=True,after=False,frames=120,n=2))

    def test_06_leave_animation_and_return_preserves_draft(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);$('mode-library').click();await pause(100);const hidden=$('animation-page').hidden;$('mode-animation').click();await pause(100);return {hidden,returned:!$('animation-page').hidden,n:CalibratorAnimation.project.timeline.length}})()""")
        self.assertEqual(r,dict(hidden=True,returned=True,n=2))

    def test_07_labels_empty_material_and_new_zero_neutral(self):
        r=self.b.evaluate("""(async()=>{const before=structuredClone(CalibratorAnimation.project.timeline),p=lib([['平静',[]]]);p.savedExpressions=[];await putFiles('animation-libraries',[['平静.json',p]]);const buttons=[...$('animation-materials').children],empty=buttons.find(b=>b.dataset.pose==='平静');const label=empty.textContent;empty.click();$('animation-generate').click();return {before,neutral:buttons[0].textContent,label,disabled:empty.disabled,poses:CalibratorAnimation.project.timeline.map(k=>k.pose),all:CalibratorAnimation.work?.neutralAll,copy:[...$('animation-keys').querySelectorAll('button')].some(b=>b.textContent==='复制')}})()""")
        self.assertEqual(r['before'],[dict(pose='@neutral',transitionFrames=0,holdFrames=0,strength=100)]);self.assertEqual(r['neutral'],'＋ 中位');self.assertEqual(r['label'],'＋ 平静');self.assertFalse(r['disabled']);self.assertEqual(r['poses'],['@neutral','平静']);self.assertTrue(r['all']);self.assertFalse(r['copy'])

    def test_08_select_middle_then_insert_repeated_materials_in_order(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);const add=pose=>[...$('animation-materials').children].find(b=>b.dataset.pose===pose).click();$('animation-generate').click();$('animation-keys').children[0].children[1].click();const stays=!!CalibratorAnimation.work;add('倾听');add('微笑');return {poses:CalibratorAnimation.project.timeline.map(k=>k.pose),selected:[...$('animation-keys').children].findIndex(r=>r.classList.contains('selected')),stays,invalidated:!CalibratorAnimation.work,first:CalibratorAnimation.project.timeline[0].transitionFrames}})()""")
        self.assertEqual(r,dict(poses=['微笑','倾听','微笑','倾听'],selected=2,stays=True,invalidated=True,first=0))

    def test_09_selection_survives_fit_library_refresh_move_and_delete(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);$('animation-ruler').children[0].click();$('animation-fit').click();await putFiles('animation-libraries',[['新库.json',lib([['惊喜',[[2,2300]]]])]]);[...$('animation-materials').children].find(b=>b.dataset.pose==='惊喜').click();const after=CalibratorAnimation.project.timeline.map(k=>k.pose);$('animation-keys').children[1].lastChild.children[1].click();const selectedAfterMove=[...$('animation-keys').children].findIndex(r=>r.classList.contains('selected'));$('animation-keys').children[2].lastChild.children[2].click();return {after,selectedAfterMove,final:CalibratorAnimation.project.timeline.map(k=>k.pose),selected:[...$('animation-keys').children].findIndex(r=>r.classList.contains('selected'))}})()""")
        self.assertEqual(r,dict(after=['微笑','惊喜','倾听'],selectedAfterMove=2,final=['微笑','倾听'],selected=1))

    def test_10_empty_only_complete_animation_roundtrips(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-libraries',[['空库.json',lib([['平静',[]]])]]);[...$('animation-materials').children].find(b=>b.dataset.pose==='平静').click();$('animation-generate').click();$('animation-save').click();const saved=await content(0);await putFiles('animation-import',[['重开.json',saved]]);return {all:CalibratorAnimation.work?.neutralAll,ids:CalibratorAnimation.work?.ids,poses:CalibratorAnimation.project.timeline.map(k=>k.pose),error:$('animation-message').textContent}})()""")
        self.assertTrue(r['all']);self.assertEqual(r['ids'],[]);self.assertEqual(r['poses'],['@neutral','平静']);self.assertIn('已核验',r['error'])

    def test_11_editing_time_selects_its_row_for_the_next_insertion(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);$('animation-keys').children[0].click();const input=$('animation-keys').children[1].querySelector('[data-field=transitionFrames]');input.click();input.value=2;input.dispatchEvent(new Event('change'));const selected=[...$('animation-keys').children].findIndex(r=>r.classList.contains('selected'));[...$('animation-materials').children].find(b=>b.dataset.pose==='微笑').click();return {selected,poses:CalibratorAnimation.project.timeline.map(k=>k.pose),frames:CalibratorAnimation.project.timeline[1].transitionFrames}})()""")
        self.assertEqual(r,dict(selected=1,poses=['微笑','倾听','微笑'],frames=120))

    def test_12_save_exports_existing_work_without_generating_again(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);const disabled=$('animation-save').disabled;let calls=0;const M=CalibratorAnimationMath,compile=M.compile;M.compile=(...args)=>{calls++;return compile(...args)};try{$('animation-generate').click();const work=JSON.stringify(CalibratorAnimation.work);$('animation-name').value='保存测试';$('animation-save').click();const data=await content(0);return {disabled,calls,unchanged:JSON.stringify(data.generated)===work,label:$('animation-save').textContent,file:files[0].name,order:[...$('animation-generate').parentElement.children].map(b=>b.id)}}finally{M.compile=compile}})()""")
        self.assertTrue(r['disabled']);self.assertEqual(r['calls'],1);self.assertTrue(r['unchanged']);self.assertEqual(r['label'],'保存动画');self.assertEqual(r['file'],'保存测试.json');self.assertEqual(r['order'],['animation-generate','animation-fit','animation-play','animation-stop'])

    def test_13_edits_require_remaking_before_save_but_draft_remains_available(self):
        r=self.b.evaluate("""(async()=>{await putFiles('animation-import',[['动画.json',anim()]]);$('animation-generate').click();const input=$('animation-keys').children[1].querySelector('[data-field=transitionFrames]');input.value=0.02;input.dispatchEvent(new Event('change'));const disabled=$('animation-save').disabled;$('animation-save').click();const before=files.length;$('animation-draft').click();const draft=await content(0);$('animation-generate').click();await pause(20);return {disabled,before,draftFrames:draft.timeline[1].transitionFrames,generated:Object.hasOwn(draft,'generated'),saveDisabled:$('animation-save').disabled,error:$('animation-message').textContent}})()""")
        self.assertTrue(r['disabled']);self.assertEqual(r['before'],0);self.assertEqual(r['draftFrames'],1);self.assertFalse(r['generated']);self.assertTrue(r['saveDisabled']);self.assertIn('过渡过短',r['error'])


class AnimationMotionTests(AnimationBase):
    def setUp(self):
        super().setUp()
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1000,max:3000},{id:5,model:11272,min:1000,max:3000},{id:9,model:10760,min:1000,max:3000}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())

    def test_01_complete_restores_exact_original_parameters_unused_untouched(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,I=CalibratorIO,p=new CalibratorDemo.DemoPort();p.devices.get(2).b.set(I.bytes16(0),46);p.devices.get(5).b.set(I.bytes16(1000),46);p.devices.get(5).b[41]=64;c.options.probeTimeoutMs=1;await c.connect(p);const q=anim();q.settings.speed=900;const w=CalibratorAnimationMath.compile(q);await playAnimation(c,w,q.settings,()=>true,{filename:'test'});return {ready:c.ready,outcome:c.lastMotionReport.outcome,stopped:c.lastMotionReport.cleanup.stopped,restored:c.lastMotionReport.cleanup.restored,axes:[2,5].map(id=>({id,speed:I.u16(p.devices.get(id).b,46),acc:p.devices.get(id).b[41],goal:I.u16(p.devices.get(id).b,42)})),writes:p.writes,report:c.lastMotionReport}})()""")
        self.assertTrue(r['ready']);self.assertEqual(r['outcome'],'complete');self.assertTrue(r['stopped']);self.assertEqual(r['restored'],[2,5]);self.assertEqual(r['axes'],[dict(id=2,speed=0,acc=0,goal=2047),dict(id=5,speed=1000,acc=64,goal=1987)])
        self.assertTrue(all(w['id'] in [2,5] and w['address'] in [40,41,42,46] for w in r['writes']));self.assertTrue(any(w['address']==42 and w['values'][4:]==[132,3] for w in r['writes']))
        stages=r['report']['stages'];by_name={s['stage']:s for s in stages}
        self.assertEqual([s['stage'] for s in stages],['targets_expanded','trajectory_checked','device_states_checked','initial_feedback_checked','current_goals_primed','torque_ready','parameters_verified','first_target_sent','ready_to_play','play_first_goal_sent','timeline_started','all_stopped','parameters_restored'])
        self.assertEqual(by_name['device_states_checked']['readRequests']-by_name['trajectory_checked']['readRequests'],72)
        self.assertEqual(r['report']['preparationMs'],by_name['ready_to_play']['elapsedMs']);self.assertGreaterEqual(r['report']['preparationMs'],1000)
        self.assertEqual([s['elapsedMs'] for s in stages],sorted(s['elapsedMs'] for s in stages))

    def test_02_cancel_holds_encoder_restores_and_no_late_writes(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const q=anim();q.settings.loop=true;const w=CalibratorAnimationMath.compile(CalibratorAnimationMath.fit(q));const run=playAnimation(c,w,q.settings,()=>true);await waitFor(()=>c.phase==='moving');await pause(180);await c.stop();await run;const n=p.writes.length;await pause(200);return {n,later:p.writes.length,outcome:c.lastMotionReport.outcome,speed:CalibratorIO.u16(p.devices.get(2).b,46),acc:p.devices.get(2).b[41],ready:c.ready,kept:c.lastMotionReport.cleanup.keptEndpoint}})()""")
        self.assertEqual(r['n'],r['later']);self.assertEqual(r['outcome'],'cancelled');self.assertEqual(r['speed'],600);self.assertEqual(r['acc'],0);self.assertTrue(r['ready']);self.assertFalse(r['kept'])

    def test_03_cancel_preflight_never_writes(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const q=anim(),run=playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>true);await c.stop();await run;return {writes:p.writes.length,ready:c.ready}})()""")
        self.assertEqual(r,dict(writes=0,ready=True))

    def test_04_auth_speed_acceleration_and_other_modes_remain_restricted(self):
        r=self.b.evaluate("""(async()=>{const I=CalibratorIO,p=new CalibratorDemo.DemoPort(),b=new I.Bus(p);await b.open();let active=true;const a=b.beginAnimation([2],900,128,()=>active),errors=[];const refuse=async(tag,fn)=>{try{await fn()}catch{errors.push(tag)}};await refuse('no_auth',()=>b.sync(2,41,[128]));await refuse('wrong_id',()=>b.acceleration(5,128,()=>true,a));await refuse('wrong_value',()=>b.acceleration(2,64,()=>true,a));await refuse('programme900',()=>b.beginStream([2],900,()=>true));await b.acceleration(2,128,()=>true,a);active=false;await refuse('expired',()=>b.acceleration(2,128,()=>true,a));active=true;b.endStream(a);await refuse('revoked',()=>b.acceleration(2,128,()=>true,a));await refuse('eeprom',()=>b.sync(2,9,[0,4]));await refuse('pid',()=>b.sync(2,21,[16]));await refuse('restore',()=>b.restoreAcceleration(2,0,()=>true));await b.close();return errors})()""")
        self.assertEqual(r,['no_auth','wrong_id','wrong_value','programme900','expired','revoked','eeprom','pid','restore'])

    def test_05_out_of_actual_bounds_or_missing_axis_never_writes(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const q=anim(),w=CalibratorAnimationMath.compile(q),errors=[];w.ids[0]=10;try{await playAnimation(c,w,q.settings,()=>true)}catch(e){errors.push(e.message)}w.ids[0]=2;p.devices.get(2).b.set(CalibratorIO.bytes16(2150),11);try{await playAnimation(c,w,q.settings,()=>true)}catch(e){errors.push(e.message)}return {errors,writes:p.writes.length,ready:c.ready}})()""")
        self.assertEqual(len(r['errors']),2);self.assertIn('ID10',r['errors'][0]);self.assertEqual(r['writes'],0);self.assertTrue(r['ready'])

    def test_06_ui_blur_cancels_active_animation(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);$('mode-animation').click();await pause(80);const q=anim();q.settings.loop=true;await putFiles('animation-import',[['动画.json',CalibratorAnimationMath.fit(q)]]);$('animation-generate').click();await waitFor(()=>!$('animation-play').disabled);$('animation-play').click();await waitFor(()=>c.phase==='moving');const disabled=$('animation-speed').disabled;window.dispatchEvent(new Event('blur'));await c.operation;await pause(30);return {disabled,outcome:c.lastMotionReport.outcome,ready:c.ready,acc:p.devices.get(2).b[41],playDisabled:$('animation-play').disabled}})()""")
        self.assertTrue(r['disabled']);self.assertEqual(r['outcome'],'cancelled');self.assertTrue(r['ready']);self.assertEqual(r['acc'],0);self.assertTrue(r['playDisabled'])

    def test_07_bad_feedback_fault_keeps_pending_originals(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;c.options.timeoutMs=20;await c.connect(p);const q=anim();let error='';const run=playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>true).catch(e=>error=e.message);await waitFor(()=>c.phase==='moving');p.corruptReads=2;await run;return {error,ready:c.ready,broken:c.bus.broken,pending:c.pendingRestores.get(p).get(2),report:c.lastMotionReport.outcome}})()""")
        self.assertTrue(r['error']);self.assertFalse(r['ready']);self.assertTrue(r['broken']);self.assertEqual(r['pending']['acceleration'],0);self.assertEqual(r['report'],'failed')


    def test_08_failed_restore_readonly_reconnect_then_owned_motion_recovers(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const q=anim();c.bus.restoreAcceleration=async()=>{throw Error('injected restore failure')};let failed=false;try{await playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>true)}catch{failed=true}const pending=c.pendingRestores.get(p).get(2),before=p.writes.length;await c.disconnect();await c.connect(p);const reconnectWrites=p.writes.length-before;await c.preview(2,()=>2100,()=>true);return {failed,pending,reconnectWrites,acc:p.devices.get(2).b[41],speed:CalibratorIO.u16(p.devices.get(2).b,46),ready:c.ready,left:c.pendingRestores.get(p).has(2)}})()""")
        self.assertTrue(r['failed']);self.assertEqual(r['pending']['acceleration'],0);self.assertEqual(r['reconnectWrites'],0);self.assertEqual(r['acc'],0);self.assertEqual(r['speed'],600);self.assertTrue(r['ready']);self.assertFalse(r['left'])

    def test_09_cancel_during_acceleration_change_restores_every_owner(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const change=c.bus.acceleration.bind(c.bus);let live=true;c.bus.acceleration=async(...args)=>{await change(...args);live=false};const q=anim();await playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>live);return {outcome:c.lastMotionReport.outcome,ready:c.ready,acc:[2,5].map(id=>p.devices.get(id).b[41]),restored:c.lastMotionReport.cleanup.restored}})()""")
        self.assertEqual(r['outcome'],'cancelled');self.assertTrue(r['ready']);self.assertEqual(r['acc'],[0,0]);self.assertEqual(r['restored'],[2,5])

    def test_10_full_35_axis_group_settlement_and_restore(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort({devices:Array.from({length:35},(_,i)=>({id:i+2,model:i%2?521:11272,min:1000,max:3000}))});c.options.probeTimeoutMs=1;await c.connect(p);const M=CalibratorAnimationMath,q=M.blank();q.sources=[M.source('全部.json',JSON.stringify(lib([['中位',Array.from({length:35},(_,i)=>[i+2,2047])]])))];q.timeline=[{pose:'中位',transitionFrames:0,holdFrames:6,strength:100}];await playAnimation(c,M.compile(q),q.settings,()=>true);return {ready:c.ready,outcome:c.lastMotionReport.outcome,restored:c.lastMotionReport.cleanup.restored.length,stages:c.lastMotionReport.stages,wrong:[...p.devices].some(([id,d])=>d.b[41]!== (id===32?128:0)||CalibratorIO.u16(d.b,46)!==600)}})()""")
        self.assertTrue(r['ready']);self.assertEqual(r['outcome'],'complete');self.assertEqual(r['restored'],35);self.assertFalse(r['wrong'])
        stages={s['stage']:s for s in r['stages']};self.assertEqual(stages['device_states_checked']['readRequests']-stages['trajectory_checked']['readRequests'],1260)

    def test_11_connect_while_animation_tab_active_keeps_single_selected_tab(self):
        self.b.evaluate("""(async()=>{$('mode-animation').click();await pause(50);const p=new CalibratorDemo.DemoPort();CalibratorApp.ctrl.options.probeTimeoutMs=1;navigator.serial.requestPort=async()=>p})()""")
        point=self.b.evaluate("(()=>{const r=$('connect').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
        for event in ['mousePressed','mouseReleased']:
            self.b.call('Input.dispatchMouseEvent',dict(type=event,button='left',clickCount=1,**point))
        r=self.b.evaluate("""(async()=>{await waitFor(()=>CalibratorApp.ctrl.ready&&!CalibratorApp.ctrl.busy);await pause(60);return {selected:[...document.querySelectorAll('[id^=mode-].active')].map(b=>b.id),visible:!$('animation-page').hidden}})()""")
        self.assertEqual(r,dict(selected=['mode-animation'],visible=True))

    def test_12_encoder_slightly_outside_bound_uses_legal_start_and_completes(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();p.devices.get(2).position=999;c.options.probeTimeoutMs=1;await c.connect(p);const q=anim();await playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>true);return {outcome:c.lastMotionReport.outcome,ready:c.ready,legal:p.writes.filter(w=>w.address===42&&w.id===2).every(w=>CalibratorIO.u16(w.values,0)>=1000)}})()""")
        self.assertEqual(r,dict(outcome='complete',ready=True,legal=True))

    def test_13_empty_pose_returns_all_actual_axes_and_restores_parameters(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();p.devices.get(9).position=2077;c.options.probeTimeoutMs=1;await c.connect(p);const M=CalibratorAnimationMath,q=M.blank();q.sources=[M.source('空库.json',JSON.stringify(lib([['平静',[]]])))];q.timeline.push({pose:'平静',transitionFrames:1,holdFrames:6,strength:100});const w=M.compile(q);await playAnimation(c,w,q.settings,()=>true);return {stored:w.ids,ids:c.lastMotionReport.ids,outcome:c.lastMotionReport.outcome,axes:[...p.devices].map(([id,d])=>({id,goal:CalibratorIO.u16(d.b,42),speed:CalibratorIO.u16(d.b,46),acc:d.b[41]}))}})()""")
        self.assertEqual(r['stored'],[]);self.assertEqual(r['ids'],[2,5,9]);self.assertEqual(r['outcome'],'complete');self.assertEqual(r['axes'],[dict(id=id,goal=2047,speed=600,acc=0) for id in [2,5,9]])

    def test_14_neutral_preflights_every_actual_axis_without_writes_on_bad_limit(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();p.devices.get(9).b.set(CalibratorIO.bytes16(2050),9);c.options.probeTimeoutMs=1;await c.connect(p);const q=CalibratorAnimationMath.blank();q.timeline[0].holdFrames=6;let error='';try{await playAnimation(c,CalibratorAnimationMath.compile(q),q.settings,()=>true)}catch(e){error=e.message}return {error,writes:p.writes.length}})()""")
        self.assertIn('ID9',r['error']);self.assertEqual(r['writes'],0)


class AnimationPreparedTests(AnimationBase):
    def setUp(self):
        super().setUp()
        self.b.evaluate("globalThis.CALIBRATOR_TEST_DEVICES=[{id:2,model:521,min:1000,max:3000},{id:5,model:11272,min:1000,max:3000},{id:9,model:10760,min:1000,max:3000}];"+(ROOT/'web/calibrator/testing/demo.js').read_text())

    def test_01_preparation_arms_then_play_sends_position_before_any_new_read(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);let error='';try{await c.animate(w,q.settings,()=>true)}catch(e){error=e.message}await c.prepareAnimation(w,q.settings,()=>true);const armed=c.phase,busy=c.busy,n=p.tx.length;await c.animate(w,q.settings,()=>true);return {error,armed,busy,first:p.tx[n],latency:c.lastMotionReport.startLatencyMs,outcome:c.lastMotionReport.outcome}})()""")
        self.assertIn('先点击制作',r['error']);self.assertEqual(r['armed'],'armed');self.assertTrue(r['busy']);self.assertEqual(r['first'][4:7],[131,42,6]);self.assertLess(r['latency'],350);self.assertEqual(r['outcome'],'complete')

    def test_02_inflight_observation_yields_to_the_first_position(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);p.delayMs=25;const command=p.command.bind(p);p.command=async raw=>{if(raw[4]===131)p.delayMs=1;return command(raw)};await waitFor(()=>!!c.bus.pending);const n=p.tx.length;await c.animate(w,q.settings,()=>true);return {first:p.tx[n],latency:c.lastMotionReport.startLatencyMs,outcome:c.lastMotionReport.outcome}})()""")
        self.assertEqual(r['first'][4:7],[131,42,6]);self.assertLess(r['latency'],350);self.assertEqual(r['outcome'],'complete')

    def test_03_stop_while_armed_restores_and_does_not_start_later(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);await c.stop();const n=p.writes.length;let error='';try{await c.animate(w,q.settings,()=>true)}catch(e){error=e.message}await pause(200);return {error,late:p.writes.length-n,outcome:c.lastMotionReport.outcome,played:c.lastMotionReport.stages.some(s=>s.stage==='timeline_started'),acc:p.devices.get(2).b[41],speed:CalibratorIO.u16(p.devices.get(2).b,46)}})()""")
        self.assertIn('先点击制作',r['error']);self.assertEqual(r['late'],0);self.assertEqual(r['outcome'],'cancelled');self.assertFalse(r['played']);self.assertEqual(r['acc'],0);self.assertEqual(r['speed'],600)

    def test_04_changed_work_or_profile_cannot_use_prepared_targets(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);const errors=[];for(const type of ['profile','work']){const q=anim(),w=CalibratorAnimationMath.compile(q);await c.prepareAnimation(w,q.settings,()=>true);const op=c.operation;if(type==='profile')q.settings.speed=900;else w.targets='AAAA';try{await c.animate(w,q.settings,()=>true)}catch(e){errors.push(e.message)}await op}return {errors,played:c.lastMotionReport.stages.some(s=>s.stage==='play_first_goal_sent'),acc:p.devices.get(2).b[41]}})()""")
        self.assertEqual(len(r['errors']),2);self.assertTrue(all('准备已失效' in e for e in r['errors']));self.assertFalse(r['played']);self.assertEqual(r['acc'],0)

    def test_05_background_parameter_change_cancels_preparation(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);let error='';const op=c.operation.catch(e=>error=e.message);p.devices.get(2).b[41]=64;await op;return {error,ready:c.ready,acc:p.devices.get(2).b[41],played:c.lastMotionReport.stages.some(s=>s.stage==='timeline_started'),restored:c.lastMotionReport.cleanup.restored}})()""")
        self.assertIn('加速度已改变',r['error']);self.assertFalse(r['ready']);self.assertEqual(r['acc'],0);self.assertFalse(r['played']);self.assertEqual(r['restored'],[2,5])

    def test_06_ui_generation_prepares_play_and_visible_blur_cancels_ready_state(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);$('mode-animation').click();await pause(60);await putFiles('animation-import',[['动画.json',anim()]]);const before=$('animation-play').disabled;$('animation-generate').click();await waitFor(()=>!$('animation-play').disabled);const armed={phase:c.phase,edit:$('animation-speed').disabled,save:!$('animation-save').disabled};window.dispatchEvent(new Event('blur'));await c.operation;await pause(30);return {before,armed,disabled:$('animation-play').disabled,acc:p.devices.get(2).b[41],played:c.lastMotionReport.stages.some(s=>s.stage==='timeline_started')}})()""")
        self.assertTrue(r['before']);self.assertEqual(r['armed'],dict(phase='armed',edit=True,save=True));self.assertTrue(r['disabled']);self.assertEqual(r['acc'],0);self.assertFalse(r['played'])

    def test_07_zero_acceleration_plans_as_255_but_hardware_receives_zero(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),M=CalibratorAnimationMath,q=anim();p.devices.get(2).b[41]=64;q.settings.acceleration=0;const w=M.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);const actual=p.devices.get(2).b[41];await c.animate(w,q.settings,()=>true);return {actual,restored:p.devices.get(2).b[41],writes:p.writes.filter(w=>w.address===41).map(w=>w.values[0]),zero:M.minFrames([0],[10],1200,0),a128:M.minFrames([0],[10],1200,128),a32:M.minFrames([0],[10],1200,32)}})()""")
        self.assertEqual(r['actual'],0);self.assertEqual(r['restored'],64);self.assertNotIn(255,r['writes']);self.assertEqual(r['zero'],3);self.assertEqual(r['a128'],5);self.assertEqual(r['a32'],9)

    def test_08_ui_times_and_loop_return_are_seconds_only(self):
        r=self.b.evaluate("""(async()=>{$('mode-animation').click();await pause(60);await putFiles('animation-import',[['动画.json',anim()]]);const inputs=[...$('animation-keys').querySelectorAll('input[data-field]')];inputs[2].value=1.25;inputs[2].dispatchEvent(new Event('change'));$('animation-loop').click();$('animation-return').value=2.5;$('animation-return').dispatchEvent(new Event('change'));return {count:inputs.length,frames:CalibratorAnimation.project.timeline[1].transitionFrames,returnFrames:CalibratorAnimation.project.settings.returnFrames,returnText:$('animation-return-label').textContent,summary:$('animation-summary').textContent,labels:inputs.map(n=>n.getAttribute('aria-label')),fps:$('animation-page').textContent.includes('fps')}})()""")
        self.assertEqual(r['count'],4);self.assertEqual(r['frames'],75);self.assertEqual(r['returnFrames'],150);self.assertIn('秒',r['returnText']);self.assertFalse(r['fps']);self.assertTrue(all('（秒）' in s and '帧数' not in s for s in r['labels']))

    def test_09_disconnect_reconnect_requires_new_preparation(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);await c.disconnect();const before=p.writes.length;await c.connect(p);let error='';try{await c.animate(w,q.settings,()=>true)}catch(e){error=e.message}return {error,writes:p.writes.length-before,acc:p.devices.get(2).b[41]}})()""")
        self.assertIn('先点击制作',r['error']);self.assertEqual(r['writes'],0);self.assertEqual(r['acc'],0)

    def test_10_prepared_ui_can_save_then_play_with_exclusive_device_ownership(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort();c.options.probeTimeoutMs=1;await c.connect(p);$('mode-animation').click();await pause(60);await putFiles('animation-import',[['动画.json',anim()]]);$('animation-generate').click();await waitFor(()=>!$('animation-play').disabled);const errors=[],before=p.writes.length;try{await c.preview(2,()=>2200,()=>true)}catch(e){errors.push(e.message)}try{await c.stream({ids:[2],ranges:[[2047,2200]]},{kind:'camera',sample:()=>null,stop(){}},{speed:300})}catch(e){errors.push(e.message)}const noConflictWrites=p.writes.length===before;$('animation-save').click();const file=await content(0);const n=p.tx.length;$('animation-play').click();await c.operation;await pause(30);return {errors:errors.length,noConflictWrites,first:p.tx[n][4],generated:!!file.generated,outcome:c.lastMotionReport.outcome,disabled:$('animation-play').disabled}})()""")
        self.assertEqual(r,dict(errors=2,noConflictWrites=True,first=131,generated=True,outcome='complete',disabled=True))

    def test_11_pending_invalid_goal_reply_prevents_queued_playback(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);const command=p.command.bind(p);p.command=async raw=>{if(c.phase==='armed'&&raw[4]===2&&raw[5]===42){p.devices.get(raw[2]).b.set(CalibratorIO.bytes16(2250),42);p.delayMs=25}return command(raw)};await waitFor(()=>c.bus.pending?.command[5]===42);const n=p.writes.length;let error='';try{await c.animate(w,q.settings,()=>true)}catch(e){error=e.message}return {error,played:c.lastMotionReport.stages.some(s=>s.stage==='play_first_goal_sent'),newPlaybackGoals:p.writes.slice(n).filter(w=>w.address===42&&CalibratorIO.u16(w.values,4)===600).length,outcome:c.lastMotionReport.outcome}})()""")
        self.assertIn('准备状态已改变',r['error']);self.assertFalse(r['played']);self.assertEqual(r['newPlaybackGoals'],0);self.assertEqual(r['outcome'],'failed')

    def test_12_corrupt_pending_observation_cannot_be_skipped_by_play(self):
        r=self.b.evaluate("""(async()=>{const c=CalibratorApp.ctrl,p=new CalibratorDemo.DemoPort(),q=anim(),w=CalibratorAnimationMath.compile(q);c.options.probeTimeoutMs=1;c.options.timeoutMs=30;await c.connect(p);await c.prepareAnimation(w,q.settings,()=>true);p.delayMs=10;p.corruptReads=2;await waitFor(()=>!!c.bus.pending);const n=p.writes.length;let error='';try{await c.animate(w,q.settings,()=>true)}catch(e){error=e.message}return {error,broken:c.bus.broken,newPlaybackGoals:p.writes.slice(n).filter(w=>w.address===42&&CalibratorIO.u16(w.values,4)===600).length,outcome:c.lastMotionReport.outcome}})()""")
        self.assertTrue(r['error']);self.assertTrue(r['broken']);self.assertEqual(r['newPlaybackGoals'],0);self.assertEqual(r['outcome'],'failed')


if __name__ == '__main__':
    unittest.main()
