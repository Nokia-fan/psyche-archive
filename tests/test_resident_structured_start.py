from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import PropertyMock, patch

from psyche.ego_agent import EgoAgent
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import initialize_resident


class ResidentStructuredStartTests(unittest.TestCase):
    def test_start_answer_resume_and_idle_without_the_legacy_card(self):
        original_open = Path.open

        def open_resource(path, *args, **kwargs):
            if path.name in {'phi_personality_card.json', 'phi_card_semantics.json'}:
                self.fail('Resident attempted to load legacy resource: ' + path.name)
            return original_open(path, *args, **kwargs)

        with TemporaryDirectory() as work, patch.object(Path, 'open', open_resource), patch.object(
            EgoAgent, 'personality', new_callable=PropertyMock,
            side_effect=AssertionError('Resident tried to read prose personality'),
        ):
            with closing(Subject(Path(work))) as resident:
                kernel, session = resident.k, resident.session
                self.assertTrue(initialize_resident(kernel, session))
                text = '你自己的名字是什么？'
                kernel.native_dialogue.admit(session, 'name-question', text, proposal={
                    'entities': [{'id':'self', 'kind':'person', 'role':'self', 'name':'接收者'}],
                    'needs': [{'subject':'self', 'predicate':'name', 'mode':'answer', 'quote':text, 'unit':0}],
                    'coverage': [{'kind':'question', 'unit':0}],
                })
                for _ in range(12):
                    kernel.native_dialogue.step(session)
                    if resident.messages():
                        break
                messages = resident.messages()
                self.assertTrue(messages)
                self.assertIn('phi', messages[-1]['content'].casefold())
                state = kernel.state(session)
                own = state['self_id']
                instincts = [r['id'] for r in state['relations'] if r['predicate']=='preference_tendency']
                self.assertEqual(len(instincts), 4)
                self.assertFalse(state.get('persona_source'))
            with closing(Subject(Path(work))) as resumed:
                self.assertFalse(initialize_resident(resumed.k, resumed.session))
                self.assertEqual(resumed.k.state(resumed.session)['self_id'], own)
                self.assertEqual(resumed.messages(), messages)
                resumed.k.native_dialogue.step(resumed.session, allow_initiative=True, allow_study=True)
                self.assertEqual([r['id'] for r in resumed.k.state(resumed.session)['relations']
                                  if r['predicate']=='preference_tendency'], instincts)
