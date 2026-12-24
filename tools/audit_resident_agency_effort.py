"""Independently audit formal resident agency, effort receipts, and a peer window."""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import time


ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT/'runtime_data/language-calibration/instance'
DATABASE = INSTANCE/'db/psyche_history.db'
DESK = INSTANCE/'workspace/text-file-desk'
EFFECTS = ('repetition','peer_alignment','inferred_resistance')
ROW = 'bind_numbered_record'


def decode(value):
    return json.loads(value) if value else {}


def close(left,right):
    return isinstance(left,(int,float)) and isinstance(right,(int,float)) and math.isclose(left,right,rel_tol=1e-9,abs_tol=1e-10)


def feature(operation, channel):
    if not operation:
        return None
    kind = operation.get('operation')
    if channel=='operation':
        parts=[kind]
    elif channel=='context':
        parts=[kind,operation['context']]
    elif channel=='outcome' and operation.get('outcome') is not None:
        parts=[kind,operation['context'],operation['outcome']]
    elif channel=='object' and operation.get('object') is not None:
        parts=[kind,operation['object']]
    else:
        return None
    return json.dumps(parts,ensure_ascii=False,sort_keys=True)


def forecast(operation, at, history, priors):
    """Rebuild exponential exposure directly from raw sequential receipts."""
    result = {}
    for name,weight in priors['channel_weights'].items():
        key = feature(operation,name)
        if key is None or key not in history:
            continue
        rows = history[key]
        fast = math.fsum(math.exp((r['finished_at']-at)/priors['fast_seconds']) for r in rows)
        slow = math.fsum(math.exp((r['finished_at']-at)/priors['slow_seconds']) for r in rows)
        pressure = (-priors['fast_weight']*math.expm1(-fast/priors['fast_saturation_scale'])
                    -priors['slow_weight']*math.expm1(-slow/priors['slow_saturation_scale']))
        last = rows[-1]
        result[name] = dict(fast_exposure=fast,slow_exposure=slow,pressure=pressure,
                            contribution=priors['max_extra_cost']*weight*pressure,
                            last_order=last['order_id'],last_step=last['step_id'],
                            last_observed_at=last['finished_at'],sample_size=len(rows))
    return sum(row['contribution'] for row in result.values()),result


def summaries(values):
    return dict(n=len(values),median=median(values) if values else None,
                range=[min(values),max(values)] if values else None)


def disk(data, root):
    path = (root/data['destination']).resolve()
    source=(root/data['source']).resolve()
    def read(path):
        try:
            return path.read_bytes() if path.parent==root.resolve() else None
        except OSError:
            return None
    output, original = read(path),read(source)
    return dict(original_matches=None if original is None else hashlib.sha256(original).hexdigest()==data['original_sha256'],
                destination_matches=None if output is None else hashlib.sha256(output).hexdigest()==data['expected_sha256'])


def choice_enactment(choice, order, receipts):
    observation=choice['observation']
    index=(observation.get('work_progress') or {}).get('step_count')
    at=observation['observed_at']
    steps=order['steps']
    action=choice['decision']
    if action=='rest':
        next_at=next((row['observation']['observed_at'] for row in order['choices']
                      if row['observation']['observed_at']>at),None)
        if next_at is not None and not any(step['started_at']<next_at and step['finished_at']>at for step in steps):
            return dict(kind='recorded_no_work_interval',start=at,end=next_at,seconds=next_at-at)
    if action=='work' and type(index) is int and 0<=index<len(steps):
        step=steps[index]
        if step['step_id']==index+1 and at<=step['started_at']<=step['finished_at']:
            receipt=receipts.get((choice['order_id'],step['step_id']))
            return dict(kind='checkpoint',id=step['step_id'],start=step['started_at'],end=step['finished_at'],
                        operation=step.get('action'),effort_receipt=bool(receipt))
    if action=='decline':
        found=next((row for row in order['events'] if row['kind']=='declined' and
                    row['body'].get('decision_id')==choice['decision_id']),None)
        if found:
            return dict(kind='closed_order',id=found['id'],at=found['at'])
    if action=='personal':
        found=next((row for row in order['events'] if row['kind']=='native_progress' and
                    row['body'].get('preceding_choice')==choice['decision_id']),None)
        if found:
            return dict(kind='native_progress',id=found['id'],transition_id=
                        found['body'].get('personal',{}).get('progress_transition_id'))
    return None


