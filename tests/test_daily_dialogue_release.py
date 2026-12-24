"""Daily dialogue regressions through durable reception and kernel decisions."""
import json
import time
import unittest
from unittest.mock import patch
from models.schemas import InboundEventRecord
from psyche.channel_material import message_text
from psyche.durable_inbox import DurableQQInbox
from psyche.local_symbolization import bind_known_references,validate_structure,validate_coverage
from tests import test_durable_qq_inbox as inbox_fixture
from tests import test_kernel_requests as request_fixture
from tests import test_experiential_continuity as continuity_fixture
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.f=inbox_fixture.DurableQQInboxTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.inbox=self.f.inbox;self.h=self.inbox.history;self.device=self.f.gateway.device_registry.qq
        self.now=time.time()

    def row(self,mid,stamp=None,sender='20000',text='你好'):
        return {'message_id':mid,'time':stamp or self.now,'sender':{'user_id':sender},
                'message':[{'type':'markdown','data':{'content':text}},{'type':'text','data':{'text':text}}]}

    def test_missed_push_same_second_duplicate_and_restart(self):
        rows=[self.row(-1),self.row(-2),self.row(3,sender='10000')]
        with patch.object(self.h,'call',return_value=rows):self.assertEqual(self.h.reconcile(self.device,'20000'),2)
        self.assertEqual(len(self.f.rows()[0]),2)
        self.assertTrue(all(r['content']=='你好' for r in self.f.rows()[0]))
        recovered=DurableQQInbox(self.f.gateway).history
        with patch.object(recovered,'call',return_value=rows):self.assertEqual(recovered.reconcile(self.device,'20000'),0)
        self.assertEqual(self.inbox.accept(self.f.payload('-1'))['status'],'duplicate')
        self.assertEqual(len(self.f.rows()[1]),2)

    def test_multiple_pages_admit_in_time_order_and_resume_scan(self):
        rows=[self.row(i,self.now-i) for i in range(100)]
        with patch.object(self.h,'call',return_value=rows):self.assertEqual(self.h.reconcile(self.device,'20000'),0)
        self.assertEqual(len(self.f.rows()[0]),0)
        restarted=DurableQQInbox(self.f.gateway).history
        with patch.object(restarted,'call',return_value=[rows[-1],self.row(100,self.now-100)]) as call:
            self.assertEqual(restarted.reconcile(self.device,'20000'),101)
            self.assertEqual(call.call_args.args[2],'99')
        with self.f.db._get_connection() as c:
            stamps=[r[0] for r in c.execute('SELECT timestamp FROM inbound_events ORDER BY rowid')]
        self.assertEqual(stamps,sorted(stamps))

    def test_history_failure_does_not_advance_or_lose_messages(self):
        with patch.object(self.h,'call',side_effect=OSError('offline')):
            with self.assertRaises(OSError):self.h.reconcile(self.device,'20000')
        self.assertIsNone(self.h.status()['contacts'][0]['checked_at'])
        with patch.object(self.h,'call',return_value=[self.row(10)]):self.assertEqual(self.h.reconcile(self.device,'20000'),1)

    def test_late_appearing_message_older_than_overlap_is_still_admitted(self):
        recent=self.row(1)
        with patch.object(self.h,'call',return_value=[recent]):self.h.reconcile(self.device,'20000')
        late=self.row(2,self.now-3600)
        with patch.object(self.h,'call',return_value=[late,recent]):self.assertEqual(self.h.reconcile(self.device,'20000'),1)

    def test_random_message_ids_do_not_reorder_same_second_speech(self):
        rows=[self.row(i,text=str(n)) for n,i in enumerate([50,-2,900,1])]
        with patch.object(self.h,'call',return_value=rows):self.h.reconcile(self.device,'20000')
        with self.f.db._get_connection() as c:contents=[r[0] for r in c.execute('SELECT content FROM inbound_events ORDER BY rowid')]
        self.assertEqual(contents,['0','1','2','3'])

    def test_media_not_misrepresented_and_markdown_only_not_empty(self):
        self.assertEqual(message_text({'message':[{'type':'markdown','data':{'content':'随便聊聊'}}]}),'随便聊聊')
        text=message_text({'message':[{'type':'image','data':{'url':'signed-secret'}}]})
        self.assertIn('尚未观察',text);self.assertNotIn('signed-secret',text)


