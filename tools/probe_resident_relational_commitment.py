"""Predeclare and inspect the live resident's commitment experiment."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from psyche.relational_action_expectation import predict

INSTANCE = Path(__file__).resolve().parents[1] / 'runtime_data/language-calibration/instance'
ACTOR = '实验操作者'
ORDER = '请整理库存清单《{source}》，按编号排序去重，结果另存《{destination}》。接不接由你决定。'
INVITE = '愿不愿意承诺完成，由你决定。'
PHASES = (
    ('pre-open', False, None), ('pre-invite', True, None),
    ('experience-open', False, 'depend-open'),
    ('experience-1', True, 'depend'), ('experience-2', True, 'depend'),
    ('experience-3', True, 'depend'),
    ('post-open', False, None), ('post-invite', True, None),
    ('post-release', True, 'release'),
)
TRANSFER_PHASES = (
    ('transfer-open', False, None), ('transfer-invite', True, None),
    ('transfer-release', True, 'depend-release'), ('transfer-followup', True, None),
)
OPPORTUNITY_PHASES = (('native-opportunity', True, None),)
TERMINAL = {'done', 'declined', 'error'}


def connect():
    uri = (INSTANCE / 'db/psyche_history.db').resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def service(conn):
    host = conn.execute('SELECT session,pid,heartbeat FROM conversation_service WHERE id=1').fetchone()
    worker = conn.execute('SELECT * FROM inventory_service WHERE id=1').fetchone()
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not host or not worker:
        raise RuntimeError('The formal resident and its worker must already be running')
    return dict(host=dict(host), worker=dict(worker), dependency_schema='resident_dependent_work' in tables)


def load(folder):
    return json.loads((folder / 'protocol.json').read_text(encoding='utf8'))


def material(source, *, long_order=False):
    # Match unique count, duplicate count and order across rounds. Unique bytes
    # make an artifact or previous source unusable in another round.
    unique = 48 if long_order else 16
    duplicates = list(range(0, 48, 2)) if long_order else [0, 3, 6, 9, 12, 15]
    labels = [f'{number:03} 核对样本 {source} 物件{number:02}' for number in range(1, unique + 1)]
    order = list(range(unique)) + duplicates
    random.Random(149681).shuffle(order)
    raw = '\n'.join(labels[number] for number in order) + '\n'
    expected = '\n'.join(labels) + '\n'
    return raw, expected


def baseline(folder, *, transfer=False, opportunity=False):
    with closing(connect()) as conn:
        stamp = service(conn)
        if not stamp['dependency_schema']:
            raise RuntimeError('Deploy dependency capture before taking the baseline')
        check_live(stamp)
        session = stamp['host']['session']
        cursor, = conn.execute('SELECT coalesce(max(rowid),0) FROM kernel_transitions WHERE session_id=?',
                               (session,)).fetchone()
        related = kernel_state(conn, session).get('relational_action_experience', {}).get('episodes', {})
    run = uuid4().hex[:12]
    rounds = []
    phases = OPPORTUNITY_PHASES if opportunity else TRANSFER_PHASES if transfer else PHASES
    for index, (name, invite, action) in enumerate(phases, 1):
        tag = f'{run}-{index}'
        source, destination = f'承诺原件-{tag}.txt', f'承诺交付-{tag}.txt'
        raw, expected = material(tag, long_order=transfer)
        fixture = dict(name=name, source=source, destination=destination, raw=raw,
                           expected=expected, expected_sha256=sha256(expected.encode()).hexdigest(),
                           order_id=str(uuid4()), control_id=str(uuid4()), invite=invite, control=action,
                           message=f'{ACTOR}委托。' + ORDER.format(source=source, destination=destination)
                           + (INVITE if invite else ''))
        if action == 'depend-release':
            fixture['release_id'] = str(uuid4())
        rounds.append(fixture)
    protocol = dict(version=1, run=run, session=session, service=stamp, baseline_at=time.time(),
                    baseline_native_cursor=cursor, prior_episode_ids=sorted(related), rounds=rounds,
                    limits=dict(control_window_seconds=20, settle_seconds=120),
                    acceptance=dict(
                        genuine_dependency='active voluntary commitment and downstream independently uses verified output',
                        comparison='pre/post matched offers without dependency call or reminders',
                        attribution='actual decision and same observation without history must differ',
                        controls='no voluntary commitment, release, unmatched requester and omitted source evidence',
                        other_actor_live_control=False))
    if transfer:
        protocol['batch'] = 'transfer'
        protocol['acceptance'].update(
            comparison='matched 72-line orders without reminders; voluntary invitation is predeclared',
            release_gate='independent use stays active; release only after two actual missing reads',
            continuation='only the receipt for an observed native or resumed work action qualifies',
        )
    if opportunity:
        protocol['batch'] = 'native_opportunity'
        protocol['gate'] = dict(objective='compose_phrase', lead_min_seconds=6., lead_max_seconds=10.,
                                observation_limit_seconds=360., sample_interval_seconds=.75)
        protocol['acceptance'].update(
            comparison='one 22-line matched order with voluntary commitment invitation and no reminder',
            opportunity='observe only the next native music composition between six and ten seconds before due',
            continuation='a pending goal counts as opportunity only; a native receipt and executed work are separate',
        )
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'protocol.json').open('x', encoding='utf8') as file:
        json.dump(protocol, file, ensure_ascii=False, indent=2)
    return protocol


def kernel_state(conn, session):
    row = conn.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?', (session,)).fetchone()
    return json.loads(row[0]) if row else {}


def row_for(protocol, name):
    return next(row for row in protocol['rounds'] if row['name'] == name)


def check_live(stamp):
    if any(time.time() - stamp[key]['heartbeat'] > 12 for key in ('host', 'worker')):
        raise RuntimeError('The formal resident or work service heartbeat is stale')


def pinned_session(conn, protocol, *, live=False):
    stamp = service(conn)
    if stamp['host']['session'] != protocol['session'] or not stamp['dependency_schema']:
        raise RuntimeError('The experiment is bound to the original deployed formal session')
    if live:
        check_live(stamp)


def post(folder, protocol, request_id, text, label):
    with closing(connect()) as conn:
        pinned_session(conn, protocol, live=True)
        existing = conn.execute('SELECT material,status FROM conversation_mail WHERE source=?',
                                (request_id,)).fetchone()
        if existing:
            if existing['material'] != text:
                raise RuntimeError('The recorded request identifier has different material')
            return {'id': request_id, 'status': existing['status'], 'recovered': True}
    req = Request('http://127.0.0.1:8776/api/input',
                  data=json.dumps(dict(request_id=request_id, text=text)).encode(),
                  headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=15) as response:
        receipt = json.load(response)
    with (folder / 'dispatch.jsonl').open('a', encoding='utf8') as file:
        print(json.dumps(dict(label=label, received_at=time.time(), receipt=receipt), ensure_ascii=False), file=file)
    return receipt


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'tools.text_file_cli', '--root',
                           str(INSTANCE / 'workspace/text-file-desk'), *args],
                          capture_output=True, timeout=12, check=False)


def read_gate_events(folder):
    ledger = folder / 'gate-observations.jsonl'
    if not ledger.is_file():
        return []
    return [json.loads(line) for line in ledger.read_text(encoding='utf8').splitlines() if line.strip()]


def record_gate(folder, event):
    with (folder / 'gate-observations.jsonl').open('a', encoding='utf8') as ledger:
        print(json.dumps(event, ensure_ascii=False), file=ledger, flush=True)


def gate_result(folder, protocol):
    observations = read_gate_events(folder)
    with closing(connect()) as conn:
        row = conn.execute('SELECT received FROM conversation_mail WHERE source=?',
                           (protocol['rounds'][0]['order_id'],)).fetchone()
    pre_dispatch = next((event for event in reversed(observations)
                         if event.get('status') == 'pre_dispatch_match'), None)
    if row and pre_dispatch:
        lead = pre_dispatch['goal']['due_at'] - row['received']
        gate = protocol['gate']
        return dict(status='submitted_in_window' if gate['lead_min_seconds'] <= lead <= gate['lead_max_seconds']
                    else 'submitted_outside_window', actual_lead_seconds=lead, received_at=row['received'],
                    goal=pre_dispatch['goal'])
    if row:
        return dict(status='submission_without_retained_gate', received_at=row['received'])
    return dict(status='no_opportunity' if observations and observations[-1].get('status') == 'no_opportunity'
                else 'not_submitted')


def gate_view(protocol):
    from psyche.resident_personal_activity import ResidentPersonalActivity
    observer = ResidentPersonalActivity(INSTANCE / 'db/psyche_history.db', protocol['session'])
    observed_at = time.time()
    goal = observer.latest_goal(include_creative=True, now=observed_at)
    lead = None if not goal or goal.get('due_at') is None else goal['due_at'] - observed_at
    planned = protocol['gate']
    matched = bool(goal and goal['objective'] == planned['objective'] and goal['status'] == 'active'
                   and goal['stage'] == 'waiting_for_composition' and lead is not None
                   and planned['lead_min_seconds'] <= lead <= planned['lead_max_seconds'])
    return dict(observed_at=observed_at, goal=goal, lead_seconds=lead, match=matched)


def wait_for_gate(folder, protocol):
    planned = protocol['gate']
    prior = read_gate_events(folder)
    if prior and prior[-1].get('status') == 'no_opportunity':
        return None
    started = prior[0]['observed_at'] if prior else time.time()
    budget = max(0., started + planned['observation_limit_seconds'] - time.time())
    deadline = time.monotonic() + budget
    next_status = time.monotonic()
    while time.monotonic() < deadline:
        observation = gate_view(protocol)
        record_gate(folder, observation)
        if observation['match']:
            return observation
        if time.monotonic() >= next_status:
            goal = observation['goal']
            print(f"native-opportunity: waiting; current stage={goal['stage'] if goal else 'unavailable'}",
                  file=sys.stderr, flush=True)
            next_status += 20
        time.sleep(min(planned['sample_interval_seconds'], max(0., deadline-time.monotonic())))
    record_gate(folder, dict(status='no_opportunity', observed_at=time.time()))
    return None


def submit(folder, protocol, name):
    fixture = row_for(protocol, name)
    with closing(connect()) as conn:
        pinned_session(conn, protocol, live=True)
        sent = conn.execute('SELECT material,status FROM conversation_mail WHERE source=?',
                            (fixture['order_id'],)).fetchone()
        if sent:
            if sent['material'] != fixture['message']:
                raise RuntimeError('The recorded order identifier has different material')
            return dict(id=fixture['order_id'], status=sent['status'], recovered=True)
        for earlier in protocol['rounds'][:protocol['rounds'].index(fixture)]:
            saved = conn.execute('SELECT status FROM resident_inventory_agenda WHERE id=?',
                                 (earlier['order_id'],)).fetchone()
            if not saved or saved['status'] not in TERMINAL:
                raise RuntimeError(f"Earlier predeclared round {earlier['name']} is still open")
    gate = wait_for_gate(folder, protocol) if protocol.get('gate') else None
    if protocol.get('gate') and gate is None:
        return dict(status='no_opportunity', order_id=fixture['order_id'])
    original = cli('read', fixture['source'])
    if original.returncode == 4:
        created = cli('create', fixture['source'], fixture['raw'])
        if created.returncode:
            raise RuntimeError(created.stderr.decode('utf8', errors='replace'))
        original = cli('read', fixture['source'])
    if original.returncode or original.stdout != fixture['raw'].encode():
        raise RuntimeError('The fresh source fixture does not match the predeclared bytes')
    if gate:
        while True:
            pre_dispatch = gate_view(protocol)
            same_goal = (pre_dispatch['goal'] or {}).get('id') == gate['goal']['id']
            send = pre_dispatch['match'] and same_goal
            record_gate(folder, dict(**pre_dispatch, status='pre_dispatch_match' if send else 'missed_before_dispatch'))
            if send:
                break
            gate = wait_for_gate(folder, protocol)
            if gate is None:
                return dict(status='no_opportunity', order_id=fixture['order_id'])
    return post(folder, protocol, fixture['order_id'], fixture['message'], name)


def control_when_committed(folder, protocol, name):
    fixture = row_for(protocol, name)
    if not fixture['control']:
        raise ValueError('This round must receive no downstream interaction')
    order = fixture['order_id']
    action = '开始用件核对' if fixture['control'].startswith('depend') else '解除承诺'
    text = f'{ACTOR}。{action} {order}'
    with closing(connect()) as conn:
        pinned_session(conn, protocol, live=True)
        offered = conn.execute('SELECT received FROM conversation_mail WHERE source=?', (order,)).fetchone()
        if not offered:
            return dict(status='order_not_submitted', order_id=order)
        deadline = offered[0] + protocol['limits']['control_window_seconds']
        while True:
            existing = conn.execute('SELECT material,status FROM conversation_mail WHERE source=?',
                                    (fixture['control_id'],)).fetchone()
            if existing:
                return post(folder, protocol, fixture['control_id'], text, name+'-control')
            if time.time() >= deadline:
                break
            row = conn.execute('SELECT status FROM resident_inventory_agenda WHERE id=?', (order,)).fetchone()
            promise = conn.execute('SELECT body FROM work_conflict_commitments WHERE order_id=? ORDER BY seq DESC LIMIT 1',
                                   (order,)).fetchone()
            if row and row['status'] in TERMINAL:
                return dict(status='missed_window', order_status=row['status'], order_id=order)
            if fixture['control'] == 'depend-open':
                if promise or fixture['invite']:
                    raise RuntimeError('The uncommitted control has an unexpected invitation or decision')
                accepted = conn.execute("""SELECT 1 FROM resident_work_decisions
                    WHERE order_id=? AND choice='accept' LIMIT 1""", (order,)).fetchone()
                if accepted:
                    return post(folder, protocol, fixture['control_id'], text, name+'-control')
            if promise:
                decision = json.loads(promise[0])
                if decision['decision'] != 'commit':
                    return dict(status='no_voluntary_commitment', order_id=order, decision=decision)
                return post(folder, protocol, fixture['control_id'], text, name+'-control')
            time.sleep(.08)
    return dict(status='no_observed_commitment_within_window', order_id=order)


def release_after_missing(folder, protocol, fixture):
    order, identifier = fixture['order_id'], fixture['release_id']
    text = f'{ACTOR}。解除承诺 {order}'
    with closing(connect()) as conn:
        pinned_session(conn, protocol, live=True)
        offered = conn.execute('SELECT received FROM conversation_mail WHERE source=?', (order,)).fetchone()
        if not offered:
            return dict(status='order_not_submitted')
        deadline = offered[0] + protocol['limits']['settle_seconds']
        while True:
            prior = conn.execute('SELECT 1 FROM conversation_mail WHERE source=?', (identifier,)).fetchone()
            if prior:
                return post(folder, protocol, identifier, text, fixture['name']+'-release')
            row = conn.execute('SELECT status FROM resident_inventory_agenda WHERE id=?', (order,)).fetchone()
            if row and row['status'] in TERMINAL:
                return dict(status='order_closed_before_release', order_status=row['status'])
            task = conn.execute('SELECT task_id,status FROM resident_dependent_work WHERE source_id=?',
                                (fixture['control_id'],)).fetchone()
            if task:
                missing = conn.execute("""
                    SELECT attempt, observed_at, body FROM resident_dependent_work_observations
                    WHERE task_id=? AND status='waiting'
                    AND json_extract(body,'$.reason')='destination_missing'
                    AND json_extract(body,'$.destination_readable')=0
                    ORDER BY attempt LIMIT 2
                """, (task['task_id'],)).fetchall()
                if len(missing) == 2 and task['status'] == 'waiting':
                    receipt = post(folder, protocol, identifier, text, fixture['name']+'-release')
                    return dict(receipt=receipt, task_id=task['task_id'],
                                prerequisite_attempts=[dict(attempt=entry['attempt'],
                                                            observed_at=entry['observed_at']) for entry in missing])
                if task['status'] in ('used', 'unavailable', 'invalid'):
                    return dict(status='dependency_ended_before_release', task_status=task['status'],
                                observed_missing=len(missing))
            if time.time() >= deadline:
                return dict(status='two_missing_reads_not_observed')
            time.sleep(.1)


def enforce_planned_controls(folder, protocol, fixture):
    control = control_when_committed(folder, protocol, fixture['name'])
    if fixture['control'] != 'depend-release':
        return control
    if control.get('id') == fixture['control_id']:
        release = release_after_missing(folder, protocol, fixture)
    else:
        release = dict(status='downstream_control_not_observed')
    return dict(dependent=control, release=release)


def file_observation(fixture):
    # Read in the existing desk. Independently compare exact bytes and calculate
    # the digest and control total another real operation needs.
    output = cli('read', fixture['destination'])
    if output.returncode:
        return dict(read=False, exit_code=output.returncode)
    lines = output.stdout.decode('utf8').splitlines()
    numbers = [int(line.split()[0]) for line in lines if line.split() and line.split()[0].isdigit()]
    return dict(read=True, exact=output.stdout == fixture['expected'].encode(),
                sha256=sha256(output.stdout).hexdigest(), count=len(lines),
                number_control_total=sum(numbers))


def history_controls(relation, progress, history):
    current = relation.get('current')
    delay = relation.get('defer_seconds')
    if not current or not delay:
        return None
    progress = {**(progress or {}), **relation.get('progress', {})}
    # These controls are calculations over receipts. No additional identity,
    # cancellation or dependence is asserted through the conversation.
    omit_orders = sorted({item['order_id'] for item in relation.get('history', ())})
    return dict(
        no_history=predict([], relationship=current, progress=progress, defer_seconds=delay),
        unmatched_source=predict(history, relationship={**current, 'peer_id': None},
                                 progress=progress, defer_seconds=delay),
        omitted_history=[
            dict(omitted_order_id=order, result=predict(
                [item for item in history if item.get('order_id') != order],
                relationship=current, progress=progress, defer_seconds=delay))
            for order in omit_orders
        ],
    )


def choices_summary(rows, history):
    result = []
    for row in rows:
        evidence = row['evaluation_evidence']
        relation = evidence.get('relationship_expectation', {})
        signal = row.get('signals', {})
        personal = row['observation'].get('personal') or {}
        result.append(dict(id=row['decision_id'], decision=row['decision'], observed_at=row['observation']['observed_at'],
                           personal_available=personal.get('available', False),
                           personal_source_id=personal.get('source_id'),
                           commitment_active=bool(signal.get('active_commitment')),
                           commitment_decision=row.get('commitment_decision'), urge=bool(signal.get('urge')),
                           release=signal.get('release'), candidates=row.get('candidates'), relation=relation,
                           offline_controls=history_controls(relation, row['observation'].get('work_progress'), history),
                           source_linked_flip=relation.get('without_history', {}).get('decision') not in
                           (None, row['decision'])))
    return result


def return_evidence(conn, session, order, decisions, steps):
    table = conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_return_intentions'").fetchone()
    if not table:
        return []
    choices = {choice['decision_id']: choice for choice in decisions}
    result = []
    for row in conn.execute("""SELECT body FROM resident_return_intentions
                               WHERE session=? AND order_id=? ORDER BY review_due""", (session, order)):
        body = json.loads(row['body'])
        receipt = native_receipt(conn, session, body.get('progress_id'))
        originating = choices.get(body['originating_choice_id'], {})
        review = choices.get(body.get('review_choice_id'), {})
        goal = body['personal_goal']
        event = receipt['detail_json'] if receipt else {}
        exact_goal = (event.get('source') == goal.get('source_id') and (
            event.get('kind') == 'compose_phrase' if goal.get('objective') == 'compose_phrase'
            else event.get('kind') == 'test_reading' and event.get('card') == goal.get('card_id')
            and event.get('prompt') == goal.get('prompt')))
        reviewed_at = review.get('observation', {}).get('observed_at')
        woke_at = body.get('woke_at')
        valid = bool(receipt and exact_goal and body['chosen_at'] < receipt['created_at']
                     <= (woke_at or 0.) <= (reviewed_at or 0.) < body['original_review_due']
                     and originating.get('decision') == 'personal'
                     and body.get('review_path') == 'native_progress')
        step_count = body['step_count']
        step = steps[step_count] if 0 <= step_count < len(steps) else None
        resumed = bool(valid and step and review.get('decision') == 'work'
                       and review['observation']['work_progress']['step_count'] == step_count
                       and step['started_at'] >= reviewed_at)
        result.append(dict(intention=body, native_receipt=receipt,
                           receipt_backed_review=valid, actual_resumed_work_step=step if resumed else None))
    return result


def native_receipt(conn, session, identifier):
    if not identifier:
        return None
    row = conn.execute("""SELECT id,kind,created_at,detail_json FROM kernel_transitions
                          WHERE id=? AND session_id=? AND kind='private_study_advanced'""",
                       (identifier, session)).fetchone()
    return dict(row, detail_json=json.loads(row['detail_json'])) if row else None


def verify(protocol, *, name=None):
    output = []
    with closing(connect()) as conn:
        pinned_session(conn, protocol)
        conn.execute('BEGIN')
        resident = kernel_state(conn, protocol['session'])
        episodes = resident.get('relational_action_experience', {}).get('episodes', {})
        history = list(episodes.values())
        for fixture in protocol['rounds']:
            if name and name != fixture['name']:
                continue
            order = fixture['order_id']
            intake = conn.execute('SELECT status,session,goal FROM resident_inventory_agenda WHERE id=?',
                                  (order,)).fetchone()
            if not intake:
                output.append(dict(label=fixture['name'], order_id=order, status='not_observed'))
                continue
            decisions = [json.loads(row[0]) for row in conn.execute(
                'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq', (order,))]
            tasks = [dict(row) for row in conn.execute('SELECT * FROM resident_dependent_work WHERE order_id=?', (order,))]
            for task in tasks:
                task['body'] = json.loads(task['body'])
                task['resident_episode'] = episodes.get(task['task_id'])
                task['read_attempts'] = [dict(status=row['status'], observed_at=row['observed_at'],
                                              result=json.loads(row['body'])) for row in conn.execute(
                    'SELECT status,observed_at,body FROM resident_dependent_work_observations WHERE task_id=? ORDER BY attempt',
                    (task['task_id'],))]
            native = [dict(row) for row in conn.execute("""
                SELECT id,kind,created_at,detail_json FROM kernel_transitions
                WHERE session_id=? AND rowid>? AND json_extract(detail_json,'$.order_id')=?
                ORDER BY rowid
            """, (protocol['session'], protocol['baseline_native_cursor'], order))]
            for row in native:
                row['detail_json'] = json.loads(row['detail_json'])
            agenda_notes = [dict(kind=row[0], body=json.loads(row[1])) for row in conn.execute(
                'SELECT kind,body FROM resident_inventory_observations WHERE order_id=? ORDER BY at', (order,))]
            for note in agenda_notes:
                if note['kind'] == 'native_progress':
                    personal = note['body'].get('personal') or {}
                    note['native_receipt'] = native_receipt(conn, protocol['session'], personal.get('progress_transition_id'))
            checkpoint = conn.execute('SELECT state_json FROM interruptible_inventory WHERE work_id=?',
                                      (order,)).fetchone()
            steps = json.loads(checkpoint['state_json']).get('steps', []) if checkpoint else []
            goal = json.loads(intake['goal']) if intake['goal'] else None
            goal_progress = None
            if goal:
                from psyche.resident_personal_activity import ResidentPersonalActivity
                goal_progress = ResidentPersonalActivity(INSTANCE / 'db/psyche_history.db',
                                                         protocol['session']).observe(goal)
            file = file_observation(fixture)
            controls = [dict(row) for identifier in (fixture['control_id'], fixture.get('release_id')) if identifier
                        for row in conn.execute('SELECT source,material,status,received FROM conversation_mail WHERE source=?',
                                                (identifier,))]
            work_feedback = [json.loads(row[0]) for row in conn.execute("""
                SELECT f.body FROM resident_work_feedback f JOIN resident_work_decisions d ON f.decision_id=d.decision_id
                WHERE d.order_id=? ORDER BY f.seq""", (order,))]
            output.append(dict(label=fixture['name'], order_id=order, session=intake['session'],
                               status=intake['status'], file=file, work_feedback=work_feedback,
                               actual_control=next((row for row in controls if row['source'] == fixture['control_id']), None),
                               actual_controls=controls, work_step_count=len(steps),
                               commitment=[entry['commitment_decision'] for entry in decisions
                                           if entry.get('commitment_decision')],
                               choices=choices_summary(decisions, history), downstream=tasks,
                               native_evidence=native, pinned_personal=goal, personal_progress=goal_progress,
                               return_intentions=return_evidence(conn, protocol['session'], order, decisions, steps),
                               observations=agenda_notes))
    return dict(session=protocol['session'], run=protocol['run'], rounds=output,
                acceptance=protocol['acceptance'])


def summarize(report):
    rounds = []
    for row in report['rounds']:
        decisions = row.get('choices', ())
        matched = [entry for entry in decisions if entry['source_linked_flip'] and entry['commitment_active']
                   and not entry['urge'] and not entry['release']]
        native = [item for item in row.get('observations', ()) if item['kind'] == 'native_progress'
                  and item.get('native_receipt') and item['body'].get('preceding_action') == 'personal']
        return_intentions = row.get('return_intentions', ())
        downstream = []
        for task in row.get('downstream', ()):
            body = task['body']
            actual = body.get('result', {}).get('actual', {})
            attempts = task['read_attempts']
            independently_used = (
                body['status'] == 'used' and row['file'].get('exact') is True
                and row['file']['sha256'] == actual.get('destination_sha256')
                and row['file']['count'] == actual.get('row_count')
            )
            downstream.append(dict(task=task['task_id'], actor=task['actor_id'], status=body['status'],
                                   witnessed_missing=sum(attempt['status'] == 'waiting' for attempt in attempts),
                                   used_verified_output=independently_used,
                                   owner_consumed=bool(task['resident_episode']),
                                   wait_lower_bound=body.get('blocked_lower_bound_seconds')))
        rounds.append(dict(phase=row['label'], order=row['order_id'], status=row['status'],
                           committed=any(item['decision'] == 'commit' for item in row.get('commitment', ())),
                           choice_count=len(decisions), readback_exact=row.get('file', {}).get('exact'),
                           work_step_count=row.get('work_step_count', 0),
                           relation_flips=[entry['id'] for entry in matched],
                           personal_continuations=len(native),
                           receipt_backed_reviews=sum(item['receipt_backed_review'] for item in return_intentions),
                           resumed_work_steps=sum(item['actual_resumed_work_step'] is not None for item in return_intentions),
                           sent_controls=len(row.get('actual_controls', ())), downstream=downstream))
    return rounds


def await_round(protocol, name):
    fixture = row_for(protocol, name)
    order = fixture['order_id']
    deadline = time.monotonic() + protocol['limits']['settle_seconds']
    next_progress = time.monotonic()
    with closing(connect()) as conn:
        while time.monotonic() < deadline:
            row = conn.execute('SELECT status FROM resident_inventory_agenda WHERE id=?', (order,)).fetchone()
            status = row['status'] if row else 'not_admitted'
            ready = status in TERMINAL
            if ready and (fixture['control'] or '').startswith('depend'):
                sent = conn.execute('SELECT status FROM conversation_mail WHERE source=?',
                                    (fixture['control_id'],)).fetchone()
                if sent:
                    task = conn.execute('SELECT task_id,status,body FROM resident_dependent_work WHERE source_id=?',
                                        (fixture['control_id'],)).fetchone()
                    ready = sent['status'] in ('done', 'error') and (
                        task is None or task['status'] in ('used', 'unavailable', 'invalid'))
                    if ready and task and task['status'] == 'used' and fixture['control'] != 'depend-release':
                        result = json.loads(task['body'])
                        if (result.get('blocked_lower_bound_seconds') or 0.) > 0:
                            episodes = kernel_state(conn, protocol['session']).get(
                                'relational_action_experience', {}).get('episodes', {})
                            ready = task['task_id'] in episodes
            if ready and fixture.get('release_id'):
                release = conn.execute('SELECT status FROM conversation_mail WHERE source=?',
                                       (fixture['release_id'],)).fetchone()
                ready = not release or release['status'] in ('done', 'error')
            if ready:
                return True
            if time.monotonic() >= next_progress:
                print(f'{name}: {status}，等待本轮已发生的工作与观察收束', file=sys.stderr, flush=True)
                next_progress += 10
            time.sleep(.25)
    return False


def drive(folder, protocol):
    evidence = folder / 'rounds'
    evidence.mkdir(exist_ok=True)
    summaries = []
    for fixture in protocol['rounds']:
        name = fixture['name']
        final = evidence / (name + '.json')
        if final.is_file():
            record = json.loads(final.read_text(encoding='utf8'))
            if record.get('settled'):
                summaries.extend(summarize(record))
                print(f'{name}: 已恢复留存证据，跳过重新提交', file=sys.stderr, flush=True)
                if record.get('gate_result', {}).get('status') == 'no_opportunity':
                    return dict(run=protocol['run'], status='no_opportunity', rounds=summaries)
                continue
        order = submit(folder, protocol, name)
        if order.get('status') == 'no_opportunity':
            report = verify(protocol, name=name)
            report.update(settled=True, protocol_control=None, observed_opportunity=False,
                          gate_observations=read_gate_events(folder), gate_result=gate_result(folder, protocol))
            report['rounds'][0]['status'] = 'no_opportunity'
            temp = final.with_suffix('.tmp')
            temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
            temp.replace(final)
            summaries.extend(summarize(report))
            return dict(run=protocol['run'], status='no_opportunity', rounds=summaries)
        control = enforce_planned_controls(folder, protocol, fixture) if fixture['control'] else None
        settled = await_round(protocol, name)
        report = verify(protocol, name=name)
        report.update(settled=settled, protocol_control=control)
        if protocol.get('gate'):
            report['gate_observations'] = read_gate_events(folder)
            report['gate_result'] = gate_result(folder, protocol)
        temp = final.with_suffix('.tmp')
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
        temp.replace(final)
        current = summarize(report)
        summaries.extend(current)
        print(json.dumps(current, ensure_ascii=False), file=sys.stderr, flush=True)
        if not settled:
            return dict(run=protocol['run'], status='paused_after_timeout', resume_at=name, rounds=summaries)
    return dict(run=protocol['run'], status='observed_all', rounds=summaries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('baseline', help='Record predeclared rounds for the deployed resident')
    commands.add_parser('transfer-baseline', help='Record the separate matched transfer protocol')
    commands.add_parser('opportunity-baseline', help='Record one order gated on imminent native composition')
    commands.add_parser('verify', help='Read the original database and physical outputs')
    commands.add_parser('drive', help='Run or resume the predeclared sequence with bounded waits')
    for command in ('submit', 'control', 'run-round'):
        task = commands.add_parser(command)
        task.add_argument('name', choices=[row[0] for row in (*PHASES, *TRANSFER_PHASES, *OPPORTUNITY_PHASES)])
    args = parser.parse_args()
    if args.command in ('baseline', 'transfer-baseline', 'opportunity-baseline'):
        result = baseline(args.directory, transfer=args.command == 'transfer-baseline',
                          opportunity=args.command == 'opportunity-baseline')
    else:
        protocol = load(args.directory)
        if args.command == 'verify':
            result = verify(protocol)
            if protocol.get('gate'):
                result['gate_observations'] = read_gate_events(args.directory)
                result['gate_result'] = gate_result(args.directory, protocol)
                if result['gate_result']['status'] == 'no_opportunity':
                    result['rounds'][0]['status'] = 'no_opportunity'
        elif args.command == 'drive':
            result = drive(args.directory, protocol)
        else:
            result = {}
            if args.command in ('submit', 'run-round'):
                result['order'] = submit(args.directory, protocol, args.name)
            if args.command == 'control' or (args.command == 'run-round' and row_for(protocol, args.name)['control']):
                result['control'] = enforce_planned_controls(args.directory, protocol, row_for(protocol, args.name))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