def ranking(choice):
    agency=choice['evaluation_evidence'].get('agency') or {}
    ordered=lambda rows: sorted(rows,key=lambda candidate:candidate['value'],reverse=True)
    actual=ordered([dict(action=c['action'],value=c['value']) for c in choice.get('candidates',())])
    return dict(actual=actual,rank_reproduces_logged_action=bool(actual and actual[0]['action']==choice['decision']),
                without={name:({**agency['without_'+name],
                    'candidates':ordered(agency['without_'+name]['candidates'])}
                    if agency.get('without_'+name) else None) for name in EFFECTS},
                outside_reasons_changed_work=agency.get('outside_reasons_changed_work'),
                goal_margin_before_load_and_request=agency.get('goal_margin_before_load_and_request'),
                competing_goal_id=agency.get('competing_goal_id'),competing_goal_source=agency.get('competing_goal_source'))


def orders_from(db, protocol, root):
    result={}
    session=protocol['session']
    for fixture in protocol['fixtures']:
        oid=fixture['order_id']
        upstream=db.execute("""SELECT o.body,a.session,a.status,a.goal,i.state_json,m.received,m.material
            FROM resident_work_orders o JOIN resident_inventory_agenda a ON a.id=o.order_id
            LEFT JOIN interruptible_inventory i ON i.work_id=o.order_id
            LEFT JOIN conversation_mail m ON m.source=o.order_id WHERE o.order_id=?""",(oid,)).fetchone()
        order=dict(phase=fixture['phase'],order_id=oid,fixture=fixture,same_session=None,status='not_observed',
                   events=[],choices=[],steps=[],disk=disk(fixture,root))
        result[oid]=order
        if not upstream:
            continue
        body, actual_session, status, goal, checkpoint, received, material=upstream
        offered=decode(body)
        same=actual_session==offered.get('payload',{}).get('session')==session
        order.update(same_session=same,status=status,goal=decode(goal),received_at=received,offer=offered,
                     step_root=decode(checkpoint).get('root'),steps=decode(checkpoint).get('steps',[]),
                     offer_text_matches=fixture['message']==material)
        if not same:
            continue
        order['choices']=[decode(row[0]) for row in db.execute(
            'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq',(oid,))]
        order['events']=[dict(id=id_,at=at,kind=kind,body=decode(event)) for id_,at,kind,event in db.execute("""
            SELECT id,at,kind,body FROM resident_inventory_observations WHERE order_id=? ORDER BY at,id""",(oid,))]
        order['feedback']=[dict(receipt_id=row['receipt_id'],observed_at=row['observed_at'],
                                verified=row['outcome'].get('verified')) for row in
                           (decode(x[0]) for x in db.execute("""SELECT f.body FROM resident_work_feedback f
             JOIN resident_work_decisions d ON d.decision_id=f.decision_id WHERE d.order_id=? ORDER BY f.seq""",(oid,)))]
    return result


