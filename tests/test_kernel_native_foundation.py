from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from psyche.kernel_expression_vocabulary import compile_vocabulary
from psyche.kernel_language_task import compile_task
from psyche.kernel_native_foundation import install, present, ready, source_revision
from psyche.kernel_relation_query import IdentityQuery, witnesses
from psyche.relational_expectation import observe_companionship
from psyche.waiting_attention import _memories
from tools.blackbox_cognition import Subject


class NativeFoundationTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix='phi-native-foundation-')
        self.path = Path(self.directory.name)
        self.subject = Subject(self.path)
        self.kernel, self.session = self.subject.k, self.subject.session

    def tearDown(self):
        self.subject.close()
        self.directory.cleanup()

    def test_installs_identity_and_directed_owner_relationship_without_card_adoption(self):
        with patch.object(self.kernel.social, 'persona', side_effect=AssertionError('legacy persona read')):
            self.assertTrue(install(self.kernel, self.session))
            self.assertIsNone(self.kernel.social.local_persona(self.session))
            self.assertEqual(self.kernel.status()['pending_persona'], 0)
            self.assertNotEqual(self.kernel.tick().get('action'), 'compile_persona')
        state = self.kernel.state(self.session)
        self.assertTrue(present(state) and ready(state))
        self.assertNotIn('persona_source', state)
        self.assertTrue(source_revision(state).startswith('phi_foundation'))
        own = state['self_id']
        owner = state['native_foundation']['owner_id']
        links = list(witnesses(state, owner, 'relationship', role='object'))
        self.assertEqual(links[0]['roles'], {'subject': own, 'object': owner})
        self.assertEqual(links[0]['mode'], 'configured')
        interest = self.kernel.social.active(state, 'interested_in')[0]
        self.assertEqual(list(witnesses(state, interest['value'], 'interested_in', role='object'))[0]['other'], own)
        query = IdentityQuery(self.kernel)
        result = query.answer(self.session, state, {'predicate': 'identity', 'subject': own})
        self.assertIn('向人类学习的少女心智体', result['content'])
        self.assertEqual(result['evidence'][0]['source_kind'], 'native_foundation')
        name = query.answer(self.session, state, {'predicate': 'name', 'subject': own})
        self.assertEqual(name['content'], '我叫phi。')
        self.assertSetEqual({row['value'] for row in self.kernel.social.active(state, 'values')},
                            {'understanding', 'connection'})
        self.assertEqual(state['native_preferences_owner'], own)
        self.assertFalse(install(self.kernel, self.session))
        self.assertEqual(self.kernel.state(self.session)['version'], state['version'])

    def test_migration_preserves_ids_history_and_declines_unverified_namesake(self):
        state = self.kernel.state(self.session)
        state['self_id'] = 'retained-self'
        state['entities'].update({
            'retained-self': {'id': 'retained-self', 'kind': 'person', 'role': 'self', 'name': 'phi'},
            'old-interest': {'id': 'old-interest', 'kind': 'concept', 'name': '人类世界'},
            'other-Lu': {'id': 'other-Lu', 'kind': 'person', 'role': 'interlocutor',
                         'name': 'Lu', 'binding_role': 'participant'},
        })
        state['persona_source'] = {'digest': 'old-digest', 'card': {'self_concept': 'retained private text'}}
        legacy = [dict(subject='retained-self', predicate=predicate, value=value, mode='reported',
                       quote='prior text', source='personality_card', status='active', source_id='old-digest')
                  for predicate, value in [('interested_in', 'old-interest'), ('relationship', 'other-Lu')]]
        state['relations'].extend(legacy)
        state['private_study'] = {'observations': ['already observed']}
        self.kernel.save(self.session, state, 'test_history', {})
        prior = deepcopy(state)
        self.assertTrue(install(self.kernel, self.session))
        self.subject.close()
        self.subject = Subject(self.path)
        self.kernel = self.subject.k
        self.assertFalse(install(self.kernel, self.session))
        updated = self.kernel.state(self.session)
        self.assertEqual(updated['self_id'], prior['self_id'])
        self.assertEqual(updated['persona_source'], prior['persona_source'])
        self.assertEqual(updated['private_study'], prior['private_study'])
        self.assertEqual(updated['relations'][:2], legacy)
        self.assertEqual(self.kernel.social.active(updated, 'interested_in')[0]['value'], 'old-interest')
        self.assertNotEqual(updated['native_foundation']['owner_id'], 'other-Lu')
        self.assertFalse(list(witnesses(updated, 'other-Lu', 'relationship')))

    def test_archived_card_rows_do_not_enter_speech_waiting_or_attention(self):
        install(self.kernel, self.session)
        state = self.kernel.state(self.session)
        foundation = state['native_foundation']
        own, owner = foundation['self_id'], foundation['owner_id']
        state['entities']['old-topic'] = {'id': 'old-topic', 'kind': 'concept', 'name': '旧关注'}
        archived = [
            dict(subject=own, predicate=predicate, value=value, source='personality_card',
                 source_id=source, mode='reported', status='active', label='旧词', quote='旧卡陈述')
            for predicate, value, source in (
                ('values', 'connection', 'old-connection'), ('interested_in', 'old-topic', 'old-interest'),
                ('relationship', owner, 'old-relationship'))
        ]
        state['relations'].extend(archived)
        self.kernel.save(self.session, state, 'test_history', {})
        state = self.kernel.state(self.session)
        agenda = observe_companionship(state, 'arrival', 'peer', 1., '我晚点回来', 'expected_contact', 100, person=owner)
        orientation, = agenda['opened']['orientation_sources']
        self.assertIn(orientation, foundation['relation_sources'])
        task = compile_task(state, {'id': 'reply', 'subject': owner}, {'speech_meanings': [], 'intent': 'answer_from_evidence'})
        relationship, = task['referents']['relations']
        self.assertEqual(relationship['predicate'], 'relationship')
        self.assertEqual(relationship['mode'], 'configured')
        self.assertIn(relationship['source_id'], foundation['relation_sources'])
        focus, = _memories(state, {'source': 'arrival', 'peer': 'peer'})
        self.assertIn(focus[0], foundation['relation_sources'])
        self.assertIn('人类世界', focus[1])
        next(row for row in state['relations'] if row['source_id'] == orientation)['status'] = 'superseded'
        _, vocabulary = compile_vocabulary(state, {}, {}, [])
        self.assertEqual(vocabulary['persona_axes']['connection'], 0.)
        self.assertNotIn('old-connection', vocabulary['persona_sources'])
        self.assertIsNone(observe_companionship(state, 'other-arrival', 'other', 2., '我晚点回来',
                                                'expected_contact', 100, person='other'))
        self.assertEqual(state['relations'][-3:], archived)
