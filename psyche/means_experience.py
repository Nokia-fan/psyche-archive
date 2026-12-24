"""Source-linked consequences of actually using, or going without, a method."""

from copy import deepcopy
import math


SOURCE_BOUND_RECALL = 'source_bound_recall_with_excerpt'
RECALL_EXCERPT = 'recall_excerpt'
SORT_AND_VERIFY_OWNED_TEXT = 'sort_and_verify_owned_text'
DELIVER_REQUESTED_ARTIFACT = 'deliver_requested_artifact'


def recall_pressure(record, index):
    """Pressure of an unresolved reading represented by its actual trials."""
    unresolved = sum(not trial['correct'] for trial in record['trials'])
    misses = record['trials'][index].get('misses', 0)
    return dict(unresolved=unresolved, misses=misses,
                pressure=1. - 1. / (1. + unresolved + misses))


def record_usage(state, *, method, goal_kind, receipt, used, advanced,
                 attributable=False, opportunity=True, source_group=None, application=None):
    """Record an independent native outcome once; receipt identity survives replay."""
    if not isinstance(receipt, dict):
        raise ValueError('expected an independent native receipt')
    identifier = receipt.get('id') or receipt.get('receipt_id')
    if not all(isinstance(value, str) and value.strip() for value in (identifier, method, goal_kind)):
        raise ValueError('expected receipt, method and goal identifiers')
    if (type(used) is not bool or (advanced is not None and type(advanced) is not bool)
            or type(attributable) is not bool or type(opportunity) is not bool):
        raise ValueError('invalid method outcome')
    if attributable and (not used or not advanced or not opportunity):
        raise ValueError('an attributed advance requires a used method and an observed consequence')
    for value in (source_group, application):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError('invalid method evidence group')
    item = dict(method=method, goal_kind=goal_kind, receipt=deepcopy(receipt), used=used,
                advanced=advanced, attributable=attributable, opportunity=opportunity,
                source_group=source_group, application=application)
    ledger = state.setdefault('means_experience', {})
    previous = ledger.get(identifier)
    if previous is not None:
        if previous != item:
            raise ValueError('native receipt already identifies a different method outcome')
        return False
    ledger[identifier] = item
    return True


def _attainment(used):
    groups = []
    for source_group, rows in used.items():
        observed = {row['advanced'] for row in rows if row['advanced'] is not None}
        outcome = ('achieved' if observed == {True} else 'failed' if observed == {False}
                   else 'conflicting' if observed else 'unknown')
        receipts = [row['receipt'] for row in rows]
        observation_times = [r.get('at', r.get('observed_at')) for r in receipts]
        groups.append(dict(
            source_group=source_group, outcome=outcome,
            receipt_ids=[r.get('id') or r.get('receipt_id') for r in receipts],
            evidence=[{key: r[key] for key in ('id', 'receipt_id', 'work_receipt_id', 'source_id',
                                              'order_id', 'at', 'observed_at') if key in r} for r in receipts],
            observed_at=max((at for at in observation_times if type(at) in (int, float)
                             and math.isfinite(at)), default=None),
        ))
    achieved = sum(group['outcome'] == 'achieved' for group in groups)
    failed = sum(group['outcome'] == 'failed' for group in groups)
    return dict(
        value=(achieved + 1.) / (achieved + failed + 2.),
        observed_rate=achieved / (achieved + failed) if achieved + failed else None,
        attempted_groups=len(groups), achieved=achieved, failed=failed,
        unknown=sum(group['outcome'] == 'unknown' for group in groups),
        conflicting=sum(group['outcome'] == 'conflicting' for group in groups),
        attempt_receipts=sum(len(rows) for rows in used.values()),
        unknown_attempts=sum(row['advanced'] is None for rows in used.values() for row in rows),
        has_observed_outcomes=bool(achieved + failed), groups=groups,
        prior={'achieved': 1., 'failed': 1.},
    )


def _paired_advances(used, baseline):
    comparisons = []
    for group in used:
        if group not in baseline:
            continue
        use_receipts = {row['receipt'].get('id') or row['receipt'].get('receipt_id'): row for row in used[group]}
        pairs = []
        for control in baseline[group]:
            receipt = control['receipt']
            use_id = receipt.get('paired_receipt_id')
            attempt = use_receipts.get(use_id)
            if not attempt:
                continue
            gain = None
            if attempt['advanced'] is not None and control['advanced'] is not None:
                gain = int(attempt['advanced'] and attempt['attributable'] and not control['advanced'])
            pairs.append(dict(use_receipt_id=use_id, baseline_receipt_id=receipt.get('id') or receipt.get('receipt_id'),
                              gain=gain))
        if pairs:
            gains = [pair['gain'] for pair in pairs]
            comparisons.append(dict(source_group=group, receipts=pairs,
                                    gain=min(gains) if None not in gains else None))
    return comparisons


def forecast(state, method, goal_kind):
    """Estimate observed attainment and separately bound attributed improvement."""
    comparable = [row for row in state.get('means_experience', {}).values()
                  if row.get('method') == method and row.get('goal_kind') == goal_kind]
    eligible = [row for row in comparable if row.get('opportunity') is True]
    # Several trials from the same application and source retain their receipts,
    # but do not become independent copies of the same evidence.
    used, baseline = {}, {}
    for row in eligible:
        receipt = row['receipt']
        identity = receipt.get('id') or receipt.get('receipt_id')
        group = row.get('source_group') or identity
        (used if row['used'] else baseline).setdefault(group, []).append(row)

    credited = sum(all(row['advanced'] is True and row['attributable'] for row in rows)
                   for rows in used.values())
    possible_baseline_advances = sum(any(row['advanced'] is not False for row in rows)
                                     for rows in baseline.values())
    used_floor = credited / len(used) if used else None
    baseline_ceiling = possible_baseline_advances / len(baseline) if baseline else None
    comparisons = _paired_advances(used, baseline)
    observed_advances = [pair['gain'] for pair in comparisons if pair['gain'] is not None]
    lower_bound = sum(observed_advances) / len(observed_advances) if observed_advances else None
    value = sum(observed_advances) / (1. + len(comparisons))
    return dict(
        method=method, goal_kind=goal_kind, value=value,
        used_attempts=sum(row['used'] for row in eligible),
        attributed_advances=sum(row['used'] and row['attributable'] for row in eligible),
        baseline_attempts=sum(not row['used'] for row in eligible),
        unknown_outcomes=sum(row['advanced'] is None for row in eligible),
        unattributed_advances=sum(row['used'] and row['advanced'] is True and not row['attributable']
                                  for row in eligible),
        independent_used_groups=len(used), independent_baseline_groups=len(baseline),
        paired_groups=len(comparisons), measured_paired_groups=len(observed_advances),
        comparisons=comparisons,
        attributed_use_floor=used_floor, unaided_advancement_ceiling=baseline_ceiling,
        conservative_difference=lower_bound, receipts=[deepcopy(row) for row in eligible],
        attainment=_attainment(used),
        non_opportunity_receipts=[deepcopy(row) for row in comparable if row.get('opportunity') is not True],
    )