def relation_window(db, protocol, order):
    source=order['fixture']['control_id']
    if not source:
        return None
    item=next((e for e in order['events'] if e['kind']=='peer_goal_window' and e['id']==source+':window'),None)
    if not item:
        return None
    body=item['body']
    original=db.execute('SELECT material,status,received FROM conversation_mail WHERE source=?',(source,)).fetchone()
    explicit=next((e for e in order['events'] if e['kind']=='control' and e['id']==source),None)
    begin=max(body['applied_at'],body['before']['next_at'],body['before']['held_until'])
    end=max(body['after']['next_at'],body['after']['held_until'])
    prior=[d for d in order['choices'] if d['observation']['observed_at']<=body['applied_at']]
    last=prior[-1] if prior else None
    goal=body.get('goal') or {}
    goal_id=lambda row:tuple(row.get(key) for key in ('id','source_id','card_id','objective','expected_phrase_index','unit_index'))
    checkpoint_count=sum(step['finished_at']<=body['applied_at'] for step in order['steps'])
    used_while_open=[s['step_id'] for s in order['steps'] if s['started_at']<end and s['finished_at']>begin]
    anchor=db.execute("""SELECT detail_json,created_at FROM kernel_transitions WHERE id=?
        AND session_id=? AND kind='private_study_advanced'""",(goal.get('source_transition_id'),protocol['session'])).fetchone()
    anchor_detail=decode(anchor[0]) if anchor else {}
    controls_ok=(original and explicit and original[0]==order['fixture']['control_message'] and original[1]=='done'
        and original[2]==body['received'] and body.get('actor_id')==order['fixture']['actor_id']
        and explicit['body'].get('actor_id')==body['actor_id'] and body.get('session')==protocol['session']
        and order['offer']['payload'].get('actor_id')==body['actor_id'] and begin<end
        and close(end,body['received']+body['seconds']) and body['seconds']==protocol['limits']['break_seconds'])
    pin_ok=(last and last['decision']=='personal' and last['observation'].get('personal')
            and goal_id(last['observation']['personal'])==goal_id(goal)==goal_id(order['goal'])
            and last['observation']['work_progress']['step_count']==checkpoint_count==body['steps_before']
            and checkpoint_count>0 and anchor and anchor[1]<body['applied_at']
            and anchor_detail.get('source')==goal.get('source_id')
            and anchor_detail.get('version')==goal.get('baseline_version'))
    native=None
    for progress in order['events']:
        observed=(progress['body'].get('personal') or {})
        if (progress['kind']!='native_progress' or observed.get('status')!='completed' or
                not observed.get('progress_transition_id') or goal_id(observed)!=goal_id(goal)):
            continue
        tid=observed['progress_transition_id']
        transition=db.execute("""SELECT created_at,detail_json FROM kernel_transitions
            WHERE id=? AND session_id=? AND rowid>? AND kind='private_study_advanced'""",
            (tid,protocol['session'],protocol['baseline_native_cursor'])).fetchone()
        if transition:
            at, detail=transition[0],decode(transition[1])
            result=detail.get('operation_trace',{}).get('result',{})
            if (begin<=at<end and observed.get('progress_at')==at and detail.get('source')==goal.get('source_id')
                and detail.get('kind')=='compose_phrase' and result.get('status')=='invented_phrase_composed'):
                native=dict(transition_id=tid,observation_id=progress['id'],at=at,result=result.get('status'))
                break
    return dict(control_id=source,raw_control_matches=bool(controls_ok),window_id=item['id'],
                extension=[begin,end],pinned_goal_id=goal.get('id'),pinned_goal_source=goal.get('source_id'),
                anchor_transition_id=goal.get('source_transition_id'),personal_choice_id=last['decision_id'] if last else None,
                personal_and_checkpoint_match=bool(pin_ok),overlapping_work_steps=used_while_open,
                native=native,independently_bound_window_result=bool(controls_ok and pin_ok and native and not used_while_open))


