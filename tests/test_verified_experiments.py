"""Actual sandbox processes and independent predicates; no external model."""
import json
import os
from pathlib import Path
import unittest
import uuid
from unittest.mock import patch

from config import RunMode
from models.schemas import EventRecord
from models.experience_schemas import MotivationEpisode
from psyche.experience_service import ExperienceService
from tests import test_windows_python_sandbox as sandbox_tests


@unittest.skipUnless(os.name == 'nt', 'Windows AppContainer integration')
class VerifiedExperimentTests(unittest.TestCase):
    setUpClass = classmethod(sandbox_tests.WindowsPythonSandboxTests.setUpClass.__func__)
    tearDownClass = classmethod(sandbox_tests.WindowsPythonSandboxTests.tearDownClass.__func__)
    configure = staticmethod(sandbox_tests.WindowsPythonSandboxTests.configure)
    script = sandbox_tests.WindowsPythonSandboxTests.script

    def prepare(self, script_code=None, linked=False):
        token = uuid.uuid4().hex
        workspace = self.root / 'workspace'
        source = workspace / (token + '.csv')
        source.write_text('\ufeffid,name,amount\n1,"中文,字段",-1.20\n2,"带""引号""",3.40\n3,"两行\n文本",0\n', encoding='utf-8')
        output = workspace / (token + '-out.csv')
        script = self.script(token + '.py', script_code or '''import csv,sys
with open(sys.argv[1],encoding='utf-8-sig',newline='') as source:
    rows=list(csv.reader(source))
with open(sys.argv[2],'w',encoding='utf-8',newline='') as target:
    csv.writer(target).writerows(rows)
''')
        context = {'session_id': 'experiment-session', 'task_id': token}
        if linked:
            orch = self.api.orchestrator
            event_id = 'gap-' + token
            orch.db.save_event(EventRecord(event_id=event_id, session_id=context['session_id'],
                raw_content='尚未核对字段往返。', metadata={'origin_kind': 'controlled_seed', 'knowledge_gap': 'CSV 字段是否无损？'}))
            old_mode = orch.llm_config.run_mode
            orch.llm_config.run_mode = RunMode.OPENAI
            try:
                # This class shares one native sandbox across independent
                # component cases; their fixtures are not one production day.
                with patch.object(orch.dyn_params, 'autonomous_candidate_daily_limit', 100), \
                     patch.object(orch.dyn_params, 'autonomous_candidate_max_active', 100):
                    result = orch.experience_journal.schedule_one()
            finally:
                orch.llm_config.run_mode = old_mode
            with orch.db._get_connection() as conn:
                task = conn.execute('SELECT deliberation_id FROM runtime_experience_candidates WHERE candidate_id=?', (result['candidate_id'],)).fetchone()[0]
            context['task_id'] = task
        service = self.api.orchestrator.experiments
        proposal = service.propose({'predicate': 'csv_roundtrip', 'input_path': str(source),
            'output_path': str(output), 'script_path': str(script)}, context)
        return service, proposal, context, source, output, script

    def run_script(self, context, source, output, script):
        receipt = self.api.orchestrator.tools.execute('python.run', {'path': str(script),
            'arguments': [str(source), str(output)]}, action_id='experiment-run-' + uuid.uuid4().hex,
            execution_context=context)
        self.assertTrue(receipt['success'], receipt)
        return receipt

    def test_actual_csv_roundtrip_independently_verifies_and_satisfies_linked_goal(self):
        service, proposal, context, source, output, script = self.prepare(linked=True)
        learner = self.api.orchestrator.autonomous_learner
        recipe = dict(skill_id='pinned_csv_roundtrip',
            prerequisites=[f"input_path:{source.resolve()}", f"source_sha256:{proposal['source_sha256']}",
                           f"output_path:{output.resolve()}"],
            steps=[f'python.run:{script.resolve()}'], acceptance='csv_roundtrip', recovery='stop for inspection',
            support_evidence_ids=[proposal['experiment_id']], session_id=context['session_id'])
        self.assertEqual(learner.register_declarative_skill(**recipe)['status'], 'unverified')
        self.assertFalse(service.verify(proposal, context)['verified'])
        self.run_script(context, source, output, script)
        verdict = service.verify(proposal, context)
        self.assertTrue(verdict['verified'], verdict)
        self.assertEqual(verdict['motivation_outcome']['outcome_status'], 'satisfied')
        with service.db._get_connection() as conn:
            proof = conn.execute('SELECT motivation_id, source_event_id FROM runtime_experiments WHERE experiment_id=?',
                                 (proposal['experiment_id'],)).fetchone()
            self.assertEqual(service.db.get_motivation_episode(proof['motivation_id']).state, 'satisfied')
        from psyche.runtime_evidence import business_snapshot
        self.assertGreaterEqual(business_snapshot(self.api.orchestrator)['verified_goal_chains'].get('csv_roundtrip', 0), 1)
        evidence = self.api.orchestrator.deliberation_engine._perform_inspection(proposal['experiment_id'], context['session_id'])
        self.assertTrue(evidence['found'])
        self.assertIn('not a universal rule', evidence['content'])
        self.assertFalse(self.api.orchestrator.deliberation_engine._perform_inspection(proposal['experiment_id'], 'another-session')['found'])
        skill = learner.get_declarative_skill(recipe['skill_id'], session_id=context['session_id'])
        self.assertEqual(skill['status'], 'active')
        self.assertTrue(skill['is_verified'])
        self.assertEqual(skill['verification_scope']['execution_id'], verdict['execution_id'])
        self.assertEqual(skill['verification_scope']['scope'], 'pinned_input_and_recorded_execution')
        other_claims = ({'acceptance': 'byte_copy'}, {'steps': [*recipe['steps'], 'send output']},
                        {'prerequisites': []}, {'session_id': 'another-session'},
                        {'support_evidence_ids': [proof['source_event_id']]})
        for case, change in enumerate(other_claims):
            with self.subTest(change=change):
                unrelated = learner.register_declarative_skill(**{**recipe, **change, 'skill_id': f'other-{case}'})
                self.assertEqual(unrelated['status'], 'unverified')
        self.assertIsNone(learner.get_declarative_skill(recipe['skill_id'], session_id='another-session'))
        service.db.delete_event_and_invalidate_derivatives(proof['source_event_id'], {'session_id': context['session_id']})
        skill = learner.get_declarative_skill(recipe['skill_id'], session_id=context['session_id'])
        self.assertFalse(skill['is_verified'])
        self.assertEqual(skill['status'], 'unverified')

    def test_exit_zero_with_wrong_output_is_refuted(self):
        service, proposal, context, source, output, script = self.prepare(
            "import sys\nfrom pathlib import Path\nPath(sys.argv[2]).write_text('wrong,data',encoding='utf8')")
        self.run_script(context, source, output, script)
        verdict = service.verify(proposal, context)
        self.assertFalse(verdict['verified'])
        self.assertEqual(verdict['state'], 'refuted')

    def test_post_execution_overwrite_cannot_replace_captured_output(self):
        service, proposal, context, source, output, script = self.prepare()
        self.run_script(context, source, output, script)
        output.write_text(source.read_text(encoding='utf-8') + '\n', encoding='utf-8')
        self.assertEqual(service.verify(proposal, context)['reason'], 'source_or_output_changed_after_execution')

    def test_fake_output_without_actual_execution_and_cross_task_proof_are_rejected(self):
        service, proposal, context, source, output, script = self.prepare()
        output.write_bytes(source.read_bytes())
        self.assertFalse(service.verify(proposal, context)['verified'])
        with self.assertRaises(PermissionError):
            service.verify(proposal, {**context, 'session_id': 'another-audience'})
        with self.assertRaises(PermissionError):
            service.propose({'predicate': 'byte_copy', 'input_path': str(source),
                'output_path': str(output), 'script_path': str(script)}, {})

    def test_precreated_correct_output_plus_noop_script_cannot_pass(self):
        service, proposal, context, source, output, script = self.prepare('pass')
        output.write_bytes(source.read_bytes())
        self.run_script(context, source, output, script)
        verdict = service.verify(proposal, context)
        self.assertFalse(verdict['verified'])
        self.assertEqual(verdict['state'], 'unknown')

    def test_changed_source_does_not_become_new_expected_result(self):
        service, proposal, context, source, output, script = self.prepare()
        source.write_text('changed', encoding='utf8')
        self.run_script(context, source, output, script)
        self.assertFalse(service.verify(proposal, context)['verified'])

    def test_unchecked_evidence_ids_never_satisfy_a_goal(self):
        mot = MotivationEpisode(scope={'session_id': 'experiment-session'}, object_ref='unverified-object')
        self.api.orchestrator.db.save_motivation_episode(mot)
        result = ExperienceService(self.api.orchestrator.db).attach_outcome(mot.motivation_id, ['made-up-proof'], mot.version)
        self.assertEqual(result['outcome_status'], 'waiting_verification')
        self.assertEqual(self.api.orchestrator.db.get_motivation_episode(mot.motivation_id).state, 'active')

    def test_model_proposal_can_save_its_own_script_without_an_extra_action(self):
        token = uuid.uuid4().hex
        workspace = self.root / 'workspace'
        source = workspace / (token + '.bin')
        source.write_bytes(b'\x00\xffindependent-bytes')
        script, output = workspace / (token + '.py'), workspace / (token + '-copy.bin')
        context = {'session_id': 'experiment-session', 'task_id': token}
        receipt = self.api.orchestrator.tools.execute('experiment.propose', {
            'input_path': str(source), 'output_path': str(output), 'script_path': str(script),
            'predicate': 'byte_copy', 'script_content': 'from pathlib import Path\nimport sys\nPath(sys.argv[2]).write_bytes(Path(sys.argv[1]).read_bytes())'},
            action_id='propose-' + token, execution_context=context)
        self.assertTrue(receipt['success'], receipt)
        self.run_script(context, source, output, script)
        result = self.api.orchestrator.tools.execute('experiment.verify', receipt['result'],
            action_id='verify-' + token, execution_context=context)
        self.assertTrue(result['result']['verified'], result)

    def test_deleting_source_erases_pinned_bytes_and_invalidates_proof(self):
        service, proposal, context, source, output, script = self.prepare(linked=True)
        self.run_script(context, source, output, script)
        with service.db._get_connection() as conn:
            event = conn.execute('SELECT source_event_id FROM runtime_experiments WHERE experiment_id=?', (proposal['experiment_id'],)).fetchone()[0]
        service.db.delete_event_and_invalidate_derivatives(event, {'session_id': context['session_id']})
        self.assertFalse(service.verify(proposal, context)['verified'])
        with service.db._get_connection() as conn:
            pinned = conn.execute('SELECT source_bytes FROM runtime_experiments WHERE experiment_id=?', (proposal['experiment_id'],)).fetchone()[0]
        self.assertEqual(pinned, b'')

    def interrupt_outcome(self):
        service, proposal, context, source, output, script = self.prepare(linked=True)
        self.run_script(context, source, output, script)
        with patch.object(ExperienceService, 'attach_outcome', side_effect=RuntimeError('crash after proof commit')):
            with self.assertRaisesRegex(RuntimeError, 'crash after proof commit'):
                service.verify(proposal, context)
        with service.db._get_connection() as conn:
            row = conn.execute('SELECT * FROM runtime_experiments WHERE experiment_id=?',
                               (proposal['experiment_id'],)).fetchone()
        self.assertEqual(row['state'], 'verified')
        self.assertNotEqual(service.db.get_motivation_episode(row['motivation_id']).state, 'satisfied')
        return service, proposal, context, row

    def test_reusing_committed_proof_repairs_interrupted_outcome_once_without_tool_replay(self):
        from psyche.experiments import ExperimentService
        service, proposal, context, row = self.interrupt_outcome()
        restarted = ExperimentService(self.api.orchestrator)
        with patch.object(self.api.orchestrator.tools, 'execute', side_effect=AssertionError('must not replay')):
            result = restarted.verify(proposal, context)
            self.assertEqual(result['motivation_outcome']['outcome_status'], 'satisfied')
            version = service.db.get_motivation_episode(row['motivation_id']).version
            repeated = restarted.verify(proposal, context)
        self.assertTrue(repeated['motivation_outcome']['reused'])
        self.assertEqual(service.db.get_motivation_episode(row['motivation_id']).version, version)

    def test_normal_reconciliation_repairs_crash_and_keeps_candidate_verified_after_review_ends(self):
        service, proposal, context, row = self.interrupt_outcome()
        task = service.db.get_deliberation_task(context['task_id'])
        task.status = 'completed'
        service.db.save_deliberation_task(task)
        with patch.object(self.api.orchestrator.tools, 'execute', side_effect=AssertionError('must not replay')):
            self.api.orchestrator.experience_journal.reconcile_reviews()
        with service.db._get_connection() as conn:
            candidate = conn.execute('SELECT state,reason FROM runtime_experience_candidates WHERE deliberation_id=?',
                                     (context['task_id'],)).fetchone()
        self.assertEqual(tuple(candidate), ('verified', 'independent_experiment_verified'))
        self.assertEqual(service.db.get_motivation_episode(row['motivation_id']).state, 'satisfied')

    def test_deleted_source_prevents_repair_from_resurrecting_previously_committed_proof(self):
        service, proposal, context, row = self.interrupt_outcome()
        service.db.delete_event_and_invalidate_derivatives(row['source_event_id'], {'session_id': context['session_id']})
        self.assertEqual(service.reconcile_outcomes(), [])
        self.assertFalse(service.verify(proposal, context)['verified'])
        self.assertEqual(service.db.get_motivation_episode(row['motivation_id']).state, 'abandoned')
        from psyche.runtime_evidence import business_snapshot
        snapshot = business_snapshot(self.api.orchestrator)
        self.assertEqual(snapshot['errors'], [])
        self.assertNotIn('byte_copy', snapshot['verified_goal_chains'])


if __name__ == '__main__':
    unittest.main()
