"""Actual self records answer ordinary questions without a language planner."""
import time
import unittest
from unittest.mock import patch
from tests import test_production_desire as production
from tests import test_kernel_social as social
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class SelfActivityTests(unittest.TestCase):
    def setUp(self):
        self.f=production.ProductionDesireTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s

    def question(self,source='current-question',subject=None):
        self.k.ingest(self.s,source,'干嘛呢')
        with self.k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
        state=self.k.state(self.s)
        need={'id':source,'mode':'answer','subject':subject or state['self_id'],'predicate':'activity',
            'source_id':source,'quote':'干嘛呢','status':'open','last_selected':0,'failures':[],'depends_on':[]}
        state['needs'].append(need);self.k.save(self.s,state,'explicit_local_meaning_fixture',{})
        return need

    def test_actual_read_can_be_answered_and_sent_after_restart_without_llm(self):
        _,read=self.f.read('recent.txt','植物需要光照。','local-file')
        need=self.question();self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('no LLM wording')):
            state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']==need['id'])
            frame=self.k.meaning.frame(state,need)
            self.assertEqual(frame['stance'],'supported')
            self.assertIn(read['receipt_id'],[e['source_id'] for e in frame['evidence']])
            first=self.k.meaning.advance(self.s,state,need)
            self.assertEqual(first['action'],'realize_kernel_meanings')
            state=self.k.state(self.s);need=next(n for n in state['needs'] if n['id']==need['id'])
            sent=self.k.meaning.advance(self.s,state,need)
        self.assertEqual(sent['action'],'express');self.assertEqual(sent['model_calls'],0)
        self.assertIn('recent.txt',sent['content']);self.assertNotIn('没有能确认',sent['content'])
        self.assertNotIn('植物需要光照',sent['content'])

    def test_later_action_and_failed_action_do_not_become_past_success(self):
        _,read=self.f.read('later.txt','植物需要光照。','local-file');need=self.question()
        with self.k.db._get_connection() as c:c.execute('UPDATE actions SET timestamp=? WHERE action_id=?',(time.time()+600,read['receipt_id']))
        evidence=self.k.meaning.evidence(self.k.state(self.s),need)
        self.assertNotIn(read['receipt_id'],[e['source_id'] for e in evidence])
        with self.k.db._get_connection() as c:c.execute("UPDATE actions SET timestamp=?,status='failed' WHERE action_id=?",(time.time()-10,read['receipt_id']))
        self.assertNotIn(read['receipt_id'],[e['source_id'] for e in self.k.meaning.evidence(self.k.state(self.s),need)])

    def test_other_individuals_work_and_other_persons_activity_are_not_self_evidence(self):
        _,read=self.f.read('other.txt','植物需要光照。','local-file');need=self.question()
        with self.k.db._get_connection() as c:c.execute("UPDATE actions SET session_id='another-individual' WHERE action_id=?",(read['receipt_id'],))
        self.assertNotIn(read['receipt_id'],[e['source_id'] for e in self.k.meaning.evidence(self.k.state(self.s),need)])
        state=self.k.state(self.s);person=next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
        need['subject']=person
        self.assertEqual(self.k.meaning.evidence(state,need),[])

    def test_no_prior_operation_can_report_attending_without_inventing_a_hobby(self):
        need=self.question();evidence=self.k.meaning.evidence(self.k.state(self.s),need)
        self.assertEqual([e['actual_operation'] for e in evidence],['attend_message'])

    def test_actual_recent_message_is_activity_but_queued_message_is_not(self):
        _,read=self.f.read('earlier.txt','植物需要光照。','local-file')
        with self.k.db._get_connection() as c:
            binding=c.execute('SELECT * FROM session_bindings WHERE internal_session_id=?',(self.s,)).fetchone()
            now=time.time()
            for oid,status,when in [('sent','accepted',now),('queued','queued',now+.01)]:
                c.execute('INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,source_event_id,content,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                    (oid,self.s,binding['sender_id'],binding['channel'],'earlier-source','刚才的真实回复',status,when,when))
        need=self.question();evidence=self.k.meaning.evidence(self.k.state(self.s),need)
        self.assertEqual(evidence[0]['source_id'],'sent')
        self.assertIn('刚给你回了消息',evidence[0]['text'])
        self.assertNotIn('queued',[e['source_id'] for e in evidence])


class IdentityTests(unittest.TestCase):
    def test_legacy_bound_name_recovers_its_binding_source_not_latest_question(self):
        f=social.SocialKernelTests();f.setUp();self.addCleanup(f.doCleanups);f.memory()
        state=f.k.state(f.session);person=next(e for e in state['entities'].values() if e.get('role')=='interlocutor')
        person.pop('identity_source_id',None);person['source_id']='latest-question'
        self.assertEqual(f.k.social.binding_source(f.session,person),'fixture-binding')

    def test_identity_attribute_uses_bound_name_and_relationship_without_model(self):
        f=social.SocialKernelTests();f.setUp();self.addCleanup(f.doCleanups);f.memory()
        k=f.k;s=f.session;k.adopt(s,'who','我是谁',{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'identity','mode':'answer','quote':'我是谁'}]},'local-meaning-fixture')
        f.orch.local_kernel=k=LocalCognitiveKernel(f.orch);f.orch.ego.config.remote_calls_enabled=False
        with patch.object(k.symbolizer,'realize',side_effect=AssertionError('no LLM identity')):
            result=k.advance(s)
        self.assertEqual(result['action'],'express');self.assertIn('Lu',result['content']);self.assertIn('主人',result['content'])
        saved=next(n for n in k.state(s)['needs'] if n.get('predicate')=='identity')
        self.assertIn('fixture-binding',saved['evidence_refs'])
        self.assertEqual(result['model_calls'],0)
        with f.orch.db._get_connection() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE session_id=? AND role='assistant'",(s,)).fetchone()[0],1)
        self.assertFalse(k.advance(s)['handled'])

    def test_another_bound_person_does_not_inherit_owner_relationship(self):
        f=social.SocialKernelTests();f.setUp();self.addCleanup(f.doCleanups);f.memory()
        k=f.k;s=f.session;state=k.state(s)
        person=next(e for e in state['entities'].values() if e.get('role')=='interlocutor');person['name']='小麦'
        state['relations']=[r for r in state['relations'] if r['predicate']!='relationship']
        k.save(s,state,'different_bound_person_fixture',{})
        need={'id':'peer-who','subject':person['id'],'predicate':'identity','mode':'answer','source_id':'who','quote':'我是谁','status':'open'}
        result=k.social.answer(s,state,need)
        self.assertEqual(result['content'],'你是小麦。')


if __name__=='__main__':unittest.main()
