"""Reference candidates from prior admitted turns of the same conversation."""

import json
import re
import unicodedata

from psyche.grounded_reasoning import ident, reference_catalog
from psyche.local_symbolization import language_units
from psyche.associative_recall import associative_recall
from psyche.conversation_recollection import scoped_memories

_ENTITY_REFERENCE_CUE = re.compile(
    r"(?<![其另])(?:他|她|它|牠)(?![人乡国日处方])"
    r"|[这這那][个個些种種样樣位只隻辆輛本台件条條封段张張份家套部把一两兩边邊里裡儿兒]"
    r"|(?:前|后|後)者"
)
_REFERENCE_CUE = re.compile(
    _ENTITY_REFERENCE_CUE.pattern
    + r"|(?:刚才|剛才|刚刚|剛剛|方才|先前|之前|上回|上次|上一轮|上一輪|前面|前头|前頭)"
)
_ELLIPTICAL_REFERENCE = re.compile(
    r'(?:\A|(?<=[。！？!?；;，,\n]))\s*(?P<cue>[还還])?(?(cue)(?:在|是)?|'
    r'(?=[\u4e00-\u9fff](?:[着著了])?[吗嗎么麼])(?![你我她他它牠是有好行对對可吗嗎么麼还還]))'
    r'(?P<predicate>[\u4e00-\u9fff]{1,12}?)(?:[着著了])?[吗嗎么麼][？?]?(?=\s*(?:\Z|[。！？!?；;，,\n]))'
)
_EXPLICIT_STATE_SUBJECT = re.compile(
    r'(?:\A|(?<=[。！？!?；;，,\n]))\s*(?P<subject>它|牠|他|她|[这這那][个個])'
    r'(?=\s*[还還])'
)
_ADNOMINAL_EPISODE = re.compile(
    r'(?:上次|上回|先前|之前|曾经|曾經)(?P<actor>我们|我們|你们|你們|咱们|咱們|[我你他她])?(?:一起)?'
    r'(?P<predicate>[\u4e00-\u9fff]{1,6}?)(?P<aspect>过|過|好了|好)的'
    r'(?P<mention>[那这這](?:一)?[个個件台只隻辆輛把位本条條])'
)


def elliptical_reference(text, start=0, end=None):
    """Recognize a question with a continuation cue and a potentially omitted subject."""
    return _ELLIPTICAL_REFERENCE.search(text, start, len(text) if end is None else end)


def may_need_contextual_anchor(text):
    """A lexical-only retry cannot resolve bare, demonstrative or omitted targets."""
    return bool(_ENTITY_REFERENCE_CUE.search(text) or elliptical_reference(text))


def matches_elliptical_predicate(surface, lexical_core):
    return bool(lexical_core) and surface in {lexical_core, *(lexical_core + mark for mark in '着著了')}


def continued_state_reference(text, start=0, end=None):
    """Find a bare subject followed by the same continuation as an elliptical query."""
    for subject in _EXPLICIT_STATE_SUBJECT.finditer(text, start, len(text) if end is None else end):
        continuation = elliptical_reference(text[subject.end():end])
        if continuation and continuation.start() == 0 and continuation['cue']:
            return subject, continuation
    return None


_MAX_HISTORY_TURNS = 128
_MAX_HISTORY_AGE = 7 * 24 * 3600
_NEAR_TURNS = 6
_NEAR_AGE = 30 * 60
_MAX_CONTEXTUAL_REFS = 16
_GENERIC_PREDICATES = {'想', '觉得', '认为', '以为', '猜想', '想象', '看到', '看见', '知道', '喜欢',
                       '记得', '说过', '聊过', '发生', '一起', '是', '有'}


class ReferenceCatalog(dict):
    """Term catalog with out-of-band weak reminders for the input adapter."""
    def __init__(self, entries=(), association_candidates=()):
        super().__init__(entries)
        self.association_candidates = list(association_candidates)


def adnominal_episode(text, start=0, end=None):
    """Find an explicitly past event phrase that modifies an ambiguous demonstrative."""
    for match in _ADNOMINAL_EPISODE.finditer(text, start, len(text) if end is None else end):
        if match['predicate'] not in _GENERIC_PREDICATES:
            return match
    return None


