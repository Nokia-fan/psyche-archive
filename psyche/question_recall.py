"""Role-checked recall shared by public answers and quiet rechecks."""
from __future__ import annotations

import re
import json
from datetime import datetime, timezone, timedelta
from psyche.associative_recall import associative_recall


def utterance_period(question, when, days_ago=None):
    """Resolve a restriction on speech time, independently of the reported event."""
    marker = re.search(r'(刚才|刚刚|今天|昨天|前天)(?:我|你)?(?:曾经|也|还)?(?:跟你|和你|向你)?(?:说|提|讲|聊|告诉)', question)
    if marker and marker[1] in ('刚才', '刚刚'):
        # Engineering interpretation of an explicitly requested recent utterance.
        return when - 600., when
    if days_ago is None:
        if not marker:
            return None
        days_ago = {'今天':0, '昨天':1, '前天':2}[marker[1]]
    if type(days_ago) is not int or days_ago < 0:
        return None
    date = datetime.fromtimestamp(when, timezone(timedelta(hours=8))) - timedelta(days=days_ago)
    start = date.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return start, min(start+86400., when)


def _labels_for_role(atom, role, terms):
    result = set()
    for name, ref in atom.get('roles', {}).items():
        if role and name != role:
            continue
        if isinstance(ref, str):
            term = terms.get(ref, {})
            if term.get('label'):
                result.add(term['label'])
    return result


def _question_references(kernel, session, source, label):
    """Read the referent the input graph actually bound for this mention."""
    with kernel.db._get_connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone():
            return set()
        row = conn.execute("""SELECT material, graph_json FROM information_intake_v1
                              WHERE session_id=? AND source_id=?""", (session, source)).fetchone()
    if not row or not row[1]:
        return set()
    graph = json.loads(row[1])
    return {ref for node,ref in graph.get('bindings', {}).items() if node in graph['spans']
            and row[0][slice(*graph['spans'][node])] == label}


