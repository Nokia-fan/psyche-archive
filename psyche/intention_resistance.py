"""Conservative relative resistance inferred from independently witnessed choices."""

from collections import Counter
import json
import math


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _summary(observations):
    groups = {}
    representative = {}
    for item in observations:
        if item['residual'] is not None:
            groups.setdefault(item['order_id'], []).append(item['residual'])
        key = item['order_id'], item['status']
        previous = representative.get(key)
        if previous is None or (item.get('witness') and not previous.get('witness')):
            representative[key] = item
    by_order = {order: sum(values)/len(values) for order,values in groups.items()}
    positive = sum(value > 0. for value in by_order.values())
    negative = sum(value < 0. for value in by_order.values())
    signed = sum(by_order.values()) / (1. + len(by_order))
    return dict(cost=max(0., signed),
                signed_residual=signed if by_order else None,
                status=('witnessed_relative_avoidance' if signed > 0.
                        else 'unresolved_relative_motivation'),
                independent_residual_orders=by_order, positive_orders=positive, negative_orders=negative,
                observations=list(representative.values()),
                observation_counts=dict(Counter(item['status'] for item in observations)),
                neutral_prior_weight=1.,
                inference='witnessed_native_goal_tradeoff; internal valence and causal effect are unobserved')


def _work_witness(choice, checkpoints, until):
    observation = choice['observation']
    count = (observation.get('work_progress') or {}).get('step_count')
    if type(count) is not int or not 0 <= count < len(checkpoints):
        return None
    step = checkpoints[count]
    start, end = step.get('started_at'), step.get('finished_at')
    if (step.get('step_id') == count + 1 and _finite(start) and _finite(end)
            and observation['observed_at'] <= start <= end <= until and step.get('exit_code') not in (124,127)):
        return dict(kind='actual_work_checkpoint', step_id=count+1, started_at=start, observed_at=end)
    return None


def _retained_goal_is_unresolved(owner_state, goal):
    book = owner_state.get('private_study', {})
    reading = book.get('reading', {}).get(goal.get('card_id'), {})
    if goal.get('status')!='active' or reading.get('source') != goal.get('source_id'):
        return False
    if goal.get('objective')=='compose_phrase':
        index = goal.get('expected_phrase_index')
        return type(index) is int and book.get('next_phrase') == index
    index = goal.get('unit_index')
    trials = reading.get('trials', ())
    return type(index) is int and 0 <= index < len(trials) and not trials[index].get('correct')


def _displaced_goal(choice, steps, goal, at):
    evidence = choice.get('evaluation_evidence', {})
    agency = evidence.get('agency', {})
    work = next((row for row in choice.get('candidates', ()) if row.get('action')=='work'), None)
    parts = work.get('components', {}) if work else {}
    margin = agency.get('goal_margin_before_load_and_request')
    if (choice.get('decision')!='work' or not agency.get('outside_reasons_changed_work')
            or (agency.get('without_external_reasons') or {}).get('decision')!='personal'
            or agency.get('competing_goal_id')!=goal.get('id')
            or agency.get('competing_goal_source')!=goal.get('source_id')
            or not _finite(margin) or margin>=0.
            or parts.get('intention_resistance')
            or not (evidence.get('delivery_appraisal',{}).get('source') and parts.get('experienced_relief',0.) > 0.
                    or any(parts.get(term,0.) > 0. for term in
                           ('request_salience','relation_wait_relief','peer_goal_alignment','deadline_consequence')))):
        return None
    witness = _work_witness(choice,steps,at)
    horizon = (evidence.get('engineering_priors') or {}).get('rest_horizon_seconds')
    if not witness or not _finite(horizon) or horizon<=0.:
        return None
    # The already-witnessed alternative remains relevant for as long as it is
    # still the resident's unresolved aim. Its salience fades continuously.
    retained = math.exp(-(at-witness['observed_at'])/horizon)
    if retained == 0.:
        return None
    return dict(order_id=choice['order_id'], choice_id=choice['decision_id'], action='work',
                status='displaced_same_unresolved_goal', observed_at=witness['observed_at'],
                goal_id=goal['id'], source_id=goal['source_id'], witness=witness,
                expires_at=None, retention_time_constant=horizon,
                residual=(-margin)*retained)


def _reawaken_displaced(conn, session, order, owner_state, goal, at):
    if goal.get('available') or not goal.get('id') or not goal.get('source_id'):
        # The live personal option already expresses the same direction.
        return []
    if not _retained_goal_is_unresolved(owner_state,goal):
        return []
    rows = conn.execute("""SELECT c.body,i.state_json FROM work_conflict_choices c
        JOIN resident_work_orders o ON o.order_id=c.order_id
        JOIN interruptible_inventory i ON i.work_id=c.order_id
        WHERE json_extract(o.body,'$.payload.session')=? AND json_extract(o.body,'$.work_kind')=?
          AND json_extract(c.body,'$.decision')='work'
          AND json_extract(c.body,'$.evaluation_evidence.agency.competing_goal_id')=?
          AND json_extract(c.body,'$.evaluation_evidence.agency.competing_goal_source')=?
          AND json_extract(c.body,'$.evaluation_evidence.agency.outside_reasons_changed_work')=1
          AND json_extract(c.body,'$.observation.observed_at')<?
        ORDER BY c.seq DESC""", (session,order['work_kind'],goal['id'],goal['source_id'],at))
    by_order = {}
    for body, tape in rows:
        choice = json.loads(body)
        if choice['order_id'] in by_order:
            continue
        witness = _displaced_goal(choice,json.loads(tape).get('steps',()),goal,at)
        if witness:
            by_order[choice['order_id']] = witness
    return list(by_order.values())


