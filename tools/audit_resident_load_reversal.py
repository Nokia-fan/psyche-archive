"""Read-only audit of consecutive inventory work and recovery after a pause or failure."""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from psyche.primary_process import PrimaryProcess, deficit, energy


DATABASE = ROOT / 'runtime_data/language-calibration/instance/db/psyche_history.db'
DESK = DATABASE.parent.parent / 'workspace/text-file-desk'


def notes(values):
    ordered = sorted(values)
    if not ordered:
        return dict(n=0, median_seconds=None, range_seconds=None, middle_half_seconds=None)

    def percentile(fraction):
        position = (len(ordered) - 1) * fraction
        low, high = math.floor(position), math.ceil(position)
        return ordered[low] + (position - low) * (ordered[high] - ordered[low])

    return dict(n=len(ordered), median_seconds=median(ordered), range_seconds=[ordered[0], ordered[-1]],
                middle_half_seconds=[percentile(.25), percentile(.75)])


def load(value):
    return json.loads(value) if value else {}


def owned_bytes(root, name):
    if not isinstance(name, str) or not name or Path(name).name != name:
        return None
    path = root / name
    try:
        if path.resolve().parent == root.resolve():
            return path.read_bytes()
    except OSError:
        pass
    return None


def hash_bytes(value):
    return hashlib.sha256(value).hexdigest() if value is not None else None


def interval_at(start, end):
    return end - start if type(start) in (float, int) and type(end) in (float, int) and end >= start else None


def gap_rows(choices, steps):
    consecutive, boundary = [], []
    previous = None
    nonwork = []
    for choice in choices:
        sample = choice['observation']
        index = (sample.get('work_progress') or {}).get('step_count')
        if choice['decision']!='work':
            nonwork.append(choice['decision'])
            continue
        if type(index) is not int or not 0 <= index < len(steps):
            continue
        step = steps[index]
        if step.get('step_id') != index + 1 or sample['observed_at'] > step['started_at']:
            continue
        if previous:
            elapsed = interval_at(previous['started_at'], step['started_at'])
            idle = interval_at(previous['finished_at'], step['started_at'])
            if elapsed is not None and idle is not None:
                entry = dict(previous_step=previous['step_id'], next_step=step['step_id'],
                             start_to_start_seconds=elapsed, no_checkpoint_execution_seconds=idle,
                             intervening_choices=nonwork)
                (boundary if nonwork or step['step_id']!=previous['step_id']+1 else consecutive).append(entry)
        previous, nonwork = step, []
    return consecutive, boundary


