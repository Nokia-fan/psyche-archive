"""Estimate the resident's sourced orientation toward an authenticated work peer.

Alignment describes compatibility with an established goal of the resident.
It is distinct from estimated waiting time, delivery reliability and rank.
"""
import json
import math

from psyche.local_cognitive_kernel import key
from psyche.resident_dependent_work import EXPERIMENT_ACTOR, EXPERIMENT_OFFER, EXPERIMENT_USE, actor_binding


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _anchor(conn, state, order, at):
    payload = order.get('payload', {})
    session = payload.get('session')
    if not isinstance(session, str) or not session:
        return None, 'missing_session'
    experimental = payload.get('actor_id') == EXPERIMENT_ACTOR
    actor, source = actor_binding(conn, session, experimental=experimental)
    offered = payload.get('actor_source')
    if actor is None or actor != payload.get('actor_id') or offered != source:
        return None, 'no_authenticated_peer_binding'
    if experimental:
        offer = conn.execute("SELECT material,status,received FROM conversation_mail WHERE source=?",
                             (order.get('source_id'),)).fetchone()
        if (not offer or offer[1] != 'done' or offer[2] > at
                or order.get('source_id') != order.get('order_id')
                or not offer[0].strip().startswith(EXPERIMENT_OFFER)):
            return None, 'unverified_experiment_offer'
        return dict(session=session, actor_id=actor, object_id=None,
                    binding_key='experiment_actor:' + session + ':' + actor,
                    identity_source_id=order['source_id'], current_offer_at=offer[2], bound_at=None,
                    relationship_person_id=None, experimental=True), None
    bindings = conn.execute("""
        SELECT channel,bot_account,sender_id,created_at FROM session_bindings
        WHERE binding_key=? AND internal_session_id=? AND enabled=1
    """, (source['binding_key'], session)).fetchall()
    if len(bindings) != 1:
        return None, 'binding_changed_during_observation'
    binding = bindings[0]
    if not _number(binding[3]) or binding[3] > at or binding[1] == binding[2]:
        return None, 'binding_not_in_force_at_observation'
    object_id = 'object_' + key([session, 'interlocutor'])
    entity = state.get('entities', {}).get(object_id, {})
    identity_source = 'session_binding:' + session
    if (entity.get('id') != object_id or entity.get('kind') != 'person'
            or entity.get('role') != 'interlocutor'
            or entity.get('identity_basis') != 'explicit_session_binding'
            or entity.get('identity_source_id') != identity_source):
        return None, 'no_matching_native_entity'
    identity = tuple(binding[:3])
    return dict(session=session, actor_id=actor, object_id=object_id, binding_key=source['binding_key'],
                identity_source_id=identity_source, relationship_person_id='peer_' + key(identity),
                bound_at=binding[3]), None


def _configured_orientation(state, peer):
    if peer.get('experimental'):
        return None
    owner = state.get('relational_affect', {}).get('owner') or {}
    source = owner.get('source_id')
    if (owner.get('person') != peer['relationship_person_id'] or not isinstance(source, str)
            or not source.startswith('configured_owner:')):
        return None
    values = [owner.get('initial_closeness'), owner.get('admiration')]
    if not all(_number(value) and 0 <= value <= 1 for value in values):
        return None
    return dict(kind='configured_self_orientation', source_id=source,
                value=math.fsum(values) / len(values), goal_kind='relationship')


