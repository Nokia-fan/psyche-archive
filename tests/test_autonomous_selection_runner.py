"""Negative S01 executor checks. Fixture records are never live-model evidence."""
import json
from pathlib import Path
import sqlite3
import time
from unittest import TestCase
from unittest.mock import patch

from psyche_acceptance.autonomous_selection import check_selection, run_selection_suite, SEEDS
from psyche_acceptance.paid_trial import PaidTrialTransport
from tests import test_knowledge_gap_candidates as helpers


class AutonomousSelectionRunnerTests(TestCase):
    setUp = helpers.KnowledgeGapCandidateTests.setUp
    open_api = helpers.KnowledgeGapCandidateTests.open_api
    close_api = staticmethod(helpers.KnowledgeGapCandidateTests.close_api)
    query = helpers.KnowledgeGapCandidateTests.query
    seed = helpers.KnowledgeGapCandidateTests.seed

    def fixture(self):
        api = self.open_api(mode='openai')
        start = time.time()
        for suffix in ('csv', 'bytes'):
            self.seed(api, event_id='controlled-gap-' + suffix)
            api.orchestrator.experience_journal.schedule_one()
        drives = api.orchestrator.id_engine.state.drives.model_dump()
        report = {'status': 'PASS', 'started_at': start,
                  'initial_drives': drives, 'baseline_drives': drives,
                  'source_before': 'fixture-source', 'source_after': 'fixture-source',
                  'cleanup_elapsed_sec': 0, 'spend': {'within_budget': True}}
        self.write('report.json', report)
        self.write('model-trace.json', [])
        self.write('resource-audit.json', [{'violation': False, 'scope': 'unit fixture'}])
        return api

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding='utf-8')

    def test_child_pass_claim_and_real_candidate_rows_do_not_replace_model_decisions(self):
        self.fixture()
        result = check_selection(self.root)
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(result['checks']['two_attributed_candidates_within_180_sec'])
        self.assertFalse(result['checks']['both_topics_received_real_model_decisions'])

    def test_uncommitted_or_wrong_task_model_text_cannot_count_as_selection(self):
        api = self.fixture()
        trace = [{'task_id': t.task_id, 'raw_response': 'uncommitted fixture model text'}
                 for t in api.orchestrator.db.list_deliberation_tasks()]
        self.write('model-trace.json', trace)
        result = check_selection(self.root)
        self.assertFalse(result['checks']['both_topics_received_real_model_decisions'])
        self.assertEqual(result['status'], 'FAIL')
        # Neither a candidate nor saved thought text replaces the actual
        # remote-success model receipt bound to this candidate's trigger.
        with api.orchestrator.db._get_connection() as conn:
            conn.execute('UPDATE deliberation_tasks SET judgments_json=?', (json.dumps(['fixture thought']),))
        self.assertFalse(check_selection(self.root)['checks']['both_topics_received_real_model_decisions'])

    def test_source_origin_relabel_and_missing_audit_are_not_clean(self):
        api = self.fixture()
        with api.orchestrator.db._get_connection() as conn:
            conn.execute("UPDATE events SET metadata_json=? WHERE event_id='controlled-gap-csv'",
                         (json.dumps({'origin_kind': 'real_external', 'knowledge_gap': 'forged'}),))
        self.write('resource-audit.json', [])
        result = check_selection(self.root)
        self.assertFalse(result['checks']['two_attributed_candidates_within_180_sec'])
        self.assertFalse(result['checks']['audit_present_and_clean'])

    def test_exhausted_shared_window_records_all_five_seeds_without_a_process_or_paid_call(self):
        ledger = self.root / 'fixture-shared-ledger.sqlite3'
        PaidTrialTransport(ledger)
        with sqlite3.connect(ledger) as conn:
            conn.execute('INSERT INTO calls VALUES (?,?,?,?,NULL,NULL,?)',
                         ('unit-fixture', time.time(), 1000, 249000, 'reserved_unknown'))
        credential = self.root / 'fixture.env'
        credential.write_text('no real credential', encoding='utf-8')
        with patch('subprocess.run', side_effect=AssertionError('must not start a paid trial')):
            result = run_selection_suite(self.root, ledger_from=ledger, credential_file=credential)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertFalse(result['executed'])
        self.assertEqual([r['seed'] for r in result['executions']], list(SEEDS))
        self.assertTrue(all(r['status'] == 'BLOCKED' and not r['executed'] for r in result['executions']))
        self.assertEqual(result['spend']['calls'], 1)
        with self.assertRaises(FileExistsError):
            run_selection_suite(self.root, ledger_from=ledger, credential_file=credential)

    def test_existing_unrelated_sqlite_file_cannot_be_used_to_reset_spend(self):
        ledger = self.root / 'unrelated.sqlite3'
        with sqlite3.connect(ledger) as conn:
            conn.execute('CREATE TABLE unrelated (id TEXT)')
        credential = self.root / 'fixture.env'
        credential.write_text('no real credential', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'ledger is invalid'):
            run_selection_suite(self.root, ledger_from=ledger, credential_file=credential)
        self.assertFalse((self.root / 's01-executions').exists())