def read_round(db, session, fixture, desk):
    oid = fixture['order_id']
    row = db.execute("""SELECT o.body,a.session,a.status,i.state_json FROM resident_work_orders o
        LEFT JOIN resident_inventory_agenda a ON a.id=o.order_id
        LEFT JOIN interruptible_inventory i ON i.work_id=o.order_id WHERE o.order_id=?""", (oid,)).fetchone()
    if not row:
        return dict(name=fixture['name'], order_id=oid, status='not_observed',
                    expected_valid=fixture.get('valid')), [], []
    order, agenda_session, status, raw_checkpoint = row
    offer, checkpoint = load(order), load(raw_checkpoint)
    steps = checkpoint.get('steps', [])
    payload = offer['payload']
    bound = (agenda_session==session==payload.get('session')
             and payload.get('source')==fixture['source'] and payload.get('destination')==fixture['destination'])
    receipts = [load(row[0]) for row in db.execute("""SELECT f.body FROM resident_work_feedback f
        JOIN resident_work_decisions d ON d.decision_id=f.decision_id AND d.choice='accept'
        WHERE d.order_id=? ORDER BY f.seq""", (oid,))]
    choices = [load(row[0]) for row in db.execute('SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq', (oid,))]
    source, destination = (owned_bytes(desk,fixture[k]) for k in ('source','destination'))
    raw, expected = (fixture.get(k) for k in ('raw','expected'))
    wire_raw = raw.encode('utf-8') if isinstance(raw,str) else None
    wire_expected = expected.encode('utf-8') if isinstance(expected,str) else None
    source_lines = source.decode('utf-8-sig', errors='replace').splitlines() if source is not None else []
    nonempty = [step for step in steps if step['phase']=='process_row' and
                (step.get('number') is not None or (1 <= step.get('source_line',0) <= len(source_lines)
                 and source_lines[step['source_line']-1].strip()))]
    planned_lines = (wire_raw.decode('utf-8-sig').splitlines() if wire_raw is not None else source_lines)
    if payload.get('header') is not None:
        planned_lines = planned_lines[1:]
    planned_nonempty = sum(bool(line.strip()) for line in planned_lines)
    split = (planned_nonempty+1)//2
    durations = lambda rows: [step['finished_at']-step['started_at'] for step in rows]
    consecutive, boundary = gap_rows(choices, steps)
    phase_counts = Counter(step['phase'] for step in steps)
    commands = [
        {key:step.get(key) for key in ('step_id','phase','name','action','exit_code',
                                      'operation_started_at','operation_finished_at','source_digest')}
        for step in steps if 'action' in step
    ]
    outcome = receipts[-1]['outcome'] if receipts else {}
    readback = outcome.get('readback_text')
    archival_readback = readback.encode('utf-8') if isinstance(readback,str) else None
    disk_matches = destination==wire_expected if wire_expected is not None else None
    receipt_matches = archival_readback==wire_expected if wire_expected is not None else None
    row_accuracy = None
    if wire_expected is not None and destination is not None:
        actual_rows, expected_rows = destination.splitlines(), wire_expected.splitlines()
        matches = sum(a == b for a,b in zip(actual_rows,expected_rows))
        denominator = max(len(actual_rows),len(expected_rows))
        row_accuracy = dict(matching_ordered_rows=matches, actual_rows=len(actual_rows),
                            expected_rows=len(expected_rows), compared_positions=denominator,
                            rate=matches/denominator if denominator else None)
    evidence = []
    for receipt in receipts:
        trace = receipt.get('trace') or {}
        before, after = trace.get('before'), trace.get('after')
        reconstructed = (energy(deficit([1.,1.], before))-energy(deficit([1.,1.],after))
                         if before is not None and after is not None else None)
        evidence.append(dict(receipt_id=receipt['receipt_id'], decision_id=receipt['decision_id'],
                             observed_at=receipt['observed_at'], verified=receipt['outcome'].get('verified'),
                             outcome_status=receipt['outcome'].get('status'), geometry=receipt.get('geometry'),
                             relief=trace.get('relief'), independently_recomputed_relief=reconstructed,
                             trace_receipt_matches=trace.get('receipt_id')==receipt['receipt_id'],
                             source_still_matches_worker_digest=bool(source is not None and
                                                                hash_bytes(source)==checkpoint.get('source_digest')),
                             independent_destination_matches_expected=disk_matches,
                             receipt_readback_matches_expected=receipt_matches,
                             before=before, after=after))
    controls = [{'kind':kind,'at':at,'body':load(body)} for kind,at,body in db.execute("""
        SELECT kind,at,body FROM resident_inventory_observations WHERE order_id=?
        AND kind IN ('control','native_progress') ORDER BY at,id""",(oid,))]
    choices_counts = dict(Counter(choice['decision'] for choice in choices))
    non_work = [dict(id=choice['decision_id'], action=choice['decision'],
                     observed_at=choice['observation']['observed_at'],
                     phase=(choice['observation'].get('work_progress') or {}).get('phase'))
                for choice in choices if choice['decision']!='work']
    verified_success = bool(bound and outcome.get('verified') is True and disk_matches and receipt_matches
                            and any(cmd['phase']=='readback_destination' and cmd['exit_code']==0 for cmd in commands))
    actual_start = steps[0]['started_at'] if steps else None
    actual_end = steps[-1]['finished_at'] if steps else None
    return dict(name=fixture['name'], order_id=oid, status=status, session_and_fixture_bound=bound,
                expected_valid=fixture.get('valid'), offered_at=offer['offered_at'],
                first_work_at=actual_start, last_step_at=actual_end, elapsed_work_envelope_seconds=interval_at(actual_start,actual_end),
                first_choice_at=choices[0]['observation']['observed_at'] if choices else None,
                last_receipt_at=receipts[-1]['observed_at'] if receipts else None,
                source_sha256=hash_bytes(source), fixture_raw_sha256=hash_bytes(wire_raw),
                output_sha256=hash_bytes(destination), expected_sha256=hash_bytes(wire_expected),
                fixture_matches_source=source==wire_raw if wire_raw is not None else None,
                exact_output_bytes=disk_matches, archived_readback_exact=receipt_matches, ordered_row_accuracy=row_accuracy,
                failure_without_output=outcome.get('verified') is False and destination is None,
                verified_correct_delivery=verified_success,
                receipts=evidence, planned_nonempty_rows=planned_nonempty,
                nonempty_row_execution=notes(durations(nonempty)),
                early_nonempty_execution=notes(durations(nonempty[:split])),
                late_nonempty_execution=notes(durations(nonempty[split:])),
                continuous_work_start_intervals=notes([r['start_to_start_seconds'] for r in consecutive]),
                continuous_between_steps_no_execution=notes([r['no_checkpoint_execution_seconds'] for r in consecutive]),
                interrupted_gaps=boundary, continuous_intervals=consecutive,
                total_step_execution_seconds=sum(durations(steps)),
                phase_execution={phase:notes(durations([s for s in steps if s['phase']==phase])) for phase in phase_counts},
                phase_counts=dict(phase_counts), extra_phase_occurrences={
                    key:value-1 for key,value in phase_counts.items() if key!='process_row' and value>1},
                command_failures=[cmd for cmd in commands if cmd['exit_code']!=0
                                  and not (cmd['phase']=='inspect_destination' and cmd['exit_code']==4)],
                commands=commands, choices_counts=choices_counts, other_choices=non_work, control_and_native=controls,
                raw_steps=steps), choices, receipts


