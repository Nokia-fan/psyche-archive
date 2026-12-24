import tempfile
import unittest
from pathlib import Path

from psyche.object_preference import appraise
from tools.blackbox_cognition import Subject


class PrimaryObjectPreferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subject = Subject(Path(tmp.name))
        self.addCleanup(subject.close)
        self.k, self.session = subject.k, subject.session
        self.action = {'id': 'touch', 'tool': 'lab.touch', 'preference_object': 'cup',
                       'observable_companions': ['sleeve']}
        self.k.primary.configure(self.session, setpoints=[1.], cue_dim=1, actions=[self.action])
        self.k.primary.perceive(self.session, cue=[1.], sensed=[.4], observation_id='saw-cup')

    def test_deferred_measurement_keeps_original_binding_and_filters_unobserved_objects(self):
        self.k.primary.register_effector('lab.touch', lambda *a, **kw: {'success': True, 'result': {}})
        outcome = self.k.advance(self.session)
        self.assertEqual(outcome['action'], 'await_primary_feedback')
        self.k.primary.offer(self.session, {**self.action, 'source_id': 'new-display', 'preference_object': 'jar'},
                             observation_id='display-rearranged')
        self.k.primary.feedback(self.session, outcome['action_id'], sensed=[.9], receipt_id='sensor-r',
                                contacted_object='cup', co_present_objects=['sleeve', 'extraneous'])
        state = self.k.state(self.session)
        self.assertGreater(appraise(state, 'cup')['direct'], 0.)
        self.assertGreater(appraise(state, 'sleeve')['indirect'], 0.)
        for obj in ('jar', 'extraneous'):
            self.assertFalse(appraise(state, obj)['known'])

    def test_identical_measurement_without_confirming_object_cannot_create_a_preference(self):
        self.k.primary.register_effector('lab.touch', lambda *a, **kw: {
            'success': True, 'result': {'receipt_id': 'wrong-item', 'interoception': [.9],
                                       'contacted_object': 'other', 'co_present_objects': ['sleeve']}})
        result = self.k.advance(self.session)
        self.assertGreater(result['relief'], 0)
        self.assertNotIn('object_preference', self.k.state(self.session))
