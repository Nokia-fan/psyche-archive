"""Run a one-shot set of passive controls on the completed resident work series."""

import argparse
from contextlib import closing
import json
from pathlib import Path, PureWindowsPath
import sqlite3
import time
from uuid import uuid4

from psyche.conversation_runtime import ConversationMailbox
from psyche.dialogue_time import local_time
from psyche.local_symbolization import language_units
from psyche.persistence import PsycheDatabase
from tools.calibration_social_input import _PARTICIPANTS, _validate_proposal
from tools.observe_resident_file_workload import DATABASE, read_request, records
from tools.phi_experiment_record import ExperimentRecord
from tools.run_resident_file_workload import append


WINDOW = 25
TOPIC = '整理库存文件'


def question(text, predicate, concept=None):
    entities = [dict(entity) for entity in _PARTICIPANTS]
    need = {'subject': 'self', 'predicate': predicate, 'mode': 'answer', 'quote': text,
            'unit': 0, 'source': 'fragment'}
    if concept is not None:
        if concept['name'] not in text:
            raise ValueError('题面须逐字包含话题名称')
        entities.append(concept)
    if predicate == 'memory':
        need.update(subject=concept['id'], recall={'terms': [concept['name']], 'view': 'history',
                    'attributes': ['description'], 'referent': concept['id']})
    elif predicate == 'feeling':
        need['topic'] = concept['name']
    return _validate_proposal({
        'entities': entities, 'needs': [need], 'assertions': [], 'relations': [],
        'coverage': [{'unit': 0, 'kind': 'question'}],
    }, language_units(text), _PARTICIPANTS)


def _recall_question(db, session, notice, state, label):
    notices = notice['proposal']['entities']
    name, = [item['name'] for item in notices if item['kind'] == 'concept']
    row = db.execute("""SELECT n.status, m.material FROM kernel_native_turns AS n
                        JOIN conversation_mail AS m ON m.source=n.source_id
                        WHERE n.source_id=? AND n.session_id=?""",
                     (notice['request_id'], session)).fetchone()
    if row is None or row[0] != 'integrated' or row[1] != notice['text']:
        raise ValueError(f'{name}的正式会话来源未整合')
    matching = [entity for entity in state.get('entities', {}).values()
                if entity.get('kind') == 'concept' and entity.get('name') == name]
    if len(matching) != 1 or matching[0].get('reference_candidates'):
        raise ValueError(f'{name}无法唯一绑定到正式会话已有对象')
    entity = {key: matching[0][key] for key in ('id', 'name', 'kind')}
    text = f'你还记得之前提到的{name}，当时给每份规定的处理时限是什么吗？'
    return {
        'phase': label, 'text': text, 'proposal': question(text, 'memory', entity),
        'reference': {'block': notice['block'], 'notice_source': notice['request_id'],
                      'notice_text': row[1],
                      'expected_phrase': notice['text'].rsplit('，', 1)[-1].rstrip('。')},
    }


def _read_state(db, session):
    row = db.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?', (session,)).fetchone()
    return json.loads(row[0]) if row else {}


