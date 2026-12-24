"""Return to an actually valued local source after other completed activity."""

import hashlib
import json
from pathlib import Path

from psyche import reading_questions


def _read_receipt(conn, receipt_id, *, session=None):
    row = conn.execute(
        "SELECT session_id,tool_name,params_json,status,result_json,timestamp FROM actions WHERE action_id=?",
        (receipt_id,),
    ).fetchone()
    if (not row or (session is not None and row['session_id'] != session)
            or row['tool_name'] != 'read_file' or row['status'] != 'success'
            or not row['params_json'] or not row['result_json']):
        return None
    try:
        receipt, params = json.loads(row['result_json']), json.loads(row['params_json'])
        result = receipt.get('result', {})
        content = result.get('content')
        path = params.get('path')
        if (receipt.get('action_id') != receipt_id or receipt.get('success') is not True
                or not isinstance(path, str) or not path or not isinstance(content, str)
                or not content.strip() or result.get('truncated') or result.get('error')
                or result.get('exists') is False):
            return None
        return {'session': row['session_id'], 'timestamp': row['timestamp'], 'path': path, 'content': content}
    except (TypeError, ValueError, AttributeError):
        return None


def _interruption(conn, state, original, after, object_id, consumed):
    resources = state['entities']
    for contact in reversed(state.get('contact_experiences', ())):
        resource_id, receipt_id = contact.get('resource'), contact.get('receipt_id')
        other = resources.get(resource_id, {})
        if (not resource_id or not receipt_id or not contact.get('success') or contact.get('reading_incomplete')
                or contact.get('object_revisit') or contact.get('reading_followup')
                or receipt_id in consumed
                or contact.get('observed_at', 0) <= after
                or (contact.get('preference_object') or other.get('preference_object') or resource_id) == object_id):
            continue
        actual = _read_receipt(conn, receipt_id, session=original['session'])
        if (actual and actual['timestamp'] > after and other.get('path') == actual['path']
                and actual['content'] != original['content']):
            return {'kind': 'independent_read', 'receipt_id': receipt_id, 'resource_id': resource_id}

    for work in state['needs']:
        receipt = work.get('verified_receipt')
        if work.get('mode') != 'work' or not receipt or receipt in consumed:
            continue
        actual = _read_receipt(conn, receipt, session=original['session'])
        article = resources.get(work.get('artifact'), {})
        draft = work.get('draft', {}).get('body')
        if (actual and actual['timestamp'] > after and article.get('path') == actual['path']
                and actual['path'] != original['path'] and draft and draft in actual['content']):
            return {'kind': 'verified_work', 'receipt_id': receipt, 'work_id': work['id']}
    return None


def allowed(kernel, state, need, resource, *, local_only=True):
    """Respect inquiry closure and the current reading capability."""
    attention = state.get('ongoing_attention', {}).values()
    if (need.get('status') not in ('open', 'waiting')
            or need.get('wait_reason') in ('interest_no_longer_supported', 'aim_already_met')
            or state.get('dialogue', {}).get('closed')
            or any(need['topic'] in concern.get('closed_topics', ()) for concern in attention)
            or any(concern.get('followup_suspended') and concern.get('person') == need.get('person')
                   and need.get('person') for concern in attention)
            or (need.get('person') and kernel.social.preference(state, need['person']) in ('silence', 'ask_first'))):
        return False
    path = resource.get('path')
    tools = kernel.orch.tools
    if resource.get('kind') == 'web':
        return not local_only and tools.config.allow_web
    return (resource.get('kind') == 'file' and isinstance(path, str) and bool(path)
            and (not local_only or Path(path).is_absolute()) and tools.config.allow_filesystem
            and (not tools.execution_policy or tools.execution_policy.is_path_safe(path)))


