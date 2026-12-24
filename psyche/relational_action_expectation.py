"""Source-backed marginal effect of work timing on a real counterpart's task."""

import math
from statistics import median


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _matches(observation, relationship):
    return all(observation.get(key) == relationship.get(key) for key in (
        'peer_id', 'task_kind', 'commitment_active', 'released', 'urge_active',
    ))


def _timed_tail(observation, progress):
    """Use witnessed checkpoint intervals, without past waiting between turns."""
    phase = progress.get('phase')
    remaining_rows = None
    if phase == 'read_source':
        total = progress.get('total')
        if type(total) is not int:
            return None, 'current_row_count_not_yet_observed'
        if total != observation.get('row_count'):
            return None, 'different_row_count_before_read'
    if phase == 'process_row':
        total, cursor = progress.get('total'), progress.get('cursor')
        historical_total = observation.get('row_count')
        if not all(type(n) is int for n in (total, cursor, historical_total)) or not 0 <= cursor < total:
            return None, 'row_count_or_cursor_unobserved'
        remaining_rows = total - cursor
        if remaining_rows > historical_total:
            return None, 'current_remaining_rows_exceed_witness'
    steps = observation.get('checkpoint_seconds', ())
    if not isinstance(steps, (list, tuple)) or not all(isinstance(step, dict) for step in steps):
        return None, 'checkpoint_tape_missing'
    for index, step in enumerate(steps):
        if step.get('phase') != phase:
            continue
        if remaining_rows is not None:
            cursor = step.get('cursor_before')
            if type(cursor) is not int or observation['row_count'] - cursor != remaining_rows:
                continue
        durations = [item.get('duration_seconds') for item in steps[index:]]
        if durations and all(_number(cost) and cost >= 0. for cost in durations):
            return sum(durations), None
    return None, 'no_equivalent_measured_checkpoint_tail'


def _observation_kind(observation, now):
    unavailable, ready, used = (observation.get(key) for key in ('unavailable_at', 'ready_at', 'used_at'))
    wait_bound = observation.get('blocked_lower_bound_seconds')
    evidence = observation.get('evidence') or {}
    if (not _number(ready) or not _number(used) or not ready <= used <= now
            or not all(evidence.get(key) for key in ('ready', 'used'))):
        return 'incomplete_or_missing_effective_use'
    if (unavailable is None and not evidence.get('unavailable') and wait_bound in (None, 0.)
            and observation.get('first_observation_ready') is True):
        return 'first_observation_ready'
    if (_number(unavailable) and unavailable < ready and evidence.get('unavailable')
            and wait_bound == 0.):
        return 'unavailable_seen_wait_duration_unbounded'
    if (not _number(unavailable) or not unavailable < ready or not evidence.get('unavailable')
            or not _number(wait_bound) or not 0. < wait_bound <= ready-unavailable):
        return 'missing_or_inconsistent_wait_evidence'
    return 'bounded_wait_observed'


def predict(opportunities, *, relationship, progress, defer_seconds):
    """Compare readiness on this turn versus adding one measured scheduler wait."""
    relation = relationship or {}
    registered = bool(relation.get('registration_evidence_id'))
    now = relation.get('observed_at')
    waiting = relation.get('waiting_since')
    observed_wait = bool(relation.get('waiting_evidence_id') and _number(waiting) and _number(now) and waiting <= now)
    supported = (all(relation.get(key) for key in ('peer_id', 'task_kind', 'concern_id', 'concern_source_id'))
                 and _number(now)
                 and _number(defer_seconds) and defer_seconds > 0.)
    result = {'value': 0., 'reason': 'no_bound_current_concern', 'current': relation, 'history': [],
              'current_wait_observed': observed_wait, 'current_demand_registered': registered,
              'progress': {key: progress[key] for key in ('phase', 'cursor', 'total') if key in (progress or {})}}
    if not supported or not progress:
        return result
    if not observed_wait:
        # History supports a conditional forecast from this turn. It does
        # not turn a technically ready task into a claim about this peer now.
        waiting = now

    compatible = {}
    comparison = {False: {}, True: {}}
    exclusions = {}
    for observation in opportunities:
        if any(observation.get(key) != relation.get(key) for key in ('peer_id', 'task_kind')):
            continue
        order_id = observation.get('order_id')
        if not order_id or order_id == relation.get('order_id'):
            continue
        kind = _observation_kind(observation, now)
        tail, mismatch = _timed_tail(observation, progress)
        state_known = all(type(observation.get(key)) is bool for key in ('commitment_active', 'released', 'urge_active'))
        if kind not in ('bounded_wait_observed', 'first_observation_ready') or mismatch or not state_known:
            exclusions.setdefault(order_id, dict(order_id=order_id, kind=kind, timing=mismatch,
                                                 context_observed=state_known, evidence=observation.get('evidence')))
            continue
        if (observation['released'] == relation.get('released')
                and observation['urge_active'] == relation.get('urge_active')):
            comparison[observation['commitment_active']].setdefault(order_id, kind)
        compatible_context = (observation.get('urge_active') == relation.get('urge_active')
                              if registered else _matches(observation, relation))
        if compatible_context and (registered or not relation.get('released')):
            previous = compatible.get(order_id)
            if previous is None or (previous[2] == 'bounded_wait_observed' and kind == 'first_observation_ready'):
                compatible[order_id] = observation, tail, kind
    result['excluded_orders'] = list(exclusions.values())
    result['commitment_context_comparison'] = dict(
        active=sorted(comparison[True].items()), inactive=sorted(comparison[False].items()),
        has_comparable_observations_in_both=bool(comparison[True] and comparison[False]),
        interpretation='descriptive_context_comparison_only')

    if relation.get('released') and not registered:
        return {**result, 'reason': 'commitment_released'}
    if not compatible:
        return {**result, 'reason': 'no_completed_comparable_downstream_history'}

    tail_seconds = median(tail for _, tail, _ in compatible.values())
    ready_now = now + tail_seconds
    ready_deferred = ready_now + defer_seconds
    wait_already = now - waiting
    fractions = []
    for observation, tail, kind in compatible.values():
        unavailable, ready, used = (observation.get(key) for key in ('unavailable_at', 'ready_at', 'used_at'))
        # Only the interval where this change could replace observed waiting
        # contributes. The observed waiting window is not a reward for delivery.
        waited = kind == 'bounded_wait_observed'
        window = observation['blocked_lower_bound_seconds'] if waited else None
        overlap = max(0., min(window, ready_deferred - waiting) - min(window, ready_now - waiting)) if waited else 0.
        fraction = overlap / window if waited else 0.
        fractions.append(fraction)
        result['history'].append(dict(order_id=observation['order_id'], evidence=observation['evidence'],
                                      classification=kind, wait_lower_bound_seconds=window,
                                      unavailable_to_ready_seconds=ready-unavailable if waited else None,
                                      use_lag_seconds=used-ready,
                                      comparable_tail_seconds=tail, replaceable_wait_seconds=overlap,
                                      commitment_active=observation.get('commitment_active'),
                                      released=observation.get('released'), urge_active=observation.get('urge_active')))
    value = sum(fractions) / (1. + len(fractions))
    return {**result, 'value': value, 'reason': 'measured_wait_window_comparison',
            'ready_if_work_now_at': ready_now, 'ready_if_deferred_at': ready_deferred,
            'wait_already_seconds': wait_already, 'defer_seconds': defer_seconds,
            'independent_orders': len(fractions),
            'observed_wait_orders': sum(x['classification']=='bounded_wait_observed' for x in result['history']),
            'first_ready_orders': sum(x['classification']=='first_observation_ready' for x in result['history'])}