def _goal_effects(conn, state, peer, goal, at):
    """Use resident-owned outcome receipts corroborated by their native transition.

    A producer must write the same peer, goal, and signed effect to both the
    native transition and the resident's direct object experience. A partner's
    report, a person-to-object association, and a delivery or waiting receipt
    do not satisfy this contract.
    """
    if peer.get('experimental') or not isinstance(goal, str) or not goal:
        return []
    owner = state.get('self_id')
    if not owner or not any(goal in state.get(field, {}) for field in ('ongoing_attention', 'requests')):
        return []
    rows = state.get('object_preference', {}).get('experiences', {}).get(peer['object_id'], {})
    evidence = {}
    for receipt_id, receipt in rows.items():
        context = receipt.get('context') or {}
        transition_id = receipt.get('source_id')
        if (context.get('kind') != 'peer_goal_effect' or context.get('goal_id') != goal
                or context.get('peer_binding_key') != peer['binding_key']
                or not isinstance(transition_id, str) or not transition_id):
            continue
        saved = conn.execute("""
            SELECT created_at,detail_json FROM kernel_transitions
            WHERE id=? AND session_id=? AND kind='peer_goal_effect_observed'
              AND created_at>=? AND created_at<=?
        """, (transition_id, peer['session'], peer['bound_at'], at)).fetchone()
        if not saved:
            continue
        event = json.loads(saved[1])
        source = event.get('effect_source_id')
        if (event.get('subject_id') != owner or event.get('object_id') != peer['object_id']
                or event.get('peer_binding_key') != peer['binding_key'] or event.get('goal_id') != goal
                or not isinstance(source, str) or not source or source == transition_id):
            continue
        underlying = conn.execute("""
            SELECT kind FROM kernel_transitions WHERE id=? AND session_id=?
              AND created_at>=? AND created_at<=?
        """, (source, peer['session'], peer['bound_at'], saved[0])).fetchone()
        if not underlying or underlying[0] in {
            'peer_goal_effect_observed', 'relational_consequence_integrated', 'work_deliveries_indexed',
        }:
            continue
        pleasure, discomfort = receipt.get('pleasure'), receipt.get('discomfort')
        if not all(_number(value) and 0 <= value <= 1 for value in (pleasure, discomfort)):
            continue
        if event.get('effect') != pleasure - discomfort:
            continue
        row = dict(kind='same_goal_effect', source_id=source, transition_id=transition_id,
                   receipt_id=receipt_id, value=event['effect'], observed_at=saved[0], goal_id=goal)
        # Multiple receipts about the same observed event contribute once.
        previous = evidence.get(source)
        if previous is None or (row['observed_at'], transition_id) > (
            previous['observed_at'], previous['transition_id'],
        ):
            evidence[source] = row
    return sorted(evidence.values(), key=lambda row: (row['observed_at'], row['transition_id']), reverse=True)


def _same_native_goal(left, right):
    identity = ('id', 'session', 'objective', 'card_id', 'source_id', 'source_transition_id',
                'baseline_version', 'unit_index', 'prompt', 'expected_phrase_index')
    return all(left.get(name) == right.get(name) for name in identity)


def _intrinsic_margin(choice):
    contributions = {'peer_goal_alignment', 'request_salience', 'relation_wait_relief'}
    candidates = {row['action']: math.fsum(value for name, value in row['components'].items()
                                          if name not in contributions) for row in choice['candidates']}
    others = [value for action, value in candidates.items() if action != 'work']
    return candidates['work'] - max(others) if 'work' in candidates and others else 0.


