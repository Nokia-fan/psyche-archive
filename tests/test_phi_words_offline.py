"""Public archive smoke tests for the word board's pure translation layer."""
import unittest

from tools.phi_words.words import InvalidSelection, compile_turn, fixed_words, translate_answer


class OfflineWordTests(unittest.TestCase):
    def setUp(self):
        self.words = {word.key: word for word in fixed_words('reader', 'subject')}

    def test_question_contains_no_suggested_answer(self):
        event, label = compile_turn(
            dict(mode='ask', left='纸船', verb='at', right='?', negative=False), self.words)
        self.assertEqual(label, '纸船在哪里？')
        self.assertEqual(event, {'inquiry': {
            'predicate': '在', 'roles': {'patient': 'wordboard:纸船'}, 'ask_for': 'location',
        }})
        unknown = dict(intent='answer_inquiry', inquiry=event['inquiry'], stance='unknown', relations=[])
        self.assertEqual(translate_answer(unknown, event['inquiry'], self.words),
                         {'state': 'unknown', 'lines': ['我不知道。']})

    def test_reported_preference_is_rendered_from_the_other_perspective(self):
        tokens = dict(left='me', verb='like', right='音乐')
        report, label = compile_turn(dict(tokens, mode='tell', negative=True), self.words)
        self.assertEqual(label, '我不喜欢音乐。')
        self.assertEqual(report['relations'][0]['mode'], 'reported')
        request, _ = compile_turn(dict(tokens, mode='ask', negative=False), self.words)
        question = request['inquiry']
        answer = dict(intent='answer_inquiry', inquiry=question, stance='supported',
                      relations=report['relations'])
        self.assertEqual(translate_answer(answer, question, self.words),
                         {'state': 'answered', 'lines': ['你不喜欢音乐。']})
        self.assertIsNone(translate_answer(answer, dict(question, predicate='需要'), self.words))

    def test_incomplete_or_incompatible_selections_are_rejected(self):
        for left, right in [('?', '?'), ('纸船', '钢琴'), ('纸船', '未列出的地点')]:
            with self.subTest(left=left, right=right), self.assertRaises(InvalidSelection):
                compile_turn(dict(mode='ask', left=left, verb='at', right=right, negative=False),
                             self.words)
