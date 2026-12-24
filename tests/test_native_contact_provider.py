import json
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from psyche.conversation_runtime import ConversationRuntime
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_kernel_native_dialogue as fixtures


class NativeContactProviderTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.NativeDialogueTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_preview_is_read_only_and_recovery_uses_actual_receipt(self):
        fixture = self.fixture
        source = fixture.bind_local_contact_persona()
        fixture.kernel.prepare_session(fixture.session)
        fixture.graph_turn('actual-contact', 'native-contact-test')
        native = fixture.kernel.native_dialogue
        now = time.time()
        self.assertEqual(native.prepare_initiative(fixture.session)['action'], 'select_native_interest_contact')
        with fixture.orch.db._get_connection() as conn:
            conn.execute('DELETE FROM affect_state_records WHERE id=1')
        self.assertEqual(native.preview_initiative(fixture.session, now), [])
        with fixture.orch.db._get_connection() as conn:
            self.assertIsNone(conn.execute('SELECT id FROM affect_state_records WHERE id=1').fetchone())
        self.assertIsNone(native.prepare_initiative(fixture.session))
        version = fixture.kernel.state(fixture.session)['version']
        offer, = native.preview_initiative(fixture.session, now)
        self.assertEqual(native.preview_initiative(fixture.session, now), [offer])
        self.assertEqual(fixture.kernel.state(fixture.session)['version'], version)
        self.assertEqual(fixture.outputs(), [])
        ticket = {**offer, 'action_id': 'unified-ticket-contact'}

        fixture.peer_preference('please-wait', 'native-contact-test', 'silence')
        self.assertEqual(native.preview_initiative(fixture.session, time.time()), [])
        self.assertIsNone(native.perform_initiative(fixture.session, ticket, time.time()))
        self.assertEqual(fixture.outputs(), [])
        fixture.peer_preference('welcome-again', 'native-contact-test', 'welcome')
        with fixture.orch.db._get_connection() as conn:
            conn.execute('CREATE TABLE conversation_mail (status TEXT NOT NULL)')
            conn.execute("INSERT INTO conversation_mail VALUES ('queued')")
        self.assertIsNone(native.perform_initiative(fixture.session, ticket, time.time()))
        with fixture.orch.db._get_connection() as conn:
            conn.execute("UPDATE conversation_mail SET status='done'")
        receipt = native.perform_initiative(fixture.session, ticket, time.time())
        self.assertEqual(receipt['effect'], 'observed')
        self.assertEqual(receipt['action_id'], ticket['action_id'])
        reply, meta = fixture.outputs()[0]
        self.assertIn('雾', reply)
        self.assertIn(source, meta['evidence_refs'])
        self.assertIn('actual-contact', meta['evidence_refs'])
        self.assertEqual(meta['subject_action_id'], ticket['action_id'])

        fixture.kernel = fixture.orch.local_kernel = LocalCognitiveKernel(fixture.orch)
        native = fixture.kernel.native_dialogue
        self.assertEqual(native.perform_initiative(fixture.session, ticket, time.time()), receipt)
        self.assertIsNone(native.perform_initiative(fixture.session, {**ticket, 'action_id': 'different-ticket'}, time.time()))
        self.assertEqual(len(fixture.outputs()), 1)

    def test_scope_checked_structured_encounter_and_no_legacy_idle(self):
        fixture = self.fixture
        fixture.bind_local_contact_persona(sender='local_user')
        fixture.kernel.prepare_session(fixture.session)
        native = fixture.kernel.native_dialogue
        runtime = ConversationRuntime(fixture.kernel, fixture.session, None, None)
        runtime.mail.receive_subject({'scope': 'isolated', 'cues': ['雾']}, str(uuid4()))
        runtime.tick()
        self.assertIsNone(native.prepare_initiative(fixture.session))
        source = str(uuid4())
        runtime.mail.receive_subject({'cues': ['苔藓']}, source)
        runtime.tick()
        self.assertEqual(native.prepare_initiative(fixture.session)['action'], 'select_native_interest_contact')
        offer, = native.preview_initiative(fixture.session, time.time())
        self.assertEqual(offer['kind'], 'native_contact')
        # A unified housekeeping pass must not pre-empt the selected provider.
        state = fixture.kernel.state(fixture.session)
        state.setdefault('dialogue_time', {})['last_contact'] = {
            'source': source, 'peer': 'local_user', 'received': time.time() - 900,
        }
        fixture.kernel.save(fixture.session, state, 'test_contact_clock', {})
        with patch.object(native, '_idle_attention', side_effect=AssertionError('legacy idle recall fired')), \
                patch.object(fixture.kernel.relational_affect, 'reflect_pending',
                             side_effect=AssertionError('legacy reflection fired')):
            native.step(fixture.session, allow_initiative=True, allow_idle_recall=False,
                        allow_autonomous_expression=False)
        self.assertEqual(fixture.outputs(), [])
        result = native.perform_initiative(fixture.session, offer, time.time())
        self.assertEqual(result['effect'], 'observed')
        _, meta = fixture.outputs()[0]
        self.assertIn(source, meta['evidence_refs'])
        with runtime.mail.connection() as conn:
            row = conn.execute('SELECT material,packet FROM conversation_mail WHERE source=?', (source,)).fetchone()
            self.assertEqual(row['material'], '')
            self.assertEqual(json.loads(row['packet'])['input_model_calls'], 0)

        def observe_feedback(action_id):
            # Exercise the native observer after the owning intake transaction
            # has validated and marked the structured semantic packet adopted.
            feedback_source = str(uuid4())
            accepted = runtime.mail.receive_subject({
                'feedback': {'action_id': action_id, 'evaluation': 'negative'},
            }, feedback_source)
            with runtime.mail.connection() as conn:
                conn.execute("UPDATE conversation_mail SET status='done' WHERE source=?", (feedback_source,))
                received = accepted['created_at']
                saved = json.loads(conn.execute('SELECT packet FROM conversation_mail WHERE source=?',
                                                (feedback_source,)).fetchone()[0])
                return native.observe_structured_contact(fixture.session, feedback_source, saved['event'], received, conn)

        self.assertIsNone(observe_feedback('unrelated-structured-action')['need_id'])
        detail = observe_feedback(result['action_id'])
        self.assertEqual(detail['need_id'], offer['basis'])
        state = fixture.kernel.state(fixture.session)
        needs = {need['id']: need for need in state['needs']}
        feedback = needs[offer['basis']]['contact_feedback']
        self.assertFalse(feedback['question_fulfilled'])
        self.assertEqual(feedback['outcome'], 'structured_expression_feedback')
        self.assertEqual(feedback['evaluation'], 'negative')
        self.assertEqual(state['dialogue_time']['last_wait']['source'], result['message_id'])
        self.assertNotIn('wait', state['dialogue_time'])

    def test_recipient_rebinding_blocks_previously_previewed_contact(self):
        fixture = self.fixture
        fixture.bind_local_contact_persona()
        fixture.kernel.prepare_session(fixture.session)
        fixture.graph_turn('real-before-rebind', 'native-contact-test')
        native = fixture.kernel.native_dialogue
        native.prepare_initiative(fixture.session)
        offer, = native.preview_initiative(fixture.session, time.time())
        with fixture.orch.db._get_connection() as conn:
            conn.execute('UPDATE session_bindings SET sender_id=? WHERE internal_session_id=?',
                         ('another-recipient', fixture.session))
        self.assertIsNone(native.perform_initiative(fixture.session, offer, time.time()))
        self.assertEqual(fixture.outputs(), [])