def matches_episode_stem(surface, stem, quote=''):
    if not stem or stem in _GENERIC_PREDICATES:
        return False
    if surface in (stem, stem + '过', stem + '過', stem + '了'):
        return True
    # A resultative can match a past action when the source quotes a disposal
    # construction. This excludes readings such as 看好 used for an opinion.
    return surface in (stem + '好', stem + '好了') and bool(
        re.search(r'[把将將][^。，！？；,!?;]{1,60}' + re.escape(surface), quote)
    )


def _has_distinctive_text(text, quote, minimum):
    key = quote.casefold()
    if sum(char.isalnum() for char in key) < minimum:
        return False
    # Keep a short Latin key from matching a fragment of another word.
    left = r'(?<![a-z0-9])' if key[0].isascii() and key[0].isalnum() else ''
    right = r'(?![a-z0-9])' if key[-1].isascii() and key[-1].isalnum() else ''
    return bool(re.search(left + re.escape(key) + right, text.casefold()))


def matches_episode_predicate(text, predicate, quote=''):
    if predicate in _GENERIC_PREDICATES:
        return False
    if _has_distinctive_text(text, predicate, 2):
        return True
    if any(matches_episode_stem(predicate, episode['predicate'], quote)
           for episode in _ADNOMINAL_EPISODE.finditer(text)):
        return True
    if len(predicate) == 1 and '\u4e00' <= predicate <= '\u9fff':
        # A one-character verb needs an observed verbal frame rather than a substring match.
        return bool(re.search(
            r'(?:我们|你们|一起|曾经|已经|上次|上回|[我你她他咱又再刚才曾]|[还還]在?)'
            + re.escape(predicate) + r'(?:了|过|的|完|好|[那這这吗嗎么麼])', text
        ))
    return False


def _source_span(material, graph, node, limit):
    start, end = graph['spans'][node]
    if 0 <= start < end <= len(material) and end - start <= limit:
        return start, end, material[start:end]
    return None


def _only_possessive_content(graph, material, unit, clause, uncertain_nodes):
    for uid in unit['links'].get('content', ()):
        content = graph['units'][uid]
        roles = content['roles']
        if (content['act'] != 'embedded' or content['form'] != 'relation'
                or content['mode'] != 'plain' or content['polarity'] != 'positive'
                or content['links'] or roles.keys() != {'patient', 'target'}
                or roles['patient'] != unit['roles'].get('patient')
                or uncertain_nodes.intersection(roles.values())
                or any(graph.get('identity', {}).get(ref) == 'unresolved' for ref in roles.values())
                or any(graph['nodes'].get(roles[role]) not in ('person', 'object', 'place')
                       for role in roles)):
            return False
        part = _source_span(material, graph, roles['patient'], 80)
        owner = _source_span(material, graph, roles['target'], 80)
        predicate = _source_span(material, graph, content['predicate'], 80)
        scope = _source_span(material, graph, uid, 240)
        if (not all((part, owner, predicate, scope)) or predicate[2] not in ('的', '之')
                or not clause[0] <= scope[0] == owner[0] < owner[1] == predicate[0]
                       < predicate[1] == part[0] < part[1] == scope[1] <= clause[1]):
            return False
    return True