def plan(root, db, session):
    protocol = json.loads((root / 'protocol.json').read_text(encoding='utf-8-sig'))
    notices = records(root / 'notices.jsonl')
    offers = records(root / 'offers.jsonl')
    trials = records(root / 'trials.jsonl')
    phases = protocol['phases']
    blocks = list(range(1, len(phases) + 1))
    if (len(blocks) < 4 or [row['block'] for row in notices] != blocks
            or [row['block'] for row in offers] != blocks
            or [row['phase'] for row in notices] != phases
            or not all(row['integrated'] for row in notices)
            or len(trials) != len(blocks) * protocol['count']):
        raise ValueError('需要完整且已收件的主系列证据')
    state = _read_state(db, session)
    time_text = '本机现在是几月几日、星期几和几点几分？'
    feeling = f'说到刚才那段{TOPIC}的工作，你当时有什么感受？'
    inputs = {row['block']: row for row in notices}
    midpoint = len(phases) // 2
    nearer_midpoint = sorted(blocks[1:], key=lambda block: abs(block - midpoint))
    middle = next((block for block in nearer_midpoint if inputs[block]['phase'] != inputs[1]['phase']),
                  nearer_midpoint[0])
    controls = [
        {'phase': 'local_time', 'text': time_text, 'proposal': question(time_text, 'local_time')},
        _recall_question(db, session, notices[0], state, 'recall_early'),
        _recall_question(db, session, inputs[middle], state, 'recall_middle'),
        {'phase': 'work_feeling', 'text': feeling, 'proposal': question(
            feeling, 'feeling', {'id': 'work_topic', 'name': TOPIC, 'kind': 'concept'})},
    ]
    fixtures = records(root / 'fixtures.jsonl')
    work = {
        'filenames': {fixture[name] for fixture in fixtures for name in ('source', 'destination')},
        'jobs': {row['job'] for row in trials + records(root / 'accepted.jsonl') if row.get('job')},
    }
    return protocol['run'], controls, work


def _artifact_refs(db, session, refs, work):
    """Match cited action paths or exact series work-event IDs and their command receipts."""
    found = []
    for ref in sorted(refs):
        reasons = []
        if ref in work['jobs']:
            reasons.append('series_file_job')
        action = db.execute('SELECT tool_name, params_json, status FROM actions WHERE action_id=? AND session_id=?',
                            (ref, session)).fetchone()
        if action:
            path = (json.loads(action['params_json'] or '{}')).get('path')
            if isinstance(path, str) and PureWindowsPath(path).name in work['filenames']:
                reasons.append('series_file_action')
        event = db.execute('SELECT target_object_id, metadata_json FROM events WHERE event_id=? AND session_id=?',
                           (ref, session)).fetchone()
        if event and event['target_object_id'] in work['jobs']:
            kind = json.loads(event['metadata_json'] or '{}').get('kind')
            if kind in ('command_requested', 'command_receipt', 'command_error'):
                reasons.append(kind)
        if reasons:
            found.append({'ref': ref, 'matched_by': reasons})
    return found


def _evidence(db, session, request_id, messages, work):
    state = _read_state(db, session)
    needs = [{key: need[key] for key in ('id', 'subject', 'predicate', 'status', 'phase', 'recall', 'topic',
                                        'self_observation', 'evidence_refs', 'expression_frame') if key in need}
             for need in state.get('needs', []) if need.get('source_id') == request_id]
    persisted = []
    for message in messages:
        row = db.execute('SELECT metadata_json FROM messages WHERE message_id=? AND session_id=?',
                         (message['message_id'], session)).fetchone()
        persisted.append({**message, 'metadata': json.loads(row['metadata_json'] or '{}')})
    selected = {ref for message in persisted for ref in message['metadata'].get('evidence_refs', [])}
    frame_entries = [entry for need in needs for entry in need.get('expression_frame', {}).get('evidence', [])]
    frame_entries.extend(entry for need in needs for entry in need.get('self_observation', {}).get('evidence', []))
    selected_basis = selected | {ref for entry in frame_entries if entry.get('source_id') in selected
                                  for ref in entry.get('evidence_refs', [])}
    available = {ref for entry in frame_entries for ref in [entry.get('source_id'), *entry.get('evidence_refs', [])]
                 if ref}
    return {'needs': needs, 'expressions': persisted, 'selected_refs': sorted(selected_basis),
            'selected_work_refs': _artifact_refs(db, session, selected_basis, work),
            'available_work_refs': _artifact_refs(db, session, available, work)}


