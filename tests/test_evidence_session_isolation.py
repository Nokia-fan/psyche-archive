"""Private evidence ownership is checked against persisted session identity."""
import json
from pathlib import Path
import tempfile
import unittest

from api import PsycheAgentAPI
from models.schemas import InboundEventRecord


class EvidenceSessionIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='evidence-scope-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / 'config' / 'psyche_config.json'
        config.parent.mkdir()
        config.write_text(json.dumps({'llm': {'run_mode': 'disabled'},
            'dynamics': {'enable_deliberation_worker': False}}), encoding='utf-8')
        self.api = PsycheAgentAPI(run_root=str(self.root), instance_id='scope', auto_load=False)
        self.addCleanup(self.api.close)
        self.orch = self.api.orchestrator
        self.db = self.orch.db
        self.engine = self.orch.deliberation_engine
        self.a = self.db.get_or_create_session_binding('qq', 'bot', 'alice').internal_session_id
        self.b = self.db.get_or_create_session_binding('qq', 'bot', 'bob').internal_session_id

    def test_private_evidence_survives_cache_clear_but_never_crosses_audience(self):
        self.orch.session_id = self.a
        item = self.orch.register_evidence('ALICE-PRIVATE-CANARY', metadata={'session_id': self.b})
        self.assertEqual(item.metadata['session_id'], self.a)
        self.assertFalse(self.engine._verify_evidence_scope(item.evidence_id, self.b))
        self.assertFalse(self.engine._perform_inspection(item.evidence_id, self.b)['found'])
        self.orch.session_evidences.clear()
        self.assertTrue(self.engine._verify_evidence_scope(item.evidence_id, self.a))
        self.assertEqual(self.engine._perform_inspection(item.evidence_id, self.a)['content'], 'ALICE-PRIVATE-CANARY')
        self.assertFalse(self.engine._perform_inspection(item.evidence_id, None)['found'])

    def test_inbound_reference_requires_existing_enabled_private_binding(self):
        item = InboundEventRecord(event_id='alice-inbound', channel='qq', bot_account='bot',
            sender_id='alice', platform_message_id='fixture-id', content='ALICE-INBOUND-CANARY')
        self.db.save_inbound_event(item)
        self.assertTrue(self.engine._verify_evidence_scope(item.event_id, self.a))
        self.assertFalse(self.engine._verify_evidence_scope(item.event_id, self.b))
        self.assertFalse(self.engine._verify_evidence_scope(item.event_id, None))
        with self.db._get_connection() as conn:
            conn.execute('UPDATE session_bindings SET enabled=0 WHERE internal_session_id=?', (self.a,))
        self.assertFalse(self.engine._verify_evidence_scope(item.event_id, self.a))

    def test_next_turn_reloads_only_current_session_evidence_and_question(self):
        self.orch.session_id = self.a
        self.orch.register_evidence('ALICE-PRIVATE-CANARY')
        self.orch.set_pending_verification('ALICE-PENDING-CANARY')
        self.orch.session_id = self.b
        self.orch.step('普通独立会话')
        self.assertFalse(any('ALICE' in e.content for e in self.orch.session_evidences))
        self.assertNotEqual(self.orch.pending_verification, 'ALICE-PENDING-CANARY')
        self.assertEqual(self.db.get_pending_verification(self.a), 'ALICE-PENDING-CANARY')

    def test_latest_limit_is_stable_and_ids_do_not_collide_on_session_switch(self):
        self.orch.session_id = self.a
        items = [self.orch.register_evidence(str(n)) for n in range(4)]
        self.assertEqual([e.content for e in self.db.list_evidences(self.a, limit=2)], ['2', '3'])
        self.orch.session_evidences.clear()
        other = self.orch.register_evidence('new')
        self.assertNotIn(other.evidence_id, [e.evidence_id for e in items])


if __name__ == '__main__':
    unittest.main()
