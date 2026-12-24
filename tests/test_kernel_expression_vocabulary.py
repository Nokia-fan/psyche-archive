import copy
import unittest
from psyche.kernel_expression_vocabulary import compile_vocabulary
from psyche.kernel_language_task import compile_task,language_view


class VocabularyTests(unittest.TestCase):
    def fixture(self):
        state={'self_id':'self','entities':{'self':{'id':'self','role':'self','name':'phi'},
               'peer':{'id':'peer','role':'interlocutor','name':'Lu'},'cup':{'id':'cup','name':'杯子'}},
               'assertions':[],'relations':[{'subject':'self','predicate':'values','value':v,'source_id':'card'} for v in ('understanding','connection')],
               'needs':[],'ongoing_attention':{}}
        need={'id':'ack','source_id':'incoming','subject':'peer','predicate':'conversation_turn','response_kind':'acknowledge_experience',
              'affective_basis':{'basis':{'curiosity':.9,'connection':.1},'after':{'valence':.2,'arousal':.3,'social_caution':.1},
                                 'disposition':{'curiosity':.4,'affiliation':.1},'ledger_source':'kernel_encounter:incoming'}}
        facts=[{'id':'object','kind':'sourced_content','text':'陶瓷','source_id':'incoming','required':True,
                'propositions':[{'subject_id':'cup','subject_role':'other','value':'陶瓷'}]},
               {'id':'person','kind':'sourced_content','text':'买了杯子','source_id':'incoming','required':True,
                'propositions':[{'subject_id':'peer','subject_role':'interlocutor','value':'买了杯子'}]},
               {'id':'feeling','kind':'self_appraisal','text':'对杯子有好奇','source_id':'appraisal:ack'},
               {'id':'process','kind':'self_action','text':'增加了已记录的对象信息','source_id':'appraisal:ack'}]
        frame={'question':'我买了个陶瓷杯。','evidence':[{'source_id':'incoming'}],'intent':'acknowledge_experience','stance':'supported'}
        return state,need,frame,facts

    def test_personality_changes_selected_focus_without_changing_truth(self):
        s,n,f,meanings=self.fixture();saved=copy.deepcopy(meanings)
        a,program=compile_vocabulary(s,n,f,meanings)
        n['affective_basis']['basis']={'curiosity':.1,'connection':.9}
        b,_=compile_vocabulary(s,n,f,meanings)
        self.assertEqual(a[0]['id'],'object');self.assertEqual(b[0]['id'],'person')
        self.assertEqual({m['id'] for m in a},{'person','object'});self.assertEqual({m['id'] for m in b},{'person','object'})
        self.assertEqual(meanings,saved);self.assertEqual(program['persona_sources'],['card'])

    def test_emotion_colors_grounded_units_instead_of_appending_a_feeling(self):
        s,n,f,m=self.fixture();a,first=compile_vocabulary(s,n,f,m)
        n['affective_basis']['after']={'valence':-.4,'arousal':.8,'social_caution':.9}
        b,second=compile_vocabulary(s,n,f,m)
        self.assertEqual(a,b)
        self.assertNotEqual(first['units'][0]['dimensions'],second['units'][0]['dimensions'])
        self.assertEqual(first['units'][0]['terms'],['杯子','陶瓷'])
        self.assertNotIn('feeling',{x['id'] for x in a})
        f.update(speech_meanings=a,vocabulary=first)
        wire=language_view(compile_task(s,n,f))
        self.assertEqual(wire['expression']['vocabulary']['units'][0]['meaning_id'],'object')
        self.assertNotIn('affect',wire['prelanguage'])

    def test_selected_relational_expression_can_still_express_standalone_feeling(self):
        s,n,f,m=self.fixture();n['response_kind']='relational_expression'
        selected,program=compile_vocabulary(s,n,f,m)
        self.assertIn('feeling',{x['id'] for x in selected})
        self.assertEqual(next(u for u in program['units'] if u['meaning_id']=='feeling')['function'],'standalone')

    def test_personality_focus_is_a_real_content_obligation(self):
        s,n,f,m=self.fixture()
        for meaning in m:meaning.pop('required',None)
        a,_=compile_vocabulary(s,n,f,m)
        n['affective_basis']['basis']={'curiosity':.1,'connection':.9}
        b,_=compile_vocabulary(s,n,f,m)
        self.assertEqual([x['id'] for x in a if x.get('required')],['object'])
        self.assertEqual([x['id'] for x in b if x.get('required')],['person'])
        self.assertFalse(any(x.get('required') for x in m))

    def test_current_correction_selects_the_whole_changed_attribute(self):
        s,n,f,_=self.fixture()
        s['assertions']=[{'id':i,'subject':'cup','predicate':'material','status':status}
                         for i,status in [('old','superseded'),('new','active'),('neg','active')]]
        n['affective_basis']['revised_claim_ids']=['old']
        n['appraisal']={'new_claim_ids':['new','neg']}
        catalog=[{'id':i,'claim_id':i,'kind':'sourced_content','source_id':'current','text':v}
                 for i,v in [('new','玻璃'),('neg','不是陶瓷')]]
        history={'id':'before','kind':'utterance_history','source_id':'old-event','text':'曾说是陶瓷'}
        selected,_=compile_vocabulary(s,n,f,[*catalog,history])
        self.assertEqual({m['id'] for m in selected if m.get('required')},{'new','neg'})
        self.assertNotIn(history,selected)
        selected,_=compile_vocabulary(s,n,f,[*catalog,{**history,'required':True}])
        self.assertIn('before',{m['id'] for m in selected})


if __name__=='__main__':unittest.main()
