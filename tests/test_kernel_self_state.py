"""Self reports are projections of action-driving state, not model feelings."""
import copy
import json
import unittest
from unittest.mock import patch
from tests import test_kernel_self_observation as activity
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class SelfStateTests(unittest.TestCase):
    def setUp(self):
        self.f=activity.SelfActivityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s
        self.k.continuity.reconcile(self.s)

    def question(self,source='state-question'):
        self.f.k=self.k
        need=self.f.question(source)
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']==need['id'])
        need.update(predicate='current_state',quote='现在处于什么状态')
        self.k.save(self.s,state,'self_question_fixture',{})
        return state,need

    def test_real_feedback_changes_account_without_language_or_invented_emotion(self):
        _,first=self.f.f.read('empty.txt','没有相关内容。','a')
        state,need=self.question('before');before=self.k.meaning.frame(state,need)
        self.assertEqual(before['stance'],'supported')
        self.assertIn('还没有给这个问题带来新的有效线索',''.join(e['text'] for e in before['evidence']))
        self.assertIn(first['receipt_id'],[r for e in before['evidence'] for r in e['evidence_refs']])
        need['status']='satisfied';self.k.save(self.s,state,'comparison_question_complete',{})
        _,second=self.f.f.read('useful.txt','植物需要光照。','b')
        state,need=self.question('after');after=self.k.meaning.frame(state,need)
        self.assertIn('给这个问题带来了新线索',''.join(e['text'] for e in after['evidence']))
        self.assertNotEqual(before['evidence'],after['evidence'])
        self.assertIn(second['receipt_id'],[r for e in after['evidence'] for r in e['evidence_refs']])
        self.assertFalse(any(m['kind']=='self_appraisal' for m in after['speech_meanings']))

    def test_same_observation_survives_restart_new_question_observes_new_state(self):
        state,need=self.question();frame=self.k.meaning.frame(state,need)
        self.k.save(self.s,state,'snapshot_persisted',{})
        self.f.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.f.orch)
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']=='state-question')
        for root in state['needs']:
            if root.get('mode')=='inquiry':root.update(status='waiting',wait_reason='interest_no_longer_supported')
        self.k.save(self.s,state,'changed_interest_fixture',{})
        self.assertEqual(self.k.meaning.frame(state,need)['evidence'],frame['evidence'])
        state,new=self.question('new-question')
        self.assertNotIn('retained_concern',[e['observation'] for e in self.k.meaning.frame(state,new)['evidence']])

    def test_other_person_feelings_do_not_use_self_projection(self):
        state,need=self.question()
        need.update(predicate='feeling',quote='现在感觉如何')
        need['subject']=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        self.assertFalse(self.k.self_observation.applies(state,need))
        self.assertFalse(self.k.meaning.evidence(state,need))

    def test_thought_uses_last_private_act_before_arrival_even_with_an_open_goal(self):
        state,need=self.question('thought')
        need.update(predicate='current_thought',quote='你想到了什么')
        with self.k.db._get_connection() as conn:
            at=conn.execute('SELECT created_at FROM kernel_inputs WHERE source_id=?',('thought',)).fetchone()[0]
            for session,identifier,when in [(self.s,'before',at-1),(self.s,'after',at+1),('elsewhere','foreign',at-.1)]:
                event={'text':identifier,'source':'reading-'+identifier,'kind':'compare_readings'}
                conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                             (identifier,session,'private_study_advanced',json.dumps(event),when))
        evidence=self.k.meaning.evidence(state,need)
        self.assertEqual([e['observation'] for e in evidence],['experienced_mental_activity'])
        self.assertEqual(evidence[0]['evidence_refs'],['before','reading-before'])
        self.assertNotIn('decision_at_the_time',evidence[0])

    def test_feeling_query_does_not_treat_retained_work_as_affect(self):
        state,need=self.question()
        background=copy.deepcopy([n for n in state['needs'] if n.get('mode')=='inquiry'])
        need.update(predicate='feeling',quote='现在感觉如何')
        frame=self.k.meaning.frame(state,need)
        self.assertEqual(frame['evidence'],[])
        self.assertEqual(frame['stance'],'unknown')
        self.assertFalse(any(m['kind']=='self_appraisal' for m in frame['speech_meanings']))
        self.assertEqual([n for n in state['needs'] if n.get('mode')=='inquiry'],background)

    def test_no_need_and_fake_emotion_numbers_do_not_manufacture_a_concern(self):
        state,need=self.question()
        state['needs']=[need];state['primary']['tension']=[100]*5
        before=copy.deepcopy(state['primary'])
        evidence=self.k.meaning.evidence(state,need)
        self.assertEqual([e['observation'] for e in evidence],['current_attention'])
        self.assertEqual(state['primary'],before)

    def test_report_uses_ordinary_expression_path_without_llm(self):
        state,need=self.question()
        with (patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('no wording model')),
              patch.object(self.k.symbolizer,'interpret_expression',side_effect=AssertionError('no readback model'))):
            first=self.k.meaning.advance(self.s,state,need)
            state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']==need['id'])
            self.assertEqual(self.k.expression.check(need['draft'],need['expression_interpretation'],need['expression_frame']['speech_meanings']),[])
            second=self.k.meaning.advance(self.s,state,need)
        self.assertEqual(first['action'],'realize_kernel_meanings')
        self.assertEqual(second['action'],'express');self.assertEqual(second['model_calls'],0)
        self.assertNotIn('没有能确认',second['content'])

    def test_completed_current_state_question_is_not_an_automatic_subscription(self):
        state,need=self.question();need.update(answered_signature='old-report',status='satisfied',phase='expressed')
        self.k.save(self.s,state,'previous_reply_fixture',{})
        with patch.object(self.k.meaning,'frame',side_effect=AssertionError('do not reread completed self report')):
            self.k.meaning.reconcile(self.s)
        self.assertEqual(next(n for n in self.k.state(self.s)['needs'] if n['id']==need['id'])['status'],'satisfied')

    def test_waiting_aim_is_not_reported_as_executed_action(self):
        state,need=self.question()
        root=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        root.update(status='waiting',wait_reason='no_untried_contact')
        evidence=self.k.meaning.evidence(state,need)
        self.assertIn('暂时没有继续探索',''.join(e['text'] for e in evidence))
        self.assertFalse(any(e['observation']=='experienced_consequence' for e in evidence))

    def test_same_retained_aim_without_integrated_receipt_has_no_success_claim(self):
        self.f.f.read('observed.txt','植物需要水。','a')
        state,need=self.question()
        original=self.k.meaning.evidence(state,need)
        self.assertIn('experienced_consequence',[e['observation'] for e in original])
        need.pop('self_observation')
        for e in state['primary']['episodes'].values():e['status']='pending'
        changed=self.k.meaning.evidence(state,need)
        self.assertIn('retained_concern',[e['observation'] for e in changed])
        self.assertNotIn('experienced_consequence',[e['observation'] for e in changed])

    def test_observation_of_software_state_does_not_replace_bodily_question(self):
        state,need=self.question();need['domain']='embodied_experience'
        frame=self.k.meaning.frame(state,need)
        self.assertFalse(self.k.self_observation.applies(state,need))
        self.assertEqual([e['epistemic_status'] for e in frame['evidence']],['runtime_capability'])
