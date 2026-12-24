"""Requests retain an outcome across ambiguity, missing operations and restart."""
import unittest
import time
from models.schemas import InboundEventRecord
from unittest.mock import patch
from tests import test_kernel_meaning as meaning_fixture
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche.local_symbolization import validate_structure,validate_coverage,resolve_continuation


class KernelRequestTests(unittest.TestCase):
    def setUp(self):
        self.f=meaning_fixture.KernelMeaningTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.session=self.f.session;self.orch=self.f.orch
        self.orch.ego.self_concept='我是 phi，我珍惜联系。'
        self.k.adopt(self.session,'persona_fixture',self.orch.ego.self_concept,{
            'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'relations':[{'subject':'s','predicate':'values','value':'connection','source':'personality_card',
                'mode':'reported','quote':'我珍惜联系'}]},'fixture')

    def request(self,text,mode='clarify',predicate='edit',expected='需要修改的对象和内容',**extra):
        return {'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':predicate,'mode':mode,'expected':expected,'quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'request'}],**extra}

    def invitation(self):
        text='陪我聊一会儿。';p=self.request(text,mode='answer',predicate='conversation',expected=None)
        p['entities']=[{'id':'p','kind':'person','role':'self','name':'phi'}]
        self.f.accept('invitation',text,p);self.f.advance()

    def restart(self):
        self.k=self.f.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        patch.object(self.k.social,'local_persona',return_value=None).start()
        patch.object(self.k.symbolizer,'realize',side_effect=self.f.realize).start()

    def test_adopter_omission_forms_clarification_instead_of_silent_completion(self):
        text='帮我处理这件事。'
        # Simulate a future interpreter/adopter mismatch even if shape validation
        # was bypassed. The kernel must still account for the explicit request.
        self.f.accept('request',text,self.request(text,mode='unknown_future_mode'))
        self.f.advance();state=self.k.state(self.session)
        row=next(iter(state['requests'].values()))
        self.assertEqual(self.k.requests.outcome(state,row)['state'],'awaiting_clarification')
        self.assertEqual(self.f.frames[-1]['intent'],'clarify_request')
        self.assertEqual(len(self.f.messages()),1)

    def test_clarification_restart_followup_executes_real_write_and_resolves_original(self):
        text='帮我改一下。';self.f.accept('vague',text,self.request(text));self.f.advance()
        original=next(iter(self.k.state(self.session)['requests']))
        self.restart()
        target=self.f.f.target;text='把指定文件内容改成更新 B。'
        proposal={'entities':[{'id':'f','kind':'file','path':str(target)}],
            'needs':[{'subject':'f','mode':'achieve','predicate':'content','expected':'更新 B','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'request'}],'continuation_of':original}
        self.f.accept('details',text,proposal)
        self.orch.ego.config.remote_calls_enabled=False
        self.f.advance();state=self.k.state(self.session)
        self.assertEqual(target.read_text(encoding='utf-8'),'更新 B')
        self.assertEqual(self.k.requests.outcome(state,state['requests'][original])['state'],'completed')
        action=next(n for n in state['needs'] if n['source_id']=='details')
        self.assertTrue(action['supporting_receipts'])
        self.assertEqual(len(self.f.messages()),1)

    def test_unrelated_request_does_not_erase_the_pending_clarification(self):
        text='帮我改一下。';self.f.accept('vague',text,self.request(text));self.f.advance()
        rid=next(iter(self.k.state(self.session)['requests']))
        self.invitation();state=self.k.state(self.session)
        self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'awaiting_clarification')
        self.assertNotIn('continued_by',state['requests'][rid])

    def test_missing_operation_is_explained_once_without_claiming_completion(self):
        text='把这个设备音量调到五。'
        proposal={'entities':[{'id':'d','kind':'device','name':'指定设备'}],
            'needs':[{'subject':'d','mode':'achieve','predicate':'volume','expected':'5','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]}
        self.f.accept('unsupported-operation',text,proposal);self.f.advance()
        state=self.k.state(self.session);rid=next(iter(state['requests']))
        self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'blocked')
        self.assertEqual(self.f.frames[-1]['intent'],'explain_action_gap')
        self.assertEqual(len(self.f.messages()),1)
        self.restart();self.f.advance();self.assertEqual(len(self.f.messages()),1)

    def test_unlocated_observation_target_asks_for_reference_then_reads_supplied_file(self):
        text='看看改过的部分。'
        self.f.accept('unlocated',text,{'entities':[{'id':'c','kind':'concept','name':'改过的部分'}],
            'needs':[{'subject':'c','mode':'observe','predicate':'content','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]})
        self.f.advance();state=self.k.state(self.session);rid=next(iter(state['requests']))
        self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'awaiting_clarification')
        self.assertEqual(self.f.frames[-1]['intent'],'clarify_request')
        request_meanings=[m for m in self.f.frames[-1]['speech_meanings'] if m['source_id']=='unlocated']
        self.assertTrue(request_meanings)
        self.assertFalse(any(m['kind']=='self_knowledge' for m in request_meanings))
        target=self.f.f.target;target.write_text('更新后的材料',encoding='utf8')
        self.f.accept('located','查看这个文件。',{'entities':[{'id':'f','kind':'file','path':str(target)}],
            'needs':[{'subject':'f','mode':'observe','predicate':'content','quote':'查看这个文件。','unit':0}],
            'coverage':[{'unit':0,'kind':'request'}],'continuation_of':rid})
        self.f.advance();state=self.k.state(self.session)
        self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'completed')

    def test_unresolved_withdrawal_is_not_marked_applied(self):
        text='取消那个提醒。'
        self.f.accept('withdraw',text,self.request(text,mode='withdraw',predicate='reminder',expected='missing-id'))
        self.f.advance();state=self.k.state(self.session)
        self.assertEqual(self.k.requests.outcome(state,next(iter(state['requests'].values())))['state'],'awaiting_clarification')

    def test_conversation_persists_and_engages_a_sourced_statement(self):
        self.invitation();self.restart();before=len(self.f.messages())
        text='我今天看了一部电影。';p=self.f.material(text,'今天看了一部电影');p['assertions'][0]['predicate']='watched'
        p['coverage']=[{'unit':0,'kind':'statement'}]
        self.f.accept('experience',text,p);self.f.advance()
        self.assertEqual(len(self.f.messages()),before+1)
        self.assertEqual(self.f.frames[-1]['intent'],'continue_conversation')
        self.assertEqual(self.f.frames[-1]['evidence'][0]['source_id'],'experience')
        self.assertIn('电影',self.f.frames[-1]['evidence'][0]['text'])

    def test_historical_statement_and_hypothesis_do_not_replay_conversation(self):
        self.invitation();before=len(self.f.messages())
        text='我今天看了一部电影。';p=self.f.material(text,'今天看了一部电影');p['coverage']=[{'unit':0,'kind':'statement'}]
        self.f.accept('history',text,p,origin='historical_external');self.f.advance()
        p['assertions'][0]['mode']='hypothesis';p['coverage'][0]['kind']='hypothesis'
        self.f.accept('hypothesis',text,p);self.f.advance()
        self.assertEqual(len(self.f.messages()),before)

    def test_new_conversation_turn_does_not_reopen_an_obsolete_reply(self):
        self.invitation()
        for index,value in enumerate(('今天看了电影','后来又看了一本书')):
            text='我'+value+'。';p=self.f.material(text,value)
            p['assertions'][0]['predicate']='activity';p['coverage']=[{'unit':0,'kind':'statement'}]
            self.f.accept('turn-'+str(index),text,p);self.f.advance()
        self.assertEqual(len(self.f.messages()),3)
        self.restart();self.f.advance();self.assertEqual(len(self.f.messages()),3)

    def test_preference_to_remain_silent_prevents_statement_engagement(self):
        self.invitation();before=len(self.f.messages());text='先别主动回应。'
        p={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'relations':[{'subject':'p','predicate':'expression_preference','value':'silence','mode':'reported','quote':text}],
            'coverage':[{'unit':0,'kind':'preference'}]}
        self.f.accept('preference',text,p)
        text='我今天看了一部电影。';p=self.f.material(text,'今天看了一部电影');p['coverage']=[{'unit':0,'kind':'statement'}]
        self.f.accept('experience',text,p);self.f.advance()
        self.assertEqual(len(self.f.messages()),before)

    def test_accepted_expression_is_not_a_completed_request(self):
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE session_bindings SET channel='qq' WHERE internal_session_id=?",(self.session,))
        self.invitation();state=self.k.state(self.session);rid=next(iter(state['requests']))
        self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'awaiting_receipt')
        need=next(n for n in state['needs'] if n['source_id']=='invitation')
        intent=self.orch.db.get_expression_intent(need['expression_receipt']['intent_id'])
        intent.status='accepted';self.orch.db.save_expression_intent(intent);self.k.social.reconcile(self.session)
        state=self.k.state(self.session);self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'awaiting_receipt')
        intent.status='delivered';self.orch.db.save_expression_intent(intent);self.k.social.reconcile(self.session)
        state=self.k.state(self.session);self.assertEqual(self.k.requests.outcome(state,state['requests'][rid])['state'],'completed')

    def test_unknown_mode_and_unresolved_dependency_fail_before_adoption(self):
        for mode,expected in [('invented',None),('achieve',{'ref':['missing','content']})]:
            p={'entities':[{'id':'f','kind':'file','path':'fixture.txt'}],
                'needs':[{'subject':'f','mode':mode,'predicate':'content','expected':expected,'quote':'改文件'}]}
            with self.assertRaises(ValueError):validate_structure(p)

    def test_sourced_scalar_assertions_normalize_without_retry(self):
        p={'entities':[{'id':'d','kind':'device','name':'speaker'}],
            'assertions':[{'subject':'d','predicate':'connected','value':False,'mode':'reported','quote':'没有连接'}]}
        validate_structure(p)
        self.assertEqual(p['assertions'][0]['value'],'false')

    def test_elliptical_answer_is_supported_only_by_existing_dialogue_context(self):
        p=self.request('小麦',mode='answer',predicate='memory',expected=None)
        p['coverage'][0]['kind']='statement'
        with self.assertRaises(ValueError):validate_coverage(p,['小麦'],True)
        validate_coverage(p,['小麦'],True,contextual_predicates={'memory'})
        self.assertTrue(p['coverage'][0]['contextual_request'])
        self.f.accept('topic','小麦',p)
        self.assertEqual(len(self.k.state(self.session)['requests']),1)
        p['needs'][0]['mode']='achieve'
        with self.assertRaises(ValueError):validate_coverage(p,['小麦'],True,contextual_predicates={'memory'})

    def test_direct_greeting_is_a_sourced_exchange_not_a_command(self):
        p=self.request('你好',mode='answer',predicate='greeting',expected=None)
        p['entities']=[{'id':p['needs'][0]['subject'],'kind':'person','role':'self','name':'phi'}]
        p['coverage'][0]['kind']='statement'
        validate_coverage(p,['你好'],True)
        self.assertTrue(p['coverage'][0]['contextual_request'])
        self.f.accept('web-greeting','你好',p)
        self.assertTrue(any(n.get('predicate')=='greeting' for n in self.k.state(self.session)['needs']))
        p['coverage'][0]['kind']='hypothesis'
        with self.assertRaises(ValueError):validate_coverage(p,['你好'],True)
        p['coverage'][0]['kind']='statement';p['needs'][0]['mode']='achieve'
        with self.assertRaises(ValueError):validate_coverage(p,['你好'],True)
        p['needs'][0]['mode']='answer';p['entities'][0]['role']='interlocutor'
        with self.assertRaises(ValueError):validate_coverage(p,['你好'],True)

    def test_kernel_narrows_existing_recall_when_model_only_recognizes_a_name(self):
        text='昨天的事情还记得吗？';p=self.request(text,mode='answer',predicate='memory',expected=None)
        p['entities']=[{'id':'p','kind':'person','role':'self','name':'phi'}]
        p['needs'][0]['recall']={'terms':[],'days_ago':1}
        self.f.accept('memory-question',text,p);self.f.advance();self.restart()
        self.f.accept('named-topic','小麦',{'entities':[{'id':'w','kind':'person','name':'小麦'}],
            'needs':[],'coverage':[{'unit':0,'kind':'statement'}]})
        self.f.advance();state=self.k.state(self.session)
        need=next(n for n in state['needs'] if n['source_id']=='named-topic')
        self.assertEqual(need['recall'],{'terms':['小麦'],'days_ago':1})
        self.assertEqual(need['formed_by'],'kernel_dialogue_topic_followup')
        self.assertEqual(len(self.f.messages()),2)
        self.assertEqual(len(state['requests']),2)

    def test_legacy_dialogue_source_resolves_without_becoming_a_task_completion(self):
        p={'continuation_of':'prior-event'}
        resolve_continuation(p,[],{'recent_turns':[{'source_id':'prior-event'}]})
        self.assertNotIn('continuation_of',p)
        self.assertEqual(p['dialogue_continuation_of'],'prior-event')
        for parent,external in [('invented-event',True),('prior-event',False)]:
            with self.assertRaises(ValueError):
                resolve_continuation({'continuation_of':parent},[],{'recent_turns':[{'source_id':'prior-event'}]},external)

    def test_burst_questions_with_the_same_attribute_both_keep_a_reply(self):
        for event,text in [('first','我的饮品偏好是什么？'),('second','我常喝什么饮品？')]:
            self.k.ingest(self.session,event,text)
        def interpret(session,source,fragment,**kwargs):
            p=self.f.material(fragment,question=True);p['needs'][0]['unit']=0
            p['coverage']=[{'unit':0,'kind':'question'}]
            return {'status':'interpreted','proposal':p,'call_id':source}
        with patch.object(self.k.symbolizer,'interpret',side_effect=interpret):self.f.advance()
        self.assertEqual(len(self.f.messages()),2)
        self.assertEqual({f['question'] for f in self.f.frames},{'我的饮品偏好是什么？','我常喝什么饮品？'})

    def test_recall_reads_actual_scoped_history_and_keeps_question_provenance(self):
        at=time.time()
        for eid,who,text,when in [('past','local_user','你列表里有个联系人叫小麦，你看看',at-86400),
            ('other','someone_else','小麦秘密属于其他会话',at-86400),
            ('now','local_user','小麦',at),('future','local_user','小麦未来事件',at+100)]:
            self.orch.db.save_inbound_event(InboundEventRecord(event_id=eid,channel='web',bot_account='local_bot',
                sender_id=who,platform_message_id=eid,content=text,timestamp=when))
        need={'source_id':'now','predicate':'memory','recall':{'terms':['小麦'],'days_ago':1}}
        evidence=self.k.recall.evidence(need)
        self.assertEqual([e['source_id'] for e in evidence],['past'])
        self.assertEqual(evidence[0]['epistemic_status'],'recorded_interlocutor_message')
        self.assertIn('不证明',evidence[0]['meaning'])
        self.restart();self.assertEqual(self.k.recall.evidence(need),evidence)
        context=self.k.recall.context(need)
        self.assertEqual([c['source_id'] for c in context],['past'])

    def test_statement_without_reply_need_remains_available_for_reference_resolution(self):
        at=time.time()
        for eid,who,text,when in [('title','local_user','《蝴蝶君》啊！',at-2),
            ('fact','local_user','黄哲伦写的剧本。',at-1),
            ('other','another_user','另一部电影',at-0.5),
            ('current','local_user','它后来还拍成电影了吗？',at),
            ('future','local_user','后来的话不能提前知道',at+1)]:
            self.orch.db.save_inbound_event(InboundEventRecord(event_id=eid,channel='web',bot_account='local_bot',
                sender_id=who,platform_message_id=eid,content=text,timestamp=when))
        context=self.k.requests.dialogue_context(self.k.state(self.session),exclude_source='current')
        self.assertEqual([r['source_id'] for r in context['recent_experiences']],['title','fact'])
        self.assertTrue(all(r['speaker']=='interlocutor' for r in context['recent_experiences']))
        self.restart()
        self.assertEqual(self.k.requests.dialogue_context(self.k.state(self.session),exclude_source='current')['recent_experiences'],context['recent_experiences'])

    def test_unknown_attribute_keeps_real_context_instead_of_claiming_memory_absence(self):
        self.invitation()
        state=self.k.state(self.session)
        # The persona card is persisted separately from compiled graph edges.
        state['persona_source']={'digest':'card-test','card':{'self_concept':'我是 phi。我的形象有一副大耳机。'}}
        need={'source_id':'question','subject':state['self_id'],'mode':'answer','predicate':'headphone_purpose','quote':'耳机有什么用？'}
        frame=self.k.meaning.frame(state,need)
        self.assertEqual(frame['stance'],'unknown')
        self.assertEqual(frame['context'][0]['epistemic_status'],'configured_self_description')
        self.assertIn('大耳机',frame['context'][0]['text'])
        self.assertEqual(frame['evidence'],[])

    def test_distinct_questions_in_one_message_are_not_deduplicated_by_attribute(self):
        text='昨天记得什么？今天记得什么？'
        p={'entities':[{'id':'s','role':'self','kind':'person','name':'phi'}],
            'needs':[{'subject':'s','mode':'answer','predicate':'memory','quote':q,'unit':i,
                'recall':{'terms':[],'days_ago':day}} for i,(q,day) in enumerate([('昨天记得什么？',1),('今天记得什么？',0)])],
            'coverage':[{'unit':i,'kind':'question'} for i in range(2)]}
        self.k.adopt(self.session,'two-questions',text,p,'fixture');self.f.advance()
        self.assertEqual(len(self.f.messages()),2)
        self.assertEqual(len(self.k.state(self.session)['requests']),2)

    def test_two_qq_contacts_are_admitted_to_separate_sessions_without_owner_confusion(self):
        from psyche.durable_inbox import DurableQQInbox
        qq=self.orch.device_registry.get_device('qq');qq.config.allowed_users=['*']
        inbox=DurableQQInbox(self.orch.external_gateway)
        for sender in ['20000','30000']:
            result=inbox.accept({'post_type':'message','message_type':'private','self_id':'10000',
                'user_id':sender,'message_id':'message-'+sender,'raw_message':'你好','time':time.time()})
            self.assertEqual(result['status'],'accepted');self.assertTrue(inbox.run_once())
            binding=self.orch.db.get_or_create_session_binding(channel='qq',bot_account='10000',sender_id=sender)
            self.k.prepare_session(binding.internal_session_id)
            state=self.k.state(binding.internal_session_id)
            person=next(e for e in state['entities'].values() if e.get('role')=='interlocutor')
            self.assertEqual(person['name'],sender)
            self.assertEqual(person['binding_role'],'participant')
        with self.orch.db._get_connection() as conn:
            sessions=[r[0] for r in conn.execute("SELECT DISTINCT session_id FROM kernel_inputs WHERE source_id LIKE 'qq_inbox_%'")]
        self.assertEqual(len(sessions),2)

    def test_structured_channel_notice_preserves_input_without_becoming_a_conversation_command(self):
        import json
        from psyche.channel_material import kernel_material
        payload={'message':[{'type':'json','data':{'data':json.dumps({'prompt':'游戏活动',
            'meta':{'card':{'title':'请下载客户端','contentText':'本周活动'}},'config':{'token':'transport-only'}})}}]}
        material,origin=kernel_material(payload,'raw protocol')
        self.assertEqual(origin,'channel_notice');self.assertIn('本周活动',material)
        self.assertNotIn('transport-only',material)
        p={'entities':[{'id':'f','kind':'file','path':str(self.f.f.target)}],
            'needs':[{'subject':'f','mode':'achieve','predicate':'content','expected':'changed','quote':'请下载客户端'}],
            'coverage':[{'unit':0,'kind':'request'}]}
        self.f.accept('notice',material,p,origin=origin);self.f.advance()
        self.assertFalse(any(n.get('source_id')=='notice' for n in self.k.state(self.session)['needs']))
        self.assertEqual(self.f.f.target.read_text(encoding='utf-8'),'旧值')
        self.assertEqual(self.f.messages(),[])


if __name__=='__main__':unittest.main()
