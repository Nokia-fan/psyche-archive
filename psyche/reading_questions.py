"""Form source-local questions and check what a subsequent reading actually supports."""

import hashlib
import json
import re

from psyche.grounded_reasoning import incorporate, initial, retrieve


def _fingerprint(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def rules_for_receipt(kernel, session, receipt_id):
    """Use the language layer's existing, integrated graph, in its original scope."""
    with kernel.db._get_connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='information_intake_v1'").fetchone():
            return []
        row = conn.execute("""SELECT i.material,i.graph_json FROM information_intake_v1 i
            JOIN reasoning_inbox r ON r.session=i.session_id AND r.source=i.source_id
            AND r.text=i.material AND r.world=i.world AND r.origin=i.origin
            WHERE i.session_id=? AND i.source_id=? AND i.origin='contact_observation'
            AND r.status='integrated' AND i.graph_json IS NOT NULL""", (session, receipt_id)).fetchone()
    if not row:
        return []
    text, serialized = row
    graph = json.loads(serialized)
    spans = graph['spans']
    rules = []
    memories = kernel.reasoning.state(session)['memories']
    for uid, unit in graph['units'].items():
        if (unit['act'], unit['form'], unit['mode'], unit['polarity']) != ('tell', 'regularity', 'plain', 'positive'):
            continue
        links = unit['links']
        if set(links) != {'consequence', 'condition'} or len(links['consequence']) != 1 or not links['condition']:
            continue
        operator = unit.get('condition_op') if len(links['condition']) > 1 else 'single'
        if operator not in ('single', 'all', 'any'):
            continue
        parts = links['condition'] + links['consequence']
        start, end = spans[uid]
        if any(not start <= spans[p][0] < spans[p][1] <= end for p in parts):
            continue
        consequence = text[slice(*spans[parts[-1]])]
        rule = {'quote': text[start:end], 'consequence': consequence,
                'conditions': [text[slice(*spans[p])] for p in links['condition']],
                'operator': operator, 'source_digest': _fingerprint(text)}
        if operator == 'single' and text.count(consequence) == 1:
            matching = [m for m in memories.values() if receipt_id in m['sources'] and m['quote'] == consequence
                        and len(m['body']) == 1]
            if len(matching) == 1:
                rule['case_premise'] = {'literal': matching[0]['body'][0], 'world': matching[0]['world'],
                                        'source': receipt_id}
        rules.append(rule)
    return rules


def _neighbors(text, anchor):
    """Literal adjacent text, independent of its topic or apparent sentiment."""
    start = text.index(anchor)
    split = r'(?<=[。！？!?])\s*|(?<=\.)\s+|[\r\n]+'
    left = [s.strip() for s in re.split(split, text[:start]) if s.strip()]
    right = [s.strip() for s in re.split(split, text[start + len(anchor):]) if s.strip()]
    return {'before': left[-1][-300:] if left else '', 'after': right[0][:300] if right else ''}


def form_question(content, excerpts, *, rules=()):
    if not isinstance(content, str):
        return None
    anchors = [s for s in excerpts if isinstance(s, str) and s.strip() and s in content
               and content.find(s) == content.rfind(s)]
    if not anchors:
        return None
    for rule in rules:
        if rule['source_digest'] == _fingerprint(content) and rule['quote'] in anchors:
            question = f'这份材料把「{rule["consequence"]}」放在哪些条件下？'
            if rule.get('case_premise'):
                question += '我还读到过关于这个条件是否成立的记录吗？'
            return {'kind': 'source_conditions', 'anchor': rule['quote'], 'rule': rule,
                    'question': question}
    anchor = anchors[0]
    return {'kind': 'source_context', 'anchor': anchor, 'previous_context': _neighbors(content, anchor),
            'question': f'我记得「{anchor}」。原文还这样写吗？前后还有哪些文字？'}


def evaluate_answer(packet, *, content, success, truncated):
    result = {'status': 'unavailable', 'source_verified': False, 'content_answered': False}
    if not success or not isinstance(content, str):
        return result
    if truncated:
        return {**result, 'status': 'incomplete_reading'}
    anchor = packet['anchor']
    if anchor not in content:
        return {**result, 'status': 'anchor_not_found'}
    if content.find(anchor) != content.rfind(anchor):
        return {**result, 'status': 'anchor_ambiguous'}
    result.update(source_verified=True, quote=packet['anchor'])
    if packet['kind'] == 'source_conditions':
        rule = packet['rule']
        if _fingerprint(content) != rule['source_digest']:
            return {**result, 'status': 'changed_source_needs_interpretation'}
        return {**result, 'status': 'source_conditions_confirmed', 'source_conditions_answered': True,
                'content_answered': 'case_premise' not in rule,
                'conditions': list(rule['conditions']), 'operator': rule['operator']}
    context = _neighbors(content, packet['anchor'])
    found = any(context.values())
    return {**result, 'status': 'context_located' if found else 'anchor_only',
            'content_answered': found, 'context': context,
            'new_adjacent_text': {k: v for k, v in context.items() if v and v != packet['previous_context'][k]}}


def compare_other_readings(kernel, session, packet, answer, current_receipt):
    """Compare the premise with separately read, accessible statements in this session."""
    premise = packet.get('rule', {}).get('case_premise')
    if not premise or not answer.get('source_conditions_answered'):
        return
    state = kernel.reasoning.state(session)
    atom = premise['literal']
    evidence = []
    with kernel.db._get_connection() as conn:
        for mem in retrieve(state, kernel.reasoning.clock()).values():
            if mem['body'] or mem['world'] != premise['world'] or mem['head'][1:] != atom[1:]:
                continue
            for receipt in dict.fromkeys(mem['sources']):
                if receipt in (premise['source'], current_receipt):
                    continue
                row = conn.execute("""SELECT i.text,a.result_json,g.graph_json,i.speaker,i.received FROM reasoning_inbox i
                    JOIN actions a ON a.action_id=i.source AND a.session_id=i.session
                    JOIN information_intake_v1 g ON g.session_id=i.session AND g.source_id=i.source
                    AND g.material=i.text AND g.world=i.world AND g.origin=i.origin
                    WHERE i.session=? AND i.source=? AND i.world=? AND i.status='integrated'
                    AND i.origin='contact_observation' AND a.tool_name='read_file' AND a.status='success'
                    AND g.graph_json IS NOT NULL""",
                    (session, receipt, premise['world'])).fetchone()
                if not row or not row[1] or _fingerprint(row[0]) == packet['rule']['source_digest']:
                    continue
                envelope = json.loads(row[1])
                result = envelope.get('result') or {}
                if (envelope.get('success') is not True or envelope.get('action_id') != receipt
                        or result.get('error') or result.get('truncated') or result.get('content') != row[0]):
                    continue
                local = initial()
                incorporate(local, json.loads(row[2]), row[0], receipt, premise['world'], row[3], row[4])
                for claim in local['memories'].values():
                    if not claim['body'] and claim['head'] == mem['head']:
                        evidence.append({'receipt': receipt, 'quote': claim['quote'], 'supports': atom == mem['head']})
    signs = {e['supports'] for e in evidence}
    if len(signs) == 2 or atom[1:] in state.get('disputed', {}):
        status = 'disputed'
    elif signs:
        status = 'reported_present' if True in signs else 'reported_absent'
    else:
        status = 'open'
    answer['premise_comparison'] = {'status': status, 'readings': evidence}
    answer['content_answered'] = status in ('reported_present', 'reported_absent')
