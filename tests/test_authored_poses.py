"""Exercise authored absolute positions through the normal frame and cloud paths, offline."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np

from vivis.interaction.authored_poses import PoseMixer, scaled_mix
from vivis.interaction.conversation_expression import configuration as animation_config
from vivis.interaction.expression_intent import configuration, arguments, IntentWriter, IntentEnvelope
from vivis.interaction.standby import plan
from vivis.paths import ROOT
from vivis.runtime.robot import Robot
from vivis.speech.conversation_animation import ConversationAnimation


class AuthoredTests(unittest.TestCase):
    def setUp(self):
        self.robot = Robot(ROOT/'configs/robots/mojia2/robot.json')
        self.c = configuration(robot=self.robot)
        self.poses = self.c['authored']

    def test_pose_limits_fit_current_device_readback(self):
        readback = json.loads(self.robot.resolve('hardware').with_name(self.robot.hardware['limits_readback_source']).read_text())
        limits = json.loads(self.robot.resolve('expression_library').read_text())['limits']
        enabled = set(self.robot.axes) - set(self.robot.definition['excluded_actuator_ids'])
        self.assertEqual({row['id'] for row in readback['axes']}, enabled)
        self.assertEqual(len(readback['axes']), len(enabled))
        for row in readback['axes']:
            axis = self.robot.axes[row['id']]
            self.assertEqual(row['reads'], [[axis['device_min'], axis['device_max']]]*2)
        for limit in limits:
            axis = self.robot.axes[limit['id']]
            self.assertLessEqual(axis['device_min'], limit['min'])
            self.assertLessEqual(limit['max'], axis['device_max'])
        self.assertEqual(len(self.poses),12)
        for source,expected in [('command',1.),('social',.9)]:
            self.assertEqual(arguments(dict(expression='custom',poses={'微笑':1},source=source),self.c)['intensity'],expected)
        self.assertEqual(len(self.poses['困倦']),19)
        with self.assertRaises(ValueError):
            arguments(dict(expression='custom',poses={'微笑':1}),configuration(robot=Robot()))

    def test_idle_worker_receives_named_commands_then_mix_and_release(self):
        settings=json.loads((ROOT/'configs/interaction/interaction.json').read_text())
        _,ids,_,mapper,source,_=plan(self.robot,settings,1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'intent.json'
            writer=IntentWriter(path,self.c)
            source.expression_intent=IntentEnvelope(path,self.c)
            source.pose_mixer=PoseMixer(self.poses,ids,mapper.neutral)
            # Match runtime smoothing, ownership and target acknowledgement; no actuators.
            for i,name in enumerate(self.poses):
                start=10+i*6
                intent=writer.publish(dict(expression='custom',poses={name:1},duration_s=5),1,start)
                for j in range(240):
                    sample=source.sample(i*6+j/60,start+j/60)
                    self.assertTrue(np.all(np.isfinite(sample)))
                ack=writer.acknowledgement(intent['intent_id'])
                self.assertEqual(ack['status'],'target_accepted')
                self.assertFalse({7,8,22,23} & set(ack['mapped_actuator_ids']))
                if name=='微笑':
                    self.assertAlmostEqual(sample[ids.index(27)],2278,delta=1)
            self.assertEqual(scaled_mix({'困惑':1,'好奇':1},.5),{'困惑':.25,'好奇':.25})

    def test_semantic_mix_only_on_bound_audio_then_releases(self):
        c=animation_config()
        animation=ConversationAnimation('unused',c,self.c)
        animation.context('visit',True,False,10)
        animation.register('answer','visit',10)
        animation.stage(dict(expression='custom',poses={'微笑':.8,'好奇':.2},
            weights={'BrowInnerUp':.2},source='social',intensity=.5),'visit',10)
        self.assertEqual(animation.snapshot(12)['poses'],{})
        animation.played('answer',0,48000,13)
        on=animation.snapshot(13)
        self.assertEqual(on['poses'],{'微笑':.4,'好奇':.1})
        self.assertAlmostEqual(on['weights']['BrowInnerUp'],.1)
        ids=list(self.robot.axes)
        neutral=np.full(len(ids),2047.,dtype=float)
        mixer=PoseMixer(self.poses,ids,neutral)
        target=mixer.apply(neutral.copy(),on['poses'],.016,.3,.15,{27,7,8,22,23})
        self.assertEqual(target[ids.index(27)],2047.)
        self.assertGreater(np.max(abs(target-neutral)),0)
        animation.cancel('answer')
        self.assertEqual(animation.snapshot(13.1)['poses'],{})


class PhotoTests(unittest.IsolatedAsyncioTestCase):
    async def test_tool_stores_exact_recipe_and_expires_on_person_change(self):
        from test_cloud_control import CloudBackendTests
        with tempfile.TemporaryDirectory() as tmp:
            s=CloudBackendTests().service(tmp,[])
            self.addCleanup(s.log.close)
            self.addCleanup(s.recorders.close)
            self.addCleanup(s.conversation_animation.close)
            s.expression.c=configuration(robot=Robot(ROOT/'configs/robots/mojia2/robot.json'))
            s.context.update(mode='interaction',ready=True,revision=3)
            s.presence.wake()
            ws=AsyncMock()
            s.response_revisions['response']=3
            async def call(**args):
                ws.reset_mock()
                args = dict(expression='custom',source='command',**args)
                await s.tool(ws,dict(name='set_expression',call_id=str(len(s.calls)),
                    response_id='response',arguments=json.dumps(args)))
                outputs=[json.loads(c.args[0]) for c in ws.send.call_args_list]
                return json.loads(next(x['item']['output'] for x in outputs if 'item' in x))
            self.assertTrue((await call(poses={'微笑':.75},intensity=.6))['accepted'])
            self.assertFalse((await call(photo_action='remember',photo_cue='茄子'))['accepted'])
            envelope=IntentEnvelope(s.expression.path,s.expression.c)
            envelope.step(0,time.monotonic())
            envelope.acknowledge(pose_axes={27})
            self.assertEqual((await call(photo_action='remember',photo_cue='茄子'))['status'],'photo_pose_saved')
            self.assertTrue((await call(poses={'困惑':1}))['accepted'])
            self.assertTrue((await call(photo_action='replay'))['accepted'])
            self.assertEqual(s.expression.active['poses'],{'微笑':.75})
            self.assertEqual(s.expression.active['intensity'],.6)
            s.conversation_person='next-person'
            s.sync_conversation_animation()
            self.assertFalse((await call(photo_action='replay'))['accepted'])