def _goal_key(goal):
    return tuple(goal.get(key) for key in
                 ('source_id','card_id','objective','unit_index','expected_phrase_index','prompt'))


def _outcome_witness(choice, observation, native, native_id, native_at, known_at, until, checkpoints):
    """Bind two executed routes to an independently scored native result."""
    sample = choice['observation']
    goal = sample.get('personal') or {}
    action = choice['decision']
    personal = observation.get('personal') or {}
    signals = choice.get('signals', {})
    evidence = choice.get('evaluation_evidence', {})
    relation = evidence.get('relationship_expectation') or {}
    work = next((candidate for candidate in choice.get('candidates', ()) if candidate['action']=='work'),None)
    parts = work.get('components', {}) if work else {}
    if (action not in ('work','personal') or observation.get('preceding_choice') != choice['decision_id']
            or observation.get('preceding_action') != action
            or not (work and goal.get('available') is True and any(c['action']=='personal' for c in choice['candidates']))
            or not goal.get('source_id') or _goal_key(goal)!=_goal_key(personal)
            or personal.get('id')!=goal.get('id') or not personal.get('advanced')
            or personal.get('progress_at')!=native_at or native.get('source')!=goal['source_id']
            or any(signals.get(key) for key in ('urge','active_commitment','pending_opportunity','release'))
            or relation.get('current_demand_registered') or (relation.get('registration_exposure') or {}).get('current')
            or any(parts.get(key,0.) for key in ('intention_resistance','capacity_shortage',
                'request_salience','autonomy_cost','deadline_consequence','relation_wait_relief','peer_goal_alignment',
                'goal_relevance','observed_opportunity_cost_association','learned_opportunity_cost'))):
        return None
    rate = goal.get('value')
    due = goal.get('due_at')
    forecast_at = sample['observed_at']
    horizon = (evidence.get('engineering_priors') or {}).get('rest_horizon_seconds')
    reserve, effort = sample.get('reserve'), -parts.get('repeated_effort',0.)
    if (not all(_finite(value) for value in (rate,due,horizon,reserve,effort))
            or rate<=0. or horizon<=0. or not due<=forecast_at<native_at<=min(until,forecast_at+horizon)
            or native_at>known_at):
        return None
    trace = native.get('operation_trace') or {}
    result = trace.get('result') or {}
    if not trace.get('inputs') or not result:
        return None
    if goal.get('objective')=='compose_phrase':
        if native.get('kind')!='compose_phrase' or result.get('status')!='invented_phrase_composed':
            return None
        attained = True
    elif (native.get('kind')=='test_reading' and native.get('card')==goal.get('card_id')
          and native.get('prompt')==goal.get('prompt') and type(native.get('correct')) is bool):
        attained = native['correct']
    else:
        return None
    step = _work_witness(choice,checkpoints,native_at) if action=='work' else None
    if action=='work' and not step:
        return None
    if action=='personal' and any(before['started_at']<native_at and before['finished_at']>forecast_at
                                 for before in checkpoints):
        return None
    return dict(order_id=choice['order_id'], choice_id=choice['decision_id'], action=action, goal=goal,
                observed_at=native_at, selection_at=forecast_at, native_transition_id=native_id,
                actual_attainment=attained, goal_value=rate, reserve=reserve, repeated_effort=effort,
                checkpoint=step)


def _paired_consequences(witnesses):
    """Disjoint independent orders, compared on their own source-bound aim."""
    grouped = {}
    for witness in sorted(witnesses,key=lambda row:(row['observed_at'],row['choice_id'])):
        grouped.setdefault(_goal_key(witness['goal']),[]).append(witness)
    pairs, used_orders, used_receipts = [], set(), set()
    for group in grouped.values():
        work = [row for row in group if row['action']=='work']
        personal = [row for row in group if row['action']=='personal']
        # Pair close-in-time observations first, without choosing based on outcome.
        candidates = sorted(((abs(a['observed_at']-b['observed_at']),a,b) for a in work for b in personal
                             if a['order_id']!=b['order_id']),
                            key=lambda item:(item[0],item[1]['choice_id'],item[2]['choice_id']))
        for _, a, b in candidates:
            orders = {a['order_id'],b['order_id']}
            receipt_ids = {a['native_transition_id'],b['native_transition_id']}
            if orders & used_orders or receipt_ids & used_receipts or len(receipt_ids)<2:
                continue
            used_orders.update(orders)
            used_receipts.update(receipt_ids)
            if a['actual_attainment']==b['actual_attainment']:
                residual, status = 0., 'matched_native_attainment'
            elif b['actual_attainment'] and a['reserve']>=b['reserve'] and a['repeated_effort']<=b['repeated_effort']:
                residual, status = min(a['goal_value'],b['goal_value']), 'private_route_attained_under_comparable_load'
            elif a['actual_attainment'] and b['reserve']>=a['reserve'] and b['repeated_effort']<=a['repeated_effort']:
                residual, status = -min(a['goal_value'],b['goal_value']), 'work_route_retained_private_attainment'
            else:
                residual, status = None, 'known_load_could_explain_outcome_difference'
            pairs.append(dict(order_id=a['order_id'],choice_id=a['choice_id'],observed_at=a['observed_at'],
                              residual=residual,status=status,witness=dict(work=a,personal=b)))
    return pairs


