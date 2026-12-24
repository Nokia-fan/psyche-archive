"""Separate the typed memory boundary from natural-language admission."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.blackbox_cognition import Subject


def run(directory, scenes, card):
    subject = Subject(directory, card=card)
    lookup = {}
    observations = []
    try:
        subject.k.prepare_session(subject.session)
        for index, (a, b) in enumerate([('收卷帘门', '外公教我收伞'), ('外公教我收伞', '卷帘门落下')]):
            entities = [lookup.get(name, {'id': symbol, 'name': name, 'kind': 'concept',
                        'new_instance': True}) for name, symbol in [('甲带', 'a'), ('乙带', 'b')]]
            subject.k.adopt(subject.session, f'scene-{index}', scenes[index], {
                'entities': entities, 'assertions': [
                    {'subject': entity['id'], 'predicate': 'content', 'value': value, 'quote': value,
                     'mode': 'reported', 'state_scope': 'current'} for entity, value in zip(entities, (a, b))]},
                f'controlled-reader-{index}')
            state = subject.k.state(subject.session)
            lookup = {e['name']: e for e in state['entities'].values() if e.get('name') in ('甲带', '乙带')}
            observations.append([(x['subject'], x['value'], x['status']) for x in state['assertions']
                                 if x['predicate'] == 'content'])
    finally:
        subject.close()
    reopened = Subject(directory, card=card)
    try:
        state = reopened.k.state(reopened.session)
        recalled = {}
        for name, entity in lookup.items():
            evidence = reopened.k.meaning.evidence(state, {'subject': entity['id'], 'predicate': 'memory',
                'recall': {'terms': [name], 'view': 'current', 'attributes': ['content']}, 'source_id': 'test-recall'})
            recalled[name] = [e.get('value') for e in evidence]
        return {'after_each_scene': observations, 'recalled_after_restart': recalled,
                'passed': recalled == {'甲带': ['外公教我收伞'], '乙带': ['卷帘门落下']} and
                          sum(status == 'superseded' for _, _, status in observations[-1]) == 2}
    finally:
        reopened.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    card = json.loads(Path('psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    scenes = json.loads(Path('docs/verification/recordings_trial/voice.json').read_text(encoding='utf8'))['inputs']
    with TemporaryDirectory() as tmp, patch('urllib.request.urlopen', side_effect=AssertionError('offline')):
        result = run(Path(tmp), scenes, card)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(int(not result['passed']))
