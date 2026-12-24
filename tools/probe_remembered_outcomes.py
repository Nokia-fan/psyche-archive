"""Observe affect and voluntary return after the same contact has different consequences."""

import argparse
import json
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from tools.blackbox_cognition import Subject
from tools.observe_translated_shelf import CARD_PATH, load_json
from tools.probe_native_rounds import CUE, PORTS, START, TARGET, configure, register


def present(subject, world, observation_id, available, body):
    world.set_body(body)
    subject.k.primary.perceive(subject.session, cue=CUE, sensed=world.sense(),
                               available=available, observation_id=observation_id)


def inspect_choice(subject):
    choice = subject.k.primary.evaluate(subject.k.state(subject.session))
    return {c['actuator_id']: {field: c[field] for field in
            ('expected_relief', 'exploration', 'investment', 'recalled')}
            for c in choice.get('candidates', ())}


def trial(path, card, order, effect):
    subject = Subject(path, card=card)
    try:
        configure(subject, order)
        world = register(subject, [effect, 0.])
        present(subject, world, 'first-encounter', ['a0'], START)
        first_scores = inspect_choice(subject)
        move = subject.k.advance(subject.session)
        assert move.get('actuator_id') == 'a0', move
        trace = subject.k.state(subject.session)['primary']['traces'][-1]
        with subject.k.db._get_connection() as db:
            row = db.execute('SELECT * FROM primary_lab_receipts WHERE action_id=?',
                             (move['action_id'],)).fetchone()
            assert row['receipt_id'] == trace['receipt_id']
            assert json.loads(row['after_json']) == trace['after']
        reflection = subject.k.relational_affect.reflect_pending(subject.session)
        if reflection:
            reflection = reflection['reflection']
            assert trace['receipt_id'] in reflection['evidence_refs']
    finally:
        subject.close()

    subject = Subject(path, card=card)
    try:
        # Both contacts now have identical effects. Record scores before either
        # is tried again, so new feedback cannot explain the measured choice.
        world = register(subject, [0., 0.])
        remembered = subject.k.relational_affect.internal_feeling(subject.session, time.time())
        present(subject, world, 'need-met', order, TARGET)
        satiated = subject.k.primary.evaluate(subject.k.state(subject.session))['operation']
        present(subject, world, 'same-contact-only', ['a0'], START)
        alone = subject.k.primary.evaluate(subject.k.state(subject.session))['operation']
        present(subject, world, 'need-restored', order, START)
        free_scores = inspect_choice(subject)
        result = subject.k.advance(subject.session)
        with subject.k.db._get_connection() as db:
            free_receipt = db.execute('SELECT receipt_id FROM primary_lab_receipts WHERE action_id=?',
                                      (result.get('action_id'),)).fetchone()
            assert free_receipt
            model_calls = db.execute('SELECT count(*) FROM model_calls').fetchone()[0]
        assert trace['receipt_id'] in {r['receipt_id'] for r in free_scores['a0']['recalled']}
        return {'order': order, 'effect': effect, 'first_scores': first_scores, 'first_trace': trace,
                'affective_recollection': reflection, 'reloaded_feeling': remembered and remembered['feeling'],
                'appraisal_with_need_met': satiated, 'appraisal_with_only_a_available': alone,
                'choice_scores_before_second_contact': free_scores,
                'second_contact': result.get('actuator_id'), 'second_receipt': free_receipt[0],
                'model_calls': model_calls}
    finally:
        subject.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    card = load_json(CARD_PATH)['personality']
    rows = []
    with tempfile.TemporaryDirectory() as folder, ExitStack() as guards:
        blocked = [guards.enter_context(patch(name, side_effect=RuntimeError('offline probe')))
                   for name in ('socket.socket.connect', 'urllib.request.urlopen', 'psyche.ego_agent.EgoAgent._try_model')]
        for order in (PORTS, list(reversed(PORTS))):
            for effect in (.4, 0., -.2):
                rows.append(trial(Path(folder) / str(len(rows)), card, order, effect))
        assert not any(g.call_count for g in blocked)
    assert all(row['appraisal_with_need_met'] == 'primary_rest' and row['model_calls'] == 0 for row in rows)
    for row in rows:
        expected_choice = 'a0' if row['effect'] > 0 else 'a1'
        expected_alone = 'primary_wait' if row['effect'] < 0 else 'primary_act'
        assert row['second_contact'] == expected_choice
        assert row['appraisal_with_only_a_available'] == expected_alone
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    for row in rows:
        print(row['order'], row['effect'], row['reloaded_feeling'], row['second_contact'])


if __name__ == '__main__':
    main()