def _delayed_work(conn, prior, window, scored, extension_start, extension_end, at):
    """Find the postponed checkpoint of the resident's own active commitment."""
    oid = prior['order_id']
    cursor, count, phase = window.get('cursor_before'), window['steps_before'], window.get('phase_before')
    if type(cursor) is not int or count < 2 or not phase:
        return None
    before = conn.execute("""
        SELECT choice_id,body FROM work_conflict_choices
        WHERE order_id=? AND json_extract(body,'$.observation.observed_at')<?
          AND json_extract(body,'$.decision')='work'
        ORDER BY seq DESC LIMIT 2
    """, (oid, window['applied_at'])).fetchall()
    if len(before) != 2:
        return None
    after = conn.execute("""
        SELECT choice_id,body FROM work_conflict_choices
        WHERE order_id=? AND json_extract(body,'$.observation.observed_at') BETWEEN ? AND ?
        ORDER BY seq LIMIT 1
    """, (oid, extension_end, at)).fetchone()
    if not after:
        return None
    newest, earlier, resumed = (json.loads(row[1]) for row in (*before, after))
    if resumed['decision'] != 'work' or resumed['decision_id'] != after[0]:
        return None
    if (newest['decision_id'], earlier['decision_id']) != (before[0][0], before[1][0]):
        return None
    observed = resumed['observation']
    progress = observed['work_progress']
    if (progress.get('step_count'), progress.get('cursor'), progress.get('phase')) != (count, cursor, phase):
        return None
    if [entry['observation']['work_progress'].get('step_count') for entry in (newest, earlier)] != [count-1, count-2]:
        return None
    if scored[0] != before[0][0]:
        # One window may also protect a chosen personal activity. In that
        # case, require the resident's independent scheduled return record.
        intention = conn.execute("""
            SELECT id,body FROM resident_return_intentions WHERE choice_id=? AND order_id=? AND session=?
        """, (scored[0], oid, prior['payload']['session'])).fetchone()
        if not intention:
            return None
        retained = json.loads(intention[1])
        if (retained.get('owner') != 'kernel' or retained.get('subject') != 'self'
                or retained.get('cursor') != cursor or retained.get('step_count') != count
                or retained.get('original_review_due') != window['before']['next_at']
                or retained.get('review_choice_id') != after[0] or retained.get('review_action') != 'work'
                or retained.get('review_path') != 'scheduled'):
            return None
    else:
        intention = None
    commitments = [entry['signals'].get('active_commitment') or {} for entry in (earlier, newest, resumed)]
    commitment_id = commitments[-1].get('commitment_id')
    if not commitment_id or any(c.get('commitment_id') != commitment_id for c in commitments):
        return None
    committed = conn.execute("""
        SELECT body FROM work_conflict_commitments WHERE order_id=?
          AND json_extract(body,'$.commitment_id')=?
    """, (oid, commitment_id)).fetchone()
    if not committed:
        return None
    pledge = json.loads(committed[0])
    value = pledge.get('value')
    if (pledge.get('decision') != 'commit' or pledge.get('owner') != 'kernel'
            or not _number(value) or value <= 0
            or intention and retained.get('commitment_id') != commitment_id):
        return None
    invitation = conn.execute("""
        SELECT 1 FROM work_conflict_signals
        WHERE order_id=? AND event_id=? AND json_extract(body,'$.kind')='commitment_opportunity'
          AND json_extract(body,'$.observed_at')<=?
    """, (oid, pledge.get('opportunity_id'), pledge['observed_at'])).fetchone()
    if not invitation or prior['payload'].get('optional') is not True:
        return None
    if any(entry['signals'].get('urge') for entry in (earlier, newest, resumed)):
        return None
    earliest = earlier['observation']['observed_at']
    interference = conn.execute("""
        SELECT 1 FROM work_conflict_signals WHERE order_id=?
          AND json_extract(body,'$.kind') IN ('urge','release_commitment','self_withdrawal')
          AND json_extract(body,'$.observed_at') BETWEEN ? AND ? LIMIT 1
    """, (oid, earliest, observed['observed_at'])).fetchone()
    if interference:
        return None
    other_control = conn.execute("""
        SELECT 1 FROM resident_inventory_observations
        WHERE order_id=? AND kind='control' AND at>? AND at<=? LIMIT 1
    """, (oid, window['applied_at'], observed['observed_at'])).fetchone()
    if other_control:
        return None
    steps = conn.execute("""
        SELECT json_extract(state_json,?),json_extract(state_json,?) FROM interruptible_inventory WHERE work_id=?
    """, (f'$.steps[{count-1}]', f'$.steps[{count}]', oid)).fetchone()
    if not steps or not all(steps):
        return None
    previous, next_step = map(json.loads, steps)
    finished = next_step['finished_at']
    if (previous.get('cursor_after') != cursor or previous['finished_at'] > window['applied_at']
            or next_step.get('step_id') != count+1 or next_step.get('cursor_before') != cursor
            or next_step.get('phase') != phase
            or not extension_end <= observed['observed_at'] <= next_step['started_at'] <= finished <= at):
        return None
    margins = [_intrinsic_margin(entry) for entry in (earlier, newest, resumed)]
    if min(margins) <= 0:
        return None
    elapsed = extension_end - extension_start
    fraction = elapsed / (finished-extension_start)
    return dict(
        kind='peer_delayed_own_work_checkpoint', order_id=oid, published_at=finished,
        event_key=f'{oid}:step:{count+1}', effect_sign=-1, goal_id=commitment_id,
        goal_score_source_id=pledge['decision_id'], commitment=pledge,
        work_choices=[before[1][0], before[0][0], after[0]], observed_work_since=earliest,
        return_intention_id=intention[0] if intention else None,
        executed_step=next_step, scheduled_delay_seconds=elapsed, elapsed_to_step_completion=finished-extension_start,
        used_window_ratio=fraction, saved_goal_value=min(1., value, *margins), intrinsic_margins=margins,
        context_features=_features(prior, {}),
    )


