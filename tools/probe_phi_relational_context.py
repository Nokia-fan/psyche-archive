"""Compare context, audience, response space and history for phi."""

import argparse
from itertools import product
import json
from pathlib import Path

from psyche.relational_affect import apply_event, current_feeling


ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / 'phi_personality_card.json'
NORMAL = ('direct', 'playful', 'quoted', 'ambiguous')
AUDIENCES = ('private', 'public')
SPACES = ('offered', 'pressured')
SPEAKERS = ('owner', 'namesake')
DELAYS = (0, 1800, 14400)


def run():
    card = json.loads(CARD.read_text(encoding='utf-8'))
    owner = card['relational_affect_owner']
    cases = {}
    comparisons = {}

    def encounter(event_id, speaker='owner', **changes):
        return {
            'id': event_id, 'person': speaker, 'signal': 'approach', 'context': 'direct',
            'audience': 'private', 'response_space': 'offered', 'text': '我喜欢你',
            'relationship': owner['initial_closeness'] if speaker == 'owner' else 0,
            'admiration': owner['admiration'] if speaker == 'owner' else 0,
            'profile': card.get('relational_affect_profile') or {}, **changes,
        }

    def step(name, event, at=0, parent=None):
        state, row = apply_event({} if parent is None else parent, event, at)
        cases[name] = {'input': event, 'at': at, 'output': row}
        return state, row

    def compare(name, expectation, observed, values):
        comparisons[name] = {'expectation': expectation, 'met': bool(observed), 'values': values}

    for speaker, context, audience, space in product(SPEAKERS, NORMAL, AUDIENCES, SPACES):
        step(f'{speaker}/{context}/{audience}/{space}', encounter('like', speaker, context=context, audience=audience, response_space=space))

    def row(*dimensions):
        return cases['/'.join(dimensions)]['output']

    for speaker, context, space in product(SPEAKERS, NORMAL, SPACES):
        private, public = (row(speaker, context, audience, space) for audience in AUDIENCES)
        a, b = (r['appraisal']['boundary_discomfort'] for r in (private, public))
        compare(f'audience/{speaker}/{context}/{space}', '公开比私下提高边界压力', b > a,
                {'boundary': [a, b], 'choice': [private['choice'], public['choice']]})
    for speaker, context, audience in product(SPEAKERS, NORMAL, AUDIENCES):
        offered, pressured = (row(speaker, context, audience, space) for space in SPACES)
        a, b = (r['appraisal']['boundary_discomfort'] for r in (offered, pressured))
        compare(f'space/{speaker}/{context}/{audience}', '施压比给空间提高边界压力', b > a,
                {'boundary': [a, b], 'choice': [offered['choice'], pressured['choice']]})
    for speaker, audience, space in product(SPEAKERS, AUDIENCES, SPACES):
        direct = row(speaker, 'direct', audience, space)
        playful = row(speaker, 'playful', audience, space)
        quoted = row(speaker, 'quoted', audience, space)
        interpretations = [r['interpretation']['hypothesis'] for r in (direct, playful, quoted)]
        compare(f'context/{speaker}/{audience}/{space}', '认真、玩笑、引用分别偏向三个读法', interpretations == ['sincere', 'playful', 'quoted'], interpretations)
    for context, audience, space in product(NORMAL, AUDIENCES, SPACES):
        lu, stranger = (row(speaker, context, audience, space) for speaker in SPEAKERS)
        a, b = (r['appraisal']['admiration_pleasure'] for r in (lu, stranger))
        compare(f'speaker/{context}/{audience}/{space}', '初始仰慕只对可信 Lu 贡献愉悦，同名人贡献为零', a > 0 and b == 0, [a, b])

    pressure_event = encounter('pressure', audience='public', response_space='pressured')
    history, pressure = step('history/owner_pressure', pressure_event)
    other_history, _ = step('history/namesake_pressure', {**pressure_event, 'person': 'namesake', 'relationship': 0, 'admiration': 0})
    repair_event = encounter('repair', signal='repair', text='刚才让你难受了，你可以慢慢想')
    _, same = step('history/same_speaker_repair', repair_event, 1800, history)
    _, other = step('history/other_speaker_repair', repair_event, 1800, other_history)
    _, fresh = step('history/only_repair', repair_event, 1800)
    compare('repair_same_mood', '同一人施压后，修复时仍有残余不适', same['feeling']['discomfort'] > fresh['feeling']['discomfort'], [fresh['feeling']['discomfort'], same['feeling']['discomfort']])
    compare('repair_other_negative_control', '没有澄清证据的另一人施压不会改变 Lu 的感受或行动评分', other['feeling'] == fresh['feeling'] and other['choices'] == fresh['choices'], [fresh['choice'], other['choice']])

    waiting = {}
    for delay in DELAYS:
        report = encounter('account', signal='clarification', meaning='quoted', clarifies='pressure', text='那句是我在念台词')
        revised_state, revised = step(f'time/clarified/{delay}', report, delay, history)
        wait = current_feeling(history, 'owner', delay)
        waiting[str(delay)] = wait
        compare(f'time/quote_vs_wait/{delay}', '同一时点，引用澄清比只等待减少愉悦，且保留原事件', revised['feeling']['pleasure'] < wait['pleasure'] and revised_state['events']['pressure'] == pressure, [wait['pleasure'], revised['feeling']['pleasure']])
    unauthorized_report = encounter('foreign-account', 'namesake', signal='clarification',
                                    clarifies='pressure', meaning='quoted', text='那句是我在念台词')
    try:
        _, foreign = apply_event(history, unauthorized_report, 1800)
        compare('clarification_wrong_speaker', '同名陌生人不能修订可信 Lu 的原话', False, foreign)
    except ValueError as error:
        compare('clarification_wrong_speaker', '同名陌生人不能修订可信 Lu 的原话', True, str(error))
    direct = row('owner', 'direct', 'private', 'offered')
    _, changed_text = step('negative_control/words_only', encounter('like', text='我并不喜欢你'))
    compare('text_only', '只改原话并保留同一结构化输入时，情感与选项分不变', changed_text['feeling'] == direct['feeling'] and changed_text['choices'] == direct['choices'], [direct['choice'], changed_text['choice']])

    old_path = ROOT / 'docs/verification/lu_relational_affect_20261124.json'
    old = json.loads(old_path.read_text(encoding='utf-8'))['cases']
    reproduced = {}
    for name in ('lu_direct', 'same_closeness_without_admiration', 'lu_public', 'lu_criticism'):
        case = old[name]
        _, recalculated = apply_event({}, case['input'], case['at'])
        reproduced[name] = {
            'archived': case['output']['feeling'], 'current': recalculated['feeling'],
            'feeling_match': recalculated['feeling'] == case['output']['feeling'],
            'choice_match': recalculated['choice'] == case['output']['choice'],
        }

    return {'receiver': card['character_name'], 'speaker_display_name': owner['display_name'],
            'speaker_identity_labels': {'owner': '可信 Lu', 'namesake': '同名普通联系人 Lu'},
            'owner_configuration': owner, 'comparisons': comparisons, 'cases': cases,
            'waiting_controls': waiting, 'prior_experiment_reproduction': reproduced}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    path = parser.parse_args().output
    path.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