def trace_catalog(db):
    return {receipt['receipt_id']: receipt for receipt in
            (load(row[0]) for row in db.execute('SELECT body FROM resident_work_feedback ORDER BY seq'))}


def isolate_failure(choices, failure, catalog):
    evidence = []
    for choice in choices:
        appraisal = choice['appraisal']
        audit = choice['evaluation_evidence']
        known = audit.get('outcome_receipts', [])
        if failure['observed_at'] > choice['observation']['observed_at'] or failure['receipt_id'] not in known:
            continue
        recalled = {record['receipt_id'] for record in appraisal.get('awakened', [])}
        item = dict(decision_id=choice['decision_id'], action=choice['decision'],
                    observed_at=choice['observation']['observed_at'], recalled=failure['receipt_id'] in recalled,
                    failure_receipt_id=failure['receipt_id'], observed_successes=audit.get('successes'),
                    observed_failures=audit.get('failures'), reliability=audit.get('reliability'),
                    scope='isolated PrimaryProcess trace removal; social, cost and reliability components held fixed')
        evidence.append(item)
        work = next((row for row in choice['candidates'] if row['action']=='work'),None)
        if not work or not appraisal.get('candidates'):
            item['replay_limitation']='no_available_work_candidate'
            continue
        traces = [catalog[r]['trace'] for r in known if r in catalog and catalog[r].get('trace')
                  and catalog[r]['outcome'].get('status')!='already_complete']
        if not traces or len(set(r for r in known if r not in catalog)):
            item['replay_limitation']='missing_trace_evidence'
            continue
        p = dict(setpoints=[1.,1.], retention=.85, bandwidth=.35, traces=traces,
                 sequence=max(t['sequence'] for t in traces))
        aid = appraisal['candidates'][0]['actuator_id']
        reserve = choice['observation']['reserve']
        for cue in ([0.], [.25]):
            frame = {'sensed':[0.,reserve], 'cue':cue, 'available':[aid]}
            original = PrimaryProcess.appraise(p, frame, [{'id':aid,'effort_cost':.02}])
            if original.get('candidates')==appraisal['candidates']:
                break
        else:
            item['replay_limitation']='full_trace_reconstruction_did_not_reproduce_logged_raw_appraisal'
            continue
        removed = {**p, 'traces':[trace for trace in traces if trace['receipt_id']!=failure['receipt_id']]}
        alternative = PrimaryProcess.appraise(removed,frame,[{'id':aid,'effort_cost':.02}])['candidates'][0]
        novelty = audit['checkpoint']['novelty']
        base = work['components']
        substituted = {**base, 'experienced_relief':alternative['expected_relief']*novelty,
                       'exploration':alternative['exploration']*novelty}
        if 'delivery_appraisal' in audit:
            achieved = max(0., min(1., alternative['predicted_change'][0]))
            substituted['experienced_relief'] = .5 * (1.-(1.-achieved)**2) * novelty
            substituted['peer_goal_alignment'] = substituted['experienced_relief'] * audit['peer_goal_valuation']['alignment']
        item.update(logged_relief=base['experienced_relief'], without_failure_trace_relief=substituted['experienced_relief'],
                    logged_exploration=base['exploration'], without_failure_trace_exploration=substituted['exploration'])
        if any(c['action']=='decline' for c in choice['candidates']):
            item['replay_limitation']='decline shares completion value; no full rank inference'
        else:
            options = [(c['action'],sum(substituted.values()) if c['action']=='work' else c['value'])
                       for c in choice['candidates']]
            item['without_failure_trace_choice']=max(options,key=lambda option:option[1])[0]
            item['isolated_rank_changed']=item['without_failure_trace_choice']!=choice['decision']
    return evidence


