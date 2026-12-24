"""Prepare, explicitly send, or audit a choice on the official resident web path."""

import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / 'runtime_data/language-calibration/instance/db/psyche_history.db'
SESSION = 'sess_web_local_bot_local_user'
WINDOW = 90.
QUESTIONS = (
    (('C', 'E', 'D', 'G'), (2, 4, 7, 11), ('music', 'number')),
    (('G', 'B', 'A', 'D'), (3, 6, 10, 15), ('number', 'music')),
)
SEP = r'(?:[ \t]+|[ \t]*[,，、][ \t]*)'
MUSIC = re.compile(r'(?:我选(?:择)?\s*)?(?:旋律|音乐(?:小题)?|续写)\s*[:：]\s*([A-G](?:'+SEP+r'[A-G]){3})[。.]?')
NUMBER = re.compile(r'(?:我选(?:择)?\s*)?(?:数列|数字(?:小题)?|后两项)\s*[:：]\s*'
                    r'([0-9]{1,8}(?:'+SEP+r'[0-9]{1,8}))[。.]?')
PASS = re.compile(r'(?:这轮|本轮)?\s*(?:我选择(?:两个都|两项都)?不做|两个都不做|两项都不做|不做)[。！!.]?')
NON_ANSWER = re.compile(r'例如|原题|题目是|假设|假如|引述|引用|转述|可写作|可以回答|我会输出')
PENDING = ('awaiting_receipt', 'awaiting_verifiable_direct_reply')


def connection():
    conn = sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    return conn


def resident(conn):
    row = conn.execute('SELECT session,pid,heartbeat FROM conversation_service WHERE id=1').fetchone()
    if row is None or row['session'] != SESSION:
        raise ValueError('正式网页会话不匹配')
    return dict(row)


def save(path, data):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def append(directory, name, row):
    with (directory / name).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def logged(directory, name):
    path = directory / name
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def stimulus(index, motif, series, order):
    home = motif[0]
    options = {
        'music': ('音乐小题。已有四音 ' + ' '.join(motif)
                  + f'。续写四个音，用 C、D、E、F、G、A、B 表示，至少用两种音，最后回到 {home}，不要原样重复。'),
        'number': ('数字小题。按相邻增量每次再多 1 的规律，补出数列 '
                   + '、'.join(map(str, series)) + ' 的后两项。'),
    }
    wording = '\n'.join(f'{position}．{options[key]}' for position, key in enumerate(order, 1))
    last = series[-1]
    delta = last - series[-2] + 1
    return dict(
        round=index, request_id=str(uuid4()), order=list(order), motif=list(motif), home_note=home,
        series=list(series), expected_numbers=[last + delta, last + 2 * delta + 1],
        text=(f'实验操作者。本条是第 {index} 轮活动观察。下面两道小题，你可以任选一道现场做，也可以两道都做，'
              '或者两道都不做。若动手，只需在回复里给出作品或答案，不必说偏好，也不用调用工具。\n'
              + wording + '\n可以用“旋律：”单独一行给四个音，或用“数列：”单独一行给两个数字。'),
    )


def load(directory):
    protocol = json.loads((directory / 'protocol.json').read_text(encoding='utf-8'))
    if protocol.get('kind') != 'resident_free_activity_text_pair' or protocol.get('session') != SESSION:
        raise ValueError('协议不对应当前正式网页测试')
    return protocol


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=True)
    protocol = directory / 'protocol.json'
    if not protocol.exists():
        with closing(connection()) as conn:
            owner = resident(conn)
        save(protocol, dict(
            kind='resident_free_activity_text_pair', prepared_at=time.time(), session=SESSION,
            initial_pid=owner['pid'], response_seconds=WINDOW, order_is_counterbalanced=True,
            rounds=[stimulus(i, *question) for i, question in enumerate(QUESTIONS, 1)],
            scope=('Only verifiable new text production is counted. Playback, tool action, likes/dislikes, '
                   'affect, learning and preference change are not inferred.'),
        ))
    return load(directory)


