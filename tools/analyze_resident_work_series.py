"""Describe one resident's work series from trials.jsonl and offers.jsonl."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean, median
import sys


PHASES = ('normal', 'urgent', 'tight')
TIMINGS = {
    'queue': ('sent_at', 'started'),
    'work': ('started', 'ended'),
    'turnaround': ('sent_at', 'ended'),
    'read': ('started', 'read_ended'),
    'content_model': ('read_ended', 'model_ended'),
    'after_model': ('model_ended', 'ended'),
}
METRICS = (*TIMINGS, 'other_work')


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def timestamp(value):
    if finite(value):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.utcoffset() is not None:
                return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def duration(start, end):
    if start is not None and end is not None and end >= start:
        return end - start
    return None


def read_rows(path, key_field, valid_key):
    rows, rejected, ambiguous = {}, [], set()
    try:
        stream = path.open(encoding='utf-8-sig')
    except FileNotFoundError:
        return [], {'missing_file': True, 'rejected_lines': []}
    with stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                rejected.append({'line': number, 'reason': 'invalid_json'})
                continue
            if not isinstance(row, dict):
                rejected.append({'line': number, 'reason': 'expected_object'})
                continue
            phase, block, key = (row.get(field) for field in ('phase', 'block', key_field))
            if phase not in PHASES or type(block) is not int or block < 1 or not valid_key(key):
                rejected.append({'line': number, 'reason': 'invalid_identity'})
                continue
            identity = (phase, block, key)
            if identity in rows or identity in ambiguous:
                old = rows.pop(identity, None)
                if old is not None:
                    rejected.append({'line': old[0], 'reason': 'duplicate_identity'})
                ambiguous.add(identity)
                rejected.append({'line': number, 'reason': 'duplicate_identity'})
                continue
            rows[identity] = (number, row)
    return [row for _, row in rows.values()], {
        'missing_file': False,
        'rejected_lines': sorted(rejected, key=lambda issue: issue['line']),
    }


def metrics(row):
    times = {key: timestamp(row.get(key)) for pair in TIMINGS.values() for key in pair}
    values = {key: duration(times[start], times[end]) for key, (start, end) in TIMINGS.items()}
    read, model, after = (values[key] for key in ('read', 'content_model', 'after_model'))
    values['other_work'] = read + after if None not in (read, model, after) else None
    return values


def distribution(samples):
    values = [value for value in samples if value is not None]
    return {
        'n': len(values), 'missing': len(samples) - len(values),
        'mean': mean(values) if values else None,
        'median': median(values) if values else None,
        'min': min(values) if values else None,
        'max': max(values) if values else None,
    }


def flags(values):
    return {'yes': values.count(True), 'no': values.count(False), 'unknown': values.count(None)}


def boolean(value):
    return value if type(value) is bool else None


def label(value):
    return value if isinstance(value, str) and value else '(missing or invalid)'


def trial_summary(rows):
    deadlines = Counter()
    for row in rows:
        deadline = row.get('deadline_seconds')
        turnaround = row['seconds']['turnaround']
        if deadline is None:
            deadlines['not_specified'] += 1
        elif not finite(deadline) or deadline <= 0:
            deadlines['invalid_deadline'] += 1
        elif turnaround is None:
            deadlines['unknown_timing'] += 1
        else:
            deadlines['on_time' if turnaround <= deadline else 'late'] += 1
    return {
        'trials': len(rows),
        'passed': flags([boolean(row.get('passed')) for row in rows]),
        'status': dict(Counter(label(row.get('status')) for row in rows)),
        'deadline': dict(deadlines),
        'seconds': {
            name: distribution([row['seconds'][name] for row in rows])
            for name in METRICS
        },
    }


def offer_summary(rows):
    counts = []
    for row in rows:
        expressions = row.get('expressions')
        counts.append(len(expressions) if isinstance(expressions, list) and all(
            isinstance(expression, str) for expression in expressions
        ) else None)
    return {
        'offers': len(rows),
        'integrated': flags([boolean(row.get('integrated')) for row in rows]),
        'classification': dict(Counter(label(row.get('classification')) for row in rows)),
        'expressed': flags([count > 0 if count is not None else None for count in counts]),
        'expressions_per_offer': distribution(counts),
        'latency_seconds': distribution([
            row['latency'] if finite(row.get('latency')) and row['latency'] >= 0 else None
            for row in rows
        ]),
    }


def compare_rounds(blocks, block_phases, round_count):
    comparisons = []
    for baseline, condition in combinations(PHASES, 2):
        per_round = []
        for number in range(1, round_count + 1):
            block_ids = range(3 * number - 2, 3 * number + 1)
            if any(len(block_phases[block]) != 1 for block in block_ids):
                continue
            by_phase = {next(iter(block_phases[block])): block for block in block_ids}
            if set(by_phase) != set(PHASES):
                continue
            left = blocks[by_phase[baseline]]
            right = blocks[by_phase[condition]]
            common = sorted(left.keys() & right.keys())
            differences = {name: [] for name in METRICS}
            for index in common:
                for name in METRICS:
                    x, y = left[index]['seconds'][name], right[index]['seconds'][name]
                    differences[name].append(y - x if x is not None and y is not None else None)
            per_round.append({
                'round': number, 'baseline_block': by_phase[baseline], 'condition_block': by_phase[condition],
                'matched_indexes': common,
                'baseline_only_indexes': sorted(left.keys() - right.keys()),
                'condition_only_indexes': sorted(right.keys() - left.keys()),
                'seconds': {name: distribution(differences[name]) for name in METRICS},
            })
        comparisons.append({
            'baseline': baseline, 'condition': condition,
            'rounds': per_round,
            'seconds_across_round_means': {
                name: distribution([row['seconds'][name]['mean'] for row in per_round])
                for name in METRICS
            },
        })
    return comparisons


def planned_schedule(directory):
    try:
        with (directory / 'protocol.json').open(encoding='utf-8-sig') as stream:
            protocol = json.load(stream)
    except FileNotFoundError:
        return [], None, 'missing'
    except ValueError:
        return [], None, 'invalid_json'
    if not isinstance(protocol, dict):
        return [], None, 'invalid_schedule'
    phases, count = protocol.get('phases'), protocol.get('count')
    if not (isinstance(phases, list) and phases and all(phase in PHASES for phase in phases)
            and type(count) is int and count > 0):
        return [], None, 'invalid_schedule'
    return phases, count, 'loaded'


def analyze(directory, expected_blocks=None, trials_per_block=None):
    plan_phases, plan_count, protocol_status = planned_schedule(directory)
    expected_blocks = expected_blocks or len(plan_phases) or None
    trials_per_block = trials_per_block or plan_count
    trials, trial_input = read_rows(directory / 'trials.jsonl', 'index', lambda x: type(x) is int and x >= 0)
    offers, offer_input = read_rows(directory / 'offers.jsonl', 'request_id', lambda x: isinstance(x, str) and bool(x))
    for row in trials:
        row['seconds'] = metrics(row)
    trials_by_block = defaultdict(list)
    offers_by_block = defaultdict(list)
    block_phases = defaultdict(set)
    for rows, grouped in ((trials, trials_by_block), (offers, offers_by_block)):
        for row in rows:
            grouped[row['block']].append(row)
            block_phases[row['block']].add(row['phase'])
    max_block = max(max(block_phases, default=0), expected_blocks or 0)
    round_count = (max_block + 2) // 3
    inferred_count = max((row['index'] + 1 for row in trials), default=0)
    index_count = trials_per_block or inferred_count
    expected_indexes = set(range(index_count))
    blocks = []
    paired_trials = {}
    for block in range(1, max_block + 1):
        phases = sorted(block_phases[block])
        rows = trials_by_block[block]
        indexes = {row['index'] for row in rows}
        paired_trials[block] = {row['index']: row for row in rows}
        blocks.append({
            'block': block, 'round': (block - 1) // 3 + 1, 'phases': phases,
            'planned_phase': plan_phases[block - 1] if block <= len(plan_phases) else None,
            'missing_indexes': sorted(expected_indexes - indexes),
            'unexpected_indexes': sorted(indexes - expected_indexes),
            'trials': trial_summary(rows), 'offers': offer_summary(offers_by_block[block]),
        })
    phase_data = {}
    split = round_count // 2
    for phase in PHASES:
        phase_trials = [row for row in trials if row['phase'] == phase]
        phase_offers = [row for row in offers if row['phase'] == phase]
        phase_data[phase] = {
            'trials': trial_summary(phase_trials), 'offers': offer_summary(phase_offers),
            'early': {
                'trials': trial_summary([row for row in phase_trials if (row['block'] - 1) // 3 < split]),
                'offers': offer_summary([row for row in phase_offers if (row['block'] - 1) // 3 < split]),
            },
            'late': {
                'trials': trial_summary([row for row in phase_trials if (row['block'] - 1) // 3 >= split]),
                'offers': offer_summary([row for row in phase_offers if (row['block'] - 1) // 3 >= split]),
            },
            'first_indexes': trial_summary([row for row in phase_trials if row['index'] < index_count // 2]),
            'last_indexes': trial_summary([row for row in phase_trials if index_count // 2 <= row['index'] < index_count]),
        }
    incomplete_rounds = []
    for number in range(1, round_count + 1):
        phase_sets = [sorted(block_phases[block]) for block in range(3 * number - 2, 3 * number + 1)]
        if sorted(phase_sets) != [[phase] for phase in sorted(PHASES)]:
            incomplete_rounds.append({'round': number, 'block_phases': phase_sets})
    return {
        'method': {
            'scope': 'Descriptive measurements for one resident; trials and rounds are repeated observations.',
            'pairing': 'Same index across phase blocks within each complete balanced round. Differences are condition minus baseline. Each available round mean receives equal weight.',
            'timing': 'Seconds. Content model: model_ended minus read_ended. Other work: read plus after_model. Deadline uses turnaround from sent_at.',
            'segments': 'Early and late split the scheduled rounds at floor(round_count / 2). First and last indexes split the scheduled positions in each block at floor(trials_per_block / 2).',
            'expected_blocks': expected_blocks, 'trials_per_block': trials_per_block,
            'inferred_trials_per_block': inferred_count if trials_per_block is None else None,
        },
        'input': {'trials': trial_input, 'offers': offer_input, 'protocol': protocol_status},
        'missing': {
            'blocks_without_trials': [row['block'] for row in blocks if not row['trials']['trials']],
            'blocks_without_offers': [row['block'] for row in blocks if not row['offers']['offers']],
            'blocks_with_phase_mismatch': [row['block'] for row in blocks if row['phases']
                                           and row['planned_phase'] is not None
                                           and row['phases'] != [row['planned_phase']]],
            'incomplete_or_unbalanced_rounds': incomplete_rounds,
        },
        'phases': phase_data,
        'blocks': blocks,
        'within_round_comparisons': compare_rounds(paired_trials, block_phases, round_count),
    }


def positive_integer(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('expected a positive integer')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment_dir', type=Path)
    parser.add_argument('--expected-blocks', type=positive_integer)
    parser.add_argument('--trials-per-block', type=positive_integer)
    args = parser.parse_args()
    if not args.experiment_dir.is_dir():
        parser.error('experiment_dir must be an existing directory')
    report = analyze(args.experiment_dir, args.expected_blocks, args.trials_per_block)
    json.dump(report, sys.stdout, indent=2, allow_nan=False)
    print()


if __name__ == '__main__':
    main()