def _turn_evidence(graph, material, source, terms):
    aliases = graph.get('same_as', {})
    resolutions = graph.get('reference_resolutions', {})
    uncertain_nodes = set(resolutions)
    uncertain_units = set(graph.get('reference_suggestions', {})) | set(graph.get('reference_ambiguities', {}))
    uncertain_units.update(uid for resolution in resolutions.values() for uid in resolution.get('units', ()))
    embedded_units = {target for unit in graph['units'].values()
                      for field, targets in unit['links'].items() if field != 'before'
                      for target in targets}
    refs, anchors = {}, {}
    for node, kind in graph['nodes'].items():
        if (node in aliases or node in uncertain_nodes or node in graph.get('relative_to', {}) or kind == 'world'
                or graph.get('identity', {}).get(node) == 'unresolved'):
            continue
        bound = graph.get('bindings', {}).get(node)
        ref = bound or 'term_' + ident([source, node])
        term = terms.get(ref)
        if not term or term['kind'] != kind or term.get('unresolved'):
            continue
        span = _source_span(material, graph, node, 80)
        if span and (bound or span[2] == term['label']):
            refs[node] = ref
            if span[2] == term['label'] and 'roles_seen' not in term:
                anchors.setdefault(ref, span)
    refs.update({alias: refs[target] for alias, target in aliases.items() if target in refs})

    participants, actions = set(), {}
    for uid, unit in graph['units'].items():
        if (unit['act'] not in ('tell', 'ask') or unit['mode'] != 'plain'
                or unit['links'].keys() - {'before', 'content'} or uid in graph.get('reference_questions', {})
                or uid in uncertain_units or uid in embedded_units
                or uncertain_nodes.intersection(unit['roles'].values())
                or 'world' in unit['roles']):
            continue
        clause = _source_span(material, graph, uid, 240)
        if not clause or not _only_possessive_content(graph, material, unit, clause, uncertain_nodes):
            continue
        role_refs = {}
        for role, node in unit['roles'].items():
            if node not in refs or role == 'time' or 'roles_seen' in terms[refs[node]]:
                continue
            participant = _source_span(material, graph, node, 80)
            if participant and clause[0] <= participant[0] < participant[1] <= clause[1]:
                role_refs[role] = refs[node]
        participants.update(role_refs.values())
        predicate_node = unit.get('predicate')
        if (unit['act'] != 'tell' or unit['form'] not in ('event', 'state', 'relation')
                or unit['polarity'] != 'positive'
                or not predicate_node or graph.get('identity', {}).get(predicate_node) == 'unresolved'):
            continue
        predicate = _source_span(material, graph, predicate_node, 80)
        if (not predicate or predicate[2] in _GENERIC_PREDICATES
                or not clause[0] <= predicate[0] < predicate[1] <= clause[1]):
            continue
        for role, ref in role_refs.items():
            action = dict(predicate=predicate[2], role=role, source=source, quote=clause[2])
            agent = unit['roles'].get('agent')
            if agent in ('@speaker', '@addressee'):
                action['agent'] = agent
            actions.setdefault(ref, []).append(action)
    focus = next(iter(participants)) if len(participants) == 1 else None
    return anchors, actions, focus


