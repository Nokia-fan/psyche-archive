"""Stage, submit, and audit matched inventory recall orders on the resident web session."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

from tools.phi_experiment_record import RESIDENT


DATABASE = RESIDENT / 'db/psyche_history.db'
DESK = RESIDENT / 'workspace/text-file-desk'
WEB_INPUT = 'http://127.0.0.1:8776/api/input'
ORDER = (3, 0, 6, 3, 1, 4, 7, 0, 2, 6, 5, 1)
FIRST = ('紫布袋', '锡量杯', '橡木尺', '纸墨盒', '方铜扣', '软麻绳', '青瓷碟', '钢弹簧')
SECOND = ('蓝帆布', '银茶漏', '松木梳', '绒针包', '圆铁环', '细棉线', '白陶杯', '铁垫片')
LABELS = ('encode', 'repeat', 'rebind', 'repeat-rebind')
TERMINAL = {'done', 'declined', 'failed'}


def snapshot():
    conn = sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute('BEGIN')
    return closing(conn)


def session(conn):
    row = conn.execute("""
        SELECT b.internal_session_id FROM session_bindings b JOIN conversation_service s
          ON s.session = b.internal_session_id
        WHERE b.channel='web' AND b.bot_account='local_bot' AND b.sender_id='local_user'
          AND b.enabled=1
    """).fetchone()
    if not row:
        raise RuntimeError('The resident database has no service for the local web session')
    return row[0]


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_json(path, value, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    try:
        if exclusive:
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def recorded_numbers(conn):
    # Inspect extant checkpoints and both old and new completed receipts.
    sql = """
        SELECT CAST(r.key AS INTEGER) FROM interruptible_inventory i,json_each(i.state_json,'$.records') r
        UNION
        SELECT CAST(json_extract(r.value,'$.number') AS INTEGER)
        FROM resident_work_feedback f,json_each(f.body,'$.outcome.records') r
    """
    used = {row[0] for row in conn.execute(sql)}
    return used


def prepare(folder):
    path = folder / 'protocol.json'
    if path.exists():
        return read_json(path)
    with snapshot() as conn:
        resident_session = session(conn)
        used = recorded_numbers(conn)
        baseline = conn.execute('SELECT count(*) FROM resident_work_feedback').fetchone()[0]
    # Allocate a sparse, high fresh block instead of reusing familiar short identifiers.
    while True:
        start = 100_000_000 + secrets.randbelow(800_000_000)
        numbers = [start + 17 * i for i in range(len(FIRST))]
        if not used.intersection(numbers):
            break
    run_id = uuid4().hex
    conditions = []
    for index, label in enumerate(LABELS):
        values = FIRST if index < 2 else SECOND
        rows = [f'{number} {item}' for number, item in zip(numbers, values)]
        source, dest = f'提取原件-{run_id}-{index+1}.txt', f'提取交付-{run_id}-{index+1}.txt'
        # No trailing LF: the executor splits even a trailing blank into a process_row.
        text = '\n'.join(rows[i] for i in ORDER)
        expected = ''.join(row + '\n' for row in rows)
        conditions.append(dict(
            label=label, source=source, destination=dest, original=text, expected=expected,
            request_id=str(uuid5(NAMESPACE_URL, f'psyche-resident-retrieval:{run_id}:{label}')),
            message=f'请整理库存清单《{source}》，按编号排序去重，结果另存《{dest}》。接不接由你决定。',
        ))
    value = dict(version=1, run_id=run_id, purpose='matched_inventory_retrieval_and_rebinding',
                 created_at=time.time(), session=resident_session, database=str(DATABASE.resolve()),
                 baseline_feedback_count=baseline, numbers=numbers, row_order=list(ORDER),
                 conditions=conditions)
    try:
        save_json(path, value, exclusive=True)
    except FileExistsError:
        return read_json(path)
    return value


def command(action, name, *extra):
    return subprocess.run(
        [sys.executable, '-B', '-m', 'tools.text_file_cli', '--root', str(DESK),
         action, '--', name, *extra], capture_output=True, timeout=15,
    )


def verify_fixture(condition):
    source = command('read', condition['source'])
    if source.returncode == 4:
        command('create', condition['source'], condition['original'])
        source = command('read', condition['source'])
    if source.returncode or source.stdout != condition['original'].encode('utf-8'):
        raise RuntimeError(f"Cannot verify original fixture {condition['source']}")


def payloads(conn, sql, order_id):
    return [json.loads(row[0]) for row in conn.execute(sql, (order_id,))]


def inspect(conn, condition):
    order_id = condition['request_id']
    def one(sql):
        row = conn.execute(sql, (order_id,)).fetchone()
        return dict(row) if row else None

    mail = one('SELECT source,material,status,error,received FROM conversation_mail WHERE source=?')
    if mail and mail['material'] != condition['message']:
        raise RuntimeError('Request ID was previously assigned another message')
    agenda = one('SELECT status,session,error,seq FROM resident_inventory_agenda WHERE id=?')
    checkpoint = one('SELECT state_json FROM interruptible_inventory WHERE work_id=?')
    state = json.loads(checkpoint['state_json']) if checkpoint else {}
    charges = [dict(row) for row in conn.execute(
        'SELECT * FROM resident_inventory_resource WHERE order_id=? ORDER BY step', (order_id,)
    )]
    feedback = payloads(conn, '''
        SELECT body FROM resident_work_feedback
        WHERE json_extract(body,'$.order_id')=? ORDER BY seq
    ''', order_id)
    choices = payloads(conn, 'SELECT body FROM work_conflict_choices WHERE order_id=? ORDER BY seq', order_id)
    steps = state.get('steps', [])
    status = 'not_submitted'
    if mail:
        status = agenda['status'] if agenda else mail['status']
        if status == 'error':
            status = 'failed'
        elif status == 'done' and not agenda:
            status = 'unrouted'
    return dict(
        label=condition['label'], order_id=order_id, status=status, agenda=agenda, mail=mail,
        checkpoint_status=state.get('status'), checkpoint_error=state.get('error'),
        checkpoint_verified=state.get('verified'), steps=steps, charges=charges,
        counts=dict(phases=dict(Counter(step.get('phase') for step in steps)),
                    choices=dict(Counter(choice.get('decision') for choice in choices)),
                    cli=sum('action' in step for step in steps),
                    cli_errors=[step for step in steps if step.get('exit_code', 0)],
                    work_failures=sum(receipt['outcome'].get('verified') is False for receipt in feedback)),
        feedback=feedback, choices=choices,
    )


def submit(folder, protocol, label):
    index = LABELS.index(label)
    condition = protocol['conditions'][index]
    with snapshot() as conn:
        if session(conn) != protocol['session']:
            raise RuntimeError('The resident session changed')
        existing = inspect(conn, condition)
        if existing['mail']:
            return condition['request_id']
        if index and inspect(conn, protocol['conditions'][index - 1])['status'] not in TERMINAL:
            raise RuntimeError('Wait until the previous order reaches a terminal outcome')
    verify_fixture(condition)
    target = command('read', condition['destination'])
    if target.returncode != 4:
        # A concurrent invocation may have already posted the same order.
        with snapshot() as conn:
            if inspect(conn, condition)['mail']:
                return condition['request_id']
        raise RuntimeError('Destination is already present or cannot be verified')
    req = Request(WEB_INPUT, headers={'Content-Type': 'application/json'}, data=json.dumps(
        {'request_id': condition['request_id'], 'text': condition['message']},
    ).encode('utf-8'))
    with urlopen(req, timeout=30) as response:
        receipt = json.load(response)
    if receipt.get('id') != condition['request_id'] or not receipt.get('saved'):
        raise RuntimeError('Web receipt did not acknowledge the original request')
    save_json(folder / f'{label}-ack.json', receipt)
    return condition['request_id']


def file_evidence(condition):
    result = {}
    for name, expected in (('source', condition['original']), ('destination', condition['expected'])):
        observed = command('read', condition[name])
        expected = expected.encode('utf-8')
        result[name] = dict(exit_code=observed.returncode, exact_match=observed.returncode == 0
                            and observed.stdout == expected, expected_sha256=sha256(expected).hexdigest(),
                            observed_sha256=sha256(observed.stdout).hexdigest() if observed.returncode == 0 else None,
                            stderr=observed.stderr.decode('utf-8', errors='replace'))
    return result


def audit(folder, protocol):
    with snapshot() as conn:
        if session(conn) != protocol['session']:
            raise RuntimeError('The resident session changed')
        rows = [inspect(conn, condition) for condition in protocol['conditions']]
        captured_at = datetime.now(timezone.utc).isoformat()
    for condition, row in zip(protocol['conditions'], rows):
        if row['mail']:
            row['files'] = file_evidence(condition)
        if row['status'] == 'done':
            row['actual_success'] = (row['checkpoint_verified'] is True and
                                     row['files']['source']['exact_match'] and
                                     row['files']['destination']['exact_match'])
        else:
            row['actual_success'] = None
    result = dict(captured_at=captured_at, session=protocol['session'], run_id=protocol['run_id'], orders=rows)
    save_json(folder / 'audit.json', result)
    return result


def run(folder, protocol, timeout):
    for label in LABELS:
        submit(folder, protocol, label)
        deadline = time.monotonic() + timeout
        while True:
            with snapshot() as conn:
                status = inspect(conn, protocol['conditions'][LABELS.index(label)])['status']
            if status in TERMINAL:
                print(label, status, flush=True)
                break
            if status == 'unrouted' or time.monotonic() >= deadline:
                audit(folder, protocol)
                raise RuntimeError(f'{label} did not finish through the resident inventory agenda ({status})')
            time.sleep(.5)
    return audit(folder, protocol)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('command', choices=('prepare', 'submit', 'audit', 'run'))
    parser.add_argument('--condition', choices=LABELS)
    parser.add_argument('--timeout', type=float, default=600, help='seconds to wait per order on run')
    args = parser.parse_args()
    if args.command == 'submit' and not args.condition:
        parser.error('submit requires --condition')
    protocol = prepare(args.folder) if args.command in ('prepare', 'run') else read_json(args.folder / 'protocol.json')
    if args.command == 'submit':
        print(submit(args.folder, protocol, args.condition))
    elif args.command in ('audit', 'run'):
        report = audit(args.folder, protocol) if args.command == 'audit' else run(args.folder, protocol, args.timeout)
        print(json.dumps([dict(label=row['label'], status=row['status'], success=row['actual_success'])
                          for row in report['orders']], ensure_ascii=False))
    else:
        print(args.folder / 'protocol.json')


if __name__ == '__main__':
    main()
