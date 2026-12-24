"""Bounded private attention over attributed records during a quiet native turn."""
import math
from collections import defaultdict

from psyche.attention_time import record_time, schedule
from psyche.grounded_reasoning import ident, prove, retrieve, strength


# Engineering parameters, in seconds. Recollection changes access, never truth.
INTERVAL = 35.
CAPACITY = 12
THRESHOLD = .22


def episodes(reasoning, state, person):
    items = {}
    topic_names = {}
    reported = {}
    for claim in state.get('assertions', ()):
        if (claim.get('status') != 'active' or claim.get('mode') != 'reported'
                or claim.get('source_kind') != 'external' or claim.get('attribution') != person
                or not claim.get('experienced_at') or not claim.get('quote')):
            continue
        subject = state['entities'].get(claim['subject'], {})
        topic = subject.get('name') if not subject.get('role') else None
        if topic and len(topic) >= 2:
            topic_names[topic] = claim['subject']
        items[claim['id']] = dict(quote=claim['quote'], sources=[claim['source_id']],
                                  traces=[(claim['experienced_at'], 1.)], cues=set(),
                                  world=None, peer_topic=claim['subject'] if topic else None,
                                  quote_source=claim['source_id'], peer_source=claim['source_id'])
        reported[(claim['source_id'], claim['quote'])] = claim['id']

    for mid, memory in reasoning['memories'].items():
        if not memory['sources'] or not memory['traces']:
            continue
        # A conditional's quoted consequent is not a freestanding recollection.
        if memory['body'] or memory['head'][1:] in reasoning.get('disputed', {}):
            continue
        # The social and factual views of one utterance must not compete twice.
        same = next((reported[(s, memory['quote'])] for s in memory['sources']
                     if (s, memory['quote']) in reported), None)
        if same:
            items[same].update(traces=memory['traces'],sources=memory['sources'])
            items[same]['cues'].update(memory['cues'])
            continue
        items[mid] = dict(quote=memory['quote'], sources=memory['sources'], traces=memory['traces'],
                          cues=set(memory['cues']), world=memory['world'], peer_topic=None,
                          quote_source=memory.get('quote_source'))
    proof_members = {mid for expression in reasoning.get('expressions', {}).values()
                     for mid in expression.get('proof', ())}
    reported_ids = set(reported.values())
    cue_sources = defaultdict(set)
    for item in items.values():
        # Shared words only cue attention; they do not bind identities across worlds.
        item['cues'].update(ref for label, ref in topic_names.items() if label in item['quote'])
        for cue in item['cues']:
            cue_sources[cue].update(item['sources'])
    for mid, item in items.items():
        own = set(item['sources'])
        connected = any(cue_sources[cue] - own for cue in item['cues'])
        # Isolated exposure leaves a weaker spontaneous cue than actually using
        # a memory or encountering its referent in another independent source.
        item['encoding'] = .38 + .32*connected + .30*(mid in proof_members or mid in reported_ids)
    return items


def _competition_episode(state):
    contact = state.get('dialogue_time', {}).get('last_contact', {})
    history = state.get('private_study', {}).get('attention_history', ())
    study = history[-1] if history else {}
    if study and study['at'] > contact.get('received', 0.):
        return dict(kind='internal_study', at=study['at'], activity=study['activity'], topic=study['topic'])
    if contact.get('source') and 'received' in contact:
        return dict(kind='external_contact', at=contact['received'], source_id=contact['source'])
    return None


def _quoted_receipt(item):
    sources = item.get('sources', ())
    source = item.get('quote_source') or (sources[0] if len(sources) == 1 else None)
    if source and source in sources and item.get('quote'):
        return source, item['quote']
    return None


