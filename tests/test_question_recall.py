"""Role checked retrieval over durable source quotes."""
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace
import unittest

from psyche.question_recall import question_evidence
from psyche.kernel_expression import KernelExpression
from psyche import private_study


class QuestionRecallTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE reasoning_inbox(session TEXT, source TEXT, world TEXT, speaker TEXT, '
                          'origin TEXT, received REAL, status TEXT, text TEXT)')
        self.conn.execute('CREATE TABLE kernel_inputs(source_id TEXT, session_id TEXT)')
        self.conn.execute("INSERT INTO reasoning_inbox VALUES('s','statement','校准会话','speaker-question','external',100,'integrated','蓝纽扣在纸船里。')")
        self.conn.execute("INSERT INTO reasoning_inbox VALUES('s','question','校准会话','speaker-question','external',200,'integrated','蓝纽扣在哪里？')")
        self.conn.execute("INSERT INTO kernel_inputs VALUES('question','s')")
        self.state = {
            'terms': {
                'item': {'label': '蓝纽扣', 'world': '校准会话'},
                'place': {'label': '纸船', 'world': '校准会话'},
                'blue': {'label': '蓝色', 'world': '校准会话'},
                'other': {'label': '红纽扣', 'world': '校准会话'},
                'pred_location': {'label': '在纸船里', 'world': '校准会话'},
                'pred_color': {'label': '呈蓝色', 'world': '校准会话'},
            },
            'atoms': {
                '+located': {'predicate': 'pred_location', 'roles': {'patient': 'item', 'location': 'place'},
                            'form': 'state', 'world': '校准会话', 'polarity': 'positive'},
                '+colored': {'predicate': 'pred_color', 'roles': {'patient': 'item', 'color': 'blue'},
                            'form': 'state', 'world': '校准会话', 'polarity': 'positive'},
                '+other_located': {'predicate': 'pred_location', 'roles': {'patient': 'other', 'location': 'place'},
                                   'form': 'state', 'world': '校准会话', 'polarity': 'positive'},
                '-not_located': {'predicate': 'pred_location', 'roles': {'patient': 'item', 'location': 'place'},
                                 'form': 'state', 'world': '校准会话', 'polarity': 'negative'},
            },
            'memories': {
                'm_location': {'head': '+located', 'body': [], 'cues': ['item', 'place'],
                               'quote': '蓝纽扣在纸船里。', 'quote_source': 'statement',
                               'world': '校准会话', 'sources': ['statement'], 'traces': [[100, 1.0]]},
                'm_color': {'head': '+colored', 'body': [], 'cues': ['item', 'blue'],
                            'quote': '蓝纽扣是蓝色的。', 'quote_source': 'statement',
                            'world': '校准会话', 'sources': ['statement'], 'traces': [[100, 1.0]]},
                'm_other': {'head': '+other_located', 'body': [], 'cues': ['item', 'other', 'place'],
                            'quote': '红纽扣和蓝纽扣在纸船里。', 'quote_source': 'statement',
                            'world': '校准会话', 'sources': ['statement'], 'traces': [[100, 1.0]]},
                'm_negative': {'head': '-not_located', 'body': [], 'cues': ['item', 'place'],
                               'quote': '蓝纽扣不在纸船里。', 'quote_source': 'statement',
                               'world': '校准会话', 'sources': ['statement'], 'traces': [[100, 1.0]]},
            },
            'disputed': {},
        }
        @contextmanager
        def connection():
            yield self.conn
        self.kernel = SimpleNamespace(db=SimpleNamespace(_get_connection=connection),
                                      reasoning=SimpleNamespace(state=lambda session: self.state))
        self.social = {'entities': {'button': {'name': '蓝纽扣'}}}
        self.need = {'mode': 'answer', 'predicate': 'location', 'subject': 'button',
                     'source_id': 'question', 'quote': '蓝纽扣在哪里？'}

    def tearDown(self):
        self.conn.close()

    def test_original_position_question_recalls_its_sourced_quote(self):
        result = question_evidence(self.kernel, 's', 'question', self.social, self.need)
        self.assertEqual([row['quote'] for row in result], ['蓝纽扣在纸船里。'])
        self.assertEqual(result[0]['speaker_id'], 'speaker-question')
        self.assertEqual(result[0]['matched_role'], 'location')

    def test_color_answer_cannot_fill_location_slot(self):
        self.need['quote'] = '蓝纽扣在哪里？'
        self.state['memories'].pop('m_location')
        self.state['memories'].pop('m_other')
        self.assertEqual(question_evidence(self.kernel, 's', 'question', self.social, self.need), [])

    def test_different_subject_and_conflicted_atom_do_not_answer(self):
        self.state['memories'].pop('m_location')
        self.state['memories'].pop('m_color')
        self.state['disputed']['other_located'] = ['m_other']
        self.assertEqual(question_evidence(self.kernel, 's', 'question', self.social, self.need), [])

    def test_negative_open_slot_is_retained_as_counterevidence_not_a_location_answer(self):
        self.state['memories'].pop('m_location')
        self.state['memories'].pop('m_color')
        self.state['memories'].pop('m_other')
        self.conn.execute("UPDATE reasoning_inbox SET text='蓝纽扣不在纸船里。' WHERE source='statement'")
        result = question_evidence(self.kernel, 's', 'question', self.social, self.need)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['epistemic_status'], 'source_grounded_counterevidence')
        self.assertEqual(result[0]['quote'], '蓝纽扣不在纸船里。')
        self.assertEqual(result[0]['excluded_reason'], 'negative_statement_does_not_fill_an_open_value_slot')

    def test_gray_pinecone_not_in_wooden_box_does_not_supply_where_slot(self):
        self.state['terms'].update({
            'pinecone': {'label': '灰松果', 'world': '校准会话'},
            'wooden_box': {'label': '木盒', 'world': '校准会话'},
        })
        self.state['atoms']['-outside_box'] = {
            'predicate': 'pred_location', 'roles': {'patient': 'pinecone', 'location': 'wooden_box'},
            'form': 'state', 'world': '校准会话', 'polarity': 'negative'}
        self.state['memories']['m_pinecone_negative'] = {
            'head': '-outside_box', 'body': [], 'cues': ['pinecone', 'wooden_box'],
            'quote': '灰松果不在木盒里。', 'quote_source': 'statement', 'world': '校准会话',
            'sources': ['statement'], 'traces': [[100, 1.0]]}
        self.conn.execute("UPDATE reasoning_inbox SET text='灰松果不在木盒里。' WHERE source='statement'")
        need = {'mode': 'answer', 'predicate': 'location', 'subject': 'pinecone',
                'source_id': 'question', 'quote': '灰松果在哪里？'}
        result = question_evidence(self.kernel, 's', 'question',
            {'entities': {'pinecone': {'name': '灰松果'}}}, need)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['quote'], '灰松果不在木盒里。')
        self.assertEqual(result[0]['epistemic_status'], 'source_grounded_counterevidence')

    def test_time_question_does_not_match_a_fact_time_using_the_speech_time(self):
        self.need['quote'] = '蓝纽扣昨天在哪里？'
        self.assertEqual(question_evidence(self.kernel, 's', 'question', self.social, self.need), [])

    def test_missing_world_provenance_does_not_scan_all_worlds(self):
        self.conn.execute("DELETE FROM reasoning_inbox WHERE session='s' AND source='question'")
        self.assertEqual(question_evidence(self.kernel, 's', 'question', self.social, self.need), [])

    def test_another_speakers_identical_record_is_not_recalled_as_this_speakers_memory(self):
        self.conn.execute("UPDATE reasoning_inbox SET speaker='other-speaker' WHERE source='statement'")
        self.assertEqual(question_evidence(self.kernel, 's', 'question', self.social, self.need), [])

    def test_realized_meaning_keeps_the_source_as_a_past_statement(self):
        expression = KernelExpression(SimpleNamespace(
            social=SimpleNamespace(active=lambda *_: []),
            db=SimpleNamespace(get_expression_intent=lambda *_: None)))
        frame = {'question': self.need['quote'], 'stance': 'supported',
                 'intent': 'answer_from_evidence', 'evidence': [{
                     'source_id': 'statement', 'text': '蓝纽扣在纸船里。',
                     'quote': '蓝纽扣在纸船里。',
                     'epistemic_status': 'source_grounded_recall'}], 'context': []}
        meanings = expression.meanings({'needs': [], 'entities': {}, 'assertions': [], 'self_id': 'self'},
                                       {'id': 'need', 'source_id': 'question', 'predicate': 'location'}, frame)
        sourced = next(item for item in meanings if item['source_id'] == 'statement')
        self.assertEqual(sourced['kind'], 'sourced_content')
        self.assertIn('你之前说过', sourced['text'])
        self.assertIn('蓝纽扣在纸船里。', sourced['text'])

    def test_negative_counterevidence_is_kept_out_of_spoken_meanings(self):
        expression = KernelExpression(SimpleNamespace(
            social=SimpleNamespace(active=lambda *_: []),
            db=SimpleNamespace(get_expression_intent=lambda *_: None)))
        frame = {'question': '灰松果在哪里？', 'stance': 'unknown',
                 'intent': 'answer_from_evidence', 'evidence': [{
                     'source_id': 'statement', 'text': '灰松果不在木盒里。',
                     'quote': '灰松果不在木盒里。',
                     'epistemic_status': 'source_grounded_counterevidence'}], 'context': []}
        meanings = expression.meanings({'needs': [], 'entities': {}, 'assertions': [], 'self_id': 'self'},
                                       {'id': 'need', 'source_id': 'question', 'predicate': 'location'}, frame)
        self.assertFalse(any('灰松果不在木盒里。' in item['text'] for item in meanings))
        self.assertTrue(any(item.get('required') and item['text']=='关于“灰松果在哪里？”，目前没有可确认的直接依据；不能把不知道说成确定的生活经历。'
                            for item in meanings))

    def test_private_recheck_returns_new_source_and_only_reopens_for_consideration(self):
        need = {'id': 'n', 'mode': 'answer', 'status': 'satisfied', 'predicate': 'location',
                'subject': 'button', 'source_id': 'question', 'quote': '蓝纽扣在哪里？',
                'expression_frame': {'stance': 'unknown'}, 'evidence_refs': ['kernel:n']}
        state = {'entities': {'button': {'name': '蓝纽扣'}}, 'needs': [need], 'assertions': []}
        result = private_study.revisit_question(state, {}, self.kernel, 's')
        self.assertEqual(result['kind'], 'revisit_question')
        self.assertEqual(result['recalled_evidence'][0]['quote'], '蓝纽扣在纸船里。')
        self.assertTrue(result['operation_trace']['result']['new_evidence'])
        self.assertTrue(need['allow_later_source_recheck'])
        self.assertFalse(result['answered'])


if __name__ == '__main__':
    unittest.main()
