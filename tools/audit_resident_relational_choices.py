"""Read back local choices, executed checkpoints and the original downstream receipts."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path

from tools.probe_resident_relational_commitment import connect, file_observation, kernel_state, pinned_session


def inspect(conn, protocol, fixture, ledger):
    oid = fixture['order_id']
    checkpoint = conn.execute('SELECT state_json FROM interruptible_inventory WHERE work_id=?', (oid,)).fetchone()
    if not checkpoint:
        return dict(name=fixture['name'], order=oid, status='no_checkpoint')
    work = json.loads(checkpoint[0])
    decisions = [json.loads(row[0]) for row in conn.execute(
        'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq', (oid,))]
    real_steps = work['steps']
    forecast_count = personal_available = concurrent_forecasts = after_release_supported = 0
    actual, changed, citations = Counter(), [], set()
    best = None
    for i, decision in enumerate(decisions):
        sample = decision['observation']
        selected = decision['decision']
        actual[selected] += 1
        forecast = decision['evaluation_evidence']['relationship_expectation']
        positive = forecast['value'] > 0.
        forecast_count += positive
        personal_available += bool((sample.get('personal') or {}).get('available'))
        concurrent_forecasts += bool(positive and (sample.get('personal') or {}).get('available'))
        after_release_supported += bool(positive and decision['signals'].get('release'))
        citations.update(h['order_id'] for h in forecast.get('history', ()))
        if positive and (best is None or forecast['value'] > best['value']):
            best = dict(choice_id=decision['decision_id'], value=forecast['value'],
                        local_registered=forecast.get('registration_exposure', {}).get('registered'),
                        local_comparable=forecast.get('registration_exposure', {}).get('trials'),
                        current_wait_observed=forecast.get('current_wait_observed'))
        cf = forecast['without_history']['decision']
        if cf == selected:
            continue
        cursor = sample['work_progress']['step_count']
        next_at = decisions[i+1]['observation']['observed_at'] if i+1<len(decisions) else None
        step = real_steps[cursor] if selected=='work' and cursor<len(real_steps) else {}
        advanced = bool(step and step['step_id']==cursor+1 and sample['observed_at']<=step['started_at']
                        and (next_at is None or step['finished_at']<=next_at))
        changed.append(dict(choice_id=decision['decision_id'], without_history=cf, chosen=selected,
                            real_step=step.get('step_id') if advanced else None, phase=step.get('phase'),
                            source=(sample.get('personal') or {}).get('source_id'),
                            committed=bool(decision['signals']['active_commitment']),
                            urged=bool(decision['signals']['urge']), released=bool(decision['signals']['release']),
                            current_wait_observed=forecast['current_wait_observed']))
    downstream = []
    for row in conn.execute('SELECT task_id,status,body FROM resident_dependent_work WHERE order_id=?',(oid,)):
        raw = json.loads(row[2])
        episode = ledger.get(row[0])
        downstream.append(dict(task_id=row[0], status=row[1], peer=raw['peer_id'], self_pledge=raw['commitment_id'],
                               observed_wait_min_seconds=raw['blocked_lower_bound_seconds'],
                               native_witness=episode['evidence'] if episode else None))
    native = [json.loads(r[0]) for r in conn.execute(
        "SELECT body FROM resident_inventory_observations WHERE order_id=? AND kind='native_progress'",(oid,))]
    return dict(name=fixture['name'], order=oid, work_status=work['status'], file=file_observation(fixture),
                decisions=len(decisions), actions=actual, personal_available=personal_available,
                commitments=[d['commitment_decision'] for d in decisions if d['commitment_decision']],
                positive_forecasts=forecast_count, positive_with_personal_available=concurrent_forecasts,
                positive_after_release=after_release_supported,
                forecast_orders=sorted(citations), largest_forecast=best, changed_choices=changed,
                native_personal_receipts=[r['personal']['progress_transition_id'] for r in native
                                         if r['preceding_action']=='personal'], downstream=downstream)


def audit(folder):
    protocol = json.loads((folder/'protocol.json').read_text(encoding='utf8'))
    with closing(connect()) as conn:
        pinned_session(conn, protocol)
        conn.execute('BEGIN')
        ledger = kernel_state(conn,protocol['session']).get('relational_action_experience',{}).get('episodes',{})
        rounds = [inspect(conn,protocol,r,ledger) for r in protocol['rounds']]
    return dict(run=protocol['run'], session=protocol['session'], rounds=rounds)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    print(json.dumps(audit(parser.parse_args().directory), ensure_ascii=False, indent=2))
