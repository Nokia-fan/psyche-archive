"""Addressable works backed by the subject's original execution receipts."""

import json


_WORK_PREFIX = 'work:'
_ARTIFACTS = """FROM kernel_transitions WHERE session_id=?
    AND kind='private_study_advanced'
    AND json_extract(detail_json,'$.kind')='compose_phrase'
    AND json_extract(detail_json,'$.operation_trace.result.status')='invented_phrase_composed'"""


def _work(row):
    receipt, at, raw = row
    event = json.loads(raw)
    result = event['operation_trace']['result']
    return {
        'id': _WORK_PREFIX + receipt,
        'receipt': receipt,
        'created_at': at,
        'material_source': event.get('source'),
        'form': {key: result[key] for key in ('fundamental_hz', 'motif', 'variation')},
    }


def recent(conn, session, limit=12):
    rows = conn.execute('SELECT id,created_at,detail_json ' + _ARTIFACTS +
                        ' ORDER BY rowid DESC LIMIT ?', (session, limit))
    return [_work(row) for row in rows]


def lookup(conn, session, identifier, *, action_id=None):
    if not identifier.startswith(_WORK_PREFIX):
        return None
    query = 'SELECT id,created_at,detail_json ' + _ARTIFACTS + ' AND id=?'
    args = [session, identifier.removeprefix(_WORK_PREFIX)]
    if action_id is not None:
        query += " AND json_extract(detail_json,'$.shared_action_id')=?"
        args.append(action_id)
    row = conn.execute(query, args).fetchone()
    return _work(row) if row else None


def observation(work, creator, scope):
    target = work['id']
    relations = []
    if creator:
        relations.append({'predicate': 'created_by', 'roles': {'work': target, 'creator': creator},
                          'mode': 'observed'})
    if source := work['material_source']:
        relations.append({'predicate': 'derived_from', 'roles': {'work': target, 'material': source},
                          'mode': 'observed'})
    return {'scope': scope, 'relations': relations,
            'objects': [{'id': target, 'form': {'kind': 'sequence', 'value': json.dumps(work['form'], ensure_ascii=False)}}]}


def compare(work):
    """Compare the realized musical structure against its own earlier form."""
    motif = work['form']['motif']
    variation = work['form']['variation']
    return {
        'motif_beats': sum(note['beats'] for note in motif),
        'variation_beats': sum(note['beats'] for note in variation),
        'motif_note_count': len(motif),
        'variation_note_count': len(variation),
        'changes': [{ 'position': index, 'motif': original, 'variation': revised}
                    for index, (original, revised) in enumerate(zip(motif, variation), 1)
                    if original != revised],
    }
