import json
import unittest

from psyche import dialogue_time as clock
from psyche.dialogue_time_cues import contact_cue
from psyche import waiting_attention
from psyche.subject_cycle import in_cycle


class DialogueTimeTests(unittest.TestCase):
    def test_wait_readout_uses_wall_timestamps_even_for_old_cycle_records(self):
        state = {'dialogue_time': {}}
        with in_cycle(20):
            clock.begin(state['dialogue_time'], 'question', 'Lu', 100, 'question')
        restored = json.loads(json.dumps(state))
        with in_cycle(100_000):
            text, _, view = clock.observation(restored, 102)
            self.assertIn('2 秒', text)
            self.assertEqual((view['phase'], view['elapsed']), ('anticipating', 2))
        with in_cycle(22):
            self.assertEqual(clock.advance(restored, 100000)['phase'], 'set_aside')
            clock.receive(restored, 'answer', 'Lu', 100001, None, None)
        restored['dialogue_time']['last_wait'].update(elapsed_cycles=2, elapsed=2)
        text, refs, view = clock.observation(restored, 100002, recall=True)
        self.assertEqual(refs, ['question', 'answer'])
        self.assertEqual(view['elapsed'], 99901)
        self.assertIn('1 天', text)

    def test_explicit_deadline_is_observed_on_wall_time_without_accruing_downtime(self):
        state = {}
        with in_cycle(10):
            clock.receive(state, 'promise', 'Lu', 100, 'expected_contact', 60)
        with in_cycle(11):
            self.assertIsNone(clock.advance(state, 159))
            transition = clock.advance(state, 100000)
            self.assertEqual((transition['phase'], transition['elapsed']), ('uneasy', 99900))
            self.assertEqual(transition['tension'], 0.)
        with in_cycle(71):
            self.assertIsNone(clock.advance(state, 100001))
            self.assertEqual(clock.advance(state, 100060)['phase'], 'anxious')
            clock.receive(state, 'return', 'Lu', 100061, None, None)
            self.assertEqual(state['dialogue_time']['last_wait']['ended'], 100061)

    def test_counting_can_be_interrupted_by_a_sourced_memory(self):
        state = {'assertions':[{'source_id':'train','subject':'event','quote':'坐3号线回家。',
                                'source_kind':'external','mode':'reported','status':'active'}]}
        clock.receive(state,'promise','Lu',100,'expected_contact',15)
        for now in (101,102,103):
            self.assertEqual(waiting_attention.shift(state,now)['kind'],'count_seconds')
        memory = waiting_attention.shift(state,104)
        self.assertEqual((memory['kind'],memory['refs']),('number_association',['train']))
        self.assertIsNone(waiting_attention.shift(state,105))

    def test_waiting_attention_cannot_count_the_same_second_on_new_cycles(self):
        state = {}
        clock.receive(state, 'promise', 'Lu', 100, 'expected_contact', 15)
        with in_cycle(1):
            first = waiting_attention.shift(state, 101)
        with in_cycle(1_000_000):
            self.assertIsNone(waiting_attention.shift(state, 101))
            next_event = waiting_attention.shift(state, 102)
        self.assertIn('第1秒', first['text'])
        self.assertIn('第2秒', next_event['text'])

    def test_attention_can_leave_time_then_follow_a_number_from_an_actual_glance(self):
        state = {'needs':[{'source_id':'lesson','quote':'你要学会倾听','status':'satisfied',
                           'learning_goal':{'action':'学会倾听','topic_ids':['listen']}}],
                 'assertions':[{'source_id':'birthday','subject':'peer','quote':'我十二岁时学了游泳。',
                                'source_kind':'external','mode':'reported','status':'active'}]}
        clock.receive(state,'promise','Lu',100,'expected_contact',60)
        self.assertIsNone(waiting_attention.shift(state,101))
        first = waiting_attention.shift(state,103)
        self.assertEqual((first['kind'],first['refs']),('recall',['lesson']))
        self.assertIsNone(waiting_attention.shift(state,104))
        self.assertEqual(waiting_attention.shift(state,112)['kind'],'clock_glance')
        memory = waiting_attention.shift(state,115)
        self.assertEqual((memory['kind'],memory['refs']),('number_association',['birthday']))
        self.assertIn('数字12',memory['text'])
        self.assertFalse(waiting_attention._mentions_number('一百一十二岁',12))
        clock.receive(state,'back','Lu',116,None,None)
        self.assertIsNone(waiting_attention.shift(state,130))
        self.assertEqual(state['dialogue_time']['last_wait']['attention']['history'][-1],memory)

    def test_background_activation_and_explicit_glance_can_change_independently(self):
        state = {}
        clock.receive(state, 'promise','Lu',100,'expected_contact',60)
        wait = state['dialogue_time']['wait']
        before = clock.appraisal(wait,159)
        self.assertGreater(before['activation'],0)
        self.assertEqual(before['tension'],0)
        self.assertEqual(waiting_attention.shift(state,159)['kind'],'body_notice')
        self.assertNotIn('last_glance',wait['attention'])
        unobserved = clock.appraisal(wait,180)['tension']
        self.assertEqual(waiting_attention.shift(state,180)['kind'],'clock_glance')
        self.assertGreater(clock.appraisal(wait,180)['tension'],unobserved)
        for t in range(181,2000):
            clock.advance(state,t)
            waiting_attention.shift(state,t)
        self.assertEqual(wait['phase'],'set_aside')
        self.assertLessEqual(len(wait['attention']['history']),12)

    def test_time_cues_only_bind_direct_local_expectations(self):
        for line, seconds in [('等我半分钟', 30), ('我五分钟后回来。', 300),
                              ('请等我十二分钟，我会回来。', 720), ('我过2秒回你消息', 2)]:
            self.assertEqual(contact_cue(line), ('expected_contact', seconds))
        for line in ('她说“等我两分钟”。', '如果我五分钟后回来', '我五分钟后回来吗？', '我不会回来'):
            self.assertEqual(contact_cue(line), (None, None))

    def test_stage_depends_on_elapsed_time_and_expectation(self):
        state = {}
        self.assertIsNone(clock.advance(state, 10000))
        clock.receive(state, 'a', 'Lu', 100, 'expected_contact', 60)
        wait = state['dialogue_time']['wait']
        self.assertEqual(clock.appraisal(wait, 150)['phase'], 'anticipating')
        for when, phase in [(170,'uneasy'), (220,'anxious'), (400,'settling'), (4000,'set_aside')]:
            self.assertEqual(clock.advance(state, when)['phase'], phase)
            self.assertIsNone(clock.advance(state, when))
            self.assertIsNone(clock.advance(state, when - 20))
        self.assertFalse(clock.awaiting(state))
        clock.begin(state['dialogue_time'], 'invite', 'Lu', 100, 'question')
        self.assertEqual(clock.appraisal(state['dialogue_time']['wait'], 220)['phase'], 'anticipating')

    def test_contact_identity_rescheduling_relief_and_recall(self):
        state = {}
        clock.receive(state, 'a', 'Lu', 100, 'expected_contact', 60)
        clock.receive(state, 'b', 'another', 200, None, None)
        self.assertEqual(state['dialogue_time']['wait']['source'], 'a')
        clock.receive(state, 'c', 'Lu', 210, 'expected_contact', 15)
        self.assertEqual(state['dialogue_time']['last_wait']['outcome'], 'rescheduled')
        clock.receive(state, 'd', 'Lu', 260, None, None)
        text, refs, view = clock.observation(state, 260)
        self.assertEqual(refs, ['c', 'd'])
        self.assertIn('松了口气', text)
        self.assertEqual(view['elapsed'], 50)
        self.assertIsNone(clock.observation(state, 1000))
        self.assertNotIn('松了口气', clock.observation(state, 1000, recall=True)[0])
        clock.receive(state, 'e', 'Lu', 2000, 'expected_contact', 1)
        clock.receive(state, 'f', 'Lu', 2015, 'cancel', None)
        self.assertEqual(clock.observation(state, 2015)[2]['relief'], 0)

    def test_reply_rhythm_is_learned_from_contact_after_own_questions(self):
        state = {'dialogue_time': {}}
        c = state['dialogue_time']
        for start in (100, 200):
            clock.begin(c, str(start), 'Lu', start, 'question')
            clock.receive(state, str(start + 40), 'Lu', start + 40, None, None)
        clock.begin(c, 'next', 'Lu', 300, 'inquiry')
        self.assertEqual(c['wait']['horizon'], 40)
        self.assertEqual(clock.appraisal(c['wait'], 400)['phase'], 'anxious')
        clock.begin(c, 'other', 'someone', 300, 'question')
        self.assertEqual(c['wait']['horizon'], 300)
