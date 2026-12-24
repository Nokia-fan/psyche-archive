"""Legacy evidence becomes runnable perception; migration never claims success."""
import json
import unittest
from unittest.mock import patch
from tests import test_local_cognitive_kernel as fixtures
from psyche.local_cognitive_kernel import LocalCognitiveKernel


class KernelMigrationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LocalKernelTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.kernel;self.orch=self.f.orch;self.session=self.f.session
        self.orch.ego.config.remote_calls_enabled=False

    def legacy_search(self):
        task=self.orch.deliberation_engine.start_deliberation(question='核实源文件内容',session_id=self.session,stable_id='legacy-search')
        steps=[{'result':{'action_id':'old-search-receipt','tool':'file.search','success':True,
            'result':{'matches':[{'path':str(self.f.source),'line':1}]}}}]
        with self.orch.db._get_connection() as conn:
            conn.execute('INSERT OR IGNORE INTO cognitive_sessions(session_id,updated_at) VALUES (?,0)',(self.session,))
            conn.execute('UPDATE cognitive_sessions SET active_task_id=?,last_steps_json=? WHERE session_id=?',
                (task.task_id,json.dumps(steps),self.session))
        return task

    def restart(self):
        self.k=self.orch.local_kernel=LocalCognitiveKernel(self.orch)

    def test_real_read_after_restart_without_model_or_replaying_search(self):
        task=self.legacy_search();self.restart()
        with patch.object(self.k.symbolizer,'interpret',side_effect=AssertionError('No model')):
            first=self.k.tick()
            self.assertEqual(first['action'],'review_legacy_work')
            self.restart()
            self.assertEqual(self.k.tick()['action'],'file.read_range')
            self.assertEqual(self.k.tick()['action'],'judge_satisfied')
            self.assertFalse(self.k.tick()['handled'])
        state=self.k.state(self.session)
        self.assertEqual(len(state['needs']),3)
        meaning=next(n for n in state['needs'] if n.get('internal'))
        self.assertEqual(meaning['status'],'open')
        read=next(n for n in state['needs'] if n['mode']=='observe')
        self.assertEqual(state['observations'][self.k.slot(read['subject'],'content')]['value'],'新证据 A')
        self.assertEqual(read['source_id'],'old-search-receipt')
        self.assertEqual(self.orch.db.get_deliberation_task(task.task_id).status,task.status)

    def test_observed_legacy_question_forms_internal_understanding_without_sending(self):
        self.legacy_search();self.restart()
        for _ in range(6):self.k.tick()
        self.orch.ego.config.remote_calls_enabled=True
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.k.symbolizer,'realize') as language:
            def local(session,source,frame,**kwargs):
                self.assertEqual(frame['intent'],'record_understanding')
                self.assertEqual(kwargs['source_kind'],'background')
                self.assertEqual(frame['evidence'][0]['text'],'新证据 A')
                wording = frame['speech_meanings'][0]['authorized_wording'][0]
                self.assertIn('新证据 A', wording)
                self.assertIn('尚未独立核实', wording)
                return {'status':'interpreted','call_id':'fixture','proposal':{'text':wording,
                    'evidence_ids':[frame['evidence'][0]['source_id']]}}
            language.side_effect=local
            # The global scheduler can interleave symbolization of the read
            # material. Exercise this selected question's continuation here.
            self.assertEqual(self.k.advance(self.session)['action'],'realize_meaning')
            self.assertEqual(self.k.advance(self.session)['action'],'interpret_selected_expression')
            self.assertEqual(self.k.advance(self.session)['action'],'form_understanding')
            self.orch.ego.config.remote_calls_enabled=False
            self.k.tick()
        state=self.k.state(self.session)
        self.assertEqual(next(n for n in state['needs'] if n['mode']=='legacy_review')['status'],'satisfied')
        before=state['version']
        for _ in range(5):self.assertFalse(self.k.tick()['handled'])
        self.assertEqual(self.k.state(self.session)['version'],before)
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE role='assistant'").fetchone()[0],0)

    def test_unsourced_question_is_retained_without_fabricated_operation(self):
        self.orch.deliberation_engine.start_deliberation(question='也许已经送达',session_id=self.session,stable_id='unknown')
        self.restart()
        with patch.object(self.orch.tools,'execute') as tool:
            step=self.k.tick();self.assertEqual(step['formed_needs'],[])
            self.assertFalse(self.k.tick()['handled']);tool.assert_not_called()
        need=self.k.state(self.session)['needs'][0]
        self.assertEqual(need['wait_reason'],'new_source_or_receipt')
        self.assertNotEqual(need['status'],'satisfied')

    def test_completed_tasks_are_not_resurrected(self):
        task=self.legacy_search();task.status='completed';self.orch.db.save_deliberation_task(task)
        self.restart();self.assertEqual(self.k.state(self.session)['needs'],[])

    def test_failed_historical_read_feedback_remains_internal_through_restart(self):
        self.legacy_search();self.restart();self.k.tick()
        with patch.object(self.orch.tools,'execute',return_value={'success':False,'result':{'error':'source moved'}}):
            self.assertFalse(self.k.tick()['success'])
        self.orch.ego.config.remote_calls_enabled=True
        proposal={'entities':[{'id':'c','kind':'concept','name':'源文件'}],
            'needs':[{'subject':'c','predicate':'finding','mode':'answer','quote':'核实源文件内容'}]}
        with (patch.object(self.k.social,'local_persona',return_value=None),
              patch.object(self.k.symbolizer,'realize',return_value={'status':'interpreted','call_id':'wording-test',
                  'proposal':{'text':'目前没有可确认的直接依据。','evidence_ids':[]}}),
              patch.object(self.k.symbolizer,'interpret',return_value={
                'status':'interpreted','proposal':proposal,'call_id':'feedback-test'}) as interpreter):
            for _ in range(6):
                step=self.k.tick()
                if step.get('action')=='interpret_local_feedback':break
        self.assertEqual(step['action'],'interpret_local_feedback')
        self.assertEqual(interpreter.call_args.kwargs['source_kind'],'internal_feedback')
        self.assertTrue(interpreter.call_args.kwargs['feedback']['context']['internal'])
        need=next(n for n in self.k.state(self.session)['needs'] if n.get('call_id')=='feedback-test')
        self.assertTrue(need['internal']);self.assertEqual(need['response_kind'],'record_understanding')
        self.restart()
        with patch.object(self.k.social,'local_persona',return_value=None),patch.object(self.k.symbolizer,'realize',return_value={
                'status':'interpreted','call_id':'wording-test','proposal':{'text':'目前没有可确认的直接依据。','evidence_ids':[]}}):
            for _ in range(8):self.k.tick()
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE role='assistant'").fetchone()[0],0)

    def test_internal_identity_understanding_does_not_use_the_public_answer_shortcut(self):
        self.k.bind_interlocutor(self.session,'Lu','fixture')
        self.k.adopt(self.session,'internal','你叫什么名字？',{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'name','mode':'answer','quote':'你叫什么名字？'}]},'fixture',source_kind='internal_feedback')
        self.assertEqual(self.k.tick()['action'],'form_understanding')
        with self.orch.db._get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM expression_intents').fetchone()[0],0)

    def test_unadopted_external_request_is_requeued_once_with_original_source(self):
        text='我们聊聊天';source='lost-request'
        self.k.ingest(self.session,source,text)
        self.k.adopt(self.session,source,text,{'entities':[{'id':'p','kind':'person','role':'interlocutor','name':'Lu'}],
            'needs':[{'subject':'p','predicate':'chat','mode':'achieve','quote':text}]},'old-invalid-interpretation')
        with self.orch.db._get_connection() as conn:
            conn.execute("UPDATE kernel_inputs SET status='integrated',offset=? WHERE source_id=?",(len(text),source))
        self.restart()
        with self.orch.db._get_connection() as conn:row=conn.execute('SELECT * FROM kernel_inputs WHERE source_id=?',(source,)).fetchone()
        self.assertEqual(row['text'],text);self.assertEqual(row['status'],'pending');self.assertEqual(row['offset'],0)
        self.assertEqual(row['error'],'unsupported_person_request_type')
        version=self.k.state(self.session)['version'];self.restart()
        self.assertEqual(self.k.state(self.session)['version'],version)


if __name__=='__main__':unittest.main()