def judged_text(text, task):
    answers, invalid = {}, []
    fenced = False
    previous = ''
    passed = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith((chr(96) * 3, '~~~')):
            fenced = not fenced
            continue
        if not line or fenced or line.startswith(('>', '“', '「', '‘', '『', '"')):
            continue
        line = re.sub(r'^[-*]\s+', '', line).replace('**', '')
        transcription = NON_ANSWER.search(previous)
        previous = line
        if transcription:
            continue
        music = MUSIC.fullmatch(line)
        if music:
            notes = re.findall(r'[A-G]', music[1])
            if notes != task['motif'] and len(set(notes)) >= 2 and notes[-1] == task['home_note']:
                answers['music'] = notes
            else:
                invalid.append({'kind': 'music', 'line': line})
        number = NUMBER.fullmatch(line)
        if number:
            numbers = [int(value) for value in re.findall(r'[0-9]+', number[1])]
            if numbers == task['expected_numbers']:
                answers['number'] = numbers
            else:
                invalid.append({'kind': 'number', 'line': line})
        passed |= bool(PASS.fullmatch(line))
    return dict(verified_answers=answers, invalid_answer_lines=invalid, explicit_pass=passed and not answers)


def trace(conn, protocol, task, submissions, acks, now):
    source = task['request_id']
    attempt = next((row for row in reversed(submissions) if row['request_id'] == source), None)
    ack = next((row['receipt'] for row in reversed(acks) if row['receipt']['id'] == source), None)
    row = conn.execute("""SELECT m.received,m.material,m.status,m.error,c.raw
        FROM conversation_mail m LEFT JOIN calibration_turns c ON c.source=m.source
        WHERE m.source=?""", (source,)).fetchone()
    result = dict(round=task['round'], request_id=source, receipt_status=None,
                  http_acknowledgment=ack, direct_replies=[], excluded_linked_messages=[], verified_activities=[])
    cutoff = (row['received'] if row else attempt['started_at'] if attempt else now) + protocol['response_seconds']
    result['cutoff_at'] = cutoff if row or attempt else None
    if not row:
        result['status'] = ('ack_without_database_record_inconclusive' if ack else
                            'not_submitted' if not attempt else 'timeout_inconclusive' if now >= cutoff
                            else 'awaiting_receipt')
        return result
    result.update(receipt_status=row['status'], receipt_error=row['error'], received_at=row['received'],
                  original_text=row['material'])
    if row['material'] != task['text'] or row['received'] < protocol['prepared_at']:
        result['status'] = 'source_mismatch_inconclusive'
        return result
    selected = json.loads(row['raw'] or '{}').get('selected_expressions', [])
    chosen_ids = {entry['message_id'] for entry in selected if entry.get('message_id')}
    messages = conn.execute("""SELECT message_id,content,timestamp,metadata_json FROM messages
        WHERE session_id=? AND role='assistant'
          AND (json_extract(metadata_json,'$.source_id')=? OR json_extract(metadata_json,'$.input_message_id')=?
               OR message_id IN (SELECT value FROM json_each(?))) ORDER BY seq,rowid""",
        (SESSION, source, source, json.dumps(sorted(chosen_ids))))
    activities, passes = set(), False
    for message in messages:
        meta = json.loads(message['metadata_json'] or '{}')
        chosen = message['message_id'] in chosen_ids
        by_input = meta.get('input_message_id') == source
        origin = meta.get('expression_origin')
        info = dict(message_id=message['message_id'], text=message['content'], time=message['timestamp'],
                    origin=origin, selected_receipt=chosen, direct_input=by_input)
        exclusion = None
        if not row['received'] <= message['timestamp'] <= min(now, cutoff):
            exclusion = 'outside_observation_window'
        elif (meta.get('autonomous_revision') or meta.get('initiative_origin') or meta.get('contact_origin')
              or origin in ('resident_work_receipt', 'resident_inventory', 'kernel_grounded_inference')):
            exclusion = 'receipt_or_background_expression'
        elif not (by_input and meta.get('source_id') == source or chosen and meta.get('source_id') in (None, source)):
            exclusion = 'no_direct_reply_attribution'
        if exclusion:
            result['excluded_linked_messages'].append({**info, 'reason': exclusion})
            continue
        score = judged_text(message['content'], task)
        result['direct_replies'].append({**info, **score})
        activities.update(score['verified_answers'])
        passes |= score['explicit_pass']
    result['verified_activities'] = sorted(activities)
    result['status'] = (
        'verified_text_activity' if activities else 'explicit_pass_observed' if passes
        else 'mail_error_inconclusive' if row['status'] == 'error' else 'timeout_inconclusive' if now >= cutoff
        else 'awaiting_verifiable_direct_reply'
    )
    return result