def _window_evidence(conn, peer, order, at):
    if order.get('work_kind') != 'numbered_inventory' or not conn.execute("""
        SELECT 1 FROM sqlite_master WHERE name='resident_inventory_peer_windows'
    """).fetchone():
        return []
    windows = conn.execute("""
        SELECT w.order_id,w.id,w.at,w.body
        FROM resident_inventory_observations w
        WHERE w.kind='peer_goal_window' AND json_extract(w.body,'$.session')=?
          AND json_extract(w.body,'$.actor_id')=? AND w.at<=?
        ORDER BY w.at DESC LIMIT 24
    """, (peer['session'], peer['actor_id'], at)).fetchall()
    verified = {}
    for oid, window_id, applied, raw in windows:
        window = json.loads(raw)
        if not window_id.endswith(':window') or window.get('applied_at') != applied:
            continue
        source_id = window_id.removesuffix(':window')
        admitted = conn.execute("""
            SELECT m.material FROM conversation_mail m
            JOIN resident_inventory_observations i ON i.id=m.source AND i.order_id=?
            WHERE m.source=? AND m.received=? AND m.status='done' AND i.kind='control'
              AND json_extract(i.body,'$.kind')='break'
              AND json_extract(i.body,'$.actor_id')=?
        """, (oid, source_id, window['received'], peer['actor_id'])).fetchone()
        control_text = f"留出休息时间 {oid} {window['seconds']}秒"
        if peer.get('experimental'):
            control_text = EXPERIMENT_USE + control_text
        if not admitted or " ".join(admitted[0].strip().rstrip('。').split()) != control_text:
            continue
        offered = conn.execute("""
            SELECT o.body,m.material FROM resident_work_orders o
            JOIN conversation_mail m ON m.source=o.order_id AND m.status='done'
            WHERE o.order_id=?
        """, (oid,)).fetchone()
        if not offered:
            continue
        prior = json.loads(offered[0])
        prior_payload = prior.get('payload', {})
        if (prior.get('source_id') != oid or prior_payload.get('session') != peer['session']
                or prior_payload.get('actor_id') != peer['actor_id']
                or prior_payload.get('actor_source') != window.get('actor_source')
                or (peer.get('experimental') and not offered[1].strip().startswith(EXPERIMENT_OFFER))
                or (not peer.get('experimental') and prior['offered_at'] < peer['bound_at'])):
            continue
        before, after = window['before'], window['after']
        extension_start = max(applied, before['next_at'], before['held_until'])
        extension_end = max(after['next_at'], after['held_until'])
        if (not extension_start < extension_end <= at
                or extension_end != window['received'] + window['seconds'] or not window['steps_before']):
            continue
        interrupted = conn.execute("""
            SELECT 1 FROM work_conflict_choices
            WHERE order_id=? AND json_extract(body,'$.decision')='work'
              AND json_extract(body,'$.observation.observed_at')>=?
              AND json_extract(body,'$.observation.observed_at')<?
            LIMIT 1
        """, (oid, extension_start, extension_end)).fetchone()
        if interrupted:
            continue
        scored = conn.execute("""
            SELECT choice_id,body FROM work_conflict_choices
            WHERE order_id=? AND json_extract(body,'$.observation.observed_at')<?
            ORDER BY seq DESC LIMIT 1
        """, (oid, applied)).fetchone()
        if not scored:
            continue
        delayed = _delayed_work(conn, prior, window, scored, extension_start, extension_end, at)
        if delayed:
            verified.setdefault(delayed['event_key'], dict(
                **delayed, source_id=source_id, schedule_observation_id=window_id,
                extended_from=extension_start, extended_until=extension_end,
                cursor_before=window['cursor_before'], steps_before=window['steps_before'],
            ))
        goal = window.get('goal') or {}
        if goal.get('session') != peer['session'] or not goal.get('id'):
            continue
        anchor = conn.execute("""
            SELECT detail_json FROM kernel_transitions
            WHERE id=? AND session_id=? AND kind='private_study_advanced' AND created_at<?
        """, (goal.get('source_transition_id'), peer['session'], applied)).fetchone()
        if not anchor:
            continue
        scored_body = json.loads(scored[1]) if scored else {}
        scored_observation = scored_body.get('observation', {})
        scored_goal = scored_observation.get('personal') or {}
        scored_progress = scored_observation.get('work_progress') or {}
        personal_candidate = next((candidate for candidate in scored_body.get('candidates', ())
                                   if candidate.get('action') == 'personal'), {})
        goal_value = personal_candidate.get('components', {}).get('native_goal_appraisal')
        cursor = window.get('cursor_before')
        if (not scored or scored_body.get('decision_id') != scored[0] or scored_body.get('decision') != 'personal'
                or not _same_native_goal(goal, scored_goal) or scored_goal.get('available') is not True
                or type(cursor) is not int or scored_progress.get('cursor') != cursor
                or scored_progress.get('step_count') != window['steps_before']
                or not _number(goal_value) or not 0 < goal_value <= 1
                or scored_goal.get('value') != goal_value or personal_candidate.get('value') != goal_value):
            continue
        original = json.loads(anchor[0])
        if original.get('source') != goal.get('source_id') or original.get('version') != goal.get('baseline_version'):
            continue
        progress = conn.execute("""
            SELECT i.id,i.body,k.id,k.created_at,k.detail_json
            FROM resident_inventory_observations i JOIN kernel_transitions k
              ON k.id=json_extract(i.body,'$.personal.progress_transition_id')
            WHERE i.order_id=? AND i.kind='native_progress' AND i.at<=?
              AND k.session_id=? AND k.kind='private_study_advanced'
              AND k.created_at>=? AND k.created_at<?
            ORDER BY k.created_at,i.id
        """, (oid, at, peer['session'], extension_start, extension_end)).fetchall()
        for receipt_id, body, tid, ts, detail in progress:
            progress_receipt = json.loads(body)
            personal = progress_receipt['personal']
            outcome = json.loads(detail)
            if (progress_receipt.get('cursor') != cursor or progress_receipt.get('preceding_choice') != scored[0]
                    or progress_receipt.get('preceding_action') != 'personal'
                    or not _same_native_goal(goal, personal) or personal.get('status') != 'completed'
                    or personal.get('progress_at') != ts or outcome.get('source') != goal.get('source_id')
                    or type(outcome.get('version')) is not int
                    or outcome['version'] <= goal['baseline_version']):
                continue
            performed = outcome.get('operation_trace', {}).get('result', {})
            if goal.get('objective') == 'compose_phrase':
                completed = (outcome.get('kind') == 'compose_phrase'
                             and performed.get('status') == 'invented_phrase_composed')
            else:
                completed = (outcome.get('kind') == 'test_reading' and outcome.get('correct') is True
                             and outcome.get('card') == goal.get('card_id')
                             and outcome.get('prompt') == goal.get('prompt'))
            if not completed:
                continue
            # Count the independent native result once despite multiple controls.
            verified.setdefault(tid, dict(
                kind='peer_protected_own_goal_window', source_id=source_id, order_id=oid, effect_sign=1,
                schedule_observation_id=window_id, native_progress_id=receipt_id,
                goal_transition_id=goal['source_transition_id'], result_transition_id=tid,
                goal_id=goal['id'], objective=goal['objective'],
                published_at=ts, extended_from=extension_start, extended_until=extension_end,
                steps_before=window['steps_before'], cursor_before=cursor, outcome=performed,
                elapsed_to_native_result=ts-extension_start, extension_seconds=extension_end-extension_start,
                used_window_ratio=(ts-extension_start)/(extension_end-extension_start),
                saved_goal_value=goal_value, goal_score_source_id=scored[0],
                saved_goal_was_selected=True,
                context_features=_features(prior, goal),
            ))
    return list(verified.values())


