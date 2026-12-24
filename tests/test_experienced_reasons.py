import json
import unittest
from types import SimpleNamespace

from psyche.grounded_reasoning import initial, incorporate
from psyche.information_intake import compile_graph
from psyche.kernel_proposition_query import PropositionQuery
from tests import test_grounded_reasoning as reasoning_helpers
from tests import test_kernel_proposition_query as proposition_helpers
from tests import test_kernel_native_dialogue as dialogue_helpers
from tests import test_experienced_communication_affect as affect_helpers


class ReasonQuestions(unittest.TestCase):
    def setUp(self):
        self.fixture=proposition_helpers.PropositionQueryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.state=initial()
        self.fixture.kernel.reasoning=SimpleNamespace(state=lambda _:self.state)

    def record(self, text, source, at, *, why=False):
        catalog=self.state['terms']
        packet=reasoning_helpers.packet(text,catalog)
        if why:
            packet['units'][0]['ask_for']='reason'
        graph=compile_graph(text,packet,'external',catalog)
        handled=incorporate(self.state,graph,text,source,'会话','说话人',at)
        self.fixture.conn.execute("INSERT INTO reasoning_inbox VALUES('s',?,'会话','说话人','external',?,'integrated',?)",
                                 (source,at,text))
        self.fixture.conn.execute("INSERT INTO information_intake_v1 VALUES('s',?,?,'external','说话人','会话',?)",
                                 (source,text,json.dumps(graph)))
        return handled

    def why(self, source):
        return PropositionQuery(self.fixture.kernel,'s',self.fixture.state,
            dict(source_id=source,quote='B?',predicate='reason_for_event',subject='shell')).answer()

    def test_reason_requires_rule_and_premises_at_question_time(self):
        self.record('A>B','rule',1)
        self.assertFalse(self.record('B?','before',2,why=True))
        self.record('A','premise',3)
        self.record('B?','after',4,why=True)
        self.assertEqual(self.why('before')['stance'],'partial')
        answer=self.why('after')
        self.assertEqual(answer['stance'],'supported')
        self.assertEqual({e['source_id'] for e in answer['evidence']},{'rule','premise'})
        self.assertNotIn('before',[q['source'] for q in self.state['questions'].values()])
        self.record('~A','counter',5)
        self.record('B?','conflict',6,why=True)
        self.assertEqual(self.why('conflict')['stance'],'partial')
        self.assertEqual(self.why('after')['stance'],'supported')

    def test_knowing_result_alone_cannot_supply_a_reason(self):
        self.record('B','fact',1)
        self.record('B?','why',2,why=True)
        self.assertEqual(self.why('why')['stance'],'unknown')


