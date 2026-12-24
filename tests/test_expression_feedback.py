import time
import unittest
from unittest.mock import patch
from tests import test_kernel_requests as fixture
from psyche.kernel_expression import KernelExpression


class ExpressionFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.KernelRequestTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.session
        self.at=time.time()

    def sent(self,status='accepted',session=None):
        with self.k.db._get_connection() as c:
            c.execute('''INSERT INTO outbound_messages(outbound_id,session_id,contact_id,channel,
                source_event_id,content,status,platform_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                ('sent-one',session or self.s,'Lu','qq','earlier','之前实际发出的话',status,'platform-one',self.at-10,self.at-10))

    def feedback(self,source='feedback',value='太严肃',text='你刚才说得太严肃了。',predicate='expression_style',
                 *, question='你愿意调一下吗？'):
        material = text + (question or '')
        coverage = [{'unit':0,'kind':'question' if text.endswith('？') else 'statement'}]
        if question:
            coverage.append({'unit':1,'kind':'question'})
        with self.k.db._get_connection() as c:
            c.execute('''INSERT INTO inbound_events(event_id,channel,bot_account,session_type,sender_id,
                platform_message_id,content,timestamp,status) VALUES(?,?,?,?,?,?,?,?,?)''',
                (source,'web','local_bot','private','local_user',source,material,self.at,'received'))
        p={'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},
                       {'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
           'assertions':[{'subject':'s','predicate':predicate,'value':value,'mode':'reported','quote':text,'unit':0}],
           'needs':[{'subject':'s','predicate':predicate,'mode':'answer','quote':question or text,'unit':int(bool(question))}],
           'coverage':coverage}
        self.assertTrue(self.k.native_dialogue.admit(self.s,source,material,proposal=p))
        self.assertEqual(self.k.native_dialogue.step(self.s)['action'], 'adopt_native_dialogue')
        state=self.k.state(self.s)
        return state,next(n for n in state['needs'] if n['source_id']==source)

    def test_received_feedback_changes_selected_meaning_without_a_model(self):
        self.sent();state,need=self.feedback()
        need.update(draft='旧的无关草稿',phase='interpret_expression')
        with patch.object(self.k.symbolizer,'realize',side_effect=AssertionError('kernel appraisal needs no model')):
            self.assertTrue(self.k.meaning.expression_feedback.reconcile(self.s,state,need))
        self.assertNotIn('draft',need)
        self.assertEqual(need['communication_adjustment']['feedback'][0]['expression']['id'],'sent-one')
        frame=self.k.meaning.frame(state,need)
        self.assertEqual(frame['intent'],'repair_conversation')
        self.assertEqual(frame['stance'],'supported')
        self.assertFalse(any(m['kind']=='self_appraisal' for m in frame['speech_meanings']))
        self.assertTrue(any(m.get('expression_receipt')=='sent-one' for m in frame['speech_meanings']))
        self.assertEqual(frame['context'],[])

    def test_a_draft_or_another_contacts_expression_cannot_ground_self_appraisal(self):
        self.sent(status='pending');state,need=self.feedback()
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))
        with self.k.db._get_connection() as c:
            c.execute("UPDATE outbound_messages SET status='accepted',session_id='someone-else'")
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))

    def test_feedback_about_feelings_does_not_become_expression_or_emotion(self):
        self.sent();state,need=self.feedback(predicate='feeling',value='非常悲伤',text='我觉得你当时非常悲伤。',
                                            question='你觉得悲伤吗？')
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))

    def test_quote_does_not_ground_an_unrelated_style_assertion(self):
        self.sent();state,need=self.feedback(value='你说得轻松又幽默')
        claim = next(c for c in state['assertions'] if c['source_id']=='feedback')
        self.assertEqual(claim['status'], 'hypothesis')
        self.assertEqual(claim['adoption_gap'], 'value_not_grounded_in_quote')
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))

    def test_question_alone_does_not_record_a_style_claim(self):
        self.sent();state,need=self.feedback(value='这么严肃',text='你刚才怎么说得这么严肃？',question=None)
        claim = next(c for c in state['assertions'] if c['source_id']==need['source_id'])
        self.assertEqual(claim['adoption_gap'], 'question_not_a_report')
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))

    def test_a_received_critique_does_not_authorize_invented_emotion_or_history(self):
        self.sent();state,need=self.feedback()
        self.k.meaning.expression_feedback.reconcile(self.s,state,need)
        catalog=self.k.meaning.frame(state,need)['speech_meanings']
        item=next(m for m in catalog if m.get('expression_receipt'))
        for kind,text in [('self_feeling','我很难过。'),('commitment','我会去学校找你。')]:
            self.assertTrue(KernelExpression.check(text,{'segments':[{'text':text,'act':'statement','claims':[
                {'kind':kind,'meaning_id':item['id'],'match':'entailed'}]}]},catalog))

    def test_restart_retains_assessment_and_does_not_manufacture_another_experience(self):
        self.sent();state,need=self.feedback()
        self.k.meaning.expression_feedback.reconcile(self.s,state,need);identity=need['communication_adjustment']['id']
        self.f.restart();self.k=self.f.k
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['source_id']=='feedback')
        self.assertEqual(need['communication_adjustment']['id'],identity)
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM kernel_transitions WHERE kind='expression_feedback_integrated'").fetchone()[0],1)

    def test_later_unrelated_memory_question_is_not_replaced_by_old_feedback(self):
        self.sent();state,need=self.feedback()
        self.k.ingest(self.s,'later','我们上次聊了什么？')
        later={'id':'later','source_id':'later','predicate':'interaction','quote':'我们上次聊了什么？','recall':{'participant':'interlocutor'}}
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,later))

    def test_feedback_does_not_bypass_the_kernels_orientation_or_permission(self):
        self.sent();state,need=self.feedback()
        state['relations']=[r for r in state['relations'] if r.get('predicate')!='values']
        self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n['source_id']=='feedback')
        with patch.object(self.k.social,'preference',return_value='silence'):
            self.assertFalse(self.k.meaning.expression_feedback.reconcile(self.s,state,need))

    def test_later_feedback_revises_the_appraisal_without_rewriting_the_sent_message(self):
        self.sent();state,need=self.feedback()
        self.k.meaning.expression_feedback.reconcile(self.s,state,need)
        old=need['communication_adjustment']['id'];self.at+=20
        state,new=self.feedback('later-feedback','表达自然了','你现在表达自然了。',question='你也感觉到说得自然了吗？')
        need=next(n for n in state['needs'] if n['source_id']=='feedback')
        self.assertTrue(self.k.meaning.expression_feedback.reconcile(self.s,state,need))
        self.assertEqual(need['communication_adjustment']['previous_assessment'],old)
        self.assertEqual(need['communication_adjustment']['feedback'][0]['assessment'],'表达自然了')
        self.assertEqual(new['phase'],'coalesced')
        with self.k.db._get_connection() as c:
            self.assertEqual(c.execute("SELECT content FROM outbound_messages WHERE outbound_id='sent-one'").fetchone()[0],'之前实际发出的话')


if __name__=='__main__':unittest.main()