def propose(kernel, state, need, resource, preference):
    """Form a source-anchored question only on a currently permitted local route."""
    if (preference['direct'] <= 0 or preference['value'] <= 0
            or not allowed(kernel, state, need, resource)):
        return None

    resource_id = resource['id']
    path = resource['path']
    object_id = resource.get('preference_object') or resource_id
    contacts = need['contacts']
    previous = [c['reading_followup'] for c in state.get('contact_experiences', ()) if c.get('reading_followup')]
    consumed = {entry['interruption']['receipt_id'] for entry in previous}
    answered_anchors = {(entry['question']['kind'], entry['question']['anchor'])
                        for entry in previous if entry['object_id'] == object_id}

    for experience in preference['evidence']['direct']:
        context = experience.get('context')
        if (not isinstance(context, dict) or context.get('kind') != 'reading_recollection'
                or context.get('resource_id') != resource_id or context.get('path') != path
                or experience['pleasure'] <= experience['discomfort']):
            continue
        source = experience.get('source_id')
        receipt = experience['receipt_id']
        contact = next((c for c in contacts if c.get('receipt_id') == receipt and c['resource'] == resource_id
                        and c.get('success') and not c.get('reading_incomplete')
                        and (c.get('preference_object') or c['resource']) == object_id), None)
        if not contact or not source:
            continue
        excerpts = context.get('excerpts', ())
        if not isinstance(excerpts, (list, tuple)):
            continue
        anchored = [item['quote'] for key, item in need['knowledge'].items()
                    if key in contact.get('new_observations', ()) and item.get('receipt_id') == receipt
                    and item.get('resource') == resource_id and item.get('quote') in excerpts]
        if not anchored:
            continue
        with kernel.db._get_connection() as conn:
            original = _read_receipt(conn, receipt)
            if not original or original['path'] != path:
                continue
            row = conn.execute(
                "SELECT formed_at,reflection_json FROM kernel_affect_reflections WHERE id=? AND session_id=?",
                (source, original['session']),
            ).fetchone()
            if not row or row['formed_at'] < original['timestamp']:
                continue
            reflection = json.loads(row['reflection_json'])
            thought = reflection.get('thought', {})
            if (reflection.get('kind') != 'reading_recollection' or thought.get('receipt_id') != receipt
                    or thought.get('resource_id') != resource_id):
                continue
            interruption = _interruption(conn, state, original, row['formed_at'], object_id, consumed)
            if not interruption:
                continue

        rules = reading_questions.rules_for_receipt(kernel, original['session'], receipt)
        remaining = [quote for quote in anchored if quote in original['content']]
        while remaining:
            question = reading_questions.form_question(original['content'], remaining, rules=rules)
            if not question:
                break
            if (question['kind'], question['anchor']) not in answered_anchors:
                return {'object_id': object_id, 'resource_id': resource_id,
                        'original_receipt_id': receipt, 'appraisal_id': source,
                        'interruption': interruption, 'question': question}
            remaining = [quote for quote in remaining if quote != question['anchor']]
    return None


def new_source_observations(kernel, state, followup, answer, content, receipt_id):
    """Retain only new, exact adjacent text. It has no interpreted claims."""
    nearby = answer.get('new_adjacent_text', {})
    if not nearby:
        return []
    object_id = followup['object_id']
    prior = state.get('contact_experiences', ())
    with kernel.db._get_connection() as conn:
        old_texts = []
        for contact in prior:
            if (contact.get('preference_object') or contact.get('resource')) != object_id:
                continue
            original = _read_receipt(conn, contact.get('receipt_id'))
            if original:
                old_texts.append(original['content'])
    results = []
    seen = set()
    for direction, quote in nearby.items():
        if not quote or quote in seen or content.count(quote) != 1 or any(quote in old for old in old_texts):
            continue
        seen.add(quote)
        offset = content.index(quote)
        identifier = hashlib.sha256((object_id + '\0' + quote).encode('utf-8')).hexdigest()
        results.append({'id': identifier, 'object_id': object_id, 'resource_id': followup['resource_id'],
                        'receipt_id': receipt_id, 'position': [offset, offset + len(quote)],
                        'location': direction, 'quote': quote, 'status': 'observed_uninterpreted'})
    return results
