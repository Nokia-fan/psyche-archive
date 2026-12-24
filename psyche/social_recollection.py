"""Sourced designations and reported properties can cue an earlier episode."""
from collections import defaultdict
import json
import re
import unicodedata

from psyche.concept_reference import context_of, normalized


_PROPERTIES = frozenset({
    'appearance', 'attribute', 'color', 'colour', 'description', 'material', 'property',
    'shape', 'size', 'smell', 'surface', 'surface_texture', 'tactile_quality', 'taste',
    'temperature', 'texture', 'touch', 'weight',
})
_DEGREE = re.compile(r'^(?:非常|特别|十分|比较|相当|有点|有些|很|挺|较)(?=.)')
_NEGATED = re.compile(r'^(?:不|没|无|未|非)|\b(?:not|never|without)\b', re.I)


def _mention(query, value, *, property_cue=False):
    surface = normalized(value)
    if not surface or property_cue and _NEGATED.search(value.strip()):
        return ''
    if re.fullmatch(r'[a-z0-9][a-z0-9 _-]*', value.casefold().strip()):
        spelling = unicodedata.normalize('NFKC', value).casefold().strip()
        return surface if re.search(r'(?<![a-z0-9])' + re.escape(spelling) + r'(?![a-z0-9])', query) else ''
    query = normalized(query)
    if (len(surface) > 1 and surface in query) or surface == query:
        return surface
    if property_cue:
        feature = _DEGREE.sub('', surface, count=1)
        if re.fullmatch(r'[\u3400-\u9fff]', feature) and (query == feature or feature + '的' in query):
            return feature
    return ''


def _plain_report(graph, material, quote, value, term_id, canonical_name):
    guarded = (set(graph.get('reference_suggestions', {})) | set(graph.get('reference_questions', {}))
               | set(graph.get('reference_ambiguities', {})))
    for uid, unit in graph.get('units', {}).items():
        if (uid in guarded or unit.get('act') != 'tell' or unit.get('mode') != 'plain'
                or unit.get('polarity') != 'positive' or set(unit.get('links', ())) - {'before'}
                or set(unit.get('roles', ())) & {'world', 'time'}
                or any(graph.get('identity', {}).get(ref) == 'unresolved' for ref in unit.get('roles', {}).values())):
            continue
        spans = graph.get('spans', {})
        span = spans.get(uid)
        if not span or quote not in material[slice(*span)]:
            continue
        value_nodes = (unit.get('predicate'), unit['roles'].get('value'))
        if not any(ref in spans and value in material[slice(*spans[ref])] for ref in value_nodes):
            continue
        for role in ('patient', 'agent', 'experiencer', 'target'):
            node = unit['roles'].get(role)
            if node not in spans:
                continue
            node = graph.get('same_as', {}).get(node, node)
            if graph.get('identity', {}).get(node) in ('new', 'unresolved'):
                continue
            resolution = graph.get('reference_resolutions', {}).get(node)
            if resolution and resolution.get('basis') != 'matching_discourse_action':
                continue
            binding = graph.get('bindings', {}).get(node)
            if binding == term_id or binding is None and material[slice(*spans[node])] == canonical_name:
                return True
    return False


