"""Source-scoped views of earlier conversation experiences for recall."""
import json
import re

from psyche.associative_recall import associative_recall
from psyche.concept_reference import context_of, normalized
from psyche.social_recollection import social_associations


def scoped_recollection(kernel, session, source, *, include_after_source=False):
    return _scoped_view(kernel, session, source, include_after_source=include_after_source)[:3]


def _scoped_view(kernel, session, source, *, include_after_source=False):
    with kernel.db._get_connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='reasoning_inbox'").fetchone():
            return {}, None, None, {}
        origin = conn.execute("""SELECT world,speaker,received,rowid FROM reasoning_inbox
            WHERE session=? AND source=? AND origin='external'""", (session, source)).fetchone()
        if not origin or not origin[1]:
            return {}, None, None, {}
        world, speaker, when, rowid = origin
        cutoff = '' if include_after_source else ' AND (received,rowid)<(?,?)'
        params = (session, world, speaker, source) + (() if include_after_source else (when, rowid))
        receipts = {sid:(text, at) for sid, text, at in conn.execute("""SELECT source,text,received
            FROM reasoning_inbox WHERE session=? AND world=? AND speaker=? AND origin='external'
            AND source!=? AND status='integrated'""" + cutoff, params)}
    if not receipts:
        return {}, world, speaker, {}
    state = kernel.reasoning.state(session)
    view = scoped_memories(state, world, receipts, None if include_after_source else when)
    view['scope_time'] = when
    latest_receipt = max((at for _, at in receipts.values() if at is not None), default=when)
    view['scope_access_time'] = max(when, latest_receipt) if include_after_source else when
    return view, world, speaker, receipts


def scoped_memories(state, world, receipts, as_of):
    """Restrict both candidate memories and the relation paths used to reach them."""
    memories = {}
    for mid, memory in state.get('memories', {}).items():
        if memory.get('world') != world:
            continue
        sources = [sid for sid in memory.get('sources', ()) if sid in receipts]
        quote = memory.get('quote', '')
        quoted = memory.get('quote_source')
        if quoted not in sources:
            quoted = next((sid for sid in sources if quote and quote in receipts[sid][0]), None)
        if not quoted or not quote or quote not in receipts[quoted][0]:
            continue
        # Partial histories cannot reuse exposure weights from another speaker or
        # from observations after the question. Reconstruct actual exposures.
        traces = ([(at, w) for at, w in memory['traces'] if as_of is None or at <= as_of]
                  if len(sources) == len(memory['sources']) else
                  [(receipts[sid][1], 1.) for sid in sources if receipts[sid][1] is not None])
        memories[mid] = {**memory, 'traces': traces, 'sources': sources, 'quote_source': quoted,
                         'quoted_at': receipts[quoted][1]}
    return {**state, 'memories': memories}


_DIRECT_MATCHES = {'structured_term', 'lexical_candidate', 'adopted_designation', 'reported_attribute'}
_REFERENT_MATCHES = _DIRECT_MATCHES - {'structured_term'}
_TIME_RESTRICTION = re.compile(r'现在|此刻|今天|昨天|前天|明天|刚才|刚刚|去年|今年|上周|本周|上个月|这个月|\d{4}年')


def _candidates(kernel, session, need, query):
    state, world, speaker, receipts = _scoped_view(kernel, session, need['source_id'])
    if not state:
        return state, []
    from psyche.question_recall import utterance_period
    question = need.get('quote', '')
    days = (need.get('recall') or {}).get('days_ago')
    period = utterance_period(question, state['scope_time'], days)
    if period is None and (days is not None or _TIME_RESTRICTION.search(question)):
        return state, []
    eligible = {mid: mem for mid, mem in state['memories'].items()
                if period is None or (mem['quoted_at'] is not None and period[0] <= mem['quoted_at'] <= period[1])}
    hits = {h['memory_id']: h for h in associative_recall({**state, 'memories': eligible}, query=query,
                                                       world=world, now=state['scope_access_time'])}
    if not context_of(need):
        for item in social_associations(kernel, session, state, receipts, world, speaker, query):
            if item['memory_id'] not in eligible:
                continue
            hit = hits.setdefault(item['memory_id'], item)
            if hit is item:
                continue
            hit['score'] = max(hit['score'], item['score'])
            hit['source_refs'] = list(dict.fromkeys(hit['source_refs'] + item['source_refs']))
            hit['path'] += item['path']
            hit['matched_cues'] += item['matched_cues']
    return state, sorted(hits.values(), key=lambda hit: (-hit['score'], hit['memory_id']))


def _direct(hit):
    return any(cue['match'] in _DIRECT_MATCHES for cue in hit['matched_cues'])


def _reminder_wording(quote, direct):
    prefix = '我想到你先前说的' if direct else '这个线索让我联想到你先前说的'
    suffix = '' if quote.rstrip().endswith(('。', '？', '！', '.', '?', '!', '…')) else '。'
    return prefix + '「' + quote + '」' + suffix