def select(items, attention, now, salient=(), *, persistence=None, adopt=None, episode=None):
    history = attention.get('history', [])
    previous = None
    carry = 0.
    if history and history[-1]['id'] in attention.get('active', ()):
        previous = items.get(history[-1]['id'])
        carry = focus_carry(history[-1], now)
    practice = attention.get('practice', {})
    recent_quotes = defaultdict(list)
    for focus in history:
        if receipt := _quoted_receipt(focus):
            recent_quotes[receipt].append(focus)
    ranked = []
    for mid, item in items.items():
        times = practice.get(mid, ())
        ages = [max(0., now - t) for t in times]
        # The immediate accessibility benefit survives the shorter-lived competition
        # from recently attended items. A poll alone never adds a practice trace.
        base = strength(item, now)*item.get('encoding', 1.)
        benefit = min(.45, .4*base, sum(.18 / math.sqrt(1 + age/3600.) for age in ages))
        inhibition = sum(1.5 / (1 + age/600.) for age in ages)
        # One utterance can yield several distinct assertions. Recency of
        # attending to the utterance carries across those views; rehearsal
        # of one assertion does not strengthen its siblings as facts.
        quoted = _quoted_receipt(item)
        siblings = [f for f in recent_quotes.get(quoted, ()) if f['id'] != mid]
        shared_inhibition = sum(1.5 / (1 + max(0.,now-f['at'])/600.) for f in siblings[-3:])
        inhibition += shared_inhibition
        shared = (previous['cues'] & item['cues']
                  if previous and set(previous['sources']).isdisjoint(item['sources']) else set())
        overlap = len(shared) / math.sqrt(len(previous['cues']) * len(item['cues'])) if shared else 0.
        concern = any(name in item['quote'] for name in salient)
        if item.get('internal_experience_origin') and not (shared or concern or previous is item):
            continue
        score = base*(1 + .40*carry*overlap + .25*concern) + benefit - inhibition
        private_cue = item.get('perspective_cue')
        if private_cue:
            score += base * private_cue['weight']
        # A new experience can change which of two comparable associations
        # comes to mind. A fixed draw for the event survives replay and polling.
        variation = 0.
        if episode and shared:
            draw = int(ident(['recollection_competition', episode, mid])[:8], 16) / (2**32 - 1)
            variation = .10 * base * carry * overlap * (2 * draw - 1)
            score += variation
        if previous is item and persistence is not None:
            score += carry * (inhibition - shared_inhibition + persistence * base)
        if score >= THRESHOLD:
            ranked.append((score, mid, shared, concern, base, benefit, inhibition, variation))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    # Keep other experiences in the window even when one long sentence
    # supplied many roles. Direct queries still have every original claim.
    window = []
    seen = set()
    for entry in ranked:
        mid = entry[1]
        identity = _quoted_receipt(items[mid]) or mid
        if identity not in seen:
            window.append(entry)
            seen.add(identity)
            if len(window) == CAPACITY:
                break
    active = [entry[1] for entry in window]
    if not active:
        return active, None
    for score, mid, shared, concern, base, benefit, inhibition, variation in window:
        if adopt is None and previous and mid == history[-1]['id']:
            return active, None
        item = items[mid]
        event = dict(id=mid, at=now, quote=item['quote'], sources=list(dict.fromkeys(item['sources'])),
                     score=round(score, 4), exposure_strength=round(base, 4), practice_gain=round(benefit, 4),
                     recent_inhibition=round(inhibition, 4), shared_cue=bool(shared), ongoing_interest=concern)
        quote_source = item.get('quote_source')
        if quote_source in event['sources']:
            event['quote_source'] = quote_source
        elif len(event['sources']) == 1:
            event['quote_source'] = event['sources'][0]
        if item.get('internal_experience_origin'):
            event.update(activity_origin='internal_experience_recall',
                         internal_experience_origin=item['internal_experience_origin'],
                         experience_sources=item['experience_sources'])
        record_time(event, 'at', now)
        if item.get('perspective_cue'):
            event['perspective_cue'] = item['perspective_cue']
        if shared:
            event['from_id'] = history[-1]['id']
            event['shared_cues'] = sorted(shared)
            event['cue_sources'] = list(dict.fromkeys(previous['sources']))
        if variation:
            event['association_variation'] = dict(episode=episode, contribution=round(variation, 4))
        if adopt is None or adopt(event, item):
            return active, event
    return active, None


def focus_carry(event, now):
    """Influence of an actual attention shift, measured from its timestamp."""
    return 1. / (1. + max(0., now - event['at']) / 600.)


