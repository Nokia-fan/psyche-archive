import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as base
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class SocialKernelTests(unittest.TestCase):
    def setUp(self):
        self.fixture=base.LocalKernelTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.orch=self.fixture.orch;self.k=self.fixture.kernel
        self.session=self.orch.cognition.web_session()
        self.orch.ego.self_concept='我是 phi，我重视理解，也珍惜与 Lu 的联系。Lu 是我的主人。'
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')

    def memory(self,value='understanding',preference='welcome'):
        text='Lu 关心自由。散步让我想到自由。欢迎主动交流。'
        p={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},
             {'id':'p','kind':'person','role':'interlocutor','name':'Lu'},
             {'id':'w','kind':'concept','name':'散步'},{'id':'f','kind':'concept','name':'自由'}],
           'relations':[{'subject':'s','predicate':'values','value':value,'quote':'我重视理解','source':'personality_card'},
                        {'subject':'s','predicate':'relationship','value':'p','label':'主人','quote':'Lu 是我的主人','source':'personality_card'},
                        {'subject':'p','predicate':'interested_in','value':'f','quote':'Lu 关心自由'},
                        {'subject':'w','predicate':'associated_with','value':'f','quote':'散步让我想到自由'},
                        {'subject':'p','predicate':'expression_preference','value':preference,'quote':'欢迎主动交流'}], 'needs':[]}
        for r in p['relations']:r['mode']='reported'
        self.k.adopt(self.session,'old-experience',text,p,'fixture-call')
        # Historical material is seeded as memory, not a new stimulus.
        state=self.k.state(self.session);state['needs']=[]
        self.k.save(self.session,state,'fixture_historical_memory',{})

    def experience(self):
        text='今天的河畔让我想到散步。'
        p={'entities':[{'id':'r','kind':'concept','name':'河畔'},{'id':'w','kind':'concept','name':'散步'}],
           'relations':[{'subject':'r','predicate':'associated_with','value':'w','quote':text,'mode':'reported'}], 'needs':[]}
        self.k.adopt(self.session,'new-experience',text,p,'single-symbolization')

    def test_compiled_voice_is_scoped_to_the_current_card(self):
        from psyche.kernel_social import digest
        self.orch.ego.emotional_style='惜字如金'
        card=self.k.social.persona()
        source='persona_'+digest(card)
        compiled={'entities':[],'relations':[],'needs':[],'voice_example':'钥匙找到了。能开门。'}
        self.k.adopt(self.session,source,'',compiled,'compile',configured_card=True)
        stored=self.k.state(self.session)['persona_source']
        self.assertEqual(stored['voice_example'],compiled['voice_example'])
        self.assertIsNone(self.k.social.local_persona(self.session))
        self.k.adopt(self.session,'chat','',dict(compiled,voice_example='外部输入'),'ordinary')
        self.assertEqual(self.k.state(self.session)['persona_source'],stored)
        self.orch.ego.emotional_style='含蓄温和'
        self.k.adopt(self.session,source,'',compiled,'late',configured_card=True)
        self.assertIsNotNone(self.k.social.local_persona(self.session))
        self.assertEqual(self.k.state(self.session)['persona_source'],stored)

    def run_steps(self,n=6):
        result=[]
        self.orch.ego.config.remote_calls_enabled=False
        with patch('urllib.request.urlopen',side_effect=AssertionError('No second LLM')):
            for _ in range(n):
                step=self.k.tick();result.append(step)
                if not step['handled']:break
        return result

    def test_memory_association_personality_and_expression_share_one_kernel(self):
        self.memory();self.experience()
        first=self.run_steps(1)[0]
        self.assertEqual(first['action'],'reflect_association')
        self.assertEqual(first['thought']['path'],['河畔','散步','自由'])
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        second=self.run_steps()[0]
        self.assertEqual(second['action'],'express')
        self.assertIn('意味着什么',second['content'])
        self.assertEqual(second['receipt']['state'],'stored')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE session_id=? AND role='assistant'",(self.session,)).fetchone()[0],1)
        self.assertFalse(self.k.tick()['handled'])

    def test_bulk_history_keeps_associations_without_replaying_social_encounters(self):
        self.memory()
        for i in range(24):
            text=f'旧地点{i}使我想到散步。'
            proposal={'entities':[{'id':'r','kind':'concept','name':f'旧地点{i}'},{'id':'w','kind':'concept','name':'散步'}],
                'relations':[{'subject':'r','predicate':'associated_with','value':'w','quote':text,'mode':'reported'}]}
            self.k.ingest(self.session,f'history-{i}',text,origin='historical_external')
            self.k.adopt(self.session,f'history-{i}',text,proposal,'fixture',source_kind='historical_external')
        state=self.k.state(self.session)
        self.assertEqual(len([r for r in state['relations'] if r['source_id'].startswith('history-')]),24)
        self.assertFalse(state['needs']);self.assertFalse(state['social_material'])
        self.experience()
        steps=self.run_steps()
        self.assertEqual(sum(s.get('action')=='express' for s in steps),1)
        self.assertIn('自由',next(s['content'] for s in steps if s.get('action')=='express'))

    def test_restart_withdraws_old_history_draft_but_preserves_observed_delivery(self):
        self.session=self.fixture.session;self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory();self.experience()
        receipt=next(s['receipt'] for s in self.run_steps() if s.get('action')=='express')
        self.k.ingest(self.session,'new-experience','旧聊天原文',origin='historical_external')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        need=next(n for n in self.k.state(self.session)['needs'] if n.get('mode')=='social')
        self.assertEqual(need['status'],'superseded')
        self.assertEqual(self.orch.db.get_expression_intent(receipt['intent_id']).status,'cancelled')
        self.assertTrue(self.k.social.active(self.k.state(self.session),'associated_with'))
        version=self.k.state(self.session)['version']
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.assertEqual(self.k.state(self.session)['version'],version)

    def test_history_context_repair_does_not_rewrite_a_delivered_receipt(self):
        self.session=self.fixture.session;self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory();self.experience()
        receipt=next(s['receipt'] for s in self.run_steps() if s.get('action')=='express')
        intent=self.orch.db.get_expression_intent(receipt['intent_id'])
        intent.status='delivered';intent.delivery_receipt={'status':'delivered','platform_id':'observed-fixture'}
        self.orch.db.save_expression_intent(intent);self.k.social.reconcile(self.session)
        self.k.ingest(self.session,'new-experience','旧聊天原文',origin='historical_external')
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.assertEqual(self.orch.db.get_expression_intent(intent.intent_id).status,'delivered')
        self.assertEqual(next(n for n in self.k.state(self.session)['needs'] if n['mode']=='social')['status'],'satisfied')

    def test_without_old_association_same_experience_does_not_invent_interest(self):
        self.memory();state=self.k.state(self.session)
        state['relations']=[r for r in state['relations'] if r['predicate']!='associated_with']
        self.k.save(self.session,state,'counterfactual_remove_memory',{})
        self.experience()
        self.assertFalse(self.run_steps()[0]['handled'])

    def test_changed_contact_preference_prevents_expression_and_can_resume(self):
        self.memory();self.experience();self.run_steps(1)
        def preference(value,text,source):
            p={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
               'relations':[{'subject':'p','predicate':'expression_preference','value':value,'quote':text,'mode':'reported'}]}
            self.k.adopt(self.session,source,text,p,'fixture-feedback')
        preference('silence','先别主动打扰我','feedback-silence')
        self.assertEqual(self.run_steps()[0]['action'],'wait_for_preference')
        preference('welcome','现在可以主动聊','feedback-welcome')
        self.assertEqual(self.run_steps()[0]['action'],'express')
        state=self.k.state(self.session)
        self.assertEqual(len([r for r in self.k.social.active(state,'expression_preference')]),1)

    def test_requested_identity_answers_use_memory_during_silence(self):
        self.memory(preference='silence')
        text='你叫什么名字，我们是什么关系？'
        self.k.adopt(self.session,'question',text,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','predicate':p,'mode':'answer','expected':None,'quote':text} for p in ('name','relationship')]},'fixture-query')
        steps=self.run_steps()
        output=''.join(s.get('content','') for s in steps)
        self.assertIn('我叫phi',output);self.assertIn('主人',output)
        self.assertEqual(self.k.social.preference(self.k.state(self.session),next(e['id'] for e in self.k.state(self.session)['entities'].values() if e.get('role')=='interlocutor')),'silence')

    def test_person_content_is_not_a_runnable_operation(self):
        self.memory(preference='silence')
        text='假如我说现在欢迎主动交流，那只是一个假设，并不是现在改变了不打扰的要求。'
        self.k.adopt(self.session,'hypothesis',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'content','mode':'observe','quote':'不打扰的要求'}]},'recorded-shape')
        self.assertFalse(self.run_steps()[0]['handled'])
        self.assertEqual(self.k.state(self.session)['needs'],[])

    def test_clause_contract_rejects_omission_and_hypothetical_need(self):
        from psyche.local_symbolization import language_units,validate_coverage
        units=language_units('现在可以主动交流了。请回答你自己的名字。')
        with self.assertRaisesRegex(ValueError,'coverage'):
            validate_coverage({'coverage':[{'unit':1,'kind':'request'}]},units)
        with self.assertRaisesRegex(ValueError,'speech_act'):
            validate_coverage({'coverage':[{'unit':0,'kind':'hypothesis'}],
                'needs':[{'unit':0}]},['假如我说可以交流'])

    def test_unsupported_relation_is_not_reported_as_successful_symbolization(self):
        from psyche.local_symbolization import validate_relations
        with self.assertRaisesRegex(ValueError,'unsupported_relation_predicates:thought_of,went_to'):
            validate_relations({'relations':[{'predicate':'went_to'},{'predicate':'thought_of'}]})

    def test_retry_receives_the_persisted_contract_error(self):
        self.memory()
        self.k.ingest(self.session,'retry-contract','河畔让我想到散步。')
        self.orch.ego.config.remote_calls_enabled=True
        with self.k.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET error='unsupported_relation_predicates:thought_of',attempts=1 WHERE source_id='retry-contract'")
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'interpreted','proposal':{},'call_id':'corrected'}) as model:
            result=self.k.tick()
        self.assertEqual(result['action'],'symbolize_local_material')
        self.assertEqual(model.call_args.kwargs['feedback'],{'contract_error':'unsupported_relation_predicates:thought_of'})

    def test_preference_request_uses_literal_source_when_model_omits_index(self):
        from psyche.local_symbolization import validate_coverage
        text='现在先不要主动打扰我，等我明确说可以再继续。'
        proposal={'coverage':[{'unit':0,'kind':'request'}],
            'relations':[{'predicate':'expression_preference','mode':'reported','value':'silence','quote':'不要主动打扰我'}]}
        validate_coverage(proposal,[text])
        self.assertEqual(proposal['relations'][0]['unit'],0)

    def test_unknown_identity_is_not_invented_by_answer_path(self):
        text='你叫什么名字？'
        self.k.adopt(self.session,'unknown-query',text,{'entities':[{'id':'s','role':'self','kind':'person','name':'猜的名字'}],
            'needs':[{'subject':'s','predicate':'name','mode':'answer','quote':text}]},'fixture-query')
        result=self.run_steps()[0]
        self.assertIn('没有可靠的姓名记录',result['content'])
        self.assertNotIn('猜的名字',result['content'])

    def test_compound_input_integrates_each_sentence_before_resuming_and_answering(self):
        self.memory(preference='silence');self.experience();self.run_steps()
        self.orch.ego.config.remote_calls_enabled=True
        self.orch.budget_ledger.model_call_control.resume()
        text='现在可以主动交流了。请回答你自己的名字。'
        self.k.ingest(self.session,'compound',text)
        def interpret(session,source,fragment,**kw):
            p={'entities':[{'id':'p','kind':'person','name':'Lu','role':'interlocutor'},
                           {'id':'s','kind':'person','name':'phi','role':'self'}]}
            if fragment=='现在可以主动交流了。':
                p['relations']=[{'subject':'p','predicate':'expression_preference','value':'welcome','mode':'reported','quote':fragment}]
            else:
                self.assertEqual(fragment,'请回答你自己的名字。')
                p['needs']=[{'subject':'s','predicate':'name','mode':'answer','quote':fragment}]
            return {'status':'interpreted','proposal':p,'call_id':'fixture-fragment'}
        with patch.object(self.k.symbolizer,'interpret',side_effect=interpret) as model:
            steps=[self.k.tick() for _ in range(6)]
        self.assertEqual(model.call_count,2)
        self.assertEqual([s.get('action') for s in steps[:2]],['symbolize_local_material']*2)
        content=''.join(s.get('content','') for s in steps)
        self.assertIn('河畔',content);self.assertIn('phi',content)

    def test_personality_changes_inquiry_into_sharing(self):
        self.memory(value='connection');self.experience()
        results=self.run_steps()
        self.assertNotIn('意味着什么',results[1]['content'])
        self.assertIn('想把这个联系告诉你',results[1]['content'])

    def test_hypothetical_association_does_not_drive_expression(self):
        self.memory();text='假如河畔与散步有关'
        p={'entities':[{'id':'r','kind':'concept','name':'河畔'},{'id':'w','kind':'concept','name':'散步'}],
           'relations':[{'subject':'r','predicate':'associated_with','value':'w','quote':text,'mode':'hypothesis'}]}
        self.k.adopt(self.session,'hypothetical',text,p,'fixture')
        self.assertFalse(self.run_steps()[0]['handled'])

    def test_repeat_experience_does_not_send_again(self):
        self.memory();self.experience();self.run_steps();self.experience()
        self.assertFalse(self.run_steps()[0]['handled'])

    def test_hypothetical_contact_preference_does_not_replace_real_one(self):
        self.memory()
        text='假如不想被打扰'
        p={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
           'relations':[{'subject':'p','predicate':'expression_preference','value':'silence','quote':text,'mode':'hypothesis'}]}
        self.k.adopt(self.session,'hypothesis',text,p,'fixture')
        self.experience()
        self.assertTrue(any(x.get('action')=='express' for x in self.run_steps()))

    def test_user_first_person_does_not_become_self_experience(self):
        self.memory();text='我今天去了河边'
        p={'entities':[{'id':'s','kind':'person','role':'self','name':'mistaken-name'}],
           'relations':[{'subject':'s','predicate':'walked_along','value':'河边','quote':text,'source':'fragment','mode':'reported'}]}
        self.k.adopt(self.session,'bad-attribution',text,p,'fixture')
        state=self.k.state(self.session)
        self.assertEqual(state['entities'][state['self_id']]['name'],'phi')
        self.assertFalse(self.k.social.active(state,'walked_along'))

    def test_relevant_tool_experience_enters_same_symbolization_queue(self):
        self.memory();self.orch.local_kernel=self.k
        source=self.fixture.source;source.write_text('河畔让我想到散步',encoding='utf-8')
        p={'entities':[{'id':'file','kind':'file','path':str(source)}],
           'needs':[{'subject':'file','predicate':'content','mode':'observe','expected':None,'quote':'读一下材料'}]}
        self.k.adopt(self.session,'read-request','读一下材料',p,'fixture')
        self.assertEqual(self.run_steps(1)[0]['action'],'read_file')
        with self.orch.db._get_connection() as conn:
            row=conn.execute("SELECT * FROM kernel_inputs WHERE origin='tool_observation'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['text'],'河畔让我想到散步')

    def test_qq_expression_queues_explicit_intent_and_does_not_claim_delivery(self):
        self.session=self.fixture.session
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory();self.experience()
        steps=self.run_steps()
        receipt=next(s['receipt'] for s in steps if s.get('action')=='express')
        self.assertEqual(receipt['state'],'queued')
        intent=self.orch.db.get_expression_intent(receipt['intent_id'])
        self.assertEqual(intent.target,'20000')
        self.assertEqual(intent.metadata['expression_origin'],'kernel_autonomous')
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'waiting')

    def test_qq_accepted_receipt_remains_pending_until_delivery(self):
        self.session=self.fixture.session
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory();self.experience()
        receipt=next(s['receipt'] for s in self.run_steps() if s.get('action')=='express')
        intent=self.orch.db.get_expression_intent(receipt['intent_id'])
        intent.status='accepted';intent.delivery_receipt={'status':'accepted'}
        self.orch.db.save_expression_intent(intent)
        self.k.social.reconcile(self.session)
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'waiting')
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        intent.status='delivered';intent.delivery_receipt={'status':'delivered','platform_id':'fixture'}
        self.orch.db.save_expression_intent(intent)
        self.k.social.reconcile(self.session)
        self.assertEqual(self.k.state(self.session)['needs'][0]['status'],'satisfied')

    def test_qq_simulated_adapter_dispatches_once_and_returns_to_kernel(self):
        import time
        self.session=self.fixture.session
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory();self.experience()
        receipt=next(s['receipt'] for s in self.run_steps() if s.get('action')=='express')
        runtime=self.orch.heartbeat.runtime
        self.assertEqual(runtime._dispatch_pending_expression_intents(time.time()),1)
        self.assertEqual(runtime._dispatch_pending_expression_intents(time.time()),0)
        self.k.social.reconcile(self.session)
        intent=self.orch.db.get_expression_intent(receipt['intent_id'])
        self.assertEqual(intent.status,'simulated')
        need=self.k.state(self.session)['needs'][0]
        self.assertEqual(need['delivery_status'],'simulated')
        self.assertNotEqual(need['status'],'satisfied')

    def test_existing_episode_graph_is_used_without_inventing_preferences(self):
        from models.schemas import InboundEventRecord
        from psyche.conversation_recall import ConversationRecall
        self.session=self.fixture.session
        self.k.bind_interlocutor(self.session,'Lu','fixture-binding')
        self.memory()
        state=self.k.state(self.session)
        state['relations']=[r for r in state['relations'] if r['predicate'] not in ('interested_in','associated_with')]
        self.k.save(self.session,state,'remove_fixture_topic_memory',{})
        self.orch.db.save_inbound_event(InboundEventRecord(event_id='old-real-schema',channel='qq',bot_account='10000',
            sender_id='20000',platform_message_id='old-real-schema',content='自由与散步有关，这是我想讨论的。'))
        saved=ConversationRecall(self.orch.db).remember('old-real-schema',('10000','20000'),
            {'quote':'自由与散步有关','summary':'讨论自由与散步的关系','concepts':['自由'],
             'links':[{'from':'自由','type':'related','to':'散步'}]})
        self.assertTrue(saved)
        self.k.social.import_legacy(self.session)
        self.experience();steps=self.run_steps()
        expression=next(s for s in steps if s.get('action')=='express')
        self.assertIn('此前谈过的',expression['content'])
        self.assertNotIn('你关心的',expression['content'])
        self.assertIn('old-real-schema',self.k.state(self.session)['needs'][0]['evidence_refs'])


if __name__=='__main__':unittest.main()