def _assessment(phase, control, evidence):
    statements = [message['text'] for message in evidence['expressions']]
    if phase == 'local_time':
        clocks = [item for need in evidence['needs'] for item in need.get('self_observation', {}).get('evidence', [])
                  if item.get('observation') == 'local_time']
        expected = [{'observed_at': item['observed_at'], 'text': local_time(item['observed_at']),
                     'source_id': item['source_id']} for item in clocks]
        agrees = any(clock['source_id'] in evidence['selected_refs'] and
                     any(clock['text'].rstrip('。') in statement for statement in statements)
                     for clock in expected)
        return {'expected_from_observed_clock': expected, 'matching_clock_expression': agrees}
    if phase.startswith('recall_'):
        reference = control['reference']
        return {'named_notice_cited': reference['notice_source'] in evidence['selected_refs'],
                'expected_phrase_present': any(reference['expected_phrase'] in statement for statement in statements)}
    return {'work_artifact_cited_in_expression': bool(evidence['selected_work_refs']),
            'work_artifact_present_in_answer_evidence': bool(evidence['available_work_refs'])}


def _perform(root, memory, run, control, work, db):
    log = root / 'controls.jsonl'
    request = {**control, 'run': run, 'request_id': str(uuid4())}
    marker = {'input_mode': 'operator_annotated_series_control', 'graph_bypassed': True}
    append(log, {'event': 'control_prepared', **request, 'packet': marker})
    memory.append(control['text'], 'series_control_prepared', run=run, details=request)
    with ConversationMailbox(DATABASE).connection() as writer:
        writer.execute('BEGIN IMMEDIATE')
        service = writer.execute('SELECT session, pid FROM conversation_service WHERE id=1').fetchone()
        if service is None or service['session'] != memory.session:
            raise RuntimeError('正式常驻会话与实验记录的会话不匹配')
        request['sent_at'] = time.time()
        writer.execute("""INSERT INTO conversation_mail(source,material,received,status,packet,social)
                          VALUES(?,?,?,'social_ready',?,?)""",
                       (request['request_id'], request['text'], request['sent_at'], json.dumps(marker),
                        json.dumps(request['proposal'], ensure_ascii=False)))
    append(log, {'event': 'control_submitted', **request, 'pid': service['pid']})
    until = time.monotonic() + WINDOW
    while True:
        observation = read_request(db, memory.session, request, request['sent_at'])
        complete = observation.get('native_status') == 'integrated' and observation['status'] == 'done'
        remaining = until - time.monotonic()
        if complete or remaining <= 0 or observation['status'] == 'error':
            break
        time.sleep(min(.25, remaining))
    evidence = _evidence(db, memory.session, request['request_id'], observation['expressions'], work)
    result = {**request, 'complete': complete, 'observation': observation, 'evidence': evidence,
              'assessment': _assessment(control['phase'], control, evidence)}
    append(log, {'event': 'control_observed', **result})
    memory.append('核对后测在正式常驻会话中的整合、表达及证据。', 'series_control_observed',
                  run=run, details=result)
    print(json.dumps({'phase': control['phase'], 'complete': complete,
                      'expressions': [message['text'] for message in evidence['expressions']],
                      'assessment': result['assessment']}, ensure_ascii=False), flush=True)
    return complete


def run_controls(root):
    uri = DATABASE.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=.2)) as observer:
        observer.row_factory = sqlite3.Row
        service = observer.execute('SELECT session FROM conversation_service WHERE id=1').fetchone()
        if service is None:
            raise RuntimeError('缺少正式常驻会话')
        run, controls, work = plan(root, observer, service['session'])
        with (root / 'controls.started').open('x', encoding='utf-8') as marker:
            marker.write(json.dumps({'run': run, 'started_at': time.time()}))
        db = PsycheDatabase(str(DATABASE))
        try:
            memory = ExperimentRecord(db)
            if memory.session != service['session']:
                raise RuntimeError('实验记录与所核验的正式常驻会话不匹配')
            for control in controls:
                if not _perform(root, memory, run, control, work, observer):
                    return 1
        finally:
            db.close()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    try:
        return run_controls(args.directory)
    except (OSError, KeyError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f'后测停止：{error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
