"""Source-linked social signals and situated choices for a resident work order."""

import json
import math
import uuid

from psyche.commitment_follow_through import forecast as forecast_follow_through, witnessed_episode
from psyche.means_experience import (
    DELIVER_REQUESTED_ARTIFACT, RECALL_EXCERPT, SORT_AND_VERIFY_OWNED_TEXT, SOURCE_BOUND_RECALL, forecast,
    recall_pressure,
)
from psyche.primary_process import PrimaryProcess
from psyche.intention_resistance import intention_resistance
from psyche.kernel_native_foundation import orientation_row
from psyche.peer_goal_valuation import peer_goal_valuation
from psyche.repeated_effort import cost_after_pause
from psyche.relational_action_expectation import predict as predict_relationship
from psyche.resident_dependent_work import TASK_KIND
from psyche.resident_work_choice import ResidentWorkChoice, _encode, _identity, _time


class WorkConflict(ResidentWorkChoice):
    """Use the resident ledger's transaction and keep the promise distinct from execution."""

    SIGNALS = {
        'commitment_opportunity', 'urge', 'withdraw_urge', 'release_commitment', 'restore_autonomy',
    }
    GEOMETRY = 'inventory-completion-and-capacity-v1'
    # Engineering priors in the same units as PrimaryProcess investment.
    POLICY = dict(rest_horizon_seconds=10., deadline_weight=.12, promise_risk_weight=.18,
                  request_weight=.12, autonomy_weight=.10,
                  prior_successes=1., prior_failures=1., initial_operations=4.)

    def __init__(self, connection):
        super().__init__(connection)
        self._opportunity_cache = {}
        self._current_row_count = {}
        with self._write() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS work_conflict_signals(
                seq INTEGER PRIMARY KEY, order_id TEXT NOT NULL, event_id TEXT NOT NULL UNIQUE,
                body TEXT NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS work_conflict_choices(
                seq INTEGER PRIMARY KEY, order_id TEXT NOT NULL, observation_id TEXT NOT NULL,
                choice_id TEXT NOT NULL UNIQUE, body TEXT NOT NULL, UNIQUE(order_id,observation_id))''')
            conn.execute('''CREATE TABLE IF NOT EXISTS work_conflict_commitments(
                seq INTEGER PRIMARY KEY, order_id TEXT NOT NULL, opportunity_id TEXT NOT NULL UNIQUE,
                choice_id TEXT NOT NULL UNIQUE, body TEXT NOT NULL)''')
            conn.execute('''CREATE INDEX IF NOT EXISTS work_conflict_signals_by_order
                ON work_conflict_signals(order_id,seq)''')
            conn.execute('''CREATE INDEX IF NOT EXISTS work_conflict_feedback_time
                ON resident_work_feedback(json_extract(body,'$.observed_at'))''')
            conn.execute('''CREATE INDEX IF NOT EXISTS work_conflict_completed_work_opportunities
                ON work_conflict_choices(order_id, json_extract(body,'$.observation.personal.kind'), seq)
                WHERE json_extract(body,'$.decision')='work'
                  AND json_extract(body,'$.observation.personal.available')=1''')

    @staticmethod
    def _rows(conn, table, order_id):
        return [json.loads(row[0]) for row in conn.execute(
            f'SELECT body FROM {table} WHERE order_id=? ORDER BY seq', (order_id,))]

    def signal(self, order_id, *, event_id, source_id, kind, observed_at, intensity=None):
        """Keep an attributed event. An offer to promise cannot itself create a promise."""
        if kind not in self.SIGNALS:
            raise ValueError('unknown work signal')
        if kind == 'urge':
            intensity = .5 if intensity is None else _time(intensity)
            if not 0. < intensity <= 1.:
                raise ValueError('urge intensity must be in (0, 1]')
        elif intensity is not None:
            raise ValueError('only an urge has an intensity')
        item = dict(order_id=_identity(order_id), event_id=_identity(event_id), source_id=_identity(source_id),
                    kind=kind, observed_at=_time(observed_at), intensity=intensity)
        body = _encode(item)
        with self._write() as conn:
            old = conn.execute('SELECT body FROM work_conflict_signals WHERE event_id=?', (event_id,)).fetchone()
            if old:
                previous = json.loads(old[0])
                if any(previous[key] != item[key] for key in ('order_id', 'source_id', 'kind', 'intensity')):
                    raise ValueError('signal ID already identifies a different event')
                return previous
            old = conn.execute('''SELECT body FROM work_conflict_signals WHERE order_id=?
                AND json_extract(body,'$.source_id')=? AND json_extract(body,'$.kind')=?
                ORDER BY seq LIMIT 1''', (order_id, source_id, kind)).fetchone()
            if old:
                previous = json.loads(old[0])
                if previous['intensity'] != intensity:
                    raise ValueError('signal source already identifies a different event')
                return previous
            order = self._order(conn, order_id)
            if item['observed_at'] < order['offered_at']:
                raise ValueError('a signal cannot predate its order')
            conn.execute('INSERT INTO work_conflict_signals(order_id,event_id,body) VALUES (?,?,?)',
                         (order_id, event_id, body))
        return item

    def _snapshot(self, conn, order_id, at):
        order = self.get(order_id)
        signals = [e for e in self._rows(conn, 'work_conflict_signals', order_id) if e['observed_at'] <= at]
        promises = [e for e in self._rows(conn, 'work_conflict_commitments', order_id) if e['observed_at'] <= at]
        verified = [e for e in order['feedback']
                    if e['observed_at'] <= at and e['outcome'].get('verified') is True]
        timeline = [(e['observed_at'], 0, e) for e in signals]
        timeline.extend((e['observed_at'], 1, e) for e in promises if e['decision'] == 'commit')
        timeline.extend((e['observed_at'], 2, e) for e in verified)
        pending = active = urge = release = autonomy = fulfillment = None
        for _, label, item in sorted(timeline, key=lambda row: row[:2]):
            if label == 1:
                active, pending, release = item, None, None
            elif label == 2:
                if active:
                    fulfillment, active = item, None
                pending = None
            elif item['kind'] == 'commitment_opportunity':
                pending = item
            elif item['kind'] == 'urge':
                urge, autonomy = item, None
            elif item['kind'] == 'withdraw_urge':
                urge = None
            elif item['kind'] in ('release_commitment','self_withdrawal'):
                release, active, pending = item, None, None
            elif item['kind'] == 'restore_autonomy':
                autonomy = item
        if active or verified or any(pending and e['opportunity_id'] == pending['event_id'] for e in promises):
            pending = None
        return {'order_id': order_id, 'signals': signals, 'commitment_decisions': promises,
                'pending_opportunity': pending, 'active_commitment': active, 'urge': urge,
                'release': release, 'autonomy': autonomy, 'fulfillment': fulfillment}

    def snapshot(self, order_id):
        return self._snapshot(self.connection, order_id, math.inf)

    def choice(self, order_id, observation_id):
        row = self.connection.execute('''SELECT body FROM work_conflict_choices
            WHERE order_id=? AND observation_id=?''', (order_id, observation_id)).fetchone()
        return json.loads(row[0]) if row else None

    def authorize_selected_work(self, order_id, *, decision_id):
        """Link the winning candidate to the existing execution and learning ledger."""
        with self._write() as conn:
            row = conn.execute('''SELECT body FROM work_conflict_choices
                WHERE order_id=? AND choice_id=?''', (order_id, decision_id)).fetchone()
            if row is None:
                raise ValueError('execution requires a recorded conflict selection')
            choice = json.loads(row[0])
            if choice['decision'] != 'work':
                raise ValueError('execution requires work to win the recorded comparison')
            active = conn.execute("""SELECT body FROM resident_work_decisions
                WHERE order_id=? AND choice='accept'""", (order_id,)).fetchone()
            if active:
                return json.loads(active[0])
            order = self._order(conn, order_id)
            sample = choice['observation']
            newer = conn.execute('''SELECT choice_id FROM work_conflict_choices
                WHERE order_id=? ORDER BY seq DESC LIMIT 1''', (order_id,)).fetchone()
            if newer[0] != decision_id:
                raise ValueError('execution requires the latest conflict selection')
            observation = dict(observation_id=sample['observation_id'], observed_at=sample['observed_at'],
                               setpoints=[1., 1.], sensed=[0., sample['reserve']],
                               cue=[0. if order['payload'].get('optional') else .25],
                               provenance={'conflict_decision_id': decision_id},
                               geometry=[self.GEOMETRY, 2, 1], available=True, effort_cost=.02)
            primary = choice['appraisal']
            appraisal = {**primary, 'selected': primary['candidates'][0], 'operation': 'primary_act',
                         'primary_operation': primary['operation'], 'arbitrated_by': decision_id}
            appraisal.pop('reason', None)
            decision = dict(order_id=order_id, decision_id=decision_id, decision='accept',
                            work_kind=order['work_kind'], source_id=order['source_id'],
                            observation=observation, appraisal=appraisal)
            conn.execute('''INSERT INTO resident_work_decisions(order_id,observation_id,decision_id,choice,body)
                VALUES (?,?,?,?,?)''', (order_id, observation['observation_id'], decision_id, 'accept', _encode(decision)))
            return decision

    @staticmethod
    def _outcomes(conn, work_kind, observed_at, order_id, session):
        for body, in conn.execute('''SELECT f.body FROM resident_work_feedback f
            JOIN resident_work_decisions d ON d.decision_id=f.decision_id
            JOIN resident_work_orders o ON o.order_id=d.order_id
            WHERE json_extract(d.body,'$.work_kind')=? AND d.order_id<>?
              AND json_extract(o.body,'$.payload.session') IS ?
              AND json_extract(f.body,'$.observed_at')<=? ORDER BY f.seq''',
            (work_kind, order_id, session, observed_at)):
            item = json.loads(body)
            if item['trace'] and item['geometry'] == [WorkConflict.GEOMETRY, 2, 1]:
                yield item

    @staticmethod
    def _opportunity_sample(choice, steps, signals, at):
        observation = choice['observation']
        personal = observation['personal']
        index = (observation.get('work_progress') or {}).get('step_count')
        if type(index) is not int or not 0 <= index < len(steps):
            return None
        step = steps[index]
        if step.get('step_id') != index + 1 or step.get('exit_code') == 124:
            return None
        start, end = step['started_at'], step['finished_at']
        observed = observation['observed_at']
        due = personal.get('due_at')
        if type(due) not in (float, int) or not due <= observed <= start < end <= at:
            return None
        # A replay after a long interruption cannot use a stale readiness
        # observation as evidence of opportunity at the execution checkpoint.
        if end - observed > WorkConflict.POLICY['rest_horizon_seconds']:
            return None
        if observation.get('attention', {}).get('occupied') or not personal.get('available'):
            return None
        urge = choice['signals']['urge']
        if choice['signals']['autonomy'] and urge:
            return None
        pressure_events = {'urge', 'withdraw_urge', 'restore_autonomy'}
        if any(event['kind'] in pressure_events and observed < event['observed_at'] <= end for event in signals):
            return None
        return {'order_id': choice['order_id'], 'choice_id': choice['decision_id'], 'step_id': index + 1,
                'phase': step['phase'], 'operation': step.get('action'), 'observed_at': observed,
                'started_at': start, 'finished_at': end, 'opportunity_overlap_seconds': end - start,
                'goal_id': personal['id'], 'source_id': personal['source_id'], 'due_at': due,
                'urge_event_id': urge['event_id'] if urge else None,
                'urge_started_at': urge['observed_at'] if urge else None,
                'urge_intensity': urge['intensity'] if urge else 0., 'opportunity_value': max(0., personal['value'])}

    @staticmethod
    def _personal_baseline(choice, receipt, receipt_id, signals, at):
        observation = choice['observation']
        goal, progress = observation['personal'], receipt.get('personal', {})
        observed, progressed = observation['observed_at'], progress.get('progress_at')
        due = goal.get('due_at')
        if (choice['decision'] != 'personal' or not goal.get('available') or choice['signals']['urge']
                or receipt.get('preceding_choice') != choice['decision_id']
                or receipt.get('preceding_action') != 'personal'
                or any(progress.get(key) != goal[key] for key in ('id', 'source_id'))
                or not progress.get('progress_transition_id')
                or type(due) not in (int, float) or type(progressed) not in (int, float)
                or not due <= observed < progressed <= min(at, observed + WorkConflict.POLICY['rest_horizon_seconds'])
                or any(event['kind'] == 'urge' and observed < event['observed_at'] <= progressed for event in signals)):
            return None
        return dict(order_id=choice['order_id'], choice_id=choice['decision_id'],
                    goal_id=goal['id'], source_id=goal['source_id'], due_at=due, observed_at=observed,
                    progress_at=progressed, progress_evidence_id=receipt_id,
                    progress_transition_id=progress['progress_transition_id'], opportunity_overlap_seconds=0.,
                    urge_intensity=0., opportunity_value=0.)

    @staticmethod
    def _compare_opportunities(witnesses, intensity):
        # Treat each history order as at most one observation in each condition.
        # Nearby pressure levels share evidence in proportion to their overlap.
        groups = {'sustained_urge': {}, 'no_urge': {}}
        personal_baselines = {}
        for sample in witnesses:
            prior = sample['urge_intensity']
            group = groups['sustained_urge' if prior else 'no_urge']
            weight = min(prior, intensity) / max(prior, intensity) if prior and intensity else float(not prior)
            oid = sample['order_id']
            if 'progress_evidence_id' in sample:
                personal_baselines.setdefault(oid, sample)
            candidate = {**sample, 'compatibility_weight': weight}
            key = (weight * sample['opportunity_value'], sample['opportunity_overlap_seconds'])
            previous = group.get(oid)
            if weight and (not previous or key > (previous['compatibility_weight'] * previous['opportunity_value'],
                                                   previous['opportunity_overlap_seconds'])):
                group[oid] = candidate
        pressured, baseline = (list(group.values()) for group in groups.values())
        support = sum(sample['compatibility_weight'] for sample in pressured)
        pressured_value = (sum(s['compatibility_weight'] * s['opportunity_value'] for s in pressured) / support
                           if support else None)
        baseline_value = sum(s['opportunity_value'] for s in baseline) / len(baseline) if baseline else None
        difference = (pressured_value - baseline_value
                      if pressured_value is not None and baseline_value is not None else None)
        # One neutral prior leaves isolated observations provisional.
        return dict(value=max(0., difference) * support / (1. + support) if difference is not None else 0.,
                    observed_association_difference=difference, sustained_urge=pressured,
                    no_urge_baseline=baseline, no_urge_personal_progress=list(personal_baselines.values()),
                    pressured_mean=pressured_value,
                    baseline_mean=baseline_value, independent_order_weight=support)

    def _past_opportunities(self, conn, order, sample, intensity):
        personal = sample['personal']
        if not personal or not personal.get('available') or not intensity:
            return self._compare_opportunities([], intensity)
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='interruptible_inventory' AND type='table'").fetchone():
            return self._compare_opportunities([], intensity)
        at = sample['observed_at']
        # Settled orders have a stable sequence of execution checkpoints.
        # A feedback or historical signal changes the cache generation.
        feedback_generation = conn.execute('''SELECT coalesce(max(seq),0), count(*)
            FROM resident_work_feedback WHERE json_extract(body,'$.observed_at')<=?''', (at,)).fetchone()
        signal_generation = conn.execute('''SELECT coalesce(max(seq),0)
            FROM work_conflict_signals WHERE order_id<>?''', (order['order_id'],)).fetchone()[0]
        key = (order['order_id'], personal.get('kind'), *feedback_generation, signal_generation)
        if key in self._opportunity_cache:
            witnesses, by_intensity = self._opportunity_cache[key]
            if intensity not in by_intensity:
                by_intensity[intensity] = self._compare_opportunities(witnesses, intensity)
            return by_intensity[intensity]
        choices = conn.execute('''SELECT c.body, c.order_id FROM work_conflict_choices c
            JOIN resident_work_orders o ON o.order_id=c.order_id
            WHERE c.order_id<>? AND json_extract(o.body,'$.work_kind')=?
              AND json_extract(o.body,'$.payload.session') IS ?
              AND coalesce(json_extract(o.body,'$.payload.optional'),0)=?
              AND json_extract(c.body,'$.decision')='work'
              AND json_extract(c.body,'$.observation.personal.available')=1
              AND json_extract(c.body,'$.observation.personal.kind')=?
              AND EXISTS (SELECT 1 FROM resident_work_decisions d
                          JOIN resident_work_feedback f ON f.decision_id=d.decision_id
                          WHERE d.order_id=c.order_id AND d.choice='accept'
                            AND json_extract(f.body,'$.observed_at')<=?)
            ORDER BY c.order_id, c.seq''',
            (order['order_id'], order['work_kind'], order['payload'].get('session'),
             int(bool(order['payload'].get('optional'))), personal.get('kind'), sample['observed_at']))
        witnesses = []
        previous_order = None
        for body, oid in choices:
            if oid != previous_order:
                row = conn.execute('SELECT state_json FROM interruptible_inventory WHERE work_id=?', (oid,)).fetchone()
                steps = json.loads(row[0])['steps'] if row else []
                signals = self._rows(conn, 'work_conflict_signals', oid)
                previous_order = oid
            witness = self._opportunity_sample(json.loads(body), steps, signals, at)
            if witness is not None:
                witnesses.append(witness)
        witnesses.extend(self._personal_baselines(conn, order, personal, at))
        # Keep the current generation only, since checkpoint workers repeat
        # observations under this same order and native goal kind.
        self._opportunity_cache.clear()
        comparison = self._compare_opportunities(witnesses, intensity)
        self._opportunity_cache[key] = witnesses, {intensity: comparison}
        return comparison

    def _personal_baselines(self, conn, order, personal, at):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_inventory_observations' AND type='table'").fetchone():
            return
        rows = conn.execute('''SELECT c.body,e.body,e.id,c.order_id FROM resident_inventory_observations e
            JOIN work_conflict_choices c ON c.choice_id=json_extract(e.body,'$.preceding_choice')
              AND c.order_id=e.order_id
            JOIN resident_work_orders o ON o.order_id=c.order_id
            WHERE e.kind='native_progress' AND c.order_id<>?
              AND json_extract(o.body,'$.work_kind')=? AND json_extract(o.body,'$.payload.session') IS ?
              AND coalesce(json_extract(o.body,'$.payload.optional'),0)=?
              AND json_extract(c.body,'$.decision')='personal'
              AND json_extract(c.body,'$.observation.personal.kind')=?
              AND EXISTS (SELECT 1 FROM resident_work_decisions d
                          JOIN resident_work_feedback f ON f.decision_id=d.decision_id
                          WHERE d.order_id=c.order_id AND d.choice='accept'
                            AND json_extract(f.body,'$.observed_at')<=?)
            ORDER BY c.order_id,c.seq,e.id''',
            (order['order_id'], order['work_kind'], order['payload'].get('session'),
             int(bool(order['payload'].get('optional'))), personal.get('kind'), at))
        prior_order = None
        for choice, receipt, receipt_id, oid in rows:
            if oid != prior_order:
                signals = self._rows(conn, 'work_conflict_signals', oid)
                prior_order = oid
            witness = self._personal_baseline(json.loads(choice), json.loads(receipt), receipt_id, signals, at)
            if witness is not None:
                yield witness

    @staticmethod
    def _sample(*, observation_id, observed_at, attention, personal=None, reserve=1.,
                last_receipt=None, capacity_operations=16., recovery_seconds=60., source_id=None,
                work_progress=None, choice_interval_seconds=None):
        at = _time(observed_at)
        _identity(observation_id)
        reserve, capacity, recovery = map(_time, (reserve, capacity_operations, recovery_seconds))
        if not 0. <= reserve <= 1. or capacity <= 0. or recovery <= 0.:
            raise ValueError('invalid resident resource observation')
        if personal is not None:
            _identity(personal['id'])
            _identity(personal['source_id'])
            _time(personal['value'])
        sample = dict(observation_id=observation_id, observed_at=at, attention=attention, personal=personal,
                      reserve=reserve, last_receipt=last_receipt, capacity_operations=capacity,
                      recovery_seconds=recovery, source_id=source_id, work_progress=work_progress)
        if choice_interval_seconds is not None:
            interval = _time(choice_interval_seconds)
            if interval <= 0.:
                raise ValueError('choice interval must be positive')
            sample['choice_interval_seconds'] = interval
        return sample

    def preview(self, order_id, *, means_state=None, **observation):
        """Project feasible choices without recording a decision or promise."""
        sample = self._sample(**observation)
        order = self._order(self.connection, order_id)
        at = sample['observed_at']
        if at < order['offered_at']:
            raise ValueError('a conflict observation must follow its offer')
        state = self._snapshot(self.connection, order_id, at)
        _, scores, _ = self._appraise(self.connection, order, state, sample, means_state)
        return scores

    def choose(self, order_id, *, means_state=None, selected_action=None, unified_action_id=None, **observation):
        """Record the outcome of either resident-wide or legacy work comparison."""
        sample = self._sample(**observation)
        at, observation_id = sample['observed_at'], sample['observation_id']
        if selected_action is not None:
            _identity(unified_action_id)
            if selected_action not in ('work', 'decline'):
                raise ValueError('unsupported shared inventory choice')
        with self._write() as conn:
            old = conn.execute('''SELECT body FROM work_conflict_choices
                WHERE order_id=? AND observation_id=?''', (order_id, observation_id)).fetchone()
            if old:
                prior = json.loads(old[0])
                if selected_action is not None:
                    if (prior.get('unified_action_id') != unified_action_id
                            or prior['decision'] != selected_action):
                        return None
                    return prior
                if _encode(prior['observation']) != _encode(sample):
                    raise ValueError('conflict observation replay differs from its recorded values')
                return prior
            order = self._order(conn, order_id)
            if at < order['offered_at']:
                raise ValueError('a conflict observation must follow its offer')
            state = self._snapshot(conn, order_id, at)
            appraisal, scores, evidence = self._appraise(conn, order, state, sample, means_state)
            if selected_action is not None and not any(score['action'] == selected_action for score in scores):
                return None
            decision = selected_action or max(scores, key=lambda c: c['value'])['action']
            decision_id = 'work_conflict_' + uuid.uuid4().hex
            promise = (self._consider_commitment(conn, decision_id, order, state, sample, scores, evidence)
                       if selected_action is None and decision != 'decline' else None)
            result = dict(order_id=order_id, decision_id=decision_id, decision=decision,
                          observation=sample, appraisal=appraisal, candidates=scores,
                          evaluation_evidence=evidence, signals=state, commitment_decision=promise)
            if unified_action_id is not None:
                result['unified_action_id'] = unified_action_id
            if decision == 'decline' and state['active_commitment']:
                withdrawal = dict(order_id=order_id, event_id=decision_id+':withdraw', source_id=decision_id,
                                  kind='self_withdrawal', owner='kernel', observed_at=at, intensity=None,
                                  commitment_id=state['active_commitment']['commitment_id'])
                conn.execute('INSERT INTO work_conflict_signals(order_id,event_id,body) VALUES(?,?,?)',
                             (order_id,withdrawal['event_id'],_encode(withdrawal)))
                result['withdrawn_commitment'] = withdrawal
            body = _encode(result)
            conn.execute('''INSERT INTO work_conflict_choices(order_id,observation_id,choice_id,body)
                VALUES (?,?,?,?)''', (order_id, observation_id, decision_id, body))
            return json.loads(body)

    @staticmethod
    def _checkpoint(progress, expected_operations):
        """Estimate the next checkpoint's information using actual processing results."""
        if not progress:
            return dict(novelty=1., operations=expected_operations, duplicates=0, distinct=0)
        phase = progress.get('phase')
        steps = progress.get('steps', ())
        rows = [step for step in steps if 'duplicate' in step]
        duplicates = sum(step['duplicate'] is True for step in rows)
        distinct = len(rows) - duplicates
        if not rows:
            duplicates = progress.get('duplicate_rows', 0)
            distinct = max(0, progress.get('cursor', 0) - duplicates)
        # Predict a new row from observed unique and repeated rows, with one
        # prior in each class. A read-back can still settle correctness.
        novelty = (distinct + 1.) / (distinct + duplicates + 2.) if phase == 'process_row' else 1.
        if phase in ('process_row', 'assemble_output'):
            operations = 0.
        elif phase == 'read_source' or any('action' in step for step in steps):
            operations = 1.
        else:
            operations = expected_operations
        return dict(novelty=novelty, operations=operations, duplicates=duplicates, distinct=distinct,
                    phase=phase, cursor=progress.get('cursor'), total=progress.get('total'))

    @staticmethod
    def _goal_relevance(progress, means_state, session):
        """Value a plausible future means using only earlier native consequences."""
        snapshot = means_state or {}
        book = snapshot.get('private_study', {})
        entries = []
        for link in (progress or {}).get('goal_links', ()):
            if (not isinstance(link, dict) or not session or link.get('session') != session
                    or link.get('method') != SOURCE_BOUND_RECALL
                    or link.get('goal_kind') != RECALL_EXCERPT or not link.get('evidence_id')
                    or not isinstance(link.get('cue'), str) or not link['cue']
                    or not isinstance(link.get('prompt'), str) or not link['prompt'] or link['cue'] in link['prompt']):
                continue
            record = book.get('reading', {}).get(link.get('card_id'))
            index = link.get('unit_index')
            if (not record or record.get('source') != link.get('source_id')
                    or type(index) is not int or not 0 <= index < len(record['trials'])):
                continue
            trial = record['trials'][index]
            if not link.get('duplicate') and (trial['correct'] or not trial.get('misses')):
                continue
            entries.append(dict(**link, **recall_pressure(record, index)))
        prediction = forecast(snapshot, SOURCE_BOUND_RECALL, RECALL_EXCERPT) if entries else None
        for entry in entries:
            entry['value'] = 0. if entry.get('duplicate') else entry['pressure'] * prediction['value']
        best = max(entries, key=lambda entry: (entry['value'], not entry.get('duplicate')), default={})
        return dict(matched=bool(best), evidence_id=best.get('evidence_id'),
                    provisional=bool(best.get('provisional')), duplicate=bool(best.get('duplicate')),
                    forecast=prediction, opportunities=entries, value=best.get('value', 0.))

    def _delivery_reliability(self, outcomes, means_state, at, order_id):
        """Merge independently observed shared outcomes with unmatched older receipts."""
        history = (means_state or {}).get('means_experience', {})
        prior_history = {}
        for identifier, row in history.items():
            if row.get('method') != SORT_AND_VERIFY_OWNED_TEXT or row.get('goal_kind') != DELIVER_REQUESTED_ARTIFACT:
                continue
            receipt = row['receipt']
            recorded_at = receipt.get('at', receipt.get('observed_at'))
            if row.get('source_group') != order_id and (
                    type(recorded_at) not in (int, float) or recorded_at <= at):
                prior_history[identifier] = row
        prediction = forecast({'means_experience': prior_history},
                              SORT_AND_VERIFY_OWNED_TEXT, DELIVER_REQUESTED_ARTIFACT)
        shared = prediction['attainment']
        represented = set()
        represented_groups = set()
        for row in (*prediction['receipts'], *prediction['non_opportunity_receipts']):
            receipt = row['receipt']
            represented.update(receipt[key] for key in ('id', 'receipt_id', 'work_receipt_id')
                               if isinstance(receipt.get(key), str))
            if row.get('source_group'):
                represented_groups.add(row['source_group'])

        legacy = {}
        for item in outcomes:
            receipt = item['receipt_id']
            group = item['order_id']
            result = item['outcome']
            if receipt in represented or group in represented_groups or result.get('status') == 'already_complete':
                continue
            current = legacy.setdefault(group, dict(source_group=group, receipt_ids=[], observed_at=0.,
                                                    observed_outcomes=set()))
            current['receipt_ids'].append(receipt)
            current['observed_at'] = max(current['observed_at'], item['observed_at'])
            if type(result.get('verified')) is bool:
                current['observed_outcomes'].add(result['verified'])
        legacy_groups = []
        for item in legacy.values():
            outcomes_set = item.pop('observed_outcomes')
            label = ('achieved' if outcomes_set == {True} else 'failed' if outcomes_set == {False}
                     else 'conflicting' if outcomes_set else 'unknown')
            legacy_groups.append(dict(**item, outcome=label))
        groups = [*shared['groups'], *legacy_groups]
        known = sorted((group for group in groups if group['outcome'] in ('achieved', 'failed')),
                       key=lambda group: group['observed_at'] or 0.)
        weights = [.85 ** age for age in reversed(range(len(known)))]
        supported = sum(weight for group, weight in zip(known, weights) if group['outcome'] == 'achieved')
        prior_successes, prior_failures = self.POLICY['prior_successes'], self.POLICY['prior_failures']
        value = (supported + prior_successes) / (sum(weights) + prior_successes + prior_failures)
        return dict(
            value=value, shared_attainment=shared, legacy_groups=legacy_groups,
            matched_work_receipts=sorted(represented.intersection(item['receipt_id'] for item in outcomes)),
            shared_non_opportunity_receipts=[
                row['receipt'].get('work_receipt_id') or row['receipt'].get('id') or row['receipt'].get('receipt_id')
                for row in prediction['non_opportunity_receipts']
            ],
            legacy_preexisting_receipts=[item['receipt_id'] for item in outcomes
                                         if item['outcome'].get('status') == 'already_complete'],
            successes=sum(group['outcome'] == 'achieved' for group in groups),
            failures=sum(group['outcome'] == 'failed' for group in groups),
            unknown=sum(group['outcome'] == 'unknown' for group in groups),
            conflicting=sum(group['outcome'] == 'conflicting' for group in groups),
        )

    @staticmethod
    def _registration_exposure(conn, order, peer, session, task_kind, at):
        result = dict(scope='observed_local_workbench_registration_as_of_decision', registered_orders=[],
                      eligible_orders=[], trials=0, registered=0, rate=None, current=None)
        if not peer or not session or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='resident_dependent_work' AND type='table'").fetchone():
            return result
        oid = order['order_id']
        registrations = {}
        for candidate, task_id, source_id, status, requested, unavailable, attempt in conn.execute("""
            SELECT order_id,task_id,source_id,status,json_extract(body,'$.requested_at'),
                   json_extract(body,'$.first_not_ready_at'),json_extract(body,'$.attempts')
            FROM resident_dependent_work
            WHERE session=? AND actor_id=? AND json_extract(body,'$.peer_id')=?
              AND json_extract(body,'$.task_kind')=? AND json_extract(body,'$.requested_at')<=?
            ORDER BY json_extract(body,'$.requested_at'),task_id""", (session, peer, peer, task_kind, at)):
            registrations.setdefault(candidate, dict(task_id=task_id, source_id=source_id, status=status,
                requested_at=requested, first_not_ready_at=unavailable, attempt=attempt))
        result['current'] = registrations.pop(oid, None)
        # Only the observable local route is measured. Membership comes
        # from the upstream agenda, independently of downstream logging.
        for prior, status, offered_at, finished_at in conn.execute("""
            SELECT a.id,a.status,json_extract(o.body,'$.offered_at'),CASE a.status
                WHEN 'done' THEN (SELECT MIN(json_extract(f.body,'$.observed_at')) FROM resident_work_feedback f
                    JOIN resident_work_decisions d ON d.decision_id=f.decision_id
                    WHERE d.order_id=a.id AND d.choice='accept')
                WHEN 'declined' THEN (SELECT MIN(json_extract(c.body,'$.observation.observed_at'))
                    FROM work_conflict_choices c WHERE c.order_id=a.id AND json_extract(c.body,'$.decision')='decline')
                END AS finished_at
            FROM resident_inventory_agenda a JOIN resident_work_orders o ON o.order_id=a.id
            WHERE a.session=? AND a.id<>? AND a.status IN ('done','declined')
              AND json_extract(o.body,'$.payload.session')=a.session
              AND json_extract(o.body,'$.payload.actor_id')=?
              AND json_extract(o.body,'$.work_kind')=?
              AND coalesce(json_extract(o.body,'$.payload.dependent_task_kind'),?)=?
              AND json_extract(o.body,'$.offered_at')<=?
            ORDER BY json_extract(o.body,'$.offered_at'),a.id""",
                (session, oid, peer, order['work_kind'], TASK_KIND, task_kind, at)):
            if finished_at is None or finished_at > at:
                continue
            registration = registrations.get(prior)
            exposure = dict(order_id=prior, agenda_status=status, offered_at=offered_at, terminal_observed_at=finished_at,
                            registration_source_id=registration['source_id'] if registration else None)
            result['eligible_orders'].append(exposure)
            if registration:
                result['registered_orders'].append(prior)
        result['trials'] = len(result['eligible_orders'])
        result['registered'] = len(result['registered_orders'])
        if result['trials']:
            result['rate'] = result['registered'] / result['trials']
        return result

    def _relationship_prediction(self, conn, order, state, sample, means_state, policy):
        owner = means_state or {}
        payload = order['payload']
        peer, session = payload.get('actor_id'), payload.get('session')
        orientation = next((relation for relation in owner.get('relations', ())
                            if owner.get('self_id') and relation.get('subject') == owner['self_id']
                            and relation.get('predicate') == 'values' and relation.get('value') == 'connection'
                            and orientation_row(owner, relation) and relation.get('source_id')
                            and relation.get('status', 'active') == 'active'
                            and relation.get('mode') != 'hypothesis'), None)
        task_kind = payload.get('dependent_task_kind', TASK_KIND if order['work_kind']=='numbered_inventory'
                                else order['work_kind'])
        context = dict(order_id=order['order_id'], observed_at=sample['observed_at'],
                       peer_id=peer, task_kind=task_kind,
                       commitment_active=bool(state['active_commitment']), released=bool(state['release']),
                       urge_active=bool(state['urge']))
        if orientation:
            context.update(concern_id=orientation.get('id') or 'values:connection',
                           concern_source_id=orientation['source_id'])
        exposure = self._registration_exposure(conn, order, peer, session, task_kind, sample['observed_at'])
        current = exposure['current']
        if current:
            context['registration_evidence_id'] = current['source_id']
            if current['status']=='waiting' and current['first_not_ready_at'] is not None:
                first = conn.execute("""SELECT attempt FROM resident_dependent_work_observations
                    WHERE task_id=? AND observed_at=? AND status='waiting'""",
                    (current['task_id'], current['first_not_ready_at'])).fetchone()
                if first:
                    context.update(waiting_since=current['first_not_ready_at'],
                                   waiting_evidence_id=f"{current['task_id']}:{first[0]}")
        observations = owner.get('relational_action_experience', {}).get('episodes', {})
        compatible = [episode for episode in observations.values() if peer and session and orientation
                      and episode.get('session') == session and episode.get('peer_id') == peer
                      and episode.get('task_kind') == context['task_kind']]
        progress = dict(sample['work_progress'] or {})
        if compatible and progress.get('phase') == 'process_row' and 'total' not in progress:
            oid = order['order_id']
            if oid not in self._current_row_count and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='interruptible_inventory' AND type='table'").fetchone():
                row = conn.execute("""SELECT json_array_length(state_json,'$.source_lines')
                    FROM interruptible_inventory WHERE work_id=?""", (oid,)).fetchone()
                self._current_row_count = {oid: row[0]} if row else {}
            progress['total'] = self._current_row_count.get(oid)
        forecast = predict_relationship(compatible, relationship=context, progress=progress,
            defer_seconds=sample.get('choice_interval_seconds', policy['rest_horizon_seconds']))
        raw = forecast['value']
        weight = 1. if current else exposure['rate']
        if current and current['status'] in ('used','unavailable','invalid'):
            weight = 0.
        return {**forecast, 'value': raw * weight if weight is not None else 0.,
                'conditional_wait_relief': raw, 'registration_weight': weight, 'registration_exposure': exposure}

    def _appraise(self, conn, order, state, sample, means_state=None):
        at, reserve = sample['observed_at'], sample['reserve']
        payload = order['payload']
        personal = sample['personal']
        occupied = bool(sample['attention'].get('occupied'))
        work_id = 'work:' + order['work_kind']
        outcomes = list(self._outcomes(conn, order['work_kind'], at, order['order_id'], payload.get('session')))
        traces = [item['trace'] for item in outcomes if item['outcome'].get('status') != 'already_complete']
        policy = self.POLICY
        # Estimate the effect of passing the next choice opportunity. The
        # forecast does not prescribe how long the resident will keep resting.
        interval = sample.get('choice_interval_seconds', policy['rest_horizon_seconds'])
        delivery = self._delivery_reliability(outcomes, means_state, at, order['order_id'])
        reliability = delivery['value']
        measured_costs = [item['outcome']['operation_cost'] for item in outcomes
                          if type(item['outcome'].get('operation_cost')) in (int, float)
                          and 0 <= item['outcome']['operation_cost'] < math.inf]
        expected_cost = (sum(measured_costs) / len(measured_costs)
                         if measured_costs else policy['initial_operations'])
        checkpoint = self._checkpoint(sample['work_progress'], expected_cost)
        goal_link = self._goal_relevance(sample['work_progress'], means_state, payload.get('session'))
        required_reserve = checkpoint['operations'] / sample['capacity_operations']
        shortage = max(0., required_reserve - reserve)
        frame = {'sensed': [0., reserve], 'cue': [0. if payload.get('optional') else .25],
                 'available': [work_id] if not occupied and checkpoint.get('phase') != 'done' else []}
        substrate = {'setpoints': [1., 1.], 'retention': .85, 'bandwidth': .35,
                     'traces': traces, 'sequence': max((t['sequence'] for t in traces), default=0)}
        appraisal = PrimaryProcess.appraise(substrate, frame, [{'id': work_id, 'effort_cost': .02}])
        ready = 0.
        deadline = payload.get('deadline_seconds')
        if type(deadline) in (int, float) and 0 < deadline < math.inf:
            remaining = order['offered_at'] + deadline - at
            ready = max(0., 1. - remaining / deadline) if remaining >= 0 else 0.
        urge = state['urge']['intensity'] if state['urge'] else 0.
        lost_choice = urge if not state['autonomy'] else 0.
        relationship = self._relationship_prediction(conn, order, state, sample, means_state, policy)
        opportunities = self._past_opportunities(conn, order, sample, lost_choice)
        evidence = dict(outcome_receipts=[item['receipt_id'] for item in outcomes], successes=delivery['successes'],
                        failures=delivery['failures'], reliability=reliability, delivery_attainment=delivery,
                        expected_operations=expected_cost, effort_source='measured' if measured_costs else 'engineering_prior',
                        reserve_shortage=shortage, native_attention=sample['attention'],
                        checkpoint=checkpoint, goal_relevance=goal_link, engineering_priors=policy,
                        choice_interval_seconds=interval,
                        observed_opportunity_cost_association=opportunities, relationship_expectation=relationship)
        scores = []

        def add(action, parts, source_id=None):
            scores.append(dict(action=action, source_id=source_id, components=parts, value=sum(parts.values())))

        recovered = (1. - reserve) * -math.expm1(-interval / sample['recovery_seconds'])
        rest_relief = .5 * ((1. - reserve) ** 2 - (1. - reserve - recovered) ** 2)
        add('rest', {'capacity_recovery': rest_relief},
            sample['attention'].get('evidence', {}).get('transition_id') or sample['last_receipt'])
        if not occupied and personal and personal.get('available'):
            add('personal', {'native_goal_appraisal': personal['value']}, personal['source_id'])
        if appraisal.get('candidates'):
            work = appraisal['candidates'][0]
            novelty = checkpoint['novelty']
            exploration = work['exploration']
            familiarity = work['familiarity']
            evidence['cross_order_exploration'] = dict(familiarity=familiarity, with_familiarity=exploration,
                                                        without_familiarity=exploration * (1. + familiarity))
            # Channel 0 measures whether the ordered artifact was delivered.
            # Passage of time can replenish channel 1 even during a failure.
            # Replenishment is not a benefit caused by choosing the work.
            delivered = max(0., min(1., work['predicted_change'][0]))
            delivery_value = .5 * (1. - (1. - delivered)**2) * novelty
            effort = (sample.get('work_progress') or {}).get('repeated_effort') or {}
            fatigue_cost = effort.get('cost', 0.)
            peer = peer_goal_valuation(conn, means_state or {}, order, at)
            reluctance = intention_resistance(conn, means_state or {}, order, sample)
            evidence['peer_goal_valuation'] = peer
            evidence['intention_resistance'] = reluctance
            evidence['delivery_appraisal'] = dict(delivery_change=delivered, value=delivery_value,
                raw_multichannel_relief=work['expected_relief'], source=order['source_id'])
            add('work', {'experienced_relief': delivery_value,
                         'exploration': exploration * novelty,
                         'goal_relevance': goal_link['value'],
                         'investment_cost': -work['effort_cost'], 'capacity_shortage': -shortage,
                         'repeated_effort': -fatigue_cost, 'intention_resistance': -reluctance['cost'],
                         'peer_goal_alignment': delivery_value * peer['alignment'],
                         'deadline_consequence': policy['deadline_weight'] * ready * reliability,
                         'relation_wait_relief': relationship['value'],
                         'request_salience': policy['request_weight'] * urge * reliability,
                         'autonomy_cost': -policy['autonomy_weight'] * lost_choice,
                         'observed_opportunity_cost_association': -opportunities['value']}, order['source_id'])
            # Closing an optional request gives up its future benefit. Merely
            # being tired need not make closing better than taking a break.
            pledge = state['active_commitment']
            # A voluntary pledge retains the advantage the resident saw when
            # adopting it. It remains possible to withdraw it explicitly.
            pledge_value = max(0., pledge['value']) if pledge else 0.
            closable = payload.get('optional') is True or bool(opportunities['value'] or reluctance['cost'])
            outside = max(scores[:-1], key=lambda row:row['value'])
            residual_cost = cost_after_pause(effort, interval)
            holding_cost = opportunities['value'] + reluctance['cost']
            components = scores[-1]['components']
            def options_without(omit=(), *, intrinsic=False):
                parts = {key:value for key,value in components.items() if key not in omit}
                choices = [dict(action=x['action'], value=sum(v for k,v in x['components'].items() if k not in omit))
                           for x in scores if x['action'] not in ('work','decline')]
                choices.append(dict(action='work', value=sum(parts.values())))
                drop = None
                if closable and not intrinsic:
                    # Following a pause, temporary exposure decays, whereas
                    # an outstanding incompatible intention can still matter.
                    remaining = 0. if 'repeated_effort' in omit else residual_cost
                    future_work = sum(parts.values()) - parts.get('repeated_effort',0.) - remaining
                    durable = holding_cost - (reluctance['cost'] if 'intention_resistance' in omit else 0.)
                    drop = dict(current_alternative=outside['value'], witnessed_conflict=durable,
                                withdrawn_pledge=-pledge_value,
                                relinquished_option=-max(0., future_work))
                    choices.append(dict(action='decline', value=sum(drop.values())))
                return dict(decision=max(choices,key=lambda row:row['value'])['action'],candidates=choices), drop
            full, drop = options_without()
            if drop is not None:
                add('decline', drop, order['source_id'])
            external_terms = ('experienced_relief','deadline_consequence','relation_wait_relief',
                              'request_salience','autonomy_cost','observed_opportunity_cost_association',
                              'peer_goal_alignment')
            own, _ = options_without((*external_terms,'repeated_effort','capacity_shortage','capacity_recovery'), intrinsic=True)
            unprompted, _ = options_without(external_terms,intrinsic=True)
            own_work = next(x['value'] for x in own['candidates'] if x['action']=='work')
            own_personal = next((x['value'] for x in own['candidates'] if x['action']=='personal'), None)
            evidence['agency'] = dict(
                intrinsic_comparison=own, competing_goal_id=personal.get('id') if own_personal is not None else None,
                competing_goal_source=personal.get('source_id') if own_personal is not None else None,
                goal_margin_before_load_and_request=own_work-own_personal if own_personal is not None else None,
                outside_reasons_changed_work=(full['decision']=='work' and unprompted['decision']=='personal'),
                projected_effort_after_pause=residual_cost,
                without_repetition=options_without(('repeated_effort',))[0],
                without_peer_alignment=options_without(('peer_goal_alignment',))[0],
                without_inferred_resistance=options_without(('intention_resistance',))[0],
                without_external_reasons=unprompted)
            relationship['without_history'] = options_without(('relation_wait_relief',))[0]
        else:
            relationship['without_history'] = dict(decision=max(scores,key=lambda x:x['value'])['action'],
                candidates=[dict(action=x['action'],value=x['value']) for x in scores])
        return appraisal, scores, evidence

    def _follow_through(self, conn, order, sample, reliability):
        session = order['payload'].get('session')
        if not session or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='interruptible_inventory' AND type='table'").fetchone():
            return forecast_follow_through((), reliability)
        at = sample['observed_at']
        candidates = conn.execute("""SELECT p.order_id,p.body FROM work_conflict_commitments p
            JOIN resident_work_orders o ON o.order_id=p.order_id
            WHERE p.order_id<>? AND json_extract(o.body,'$.payload.session')=?
              AND json_extract(o.body,'$.work_kind')=? AND json_extract(o.body,'$.payload.optional')=1
              AND json_extract(p.body,'$.decision')='commit' AND json_extract(p.body,'$.owner')='kernel'
              AND json_extract(p.body,'$.observed_at')<? ORDER BY p.seq""",
            (order['order_id'], session, order['work_kind'], at))
        episodes = []
        has_agenda_observations = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='resident_inventory_observations' AND type='table'").fetchone()
        if not has_agenda_observations:
            return forecast_follow_through((), reliability)
        for oid, body in candidates:
            promise = json.loads(body)
            origin = conn.execute('SELECT body FROM work_conflict_choices WHERE order_id=? AND choice_id=?',
                                  (oid, promise['decision_id'])).fetchone()
            if not origin or (json.loads(origin[0]).get('commitment_decision') or {}).get('commitment_id') != promise['commitment_id']:
                continue
            choices = [json.loads(row[0]) for row in conn.execute("""SELECT body FROM work_conflict_choices
                WHERE order_id=? AND json_extract(body,'$.observation.observed_at')>?
                  AND json_extract(body,'$.observation.observed_at')<=? ORDER BY seq""",
                (oid, promise['observed_at'], at))]
            if not any(choice['decision']=='personal' for choice in choices):
                continue
            signals = self._rows(conn, 'work_conflict_signals', oid)
            if not any(signal['event_id']==promise['opportunity_id'] and signal['kind']=='commitment_opportunity'
                       and signal['observed_at'] <= promise['observed_at'] for signal in signals):
                continue
            for event_id, observed_at in conn.execute("""SELECT id,json_extract(body,'$.received')
                FROM resident_inventory_observations WHERE order_id=? AND kind='control'
                  AND json_extract(body,'$.kind')='reconsider'
                  AND json_extract(body,'$.received')<=?""", (oid, at)):
                signals.append(dict(event_id=event_id, observed_at=observed_at, kind='reconsider'))
            checkpoint = conn.execute("SELECT state_json FROM interruptible_inventory WHERE work_id=?",
                                      (oid,)).fetchone()
            steps = json.loads(checkpoint[0])['steps'] if checkpoint else []
            episodes.append(witnessed_episode(oid, promise, choices, signals, self.get(oid)['feedback'], steps, at))
        return forecast_follow_through(episodes, reliability)

    def _consider_commitment(self, conn, choice_id, order, state, sample, scores, evidence):
        opportunity = state['pending_opportunity']
        if not opportunity or state['urge'] and not state['autonomy'] or order['payload'].get('optional') is not True:
            return None
        work = next((c for c in scores if c['action'] == 'work'), None)
        if work is None:
            return None
        alternative = max(c['value'] for c in scores if c['action'] != 'work')
        reliability = evidence['reliability']
        competing_personal = any(c['action']=='personal' and c['value']>0. for c in scores)
        follow_through = self._follow_through(conn, order, sample, reliability) if competing_personal else None
        forecast = follow_through['reliability'] if follow_through else reliability
        base_risk = -self.POLICY['promise_risk_weight'] * (1. - reliability)
        # A binding promise has a cost if the known route is unreliable or
        # consumes limited reserve. Compare against keeping options open.
        parts = dict(uncommitted_work=work['value'], alternative=-alternative,
                     delivery_risk=-self.POLICY['promise_risk_weight'] * (1. - forecast),
                     resource_risk=-evidence['reserve_shortage'])
        value = sum(parts.values())
        base_value = sum({**parts, 'delivery_risk': base_risk}.values())
        result = dict(commitment_id='work_commitment_' + uuid.uuid4().hex, decision_id=choice_id,
                      decision='commit' if value > 0. else 'decline', opportunity_id=opportunity['event_id'],
                      source_id=opportunity['source_id'], order_id=order['order_id'],
                      observed_at=sample['observed_at'], components=parts, value=value, owner='kernel',
                      follow_through_expectation=follow_through,
                      without_follow_through_history=dict(delivery_risk=base_risk, value=base_value,
                          decision='commit' if base_value > 0. else 'decline'),
                      reason='promise_supported_over_open_options' if value > 0 else 'keep_options_open')
        conn.execute('''INSERT INTO work_conflict_commitments(order_id,opportunity_id,choice_id,body)
            VALUES (?,?,?,?)''', (order['order_id'], opportunity['event_id'], choice_id, _encode(result)))
        return result