def _features(order, goal):
    payload = order.get('payload', {})
    values = dict(work_kind=order.get('work_kind'), task_kind=payload.get('dependent_task_kind'),
                  objective=goal.get('objective'), card=goal.get('card_id'),
                  source=goal.get('source_id'), goal=goal.get('id'))
    return {name: value for name, value in values.items() if isinstance(value, str) and value}


def _window_transfer(conn, order, windows):
    saved = conn.execute('SELECT goal FROM resident_inventory_agenda WHERE id=? AND session=?',
                         (order.get('order_id'), order.get('payload', {}).get('session'))).fetchone()
    current = _features(order, (json.loads(saved[0]) or {}) if saved else {})
    # Retain separate signed outcomes, then net the actual events within
    # each work order before counting it as one independent sample.
    by_order = {}
    for row in windows:
        prior = row['context_features']
        shared = sorted(name for name in prior.keys() & current.keys() if prior[name] == current[name])
        if 'work_kind' not in shared:
            continue
        overlap = len(shared) / len(prior.keys() | current.keys())
        strength = row['effect_sign'] * row['saved_goal_value'] * row['used_window_ratio']
        candidate = dict(**row, matching_features=shared, feature_overlap=overlap, observed_magnitude=strength)
        by_order.setdefault(row['order_id'], []).append(candidate)
    evidence = [row for samples in by_order.values() for row in samples]
    totals = []
    for oid, samples in by_order.items():
        mass = max(row['feature_overlap'] for row in samples)
        net = math.fsum(row['feature_overlap'] * row['observed_magnitude'] for row in samples)
        totals.append(dict(order_id=oid, feature_overlap=mass,
                           matched_net=max(-mass, min(mass, net)), event_count=len(samples)))
    total_match = math.fsum(row['feature_overlap'] for row in totals)
    if not total_match:
        return None
    # A unit prior centered on zero shrinks evidence from unfamiliar settings.
    shrinkage = total_match / (1 + total_match)
    magnitude = math.fsum(row['matched_net'] for row in totals) / total_match
    return dict(
        alignment=magnitude*shrinkage, known=True, confidence=shrinkage,
        transfer_scope='same_resident_goal' if any('goal' in row['matching_features'] for row in evidence)
        else 'observed_context_feature_overlap',
        uncertainty='observed_window_extension_not_a_causal_claim_about_the_result',
        current_context_features=current, independent_work_orders=len(totals), overlap_mass=total_match,
        order_nets=totals,
        weighted_observed_magnitude=magnitude, evidence_shrinkage=shrinkage, sources=evidence,
    )


