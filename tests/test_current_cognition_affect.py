"""Kernel controls with explicit interpretation fixtures; no paid model calls."""
import time
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche.kernel_encounter_affect import appraise, selected_meaning
from psyche.situation_engine import AffectState
from psyche.local_symbolization import validate_structure


class CurrentCognitionTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.session=self.f.orch.cognition.web_session()
        self.k.prepare_session(self.session)
        remote=patch('urllib.request.urlopen',side_effect=AssertionError('No LLM in control tests'))
        remote.start();self.addCleanup(remote.stop)

    def adopt(self,source,entity,attributes):
        text='；'.join(value for _,value,_ in attributes)
        self.k.adopt(self.session,source,text,{'entities':[entity], 'assertions':[
            {'subject':entity['id'],'predicate':p,'value':v,'quote':v,'mode':'reported','state_scope':scope}
            for p,v,scope in attributes]},'fixture-'+source)
        return self.k.state(self.session)

    def test_same_object_revision_plan_history_and_restart(self):
        s=self.adopt('arrive',{'id':'v','name':'这辆车','kind':'concept','new_instance':True,'referent_kind':'individual'},
                     [('color','红色','current'),('location','车库','current')])
        obj=next(e for e in s['entities'].values() if e.get('name')=='这辆车')
        s=self.adopt('name',{**obj,'surface':'小蓝','quote':'小蓝'},[('name','小蓝','current')])
        s=self.adopt('correct',obj,[('color','蓝色，不是红色','current')])
        s=self.adopt('plan',obj,[('planned_action','明天开到公园，尚未出发','plan')])
        need={'subject':obj['id'],'predicate':'memory','recall':{'terms':['小蓝'],'view':'current'},'source_id':'query'}
        facts=self.k.meaning.evidence(s,need)
        self.assertEqual({e['value'] for e in facts},{'蓝色，不是红色','车库','小蓝','明天开到公园，尚未出发'})
        old=next(c for c in s['assertions'] if c['value']=='红色')
        self.assertEqual(old['status'],'superseded');self.assertIsNotNone(old['superseded_by'])
        historic=self.k.meaning.evidence(s,{**need,'recall':{'terms':['小蓝'],'view':'history'}})
        self.assertTrue(any(e['value']=='红色' for e in historic))
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        self.assertEqual(facts,self.k.meaning.evidence(self.k.state(self.session),need))

    def test_two_explicit_new_individuals_with_same_name_do_not_merge(self):
        self.adopt('first',{'id':'x','name':'同名','kind':'concept','new_instance':True},[('location','甲处','current')])
        s=self.adopt('second',{'id':'x','name':'同名','kind':'concept','new_instance':True},[('location','乙处','current')])
        self.assertEqual(len({c['subject'] for c in s['assertions']}),2)

    def test_coassertions_are_atomic_and_replay_does_not_erase_a_clause(self):
        s=self.adopt('first',{'id':'x','name':'杯子','kind':'concept','new_instance':True},[('material','玻璃','current')])
        obj=next(e for e in s['entities'].values() if e.get('name')=='杯子')
        attrs=[('material','陶瓷','current'),('material','不是玻璃','current')]
        for _ in range(2):
            s=self.adopt('correction',obj,attrs)
            self.assertEqual({c['value'] for c in s['assertions'] if c['status']=='active'},{'陶瓷','不是玻璃'})
        self.assertEqual(next(c for c in s['assertions'] if c['value']=='玻璃')['status'],'superseded')
        s=self.adopt('later',obj,[('material','金属','current')])
        self.assertEqual({c['value'] for c in s['assertions'] if c['status']=='active'},{'金属'})

    def test_different_excerpt_of_same_source_does_not_manufacture_new_knowledge(self):
        text='杯子是玻璃做的。'
        proposal={'entities':[{'id':'cup','kind':'concept','name':'杯子','new_instance':True}],
                  'assertions':[{'subject':'cup','predicate':'material','value':'玻璃','mode':'reported',
                                 'state_scope':'current','quote':'玻璃'}]}
        self.k.adopt(self.session,'source',text,proposal,'first')
        state=self.k.state(self.session);before=state['assertions'][0]['id']
        obj=state['entities'][state['assertions'][0]['subject']]
        proposal['entities']=[obj];proposal['assertions'][0].update(subject=obj['id'],quote=text)
        self.k.adopt(self.session,'source',text,proposal,'second')
        claims=self.k.state(self.session)['assertions']
        self.assertEqual(len(claims),1);self.assertEqual(claims[0]['id'],before)
        self.assertEqual(claims[0]['status'],'active');self.assertIn(text,claims[0]['supporting_quotes'])

    def test_compound_understanding_does_not_oscillate_with_clause_order(self):
        from psyche.kernel_attention import update_understanding
        concern={}
        claims=[{'id':v,'subject':'cup','predicate':'material','value':v,'attribution':'peer',
                 'state_scope':'current','source_id':'source'} for v in ('陶瓷','不是玻璃')]
        novel,_,keys=update_understanding(concern,claims)
        self.assertEqual(set(novel),{'陶瓷','不是玻璃'})
        concern['expressed']=keys
        for rows in (list(reversed(claims)),claims):
            novel,unshared,_=update_understanding(concern,rows)
            self.assertEqual(novel,[]);self.assertEqual(unshared,[])
        novel,_,_=update_understanding(concern,[{**claims[0],'id':'metal','value':'金属'}])
        self.assertEqual(novel,['metal'])

    def test_current_observation_date_is_not_expiry_or_future_plan(self):
        proposal={'assertions':[{'state_scope':'current','time_ref':{'days_ago':0},'context':{'time':'今天'},'quote':'今天'}]}
        s=self.k.state(self.session)
        self.k.concepts.prepare_contexts(s,proposal,'今天','dated','fixture')
        self.assertNotIn('time',proposal['assertions'][0].get('context',{}))
        self.assertIn('time_basis',proposal['assertions'][0])

    def test_later_object_grounding_recovers_prior_event_without_replacing_newer_fact(self):
        self.k.ingest(self.session,'earlier','杯子在柜里。')
        self.k.ingest(self.session,'later','它叫阿白。')
        proposal={'entities':[{'id':'cup','kind':'concept','name':'阿白','new_instance':True}],
            'assertions':[{'subject':'cup','predicate':'location','value':'柜里','state_scope':'current',
                           'mode':'reported','quote':'杯子在柜里。','source_ref':'earlier'}]}
        self.k.adopt(self.session,'later','它叫阿白。',proposal,'fixture')
        state=self.k.state(self.session)
        recovered=next(a for a in state['assertions'] if a['value']=='柜里')
        self.assertEqual(recovered['source_id'],'earlier')
        self.assertEqual(recovered['source_kind'],'historical_external')
        entity=state['entities'][recovered['subject']]
        self.adopt('moved',entity,[('location','窗边','current')])
        # Replay cannot make the historical location current again.
        proposal['entities']=[entity];proposal['assertions'][0]['subject']=entity['id']
        self.k.adopt(self.session,'later','它叫阿白。',proposal,'replay-fixture')
        state=self.k.state(self.session)
        active=[a['value'] for a in state['assertions'] if a['status']=='active']
        self.assertEqual(active,['窗边'])

    def prepare_affect(self):
        s=self.k.state(self.session)
        person=next(e['id'] for e in s['entities'].values() if e.get('role')=='interlocutor')
        s['self_id']='self'
        s['relations']=[{'subject':'self','predicate':'values','value':v,'source_id':'card','status':'active'} for v in ('understanding','connection')]
        s['relations'].append({'subject':'self','predicate':'relationship','value':person,'label':'主人','source_id':'card','status':'active'})
        return s

    def test_affect_changes_selected_expression_mode_not_object_truth(self):
        s=self.prepare_affect();store=self.f.orch.situation_engine.store
        store.save_affect_state(AffectState(0,.2,.05,0))
        warm=appraise(self.k,s,{'source_id':'a'},[],novel=['new'])
        store.save_affect_state(AffectState(-.6,.8,.95,0))
        careful=appraise(self.k,s,{'source_id':'b'},[],novel=['new'])
        self.assertEqual(warm['decision'],'engaged_acknowledgment')
        self.assertEqual(careful['decision'],'careful_acknowledgment')
        self.assertIsNotNone(selected_meaning(warm));self.assertIsNone(selected_meaning(careful))
        self.assertEqual(s.get('assertions',[]),[])

    def test_personality_pause_and_replay_affect_decision(self):
        s=self.prepare_affect();need={'source_id':'one'}
        first=appraise(self.k,s,need,[],novel=['new'])
        again=appraise(self.k,s,need,[],novel=['new'])
        self.assertEqual(first,again)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM affect_event_ledger WHERE source_event_id='kernel_encounter:one'").fetchone()[0],1)
        paused=appraise(self.k,s,{'source_id':'pause'},[],novel=['new'],preference='silence')
        self.assertEqual(paused['decision'],'retain_for_later')
        s['relations']=[]
        plain=appraise(self.k,s,{'source_id':'no-card'},[],novel=['new'])
        self.assertEqual(plain['basis']['curiosity'],0)
        self.assertEqual(plain['basis']['connection'],0)

    def test_remembered_affect_changes_caution_without_overriding_a_request_for_space(self):
        state = self.prepare_affect()
        store = self.f.orch.situation_engine.store
        def rate(source, pleasure, discomfort, preference='unspecified'):
            store.save_affect_state(AffectState(0, .2, .5, time.time()))
            recalled = {'id':'memory-of-'+source, 'feeling':{'pleasure':pleasure,'discomfort':discomfort,'arousal':.1}}
            with patch.object(self.k.relational_affect, 'internal_feeling', return_value=recalled) as read:
                result = appraise(self.k, state, {'source_id':source}, [], session=self.session, preference=preference)
            self.assertEqual(read.call_args.kwargs['source_id'], source)
            self.assertEqual(result['basis']['internal_feeling_source'], recalled['id'])
            return result
        warm = rate('one', .2, 0.)
        guarded = rate('two', 0., .2)
        self.assertGreater(guarded['disposition']['caution'] - warm['disposition']['caution'], .19)
        self.assertGreater(warm['disposition']['affiliation'], guarded['disposition']['affiliation'])
        self.assertEqual(rate('three', .2, 0., 'silence')['decision'], 'retain_for_later')

    def test_plan_time_normalizes_locally_and_retains_actor_object_link(self):
        proposal={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'},
                              {'id':'x','kind':'concept','name':'阿白'}],
            'assertions':[{'subject':'p','predicate':'planned_action','value':'明天移动阿白','quote':'明天移动阿白',
                           'state_scope':'plan','mode':'reported','context':{'time_ref':{'days_ago':-1}}}]}
        validate_structure(proposal)
        a=proposal['assertions'][0]
        self.assertEqual(a['time_ref'],{'days_ago':-1});self.assertEqual(a['context'],{})
        self.assertEqual(a['object_refs'],['x'])

    def test_compound_recall_combines_current_object_and_actor_plan(self):
        s=self.adopt('new',{'id':'o','kind':'concept','name':'杯子','new_instance':True},[('category','瓷杯','current'),('location','柜里','current')])
        obj=next(e for e in s['entities'].values() if e.get('name')=='杯子')
        person=next(e for e in s['entities'].values() if e.get('role')=='interlocutor')
        s=self.adopt('future',person,[('planned_action','明天挪到窗边','plan')])
        first={'id':'one','source_id':'q','subject':obj['id'],'predicate':'memory','mode':'answer','status':'open',
               'quote':'杯子在哪，我打算做什么？','recall':{'terms':['杯子'],'view':'current','attributes':['location']}}
        second={**first,'id':'two','subject':person['id'],'recall':{'terms':[],'view':'current','attributes':['planned_action']}}
        s['needs']=[first,second];first['memory_members']=['two']
        ev=self.k.meaning.evidence(s,first)
        self.assertEqual({e['value'] for e in ev},{'柜里','明天挪到窗边'})
        gap=self.k.meaning.evidence(s,{**second,'recall':{'terms':[],'view':'current','attributes':['unknown_attribute']}})
        self.assertEqual(gap[0]['knowledge_gap'],'unknown_attribute')
        first.pop('memory_members')
        self.k.save(self.session,s,'fixture_compound_question',{})
        with patch.object(self.k.symbolizer,'realize',return_value={'status':'language_pending'}):
            result=self.k.meaning.advance(self.session,s,first)
        self.assertEqual(result['action'],'await_expression_language')
        stored=self.k.state(self.session)
        leader=next(n for n in stored['needs'] if n['id']=='one')
        member=next(n for n in stored['needs'] if n['id']=='two')
        self.assertEqual(leader['memory_members'],['two'])
        self.assertEqual(member['phase'],'coalesced')
        self.assertEqual({e['value'] for e in leader['expression_frame']['evidence']},{'柜里','明天挪到窗边'})
        leader['expression_mismatch']=['expression_not_preserved:content:unsupported judgement']
        leader['unadopted_expressions']=[{'text':'unsupported judgement','reason':leader['expression_mismatch']}]
        retained=self.k.meaning.frame(stored,leader)
        wire=self.k.symbolizer.realization_frame(retained)
        self.assertEqual(wire['rejected_candidates'],leader['unadopted_expressions'])

    def test_required_answer_facets_cannot_be_satisfied_by_one_partial_claim(self):
        from psyche.kernel_expression import KernelExpression
        catalog=[{'id':m,'kind':'sourced_content','text':m,'source_id':'s','required':True} for m in ['a','b']]
        projection={'segments':[{'text':'answer','act':'statement','claims':[{'meaning_id':'a','kind':'reported_utterance','match':'entailed'}]}]}
        self.assertIn('missing_required_meaning:b',KernelExpression.check('answer',projection,catalog))

    def test_equal_words_keep_different_subjects_predicates_and_scopes(self):
        s=self.k.state(self.session)
        s['entities'].update({'cup':{'id':'cup','kind':'concept','name':'杯子'},'peer':{'id':'peer','kind':'person','role':'interlocutor','name':'Lu'}})
        s['assertions']=[{'id':'name','subject':'cup','predicate':'name','value':'小白','quote':'给杯子取名小白','source_id':'s',
                          'status':'active','attribution':'peer','state_scope':'current'},
                         {'id':'named','subject':'peer','predicate':'named','value':'小白','quote':'给杯子取名小白','source_id':'s',
                          'status':'active','attribution':'peer','state_scope':'event'}]
        frame={'question':'给杯子取名小白','intent':'acknowledge_experience','stance':'supported',
               'evidence':[{'source_id':'s','claim_id':a['id'],'text':a['value'],'quote':a['quote']} for a in s['assertions']]}
        meanings=self.k.expression.meanings(s,{'id':'n','predicate':'conversation_turn'},frame)
        selected=[m for m in meanings if m['kind']=='sourced_content']
        self.assertEqual(len(selected),2);self.assertEqual(len({m['id'] for m in selected}),2)
        self.assertEqual({p['predicate'] for m in selected for p in m['propositions']},{'name','named'})
        self.assertEqual({p['state_scope'] for m in selected for p in m['propositions']},{'current','event'})

    def test_wire_reference_compression_is_lossless_and_does_not_touch_prose(self):
        import json
        from psyche.local_language_wire import encode,map_values
        value={'id':'object_123456789abcdef','quote':'原话含 object_123456789abcdef，不是引用字段。',
               'refs':['object_123456789abcdef','web_123456789abcdef'],'existing':'ref_0'}
        wire,back=encode(json.dumps(value,ensure_ascii=False))
        self.assertEqual(map_values(json.loads(wire),back),value)
        self.assertEqual(json.loads(wire)['quote'],value['quote'])
        self.assertEqual(json.loads(wire)['existing'],'ref_0')
        literal={'id':'object_123456789abcdef','fragment':'object_123456789abcdef','value':'object_123456789abcdef'}
        wire,back=encode(json.dumps(literal))
        self.assertEqual(json.loads(wire)['fragment'],literal['fragment'])
        self.assertEqual(json.loads(wire)['value'],literal['value'])
        self.assertEqual(map_values(json.loads(wire),back),literal)


if __name__=='__main__':unittest.main()