def _reading_basis(state, sources):
    inquiry_sources = set()
    for inquiry in state['needs']:
        if inquiry.get('mode') != 'inquiry':
            continue
        for contact in inquiry.get('contacts', ()):
            receipt = contact.get('receipt_id')
            if not receipt or receipt not in sources:
                continue
            inquiry_sources.add(receipt)
            if (inquiry['status'] not in ('blocked', 'superseded', 'satisfied')
                    and inquiry.get('wait_reason') != 'interest_no_longer_supported'
                    and contact.get('success') and not contact.get('reading_incomplete')):
                return receipt, {'inquiry_id': inquiry['id']}
    for card, trial in state.get('private_study', {}).get('reading', {}).items():
        receipt = trial.get('source')
        if receipt and receipt in sources and receipt not in inquiry_sources:
            return receipt, {'study_card': card}
    return None


def perspective(state, items, history, event):
    """One peer report and one actual independent read can prompt a perspective question."""
    if not history or not event.get('shared_cue'):
        return None
    first, second = history[-1]['id'], event['id']
    for report_id, material_id in ((first, second), (second, first)):
        report, material = items[report_id], items[material_id]
        topic = report['peer_topic']
        if not topic or topic not in material['cues'] or not material['world']:
            continue
        quoted = material.get('quote_source')
        sources = [quoted] if quoted in material['sources'] else material['sources'] if len(material['sources']) == 1 else []
        reading = _reading_basis(state, sources)
        if reading:
            receipt, basis = reading
            peer_source = report.get('peer_source', report['sources'][0])
            comparison = dict(operation='perspective', inputs=[
                dict(kind='peer_report', id=report_id, source_id=peer_source, quote=report['quote']),
                dict(kind='independent_reading', id=material_id, source_id=receipt, quote=material['quote']),
            ], result=dict(status='perspective_candidate', **basis, question_sent=False, new_evidence=False))
            return dict(topic=topic, **basis, read_source=receipt, peer_source=peer_source,
                        read_quote=material['quote'], peer_quote=report['quote'],
                        at=event['at'], operation_trace=comparison)
    return None


def _review_input(mid, memory, *, rule=False):
    sources = list(dict.fromkeys(memory.get('sources', ())))
    if rule and memory.get('rule_quote'):
        kind, quote, source = 'conditional_rule', memory['rule_quote'], memory.get('rule_quote_source')
    else:
        kind = 'consequent_excerpt' if rule else 'review_evidence'
        quote, source = memory['quote'], memory.get('quote_source')
    item = dict(kind=kind, id=mid, quote=quote)
    if source in sources:
        item['source_id'] = source
    elif len(sources) == 1:
        item['source_id'] = sources[0]
    elif sources:
        item['source_refs'] = sources[:6]
    return item


def _atom_term(reasoning, atom_id):
    atom = reasoning.get('atoms', {}).get(atom_id, {})
    terms = reasoning.get('terms', {})
    if not atom:
        return None
    roles = atom.get('roles', {})
    refs = [roles.get(role) for role in ('agent', 'experiencer', 'patient')]
    refs.append(atom.get('predicate'))
    refs.extend(roles.get(role) for role in ('target', 'value', 'instrument', 'location', 'time', 'recipient'))
    labels = list(dict.fromkeys(terms[ref]['label'] for ref in refs if isinstance(ref, str) and ref in terms))
    if not labels:
        return None
    return ' · '.join(labels) + ('（否定条件）' if atom_id.startswith('-') else '')


