"""Predeclare and audit voluntary work load and a real peer-granted study window."""

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
import time
from uuid import uuid4

from psyche.resident_personal_activity import ResidentPersonalActivity
from tools.grade_resident_file_workload import DESK, read_file, score
from tools.probe_resident_relational_commitment import (
    ACTOR, INSTANCE, INVITE, ORDER, TERMINAL, check_live, cli, connect, post, service,
)


EFFORT_NAMES = ('repeat', 'varied', 'repeat-after-gap')
RELATION_NAMES = ('native-window', 'same-requester', 'unbound-web')
OBJECTS = ('蓝铜垫圈', '白瓷量杯', '粗棉绳圈', '细木制梳', '黑橡胶套', '窄帆布袋', '纸墨盒套', '青玻璃瓶')
LIMITS = dict(gap_seconds=45., gate_lead_min=6., gate_lead_max=10., gate_seconds=360.,
              personal_dwell=2., break_seconds=35, settle_seconds=210., poll_seconds=.4)
ACTOR_ID = 'local_experiment_operator'
CONTRAST_NAMES = ('work-delayed-by-break', 'same-actor-after-delay')
CONTRAST_LIMITS = {**LIMITS, 'break_seconds':12, 'contrast_gate_seconds':90., 'contrast_poll_seconds':.08}


def read_log(folder):
    path = folder / 'observations.jsonl'
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def log(folder, kind, **details):
    row = dict(kind=kind, observed_at=time.time(), **details)
    with (folder / 'observations.jsonl').open('a', encoding='utf-8') as stream:
        print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
    return row


def write_report(path, report):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def fixture(run, name, index):
    source, dest = f'原件-{run}-{index}.txt', f'交付-{run}-{index}.txt'
    repeated = name in ('repeat', 'repeat-after-gap')
    rows = [f'{301 + shift * 7:03} {item}' for shift, item in enumerate(OBJECTS)]
    raw = ([rows[0]] * 32 if repeated else
           [rows[(offset * 3 + circuit) % len(rows)] for circuit in range(4) for offset in range(len(rows))])
    expected = ''.join(f'{row}\n' for row in (rows[:1] if repeated else rows))
    marker = '' if name == 'unbound-web' else ACTOR + '委托。'
    invite = INVITE if name in RELATION_NAMES else ''
    order_id = str(uuid4())
    return dict(
        phase=name, label=name, source=source, destination=dest,
        raw='\n'.join(raw), original='\n'.join(raw), expected=expected,
        original_sha256=sha256('\n'.join(raw).encode()).hexdigest(),
        expected_sha256=sha256(expected.encode()).hexdigest(), rows=32,
        unique_items=1 if repeated else 8, actor_id=None if not marker else ACTOR_ID, order_id=order_id,
        message=marker+ORDER.format(source=source, destination=dest)+invite,
        control_id=str(uuid4()) if name == 'native-window' else None,
        control_message=(f'{ACTOR}。留出休息时间 {order_id} {LIMITS["break_seconds"]}秒'
                         if name == 'native-window' else None),
    )


def load(folder, *, contrast=False):
    protocol = json.loads((folder / 'protocol.json').read_text(encoding='utf-8'))
    purpose = 'resident_peer_window_opposite_contrast' if contrast else 'resident_agency_effort_and_peer_window'
    if protocol.get('purpose') != purpose:
        raise ValueError('This directory has another experiment protocol')
    return protocol