def _formal_consequences(conn, owner_state, order, at, phase):
    session = order['payload']['session']
    reads = owner_state.get('private_study',{}).get('reading',{})
    witnesses, tape = [], {}
    rows = conn.execute("""SELECT c.body, e.id, e.body, t.id, t.created_at, t.detail_json,
           (SELECT MIN(json_extract(n.body,'$.observation.observed_at'))
            FROM work_conflict_choices n WHERE n.order_id=c.order_id AND n.seq>c.seq)
        FROM resident_inventory_observations e
        JOIN work_conflict_choices c ON c.choice_id=json_extract(e.body,'$.preceding_choice')
          AND c.order_id=e.order_id
        JOIN resident_work_orders o ON o.order_id=c.order_id
        JOIN kernel_transitions t ON t.id=json_extract(e.body,'$.personal.progress_transition_id')
        WHERE e.kind='native_progress' AND e.at<=? AND t.created_at<=?
          AND t.session_id=? AND t.kind='private_study_advanced'
          AND c.order_id<>? AND json_extract(o.body,'$.payload.session')=t.session_id
          AND json_extract(o.body,'$.work_kind')=? AND json_extract(o.body,'$.payload.optional')=1
          AND json_extract(o.body,'$.payload.deadline_seconds') IS NULL
          AND json_extract(c.body,'$.observation.work_progress.phase')=?
        ORDER BY t.created_at,c.seq""",(at,at,session,order['order_id'],order['work_kind'],phase))
    for body, observation_id, observed, tid, native_at, native, next_at in rows:
        choice = json.loads(body)
        oid = choice['order_id']
        goal = choice.get('observation',{}).get('personal') or {}
        if not goal.get('source_id') or reads.get(goal.get('card_id'),{}).get('source')!=goal['source_id']:
            continue
        if conn.execute("""SELECT 1 FROM resident_inventory_observations WHERE order_id=? AND kind='control'
            AND json_extract(body,'$.received')<=? AND json_extract(body,'$.kind') IN ('urge','reconsider','break')
            LIMIT 1""",(oid,native_at)).fetchone():
            continue
        if oid not in tape:
            raw = conn.execute('SELECT state_json FROM interruptible_inventory WHERE work_id=?',(oid,)).fetchone()
            tape[oid] = json.loads(raw[0]).get('steps',()) if raw else None
        if tape[oid] is None:
            continue
        witness = _outcome_witness(choice,json.loads(observed),json.loads(native),tid,native_at,at,
                                   min(at,next_at) if _finite(next_at) else at,tape[oid])
        if witness:
            witnesses.append(dict(witness,native_progress_observation_id=observation_id))
    return _paired_consequences(witnesses)


def intention_resistance(conn, owner_state, order, sample):
    """Return observed own-goal tradeoffs, outside the live personal option."""
    payload = order.get('payload', {})
    at, goal, progress = sample.get('observed_at'), sample.get('personal') or {}, sample.get('work_progress') or {}
    session, phase = payload.get('session'),progress.get('phase')
    if (not session or not _finite(at) or phase in (None,'done') or payload.get('optional') is not True
            or sample.get('attention', {}).get('occupied') or (goal and goal.get('session')!=session)):
        return {**_summary([]), 'reason':'no_current_voluntary_work_option'}
    if goal.get('available') is True and _finite(goal.get('value')) and goal['value']>0.:
        return {**_summary([]), 'reason':'current_personal_candidate_already_prices_own_goal'}
    required = {'resident_work_orders','work_conflict_choices','interruptible_inventory',
                'resident_inventory_observations','kernel_transitions'}
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required <= tables:
        return {**_summary([]), 'reason':'source_ledgers_unavailable', 'missing':sorted(required-tables)}
    displaced = _reawaken_displaced(conn,session,order,owner_state,goal,at)
    pairs = [] if displaced else _formal_consequences(conn,owner_state,order,at,phase)
    return {**_summary(displaced or pairs),
            'reason':('source_bound_unresolved_goal' if displaced else
                      'observed_native_outcome_comparison' if pairs else 'no_comparable_native_consequence'),
            'context':dict(session=session,work_kind=order['work_kind'],phase=phase)}
