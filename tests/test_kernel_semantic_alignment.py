import copy
import unittest
from psyche.kernel_semantic_alignment import DIMENSIONS,projection
from psyche.kernel_expression import KernelExpression


class AlignmentTests(unittest.TestCase):
    def test_copied_predicate_keeps_its_actor_across_registers(self):
        from psyche.kernel_semantic_alignment import direct_actor_conflict
        task={'referents':{'nodes':[{'id':'p','name':'Lu','role':'interlocutor'}]}}
        for verb in ('借','画','修理'):
            catalog=[{'id':'m','kind':'sourced_content','text':f'Lu{verb}的物品还在这里。','source_id':'event'}]
            for candidate in (f'我{verb}的物品还在这里。',f'我{verb}你的物品还在这里。'):
                self.assertEqual(direct_actor_conflict(candidate,catalog,task)['source_span'],'Lu'+verb)
            for candidate in (f'您{verb}的还在这里。',f'你说“我{verb}的还在这里”。','我听到了。'):
                self.assertIsNone(direct_actor_conflict(candidate,catalog,task))

    def fixture(self):
        text='渠道已接受，但没有已读回执。'
        catalog=[{'id':'receipt','kind':'self_action','text':text,'source_id':'actual-receipt'}]
        raw={'verdict':'preserved','segments':[{'text':text,'act':'statement','claims':[{'meaning_id':'receipt',
              'preserves':dict.fromkeys(DIMENSIONS,True)}]}]}
        return text,catalog,raw

    def test_each_preservation_dimension_is_required_even_with_valid_id(self):
        text,catalog,raw=self.fixture()
        self.assertFalse(KernelExpression.check(text,projection(raw,catalog),catalog))
        for dimension in DIMENSIONS:
            changed=copy.deepcopy(raw);changed['segments'][0]['claims'][0]['preserves'][dimension]=False
            with self.subTest(dimension=dimension):
                self.assertTrue(KernelExpression.check(text,projection(changed,catalog),catalog))

    def test_coverage_and_substantive_claim_checks_still_apply(self):
        text,catalog,raw=self.fixture()
        self.assertTrue(KernelExpression.check(text+'我好开心。',projection(raw,catalog),catalog))
        raw['segments'][0]['claims']=[]
        self.assertTrue(KernelExpression.check(text,projection(raw,catalog),catalog))

    def test_unknown_source_or_meaning_kind_cannot_be_adopted(self):
        text,catalog,raw=self.fixture()
        for ref in (None,'unknown'):
            raw['segments'][0]['claims'][0]['meaning_id']=ref
            self.assertTrue(KernelExpression.check(text,projection(raw,catalog),catalog))
        raw['segments'][0]['claims'][0]['meaning_id']='receipt';catalog[0]['kind']='unimplemented'
        self.assertTrue(KernelExpression.check(text,projection(raw,catalog),catalog))

    def test_missing_dimension_or_truthy_string_is_not_semantic_confirmation(self):
        text,catalog,raw=self.fixture()
        for value in ('true',1,None):
            changed=copy.deepcopy(raw);changed['segments'][0]['claims'][0]['preserves']['content']=value
            with self.assertRaises(ValueError):projection(changed,catalog)
        del raw['segments'][0]['claims'][0]['preserves']['content']
        with self.assertRaises(ValueError):projection(raw,catalog)

    def test_rejection_requires_an_actual_counterexample_and_unresolved_stays_distinct(self):
        text,catalog,_=self.fixture()
        for verdict in ('not_preserved','unresolved'):
            raw={'verdict':verdict,'counterexample':{'text':'没有已读回执','dimension':'certainty'}}
            result=projection(raw,catalog,text)
            self.assertEqual(result['verdict'],verdict)
            self.assertTrue(KernelExpression.check(text,result,catalog))
        raw['counterexample']['text']='not in the actual candidate'
        with self.assertRaises(ValueError):projection(raw,catalog,text)

    def test_compact_alignment_still_requires_all_dimensions_and_known_used_sources(self):
        text,catalog,_=self.fixture()
        raw={'verdict':'preserved','used_meaning_ids':['receipt'],'preserves':dict.fromkeys(DIMENSIONS,True)}
        self.assertFalse(KernelExpression.check(text,projection(raw,catalog,text),catalog))
        for dimension in DIMENSIONS:
            changed=copy.deepcopy(raw);changed['preserves'][dimension]=False
            self.assertTrue(KernelExpression.check(text,projection(changed,catalog,text),catalog))
        for refs in ([],['unknown'],[None]):
            raw['used_meaning_ids']=refs
            with self.assertRaises(ValueError):projection(raw,catalog,text)

    def test_json_response_transport_has_explicit_json_instruction(self):
        from psyche.kernel_semantic_alignment import PROMPT
        self.assertIn('json',PROMPT.lower())

    def test_guarded_verdict_needs_two_real_spans_and_an_open_premise(self):
        text='若潮水退去，你打算回岛。'
        catalog=[{'id':'plan','kind':'sourced_content','text':text,'source_id':'event','required':True}]
        raw={'verdict':'preserved','used_meaning_ids':['plan'],'preserves':dict.fromkeys(DIMENSIONS,True)}
        guard={'premise':'潮水退去','meaning_id':'plan'}
        with self.assertRaisesRegex(ValueError,'missing_conditional'):projection(raw,catalog,text,guard)
        raw['guard_reading']={'status':'hypothetical','premise_span':'若潮水退去','plan_span':'你打算回岛'}
        self.assertFalse(KernelExpression.check(text,projection(raw,catalog,text,guard),catalog))
        raw['guard_reading']['premise_span']='潮水一定退去'
        with self.assertRaisesRegex(ValueError,'missing_conditional'):projection(raw,catalog,text,guard)

    def test_greeting_and_explicit_imagination_are_not_removed_by_new_representation(self):
        raw={'verdict':'preserved','used_meaning_ids':[],'preserves':dict.fromkeys(DIMENSIONS,True),'act':'social'}
        self.assertFalse(KernelExpression.check('你好。',projection(raw,[],'你好。'),[]))
        raw.update(act='imagination',explicitly_marked=True)
        self.assertFalse(KernelExpression.check('假想有一座浮岛。',projection(raw,[],'假想有一座浮岛。'),[]))
        raw['explicitly_marked']=False
        with self.assertRaises(ValueError):projection(raw,[],'已有一座浮岛。')


if __name__=='__main__':unittest.main()
