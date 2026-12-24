"""Run controlled Lu scenarios against the structured relationship kernel."""

import argparse
import json
from pathlib import Path

from psyche.relational_affect import apply_event


PROFILE = {'recognition': 0.50, 'closeness': 0.75, 'autonomy': 0.95, 'caution': 0.65}


def event(event_id='R1', **changes):
    return {
        'id': event_id, 'person': 'lu', 'relationship': 0.8, 'admiration': 0.78,
        'text': '我喜欢你', 'signal': 'approach', 'context': 'direct', 'profile': PROFILE,
        **changes,
    }


def run():
    cases = {}

    def step(name, encounter, at=0, parent=None):
        state, result = apply_event({} if parent is None else parent, encounter, at)
        cases[name] = {'input': encounter, 'at': at, 'output': result}
        return state, result

    _, approach = step('lu_direct', event())
    _, no_admiration = step('same_closeness_without_admiration', event(admiration=0))
    _, public = step('lu_public', event(context='public'))
    _, playful = step('lu_playful', event(context='playful'))
    _, criticism = step('lu_criticism', event(text='我觉得你这次没考虑周全', signal='criticism'))
    prior, ambiguous = step('lu_ambiguous', event(context='ambiguous'))
    quote_report = event('R2', text='那句是我在念台词', signal='clarification', clarifies='R1', meaning='quoted')
    repaired, revised = step('lu_quotes_after_30_minutes', quote_report, 1800, prior)
    comparisons = {
        'admiration_changes_appraisal_at_fixed_closeness': (
            approach['appraisal']['admiration_pleasure'] > no_admiration['appraisal']['admiration_pleasure']
        ),
        'public_raises_boundary_pressure': public['appraisal']['boundary_discomfort'] > approach['appraisal']['boundary_discomfort'],
        'playful_preserves_alternative_meanings': playful['interpretation']['hypothesis'] == 'playful',
        'criticism_can_be_unpleasant': criticism['feeling']['discomfort'] > criticism['feeling']['pleasure'],
        'criticism_or_public_or_playful_selects_boundary': any(row['choice'] == 'set_boundary' for row in (public, playful, criticism)),
        'reported_quote_revises_reading_without_erasing_event': (
            revised['interpretation']['hypothesis'] == 'quoted' and repaired['events']['R1'] == ambiguous
        ),
        'affection_remains_tentative_before_clarification': max(approach['interpretation']['possibilities'].values()) < 1,
    }
    return {'comparisons': comparisons, 'cases': cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    output = parser.parse_args().output
    output.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
