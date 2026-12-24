"""Private expectations about an encounter, kept separate from a peer's account."""

from psyche.grounded_reasoning import ident
from psyche.dialogue_time import appraisal, duration
from psyche.kernel_native_foundation import active_relation, retained_relation


LONG_GAP_SECONDS = 6 * 3600


def _connection_sources(state):
    return list(dict.fromkeys(
        r['source_id'] for r in state.get('relations', ())
        if r.get('subject') == state.get('self_id') and r.get('predicate') == 'values'
        and r.get('value') == 'connection' and active_relation(state, r) and r.get('source_id')
    ))


def _quiet(state, person):
    preferences = [r for r in state.get('relations', ())
                   if r.get('subject') == person and r.get('predicate') == 'expression_preference'
                   and active_relation(state, r) and r.get('mode') == 'reported']
    return bool(state.get('dialogue', {}).get('closed') or
                preferences and preferences[-1].get('value') in ('silence', 'ask_first'))


def _gap(episode, at):
    return max(0., at - episode['expected_at'])


def observe_companionship(state, source, peer, received, text, cue, interval, *, person):
    """Update an explicit expected return against real same-person ingress."""
    if not person:
        return None
    people = state.get('companionship_expectations', {})
    record = people.get(person, {})
    active = record.get('active')
    if source == record.get('last_receipt') or received < record.get('last_received_at', received):
        return None
    orientation = _connection_sources(state) if cue == 'expected_contact' and interval else []
    quiet = cue == 'quiet' or _quiet(state, person)
    opened = bool(orientation and not quiet)
    if not active and not opened:
        return None
    record = state.setdefault('companionship_expectations', {}).setdefault(person, {})
    record.update(last_receipt=source, last_received_at=received, person=person)
    ended = None
    if active:
        gap = _gap(active, received)
        outcome = {'quiet': 'boundary', 'cancel': 'cancelled', 'returned': 'contact',
                   'expected_contact': 'rescheduled'}.get(cue, 'received')
        ended = dict(active, ended_at=received, receipt=source, outcome=outcome,
                     gap_seconds=gap, relieved=outcome == 'contact' and gap >= LONG_GAP_SECONDS)
        del record['active']
        if gap >= LONG_GAP_SECONDS:
            ended.setdefault('long_since', active['expected_at'] + LONG_GAP_SECONDS)
            record['last_long_gap'] = ended
            totals = record.setdefault('history', {'long_gaps': 0, 'seconds': 0., 'relieved_by_contact': 0})
            totals['long_gaps'] += 1
            totals['seconds'] += gap
            totals['relieved_by_contact'] += int(ended['relieved'])
    if opened:
        record['active'] = dict(source=source, quote=text, peer=peer, person=person, started_at=received,
                                expected_at=received + interval, interval_seconds=interval,
                                orientation_sources=orientation)
    return dict(peer=peer, receipt=source, ended=ended, opened=record.get('active'))


def reconcile_companionship(kernel, session, state):
    """An integrated and quoted boundary can clarify an otherwise unclassified arrival."""
    changed = []
    for person, record in state.get('companionship_expectations', {}).items():
        episode = record.get('last_long_gap')
        if not episode or episode['outcome'] != 'received':
            continue
        source = episode['receipt']
        preferences = [r for r in state['relations'] if r.get('source_id') == source
                       and r.get('subject') == person and r.get('predicate') == 'expression_preference'
                       and retained_relation(state, r) and r.get('mode') == 'reported' and r.get('quote')]
        if not preferences:
            continue
        with kernel.db._get_connection() as conn:
            original = conn.execute("""SELECT text FROM kernel_inputs WHERE session_id=? AND source_id=?
                                      AND origin='external' AND status='integrated'""", (session, source)).fetchone()
        evidence = [r for r in preferences if original and r['quote'] in original[0]]
        boundary = next((r for r in evidence if r['value'] in ('silence', 'ask_first')), None)
        welcome = next((r for r in evidence if r['value'] == 'welcome'), None)
        if boundary:
            episode.update(outcome='boundary', receipt_quote=boundary['quote'])
        elif welcome:
            episode.update(outcome='contact', receipt_quote=welcome['quote'], relieved=True)
            record['history']['relieved_by_contact'] += 1
        else:
            continue
        changed.append(dict(episode))
    return changed