def review_recalled_premise(reasoning, event, previous, now, *, include_unchanged=False, operator_context=None):
    """Privately test a matching conditional against currently accessible evidence."""
    memories = reasoning['memories']
    operator_links, evaluation = {}, None

    def anchors_in(records):
        return {mid for mid,m in records.items() if not m['body'] and
                any((m.get('source_quotes', {}).get(source) or
                     (m['quote'] if source==m.get('quote_source') or len(m['sources'])==1 else ''))==event['quote']
                    for source in set(m['sources']).intersection(event['sources']))}

    if operator_context and operator_context[1]:
        from psyche.alias_inference import variants
        receipts, _ = operator_context
        quoted = event.get('quote_source')
        sources = [quoted] if quoted else event['sources']
        scopes = {receipts[source][0] for source in sources if source in receipts}
        if len(scopes)==1:
            focus_scope, = scopes
            for scope, view, links, proofs, conflicts, _ in variants(reasoning,now,operator_context):
                if scope!=focus_scope:
                    continue
                anchors = anchors_in(view)
                heads = {view[mid]['head'] for mid in anchors}
                for mid,rule in view.items():
                    if not heads.intersection(rule['body']):
                        continue
                    matched = {mid, *anchors, *(key for atom in rule['body'] for key in proofs.get(atom, ()))}
                    disputed = {atom[1:] for atom in (*rule['body'],rule['head'])} & conflicts
                    matched.update(key for key,m in view.items() if m['head'][1:] in disputed)
                    if any(links[key] for key in matched):
                        memories, operator_links, evaluation = view, links, (proofs,conflicts)
                        break
                if evaluation:
                    break
    anchors = anchors_in(memories)
    heads = {memories[mid]['head'] for mid in anchors}
    if not heads or not any(heads.intersection(m['body']) for m in memories.values()):
        return None
    accessible = retrieve({'memories':memories},now)
    anchors.intersection_update(accessible)
    heads = {accessible[mid]['head'] for mid in anchors}
    rules = [(mid,m) for mid,m in accessible.items() if heads.intersection(m['body'])]
    if not rules:
        return None
    proofs, conflicts = evaluation or prove(accessible,reasoning.get('disputed',{}))
    unchanged = None
    for mid,rule in rules:
        atoms = [*rule['body'],rule['head']]
        disputed = sorted({h[1:] for h in atoms if h[1:] in conflicts})
        missing = [p for p in rule['body'] if p not in proofs]
        evidence = {mid}
        for premise in rule['body']:
            evidence.update(proofs.get(premise,()))
        evidence.update(k for k,m in (memories if evaluation else accessible).items() if m['head'][1:] in disputed)
        for atom in disputed:
            evidence.update(k for k in reasoning.get('disputed',{}).get(atom,()) if k in memories)
        factual_sources = sorted({memories[k]['sources'][-1] for k in evidence})
        naming = {basis['source_id']:basis for key in evidence for basis in operator_links.get(key, ())}
        sources = sorted(set(factual_sources)|naming.keys())
        if disputed:
            status = 'conflict'
        elif missing:
            status = 'missing_premise'
        elif len(factual_sources)<2:
            status = 'single_source'
        else:
            status = 'supported'
        review = dict(rule=mid,world=rule['world'],status=status,conclusion=rule['quote'],
                      evidence=sorted(evidence),sources=sources,missing=missing,conflicts=disputed)
        if naming:
            review['operator_sources'] = [naming[source] for source in sorted(naming)]
        prior = next((row for row in reversed(previous) if row['rule']==mid), None)
        changed = (prior is None or any(prior.get(key)!=value for key,value in review.items())
                   or bool(prior.get('operator_sources'))!=bool(naming))
        if not changed and (not include_unchanged or unchanged):
            continue
        terms = reasoning.get('terms', {})
        ordered = [mid, *sorted(evidence-{mid})]
        inputs = [_review_input(k, memories[k], rule=k==mid) for k in ordered[:8]]
        inputs.extend(dict(kind='predicate_designation',**naming[source]) for source in sorted(naming))
        labels = [terms[ref]['label'] for ref in rule.get('term_refs',()) if ref in terms]
        review['term_ids'] = [ref for ref in rule.get('term_refs',()) if ref in terms]
        review['operation_trace'] = dict(operation='review_recalled_premise', inputs=inputs,
            result=dict(status=status, before_status=prior['status'] if prior else None, assessment_changed=changed,
                        new_evidence=False, proof_published=False, evidence_count=len(evidence),
                        missing_atoms=missing[:8],
                        missing_terms=[label for atom in missing[:8] if (label := _atom_term(reasoning,atom))],
                        conflicted_atoms=disputed[:8], rule_terms=labels[:8]))
        if changed:
            return review
        unchanged = review
    return unchanged


