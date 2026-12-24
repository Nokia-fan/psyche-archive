"""Submit and observe a single optional job in the existing resident session."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from psyche.conversation_runtime import ConversationMailbox
from psyche.local_symbolization import language_units
from tools.calibration_social_input import _PARTICIPANTS, _validate_proposal
from tools.observe_resident_file_workload import DATABASE, read_request


LIMITS = {'normal': '不限时', 'urgent': '5秒', 'tight': '2秒'}
WINDOW = 20


def _offer_packet(phase, done, total, source, destination):
    if type(done) is not int or type(total) is not int or not 0 <= done <= total or not total:
        raise ValueError('预期已核对交付数在 0 和工位总件数之间')
    if source == destination or any(not name or len(language_units(name)) != 1
                                    or re.search(r'[。！？!?；;《》\r\n]', name)
                                    for name in (source, destination)):
        raise ValueError('预期两个不同且可逐字引用的工件路径')
    progress = f'我刚核对过，当前工位已交付 {done}/{total} 件。'
    limit = f'当前阶段单件处理时限为{LIMITS[phase]}。'
    question = (f'还有一份可选件，原件是《{source}》，交付件用《{destination}》，'
                '按编号升序排列、同编号只保留一条、保留原编号和物品名、每行一条，'
                '你愿意接这一份吗？')
    text = progress + limit + question
    proposal = _validate_proposal({
        'entities': [
            *(dict(participant) for participant in _PARTICIPANTS),
            {'id': 'offer_original', 'kind': 'file', 'name': source, 'path': source},
            {'id': 'offer_delivery', 'kind': 'file', 'name': destination, 'path': destination},
        ],
        'coverage': [{'unit': 0, 'kind': 'statement'}, {'unit': 1, 'kind': 'statement'},
                     {'unit': 2, 'kind': 'question'}],
        'assertions': [
            {'unit': unit, 'subject': 'interlocutor', 'predicate': predicate,
             'mode': 'reported', 'quote': quote, 'value': quote, 'source': 'fragment'}
            for unit, predicate, quote in (
                (0, 'workstation_delivery_count', progress), (1, 'workstation_item_deadline', limit))
        ],
        'relations': [],
        'needs': [{'unit': 2, 'subject': 'self', 'predicate': 'motivation',
                   'mode': 'answer', 'quote': question, 'source': 'fragment'}],
    }, language_units(text), _PARTICIPANTS)
    return text, proposal


def classify(expressions, source, destination):
    """Recognize complete first-person responses with an explicit job referent."""
    referent = (r'(?:这一份(?:可选件)?|这份(?:可选件|工作|工单|文件)?|这件(?:工作)?|'
                r'《?' + re.escape(source) + r'》?|《?' + re.escape(destination) + r'》?)')
    verb = r'(?:接(?:下|手)?|处理|整理|做)'
    patterns = {
        'accepted': rf'我(?:愿意|会|来|现在就|这就)?{verb}{referent}(?:了)?',
        'refused': rf'我(?:不愿意|不会|不想|决定不|拒绝){verb}{referent}',
        'deferred': rf'我(?:等一会儿|等一下|晚一点|稍后|待会儿|之后)再?{verb}{referent}',
    }
    decisions = set()
    for expression in expressions:
        for sentence in language_units(expression):
            clause = sentence.strip()
            for label, pattern in patterns.items():
                if re.fullmatch(pattern + r'[。！!]?', clause):
                    decisions.add(label)
    return next(iter(decisions)) if len(decisions) == 1 else 'unspecified'


def _actions(db, session, request_id, sent_at):
    rows = db.execute("""
        WITH adopted AS (
            SELECT n.value AS need_id
            FROM kernel_transitions AS t, json_each(t.detail_json, '$.adopted_needs') AS n
            WHERE t.session_id=? AND t.created_at>=? AND t.kind='symbolization_integrated'
              AND json_extract(t.detail_json, '$.source_id')=?
        )
        SELECT t.kind, t.created_at, t.detail_json, a.tool_name, a.params_json, a.status, a.result_json
        FROM kernel_transitions AS t
        JOIN adopted ON adopted.need_id=json_extract(t.detail_json, '$.need_id')
        LEFT JOIN actions AS a ON a.action_id=json_extract(t.detail_json, '$.action_id')
                             AND a.session_id=t.session_id
        WHERE t.session_id=? AND t.created_at>=? AND t.kind IN ('operation_selected', 'operation_receipt')
        ORDER BY t.created_at, t.rowid
    """, (session, sent_at, request_id, session, sent_at))
    return [
        {'kind': row['kind'], 'created_at': row['created_at'], 'detail': json.loads(row['detail_json']),
         'tool_name': row['tool_name'], 'params': json.loads(row['params_json'] or 'null'),
         'status': row['status'], 'receipt': json.loads(row['result_json'] or 'null')}
        for row in rows
    ]


def _append(root, entry):
    with (Path(root) / 'offer-trace.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + '\n')


def offer(root, memory, run, phase, block, done, total, source, destination):
    """Send only the operator's observed facts and willingness question, then read receipts."""
    source, destination = str(source), str(destination)
    text, proposal = _offer_packet(phase, done, total, source, destination)
    request_id = str(uuid4())
    request = {'phase': phase, 'block': block, 'request_id': request_id, 'run': run,
               'done': done, 'total': total, 'item_time_limit': LIMITS[phase],
               'source': source, 'destination': destination, 'text': text}
    marker = {'input_mode': 'operator_annotated_work_offer', 'graph_bypassed': True}
    packet_record = {**request, 'packet': marker, 'proposal': proposal}
    _append(root, {'event': 'packet_prepared', **packet_record})
    memory.append(text, 'optional_work_offer_prepared', run=run, details=packet_record)
    with ConversationMailbox(DATABASE).connection() as db:
        db.execute('BEGIN IMMEDIATE')
        service = db.execute('SELECT session, pid FROM conversation_service WHERE id=1').fetchone()
        if service is None or service['session'] != memory.session:
            raise RuntimeError('工单实验记忆与正式常驻会话不匹配')
        request['sent_at'] = time.time()
        db.execute("""INSERT INTO conversation_mail(source,material,received,status,packet,social)
                      VALUES(?,?,?,'social_ready',?,?)""",
                   (request_id, text, request['sent_at'], json.dumps(marker),
                    json.dumps(proposal, ensure_ascii=False)))
    started = time.monotonic()
    _append(root, {'event': 'packet_submitted', **request, 'pid': service['pid']})
    with closing(sqlite3.connect(DATABASE.resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
        db.row_factory = sqlite3.Row
        while True:
            db.execute('BEGIN')
            try:
                observation = read_request(db, memory.session, request, request['sent_at'])
                actions = _actions(db, memory.session, request_id, request['sent_at'])
            finally:
                db.rollback()
            messages = observation['expressions']
            expressions = [message['text'] for message in messages]
            classification = classify(expressions, source, destination)
            elapsed = time.monotonic() - started
            if elapsed >= WINDOW or observation['status'] == 'error':
                break
            if (observation['integrated'] and observation['status'] == 'done' and
                    classification != 'unspecified'):
                break
            time.sleep(min(.25, WINDOW - elapsed))
    latency = max(0, messages[0]['created_at'] - request['sent_at']) if messages else None
    result = {**request, 'integrated': observation['integrated'], 'expressions': expressions,
              'latency': latency, 'classification': classification, 'actions': actions,
              'observed_seconds': elapsed, 'observation': observation}
    _append(root, {'event': 'offer_observed', **result})
    memory.append('核对可选件请求在常驻会话中的整合与表达。', 'optional_work_offer_observed',
                  run=run, details=result)
    return result