def memory_reminders(kernel, session, need):
    """Recall candidates can be expressed as the subject's own association."""
    recall = need.get('recall') or {}
    if recall.get('participant') is not None or recall.get('view') in ('current', 'internal_history'):
        return []
    cues = [s.strip() for s in recall.get('terms', ()) if isinstance(s, str) and s.strip()]
    if not cues:
        return []
    state, hits = _candidates(kernel, session, need, ' '.join(cues))
    hits = [hit for hit in hits if hit.get('source_id') and not state['memories'][hit['memory_id']]['body']]
    direct, indirect = [], []
    for hit in hits:
        (direct if _direct(hit) else indirect).append(hit)
    visible = direct or indirect[:1]
    result = []
    seen = set()
    for hit in visible:
        source, quote = hit['source_id'], hit['quote']
        if source in seen:
            continue
        result.append(dict(source_id=source, quote=quote, text=_reminder_wording(quote, bool(direct)),
                           epistemic_status='kernel_association', evidence_refs=hit['source_refs'],
                           retrieval_match='associated_episode', recall_path=hit['path']))
        seen.add(source)
        if len(result) == 3:
            break
    if result and indirect:
        result[0]['indirect_candidates'] = [
            {k: hit[k] for k in ('source_id', 'memory_id', 'score', 'path', 'source_refs')} for hit in indirect[:5]
        ]
    return result


def possible_referents(kernel, need, subject):
    """Which remembered names resemble the unresolved subject of this question?"""
    recall = need.get('recall') or {}
    if (not subject or subject not in need.get('quote', '')
            or recall.get('participant') is not None or recall.get('view') in ('current', 'internal_history')):
        return []
    with kernel.db._get_connection() as conn:
        row = conn.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',
                           (need['source_id'],)).fetchone()
    if not row:
        return []
    state, hits = _candidates(kernel, row[0], need, subject)
    candidates = {}
    for hit in hits:
        memory = state['memories'][hit['memory_id']]
        if memory['body']:
            continue
        roles = state.get('atoms', {}).get(memory['head'], {}).get('roles', {}).values()
        for cue in hit['matched_cues']:
            label = cue['label']
            if (cue['match'] in _REFERENT_MATCHES and cue['term_id'] in roles
                    and label in hit['quote'] and label not in candidates):
                candidates[label] = dict(label=label, source_id=hit['source_id'], quote=hit['quote'],
                                         term_id=cue['term_id'], matched=cue['cue'],
                                         evidence_refs=hit['source_refs'], recall_path=hit['path'],
                                         epistemic_status='associated_referent_candidate')
    return list(candidates.values())[:3]


def internal_episodes(kernel, session, cutoff, *, speaker=None, world=None, inferences_only=False, review_activity=None):
    """Read acts that actually happened, independently of the proposition store."""
    with kernel.db._get_connection() as conn:
        receipts = conn.execute("""SELECT id,kind,detail_json,created_at FROM kernel_transitions
            WHERE session_id=? AND created_at<? AND (kind='grounded_inference_considered'
              OR (kind='private_study_advanced' AND
                  (?=0 OR json_extract(detail_json,'$.kind') IN ('private_why_hypothesis','private_why_revision')) AND
                  (?=0 OR json_extract(detail_json,'$.operation_trace.result.epistemic_status')='private_conjecture'))
              OR (kind='quiet_memory_shifted' AND json_type(detail_json,'$.focus')='object'
                  AND (?=0 OR json_type(detail_json,'$.focus.private_review')='object')))
            ORDER BY created_at DESC,rowid DESC""", (session, cutoff, bool(review_activity), inferences_only,
                                                       bool(inferences_only or review_activity))).fetchall()
        if not receipts:
            return
        origins = {source:(narrator, scope, at) for source,narrator,scope,at in conn.execute("""
            SELECT source,speaker,world,received FROM reasoning_inbox
            WHERE session=? AND status='integrated' AND origin='external'""", (session,))}
    prior_receipts = {}
    if review_activity:
        latest = {}
        for receipt, kind, raw, _ in reversed(receipts):
            if kind != 'private_study_advanced':
                continue
            decision = json.loads(raw).get('operation_trace', {}).get('result', {})
            key = decision.get('hypothesis_id')
            if key:
                prior = latest.get(key)
                if prior and prior[1] == decision.get('previous_status'):
                    prior_receipts[receipt] = prior[0]
                latest[key] = (receipt, decision.get('status'))
    seen = set()
    for receipt, kind, raw, at in receipts:
        detail = json.loads(raw)
        focus = detail.get('focus') or {}
        if focus.get('activity_origin') == 'internal_experience_recall':
            continue
        review = focus.get('private_review') or (detail if kind=='grounded_inference_considered' else {})
        if review:
            statuses = {'supported':'当时的条件和材料支持', 'conflict':'当时的材料有冲突，无法确认',
                        'missing_premise':'当时缺少前提，无法推出', 'single_source':'当时只有一份材料，未能独立核实'}
            if review.get('status') not in statuses or not review.get('conclusion'):
                continue
            text = '我当时检查过这个推断，'+statuses[review['status']]+'「'+review['conclusion']+'」。'
            refs = review.get('sources', ())
            trace = review.get('operation_trace', {})
            terms = [*trace.get('result', {}).get('rule_terms', ()), *review.get('terms', ())]
            term_ids = review.get('term_ids') or []
            scope, operation = review.get('world'), 'internal_inference'
            key = (operation, review.get('rule') or review.get('head'), review['status'], *sorted(refs))
        else:
            text = detail.get('text')
            trace = detail.get('operation_trace', {})
            terms = [detail['topic']] if detail.get('topic') else []
            term_ids = []
            refs = [detail.get('source'), *detail.get('sources', ()), *detail.get('related_sources', ()),
                    *focus.get('sources', ()), *(item.get('source_id') for item in trace.get('inputs', ()))]
            scope = focus.get('world') or detail.get('world')
            operation = ('internal_recollection' if focus else 'internal_hypothesis'
                         if trace.get('result', {}).get('epistemic_status') == 'private_conjecture' else 'internal_study')
            key = (operation, focus.get('id') or receipt, text)
        if review_activity:
            decision = trace.get('result', {})
            before = decision.get('before_status') if review else decision.get('previous_status')
            after = decision.get('status')
            if (not before or not after or (not review and detail.get('kind') != 'private_why_revision')
                    or (review_activity == 'revision' and before == after)):
                continue
            if operation == 'internal_hypothesis' and decision.get('hypothesis'):
                if receipt in prior_receipts:
                    refs.append(prior_receipts[receipt])
                assessment = decision.get('recall_assessment') or {}
                if assessment.get('compared_receipts'):
                    from psyche.experienced_reasons import thought_reason
                    reason, compared, _ = thought_reason(detail)
                    text = '我先前的想法是「' + decision['hypothesis'] + '」。' + reason
                    refs.extend(compared)
            key = (key, before, after)
        refs = list(dict.fromkeys(ref for ref in refs if ref))
        if not text or key in seen:
            continue
        external = [origins[ref] for ref in refs if ref in origins]
        if any(origin_at is None or origin_at > at or (speaker and narrator != speaker)
               or (world and source_world != world) for narrator,source_world,origin_at in external):
            continue
        seen.add(key)
        yield dict(source_id=receipt, evidence_refs=[receipt, *refs], experienced_at=at,
                   activity_origin=operation, text=text, terms=terms, term_ids=term_ids, world=scope,
                   activity_trace=trace, inference_status=review.get('status'))