def audit(db, protocol, root):
    orders=orders_from(db,protocol,root)
    session=protocol['session']
    bodies=db.execute('''SELECT order_id,step_id,finished_at,body FROM resident_effort_receipts
        WHERE session=? ORDER BY finished_at,order_id,step_id''',(session,)).fetchall()
    receipts={}
    invalid=[]
    for oid,step_id,ended,body in bodies:
        receipt=decode(body)
        key=(oid,step_id)
        if key in receipts or receipt.get('order_id')!=oid or receipt.get('step_id')!=step_id or receipt.get('finished_at')!=ended:
            invalid.append(dict(order_id=oid,step_id=step_id))
        receipts[key]=receipt
    history={}
    position=0
    timeline=sorted(((c['observation']['observed_at'],order,c) for order in orders.values()
                     for c in order['choices']),key=lambda row:row[0])
    selected={}
    use_index={}
    for at,order,choice in timeline:
        while position<len(bodies) and bodies[position][2]<=at:
            oid,sid,_,_=bodies[position]
            receipt=receipts[oid,sid]
            for name in ('operation','context','outcome','object'):
                token=feature(receipt.get('operation'),name)
                if token is not None:
                    history.setdefault(token,[]).append(receipt)
            position+=1
        progress=choice['observation'].get('work_progress') or {}
        projection=progress.get('repeated_effort') or {}
        provenance=projection.get('evidence') or {}
        operation=provenance.get('planned')
        priors=provenance.get('engineering_priors')
        original=provenance.get('channels',{})
        enl=choice_enactment(choice,order,receipts)
        rank=ranking(choice)
        checked=None
        if operation and priors:
            raw, recomputed=forecast(operation,at,history,priors)
            provenance_ok=set(recomputed)==set(original) and all(
                close(row['contribution'],original[key].get('contribution'))
                and close(row['fast_exposure'],original[key].get('fast_exposure'))
                and close(row['slow_exposure'],original[key].get('slow_exposure'))
                and original[key].get('last_receipt')=={'order_id':row['last_order'],'step_id':row['last_step']}
                for key,row in recomputed.items())
            later=forecast(operation,at+protocol['limits']['gap_seconds'],history,priors)[0]
            action_cost=next((r['components'].get('repeated_effort') for r in choice['candidates'] if r['action']=='work'),None)
            checked=dict(planned=operation,logged_cost=projection.get('cost'),recomputed=raw,
                         mass_and_last_receipt_match=provenance_ok, cost_matches=close(raw,projection.get('cost')),
                         work_component_matches=close(action_cost,-raw) if action_cost is not None else None,
                         last_receipts={key:[row['last_order'],row['last_step']] for key,row in recomputed.items()},
                         channel_contributions={key:row['contribution'] for key,row in recomputed.items()},
                         frozen_45_seconds_cost=later,frozen_decay_delta=raw-later)
            for row in checked['last_receipts'].values():
                use_index.setdefault(tuple(row),choice['decision_id'])
        peer=choice['evaluation_evidence'].get('peer_goal_valuation') or {}
        record=dict(id=choice['decision_id'],at=at,action=choice['decision'],phase=progress.get('phase'),rank=rank,
                    enacted=enl,effort=checked,peer=dict(alignment=peer.get('alignment'),known=peer.get('known'),
                    sources=[{key:source.get(key) for key in ('source_id','schedule_observation_id','result_transition_id',
                                'native_progress_id','order_id')} for source in peer.get('sources',())],
                    uncertainty=peer.get('uncertainty')))
        selected.setdefault(order['order_id'],[]).append(record)
    rounds={}
    for oid,order in orders.items():
        subset=selected.get(oid,[])
        logs=[record for record in subset if record['effort']]
        row_logs=[record for record in logs if record['effort']['planned']['operation']==ROW]
        authored=[(step_id,receipt) for (owner,step_id),receipt in receipts.items() if owner==oid]
        source_bind=[]
        for sid,receipt in authored:
            checkpoint=order['steps'][sid-1] if 0<sid<=len(order['steps']) else {}
            bound=(receipt['started_at']==checkpoint.get('started_at') and receipt['finished_at']==checkpoint.get('finished_at')
                 and all(checkpoint.get(key)==value for key,value in receipt['checkpoint'].items()))
            source_bind.append(dict(step_id=sid,checkpoint_matches=bound,
                consumed_by_next_matching_choice_id=use_index.get((oid,sid))))
        sensitivity={name:[r['id'] for r in subset if r['rank']['without'][name] and
                             r['rank']['without'][name]['decision']!=r['action']] for name in EFFECTS}
        keep=[r for r in subset if r['action']!='work' or any(r['id'] in ids for ids in sensitivity.values())
              or r['rank']['outside_reasons_changed_work'] or (r['peer']['alignment'] or 0.)!=0.]
        rounds[order['phase']]=dict(order_id=oid,status=order['status'],same_session=order['same_session'],disk=order['disk'],
          received_at=order.get('received_at'),feedback=order.get('feedback',[]),action_counts=dict(Counter(r['action'] for r in subset)),
          enacted_counts=dict(Counter(r['enacted']['kind'] for r in subset if r['enacted'])),
          no_work_step_for_choices=[r['id'] for r in subset if r['action']=='work' and not r['enacted']],
          sensitivity=sensitivity,outside_reasons_changed_work=[r['id'] for r in subset if r['rank']['outside_reasons_changed_work']],
          rank_disagreements=[r['id'] for r in subset if not r['rank']['rank_reproduces_logged_action']],
          row_cost=summaries([r['effort']['logged_cost'] for r in row_logs]), row_receipt_count=sum(
              r['operation']['operation']==ROW for _,r in authored),
          distinct_actual_row_objects=len({r['operation']['object'] for _,r in authored if r['operation']['operation']==ROW}),
          replay_mismatches=[r['id'] for r in logs if not (
            r['effort']['mass_and_last_receipt_match'] and r['effort']['cost_matches'] and r['effort']['work_component_matches'] is not False)],
          receipt_step_reuse=source_bind,key_choices=keep,first_row=row_logs[0] if row_logs else None,
          last_row=row_logs[-1] if row_logs else None,
          no_prior_object_rows=[r['id'] for r in row_logs if r['effort']['planned'].get('object') and 'object' not in r['effort']['last_receipts']],
          prior_same_object_rows=[r['id'] for r in row_logs if 'object' in r['effort']['last_receipts']])
    by_phase={order['phase']:order for order in orders.values()}
    varied, after=rounds.get('varied'),rounds.get('repeat-after-gap')
    previous = varied['feedback'][-1] if varied and varied['feedback'] else None
    duration=after['received_at']-previous['observed_at'] if previous and after and after['received_at'] is not None else None
    probe = after['first_row'] if after else None
    frozen=None
    if probe and previous and duration is not None and duration>=protocol['limits']['gap_seconds']:
        effort=probe['effort']
        oid=after['order_id']
        choice=next(c for c in by_phase['repeat-after-gap']['choices'] if c['decision_id']==probe['id'])
        priors=choice['observation']['work_progress']['repeated_effort']['evidence']['engineering_priors']
        operation=effort['planned']
        matching={feature(operation,channel) for channel in priors['channel_weights']} - {None}
        before=previous['observed_at']
        captured={}
        intervening=[]
        for row in receipts.values():
            for channel in priors['channel_weights']:
                token=feature(row['operation'],channel)
                if token not in matching:
                    continue
                if row['finished_at']<=before:
                    captured.setdefault(token,[]).append(row)
                elif row['finished_at']<=probe['at']:
                    intervening.append([row['order_id'],row['step_id']])
        start_value=forecast(operation,before,captured,priors)[0]
        delayed=forecast(operation,probe['at'],captured,priors)[0]
        frozen=dict(terminal_receipt_id=previous['receipt_id'],before=before,after_choice_id=probe['id'],
                    after_at=probe['at'],same_frozen_history_cost_before=start_value,
                    same_frozen_history_cost_after=delayed,observed_after_cost=effort['logged_cost'],
                    intervening_matching_receipts=intervening,
                    observed_matches_delayed_without_new_exposure=not intervening and close(delayed,effort['logged_cost']))
    help_=relation_window(db,protocol,by_phase['native-window'])
    pair={}
    for label in ('same-requester','unbound-web'):
        target=by_phase[label]
        pair[label]=dict(order_id=target['order_id'],actor_id=target.get('offer',{}).get('payload',{}).get('actor_id'),
                         same_file_as_help=target['fixture']['original_sha256']==by_phase['native-window']['fixture']['original_sha256'],
                         observed_binding=target['same_session'],first_choice=next(iter(selected.get(target['order_id'],[])),None),
                         choices_citing_verified_help=[r['id'] for r in selected.get(target['order_id'],[])
                                                      if help_ and help_['independently_bound_window_result']
                                                      and help_['native']['at']<r['at']
                                                      and help_['extension'][1]<=r['at'] and any(
                                                        source['source_id']==help_['control_id'] and
                                                        source['result_transition_id']==help_['native']['transition_id']
                                                        for source in r['peer']['sources'])])
    return dict(session=session,as_of=time.time(),sqlite_access='mode=ro',rounds=rounds,
                receipt_identity=dict(session_receipts=len(receipts),invalid_or_duplicate_receipts=invalid),
                actual_gap=dict(seconds_terminal_receipt_to_next_offer=duration,
                                required_seconds=protocol['limits']['gap_seconds'],frozen_comparison=frozen),
                peer_window=help_,matched_peer_pair=pair,
                interpretation='Logged engineering exposure and candidate sensitivity; window evidence shows temporal association, not causation.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--database',type=Path,default=DATABASE)
    parser.add_argument('--desk',type=Path,default=DESK)
    args=parser.parse_args()
    protocol=decode((args.directory/'protocol.json').read_bytes())
    with closing(sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True,timeout=2.)) as db:
        db.execute('BEGIN')
        metrics=audit(db,protocol,args.desk)
    output=args.directory/'metrics.json'
    output.write_text(json.dumps(metrics,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(output)
