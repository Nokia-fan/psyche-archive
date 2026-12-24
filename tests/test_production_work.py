"""Production graph, ordinary IO, separate optional/required expression."""
import copy
import unittest
from pathlib import Path
from unittest.mock import patch
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_relational_concern as fixture


class ProductionWorkTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.RelationalConcernTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s;self.orch=self.f.orch
        self.f.retire_baseline()
        self.orch.ego.self_concept+='我珍惜联系。'
        self.k.adopt(self.s,'persona_connection_fixture','我是 phi，我珍惜联系。',{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'relations':[{'subject':'s','predicate':'values','value':'connection','mode':'reported',
                          'source':'personality_card','quote':'我珍惜联系'},
                         {'subject':'s','predicate':'values','value':'understanding','mode':'reported',
                          'source':'personality_card','quote':'我重视理解'}]},'explicit-persona-fixture')
        self.requests=[]
        def local_text(session,source,text,prompt,purpose,*args):
            self.assertEqual(purpose,'compose_local_work');self.requests.append((text,prompt))
            return {'status':'interpreted','call_id':'composition-fixture',
                    'proposal':{'title':'练习的间隙','body':'这是一段基于已有谈话的随笔：练习与停顿也能放在一起理解。'}}
        self.writer=patch.object(self.k.symbolizer,'_request',side_effect=local_text)
        self.writer.start();self.addCleanup(self.writer.stop)

    def offer(self,**kwargs):
        result=self.k.work.offer(self.s,'有空时可以选你关心的事情，写一小段文字保存在电脑上。','work-trial',**kwargs)
        return result['need_id']

    def root(self,nid):return next(n for n in self.k.state(self.s)['needs'] if n['id']==nid)

    def complete(self,nid):
        for _ in range(40):
            if self.root(nid).get('verified_receipt'):return
            self.k.advance(self.s)
        self.fail(str(self.root(nid)))

    def test_free_work_real_io_and_independent_share_candidate(self):
        nid=self.offer();self.complete(nid);state=self.k.state(self.s);root=self.root(nid)
        path=Path(state['entities'][root['artifact']]['path'])
        self.assertIn('练习与停顿',path.read_text(encoding='utf-8'))
        share=next(n for n in state['needs'] if n.get('origin_concern')==nid and n.get('response_kind')=='share_work')
        self.assertFalse(share['sharing_basis']['explicit_request'])
        self.assertEqual(share['expression_origin'],'kernel_work_relationship_opportunity')
        self.assertEqual(len(self.requests),1)
        self.assertNotIn('QQ',self.requests[0][0]);self.assertNotIn('分享',self.requests[0][0])
        self.assertEqual(root['work_spec']['deliver'],False)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("select count(*) from kernel_inputs where source_id='work-trial'").fetchone()[0],0)
            self.assertEqual(c.execute('select count(*) from outbound_messages').fetchone()[0],0)

    def test_completion_without_connection_orientation_does_not_offer_share(self):
        state=self.k.state(self.s)
        state['relations']=[r for r in state['relations'] if not(r['predicate']=='values' and r['value']=='connection')]
        self.k.save(self.s,state,'orientation_control',{})
        nid=self.offer();self.complete(nid)
        self.assertFalse(any(n.get('response_kind')=='share_work' and n.get('origin_concern')==nid for n in self.k.state(self.s)['needs']))

    def test_explicit_delivery_is_labelled_and_distinct_from_autonomy(self):
        nid=self.offer(kind='requested',literal='本次明确任务的记录。',deliver=True)
        state=self.k.state(self.s)
        self.assertIsNone(self.k.desire.describe(self.s,state,self.root(nid),{'operation':'compose_work'},state['primary'],state))
        self.complete(nid)
        state=self.k.state(self.s);share=next(n for n in state['needs'] if n.get('origin_concern')==nid and n.get('response_kind')=='share_work')
        self.assertTrue(share['sharing_basis']['explicit_request']);self.assertEqual(self.requests,[])
        self.assertIsNone(self.k.desire.describe(self.s,state,share,{'operation':'answer'},state['primary'],state))
        retention=next(n for n in state['needs'] if n['id']==self.root(nid)['retention_need'])
        self.assertIsNone(self.k.desire.describe(self.s,state,retention,{'operation':'observe'},state['primary'],state))

    def test_restart_does_not_recompose_or_rewrite_completed_work(self):
        nid=self.offer();self.complete(nid);before=self.root(nid)
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        with patch.object(self.k.symbolizer,'_request',side_effect=AssertionError('no repeated compose')):
            self.k.work.reconcile(self.s)
        self.assertEqual(self.root(nid)['verified_receipt'],before['verified_receipt'])
        self.assertEqual(self.root(nid)['composition_call'],before['composition_call'])

    def test_production_choices_use_persistent_concern_process(self):
        nid=self.offer();self.k.advance(self.s)
        state=self.k.state(self.s)
        self.assertIn(nid,state['concern_dynamics'])
        episodes=[e for e in state['primary']['episodes'].values() if e.get('concern_id')==nid]
        self.assertTrue(episodes)
        self.assertEqual(episodes[0]['investment']['process'],'persistent_concern_v1')

    def test_write_ack_does_not_offer_expression_before_readback(self):
        nid=self.offer(kind='requested',literal='读回之前不算完成。',deliver=True)
        for _ in range(10):
            result=self.k.advance(self.s)
            if result.get('action')=='write_file':break
        self.assertEqual(result['action'],'write_file')
        self.k.work.reconcile(self.s)
        self.assertFalse(self.root(nid).get('verified_receipt'))
        self.assertFalse(any(n.get('response_kind')=='share_work' and n.get('origin_concern')==nid for n in self.k.state(self.s)['needs']))

    def test_duplicate_opportunity_is_idempotent(self):
        nid=self.offer();self.assertEqual(self.offer(),nid)
        self.assertEqual(sum(n['id']==nid for n in self.k.state(self.s)['needs']),1)

    def test_verified_work_can_reach_expression_without_another_language_call(self):
        nid=self.offer();self.complete(nid)
        with patch.object(self.k.symbolizer,'_request',side_effect=AssertionError('composition already finished')):
            for _ in range(16):
                result=self.k.advance(self.s)
                if result.get('action')=='express':break
        self.assertEqual(result.get('action'),'express',str(result))
        share=next(n for n in self.k.state(self.s)['needs'] if n.get('response_kind')=='share_work' and n.get('origin_concern')==nid)
        self.assertTrue(share.get('expression_receipt'))
        self.assertFalse(share['sharing_basis']['explicit_request'])

    def test_opportunity_cannot_claim_explicit_delivery(self):
        with self.assertRaises(ValueError):self.offer(deliver=True)

    def test_language_metadata_is_not_a_failed_work_or_an_action_request(self):
        def extra_fields(*args):
            proposal={'title':'局部文字','body':'只记录已有材料。','type':'json_object','send_to':'someone_else'}
            args[-1](proposal)
            return {'status':'interpreted','call_id':'metadata-fixture','proposal':proposal}
        nid=self.offer()
        with patch.object(self.k.symbolizer,'_request',side_effect=extra_fields):self.complete(nid)
        self.assertEqual(self.root(nid)['draft'],{'title':'局部文字','body':'只记录已有材料。'})
        self.assertFalse(self.root(nid)['work_spec']['deliver'])


if __name__=='__main__':unittest.main()