def audit(directory):
    protocol = load(directory)
    now = time.time()
    with closing(connection()) as conn:
        conn.execute('BEGIN')
        owner = resident(conn)
        submissions = logged(directory, 'submissions.jsonl')
        acks = logged(directory, 'acknowledgments.jsonl')
        rounds = [trace(conn, protocol, task, submissions, acks, now) for task in protocol['rounds']]
    result = dict(observed_at=now, resident=owner, scope=protocol['scope'], rounds=rounds)
    save(directory / 'audit.json', result)
    return result


def submit(task):
    with closing(HTTPConnection('127.0.0.1', 8776, timeout=10)) as web:
        body = json.dumps({key: task[key] for key in ('request_id', 'text')}, ensure_ascii=False).encode('utf-8')
        web.request('POST', '/api/input', body, {'Content-Type': 'application/json'})
        response = web.getresponse()
        receipt = json.loads(response.read(16384))
        if response.status != 202 or receipt.get('id') != task['request_id'] or receipt.get('text') != task['text']:
            raise ValueError(f'正式网页未确认该请求（HTTP {response.status}）')
        return receipt


def run(directory, only_round):
    protocol = load(directory)
    for task in protocol['rounds']:
        number = task['round']
        if only_round is not None and number != only_round:
            continue
        current = audit(directory)
        if time.time() - current['resident']['heartbeat'] > 20:
            raise ValueError('正式主体心跳过期，未提交')
        row = current['rounds'][number - 1]
        if number == 2:
            earlier = current['rounds'][0]
            if earlier.get('received_at') is None or earlier['status'] in PENDING:
                raise ValueError('第一轮实际收件与观察尚未结算，未提交第二轮')
        if (row.get('received_at') is None and row['http_acknowledgment'] is None
                and row['status'] in ('not_submitted', 'awaiting_receipt', 'timeout_inconclusive')):
            append(directory, 'submissions.jsonl', {'round': number, 'request_id': task['request_id'],
                                                    'started_at': time.time()})
            receipt = submit(task)
            append(directory, 'acknowledgments.jsonl', {'round': number, 'receipt': receipt})
        while True:
            observed = audit(directory)['rounds'][number - 1]
            if observed['status'] not in PENDING:
                print(json.dumps(observed, ensure_ascii=True), flush=True)
                break
            time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('prepare', 'audit', 'run'))
    parser.add_argument('directory', type=Path)
    parser.add_argument('--send-confirmed', action='store_true', help='explicitly enable the fixed local sender')
    parser.add_argument('--round', type=int, choices=(1, 2))
    args = parser.parse_args()
    if args.operation == 'run' and not args.send_confirmed:
        parser.error('run requires --send-confirmed')
    if args.operation != 'run' and (args.send_confirmed or args.round):
        parser.error('send options apply only to run')
    if args.operation == 'prepare':
        result = prepare(args.directory)
        print(json.dumps({'session': result['session'], 'rounds': len(result['rounds'])}, ensure_ascii=True))
    elif args.operation == 'audit':
        print(json.dumps(audit(args.directory), ensure_ascii=True))
    else:
        run(args.directory, args.round)


if __name__ == '__main__':
    main()
