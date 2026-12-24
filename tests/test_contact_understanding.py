"""Actual local reads, explicit local-language fixtures, no live API/messages."""
import copy
import json
import unittest
from unittest.mock import patch
from tests import test_experiential_continuity as fixture


def finish_reference(k,session,receipt=None,*,relation='same_object',name=None,kind='生物',value=None,predicate='finding'):
    """Supply the declared meaning fixture; never pretend this is an API call."""
    state=k.state(session)
    record=next(r for r in reversed(list(state.get('contact_understandings',{}).values()))
        if (not receipt or r['receipt_id']==receipt) and r['status']=='pending')
    p=record['payload'];text=p['source']['text']
    proposal={'object':{'name':name or p['focus']['name'],'kind':kind,'quote':text},'relation':relation,
        'basis':[{'source_id':p['receipt_id'],'quote':text}]+p['focus']['grounds']+[
            {'source_id':e['source_id'],'quote':e['quote']} for e in p['focus']['lived_links']],
        'facts':[{'predicate':predicate,'value':value or text,'quote':text}]}
    k.referents.adopt(session,record['request_id'],proposal,'explicit-local-reference-fixture')
    with k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(record['request_id'],))
    return record['request_id']


class ReferenceProcessTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ContinuityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session;self.f.persona()

    def read(self,text='植物是一款模拟种植的软件。'):
        self.f.offer('named.txt',text);return self.k.advance(self.s)

    def state_need(self):
        s=self.k.state(self.s);return s,next(n for n in s['needs'] if n.get('mode')=='inquiry')

    def test_name_hit_is_perception_not_understanding_or_permission_to_share(self):
        result=self.read();s,n=self.state_need()
        self.assertGreater(result['gain'],0)  # raw sensory novelty remains available
        self.assertEqual(self.k.referents.knowledge(s,n),{})
        self.assertIsNone(self.k.referents.delta(s,n,next(iter(n['knowledge'].values())),{'last_material':'植物的叶片','understood_units':[]}))
        self.assertTrue(s['contact_understandings'])

    def test_same_name_objects_stay_distinct_and_false_association_does_not_open_search(self):
        r=self.read();finish_reference(self.k,self.s,r['receipt_id'],relation='different_object',kind='软件')
        s,n=self.state_need();ref=next(iter(s['contact_understandings'].values()))
        self.assertNotEqual(n['topic'],ref['referent']);self.assertEqual(s['entities'][n['topic']]['name'],s['entities'][ref['referent']]['name'])
        self.assertEqual(self.k.referents.knowledge(s,n),{})
        self.assertFalse(any(e['value']==ref['referent'] for e in self.k.continuity.focused_edges(s,n)))
        self.assertTrue(n['knowledge'])  # no deleted experience or banned word

    def test_real_feedback_can_make_an_analogy_open_a_new_actual_search_after_restart(self):
        result=self.read();finish_reference(self.k,self.s,result['receipt_id'],relation='different_object',name='植物软件',kind='软件')
        s,n=self.state_need();item=next(iter(n['knowledge'].values()));old=copy.deepcopy(next(iter(s['contact_understandings'].values())))
        s['entities']['software']={'id':'software','kind':'concept','name':'植物软件'}
        s['relations'].append({'subject':n['topic'],'predicate':'associated_with','value':'software','mode':'reported','status':'active',
            'source_id':'peer-comparison','quote':'植物软件里的叶片形状是按真实植物画的。'})
        self.k.save(self.s,s,'actual_peer_meaning_fixture',{})
        s,n=self.state_need();_,created=self.k.referents.request(self.s,s,n,item);self.assertTrue(created)
        self.k.save(self.s,s,'reference_context_changed',{})
        finish_reference(self.k,self.s,result['receipt_id'],relation='analogy',name='植物软件',kind='软件')
        from psyche.local_cognitive_kernel import LocalCognitiveKernel
        self.f.orch.local_kernel=self.k=LocalCognitiveKernel(self.f.orch)
        s,n=self.state_need();self.assertEqual(s['contact_understanding_history'][-1]['relation'],old['relation'])
        self.assertTrue(self.k.referents.knowledge(s,n))
        self.f.orch.dyn_params.enable_kernel_web_discovery=True
        # Original search has actually exhausted its fixture results. The newly
        # grounded analogy exposes the second object, not another name match.
        n['discoveries']=[{'topic':n['topic'],'receipt_id':'fixture-search','resources':[],'next_offset':None}]
        n['status']='open';self.k.save(self.s,s,'completed_original_search_fixture',{})
        response={'success':True,'status':'success','result':{'body':json.dumps({'query':{'search':[]}})}}
        execute=self.f.orch.tools.execute
        with patch.object(self.f.orch.tools,'execute',side_effect=lambda name,params,**kw:
                response if name=='web_fetch' else execute(name,params,**kw)) as tool:
            for _ in range(10):
                actual=self.k.advance(self.s)
                if actual.get('action')=='discover_interest_sources':break
        self.assertEqual(actual['action'],'discover_interest_sources');self.assertIn('%E8%BD%AF%E4%BB%B6',tool.call_args.args[1]['url'])
        self.assertEqual(actual['model_calls'],0)

    def test_understanding_delta_preserves_before_after_and_does_not_repeat_same_fact(self):
        r=self.read('植物叶片利用光能。');finish_reference(self.k,self.s,r['receipt_id'],value='叶片利用光能',predicate='energy_source')
        s,n=self.state_need();item=next(iter(n['knowledge'].values()));concern={'last_material':'我在观察叶片','understood_units':[]}
        delta=self.k.referents.delta(s,n,item,concern)
        self.assertEqual(delta['before'],'我在观察叶片');self.assertEqual(delta['after']['value'],'植物叶片利用光能。')
        self.assertIn('我在观察叶片',delta['text']);concern['understood_units'].append(delta['unit'])
        self.assertIsNone(self.k.referents.delta(s,n,item,concern))

    def test_restart_does_not_repeat_understanding_call_without_new_experience(self):
        r=self.read('植物叶片利用光能。');finish_reference(self.k,self.s,r['receipt_id'])
        from psyche.local_cognitive_kernel import LocalCognitiveKernel
        self.k=LocalCognitiveKernel(self.f.orch);s,n=self.state_need()
        _,created=self.k.referents.request(self.s,s,n,next(iter(n['knowledge'].values())))
        self.assertFalse(created)

    def test_interpreter_receives_local_identity_context_not_a_global_action_task(self):
        self.read();s,n=self.state_need();record=next(iter(s['contact_understandings'].values()))
        with patch.object(self.k.symbolizer,'_request',return_value={'status':'model_paused'}) as call:
            self.k.referents.interpret(self.s,record['request_id'],json.dumps(record['payload'],ensure_ascii=False))
        payload=json.loads(call.call_args.args[2]);self.assertEqual(payload['focus']['grounds'][0]['source_id'],n['source_id'])
        self.assertNotIn('needs',payload);self.assertNotIn('actions',payload)
        validate=call.call_args.args[-1]
        with self.assertRaises(ValueError):validate({'object':{'name':'植物','kind':'软件','quote':'伪造原文'},'relation':'same_object','facts':[],'basis':[]})

    def test_unit_references_restore_original_text_and_identity_stays_separate_from_analogy(self):
        self.read();s,n=self.state_need();record=next(iter(s['contact_understandings'].values()))
        payload=copy.deepcopy(record['payload'])
        payload['focus']['lived_links']=[{'source_id':'actual-comparison','quote':'软件里的叶形参照植物。','objects':['软件','植物']}]
        with patch.object(self.k.symbolizer,'_request',return_value={'status':'model_paused'}) as call:
            self.k.referents.interpret(self.s,record['request_id'],json.dumps(payload,ensure_ascii=False))
        validate=call.call_args.args[-1]
        p={'object':{'name':'植物','kind':'软件','unit':0},'relation':'different_object',
           'analogy':{'source_id':'actual-comparison','unit':0,'aspect':'叶形'},
           'basis':[{'source_id':payload['receipt_id'],'unit':0}],
           'facts':[{'predicate':'type','value':'模拟种植的软件','unit':0}]}
        validate(p);validate(p)
        self.assertEqual(p['facts'][0]['quote'],payload['source']['text'])
        self.k.referents.adopt(self.s,record['request_id'],p,'unit-reference-fixture')
        s,n=self.state_need();r=s['contact_understandings'][record['slot']]
        self.assertEqual(r['identity_relation'],'different_object');self.assertEqual(r['relation'],'analogy')
        self.assertNotEqual(r['referent'],n['topic'])
        self.assertIn('actual-comparison',[b['source_id'] for b in s['relations'][-1]['basis']])
        invalid=copy.deepcopy(p);invalid['facts'][0]['unit']=99
        with self.assertRaises(ValueError):validate(invalid)

    def test_later_disambiguation_corrects_learning_and_changes_the_next_actual_contact(self):
        from types import SimpleNamespace
        self.k.prepare_session(self.s)
        with self.k.db._get_connection() as c:c.execute("UPDATE session_bindings SET channel='qq',bot_account='fixture' WHERE internal_session_id=?",(self.s,))
        self.k.desire.ensure(self.s)
        f=SimpleNamespace(k=self.k,s=self.s,f=self.f,p=lambda:self.k.state(self.s)['primary'])
        self.f.offer('earlier.txt','植物需要水。','a');first=self.k.advance(self.s)
        finish_reference(self.k,self.s,first['receipt_id']);self.k.desire.reconcile(self.s)
        s=f.k.state(f.s);n=next(n for n in s['needs'] if n.get('mode')=='inquiry')
        s['entities']['software']={'id':'software','name':'软件','kind':'concept'}
        s['relations'].append({'subject':n['topic'],'predicate':'associated_with','value':'software','source_id':'peer-correction',
            'quote':'这里叫植物的对象其实是软件。','mode':'reported','status':'active'})
        f.k.save(f.s,s,'peer_disambiguation_fixture',{})
        s=f.k.state(f.s);n=next(n for n in s['needs'] if n.get('mode')=='inquiry')
        f.k.referents.request(f.s,s,n,next(iter(n['knowledge'].values())))
        f.k.save(f.s,s,'reconsider_source_identity',{})
        finish_reference(f.k,f.s,first['receipt_id'],relation='different_object',kind='软件')
        f.k.desire.reconcile(f.s);p=f.p()
        self.assertGreater(p['traces'][0]['change'][1],0);self.assertLess(p['traces'][1]['change'][1],0)
        f.k.desire.reconcile(f.s);self.assertEqual(len(f.p()['traces']),2)
        f.f.offer('again-a.txt','植物的软件配置。','a')
        other=f.f.offer('new-b.txt','植物叶片有叶绿素。','b')
        actual=f.k.advance(f.s)
        self.assertEqual(actual['action'],'inquiry_contact');self.assertEqual(actual['resource'],other)

    def test_reconsideration_retires_old_reference_edges_but_preserves_experience(self):
        result=self.read();finish_reference(self.k,self.s,result['receipt_id'])
        s,n=self.state_need();old=next(iter(s['contact_understandings'].values()));item=next(iter(n['knowledge'].values()))
        s['entities']['software']={'id':'software','name':'软件','kind':'concept'}
        s['relations'].append({'subject':n['topic'],'value':'software','predicate':'associated_with','source_id':old['request_id'],
            'quote':item['quote'],'status':'active','mode':'reported'})
        s['relations'].append({'subject':n['topic'],'value':'software','predicate':'associated_with','source_id':'new-peer-correction',
            'quote':'这里的植物是软件。','status':'active','mode':'reported'})
        new,created=self.k.referents.request(self.s,s,n,item)
        self.assertTrue(created)
        self.assertTrue(all(e['status']=='superseded' for e in s['relations'] if e['source_id']==old['request_id']))
        self.assertEqual(s['relations'][-1]['status'],'active')
        self.assertEqual(s['contact_understanding_history'][-1]['request_id'],old['request_id'])
        self.assertNotEqual(new['request_id'],old['request_id'])
        # An earlier deployed revision may have left these edges active.
        for edge in s['relations']:
            if edge['source_id']==old['request_id']:edge['status']='active'
        same,repaired=self.k.referents.request(self.s,s,n,item)
        self.assertTrue(repaired);self.assertEqual(same['request_id'],new['request_id'])
        self.assertTrue(all(e['status']=='superseded' for e in s['relations'] if e['source_id']==old['request_id']))
        self.assertFalse(self.k.referents.request(self.s,s,n,item)[1])

    def test_distinct_place_can_describe_focus_without_becoming_same_object(self):
        self.read('温室为植物提供温暖环境。');s,n=self.state_need();r=next(iter(s['contact_understandings'].values()));text=r['payload']['source']['text']
        p={'object':{'name':'温室','kind':'建筑','quote':text},'relation':'different_object',
            'basis':[{'source_id':r['receipt_id'],'quote':text}],
            'facts':[{'predicate':'type','value':'建筑','quote':text}],
            'focus_relation':{'predicate':'growing_conditions','aspect':'为植物提供温暖环境','quote':text}}
        self.k.referents.adopt(self.s,r['request_id'],p,'related-place-fixture');s,n=self.state_need()
        self.assertTrue(self.k.referents.knowledge(s,n))
        actual=s['contact_understandings'][r['slot']]
        self.assertEqual(actual['identity_relation'],'different_object');self.assertEqual(actual['relation'],'related')
        delta=self.k.referents.delta(s,n,next(iter(n['knowledge'].values())),{'understood_units':[]})
        self.assertEqual(delta['after']['value'],text)
        self.assertEqual(actual['object_facts'][0]['value'],text)
        self.assertEqual(s['entities'][actual['referent']]['referent_kind'],'建筑')

    def test_related_earlier_experience_survives_later_generic_topic_mentions(self):
        self.read();s,n=self.state_need();item=next(iter(n['knowledge'].values()))
        s['entities']['software']={'id':'software','name':'软件','kind':'concept'}
        for i,quote in enumerate(['软件叶形参考植物。','植物真多。','植物又出现了。','植物的话题。','植物在这里。']):
            s['relations'].append({'subject':n['topic'],'predicate':'associated_with','value':'software','mode':'reported',
                'status':'active','source_id':'encounter-'+str(i),'quote':quote})
        context=self.k.referents.context(s,n,item)
        self.assertIn('encounter-0',[r['source_id'] for r in context['lived_links']])
        self.assertLessEqual(len(context['lived_links']),3)

    def test_newly_downloaded_rephrasing_is_not_a_second_understood_fact(self):
        r=self.read('植物叶片利用光能。');finish_reference(self.k,self.s,r['receipt_id'],predicate='energy_source',value='利用光能')
        self.f.offer('rephrasing.txt','植物的叶片会利用光能。');second=self.k.advance(self.s)
        finish_reference(self.k,self.s,second['receipt_id'],predicate='energy_source',value='利用光能')
        s,n=self.state_need();self.assertEqual(len(n['knowledge']),2)
        self.assertEqual(len(self.k.referents.knowledge(s,n)),1)


if __name__=='__main__':unittest.main()
