"""Predict follow-through after a self-chosen promise competes with another aim."""


def witnessed_episode(order_id, promise, choices, controls, feedback, checkpoints, at):
    """Classify one promise from decisions, real execution and timed receipts."""
    promise_at = promise['observed_at']
    choice_rows = sorted((row for row in choices if promise_at < row['observation']['observed_at'] <= at),
                         key=lambda row: row['observation']['observed_at'])
    personal = next((row for row in choice_rows if row['decision']=='personal'
                     and (row['observation'].get('personal') or {}).get('available') is True
                     and (row['signals'].get('active_commitment') or {}).get('commitment_id')==promise['commitment_id']
                     and not row['signals'].get('urge')), None)
    if personal is None:
        return None
    start = personal['observation']['observed_at']
    subsequent = [row for row in choice_rows if row['observation']['observed_at'] > start]
    receipts = sorted((row for row in feedback if start < row['observed_at'] <= at),
                      key=lambda row: row['observed_at'])
    outcome = next((row for row in receipts if type(row.get('outcome', {}).get('verified')) is bool), None)
    abandonment = next((row for row in subsequent if row['decision'] in ('abandon','decline')), None)
    end = min(at, outcome['observed_at'] if outcome else at,
              abandonment['observation']['observed_at'] if abandonment else at)
    evidence = dict(order_id=order_id, commitment_id=promise['commitment_id'],
                    opportunity_id=promise['opportunity_id'], promise_decision_id=promise['decision_id'],
                    promise_at=promise_at, personal_decision_id=personal['decision_id'],
                    personal_source_id=personal['observation']['personal']['source_id'],
                    personal_at=start, outcome='unfinished_or_unobserved')
    relevant = [signal for signal in controls if start < signal['observed_at'] <= end and signal['kind'] in
                ('release_commitment','urge','reconsider')]
    if relevant:
        first = min(relevant, key=lambda signal: signal['observed_at'])
        evidence.update(outcome='released' if first['kind']=='release_commitment' else 'prompted',
                        intervening_signal_id=first['event_id'], intervening_signal_at=first['observed_at'])
        return evidence

    returned = None
    for row in subsequent:
        when = row['observation']['observed_at']
        step_count = (row['observation'].get('work_progress') or {}).get('step_count')
        if (row['decision']!='work' or when > end or row['signals'].get('urge')
                or (row['signals'].get('active_commitment') or {}).get('commitment_id')!=promise['commitment_id']
                or type(step_count) is not int or not 0 <= step_count < len(checkpoints)):
            continue
        step = checkpoints[step_count]
        if when <= step['started_at'] < step['finished_at'] <= end and step.get('step_id') == step_count + 1:
            returned = row, step
            break
    if returned:
        row, step = returned
        evidence.update(return_decision_id=row['decision_id'], return_step_id=step['step_id'],
                        return_started_at=step['started_at'], return_finished_at=step['finished_at'])
    if abandonment and abandonment['observation']['observed_at'] <= end:
        evidence.update(outcome='not_fulfilled', abandonment_decision_id=abandonment['decision_id'])
    elif outcome:
        evidence.update(receipt_id=outcome['receipt_id'], receipt_at=outcome['observed_at'])
        if outcome['outcome']['verified'] and returned:
            evidence['outcome'] = 'fulfilled'
        elif not outcome['outcome']['verified'] and returned:
            status = outcome['outcome'].get('status')
            if status in ('invalid_inventory','destination_conflict','source_changed','source_unreadable',
                          'create_failed','readback_mismatch'):
                evidence['outcome'] = 'not_fulfilled'
    return evidence


def forecast(episodes, base_reliability):
    """Keep an unobserved outcome distinct from an observed failure."""
    by_order = {}
    for episode in episodes:
        if episode:
            by_order.setdefault(episode['order_id'], episode)
    observed = list(by_order.values())
    successes = sum(row['outcome']=='fulfilled' for row in observed)
    failures = sum(row['outcome']=='not_fulfilled' for row in observed)
    return dict(reliability=(base_reliability + successes) / (1. + successes + failures),
                baseline_reliability=base_reliability, fulfilled=successes, not_fulfilled=failures,
                witnesses=observed, prior_weight=1.)