def assess(kernel, session, state, person, now, persistence):
    from psyche.conversation_recollection import internal_episodes
    attention = state.get('quiet_memory', {})
    reasoning = kernel.reasoning.state(session)
    context = getattr(kernel.reasoning,'operator_context',None)
    operator_context = None
    items = episodes(reasoning, state, person)
    terms = reasoning.get('terms', {})
    narrator = state.get('dialogue_time', {}).get('last_contact', {}).get('peer') or person
    for episode in internal_episodes(kernel, session, now, speaker=narrator, inferences_only=True):
        origin = episode['activity_origin']
        if origin not in ('internal_inference', 'internal_hypothesis'):
            continue
        cues = set(episode['term_ids'])
        if not cues:
            for label in set(episode['terms']):
                matches = {ref for ref, term in terms.items() if term['label']==label and
                           (not episode['world'] or term.get('world')==episode['world'])}
                if len(matches)==1:
                    cues.update(matches)
        source = episode['source_id']
        items[source] = dict(quote=episode['text'], sources=[source], traces=[(episode['experienced_at'], 1.)],
                             cues=cues, world=episode['world'], peer_topic=None, quote_source=source, encoding=.65,
                             internal_experience_origin=origin, experience_sources=episode['evidence_refs'])
    # Only memories carrying the narrator's actual report or the corresponding
    # first-hand experience receive this temporary attentional benefit.
    by_source = {}
    for eid, resonance_strength in state.get('object_perspective_attention', {}).get('candidates', {}).items():
        comparison = state['perspective_encounters'][eid]
        report = comparison['active_report']
        if comparison.get('decision') != 'retain_private' or comparison.get('narrator') != person:
            continue
        cue = {'episode': eid, 'report': report['source'],
               'weight': .25 * resonance_strength / (1 + max(0., now-report['at']) / 600.)}
        sources = [report['source'], *(link['self_receipt'] for link in comparison['resonance']['links'])]
        for ref in sources:
            if ref not in by_source or cue['weight'] > by_source[ref]['weight']:
                by_source[ref] = cue
    if by_source:
        for item in items.values():
            cues = [by_source[ref] for ref in item['sources'] if ref in by_source]
            if cues:
                item['perspective_cue'] = max(cues, key=lambda cue: cue['weight'])
    interests = kernel.social.active(state, 'interested_in')
    purposes = [(state['entities'][r['value']]['name'], r.get('source_id') or r['value']) for r in interests
                if r['subject'] == state.get('self_id') and r['value'] in state['entities']]
    for need in state['needs']:
        if need['status'] in ('open', 'waiting'):
            topics = set(need.get('learning_goal', {}).get('topic_ids', ()))
            if need.get('mode') == 'inquiry' and not need.get('wait_reason') == 'interest_no_longer_supported':
                topics.add(need.get('topic'))
            purposes.extend((state['entities'][t]['name'], need['id']) for t in topics if t in state['entities'])
    purposes = [(name, purpose) for name, purpose in purposes if len(name) >= 2]

    def adopt(event, item):
        nonlocal operator_context
        mid = event['id']
        matching = sorted({purpose for name, purpose in purposes if name in item['quote']})
        if cue := item.get('perspective_cue'):
            matching.append(cue['report'])
        archive = ident([sorted(set(item['sources'])), sorted(item['cues']), item['world'], item['quote']])
        # An association is useful in either direction. The same pair and evidence
        # support one link, even if their relative accessibility changes later.
        link = ident([sorted((mid, event['from_id'])), sorted(event['cue_sources'] + event['sources']),
                      event['shared_cues']]) if event.get('shared_cue') else None
        basis = attention.get('focus_bases', {}).get(mid, {})
        practice = attention.get('practice', {}).get(mid, ())
        if 'archive' in basis:
            changed = basis['archive'] != archive
        else:
            # Existing practice predates source snapshots. A fresh exposure, when
            # one is present, gives the retained memory a reason to return.
            changed = not practice or any(at > practice[-1] and weight >= 1. for at, weight in item['traces'])
        new_purpose = bool(set(matching) - set(basis.get('purposes', ())))
        paired = attention.get('focus_bases', {}).get(event.get('from_id'), {})
        new_link = bool(link and link not in basis.get('links', ()) and link not in paired.get('links', ()))
        renewed = bool(practice and mid not in attention.get('active', ()))
        if context and operator_context is None:
            operator_context = context(session,reasoning,now)
        review = review_recalled_premise(reasoning,event,attention.get('premise_reviews', ()),now,
                                        operator_context=operator_context)
        if not (changed or new_purpose or new_link or renewed or review):
            return False
        if review:
            event['private_review'] = review
        event['retention_basis'] = dict(archive=archive, purposes=matching, link=link,
            reason='assessment_changed' if review else 'new_association' if new_link else
                'current_purpose' if new_purpose else 'accessibility_renewed' if renewed else 'memory_basis_changed')
        return True

    active, event = select(items, attention, now, {name for name, _ in purposes}, persistence=persistence,
                           adopt=adopt, episode=_competition_episode(state))
    return reasoning, items, active, event


