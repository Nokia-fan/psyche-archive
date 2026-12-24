from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from psyche.reading_questions import compare_other_readings, evaluate_answer, form_question, rules_for_receipt
from tools.blackbox_cognition import Subject
from tools.observe_translated_shelf import ROOT, load_json, material


def answer(question, content, *, success=True, truncated=False):
    return evaluate_answer(question, content=content, success=success, truncated=truncated)


class ReadingQuestionsTests(unittest.TestCase):
    def test_conditional_and_separate_case_evidence_with_real_file_receipts(self):
        from tests.test_experiential_continuity import ContinuityTests
        from tests.test_grounded_reasoning import packet

        fixture = ContinuityTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.persona()
        k, session = fixture.k, fixture.session
        k.reasoning.enable(session)

        def interpret(_session, _source, raw, *_):
            body = json.loads(raw)
            return {'status': 'interpreted', 'proposal': packet(body['fragment'], body.get('catalog', {})),
                    'call_id': 'frozen-translation'}

        def read(text, name):
            resource = fixture.offer(name, text)
            contact = k.advance(session)
            self.assertEqual(contact['resource'], resource)
            rid = contact['receipt_id']
            k.reasoning.admit(session, rid, text, 'contact_observation', None, 'sample')
            with patch.object(k.symbolizer, '_request', side_effect=interpret):
                for _ in range(12):
                    step = k.reasoning.step()
                    if step and step['action'] == 'integrate_reasoning_memory':
                        break
                else:
                    self.fail('Reading did not reach reasoning memory')
            return rid

        original = read('A>B', 'rule.txt')
        q = form_question('A>B', ['A>B'], rules=rules_for_receipt(k, session, original))
        self.assertIn('case_premise', q['rule'])

        def assess():
            result = answer(q, 'A>B')
            compare_other_readings(k, session, q, result, original)
            return result

        self.assertEqual(assess()['premise_comparison']['status'], 'open')
        positive = read('A', 'observation.txt')
        supported = assess()
        self.assertTrue(supported['content_answered'])
        self.assertEqual(supported['premise_comparison']['readings'],
                         [{'receipt': positive, 'quote': 'A', 'supports': True}])
        negative = read('~A', 'different-account.txt')
        unresolved = assess()
        self.assertFalse(unresolved['content_answered'])
        self.assertEqual(unresolved['premise_comparison']['status'], 'disputed')
        self.assertEqual({r['receipt'] for r in unresolved['premise_comparison']['readings']}, {positive, negative})

    def test_anchor_is_not_an_explanation_or_a_new_fact(self):
        observed = '植物根部吸收水分。'
        question = form_question(observed, [observed])
        exact = answer(question, observed)
        self.assertEqual(exact['status'], 'anchor_only')
        self.assertTrue(exact['source_verified'])
        self.assertFalse(exact['content_answered'])
        expanded = answer(question, observed + '这一段记录的是第二盆。')
        self.assertEqual(expanded['new_adjacent_text'], {'after': '这一段记录的是第二盆。'})
        self.assertTrue(expanded['content_answered'])
        self.assertNotIn('conditions', expanded)

    def test_no_confirmation_after_incomplete_ambiguous_or_failed_reading(self):
        anchor = '第一段。'
        question = form_question(anchor, [anchor])
        for result in (answer(question, anchor, success=False), answer(question, anchor, truncated=True),
                       answer(question, '完全不同。'), answer(question, anchor * 2)):
            self.assertFalse(result['source_verified'])
            self.assertFalse(result['content_answered'])
        self.assertIsNone(form_question(anchor * 2, [anchor]))
        self.assertIsNone(form_question(anchor, ['我猜的。']))

    def test_existing_adjacent_text_is_not_marked_new(self):
        text = 'Before. The anchor. After.'
        question = form_question(text, ['The anchor.'])
        result = answer(question, text)
        self.assertEqual(result['context'], {'before': 'Before.', 'after': 'After.'})
        self.assertEqual(result['new_adjacent_text'], {})

    def test_retracted_quote_only_supports_what_is_on_the_page(self):
        original = '这扇门一直开着。'
        correction = '更正。' + original + '这是旧版说法，已经撤回。'
        result = answer(form_question(original, [original]), correction)
        self.assertEqual(result['new_adjacent_text']['after'], '这是旧版说法，已经撤回。')
        self.assertNotIn('fact', result)
        self.assertNotIn('conditions', result)
        self.assertIsNone(form_question('哈哈哈', ['哈哈']))

    def test_compiled_clock_rule_is_specific_to_the_integrated_contact(self):
        shelf = load_json(ROOT / 'tools/data/phi_open_reading_shelf.json')
        card = next(c for c in shelf['cards'] if c['id'] == 'time2')
        text = material(card)
        excerpt = card['packet']['units'][0]['quote']
        with tempfile.TemporaryDirectory() as folder:
            subject = Subject(Path(folder))
            try:
                cycle = subject.k.reasoning
                cycle.enable(subject.session)
                source = 'clock-read'
                self.assertFalse(rules_for_receipt(subject.k, subject.session, source))
                cycle.admit(subject.session, source, text, 'contact_observation', None, card['topic'])
                with patch.object(subject.k.symbolizer, '_request', return_value={
                    'status': 'interpreted', 'proposal': card['packet'], 'call_id': 'frozen-clock-translation'
                }):
                    self.assertEqual(cycle.step()['action'], 'integrate_reasoning_memory')
                rules = rules_for_receipt(subject.k, subject.session, source)
                self.assertFalse(rules_for_receipt(subject.k, 'other-session', source))
                question = form_question(text, [excerpt], rules=rules)
                self.assertEqual(question['kind'], 'source_conditions')
                result = answer(question, text)
                self.assertEqual(result['conditions'], [card['packet']['units'][1]['quote']])
                self.assertEqual(result['operator'], 'single')
                self.assertFalse(answer(question, text + '\n更正见附录。')['content_answered'])
                self.assertEqual(form_question(text, [card['units'][-1]['text']], rules=rules)['kind'], 'source_context')
            finally:
                subject.close()
import json
