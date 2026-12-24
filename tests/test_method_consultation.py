import unittest
from unittest.mock import patch
from tests import test_kernel_requests as fixture
from psyche.kernel_expression import KernelExpression


class MethodConsultationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session
        self.f.orch.ego.self_concept+='我重视理解。'
        self.k.adopt(self.s,'understanding','我重视理解。',{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'relations':[{'subject':'s','predicate':'values','value':'understanding','source':'personality_card',
                'mode':'reported','quote':'我重视理解'}]},'fixture')
        text='有没有整理笔记的办法？'
        self.f.f.accept('question',text,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','predicate':'note_taking_method','mode':'answer','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'question'}]})
        self.state=self.k.state(self.s)
        self.need=next(n for n in self.state['needs'] if n['source_id']=='question')

    def prepare(self,scope='general_method',methods=None):
        proposal={'scope':scope,'question_quote':self.need['quote'],
            'methods':methods if methods is not None else ['可以先记录关键词，之后再补全。']}
        def request(*args):
            args[-1](proposal)
            return {'status':'interpreted','call_id':'method-test','proposal':proposal}
        with patch.object(self.k.symbolizer,'_request',side_effect=request) as model:
            result=self.k.meaning.advance(self.s,self.state,self.need)
        return result,model

    def test_candidate_enters_kernel_before_wording_and_has_provenance(self):
        self.need.update(draft='我不知道。',phase='interpret_expression')
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('must integrate first')):
            result,model=self.prepare()
        self.assertEqual(result['action'],'consider_method_proposal');self.assertEqual(model.call_count,1)
        self.assertNotIn('draft',self.need)
        frame=self.k.meaning.frame(self.state,self.need)
        self.assertEqual(frame['intent'],'offer_considered_method')
        self.assertEqual(frame['stance'],'supported')
        item=next(m for m in frame['speech_meanings'] if m['kind']=='recommendation')
        self.assertEqual(item['source_id'],'model_proposal:method-test')
        self.assertEqual(item['certainty'],'unverified_method')
        self.assertEqual(item['performed_by'],'not_performed')
        self.assertFalse(any(m['kind']=='self_orientation' for m in frame['speech_meanings']))
        self.assertTrue(any(r['value']=='understanding' for r in self.k.social.active(self.state,'values')))
        self.assertEqual(self.f.f.messages(),[])

    def test_suggestion_cannot_license_personal_history_guarantee_or_commitment(self):
        self.prepare();catalog=self.k.meaning.frame(self.state,self.need)['speech_meanings']
        item=next(m for m in catalog if m['kind']=='recommendation')
        for kind in ('self_history','self_action','self_feeling','external_fact','commitment'):
            self.assertTrue(KernelExpression.check('声称已做过或已证实。',{'segments':[{
                'text':'声称已做过或已证实。','act':'statement',
                'claims':[{'kind':kind,'meaning_id':item['id'],'match':'entailed'}]}]},catalog))
        self.assertEqual(KernelExpression.check(item['text'],{'segments':[{'text':item['text'],'act':'statement',
            'claims':[{'kind':'recommendation','meaning_id':item['id'],'match':'entailed'}]}]},catalog),[])

    def test_personal_experience_scope_keeps_unknown_instead_of_substituting_advice(self):
        self.prepare('personal_experience',[])
        self.assertEqual(self.need['method_consultation']['selected'],[])
        self.assertEqual(self.k.meaning.frame(self.state,self.need)['stance'],'unknown')

    def test_invalid_proposal_is_not_adopted(self):
        with self.assertRaises(ValueError):self.prepare('personal_experience',['伪造自己的经历'])
        self.assertNotIn('method_consultation',self.need)

    def test_memory_or_emotion_question_does_not_consult_generic_methods(self):
        for predicate in ('memory','feeling','identity','relationship'):
            self.need['predicate']=predicate
            self.assertFalse(self.k.meaning.method_consultation.eligible(self.state,self.need,{'stance':'unknown'}))

    def test_available_source_is_read_before_generic_method_consultation(self):
        self.state['entities']['source']={'id':'source','kind':'file','path':'notes.txt','topics':[self.need['subject']]}
        self.assertFalse(self.k.meaning.method_consultation.eligible(self.state,self.need,{'stance':'unknown'}))
        self.state['needs'].append({'id':'read','subject':'source','parent_need':self.need['id'],'status':'open'})
        self.assertFalse(self.k.meaning.method_consultation.eligible(self.state,self.need,{'stance':'unknown'}))

    def test_restart_reuses_selected_method_without_another_consultation(self):
        self.prepare();self.f.restart();self.k=self.f.k
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['source_id']=='question')
        with patch.object(self.k.symbolizer,'_request',side_effect=AssertionError('already integrated')):
            self.assertIsNone(self.k.meaning.method_consultation.prepare(self.s,state,need,self.k.meaning.frame(state,need)))
        self.assertEqual(need['method_consultation']['call_id'],'method-test')

    def test_transport_retry_preserves_question_and_does_not_remove_draft(self):
        self.need['draft']='旧草稿'
        with patch.object(self.k.symbolizer,'_request',return_value={'status':'language_pending'}):
            result=self.k.meaning.advance(self.s,self.state,self.need)
        self.assertEqual(result['action'],'await_method_consultation')
        self.assertEqual(self.need['draft'],'旧草稿')
        self.assertNotIn('method_consultation',self.need)

    def test_ready_method_can_be_adopted_locally_while_other_model_work_is_busy(self):
        from unittest.mock import Mock
        self.k.symbolizer.jobs=Mock()
        self.k.symbolizer.jobs.has_ready.return_value=True
        self.assertTrue(self.k.can_advance_locally(self.state,self.need,self.s))
        material=self.k.symbolizer.jobs.has_ready.call_args.args[0]
        self.assertEqual(material['purpose'],'propose_local_method')
        self.assertEqual(material['source_id'],'method:question')


if __name__=='__main__':unittest.main()