def advance(kernel, session, state, person, now, *, persistence=None):
    attention = state.get('quiet_memory', {})
    if persistence is None and attention.get('next_at', 0.) > now:
        return None
    reasoning, items, active, event = assess(kernel, session, state, person, now, persistence)
    if not event and set(active) == set(attention.get('active', [])):
        return None
    attention = state.setdefault('quiet_memory', {})
    history = attention.setdefault('history', [])
    previously_active = attention.get('active', [])
    attention['active'] = active
    if persistence is None:
        schedule(attention, 'next_at', now, INTERVAL)
    if event:
        reviews = attention.get('premise_reviews', [])
        review = event.get('private_review')
        if review:
            # Keep the latest assessment of each rule. Later corrections can
            # change it in either direction without manufacturing a new source.
            attention['premise_reviews'] = [r for r in reviews if r['rule'] != review['rule']] + [review]
        basis = event['retention_basis']
        retained = attention.setdefault('focus_bases', {}).setdefault(event['id'], {})
        retained['archive'] = basis['archive']
        retained['purposes'] = sorted(set(retained.get('purposes', ())) | set(basis['purposes']))
        if basis['link'] and basis['link'] not in retained.setdefault('links', []):
            retained['links'].append(basis['link'])
        opportunity = perspective(state, items, history, event)
        if opportunity:
            attention['perspective'] = opportunity
        practice = attention.setdefault('practice', {})
        practice[event['id']] = [*practice.get(event['id'], ())[-2:], now]
        practice_cycles = attention.setdefault('practice_cycles', {})
        practice_cycles[event['id']] = [*practice_cycles.get(event['id'], ())[-2:], event.get('at_cycle')]
        history.append(event)
        del history[:-12]
    detail = dict(active_count=len(active), available_count=len(items), focus=event,
                  text=(('想起自己先前的一次内在活动。' if event.get('internal_experience_origin')
                         else '想起先前记录的')+'「'+event['quote']+'」')
                        if event else '当前可想起的记录发生了变化。')
    origins = {}
    if event:
        with kernel.db._get_connection() as conn:
            origins = dict(conn.execute("SELECT source,origin FROM reasoning_inbox WHERE session=? AND status='integrated'",
                                        (session,)))
        origins.update((claim['source_id'], claim['source_kind']) for claim in state.get('assertions', ())
                       if claim.get('source_kind') and claim.get('source_id') not in origins)
    inputs = []
    if event:
        sources = event['sources']
        quoted = event.get('quote_source')
        if quoted:
            inputs.append(dict(kind='recalled_memory', id=event['id'], source_id=quoted, quote=event['quote'],
                               source_kind=event.get('internal_experience_origin', origins.get(quoted, 'unclassified'))))
            if event.get('experience_sources'):
                inputs[-1]['source_refs'] = event['experience_sources']
        inputs.extend(dict(kind='related_memory_exposure', id=event['id'], source_id=source,
                           source_kind=origins.get(source, 'unclassified')) for source in sources[:6] if source != quoted)
    detail['operation_trace'] = dict(operation='quiet_memory_shifted', inputs=inputs,
        result=dict(status='memory_recalled' if event else 'accessibility_changed',
                    activity_origin='internal_recollection', expression_selected=False,
                    activated=[mid for mid in active if mid not in previously_active],
                    deactivated=[mid for mid in previously_active if mid not in active][:CAPACITY],
                    new_evidence=False))
    kernel.save(session, state, 'quiet_memory_shifted', detail)
    return {'handled':True, 'action':'quiet_memory_shifted', **detail, 'model_calls':0}