def _anchors(reasoning, social, receipts, world):
    episodes, same_label, designations = defaultdict(list), defaultdict(set), defaultdict(set)
    terms = reasoning.get('terms', {})
    for mid, memory in reasoning.get('memories', {}).items():
        atom = reasoning.get('atoms', {}).get(memory.get('head'), {})
        if (memory.get('body') or atom.get('world') != world
                or str(memory.get('head', '')).lstrip('+-') in reasoning.get('disputed', {})):
            continue
        for ref in set(r for r in atom.get('roles', {}).values() if isinstance(r, str)):
            term = terms.get(ref, {})
            label = term.get('label')
            if (not label or label not in memory['quote'] or term.get('world') != world or term.get('unresolved')
                    or term.get('relative_owner') or term.get('kind') not in {'object', 'person', 'place'}):
                continue
            episodes[ref].append((mid, memory))
            same_label[label].add(ref)

    for eid, entity in social.get('entities', {}).items():
        if entity.get('role') or entity.get('reference_candidates') or context_of(entity):
            continue
        for row in entity.get('designations', ()):
            sid, label, quote = row.get('source_id'), row.get('text'), row.get('quote')
            if (row.get('status') == 'active' and sid in receipts and label and quote
                    and label in quote and quote in receipts[sid][0]):
                designations[(sid, label)].add(eid)

    matched = defaultdict(list)
    for ref, memories in episodes.items():
        label, sid = terms[ref]['label'], terms[ref].get('source')
        candidates = designations[(sid, label)]
        anchor = next((m['quote'] for _, m in memories if m.get('quote_source') == sid), None)
        if len(candidates) == 1 and len(same_label[label]) == 1 and anchor:
            matched[next(iter(candidates))].append((ref, sid, anchor))
    return {eid: (*anchors[0], episodes[anchors[0][0]]) for eid, anchors in matched.items() if len(anchors) == 1}


def social_associations(kernel, session, reasoning, receipts, world, speaker, query):
    """Return weak paths with independent proofs of identity and descriptive cue."""
    if not hasattr(kernel, 'state') or not reasoning.get('memories'):
        return []
    social = kernel.state(session)
    anchors = _anchors(reasoning, social, receipts, world)
    if not anchors:
        return []
    surface = unicodedata.normalize('NFKC', query).casefold()
    cues = []
    for eid, (ref, _, _, _) in anchors.items():
        label = reasoning['terms'][ref]['label']
        for row in social['entities'][eid].get('designations', ()):
            value = row.get('text')
            if row.get('status') == 'active' and value and value != label and (match := _mention(surface, value)):
                cues.append((eid, row, value, match, 'adopted_designation', .66))
    for row in social.get('assertions', ()):
        if (row.get('subject') in anchors and row.get('status') == 'active' and row.get('mode') == 'reported'
                and row.get('source_kind') == 'external' and row.get('epistemic_status') == 'reported'
                and row.get('predicate') in _PROPERTIES and row.get('state_scope') in (None, 'current')
                and not context_of(row) and not row.get('object_refs') and not row.get('adoption_gap')
                and isinstance(row.get('value'), str) and (match := _mention(surface, row['value'], property_cue=True))):
            cues.append((row['subject'], row, row['value'], match, 'reported_attribute', .54))
    if not cues:
        return []

    graphs, hits = {}, []
    from psyche.kernel_meaning import _reported_gap
    with kernel.db._get_connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone():
            return []
        for eid, row, value, match, kind, score in cues:
            sid, quote = row.get('source_id'), row.get('quote')
            if sid not in receipts or not quote or value not in quote or quote not in receipts[sid][0]:
                continue
            material = receipts[sid][0]
            if _reported_gap(value, quote, material):
                continue
            if sid not in graphs:
                intake = conn.execute('''SELECT graph_json FROM information_intake_v1
                    WHERE session_id=? AND source_id=? AND world=? AND speaker=? AND origin='external' AND material=?''',
                    (session, sid, world, speaker, material)).fetchone()
                graphs[sid] = json.loads(intake[0]) if intake and intake[0] else {}
            ref, anchor_source, anchor_quote, memories = anchors[eid]
            canonical_name = reasoning['terms'][ref]['label']
            if not _plain_report(graphs[sid], material, quote, value, ref, canonical_name):
                continue
            path = dict(kind=kind, source_id=sid, quote=quote, cue=match, value=value, term_id=ref, entity_id=eid,
                        identity_anchor=dict(source_id=anchor_source, quote=anchor_quote),
                        source_refs=list(dict.fromkeys([anchor_source, sid])))
            if kind == 'reported_attribute':
                path.update(predicate=row['predicate'], claim_id=row.get('id'))
            for mid, memory in memories:
                hits.append(dict(memory_id=mid, source_id=memory['quote_source'], quote=memory['quote'], score=score,
                                 source_refs=list(dict.fromkeys([*memory['sources'], *path['source_refs']])), path=[path],
                                 matched_cues=[dict(term_id=ref, label=canonical_name, cue=match, match=kind)]))
    return hits