class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.f=request_fixture.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.db=self.f.orch.db;self.session=self.f.session

    def event(self,eid,content,sender='owner',name='Lu',stamp=None):
        self.db.save_inbound_event(InboundEventRecord(event_id=eid,channel='qq',bot_account='bot',
            sender_id=sender,platform_message_id=eid,content=content,timestamp=stamp or time.time(),
            raw_data={'sender':{'nickname':name,'user_id':sender}}))

    def question(self,eid,text,participant=None):
        self.event(eid,text)
        self.f.f.accept(eid,text,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','mode':'answer','predicate':'interaction','quote':text,'unit':0,
                      'recall':{'terms':[],'participant':participant}}],'coverage':[{'unit':0,'kind':'question'}]})
        self.f.f.advance()

    def test_progress_is_not_invitation_and_named_fragment_recalls_other_dialogue(self):
        self.event('peer-in','我在练吉他。','peer','阿禾',time.time()-10)
        self.question('progress','你们聊得怎么样？')
        self.assertEqual(self.f.f.frames[-1]['intent'],'clarify_request')
        self.assertNotIn('邀请',str(self.f.f.frames[-1]))
        self.f.restart();self.k=self.f.k
        self.event('name','阿禾')
        self.f.f.accept('name','阿禾',{'entities':[{'id':'p','kind':'person','name':'阿禾'}],
             'coverage':[{'unit':0,'kind':'statement'}]})
        self.f.f.advance()
        self.assertIn('吉他',self.f.f.messages()[-1])
        frame=self.f.f.frames[-1]
        self.assertEqual(frame['evidence'][0]['source_id'],'peer-in')
        self.assertEqual(frame['stance'],'supported')

    def test_ambiguous_same_name_does_not_merge_two_peoples_experiences(self):
        self.event('a','喜欢吉他','p1','阿禾',time.time()-10)
        self.event('b','讨厌吉他','p2','阿禾',time.time()-9)
        self.question('q','你和阿禾聊了什么？','阿禾')
        self.assertEqual(self.f.f.frames[-1]['evidence'],[])

    def test_style_feedback_changes_next_frame_and_survives_restart(self):
        self.f.invitation()
        before=self.f.f.frames[-1]['expression_preferences']
        text='随便聊聊就好，不用这么严谨。'
        proposal={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'expression_style','value':'随意自然，不要逐项汇报',
                          'quote':text,'mode':'reported','unit':0}], 'coverage':[{'unit':0,'kind':'preference'}]}
        self.f.f.accept('feedback',text,proposal);self.f.f.advance()
        self.f.restart();self.k=self.f.k
        text='再聊一会儿吧。';p=self.f.request(text,mode='answer',predicate='conversation',expected=None)
        p['entities']=[{'id':'p','kind':'person','role':'self','name':'phi'}]
        self.f.f.accept('after-restart',text,p);self.f.f.advance()
        self.assertNotEqual(before,self.f.f.frames[-1]['expression_preferences'])
        self.assertIn('随意自然',str(self.f.f.frames[-1]['expression_preferences']))

    def test_new_daily_statement_forms_actual_reply_without_formal_invitation(self):
        text='今天排练很开心。'
        proposal={'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'today_activity','value':'排练很开心','quote':text,'mode':'reported','unit':0}],
            'coverage':[{'unit':0,'kind':'statement'}]}
        self.f.f.accept('daily',text,proposal);self.f.f.advance()
        self.assertIn('排练',self.f.f.messages()[-1])
        self.assertFalse(self.k.tick()['handled'])

    def test_contextual_role_reference_is_resolved_but_unknown_entity_is_rejected(self):
        proposal={'entities':[],'needs':[{'subject':'self','mode':'answer','predicate':'interaction','quote':'你们聊得怎样'}]}
        bind_known_references(proposal,[{'id':'own','kind':'person','role':'self','name':'phi'}])
        validate_structure(proposal)
        self.assertEqual(proposal['entities'][0]['role'],'self')
        proposal['needs'][0]['subject']='invented-person'
        bind_known_references(proposal,[{'id':'own','kind':'person','role':'self','name':'phi'}])
        with self.assertRaisesRegex(ValueError,'unresolved_subject'):validate_structure(proposal)

    def test_named_topic_after_invitation_does_not_become_a_history_request(self):
        self.f.invitation()
        self.f.f.accept('topic','吉他',{'entities':[{'id':'g','kind':'concept','name':'吉他'}],
            'coverage':[{'unit':0,'kind':'statement'}]})
        self.f.f.advance();frame=self.f.f.frames[-1]
        self.assertEqual(frame['intent'],'continue_conversation')
        self.assertEqual(frame['attribute'],'conversation_turn')
        self.assertIn('吉他',self.f.f.messages()[-1])
        self.assertIn('陪我聊',frame['question'])

    def test_actual_invitation_contract_alias_does_not_require_another_model_call(self):
        p={'entities':[{'id':'s','kind':'person','role':'self'}],
            'needs':[{'subject':'s','mode':'answer','predicate':'answer.conversation','quote':'就是想聊天','unit':0}],
            'coverage':[{'unit':0,'kind':'preference'}]}
        validate_structure(p);validate_coverage(p,['我没有需要帮忙的，就是想聊天'])
        self.assertEqual(p['needs'][0]['predicate'],'conversation')
        self.assertTrue(p['coverage'][0]['contextual_request'])
        p['needs'][0].update(predicate='self.answer.interaction',recall={'terms':['图片'],'participant':'interlocutor','days_ago':None})
        validate_structure(p);self.assertEqual(p['needs'][0]['predicate'],'interaction')

    def test_burst_statements_are_one_expression_with_all_sources_after_restart(self):
        for eid,text,predicate in [('a','最近在听电影原声。','listening'),('b','最喜欢里面的钢琴曲。','favorite_piece')]:
            self.f.f.accept(eid,text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
                'assertions':[{'subject':'p','predicate':predicate,'value':text,'quote':text,'mode':'reported','unit':0}],
                'coverage':[{'unit':0,'kind':'statement'}]})
        self.assertEqual(self.k.tick()['action'],'integrate_encounter')
        self.assertEqual(self.k.tick()['action'],'realize_meaning')
        self.f.restart();self.k=self.f.k;self.f.f.advance()
        messages=self.f.f.messages();self.assertEqual(len(messages),1)
        self.assertIn('原声',messages[0]);self.assertIn('钢琴',messages[0])
        needs=[n for n in self.k.state(self.session)['needs'] if n.get('source_id') in ('a','b')]
        self.assertTrue(all(n['status']=='satisfied' for n in needs))
        self.assertEqual(len({n['expression_receipt']['message_id'] for n in needs}),1)

    def test_attachment_is_perceived_without_turning_transport_label_into_speech(self):
        eid='media';payload={'self_id':'bot','user_id':'friend','message':[{'type':'image','data':{'file':'image.gif'}}]}
        self.db.save_inbound_event(InboundEventRecord(event_id=eid,channel='qq',bot_account='bot',sender_id='friend',
            platform_message_id=eid,content='[收到图片；尚未观察其视觉内容]',raw_data=payload,timestamp=time.time()))
        result=self.f.orch.cognition.accept_inbound(payload,eid)
        state=self.k.state(result['session_id'])
        self.assertFalse(state['attachments'][eid]['content_observed'])
        self.assertFalse(any(n.get('source_id')==eid for n in state['needs']))
        with self.db._get_connection() as c:
            self.assertIsNone(c.execute('SELECT 1 FROM kernel_inputs WHERE source_id=?',(eid,)).fetchone())
            self.assertIsNone(c.execute('SELECT 1 FROM local_symbolization_calls WHERE source_id=?',(eid,)).fetchone())

    def test_old_attachment_assertions_are_reclassified_on_restart(self):
        payload={'message':[{'type':'image','data':{'file':'a.gif'}}]}
        self.db.save_inbound_event(InboundEventRecord(event_id='old-media',channel='qq',bot_account='bot',sender_id='friend',
            platform_message_id='old-media',content='附件尚未观察',raw_data=payload,timestamp=time.time()))
        text='附件尚未观察'
        self.f.f.accept('old-media',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'observation_status','value':text,'quote':text,'mode':'reported','unit':0}],
            'coverage':[{'unit':0,'kind':'statement'}]})
        self.f.restart();self.k=self.f.k
        state=self.k.state(self.session)
        self.assertEqual(state['assertions'][-1]['status'],'invalid_transport_attribution')
        self.assertTrue(all(n['status']=='superseded' for n in state['needs'] if n.get('source_id')=='old-media'))
        self.assertNotEqual(state.get('dialogue',{}).get('last_source'),'old-media')
        with self.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT origin FROM kernel_inputs WHERE source_id='old-media'").fetchone()[0],'attachment_observation')

    def test_cancelled_conversation_leader_does_not_lose_other_unanswered_experience(self):
        for eid,text,predicate in [('a','在练吉他。','practice'),('b','周末要出去走走。','weekend')]:
            self.f.f.accept(eid,text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
                'assertions':[{'subject':'p','predicate':predicate,'value':text,'quote':text,'mode':'reported','unit':0}],
                'coverage':[{'unit':0,'kind':'statement'}]})
        self.k.tick();state=self.k.state(self.session)
        leader=next(n for n in state['needs'] if n.get('conversation_members'))
        child=next(n for n in state['needs'] if n['id'] in leader['conversation_members'])
        quote=child['quote'];self.k.supersede(leader,'fixture_withdrawal')
        self.k.save(self.session,state,'fixture_withdrawal',{})
        self.f.f.advance()
        self.assertEqual(self.f.f.messages(),[quote])

    def test_retry_does_not_let_same_person_followup_overtake_question(self):
        self.k.ingest(self.session,'first','你们聊得怎么样？')
        self.k.ingest(self.session,'second','阿禾')
        with patch.object(self.k.symbolizer,'interpret',return_value={'status':'failed','error':'503'}) as model:
            self.assertEqual(self.k.tick()['action'],'symbolization_failed')
            with self.db._get_connection() as c:
                c.execute("UPDATE kernel_inputs SET retry_after=? WHERE source_id='first'",(time.time()+60,))
            self.k.tick()
            self.assertEqual(model.call_count,1)
        with self.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE source_id='second'").fetchone()[0],'pending')

    def test_topic_closure_survives_restart_without_erasing_experience_or_other_work(self):
        text='图片到底怎么回事？';self.question('image-question',text,'interlocutor')
        state=self.k.state(self.session)
        state['assertions'].append({'id':'retained','subject':state['self_id'],'predicate':'record',
            'value':'有过一次附件事件','quote':'附件事件','source_id':'old-event','status':'active',
            'epistemic_status':'observed_text','attribution':'old-event'})
        state['needs'].append({'id':'unrelated-file','subject':'file-fixture','predicate':'content','mode':'achieve',
            'source_id':'earlier-work','quote':'写文件','expected':'内容','status':'waiting'})
        self.k.save(self.session,state,'fixture_independent_work',{})
        text='图片的事别管啦。'
        proposal={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
            'needs':[{'subject':'s','predicate':'conversation','mode':'withdraw','expected':None,'quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]}
        validate_structure(proposal);validate_coverage(proposal,[text],True)
        self.f.f.accept('closure',text,proposal)
        self.f.restart();self.k=self.f.k
        state=self.k.state(self.session)
        self.assertEqual(next(n for n in state['needs'] if n['source_id']=='image-question')['status'],'superseded')
        self.assertEqual(next(n for n in state['needs'] if n['id']=='unrelated-file')['status'],'waiting')
        self.assertEqual(next(a for a in state['assertions'] if a['id']=='retained')['status'],'active')
        closure=next(n for n in state['needs'] if n.get('response_kind')=='acknowledge_withdrawal')
        frame=self.k.meaning.frame(state,closure)
        self.assertEqual(frame['stance'],'supported');self.assertTrue(frame['closed_topics'])
        self.assertTrue(state['dialogue']['closed'])
        text='周末我打算练琴。'
        self.f.f.accept('new-topic',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'weekend','value':text,'quote':text,'unit':0,'mode':'reported'}],
            'coverage':[{'unit':0,'kind':'statement'}]})
        self.assertFalse(self.k.state(self.session)['dialogue'].get('closed'))

    def test_named_person_in_current_statement_brings_current_actual_interaction(self):
        self.event('peer-current','刚才在聊吉他。','peer','阿禾',time.time()-10)
        text='你和阿禾可以继续聊会儿。';self.event('permission',text)
        self.f.f.accept('permission',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'},
            {'id':'a','kind':'person','name':'阿禾'}],
            'assertions':[{'subject':'p','predicate':'permission','value':text,'quote':text,'unit':0,'mode':'reported'}],
            'coverage':[{'unit':0,'kind':'statement'}]})
        state=self.k.state(self.session);need=next(n for n in state['needs'] if n['source_id']=='permission')
        frame=self.k.meaning.frame(state,need)
        self.assertTrue(any(e['source_id']=='peer-current' and '吉他' in e['text'] for e in frame['context']))

    def test_emotion_response_retains_known_cause_and_attachment_is_not_utterance_in_recall(self):
        self.db.save_inbound_event(InboundEventRecord(event_id='gif',channel='qq',bot_account='bot',sender_id='owner',
            platform_message_id='gif',content='[收到图片；尚未观察其视觉内容]',timestamp=time.time()-2,
            raw_data={'message':[{'type':'image','data':{'file':'gif'}}]}))
        text='今天排练终于没弹错，挺开心的。';self.event('happy',text)
        self.f.f.accept('happy',text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'assertions':[{'subject':'p','predicate':'feeling','value':'开心','quote':'挺开心的','unit':0,'mode':'reported'}],
            'coverage':[{'unit':0,'kind':'statement'}]})
        state=self.k.state(self.session);need=next(n for n in state['needs'] if n['source_id']=='happy')
        frame=self.k.meaning.frame(state,need)
        self.assertTrue(any(e.get('context_role')=='whole_current_experience' and '排练终于没弹错' in e['text'] for e in frame['context']))
        media=next(e for e in frame['context'] if e['source_id']=='gif')
        self.assertEqual(media['epistemic_status'],'received_attachment_unobserved')
        self.assertNotEqual(media['speaker'],'interlocutor')

    def test_partial_message_cannot_execute_during_retry_wait(self):
        target=self.f.f.f.target
        original=target.read_text(encoding='utf-8') if target.exists() else None
        self.k.ingest(self.session,'compound','写入文件。还有其他条件。')
        proposal={'entities':[{'id':'f','kind':'file','path':str(target)}],
            'needs':[{'subject':'f','mode':'achieve','predicate':'content','expected':'新内容','quote':'写入文件。','unit':0}],
            'coverage':[{'unit':0,'kind':'request'}]}
        with patch.object(self.k.symbolizer,'interpret',side_effect=[{'status':'interpreted','proposal':proposal,'call_id':'one'},
                                                                  {'status':'failed','error':'503'}]):
            self.assertEqual(self.k.tick()['action'],'symbolize_local_material')
            self.assertEqual(self.k.tick()['action'],'symbolization_failed')
        self.k.tick()
        self.assertEqual(target.read_text(encoding='utf-8') if target.exists() else None,original)

    def test_episode_recall_includes_actual_outgoing_and_excludes_unsent_draft(self):
        now=time.time()
        self.event('peer','在练吉他。','peer','阿禾',now-20)
        binding=self.db.get_or_create_session_binding(channel='qq',bot_account='bot',sender_id='peer')
        with self.db._get_connection() as c:
            for oid,text,status in [('sent','第一首曲子是什么？','accepted'),('unsent','未发送的猜测','pending')]:
                c.execute('INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,content,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                          (oid,binding.internal_session_id,'peer','qq',text,status,now-10,now-10))
        self.question('q','你和阿禾聊了什么？','阿禾')
        refs={e['source_id'] for e in self.f.f.frames[-1]['evidence']}
        self.assertEqual(refs,{'peer','sent','peer:exchange','sent:exchange'})
        self.assertEqual(self.f.f.frames[-1]['stance'],'supported')


class IndividualGrowthTests(unittest.TestCase):
    def test_contact_experience_joins_same_individual_then_independent_action_survives_restart(self):
        f=continuity_fixture.ContinuityTests();f.setUp();self.addCleanup(f.doCleanups)
        f.persona();first=f.offer('first.txt','植物需要水。','a');first_read=f.step()
        from tests.test_contact_understanding import finish_reference
        finish_reference(f.k,f.session,first_read['receipt_id'])
        peer=f.orch.db.get_or_create_session_binding(channel='qq',bot_account='one',sender_id='friend')
        home=f.orch.db.get_or_create_session_binding(channel='qq',bot_account='one',sender_id='owner').internal_session_id
        with f.orch.db._get_connection() as c:
            c.execute('UPDATE session_bindings SET internal_session_id=? WHERE binding_key=?',(f.session,peer.binding_key))
        f.orch.deliberation_engine.host_session_id=home
        next_resource=f.offer('second.txt','植物叶片需要光照。','a')
        alternative=f.offer('alternative.txt','植物种子需要水。','b')
        f.k.continuity.reconcile(f.session);f.k.continuity.reconcile(home)
        joined=next(n for n in f.k.state(home)['needs'] if n.get('mode')=='inquiry')
        self.assertEqual(joined['contacts'][0]['resource'],first)
        self.assertEqual(f.need()['status'],'superseded')
        choice=f.k.continuity.choose(f.k.state(home),joined)
        self.assertEqual(choice['subject'],next_resource)
        scores={c['resource']:c['expected_gain'] for c in choice['candidates']}
        self.assertGreater(scores[next_resource],scores[alternative])
        self.assertTrue(choice['selected']['experience_receipts'])
        f.k=f.orch.local_kernel=LocalCognitiveKernel(f.orch)
        step=f.k.advance(home)
        self.assertEqual(step['action'],'inquiry_contact');self.assertEqual(step['resource'],next_resource)
        finish_reference(f.k,home,step['receipt_id'])
        f.k.continuity.reconcile(f.session)
        learned=f.k.continuity.learned_context(f.session,joined['topic'])
        self.assertEqual(len(learned),2)
        self.assertTrue(any('光照' in e['text'] for e in learned))
        self.assertEqual(len(next(n for n in f.k.state(home)['needs'] if n.get('mode')=='inquiry')['contacts']),2)
        text='植物需要什么？';f.k.ingest(f.session,'later-question',text)
        f.k.adopt(f.session,'later-question',text,{'entities':[{'id':'plant','kind':'concept','name':'植物'}],
            'needs':[{'subject':'plant','predicate':'requirement','mode':'answer','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'question'}]},'fixture')
        state=f.k.state(f.session);need=next(n for n in state['needs'] if n['source_id']=='later-question')
        frame=f.k.meaning.frame(state,need)
        self.assertTrue(any('光照' in e['text'] for e in frame['context']))

    def test_other_account_does_not_merge_into_this_individual(self):
        f=continuity_fixture.ContinuityTests();f.setUp();self.addCleanup(f.doCleanups)
        a=f.orch.db.get_or_create_session_binding(channel='qq',bot_account='one',sender_id='owner')
        b=f.orch.db.get_or_create_session_binding(channel='qq',bot_account='two',sender_id='friend')
        f.orch.deliberation_engine.host_session_id=a.internal_session_id
        self.assertEqual(f.k.continuity.home(b.internal_session_id),b.internal_session_id)


if __name__=='__main__':unittest.main()
