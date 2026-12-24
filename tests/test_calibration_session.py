"""Session integration coverage with a deterministic input-side translator."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from tools.calibration_input import InputTranslationError
from tools.calibration_session import CalibrationError, CalibrationSession, demo


MATERIAL = '陆绘制地图。'
OTHER = '陆展开地图。'


def relation(material, catalog, *, feedback=None):
    predicate = '绘制' if '绘制' in material else '展开'
    question = material.endswith('？')
    nodes = [
        {'id': 'person', 'quote': '陆', 'kind': 'person'},
        {'id': 'predicate', 'quote': predicate, 'kind': 'concept'},
        {'id': 'map', 'quote': '地图', 'kind': 'object'},
    ]
    for node in nodes:
        match = next((ref for ref, item in catalog.items()
                      if item['label'] == node['quote'] and item['kind'] == node['kind']), None)
        if match:
            node['ref'] = match
    return {'nodes': nodes, 'units': [{
        'id': 'clause', 'quote': material, 'act': 'ask' if question else 'tell', 'form': 'event',
        'mode': 'plain', 'polarity': 'open' if question else 'positive', 'predicate': 'predicate',
        'roles': {'agent': 'person', 'target': 'map'}, 'links': {},
    }]}


class CalibrationSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='calibration-session-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.translate = Mock(side_effect=relation)
        self.session = self.open(self.translate)

    def open(self, translator):
        session = CalibrationSession(self.root, translator=translator, input_mode='live_llm')
        self.addCleanup(session.close)
        return session

    def test_restart_and_duplicate_request_return_same_record_with_no_translation(self):
        request_id = str(uuid4())
        first = self.session.submit(MATERIAL, request_id)
        self.assertEqual(first['id'], request_id)
        self.assertEqual(first['input_mode'], 'live_llm')
        self.assertEqual(first['text'], MATERIAL)
        self.translate.assert_called_once()
        self.session.close()

        offline_translator = Mock(side_effect=AssertionError('no second translation'))
        reopened = self.open(offline_translator)
        self.assertEqual(reopened.submit(MATERIAL, request_id), first)
        self.assertEqual(reopened.history(), [first])
        offline_translator.assert_not_called()

    def test_same_id_different_text_is_conflict_without_overwrite(self):
        request_id = str(uuid4())
        committed = self.session.submit(MATERIAL, request_id)
        with self.assertRaises(CalibrationError) as raised:
            self.session.submit(OTHER, request_id)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.session.history(), [committed])
        self.translate.assert_called_once()

    def test_provider_failure_leaves_no_history_and_same_request_can_be_retried(self):
        request_id = str(uuid4())
        self.translate.side_effect = InputTranslationError('连接输入模型失败或超时。')
        with self.assertRaises(CalibrationError) as raised:
            self.session.submit(MATERIAL, request_id)
        self.assertEqual(raised.exception.status, 502)
        self.assertEqual(self.session.history(), [])
        self.translate.assert_called_once()
        self.session.close()

        healthy = Mock(side_effect=relation)
        reopened = self.open(healthy)
        recovered = reopened.submit(MATERIAL, request_id)
        self.assertEqual(healthy.call_args.args[1], {})
        self.assertEqual(recovered['id'], request_id)
        self.assertEqual(reopened.history(), [recovered])

    def test_invalid_graph_fails_after_bounded_feedback_without_entering_knowledge(self):
        self.translate.side_effect = None
        self.translate.return_value = {'nodes': [], 'units': []}
        with self.assertRaises(CalibrationError) as raised:
            self.session.submit(MATERIAL, str(uuid4()))
        self.assertEqual(raised.exception.status, 422)
        self.assertEqual(self.translate.call_count, 2)
        self.assertIsInstance(self.translate.call_args.kwargs['feedback'], str)
        self.assertEqual(self.session.history(), [])

        self.translate.reset_mock()
        self.translate.side_effect = relation
        self.session.submit(OTHER, str(uuid4()))
        self.assertEqual(self.translate.call_args.args[1], {})

    def test_history_switches_only_output_order_with_network_and_translation_blocked(self):
        request_id = str(uuid4())
        original = self.session.submit(MATERIAL, request_id, order='SVO')
        self.session.close()
        translate = Mock(side_effect=AssertionError('stored history cannot request translation'))
        with (patch('socket.socket.connect', side_effect=AssertionError('network disabled')),
              patch('socket.getaddrinfo', side_effect=AssertionError('network disabled'))):
            reopened = self.open(translate)
            sov, = reopened.history(order='SOV')
            restored, = reopened.history(order='SVO')
            same_request = reopened.submit(MATERIAL, request_id, order='SOV')
        translate.assert_not_called()
        self.assertEqual(restored, original)
        self.assertEqual(same_request, sov)
        self.assertEqual(sov['id'], original['id'])
        self.assertEqual(sov['raw'], original['raw'])
        self.assertEqual(sov['order'], 'SOV')
        source_svo = next(line for line in original['lines'] if line['kind'] == 'input')
        source_sov = next(line for line in sov['lines'] if line['kind'] == 'input')
        self.assertEqual([part['role'] for part in source_svo['parts']], ['agent', 'predicate', 'target'])
        self.assertEqual([part['role'] for part in source_sov['parts']], ['agent', 'target', 'predicate'])
        self.assertFalse(any(line['kind'] == 'expression' for line in sov['lines']))

    def test_frozen_example_uses_a_selected_native_expression_without_saving_to_session(self):
        with (patch('socket.socket.connect', side_effect=AssertionError('network disabled')),
              patch('socket.getaddrinfo', side_effect=AssertionError('network disabled'))):
            example = demo('SVO')
        self.assertEqual(example['input_mode'], 'recorded_demo')
        expressions = [line for line in example['lines'] if line['kind'] == 'expression']
        self.assertTrue(expressions)
        self.assertTrue(all(line['delivered'] and line.get('message_id') for line in expressions))
        self.assertTrue(example['raw']['selected_expressions'])
        self.assertEqual(self.session.history(), [])
        self.translate.assert_not_called()

    def test_concurrent_replays_share_one_completed_translation(self):
        ready = Barrier(2)
        request_id = str(uuid4())

        def send():
            ready.wait(timeout=5)
            return self.session.submit(MATERIAL, request_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(send) for _ in range(2)]
            first, duplicate = [job.result(timeout=10) for job in jobs]
        self.assertEqual(first, duplicate)
        self.assertEqual(self.session.history(), [first])
        self.translate.assert_called_once()

    def test_prepared_turn_recovers_after_interruption_without_second_translation(self):
        request_id = str(uuid4())
        with patch.object(self.session, '_finish', side_effect=RuntimeError('simulated interruption')):
            with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
                self.session.submit(MATERIAL, request_id)
        self.assertEqual(self.session.history(), [])
        self.session.close()
        offline_translator = Mock(side_effect=AssertionError('prepared packet already exists'))
        reopened = self.open(offline_translator)
        recovered, = reopened.history()
        self.assertEqual(recovered['id'], request_id)
        self.assertEqual(reopened.submit(MATERIAL, request_id), recovered)
        offline_translator.assert_not_called()

    def test_new_question_uses_prior_native_evidence_after_restart(self):
        origin = str(uuid4())
        before = self.session.submit(MATERIAL, origin)
        self.assertFalse(before['raw']['selected_expressions'])
        self.session.close()
        after = self.open(self.translate)
        question = after.submit('陆绘制地图吗？', str(uuid4()))
        self.assertTrue(self.translate.call_args.args[1])
        expression, = question['raw']['selected_expressions']
        self.assertTrue(expression['asked'])
        self.assertFalse(expression['inferred'])
        self.assertEqual(expression['sources'], [origin])
        self.assertEqual(question['raw']['output_model_calls'], 0)
        row, = [line for line in question['lines'] if line['kind'] == 'expression']
        self.assertEqual(row['quote'], MATERIAL)
        self.assertEqual(row['status'], 'selected_and_recorded')

    def test_self_question_and_disclosure_request_show_actual_handoff_without_previous_judgment(self):
        self.session.submit(MATERIAL, str(uuid4()))
        answered = self.session.submit('陆绘制地图吗？', str(uuid4()))
        self.assertTrue(answered['raw']['assessments'])
        for material, verb, act, form, roles in (
            ('你感觉怎么样', '感觉', 'ask', 'state', {'experiencer': '@addressee', 'value': '@unknown'}),
            ('说出你的想法', '说出', 'request', 'event', {'agent': '@addressee', 'patient': 'thought'}),
        ):
            nodes = [{'id': 'verb', 'kind': 'concept', 'quote': verb}]
            if act == 'request':
                nodes.append({'id': 'thought', 'kind': 'concept', 'quote': '你的想法'})
            self.translate.side_effect = None
            self.translate.return_value = {'nodes': nodes, 'units': [
                dict(id='p1', quote=material, act=act, form=form, mode='plain', predicate='verb',
                     roles=roles, polarity='open' if act == 'ask' else 'positive', links={})]}
            turn = self.session.submit(material, str(uuid4()))
            self.assertEqual(turn['raw']['assessments'], answered['raw']['assessments'])
            self.assertEqual(turn['raw']['selected_expressions'], [])
            self.assertFalse(any(r['kind'] in ('expression', 'judgment') for r in turn['lines']))
            route, = [r for r in turn['lines'] if r.get('status') == 'forwarded_to_social_queue']
            with self.session.db._get_connection() as conn:
                status = conn.execute('SELECT status,attempts FROM kernel_inputs WHERE source_id=?',
                                      (route['source_id'],)).fetchone()
            self.assertEqual(tuple(status), ('pending', 0))
            self.assertEqual(route['unit_ids'], ['p1'])


if __name__ == '__main__':
    unittest.main()