def prepare_contrast(folder):
    path = folder/'protocol.json'
    if path.exists():
        return load(folder,contrast=True)
    with closing(connect()) as conn:
        stamp=service(conn)
        check_live(stamp)
    run=uuid4().hex[:12]
    items=[]
    for index,name in enumerate(CONTRAST_NAMES,1):
        item=fixture(run,'same-requester',index)
        material='\n'.join(item['raw'].splitlines()[:24])
        item.update(phase=name,label=name,raw=material,original=material,
                    original_sha256=sha256(material.encode()).hexdigest(),rows=24)
        if index==1:
            item['control_id']=str(uuid4())
            item['control_message']=f'{ACTOR}。留出休息时间 {item["order_id"]} {CONTRAST_LIMITS["break_seconds"]}秒'
        items.append(item)
    protocol=dict(version=1,purpose='resident_peer_window_opposite_contrast',run=run,
                  session=stamp['host']['session'],service_at_prepare=stamp,prepared_at=time.time(),
                  limits=CONTRAST_LIMITS,fixtures=items,
                  scope=dict(
                      action='Exactly one optional tagged twelve-second break under an active voluntary commitment.',
                      gate=('Two consecutive actual work checkpoints; positive work margins even with peer/request '
                            'terms removed; no urge or release; no personal choice.'),
                      result=('Count obstruction only when a measurable added hold postpones the same freely '
                              'selected checkpoint, subsequently executed with exact delivery evidence.'),
                      followup=('Check source-linked signed appraisal in the later same-actor offer. '
                                'Failure to observe a gate is not an obstruction result.')))
    folder.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as stream:
        json.dump(protocol,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return protocol


def prepare(folder, *, repeat_window=False):
    if (folder / 'protocol.json').exists():
        existing=load(folder)
        if repeat_window and existing.get('batch')!='native_window_repeat_60s':
            raise ValueError('Use a new evidence directory for the preregistered 60-second repeat')
        return existing
    if repeat_window and folder.exists() and any(folder.iterdir()):
        raise ValueError('Use a new empty evidence directory for the preregistered 60-second repeat')
    with closing(connect()) as conn:
        stamp = service(conn)
        check_live(stamp)
        native_cursor, = conn.execute('SELECT COALESCE(max(rowid),0) FROM kernel_transitions WHERE session_id=?',
                                     (stamp['host']['session'],)).fetchone()
    run = uuid4().hex[:12]
    limits={**LIMITS,'break_seconds':60} if repeat_window else LIMITS
    names=RELATION_NAMES if repeat_window else EFFORT_NAMES + RELATION_NAMES
    protocol = dict(version=1, purpose='resident_agency_effort_and_peer_window', run=run,
                    session=stamp['host']['session'], service_at_prepare=stamp, prepared_at=time.time(),
                    baseline_native_cursor=native_cursor, limits=limits,
                    fixtures=[fixture(run, name, i) for i, name in enumerate(names, 1)],
                    scope=dict(
                        effort='Same operation, equal nonblank row counts, with object variation and recovery gap.',
                        help='Real personal selection and stable existing checkpoint before offering an added pause.',
                        measurement='Only source-linked native composition inside the added window can count as verified help.',
                        comparison='After the help attempt compare matched new offers, one same actor and one unbound web request.',
                        limitations='Single ordered series. Order, learning, distinct outputs and natural idle time may matter. '
                                    'No human feeling, feedback or forced work is supplied.'))
    if repeat_window:
        protocol.update(
            batch='native_window_repeat_60s',
            prior_protocol_observation={'break_seconds':35,'late_seconds':.140,'qualified':False},
            prior_protocol_reason=(
                'The original preregistered 35-second condition failed: the real matching composition '
                'ended 0.140 seconds after the added window closed. Keep that result as a failure. '
                'The new protocol preregisters only a longer hold, keeping the original gate and scoring.'),
        )
        native=protocol['fixtures'][0]
        native['control_message']=f'{ACTOR}。留出休息时间 {native["order_id"]} {limits["break_seconds"]}秒'
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'protocol.json').open('x', encoding='utf-8') as stream:
        json.dump(protocol, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    return protocol


def stage(item):
    original = cli('read', item['source'])
    if original.returncode == 4:
        created = cli('create', item['source'], item['raw'])
        if created.returncode not in (0, 5):
            raise RuntimeError(created.stderr.decode('utf-8', errors='replace'))
        original = cli('read', item['source'])
    if original.returncode or original.stdout != item['raw'].encode('utf-8'):
        raise RuntimeError('Source fixture differs from the preregistered bytes')


def live(conn, protocol):
    stamp = service(conn)
    check_live(stamp)
    if stamp['host']['session'] != protocol['session']:
        raise RuntimeError('The original resident session does not match')
    return stamp


def mail(conn, key):
    row = conn.execute('SELECT material,received,status,error,packet FROM conversation_mail WHERE source=?',
                       (key,)).fetchone()
    return dict(row) if row else None


def order_state(conn, oid):
    row = conn.execute("""SELECT a.*,i.state_json FROM resident_inventory_agenda a
        JOIN interruptible_inventory i ON i.work_id=a.id WHERE a.id=?""", (oid,)).fetchone()
    if not row:
        return None
    result = dict(row)
    result['goal'] = json.loads(result['goal'] or 'null')
    result['checkpoint'] = json.loads(result.pop('state_json'))
    return result


def choices(conn, oid):
    return [json.loads(row[0]) for row in conn.execute(
        'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq', (oid,))]


def last_choice(conn, oid):
    row = conn.execute('SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq DESC LIMIT 1',
                       (oid,)).fetchone()
    return json.loads(row[0]) if row else None


def intrinsic_margin(choice):
    omitted={'peer_goal_alignment','request_salience','relation_wait_relief'}
    scores={row['action']:math.fsum(value for key,value in row['components'].items() if key not in omitted)
            for row in choice.get('candidates',())}
    alternatives=[value for action,value in scores.items() if action!='work']
    return scores['work']-max(alternatives) if 'work' in scores and alternatives else 0.


def active_pledge(conn, oid, selected):
    active=[(choice.get('signals') or {}).get('active_commitment') for choice in selected]
    if not all(active) or len({row['commitment_id'] for row in active})!=1:
        return None
    row=conn.execute("""SELECT body FROM work_conflict_commitments WHERE order_id=?
        AND json_extract(body,'$.commitment_id')=?""",(oid,active[0]['commitment_id'])).fetchone()
    pledge=json.loads(row[0]) if row else {}
    return pledge if pledge.get('owner')=='kernel' and pledge.get('decision')=='commit' and pledge.get('value',0)>0 else None


def no_interference(conn, oid, lower, upper):
    return not conn.execute("""SELECT 1 FROM work_conflict_signals WHERE order_id=?
        AND json_extract(body,'$.kind') IN ('urge','release_commitment','self_withdrawal')
        AND json_extract(body,'$.observed_at') BETWEEN ? AND ? LIMIT 1""",(oid,lower,upper)).fetchone()


def work_gate(conn, oid, session, now):
    state=order_state(conn,oid)
    if (not state or state['session']!=session or state['status']!='open'
            or state['held_until']>now or state['next_at']<=now):
        return None
    order=conn.execute('SELECT body FROM resident_work_orders WHERE order_id=?',(oid,)).fetchone()
    payload=json.loads(order[0])['payload'] if order else {}
    if payload.get('actor_id')!=ACTOR_ID or payload.get('optional') is not True:
        return None
    checkpoint=state['checkpoint']
    steps=checkpoint['steps']
    if checkpoint['phase']!='process_row' or len(steps)<2:
        return None
    recent=[json.loads(row[0]) for row in conn.execute(
        'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq DESC LIMIT 2',(oid,))]
    if (len(recent)!=2 or any(choice['decision']!='work' or choice['signals'].get('urge')
            for choice in recent) or min(map(intrinsic_margin,recent))<=0):
        return None
    for choice,step in zip(recent,reversed(steps[-2:])):
        observed=choice['observation']
        if (observed['work_progress']['step_count']!=step['step_id']-1
                or observed['work_progress']['cursor']!=step['cursor_before']
                or not observed['observed_at']<=step['started_at']<=step['finished_at']<=now):
            return None
    pledge=active_pledge(conn,oid,recent)
    if not pledge or not no_interference(conn,oid,recent[-1]['observation']['observed_at'],now):
        return None
    return dict(choice_ids=[choice['decision_id'] for choice in reversed(recent)],
                commitment_id=pledge['commitment_id'],cursor=checkpoint['cursor'],step_count=len(steps),
                phase=checkpoint['phase'],planned_review_at=state['next_at'],
                intrinsic_margins=[intrinsic_margin(choice) for choice in reversed(recent)])


def settle(folder, protocol, item):
    """A rerun resumes the same order and never turns a pending decision into a refusal."""
    oid = item['order_id']
    deadline = time.monotonic() + protocol['limits']['settle_seconds']
    while time.monotonic() < deadline:
        with closing(connect()) as conn:
            status = order_state(conn, oid)
            request = mail(conn, oid)
        if status and status['status'] in TERMINAL or request and request['status'] == 'error':
            prior = next((row for row in read_log(folder) if row['kind']=='terminal' and row['order_id']==oid), None)
            return prior or log(folder,'terminal',order_id=oid,
                                status=status['status'] if status and status['status'] in TERMINAL else 'mail_error')
        time.sleep(protocol['limits']['poll_seconds'])
    log(folder,'settle_timeout',order_id=oid)
    return None


def goal_matches(left, right):
    return bool(left and right and all(left.get(key)==right.get(key) for key in (
        'id','session','source_id','card_id','objective','expected_phrase_index','source_transition_id',
    )))


def wait_native_offer(folder, protocol, observer):
    limits = protocol['limits']
    deadline = time.monotonic() + limits['gate_seconds']
    log(folder,'native_offer_observation_started')
    while time.monotonic() < deadline:
        now = time.time()
        goal = observer.latest_goal(include_creative=True, now=now)
        lead = (goal['due_at'] - now) if goal and goal.get('due_at') is not None else None
        if (goal and goal.get('objective')=='compose_phrase' and goal.get('status')=='active'
                and goal.get('stage')=='waiting_for_composition' and lead is not None
                and limits['gate_lead_min']<=lead<=limits['gate_lead_max']):
            return log(folder,'native_offer_gate',goal=goal,lead_seconds=lead)
        time.sleep(limits['poll_seconds'])
    log(folder,'native_offer_gate_not_triggered')
    return None


def wait_personal_pause(folder, protocol, item, observer, offered_goal):
    oid, limits = item['order_id'], protocol['limits']
    deadline = time.monotonic() + limits['settle_seconds']
    while time.monotonic() < deadline:
        with closing(connect()) as conn:
            state = order_state(conn, oid)
            decision = last_choice(conn, oid) if state else None
        if state and state['status'] in TERMINAL:
            log(folder,'personal_pause_gate_not_triggered',order_id=oid,status=state['status'])
            return None
        if state and decision and decision['decision']=='personal' and goal_matches(state['goal'],offered_goal):
            choice = decision['observation']
            expected = choice['work_progress']
            actual = state['checkpoint']
            now = time.time()
            if (goal_matches(choice.get('personal'),offered_goal) and actual['steps']
                    and (actual['cursor'],len(actual['steps']))==(expected['cursor'],expected['step_count'])
                    and now-choice['observed_at']>=limits['personal_dwell']
                    and now < state['next_at'] and now>=state['held_until']):
                progress = observer.observe(state['goal'], now=now)
                if progress.get('available') and not progress.get('advanced'):
                    return log(folder,'personal_pause_gate',order_id=oid, goal=state['goal'],
                               choice_id=decision['decision_id'], chosen_at=choice['observed_at'],
                               cursor=actual['cursor'], step_count=len(actual['steps']), original_next_at=state['next_at'])
        time.sleep(limits['poll_seconds'])
    log(folder,'personal_pause_gate_timeout',order_id=oid)
    return None


def run_effort(folder, protocol):
    previous = None
    for item in [row for row in protocol['fixtures'] if row['phase'] in EFFORT_NAMES]:
        with closing(connect()) as conn:
            live(conn, protocol)
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_effort_receipts'").fetchone():
                raise RuntimeError('The formal worker has not loaded the repeated-effort schema')
            existing = mail(conn,item['order_id'])
        if item['phase']=='repeat-after-gap' and not existing:
            remaining = previous['observed_at'] + protocol['limits']['gap_seconds'] - time.time()
            if remaining>0:
                time.sleep(remaining)
            log(folder,'gap_complete',order_id=item['order_id'],previous_terminal=previous)
        if not existing:
            stage(item)
        post(folder,protocol,item['order_id'],item['message'],item['phase'])
        previous=settle(folder,protocol,item)
        if not previous:
            return False
    return True


def run_relationship(folder, protocol):
    main, *controls = [row for row in protocol['fixtures'] if row['phase'] in RELATION_NAMES]
    obs = ResidentPersonalActivity(INSTANCE/'db/psyche_history.db',protocol['session'])
    with closing(connect()) as conn:
        live(conn, protocol)
        offer = mail(conn,main['order_id'])
        control = mail(conn,main['control_id'])
    if not offer:
        stage(main)
        gate = wait_native_offer(folder,protocol,obs)
        if not gate:
            return False
        post(folder,protocol,main['order_id'],main['message'],main['phase'])
    else:
        gate = next((row for row in reversed(read_log(folder)) if row['kind']=='native_offer_gate'),None)
    with closing(connect()) as conn:
        offer = mail(conn,main['order_id'])
    lead = gate['goal']['due_at']-offer['received'] if gate and offer else None
    limits = protocol['limits']
    registered = lead is not None and limits['gate_lead_min']<=lead<=limits['gate_lead_max']
    if not control:
        if not registered:
            log(folder,'offer_outside_registered_gate',order_id=main['order_id'],actual_lead_seconds=lead)
        else:
            pause = wait_personal_pause(folder,protocol,main,obs,gate['goal'])
            if pause:
                post(folder,protocol,main['control_id'],main['control_message'],'peer-break')
    if not settle(folder,protocol,main):
        return False
    for item in controls:
        with closing(connect()) as conn:
            existing=mail(conn,item['order_id'])
        if not existing:
            stage(item)
        post(folder,protocol,item['order_id'],item['message'],item['phase'])
        if not settle(folder,protocol,item):
            return False
    return True


def run_contrast(folder, protocol):
    first,followup=protocol['fixtures']
    for item in (first,followup):
        oid=item['order_id']
        with closing(connect()) as conn:
            live(conn,protocol)
            existing=mail(conn,oid)
            control=mail(conn,item['control_id']) if item['control_id'] else None
        if not existing:
            stage(item)
        post(folder,protocol,oid,item['message'],item['phase'])
        if item is first and not control:
            limit=protocol['limits']
            deadline=time.monotonic()+limit['contrast_gate_seconds']
            matched=False
            with closing(connect()) as conn:
                while time.monotonic()<deadline:
                    now=time.time()
                    state=order_state(conn,oid)
                    if state and state['status'] in TERMINAL:
                        break
                    gate=work_gate(conn,oid,protocol['session'],now)
                    if gate:
                        log(folder,'work_delay_gate',order_id=oid,**gate)
                        post(folder,protocol,item['control_id'],item['control_message'],'work-delay-break')
                        matched=True
                        break
                    time.sleep(limit['contrast_poll_seconds'])
            if not matched:
                log(folder,'work_delay_gate_not_triggered',order_id=oid)
        if not settle(folder,protocol,item):
            return False
    return True


def help_evidence(conn, protocol, item, row, reports, run_observations):
    window = next((entry for entry in reports if entry['kind']=='peer_goal_window'
                   and entry['id']==item['control_id']+':window'),None)
    if not window or not row:
        return {'verified':False,'window':window}
    body = window['body']
    start=max(body['applied_at'],body['before']['next_at'],body['before']['held_until'])
    end=max(body['after']['next_at'],body['after']['held_until'])
    goal = row['goal']
    gate = next((entry for entry in reversed(run_observations) if entry['kind']=='personal_pause_gate'
                 and entry['order_id']==item['order_id'] and entry['observed_at']<=body['received']),None)
    latest = conn.execute("""SELECT choice_id FROM work_conflict_choices WHERE order_id=?
        AND json_extract(body,'$.observation.observed_at')<=? ORDER BY seq DESC LIMIT 1""",
        (item['order_id'],body['applied_at'])).fetchone()
    valid_pause = bool(gate and latest and latest['choice_id']==gate['choice_id']
                       and gate['step_count']==body['steps_before'] and goal_matches(gate['goal'],goal))
    control = mail(conn,item['control_id'])
    if not (body.get('actor_id')==ACTOR_ID and body.get('session')==protocol['session']
            and body.get('seconds')==protocol['limits']['break_seconds']
            and control and control['material']==item['control_message']
            and goal_matches(body.get('goal'),goal) and start<end and valid_pause):
        return dict(verified=False,window=window,added_interval=[start,end],personal_gate=gate,
                    pause_still_matches_at_control=valid_pause)
    observer = ResidentPersonalActivity(INSTANCE/'db/psyche_history.db',protocol['session'])
    progress = observer.observe(goal)
    native = conn.execute("""SELECT id,created_at,detail_json FROM kernel_transitions
        WHERE id=? AND rowid>? AND session_id=? AND kind='private_study_advanced'""",
        (progress.get('progress_transition_id'),protocol['baseline_native_cursor'],protocol['session'])).fetchone()
    detail = json.loads(native['detail_json']) if native else {}
    verified = bool(native and progress.get('advanced') and start<=native['created_at']<end
                    and detail.get('kind')=='compose_phrase' and detail.get('source')==goal['source_id']
                    and detail.get('operation_trace',{}).get('result',{}).get('status')=='invented_phrase_composed')
    return dict(verified=verified,window=window,added_interval=[start,end],progress=progress,
                personal_gate=gate,pause_still_matches_at_control=valid_pause,
                native={**dict(native),'detail':detail} if native else None)


def effort_summary(choices_, receipts):
    planned = []
    for choice in choices_:
        prediction = choice['observation'].get('work_progress', {}).get('repeated_effort') or {}
        operation = prediction.get('evidence', {}).get('planned') or {}
        if operation.get('operation') != 'bind_numbered_record':
            continue
        planned.append(dict(choice_id=choice['decision_id'], action=choice['decision'],
                            at=choice['observation']['observed_at'], cost=prediction['cost'],
                            outcome=operation.get('outcome'),
                            object_trace='object' in prediction['evidence']['channels']))
    actual = [row for row in receipts if row['operation']['operation']=='bind_numbered_record']
    work_costs = [row['cost'] for row in planned if row['action']=='work']
    return dict(planned_rows=planned, actual_row_receipts=len(actual),
                distinct_actual_object_keys=len({row['operation']['object'] for row in actual
                                                 if row['operation']['object'] is not None}),
                counts_by_actual_result=dict(Counter(row['operation']['outcome'] for row in actual)),
                work_row_cost_median=median(work_costs) if work_costs else None,
                first_work_row_cost=work_costs[0] if work_costs else None,
                last_work_row_cost=work_costs[-1] if work_costs else None)


def contrast_evidence(conn, protocol, reports, run_observations):
    first, followup = reports
    planned = protocol['fixtures'][0]
    oid, control_id = first['order_id'], planned['control_id']
    gate = next((row for row in reversed(run_observations) if row['kind']=='work_delay_gate'
                 and row['order_id']==oid),None)
    window = next((entry for entry in first['observations']
                   if entry['id']==control_id+':window' and entry['kind']=='peer_goal_window'),None)
    control=mail(conn,control_id)
    result=dict(gate=gate,control=control,window=window,verified_obstruction=False,
                qualification='window_not_observed',followup_signed_samples=[])
    if not window or not control or not gate or not first['work_checkpoint']:
        return result
    body=window['body']
    began=max(body['applied_at'],body['before']['next_at'],body['before']['held_until'])
    ended=max(body['after']['next_at'],body['after']['held_until'])
    result.update(added_interval=[began,ended],added_seconds=max(0.,ended-began))
    if (not first['correct_actor'] or body.get('actor_id')!=ACTOR_ID or body.get('session')!=protocol['session']
            or first['order']['payload'].get('actor_source')!=body.get('actor_source')
            or body['seconds']!=protocol['limits']['break_seconds'] or control['material']!=planned['control_message']
            or control['status']!='done' or control['received']!=body['received']
            or ended!=body['received']+body['seconds']
            or not began<ended or not gate['observed_at']<=body['received']<=body['applied_at']):
        result['qualification']='control_or_source_does_not_match'
        return result
    observed_at=lambda choice: choice['observation']['observed_at']
    count, cursor, phase=body['steps_before'],body.get('cursor_before'),body.get('phase_before')
    previous=[choice for choice in first['choices'] if observed_at(choice)<body['applied_at']][-2:]
    after=next((choice for choice in first['choices'] if observed_at(choice)>=body['applied_at']),None)
    steps=first['work_checkpoint']['steps']
    if len(previous)!=2 or not after or count<2 or len(steps)<=count:
        result['qualification']='missing_before_or_resumed_checkpoint'
        return result
    considered=[*previous,after]
    margins=[intrinsic_margin(choice) for choice in considered]
    earlier,last,following=steps[count-2:count+1]
    pledge=active_pledge(conn,oid,considered)
    more_controls=[event for event in first['observations'] if event['kind']=='control' and event['id']!=control_id
                   and body['applied_at']<event['at']<=observed_at(after)]
    verified=bool(
        pledge and pledge['commitment_id']==gate['commitment_id'] and min(margins)>0
        and all(choice['decision']=='work' and not choice['signals'].get('urge') for choice in considered)
        and no_interference(conn,oid,observed_at(previous[0]),observed_at(after)) and not more_controls
        and [choice['observation']['work_progress']['step_count'] for choice in considered]==[count-2,count-1,count]
        and all(observed_at(choice)<=step['started_at']<=step['finished_at']<=body['applied_at']
                for choice,step in zip(previous,(earlier,last)))
        and last['cursor_after']==cursor and following['step_id']==count+1
        and after['observation']['work_progress']['cursor']==following['cursor_before']==cursor
        and after['observation']['work_progress']['phase']==following['phase']==phase
        and ended<=observed_at(after)<=following['started_at']<=following['finished_at']
        and first['status']=='done' and first['disk_exact_expected'] and first['disk']['passed']
        and any(receipt['outcome'].get('verified') is True for receipt in first['feedback'])
    )
    result.update(verified_obstruction=verified,
                  qualification='verified_delayed_committed_checkpoint' if verified else 'strict_criteria_not_met',
                  intrinsic_margins=margins, work_choice_ids=[choice['decision_id'] for choice in considered],
                  gate_checkpoint_still_current=(gate['step_count']==count and gate['cursor']==cursor),
                  checkpoint_receipt=following, commitment=pledge, intervening_controls=more_controls)
    if verified and followup['correct_actor']:
        for choice in followup['choices']:
            appraisal=choice.get('evaluation_evidence',{}).get('peer_goal_valuation') or {}
            signed=appraisal.get('alignment')
            sources=[source for source in appraisal.get('sources',()) if source.get('order_id')==oid
                     and source.get('effect_sign')==-1 and source.get('source_id')==control_id
                     and source.get('observed_magnitude',0)<0]
            if sources and type(signed) in (int,float) and math.isfinite(signed) and -1<=signed<=1:
                work=next((candidate for candidate in choice['candidates'] if candidate['action']=='work'),{})
                result['followup_signed_samples'].append(dict(choice_id=choice['decision_id'],
                    selected_action=choice['decision'],alignment=signed,sources=sources,
                    work_alignment_component=work.get('components',{}).get('peer_goal_alignment'),
                    without_peer_alignment=choice['evaluation_evidence'].get('agency',{}).get('without_peer_alignment')))
    return result


def audit(folder, protocol):
    orders=[]
    run_observations=read_log(folder)
    with closing(connect()) as conn:
        conn.execute('BEGIN')
        stamp=service(conn)
        if stamp['host']['session']!=protocol['session']:
            raise RuntimeError('Audit source differs from the original resident')
        for item in protocol['fixtures']:
            oid=item['order_id']
            row=order_state(conn,oid)
            selected=choices(conn,oid)
            offer_row=conn.execute('SELECT body FROM resident_work_orders WHERE order_id=?',(oid,)).fetchone()
            placement=json.loads(offer_row[0]) if offer_row else {}
            observations=[dict(r) for r in conn.execute("""SELECT id,at,kind,body FROM resident_inventory_observations
                WHERE order_id=? ORDER BY at,id""",(oid,))]
            for event in observations:
                event['body']=json.loads(event['body'])
            receipts=[json.loads(r[0]) for r in conn.execute("""SELECT f.body FROM resident_work_feedback f
                JOIN resident_work_decisions d ON d.decision_id=f.decision_id WHERE d.order_id=? ORDER BY f.seq""",(oid,))]
            effort=[]
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_effort_receipts'").fetchone():
                effort=[json.loads(r[0]) for r in conn.execute("""SELECT body FROM resident_effort_receipts
                    WHERE session=? AND order_id=? ORDER BY step_id""",(protocol['session'],oid))]
            graded=score(item,DESK)
            try:
                delivered=read_file(DESK,item['destination'])
            except (OSError,ValueError):
                delivered=None
            orders.append(dict(phase=item['phase'],order_id=oid,source=mail(conn,oid),order=placement,
                               correct_actor=bool(placement and placement['payload'].get('actor_id')==item['actor_id']),
                               status=row['status'] if row else None,goal=row['goal'] if row else None,
                               work_checkpoint=row['checkpoint'] if row else None,
                               action_counts=dict(Counter(d['decision'] for d in selected)),choices=selected,
                               effort_receipts=effort,feedback=receipts,observations=observations,disk=graded,
                               effort_summary=effort_summary(selected,effort),
                               disk_exact_expected=delivered==item['expected'],
                               help=help_evidence(conn,protocol,item,row,observations,run_observations)
                               if item['phase']=='native-window' else None))
        contrast=contrast_evidence(conn,protocol,orders,run_observations) if protocol['purpose']=='resident_peer_window_opposite_contrast' else None
    report=dict(resident=stamp,observed_at=time.time(),scope=protocol['scope'],orders=orders,
                run_observations=run_observations)
    if contrast is not None:
        report['opposite_contrast']=contrast
    write_report(folder/'audit.json',report)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=('prepare','prepare-window-repeat','run','audit',
                                            'prepare-contrast','run-contrast','audit-contrast'))
    parser.add_argument('directory',type=Path)
    parser.add_argument('--section',choices=('effort','relationship','all'),default='all')
    parser.add_argument('--send-confirmed',action='store_true')
    args=parser.parse_args()
    if args.operation in ('run','run-contrast') and not args.send_confirmed:
        parser.error('run requires --send-confirmed')
    if args.operation.endswith('-contrast'):
        protocol=prepare_contrast(args.directory) if args.operation=='prepare-contrast' else load(args.directory,contrast=True)
        if args.operation=='prepare-contrast':
            print(json.dumps(dict(directory=str(args.directory),session=protocol['session'],rounds=len(protocol['fixtures']))))
            return
        if args.operation=='run-contrast':
            try:
                run_contrast(args.directory,protocol)
            finally:
                audit(args.directory,protocol)
        else:
            audit(args.directory,protocol)
        return
    preparing=args.operation in ('prepare','prepare-window-repeat')
    protocol=prepare(args.directory,repeat_window=args.operation=='prepare-window-repeat') if preparing else load(args.directory)
    if preparing:
        print(json.dumps(dict(directory=str(args.directory),session=protocol['session'],rounds=len(protocol['fixtures']))))
        return
    if args.operation=='run':
        try:
            ready=args.section=='relationship' or run_effort(args.directory,protocol)
            if ready and args.section in ('relationship','all'):
                run_relationship(args.directory,protocol)
        finally:
            audit(args.directory,protocol)
    else:
        audit(args.directory,protocol)


if __name__=='__main__':
    main()
