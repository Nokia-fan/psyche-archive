"""Causal initiative: experience -> own question -> contact -> later expression."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from tests import test_experiential_continuity as continuity_fixture
from tests import test_local_cognitive_kernel as local_fixture
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class InitiativeTests(unittest.TestCase):
    def setUp(self):
        self.f=continuity_fixture.ContinuityTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.orch=self.f.orch;self.session=self.f.session
        self.k.prepare_session(self.session);self.f.persona(interest=False)
        self.orch.dyn_params.enable_kernel_web_discovery=True

    def encounter(self):
        text='我喜欢植物，最近在观察植物叶片。'
        self.k.adopt(self.session,'encounter',text,{'entities':[
            {'id':'p','kind':'person','role':'interlocutor','name':'Lu'},{'id':'t','kind':'concept','name':'植物'}],
            'relations':[{'subject':'p','predicate':'interested_in','value':'t','mode':'reported','quote':'我喜欢植物','unit':0}],
            'assertions':[{'subject':'p','predicate':'recent_activity','value':'观察植物叶片','mode':'reported','quote':text,'unit':0}],
            'coverage':[{'unit':0,'kind':'preference'}]},'fixture')
        first=self.k.tick();self.assertEqual(first['action'],'integrate_encounter')

    def step(self,receipt):
        with patch.object(self.orch.tools,'execute',return_value=receipt):
            return self.k.tick()

    def search(self,next_offset=None):
        data={'query':{'search':[{'title':'植物'}]}}
        if next_offset is not None:data['continue']={'sroffset':next_offset}
        return {'success':True,'status':'success','result':{'body':json.dumps(data)}}

    def article(self,text='植物叶片通过光合作用利用光能。'):
        return {'success':True,'status':'success','result':{'body':json.dumps({'query':{'pages':{'1':{'extract':text}}}})}}

    def inquiry(self):return next(n for n in self.k.state(self.session)['needs'] if n.get('mode')=='inquiry')

    def test_encounter_creates_own_question_not_permanent_interest_then_searches_and_reads(self):
        self.encounter()
        first=self.step(self.search());self.assertEqual(first['action'],'discover_interest_sources')
        own=self.k.state(self.session)['self_id']
        self.assertFalse(any(r['subject']==own for r in self.k.social.active(self.k.state(self.session),'interested_in')))
        self.assertEqual(self.inquiry()['origin'],'own_question_from_encounter')
        self.assertEqual(self.inquiry()['evidence_refs'],['encounter'])
        second=self.step(self.article());self.assertEqual(second['action'],'inquiry_contact')
        self.assertGreater(second['new_observations'],0)
        self.k.attention.reconcile(self.session)
        followups=[n for n in self.k.state(self.session)['needs'] if n.get('response_kind')=='share_learning']
        self.assertEqual(len(followups),1)
        self.assertEqual(followups[0]['source_id'],second['receipt_id'])
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        self.k.attention.reconcile(self.session)
        self.assertEqual(len([n for n in self.k.state(self.session)['needs'] if n.get('response_kind')=='share_learning']),1)

    def test_same_encounter_without_understanding_orientation_does_not_manufacture_curiosity(self):
        self.encounter();state=self.k.state(self.session);state['relations']=[r for r in state['relations'] if r['predicate']!='values']
        self.k.save(self.session,state,'fixture_remove_orientation',{})
        self.k.continuity.reconcile(self.session)
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.session)['needs']))

    def test_next_page_is_selected_from_actual_cursor_and_restart_does_not_reset_it(self):
        self.encounter();self.step(self.search(next_offset=3));self.step(self.article())
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        state=self.k.state(self.session);need=self.inquiry()
        choice=self.k.continuity.choose(state,need)
        self.assertEqual(choice['operation'],'discover');self.assertEqual(choice['offset'],3)
        self.assertIn('sroffset=3',choice['url'])

    def test_next_search_awaits_its_recent_interpretation_without_blocking_local_only_mode(self):
        self.encounter();self.step(self.search(next_offset=3));self.step(self.article())
        self.orch.ego.config.remote_calls_enabled=True
        self.assertEqual(self.k.continuity.choose(self.k.state(self.session),self.inquiry())['reason'],'integrating_recent_observation')
        self.orch.ego.config.remote_calls_enabled=False
        self.assertEqual(self.k.continuity.choose(self.k.state(self.session),self.inquiry())['operation'],'discover')

    def test_unanswered_inquiry_can_choose_known_person_once_without_owner_prompt(self):
        self.orch.deliberation_engine.host_session_id=self.session;self.k.prepare_session(self.session);self.f.persona(interest=False);self.encounter()
        self.step(self.search());self.step(self.article());self.k.tick()
        for _ in range(6):self.k.tick()
        contacts=[n for n in self.k.state(self.session)['needs'] if n.get('origin')=='kernel_inquiry_gap']
        self.assertEqual(len(contacts),1);self.assertIn('植物',contacts[0]['contact_question'])
        self.assertEqual(contacts[0]['contact_basis']['peer_interest_source'],'encounter')
        self.assertTrue(contacts[0].get('expression_receipt'))
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)
        for _ in range(5):self.k.tick()
        self.assertEqual(len([n for n in self.k.state(self.session)['needs'] if n.get('origin')=='kernel_inquiry_gap']),1)

    def test_truncated_reading_opens_body_reader_and_does_not_repeat_same_html(self):
        self.f.persona();resource=self.k.continuity.encounter(self.session,kind='web',location='https://zh.wikipedia.org/wiki/植物',topic_names=['植物'],source_id='fixture')
        step=self.step({'success':True,'result':{'body':'<nav>植物目录</nav>','truncated':True}})
        self.assertEqual(step['gain'],0)
        self.k.desire.reconcile(self.session)
        state=self.k.state(self.session)
        episode=next(e for e in state['primary']['episodes'].values() if e.get('tool_action_id')==step['receipt_id'])
        self.assertEqual(episode['status'],'pending')
        self.assertFalse(any(t['action_id']==episode['action_id'] for t in state['primary']['traces']))
        next_step=self.step(self.article())
        self.assertEqual(next_step['action'],'inquiry_contact');self.assertNotEqual(next_step['resource'],resource)
        self.assertGreater(next_step['new_observations'],0)
        state=self.k.state(self.session)
        self.assertEqual(state['primary']['episodes'][episode['action_id']]['tool_action_id'],next_step['receipt_id'])

    def test_closed_concern_does_not_create_new_curiosity_or_contact(self):
        self.encounter();state=self.k.state(self.session)
        for concern in state['ongoing_attention'].values():concern['followup_suspended']=True
        self.k.save(self.session,state,'fixture_closed',{})
        self.k.continuity.reconcile(self.session)
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.session)['needs']))

    def test_incidental_noun_does_not_become_an_exploration_goal(self):
        self.encounter();state=self.k.state(self.session)
        state['relations']=[r for r in state['relations'] if r['predicate']!='interested_in']
        self.k.save(self.session,state,'fixture_incidental_topic',{})
        self.k.continuity.reconcile(self.session)
        self.assertFalse(any(n.get('mode')=='inquiry' for n in self.k.state(self.session)['needs']))

    def test_another_question_reuses_one_actual_reading_without_another_tool_call(self):
        self.f.persona();self.orch.dyn_params.enable_kernel_web_discovery=False
        self.f.offer('both.txt','植物利用光照。光照影响植物。');first=self.k.tick()
        self.assertEqual(first['action'],'inquiry_contact')
        self.k.adopt(self.session,'connection','植物与光照有关。',{'entities':[{'id':'p','kind':'concept','name':'植物'},
            {'id':'l','kind':'concept','name':'光照'}],'relations':[{'subject':'p','predicate':'associated_with','value':'l',
                'mode':'reported','quote':'植物与光照有关。'}]},'fixture',source_kind='contact_observation')
        state=self.k.state(self.session);other=next(e['id'] for e in state['entities'].values() if e.get('name')=='光照')
        from copy import deepcopy
        n=deepcopy(self.inquiry());n.update(id='other_question',topic=other,contacts=[],knowledge={},status='open')
        state['needs'].append(n)
        choice=self.k.continuity.choose(state,n);self.assertEqual(choice['operation'],'recall_contact')
        self.assertEqual(choice['receipt_id'],first['receipt_id'])

    def test_new_reading_appraisal_does_not_rewrite_selected_expression_material(self):
        self.encounter();self.step(self.search());self.step(self.article());self.k.attention.reconcile(self.session)
        state=self.k.state(self.session);need=next(n for n in state['needs'] if n.get('response_kind')=='share_learning')
        selected=self.k.meaning.frame(state,need);need.update(expression_frame=selected,phase='interpret_expression',draft='fixture')
        inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry');inquiry['contacts'].append({**inquiry['contacts'][-1],'receipt_id':'later','gain':0})
        self.assertEqual(self.k.meaning.frame(state,need),selected)

    def test_selected_expression_is_not_starved_by_new_unselected_work(self):
        self.encounter();self.step(self.search());self.step(self.article());self.k.attention.reconcile(self.session)
        from tests.test_contact_understanding import finish_reference
        finish_reference(self.k,self.session);self.k.attention.reconcile(self.session)
        state=self.k.state(self.session);need=next(n for n in state['needs'] if n.get('response_kind')=='share_learning')
        need.update(phase='interpret_expression',last_selected=time.time())
        self.orch.ego.config.remote_calls_enabled=True
        selected,_=self.k.select(state,session=self.session)
        self.assertEqual(selected['id'],need['id'])

    @patch('urllib.request.urlopen', side_effect=OSError('no network in local reading trial'))
    def test_new_readings_do_not_create_a_backlog_of_simultaneous_speech_intentions(self, _offline):
        self.encounter();self.step(self.search());self.step(self.article());self.k.attention.reconcile(self.session)
        from tests.test_contact_understanding import finish_reference
        finish_reference(self.k,self.session);self.k.attention.reconcile(self.session)
        self.f.offer('later.txt','植物的根系吸收水分。')
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            self.k.tick();self.k.attention.reconcile(self.session)
            if len(self.inquiry()['knowledge'])>=2:break
            # Real file work can complete on another thread; a fixed number
            # of rapid polls is not an execution-completion deadline.
            time.sleep(.02)
        state=self.k.state(self.session)
        pending=[n for n in state['needs'] if n.get('response_kind')=='share_learning' and n['status']=='open']
        self.assertEqual(len(pending),1);self.assertGreaterEqual(len(self.inquiry()['knowledge']),2)

    def test_withdrawn_curiosity_reconsiders_unsent_expression_but_retains_experience(self):
        self.encounter();self.step(self.search());self.step(self.article());self.k.attention.reconcile(self.session)
        state=self.k.state(self.session);state['relations']=[r for r in state['relations'] if r['predicate']!='interested_in']
        self.k.save(self.session,state,'fixture_revised_basis',{})
        self.k.continuity.reconcile(self.session);self.k.attention.reconcile(self.session)
        state=self.k.state(self.session)
        self.assertTrue(self.inquiry()['knowledge'])
        self.assertFalse(any(n.get('response_kind')=='share_learning' and n['status']=='open' for n in state['needs']))
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE origin='contact_reference'").fetchone()[0],'retained_observation')
        # A later, genuinely supported interest can reuse the retained material.
        self.f.persona();self.k.continuity.reconcile(self.session)
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM kernel_inputs WHERE origin='contact_reference'").fetchone()[0],'pending')

    def test_next_turn_recalls_actual_read_receipt_but_not_an_unfounded_old_claim(self):
        self.f.persona();self.f.offer('read.txt','植物需要水。');read=self.k.tick();now=time.time()
        from models.schemas import InboundEventRecord
        self.k.db.save_inbound_event(InboundEventRecord(event_id='ack',channel='qq',bot_account='10000',sender_id='20000',
            platform_message_id='ack',content='原来如此。',timestamp=now+1,raw_data={}))
        with self.k.db._get_connection() as c:
            for oid,source,text in [('actual',read['receipt_id'],'我读到植物需要水。'),('invented','nonexistent-action','我还做过饭。')]:
                c.execute('INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,source_event_id,content,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                    (oid,self.session,'20000','qq',source,text,'accepted',now,now))
        context=self.k.recall.context({'source_id':'ack'})
        performed=[e for e in context if e.get('performed_by')=='self']
        self.assertEqual(len(performed),1);self.assertEqual(performed[0]['source_id'],read['receipt_id'])
        self.assertEqual(performed[0]['text'],'植物需要水。')
        self.assertTrue(any(e['source_id']=='invented' and e['epistemic_status']=='recorded_outbound_message' for e in context))

    def test_verification_boundary_is_not_a_new_feeling_or_verified_fact(self):
        from psyche.kernel_expression import KernelExpression
        catalog=[{'id':'boundary','kind':'epistemic_boundary','text':'材料尚未独立核实。'}]
        def check(kind):return KernelExpression.check('材料尚未独立核实。',{'segments':[{'text':'材料尚未独立核实。','act':'statement',
            'claims':[{'kind':kind,'meaning_id':'boundary','match':'entailed'}]}]},catalog)
        self.assertFalse(check('self_knowledge'));self.assertTrue(check('self_feeling'));self.assertTrue(check('external_fact'))

    def test_peer_declining_contact_keeps_actual_question_without_sending(self):
        self.orch.deliberation_engine.host_session_id=self.session;self.k.prepare_session(self.session);self.f.persona(interest=False)
        self.encounter();self.step(self.search());self.step(self.article())
        self.k.adopt(self.session,'silence','先不要主动找我。',{'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'Lu'}],
            'relations':[{'subject':'p','predicate':'expression_preference','value':'silence','mode':'reported','quote':'先不要主动找我。'}]},'fixture')
        for _ in range(4):self.k.tick()
        self.assertFalse(any(n.get('origin')=='kernel_inquiry_gap' for n in self.k.state(self.session)['needs']))
        self.assertTrue(self.inquiry()['knowledge'])


class ToolIndependenceTests(unittest.TestCase):
    def setUp(self):
        self.f=local_fixture.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.tool_worker_fixture.stop()
        self.k=self.f.kernel;self.s=self.f.session;self.f.seed()
        self.release=threading.Event();self.addCleanup(self.finish)

    def finish(self):
        self.release.set()
        if self.k.tool_jobs.thread:self.k.tool_jobs.thread.join(5)

    def test_actual_blocked_tool_allows_other_kernel_decision_and_receipt_is_integrated_once(self):
        entered=threading.Event();original=self.f.orch.tools.execute
        def slow(*args,**kwargs):
            entered.set();self.release.wait(5);return original(*args,**kwargs)
        other=self.f.orch.cognition.web_session()
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.f.orch.tools,'execute',side_effect=slow) as tool:
            first=self.k.tick();self.assertTrue(entered.wait(1));self.assertEqual(first['action'],'await_tool_receipt')
            # A locally known identity question can progress in another context
            # while actual file I/O is deliberately held. No synthetic feeling.
            self.k.adopt(other,'name','你叫什么？',{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'}],
                'needs':[{'subject':'s','predicate':'name','mode':'answer','quote':'你叫什么？'}]},'fixture')
            started=time.monotonic();second=self.k.tick()
            self.assertEqual(second['action'],'express');self.assertLess(time.monotonic()-started,1)
            self.assertTrue(self.k.tool_jobs.busy);self.assertEqual(tool.call_count,1)
            self.finish()
            third=self.k.tick();self.assertEqual(third['action'],'read_file')
            self.assertEqual(third['action_id'],first['action_id']);self.assertEqual(tool.call_count,1)
            state=self.k.state(self.s);self.assertNotIn('pending_operation',state)

    def test_receipt_completed_before_restart_is_adopted_without_repeating_tool(self):
        original=self.f.orch.tools.execute
        def slow(*args,**kwargs):self.release.wait(5);return original(*args,**kwargs)
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.f.orch.tools,'execute',side_effect=slow):
            first=self.k.tick();self.assertEqual(first['action'],'await_tool_receipt');self.finish()
        self.k=self.f.orch.local_kernel=LocalCognitiveKernel(self.f.orch)
        with patch.object(self.f.orch.tools,'execute',side_effect=AssertionError('Do not repeat the completed action')):
            result=self.k.advance(self.s)
        self.assertEqual(result['action_id'],first['action_id']);self.assertEqual(result['action'],'read_file')


if __name__=='__main__':unittest.main()