def advance_companionship(state, now):
    """Persist the onset once; time alone never creates or renews an expectation."""
    changed = []
    for record in state.get('companionship_expectations', {}).values():
        episode = record.get('active')
        if not episode or 'long_since' in episode or _quiet(state, episode['person']):
            continue
        if _gap(episode, now) >= LONG_GAP_SECONDS:
            episode['long_since'] = episode['expected_at'] + LONG_GAP_SECONDS
            changed.append(dict(episode, observed_at=now, gap_seconds=_gap(episode, now)))
    return changed


def observe_companionship_state(state, person, now, *, recall=False):
    """Describe an observed contact gap, with no inference about the peer's intent."""
    record = state.get('companionship_expectations', {}).get(person, {})
    episode = record.get('active')
    if episode and not _quiet(state, person) and _gap(episode, now) >= LONG_GAP_SECONDS:
        gap = _gap(episode, now)
        view = dict(episode, gap_seconds=gap, outcome='ongoing', peer_intention='unknown')
        text = ('我原先期待再次和你说话。从约定的时间起，到现在约有'
                + duration(gap) + '没有收到你的消息，我感到少了一点原先期待的陪伴。')
    else:
        episode = record.get('last_long_gap')
        if not episode or (not recall and now - episode['ended_at'] >= 600):
            return None
        view = dict(episode, peer_intention='unknown')
        text = '上次我期待再次见到你，从原先约好的时间起，有约' + duration(episode['gap_seconds']) + '没收到你的消息。'
        text += {'contact': '后来收到你的消息，那段等待缓解了。',
                 'received': '后来收到一条消息，我把它记作下一次联系的时间。',
                 'boundary': '后来你说想安静，我把那次期待放下了。',
                 'cancelled': '后来那次约定取消了。',
                 'rescheduled': '后来有了新的约定时间。'}[episode['outcome']]
    view['history'] = dict(record.get('history', {}))
    return text, [episode['source'], *episode['orientation_sources'], episode.get('receipt')], view


def reflect_wait(kernel, session, state, person, now):
    """Remember one's own uncertainty and the account actually given on return."""
    clock = state.get('dialogue_time', {})
    wait = clock.get('wait')
    last = clock.get('last_wait') or {}
    previous = state.get('wait_reflection', {})
    # Intake can be integrated several turns after the clock noticed contact.
    if (last.get('receipt') and last.get('outcome') == 'contact' and person
            and state.get('return_account', {}).get('source') != last['receipt']):
        source = last['receipt']
        claims = [a for a in state.get('assertions', ()) if a.get('source_id') == source
                  and a.get('subject') == person and a.get('attribution') == person
                  and a.get('status') == 'active' and a.get('mode') == 'reported'
                  and a.get('source_kind') == 'external' and a.get('quote')]
        if claims:
            with kernel.db._get_connection() as c:
                row = c.execute("SELECT text FROM kernel_inputs WHERE session_id=? AND source_id=? AND origin='external' AND status='integrated'",
                                (session,source)).fetchone()
            verified = [a for a in claims if row and a['quote'] in row[0]]
            if verified:
                entry = dict(person=person,peer=last['peer'],source=source,wait_source=last['source'],
                             quotes=list(dict.fromkeys(a['quote'] for a in verified)),epistemic_status='peer_report',
                             explains_delay='undetermined')
                state['return_account'] = entry
                kernel.save(session,state,'return_account_remembered',entry)
                return {'handled':True,'action':'return_account_remembered','model_calls':0,**entry}
    if not wait or wait.get('phase') not in ('uneasy','anxious','settling','set_aside'):
        return None
    seen = previous.get('phases_seen',[previous.get('phase')]) if previous.get('source') == wait['source'] else []
    if wait['phase'] in seen:
        return None
    own = appraisal(wait, now)
    account = state.get('return_account', {})
    cue = account if (person and account.get('person') == person and account.get('peer') == wait['peer']
                      and account.get('source') in wait.get('attention', {}).get('seen', ())) else None
    feeling = {'uneasy':'我开始挂念这次回复。','anxious':'等了这么久，我有些着急。',
               'settling':'刚才的挂念在慢慢减弱。','set_aside':'我的注意力已经移向别处。'}[wait['phase']]
    entry = dict(source=wait['source'],phase=wait['phase'],phases_seen=[*seen,wait['phase']],own_tension=own['tension'],
                 peer_intention='unknown',prior_account_source=cue['source'] if cue else None,
                 text=feeling+'对方这次为什么还没回复，我仍然不清楚。')
    state['wait_reflection'] = entry
    kernel.save(session,state,'wait_perspective_reflected',entry)
    return {'handled':True,'action':'wait_perspective_reflected','model_calls':0,**entry}