def conversation_catalog(connection, session, speaker, world, current_source, state, now):
    """Offer exact antecedents from a bounded, uninterrupted conversation history."""
    has_received = any(row[1] == 'received' for row in connection.execute('PRAGMA table_info(conversation_mail)'))
    received = 'm.received' if has_received else 'NULL'
    current = connection.execute(
        f'SELECT m.seq,m.material,{received} FROM conversation_mail m WHERE m.source=?', (current_source,)
    ).fetchone()
    if not current:
        return {}
    table = connection.execute("SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone()
    if not table:
        return {}

    prior = connection.execute(f"""
        SELECT i.source_id,i.material,{received} FROM information_intake_v1 i
        JOIN conversation_mail m ON m.source=i.source_id
        WHERE i.session_id=? AND i.speaker=? AND i.world=? AND i.origin='external'
          AND i.graph_json IS NOT NULL AND i.material=m.material AND m.seq<?
        """, (session, speaker, world, current[0]))
    receipts = {sid:(text, at) for sid, text, at in prior}
    allowed = receipts.keys()
    terms = {ref: term for ref, term in state['terms'].items()
             if term.get('source') in allowed and term.get('world') == world}
    current_text = current[1]
    # Associative reminders carry source provenance, but are not bindable refs.
    weak_candidates = []
    scoped = scoped_memories(state, world, receipts, current[2])
    for hit in associative_recall(scoped, query=current_text, now=now, world=world, limit=8):
        source_id = hit.get('source_id')
        quote = hit.get('quote')
        if source_id not in allowed or not isinstance(quote, str) or not quote:
            continue
        if quote not in receipts[source_id][0]:
            continue
        weak_candidates.append({
            'source_id': source_id, 'quote': quote, 'memory_id': hit.get('memory_id'), 'score': hit.get('score'),
            'path': hit.get('path', []), 'matched_cues': hit.get('matched_cues', []),
            'epistemic_status': hit.get('epistemic_status'),
        })
    ellipsis = elliptical_reference(current_text)
    continued = continued_state_reference(current_text)
    state_cues = [match['predicate'] for match in (ellipsis, continued[1] if continued else None) if match]
    lexical_terms = ({ref: term for ref, term in terms.items()
                      if _has_distinctive_text(current_text, term['label'], 1)
                      or ('roles_seen' in term and any(matches_elliptical_predicate(term['label'], cue)
                                                       for cue in state_cues))}
                     if has_received else terms)
    catalog = {ref: {**term, 'lexical_only': True}
               for ref, term in reference_catalog({**state, 'terms': lexical_terms}, world, now).items()}
    if not (_REFERENCE_CUE.search(current_text) or ellipsis):
        return ReferenceCatalog(catalog, weak_candidates)

    recent = connection.execute(f"""
        SELECT m.source,m.material,i.material,i.graph_json,{received}
        FROM conversation_mail m
        LEFT JOIN information_intake_v1 i ON i.source_id=m.source AND i.session_id=?
          AND i.speaker=? AND i.world=? AND i.origin='external'
        WHERE m.seq<? ORDER BY m.seq DESC LIMIT ?
        """, (session, speaker, world, current[0], _MAX_HISTORY_TURNS + 1))
    contextual, evidence, nearby, recalled, focus_run = {}, {}, set(), set(), []
    saturated = False
    current_at = current[2] if current[2] is not None else now
    for distance, (source, material, recorded, raw, at) in enumerate(recent, 1):
        if not raw:
            # Uninterpreted turns can interrupt focus without erasing past
            # experience. Never establish an identity across an unknown gap.
            other_scope = connection.execute("""SELECT 1 FROM information_intake_v1
                WHERE source_id=? AND (session_id IS NOT ? OR speaker IS NOT ?
                OR world IS NOT ? OR origin IS NOT 'external') LIMIT 1""",
                (source, session, speaker, world)).fetchone()
            if other_scope or (recorded is not None and recorded != material):
                break
            saturated = True
            focus_run.append(None)
            continue
        if recorded != material:
            break
        age = max(0, current_at - at) if at is not None else None
        if age is not None and age > _MAX_HISTORY_AGE:
            break
        if distance > _MAX_HISTORY_TURNS:
            # The tail could contain another anchor for an equally plausible referent.
            saturated = True
            break
        graph = json.loads(raw)
        anchors, actions, focus = _turn_evidence(graph, material, source, terms)
        close = distance <= _NEAR_TURNS and (age is None or age <= _NEAR_AGE)
        if close:
            focus_run.append(focus)
            nearby.update(anchors)
            if focus:
                nearby.add(focus)
        for ref, rows in actions.items():
            matched = [row for row in rows
                       if any(matches_elliptical_predicate(row['predicate'], cue) for cue in state_cues)
                       or matches_episode_predicate(current_text, row['predicate'], row['quote'])]
            if close or matched:
                evidence.setdefault(ref, []).extend(rows if close else matched)
            if matched:
                recalled.add(ref)
        for ref, (start, end, quote) in anchors.items():
            if _has_distinctive_text(current_text, quote, 3):
                recalled.add(ref)
            if ref not in contextual:
                left = max(0, start - 24)
                contextual[ref] = {
                    'label': quote, 'kind': terms[ref]['kind'],
                    'antecedent': {'source': source, 'span': [start, end], 'quote': quote},
                    'context': {'distance': distance, 'age_seconds': age, 'start': left,
                                'excerpt': material[left:min(len(material), end + 24)]},
                }
    accessible = nearby | recalled
    selected = {ref: entry for ref, entry in contextual.items() if ref in accessible}
    saturated = saturated or len(selected) > _MAX_CONTEXTUAL_REFS or bool(accessible - contextual.keys())
    # Keep inspectable evidence for clarification while guarding against an omitted peer.
    if len(selected) > _MAX_CONTEXTUAL_REFS:
        picked = sorted(selected, key=lambda ref: (ref not in nearby, selected[ref]['context']['distance']))
        selected = {ref: selected[ref] for ref in picked[:_MAX_CONTEXTUAL_REFS]}
    hidden_kinds = {entry['kind'] for ref, entry in contextual.items() if ref not in selected}
    for ref, entry in selected.items():
        if catalog.get(ref, {}).get('rule_shapes'):
            entry['rule_shapes'] = catalog[ref]['rule_shapes']
            entry['roles_seen'] = catalog[ref]['roles_seen']
        focus_turns = 0
        for focus in focus_run:
            if focus != ref:
                break
            focus_turns += 1
        entry['context'].update(actions=evidence.get(ref, []), focus_turns=focus_turns,
                                scope_incomplete=saturated or entry['kind'] in hidden_kinds,
                                scope_saturated=saturated,
                                remote_only=ref not in nearby)
    return ReferenceCatalog({**catalog, **selected}, weak_candidates)


def translate_with_reference_clarification(text, graph, translate_social, symbols, handled_units=()):
    """Translate independent material and let the kernel ask about ambiguous referents."""
    graph = graph or {}
    ambiguities = graph.get('reference_ambiguities', {})
    questions = {uid: mention for uid, mention in ambiguities.items()
                 if graph['units'][uid]['act'] == 'tell'}
    questions.update(graph.get('reference_questions', {}))
    suggestions = graph.get('reference_suggestions', {})
    # Preserve uncertain reports in the source graph. Sending them back as bare
    # text to another translator could turn a proposed interpretation into a fact.
    tentative = set(suggestions)
    inferred_labels = {}
    for node, resolution in graph.get('reference_resolutions', {}).items():
        for uid in resolution.get('units', ()):
            tentative.add(uid)
            if uid in handled_units or uid in questions or graph['units'][uid]['act'] == 'embedded':
                continue
            start, end = graph['spans'][node]
            left, right = graph['spans'][uid]
            if left <= start <= end <= right:
                questions[uid] = text[start:end]
                inferred_labels[uid] = graph['antecedents'][node]['quote']
    guarded = set(questions) | tentative | set(ambiguities)
    if not guarded:
        return translate_social(text, known_symbols=symbols)

    source_units, cursor = [], 0
    for unit in language_units(text):
        start = text.index(unit, cursor)
        cursor = start + len(unit)
        source_units.append((start, cursor, unit))
    masked = list(text)
    clarifications = []
    for uid in sorted(guarded, key=lambda key: graph['spans'][key]):
        start, end = graph['spans'][uid]
        if uid in questions:
            mention = questions[uid]
            mention_start = text.index(mention, start, end)
            unit = next(i for i,(left,right,_) in enumerate(source_units) if left <= mention_start < right)
            left, right, _ = source_units[unit]
            options = graph.get('reference_options', {}).get(uid, [])
            suggested = suggestions.get(uid, {}).get('label') or inferred_labels.get(uid)
            subject = f'你说的“{mention}”' if mention else '你这里'
            if suggested:
                question = f'{subject}是指{suggested}吗？'
            elif 2 <= len(options) <= 3 and all(isinstance(label, str) and label for label in options):
                question = subject + '是指' + '、'.join(options[:-1]) + '，还是' + options[-1] + '？'
            else:
                question = f'{subject}指哪一个？'
            clarifications.append(dict(subject='self', predicate='reference_clarification', mode='clarify',
                                       expected='ambiguity_in_reference', selected_question=question,
                                       quote=text[max(start,left):min(end,right)], unit=unit))
        for i in range(start,end):
            if masked[i] not in '。！？!?；;':
                masked[i] = ' '
    # Keep source positions and punctuation so the remaining original
    # clauses can be translated together, with model-local units mapped back.
    stripped = ''.join(masked)
    residual = []
    for i,(left,right,_) in enumerate(source_units):
        unit = stripped[left:right]
        if any(not char.isspace() and not unicodedata.category(char).startswith('P') for char in unit):
            residual.append((i,unit))
    proposal = {field:[] for field in ('entities','needs','assertions','relations','coverage')}
    if residual:
        packet = translate_social(''.join(unit for _,unit in residual), known_symbols=symbols)
        for field in ('needs','assertions','relations','coverage'):
            for row in packet.get(field,[]):
                matches = [i for i,(_,unit) in enumerate(residual)
                           if row.get('quote') and row['quote'] in unit]
                model_unit = row.get('unit', matches[0] if len(matches)==1 else None)
                if type(model_unit) is not int or not 0 <= model_unit < len(residual):
                    continue
                if field != 'coverage' and model_unit not in matches:
                    continue
                original_index, _ = residual[model_unit]
                if field != 'coverage' and row['quote'] not in source_units[original_index][2]:
                    continue
                proposal[field].append({**row,'unit':original_index})
        proposal['entities'] = packet.get('entities',[])
        for field in ('expression_outcome', 'relational_affect'):
            outcome = packet.get(field)
            if outcome and 0 <= outcome['unit'] < len(residual):
                proposal[field] = {**outcome, 'unit': residual[outcome['unit']][0]}
    if clarifications and not any(entity.get('id') == 'self' for entity in proposal['entities']):
        proposal['entities'].append(dict(id='self',kind='person',role='self',name='接收者'))
    proposal['needs'].extend(clarifications)
    for need in clarifications:
        if not any(row['unit']==need['unit'] and row['kind']=='question' for row in proposal['coverage']):
            proposal['coverage'].append(dict(unit=need['unit'],kind='question'))
    for index in range(len(source_units)):
        if not any(row['unit']==index for row in proposal['coverage']):
            proposal['coverage'].append(dict(unit=index,kind='statement'))
    return proposal