class SelfReasonQuestions(unittest.TestCase):
    def setUp(self):
        self.f=dialogue_helpers.NativeDialogueTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def ask(self,source,quote,attribute):
        self.assertTrue(self.f.admit(source,quote,attribute))
        self.f.kernel.native_dialogue.step(self.f.session)
        self.f.kernel.native_dialogue.step(self.f.session)
        return self.f.outputs()[-1]

    def test_expression_reason_reads_actual_prior_expression_not_a_private_wish(self):
        self.ask('first','现在几点了？','local_time')
        output,meta=self.f.outputs()[-1]
        self.assertIn('operation',meta['selection'])
        text,why=self.ask('why','你刚才为什么这么说？','expression_reason')
        self.assertIn(output,text)
        self.assertIn('回答你的问题',text)
        self.assertIn('first',why['evidence_refs'])
        text,_=self.ask('plan','你本来想说什么？','intended_expression')
        self.assertIn('没找到',text)

    def test_grounded_expression_reason_reads_original_choice_and_excludes_later_retelling(self):
        from psyche.experienced_reasons import expression_reason
        from psyche.grounded_reasoning import ident
        from psyche.information_intake import compile_graph

        session = self.f.session
        wording = '前面你主动告诉我铜环发生振动时，你为什么选择说出来？'
        packet = dict(nodes=[dict(id=node,kind=kind,quote=quote) for node,kind,quote in [
            ('object','object','铜环'), ('speech','concept','主动告诉'),
            ('event','concept','振动'), ('choice','concept','选择说出来')]],
            units=[dict(id=uid, act=act, form='event', mode='plain', polarity='positive', predicate=pred,
                        roles=roles, links=links, quote=quote, **({'ask_for':'reason'} if act=='ask' else {}))
                   for uid,act,pred,roles,links,quote in [
            ('ask','ask','choice',{'agent':'@addressee'}, {'content':['said']},wording),
            ('said','embedded','speech',{'agent':'@addressee','recipient':'@speaker'},
             {'content':['claim']},'你主动告诉我铜环发生振动'),
            ('claim','embedded','event',{'agent':'object'}, {},'铜环发生振动')]])
        graph = compile_graph(wording, packet, 'external', {})
        roles = graph['units']['p3']['roles']
        graph['bindings'] = {roles['agent']:'object-ref', graph['units']['p3']['predicate']:'event-ref'}
        head = '+' + ident(['world','event','event-ref',{'agent':'object-ref'}])
        with self.f.kernel.db._get_connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS information_intake_v1(
                session_id TEXT,source_id TEXT,material TEXT,origin TEXT,world TEXT,graph_json TEXT)""")
            conn.execute("""INSERT INTO information_intake_v1
                (session_id,source_id,material,origin,world,graph_json) VALUES (?,?,?,'external','world',?)""",
                (session,'question',wording,json.dumps(graph)))
            conn.execute("""DELETE FROM session_bindings WHERE internal_session_id=?""", (session,))
            conn.execute("""INSERT INTO session_bindings(binding_key,channel,bot_account,sender_id,internal_session_id,
                         enabled,created_at,updated_at) VALUES ('web:test:reader','web','test','reader',?,1,1,1)""",(session,))
            conn.execute("""INSERT INTO reasoning_inbox
                         (session,source,world,speaker,origin,status,received,text,web_binding_key,web_binding_at)
                         VALUES (?,'observed','world','reader','external','integrated',2,'铜环动了','web:test:reader',1)""",
                         (session,))
            choice = dict(head=head,proof=['proof'],receipt='selection',decision='express',should_express=True,
                          binding=['web:test:reader',1],encounter_source='observed',mode='offer_new_connection',
                          reason='elective_expression_comparison',alternatives={'speak':.4,'leave_space':.1,'continue_private':.2})
            conn.execute("""INSERT INTO kernel_transitions VALUES ('selection',?,'grounded_expression_considered',?,3)""",
                         (session,json.dumps(choice)))
            meta = dict(expression_origin='kernel_grounded_inference',head=head,proof=['proof'],expression_choice=choice)
            for mid,seq,text,metadata in [('said',1,'铜环发生振动。',meta),
                    ('retold',2,'我说的是「铜环发生振动。」。',dict(expression_origin='kernel_native_dialogue')),
                    ('old',3,'旧判断',dict(expression_origin='kernel_grounded_inference'))]:
                conn.execute("""INSERT INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                               VALUES (?,?,?,'assistant',?,?,?)""", (mid,session,seq,text,3+seq,json.dumps(metadata)))
            need = dict(predicate='expression_reason',quote=wording,source_id='question',
                        expected='铜环发生振动')
            answer, refs, observed = expression_reason(conn,session,need,10)
            self.assertIn('和你分享',answer)
            self.assertEqual(refs,['said','selection','observed'])
            self.assertEqual(observed['alternatives'],choice['alternatives'])
            unspoken = dict(need,quote='为什么说「铜环发生振动」？')
            self.assertIsNone(expression_reason(conn,session,unspoken,10))
            graph['units']['p3']['polarity'] = 'negative'
            conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id='question'",
                         (json.dumps(graph),))
            self.assertIsNone(expression_reason(conn,session,need,10))
            graph['units']['p3']['polarity'] = 'positive'
            conn.execute("UPDATE information_intake_v1 SET graph_json=? WHERE source_id='question'",
                         (json.dumps(graph),))
            conn.execute("""INSERT INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                VALUES ('said-again',?,4,'assistant','同一命题的第二次发言',7,?)""",
                (session,json.dumps(meta)))
            self.assertEqual(expression_reason(conn,session,need,10)[2]['status'],'ambiguous')
            different_roles = {**meta, 'head':'+' + ident(['world','event','event-ref',{'patient':'object-ref'}])}
            conn.execute("UPDATE messages SET metadata_json=? WHERE message_id='said-again'",
                         (json.dumps(different_roles),))
            self.assertEqual(expression_reason(conn,session,need,10)[1][0],'said')
            old = expression_reason(conn,session,dict(need,quote='为何说「旧判断」？',expected='旧判断'),10)
            self.assertEqual(old[2]['status'],'choice_unavailable')
            conn.execute("""UPDATE session_bindings SET created_at=5 WHERE internal_session_id=?""", (session,))
            self.assertEqual(expression_reason(conn,session,need,10)[2]['status'],'choice_unavailable')

    def test_private_thought_reason_is_anchored_to_decision_at_the_time(self):
        event={'text':'试着换一种取法。','kind':'solve_game',
               'motivation_basis':{'reason':'curiosity_outweighed_competing_attention','exploration':{'eligible':True}}}
        with self.f.orch.db._get_connection() as c:
            c.execute("INSERT INTO kernel_transitions VALUES(?,?,?,?,?)",
                ('selected-game',self.f.session,'private_study_advanced',json.dumps(event),1.))
        text,why=self.ask('thought','你刚才为什么那样想？','thought_reason')
        self.assertIn('换一种取法',text)
        self.assertIn('当时我更倾向',text)
        self.assertIn('selected-game',why['evidence_refs'])

    def test_old_review_names_the_original_trials_and_preserves_the_written_receipt(self):
        from psyche.experienced_reasons import thought_reason
        event = dict(kind='private_why_revision', motivation_basis={'reason':'new_independent_observation'},
                     operation_trace={'result':{'recall_assessment':{
                         'compared_receipts':['short-trial', 'long-trial'],
                         'reason':'different_prompt_accessibility'}}})
        text, refs, decision = thought_reason(event)
        self.assertIn('原来的两次自测', text)
        self.assertEqual(decision['trigger'], 'reexamined_original_comparison')
        self.assertEqual(event['motivation_basis']['reason'], 'new_independent_observation')
        self.assertTrue({'short-trial', 'long-trial'}.issubset(refs))

    def test_revisions_share_original_input_and_scope(self):
        from psyche.experienced_reasons import expression_reason
        with self.f.kernel.db._get_connection() as conn:
            for seq, (source,session,at) in enumerate([('q','s',1.),('q','s',2.),('another','s',3.),
                                                       ('q','elsewhere',4.),('q','s',8.)],1):
                meta=dict(source_id=source,expression_origin='kernel_native_dialogue',
                          autonomous_revision=True,evidence_refs=['one'])
                conn.execute("""INSERT INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                    VALUES(?,?,?,'assistant','同一句',?,?)""",(str(seq),session,seq,at,json.dumps(meta)))
            need=dict(predicate='repeated_expression_reason',quote='为什么反复说「同一句」？',expected='同一句')
            text,refs,basis=expression_reason(conn,'s',need,5.)
            self.assertEqual(basis,{'count':2,'same_sources':True})
            self.assertEqual(refs,['q','1','2'])
            self.assertNotIn('想说两次',text)

    def test_reconsidered_and_changed_filter_real_prior_statuses_by_session_and_time(self):
        from psyche.conversation_recollection import internal_episodes
        session = self.f.session
        with self.f.kernel.db._get_connection() as conn:
            for receipt, owner, at, before, after in [
                    ('other', 'elsewhere', 1, None, 'tentative'),
                    ('initial', session, 2, None, 'tentative'),
                    ('same', session, 3, 'tentative', 'tentative'),
                    ('changed', session, 4, 'tentative', 'weakened'),
                    ('future', session, 6, 'weakened', 'withdrawn')]:
                result = dict(previous_status=before, status=after, hypothesis_id='one',
                              epistemic_status='private_conjecture', hypothesis='最初的猜想')
                event = dict(kind='private_why_revision' if before else 'private_why_hypothesis',
                             text=receipt, operation_trace=dict(result=result))
                conn.execute('INSERT INTO kernel_transitions VALUES(?,?,?,?,?)',
                             (receipt, owner, 'private_study_advanced', json.dumps(event), at))
        def recollect(facet):
            return list(internal_episodes(self.f.kernel, session, 5, review_activity=facet))
        self.assertEqual([item['source_id'] for item in recollect('review')], ['changed','same'])
        changed, = recollect('revision')
        self.assertEqual(changed['evidence_refs'], ['changed','same'])
        self.assertEqual(recollect('review')[1]['evidence_refs'], ['same','initial'])
        from psyche.conversation_recollection import own_memory_reminders
        quote = '你重新考虑过的想法，能举一个吗？'
        self.assertTrue(self.f.admit('one-review', quote, 'memory'))
        request = dict(source_id='one-review', quote=quote,
                       recall=dict(terms=[], view='internal_history', activity='review', limit=1))
        item, = own_memory_reminders(self.f.kernel, request)
        self.assertEqual(item['source_id'], 'future')


class ClosenessQuestions(unittest.TestCase):
    def test_relationship_answer_names_its_encounter_source(self):
        fixture=affect_helpers.ExperiencedCommunicationTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.express('first-response')
        fixture.report('appreciation','谢谢你刚才的回应。','appreciation')
        quote='相处下来，你更愿意亲近我了吗？'
        fixture.submit('closeness-question',quote,
            entities=[{'id':'self','kind':'person','name':'接收者','role':'self'}],
            needs=[{'subject':'self','predicate':'felt_closeness','mode':'answer','quote':quote,'unit':0}],
            coverage=[{'kind':'question','unit':0}])
        result=fixture.kernel.native_dialogue.step(fixture.session)
        self.assertEqual(result['action'],'store_native_expression')
        with fixture.kernel.db._get_connection() as c:
            row=c.execute("SELECT content,metadata_json FROM messages WHERE message_id=?",(result['message_id'],)).fetchone()
        self.assertIn('更愿意接近',row[0])
        self.assertIn('appreciation',json.loads(row[1])['evidence_refs'])