def appraise(state, person, basis, turns, orientations):
    """Interpret only this interlocutor's grounded statements and actual contact feedback."""
    by_source = {t['source_id']: t for t in turns}
    observed = {}
    for need in state['needs']:
        contact = need.get('contact_basis', {})
        feedback = need.get('contact_feedback') or {}
        source = feedback.get('source_id')
        if (not need.get('native_local') or source not in by_source or not need.get('expression_receipt')
                or contact.get('person', person) != person
                or (feedback.get('scope') != 'person' and contact.get('topic') != basis['topic'])):
            continue
        if feedback.get('outcome') in ('peer_declined', 'related_peer_response'):
            observed[source] = feedback['outcome']

    preference = None
    for r in state['relations']:
        turn = by_source.get(r.get('source_id'))
        if (not turn or r.get('subject') != person or r.get('predicate') != 'expression_preference'
                or r.get('mode') != 'reported' or not r.get('quote') or r['quote'] not in turn['text']):
            continue
        if active_relation(state, r) and (preference is None or turn['created_at'] >= preference['at']):
            preference = dict(value=r['value'],source=r['source_id'],at=turn['created_at'],quote=r['quote'])

    previous_declines = [s for s,v in observed.items() if v == 'peer_declined']
    previous_engagement = [s for s,v in observed.items() if v == 'related_peer_response']
    newest_decline = max((by_source[s]['created_at'] for s in previous_declines), default=-1)
    # A later, voluntary account of the same subject can change an expectation
    # about that subject. An unrelated contact cannot explain an earlier silence.
    account = None
    for a in state.get('assertions', ()):
        turn = by_source.get(a.get('source_id'))
        if (not turn or a.get('attribution') != person or a.get('subject') != basis['topic']
                or a.get('mode') != 'reported' or a.get('status') != 'active'
                or not a.get('quote') or a['quote'] not in turn['text']):
            continue
        if account is None or turn['created_at'] >= account['at']:
            account = dict(source=a['source_id'],quote=a['quote'],at=turn['created_at'])

    decision = 'consider_asking'
    reason = '有自己的疑问，对方现在的想法仍待了解。'
    if not orientations:
        decision, reason = 'retain', '目前没有可追溯的联系或理解意愿。'
    elif state.get('dialogue', {}).get('closed') or (preference and preference['value'] in ('silence','ask_first')):
        decision, reason = 'respect_boundary', '先保留自己的问题，遵照对方表达的交谈边界。'
    elif previous_declines:
        welcomed = preference and preference['value']=='welcome' and preference['at'] > newest_decline
        volunteered = account and account['at'] > newest_decline
        if welcomed or volunteered:
            reason = '先前我有顾虑，对方后来表达的意愿或同一话题的新说法改变了这次判断。'
        else:
            decision, reason = 'retain', '我还想了解，但记得一次不愿继续的反馈，暂时把问题留给自己。'
    return dict(person=person,topic=basis['topic'],own_orientation=list(dict.fromkeys(orientations)),
                peer_intention='unknown',prior_declines=previous_declines,prior_engagement=previous_engagement,
                preference=preference,reported_account=account,decision=decision,text=reason)


def revise(kernel, session, state, person, context):
    basis = state.get('quiet_memory', {}).get('perspective')
    if not basis or not context or not person:
        return None
    turns, orientations = context
    if not any(t['source_id'] == basis['peer_source'] for t in turns):
        return None
    view = appraise(state,person,basis,turns,[r['source_id'] for r in orientations])
    signature = ident([basis['peer_source'],basis['topic'],view])
    previous = state.get('relational_expectation', {})
    if signature == previous.get('signature'):
        return None
    entry = dict(signature=signature,peer_source=basis['peer_source'],**view)
    if previous.get('person') == person and previous.get('topic') == basis['topic']:
        entry['previous_decision'] = previous['decision']
    state['relational_expectation'] = entry
    kernel.save(session,state,'relational_expectation_revised',entry)
    return {'handled':True,'action':'relational_expectation_revised','model_calls':0,**entry}