def question_evidence(kernel, session, source, social_state, need, *, limit=24, include_after_source=False):
    """Return only direct memories that fill the requested role.

    Similarity candidates are deliberately excluded from answers. The original
    source quote remains the evidence, including its polarity and speaker roles.
    """
    if not session:
        return []
    recall = need.get('recall') or {}
    if recall.get('participant') is not None or recall.get('view') in ('current', 'internal_history'):
        return []
    from psyche.conversation_recollection import scoped_recollection
    reasoning, world, speaker = scoped_recollection(kernel, session, source,
                                                    include_after_source=include_after_source)
    # Missing provenance is not a wildcard across worlds or speakers.
    if not reasoning or not world or not speaker:
        return []
    query = str(need.get('quote') or '')
    names = []
    for ref in [need.get('subject'), *need.get('topic_ids', [])]:
        name = social_state.get('entities', {}).get(ref, {}).get('name')
        if name and name not in names:
            names.append(name)
    query = ' '.join([query, *names])
    if not query:
        return []
    # scoped_recollection already proves speaker identity from admitted source
    # receipts; ordinary propositions do not need a synthetic speaker role.
    hits = associative_recall(reasoning, query=query, world=world, limit=limit, now=reasoning['scope_access_time'])
    subject_name = social_state.get('entities', {}).get(need.get('subject'), {}).get('name')
    if not subject_name:
        return []
    bound = _question_references(kernel, session, source, subject_name)
    if not bound:
        bound = {ref for mem in reasoning['memories'].values() for ref in mem['cues']
                 if reasoning['terms'].get(ref, {}).get('label') == subject_name}
    if len(bound) != 1:
        return []
    subject_ref = next(iter(bound))
    required_role = need.get('predicate')
    question_text = need.get('quote', '')
    explicit_time = re.findall(r'现在|此刻|今天|昨天|前天|明天|刚才|刚刚|此前|之前|去年|今年|上周|本周|上个月|这个月|\d{4}年(?:\d{1,2}月)?', question_text)
    is_quote_question = required_role == 'memory' and any(
        marker in need.get('quote', '') for marker in ('哪句话', '原话', '說過', '说过', '提到'))
    # This path can constrain when a source was spoken, but cannot safely
    # reinterpret a time phrase in today's question as the time of an old fact.
    time_anchor = re.findall(r'现在|此刻|今天|昨天|前天|明天|刚才|刚刚|去年|今年|上周|本周|上个月|这个月|\d{4}年(?:\d{1,2}月)?', question_text)
    period = utterance_period(question_text, reasoning['scope_time'], recall.get('days_ago'))
    if (time_anchor or explicit_time or period) and not is_quote_question:
        return []
    if (time_anchor or recall.get('days_ago') is not None) and period is None:
        return []
    result = []
    for hit in hits:
        mid = hit.get('memory_id')
        memory = reasoning.get('memories', {}).get(mid, {})
        if period and not period[0] <= memory['quoted_at'] <= period[1]:
            continue
        if memory.get('body') or memory.get('world') != world:
            continue
        # A weak substring association can guide private exploration, but it
        # never fills an answer slot.
        direct_target = any(cue.get('match') == 'structured_term' and cue['term_id'] == subject_ref
                            for cue in hit.get('matched_cues', []))
        if not subject_name or not direct_target:
            continue
        head = memory.get('head', '')
        atom = reasoning.get('atoms', {}).get(head, {})
        role_labels = _labels_for_role(atom, None, reasoning.get('terms', {}))
        time_labels = _labels_for_role(atom, 'time', reasoning.get('terms', {}))
        # A time-qualified statement cannot fill an unqualified current slot.
        if time_labels and not is_quote_question:
            continue
        if not is_quote_question:
            if required_role not in atom.get('roles', {}):
                continue
            # The named subject must occur as a grounded argument in this very
            # atom; a nearby entity or shared predicate is not enough.
            if required_role in ('location', 'position', 'color', 'colour'):
                if atom.get('roles', {}).get('patient') != subject_ref:
                    continue
                patient_labels = _labels_for_role(atom, 'patient', reasoning.get('terms', {}))
                if not subject_name or subject_name not in patient_labels:
                    continue
            elif names and not any(name in role_labels for name in names):
                continue
            # A movement event can mention a destination without establishing
            # the object's present location.
            if required_role in ('location', 'position') and atom.get('form') != 'state':
                continue
        elif not any(name in memory.get('quote', '') for name in names):
            continue
        if not hit.get('source_id') or not memory.get('quote'):
            continue
        negative = atom.get('polarity') == 'negative' or str(head).startswith('-')
        if negative and not is_quote_question:
            result.append({'source_id': hit['source_id'], 'text': memory['quote'],
                'quote': memory['quote'], 'epistemic_status': 'source_grounded_counterevidence',
                'evidence_refs': list(hit.get('source_refs', [])), 'memory_id': mid,
                'recall_path': hit.get('path', []), 'world': world, 'speaker_id': speaker,
                'speaker_roles': atom.get('roles', {}), 'polarity': 'negative',
                'predicate': atom.get('predicate'), 'matched_role': required_role,
                'excluded_reason': 'negative_statement_does_not_fill_an_open_value_slot'})
            continue
        result.append({
            'source_id': hit['source_id'], 'text': memory['quote'], 'quote': memory['quote'],
            'epistemic_status': 'source_grounded_recall',
            'matched_value': (memory['quote'] if is_quote_question else
                              next(iter(_labels_for_role(atom, required_role, reasoning['terms'])), memory['quote'])),
            'evidence_refs': list(hit.get('source_refs', [])), 'memory_id': mid,
            'recall_path': hit.get('path', []), 'world': memory.get('world'),
            'speaker_id': speaker,
            'speaker_roles': atom.get('roles', {}), 'polarity': atom.get('polarity'),
            'predicate': atom.get('predicate'), 'matched_role': 'quote' if is_quote_question else required_role,
        })
    return result