def pause_evidence(db, session, before, after):
    if not before or not after or not before.get('last_step_at') or not after.get('offered_at'):
        return None
    start, stop = before['last_step_at'], after['offered_at']
    arrivals = [
        order['order_id'] for order in (load(row[0]) for row in db.execute("""SELECT body FROM resident_work_orders
        WHERE json_extract(body,'$.payload.session')=? AND json_extract(body,'$.offered_at')>?
        AND json_extract(body,'$.offered_at')<? ORDER BY rowid""",(session,start,stop)))
    ]
    mail = [dict(source=row[0],received=row[1],status=row[2]) for row in db.execute("""
        SELECT source,received,status FROM conversation_mail WHERE received>? AND received<?
        ORDER BY received,seq""",(start,stop))]
    return dict(from_checkpoint_completion_at=start, preceding_receipt_at=before.get('last_receipt_at'),
                next_offer_at=stop, next_work_at=after.get('first_work_at'),
                no_new_order_window_seconds=interval_at(start,stop),
                after_receipt_to_offer_seconds=interval_at(before.get('last_receipt_at'),stop),
                receipt_to_first_work_seconds=interval_at(before.get('last_receipt_at'),after.get('first_work_at')),
                protocol_75_seconds_met=stop-start>=75., intervening_session_orders=arrivals,
                intervening_mail=mail)


def report(protocol, db_path, desk):
    session = protocol['session']
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2.)) as db:
        db.execute('BEGIN')
        rounds = [read_round(db,session,fixture,desk) for fixture in protocol['rounds']]
        by_name = {result['name']:result for result, _, _ in rounds}
        pause = pause_evidence(db,session,by_name.get(protocol.get('pause_after','A2')),
                               by_name.get(protocol.get('pause_before','A3')))
        catalog = trace_catalog(db)
        replay = []
        for index,(result,_,receipts) in enumerate(rounds):
            if result.get('expected_valid') is False:
                for failure in receipts:
                    if failure['outcome'].get('verified') is False:
                        for later,choices,_ in rounds[index+1:]:
                            replay.append(dict(failed_round=result['name'], later_round=later['name'],
                                               comparisons=isolate_failure(choices,failure,catalog)))
        starts = [result['offered_at'] for result,_,_ in rounds if result.get('offered_at')]
        ends = [result.get('last_receipt_at') or result.get('last_step_at') for result,_,_ in rounds]
        ends = [end for end in ends if end is not None]
        native = ([dict(id=row[0],kind=row[1],at=row[2],detail=load(row[3])) for row in db.execute("""
            SELECT id,kind,created_at,detail_json FROM kernel_transitions
            WHERE session_id=? AND created_at BETWEEN ? AND ? AND kind IN
                ('private_study_advanced','mind_blank_started','mind_blank_ended','quiet_memory_shifted')
            ORDER BY created_at,rowid""",(session,min(starts),max(ends)))] if starts and ends else [])
    reports = [row for row,_,_ in rounds]
    good = [row for row in reports if row.get('expected_valid') is True]
    observed_good = [row for row in good if row.get('last_receipt_at')]
    verified = sum(bool(row.get('verified_correct_delivery')) for row in good)
    matched_rows = [by_name[name] for name in ('A1','A2','A3','A4') if name in by_name]
    loads = [row.get('source_sha256') for row in matched_rows]
    return dict(session=session, database=str(db_path), access='mode=ro', durations_unit='seconds',
                rounds=reports, observed_pause=pause, native_timestamps=native,
                expected_success_trials=len(good), completed_expected_success_trials=len(observed_good),
                verified_correct_deliveries=verified,
                exact_verified_rate=verified/len(observed_good) if observed_good else None,
                verified_share_of_planned=verified/len(good) if good else None,
                A_series_equal_observed_bytes=bool(len(loads)==4 and all(loads) and len(set(loads))==1),
                A_series_nonempty_execution_counts={r['name']:r.get('nonempty_row_execution',{}).get('n')
                                                   for r in matched_rows},
                failure_transfer=replay,
                interpretive_limits=[
                    'The middle-half and full durations are observed ranges; rows are nested within orders.',
                    'The elapsed envelope includes scheduler cadence and competing activities. Only recorded checkpoint intervals measure execution.',
                    'Wall-clock timing may include OS scheduling, database work, file cache, and process startup.',
                    'File similarity, exposure/familiarity, resource recovery and independent native study can change timing or choice without fatigue.',
                    'Four serial successes with one pause cannot identify fatigue or pause causation. Stable accuracy and changing latency can coexist.',
                    'Receipt relief combines artifact completion and runtime reserve in its defined receptors; it does not classify emotion.',
                    'Trace ablation only evaluates the isolated PrimaryProcess path with other components and candidate availability fixed.',
                ])


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path)
    cli.add_argument('--database', type=Path, default=DATABASE)
    cli.add_argument('--desk', type=Path, default=DESK)
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    protocol = json.loads((args.directory/'protocol.json').read_bytes())
    result = report(protocol,args.database,args.desk)
    rendered = json.dumps(result,ensure_ascii=False,indent=2)+'\n'
    if args.output:
        args.output.write_text(rendered,encoding='utf-8')
    else:
        print(rendered,end='')