def peer_goal_valuation(conn, state, order, at):
    """Return signed alignment with raw sources and explicit epistemic scope."""
    payload = order.get('payload', {})
    if not _number(at):
        raise ValueError('at must be a finite observation time')
    peer, reason = _anchor(conn, state, order, at)
    if peer is None:
        return dict(alignment=0., known=False, confidence=0., transfer_scope='none', uncertainty=reason, peer=None, sources=[])
    goal = payload.get('resident_goal_id')
    effects = _goal_effects(conn, state, peer, goal, at)
    windows = _window_evidence(conn, peer, order, at)
    # A source already represented as a verified window supplies no second
    # vote through the more general direct-effect channel.
    window_sources = {row['source_id'] for row in windows}
    effects = [dict(**row, weight=0.5 ** index) for index, row in enumerate(
        row for row in effects if row['source_id'] not in window_sources)]
    transfer = _window_transfer(conn, order, windows) if windows else None
    orientation = _configured_orientation(state, peer)
    if not (transfer or effects or orientation):
        return dict(alignment=0., known=False, confidence=0., transfer_scope='none', peer=peer, goal_id=goal,
                    uncertainty='no_attributable_resident_orientation_or_goal_effect', sources=[])
    # A verified standing orientation counts as one prior observation. Keep
    # the zero-centered uncertainty mass separate from that stated baseline.
    prior_weight = 1. if orientation else 0.
    window_weight = transfer['overlap_mass'] if transfer else 0.
    effect_weight = math.fsum(row['weight'] for row in effects)
    support = prior_weight + window_weight + effect_weight
    signed = math.fsum((
        prior_weight * orientation['value'] if orientation else 0.,
        window_weight * transfer['weighted_observed_magnitude'] if transfer else 0.,
        math.fsum(row['weight'] * row['value'] for row in effects),
    ))
    evidence = (transfer['sources'] if transfer else []) + effects
    if orientation:
        evidence.append(dict(**orientation, weight=prior_weight))
    result = dict(transfer or {})
    result.update(
        alignment=signed/(1+support), known=True, confidence=support/(1+support), peer=peer, goal_id=goal,
        transfer_scope=('same_resident_goal' if effects else transfer['transfer_scope'] if transfer
                        else 'standing_relationship'),
        uncertainty=('observed_window_extension_not_a_causal_claim_about_the_result' if transfer
                     else 'observed_context_only' if effects else 'standing_orientation_without_same_goal_effect'),
        fusion=dict(standing_prior_weight=prior_weight, observed_window_weight=window_weight,
                    direct_same_goal_weight=effect_weight, neutral_prior_weight=1., signed_sum=signed),
        sources=evidence,
    )
    return result