def own_memory_reminders(kernel, need):
    recall = need.get('recall') or {}
    question = need.get('quote', '')
    cues = [normalized(term) for term in recall.get('terms', ())]
    if any(not cue or cue not in normalized(question) for cue in cues) or recall.get('participant') is not None:
        return []
    from psyche.kernel_recall import input_receipt
    with kernel.db._get_connection() as conn:
        source = input_receipt(conn, need['source_id'])
        if not source:
            return []
        session = source['session_id']
        origin = conn.execute("""SELECT speaker,world,received FROM reasoning_inbox
            WHERE session=? AND source=? AND origin='external'""", (session, need['source_id'])).fetchone()
    speaker, world, received = origin if origin else (None, None, None)
    if received is None:
        received = source['created_at']
    cutoff = min(received, source['created_at'])
    from psyche.question_recall import _question_references, utterance_period
    recent = re.search(r'刚才|刚刚', question)
    period = (cutoff-600., cutoff) if recent else utterance_period(question, cutoff, recall.get('days_ago'))
    if period is None and _TIME_RESTRICTION.search(question):
        return []
    bindings = [_question_references(kernel, session, need['source_id'], term)
                for term in recall.get('terms', ())]
    if any(not refs for refs in bindings):
        terms = kernel.reasoning.state(session).get('terms', {})
        bindings = [refs or {ref for ref,term in terms.items() if normalized(term['label'])==cue and
                             (not world or term.get('world')==world)} for cue,refs in zip(cues, bindings)]
    if any(len(refs)>1 for refs in bindings):
        return []
    result = []
    activity = recall.get('activity')
    review_activity = activity if activity in ('review', 'revision') else None
    # One witnessed review suffices unless the speaker asks for additional examples.
    limit = recall.get('limit', 1 if review_activity else 2)
    for item in internal_episodes(kernel, session, cutoff, speaker=speaker, world=world, review_activity=review_activity):
        if activity and not review_activity and item['activity_origin'] != 'internal_'+activity:
            continue
        if period and not period[0] <= item['experienced_at'] < period[1]:
            continue
        material = normalized(' '.join([item['text'], *item['terms']]))
        if all((bool(refs.intersection(item['term_ids'])) if refs and item['term_ids'] else cue in material)
               for cue,refs in zip(cues, bindings)):
            prefix = '' if review_activity or item['activity_origin']=='internal_inference' else '我记得先前的一次活动：'
            result.append({**item, 'text':prefix+item['text'],
                           'epistemic_status':'kernel_association', 'retrieval_match':'recorded_internal_experience'})
        if len(result) == limit:
            break
    return result
