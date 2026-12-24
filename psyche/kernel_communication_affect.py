"""Admit a received evaluation of an actual expression and appraise its effect."""

import json
import re
import time

from psyche import kernel_preferences
from psyche.predicate_concepts import ANSWER_FACETS


ANNOTATION_PROMPT = '''
当前说话人明确感谢、认可、纠正、否定接收者刚才表达的内容，或明确要求暂停、停止此话题时，
可填可选的 expression_outcome={kind:understood|appreciation|correction|rejection|boundary|neutral,quote:原句,unit:序号}。
说话人直接确认听懂或看懂接收者的上一条发言时用 understood。理解只关乎这次解释达到了交流目标。
用 appreciation 仅限直接感谢或认可这次交流。纠正前次表达的事实或理解用 correction；表示该表达不合适用 rejection。
说话人明确确认前次反复没有说清或答错的具体问题这次已说清或修正时，可在 appreciation 加 resolves_obstruction=true。
一般感谢、夸语气好听、换个话题或愿意继续谈时省略 resolves_obstruction。
只有明确要求停止或保持距离才是 boundary，并按原有规则保留边界的 relation 或 need。
明确说本次回应没有好坏或影响才用 neutral。话题继续、礼貌问候、引述、反语、不明指向或评价第三者时省略。
只有从已发言的 dialogue_context 确认可明确指向更早的表达时，才加 target_source_id。指向不明时省略整项。
可选 qualities 为所评价表达中明确提到的可体验性质，每项包含 label:原文出现的短标签、quote:该项评价的逐字原文、
evaluation:positive|negative|neutral。不要补词、把说话人的感受归给接收者、生成数值、动机、回复或行动。'''

_KINDS = {'understood', 'appreciation', 'correction', 'rejection', 'boundary', 'neutral'}
_GRATITUDE = re.compile(r'(?:谢谢(?:你|您)?|多谢(?:你|您)?|感谢(?:你|您)|thanks|thank you)[。！!.]*', re.I)
_UNDERSTOOD = r'我(?:现在|这次|已经|终于)?(?:听懂|看懂|读懂|明白|弄明白|懂)(?:你(?:刚才)?的意思)?(?:了|啦)'
_DIRECT_UNDERSTANDING = re.compile(
    r'(?:(?:刚才|这次|这回|现在)?你(?:把(?P<topic>[^，。！？；、：\"“”「」]{1,42}))?'
    r'(?:说|讲|解释|说明|回答)(?:得)?(?:很|更|完全)?(?:清楚|明白)(?:了|啦)?[，,。])?'
    rf'{_UNDERSTOOD}[。！!.]*')
_ATTRIBUTION_GAP = re.compile(r'没|并不|不是|如果|假如|假设|要是|听说|转述|据说|反话|玩笑')
FRUSTRATION_HALF_LIFE_SECONDS = 1800


def exact_gratitude(text):
    return bool(_GRATITUDE.fullmatch(text.strip()))


def understanding_topic(text):
    match = _DIRECT_UNDERSTANDING.fullmatch(text.strip())
    return (match['topic'] or '') if match and not _ATTRIBUTION_GAP.search(text) else None


def _matches_understood_topic(target, topic):
    topic = re.sub(r'^(?:你的|您自己的|你自己的|自己的)', '', topic).strip()
    if not topic or topic in ('这件事', '这个问题', '这件事情', '这段话', '刚才的意思', '你的意思', '刚才的问题'):
        return True
    metadata = json.loads(target['metadata_json'] or '{}') if 'metadata_json' in target.keys() else {}
    propositions = [p for meaning in metadata.get('selected_meanings', ()) for p in meaning.get('propositions', ())]
    facets = {p.get('predicate') for p in propositions}
    facets.update(role for p in propositions for role in p.get('roles', {}))
    if metadata.get('stance') == 'supported' and metadata.get('selected_meanings'):
        facets.add(metadata.get('attribute'))
    labels = {label for facet in facets for label in ANSWER_FACETS.get(facet, ())}
    return all(part and (part in labels or part in target['content'])
               for part in re.split(r'以及|和|跟|与', topic))


def native_understanding_packet(kernel, session, source, text, speaker):
    """Bind an unambiguous acknowledgment to the prior public response."""
    topic = understanding_topic(text)
    if topic is None:
        return None
    with kernel.db._get_connection() as conn:
        if speaker not in kernel.contact._web_speakers(conn, session):
            return None
        receipt = conn.execute('SELECT received FROM conversation_mail WHERE source=? AND material=?',
                               (source, text)).fetchone()
        if not receipt:
            return None
        target = _target(conn, session, source, receipt[0], True, None)
    if not target or target['speaker_id'] != speaker or not _matches_understood_topic(target, topic):
        return None
    from psyche.local_symbolization import language_units
    units = language_units(text)
    index = len(units) - 1
    return {'coverage': [{'unit': i, 'kind': 'statement'} for i in range(len(units))],
            'expression_outcome': {'kind': 'understood', 'quote': units[index].strip(), 'unit': index,
                                   'target_source_id': target['id']}}


def separate_understanding_from_praise(text, proposal):
    """Keep an answer-goal report out of the independent relationship pathway."""
    outcome = proposal.get('expression_outcome') or {}
    recognized = understanding_topic(text) is not None
    clarified = outcome.get('kind') in ('understood', 'appreciation') and (
        outcome['kind'] == 'understood' or re.search(_UNDERSTOOD, outcome.get('quote', '')))
    affect = proposal.get('relational_affect') or {}
    if (recognized or clarified) and affect.get('signal') == 'praise':
        proposal = {key: value for key, value in proposal.items() if key != 'relational_affect'}
    return proposal


def latest_appraised_feedback(state, person, *, received_before=float('inf'), bound_person=None):
    events = state.get('experienced_communication', {}).get('events', {})
    return max((record for record in events.values() if record['speaker'] == person and record['mood']
                and (bound_person is None or record.get('person') == bound_person)
                and record['observed_at'] <= received_before), key=lambda record: record['integrated_at'], default=None)


def relationship(state, peer, *, person=None, before=float('inf')):
    """Read learned affiliation and reserve for the currently bound partner."""
    projection = state.get('relational_affect', {})
    gesture = projection.get('people', {}).get(peer, {})
    latest = state.get('relational_affect_latest', {})
    owner = projection.get('owner', {})
    experiences = state.get('experienced_communication', {}).get('events', {})
    last_exchange = max((row for row in experiences.values() if row.get('speaker') == peer
                         and row['observed_at'] < before),
                        key=lambda row: row['observed_at'], default={})
    if latest.get('at', 0.) >= before:
        latest = {}
    person = person or owner.get('person') or (last_exchange.get('person')
        if last_exchange.get('observed_at', 0.) > latest.get('at', 0.) else latest.get('person'))
    encounters = [row for row in experiences.values() if peer and row.get('speaker') == peer
                  and (person is None or row.get('person') == person)
                  and row.get('observed_at', float('inf')) < before
                  and row.get('kind') in ('appreciation', 'rejection', 'boundary')]
    ordered = sorted(encounters, key=lambda row: (row['observed_at'], row['integrated_at'], row['source']))
    # Each actual expression can contribute at most one reading to the
    # relationship. A boundary remains a separate source of reserve.
    by_target = {row['target']: row for row in ordered if row['kind'] != 'boundary'}
    boundaries = {row['target']: row for row in ordered if row['kind'] == 'boundary'}
    accepted_sources = {row['source'] for row in (*by_target.values(), *boundaries.values())}
    approval = sum(row['kind'] == 'appreciation' for row in by_target.values())
    rejection = len(by_target) - approval
    development = .45 * (approval / (approval + 4.) - rejection / (rejection + 4.))
    if gesture.get('person', latest.get('person', person)) != person or gesture.get('updated_at', 0.) >= before:
        gesture = {}
    openness = gesture.get('disclosure_tendency', 0.)
    initial = owner.get('initial_closeness', 0.) if person and owner.get('person') == person else 0.
    baseline = gesture.get('relationship', initial)
    return {'owner': state.get('self_id'), 'person': person,
            'closeness': max(-1., min(1., baseline + .30 * openness + development)),
            'openness': openness, 'development': development,
            'reserve': .35 * len(boundaries) / (1. + len(boundaries)) + .25 * rejection / (2. + rejection),
            'gesture_source': latest.get('id') if latest.get('person') == person and latest.get('at', 0.) < before else None,
            'sources': [row['source'] for row in ordered if row['source'] in accepted_sources],
            'boundary_sources': [row['source'] for row in boundaries.values()]}


def relational_feeling(state, peer, bond, now):
    """Read the residual feeling of this particular relationship in real time."""
    from psyche.relational_affect import current_feeling

    gesture = state.get('relational_affect', {}).get('people', {}).get(peer, {})
    person = bond['person']
    if not person or not bond['gesture_source'] or 'updated_at' not in gesture:
        return {}
    return current_feeling({'people': {person: gesture}}, person, now) or {}


def frustration(state, person, now, *, bound_person=None, received_before=float('inf')):
    """Pressure from repeated observed obstruction of the same ongoing aim."""
    events = state.get('experienced_communication', {}).get('events', {})
    rows = sorted((row for row in events.values() if row.get('speaker') == person and row.get('answer_goal')
                   and row['observed_at'] <= min(now, received_before)
                   and row['kind'] in ('correction', 'appreciation', 'understood')
                   and (bound_person is None or row.get('person') == bound_person)),
                  key=lambda row: (row['observed_at'], row['integrated_at'], row['source']))
    by_goal = {}
    relieved = None
    for row in rows:
        target = by_goal.setdefault(row['answer_goal'], {})
        at = row['observed_at']
        last_at = max((past['observed_at'] for past in target.values()), default=at)
        if at - last_at > 4 * FRUSTRATION_HALF_LIFE_SECONDS:
            target.clear()
        if row['kind'] == 'correction':
            target.setdefault(row['target'], row)
        elif row.get('resolves_obstruction'):
            if len(target) >= 2:
                relieved = {
                    'source': row['source'], 'target': row['target'], 'at': at, 'goal': row['answer_goal'],
                    'resolved_sources': [past['source'] for past in target.values()],
                }
            target.clear()
    strongest = {'level': 0., 'goal': None, 'sources': [], 'resolved': relieved}
    for goal, attempts in by_goal.items():
        ordered = list(attempts.values())
        # Another obstruction renews pressure in proportion to the preceding
        # one still being recent. The resulting pressure also fades with time.
        level = min(1., sum(.22 * 2 ** (-(now - prior['observed_at']) / FRUSTRATION_HALF_LIFE_SECONDS)
                            for prior in ordered[:-1]))
        if level > strongest['level']:
            strongest.update(level=level, goal=goal, sources=[row['source'] for row in attempts.values()])
    return strongest


def bound_participant(kernel, session):
    if session is None:
        return None
    with kernel.db._get_connection() as conn:
        return kernel.relational_affect._participant(conn, session, None)


def approach(kernel, state, person, orientation, *, now=None, session=None):
    """Use live drives and settled affect to judge elective contact."""
    bond = relationship(state, person, person=bound_participant(kernel, session))
    latest = latest_appraised_feedback(state, person, bound_person=bond['person'])
    if latest and latest.get('person') != bond['person']:
        latest = None
    if not latest and not bond['gesture_source']:
        return None
    now = time.time() if now is None else now
    drives = kernel.orch.id_engine.state.drives
    mood = kernel.orch.situation_engine.store.load_affect_state(now)
    feeling = relational_feeling(state, person, bond, now)
    obstruction = frustration(state, person, now, bound_person=bond['person'])
    orientations = {r['value'] for r in orientation}
    affiliation = drives.eros_connection if 'connection' in orientations else 0.
    curiosity = drives.eros_curiosity if 'understanding' in orientations else 0.
    margin = affiliation * (1. + .4 * bond['closeness']) + .45 * curiosity + .50 * mood.valence
    margin -= mood.social_caution + bond['reserve']
    margin += .25 * feeling.get('pleasure', 0.) - .40 * feeling.get('discomfort', 0.)
    margin -= .50 * obstruction['level']
    return {'source': latest['source'] if latest else bond['gesture_source'],
            'affiliation': affiliation, 'curiosity': curiosity, 'relationship': bond, 'relational_feeling': feeling,
            'frustration': obstruction,
            'mood': mood.to_dict(), 'margin': margin, 'decision': 'approach' if margin > 0 else 'wait'}


def annotation(packet, units):
    outcome = packet.get('expression_outcome')
    if outcome is None:
        return None
    if (not isinstance(outcome, dict) or set(outcome) - {'kind', 'quote', 'unit', 'target_source_id', 'qualities', 'resolves_obstruction'}
            or not isinstance(outcome.get('kind'), str) or outcome['kind'] not in _KINDS or type(outcome.get('unit')) is not int
            or not 0 <= outcome['unit'] < len(units) or not isinstance(outcome.get('quote'), str)
            or not outcome['quote'].strip() or outcome['quote'] not in units[outcome['unit']]):
        raise ValueError('ungrounded_expression_outcome')
    if 'resolves_obstruction' in outcome and (outcome['resolves_obstruction'] is not True
            or outcome['kind'] != 'appreciation' or exact_gratitude(outcome['quote'])):
        raise ValueError('ungrounded_obstruction_resolution')
    target = outcome.get('target_source_id')
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise ValueError('invalid_expression_outcome_target')
    qualities = outcome.get('qualities', [])
    if (not isinstance(qualities, list) or len(qualities) > 5
            or any(not isinstance(item, dict) or set(item) != {'label', 'quote', 'evaluation'}
                   or not isinstance(item['label'], str) or not 0 < len(item['label'].strip()) <= 80
                   or not isinstance(item['quote'], str) or item['label'] not in item['quote']
                   or item['quote'] not in units[outcome['unit']]
                   or item['evaluation'] not in ('positive', 'negative', 'neutral') for item in qualities)):
        raise ValueError('ungrounded_expression_qualities')
    identities = {kernel_preferences.quality_id(item['label']) for item in qualities}
    if len(identities) != len(qualities):
        raise ValueError('ambiguous_expression_qualities')
    return outcome


def _target(conn, session, source, now, web, explicit):
    if web:
        match = ('AND (message_id=? OR json_extract(metadata_json,\'$.source_id\')=?)' if explicit else '')
        values = (session, now, explicit, explicit) if explicit else (session, now)
        target = conn.execute(f'''SELECT message_id AS id, timestamp AS at, content,metadata_json,
            json_extract(metadata_json,'$.source_id') AS basis, json_extract(metadata_json,'$.need_id') AS need_id,
            json_extract(metadata_json,'$.speaker_id') AS speaker_id
            FROM messages WHERE session_id=? AND role='assistant' AND timestamp<=? {match}
            ORDER BY timestamp DESC, seq DESC LIMIT 1''', values).fetchone()
        if target and not explicit:
            mail = conn.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_mail'").fetchone()
            if mail and conn.execute('''SELECT 1 FROM conversation_mail
                WHERE source!=? AND received>? AND received<=? LIMIT 1''',
                (source, target['at'], now)).fetchone():
                return None
    else:
        match = 'AND (outbound_id=? OR source_event_id=?)' if explicit else ''
        values = (session, now, explicit, explicit) if explicit else (session, now)
        target = conn.execute(f'''SELECT outbound_id AS id, updated_at AS at, content, source_event_id AS basis, NULL AS need_id
            FROM outbound_messages WHERE session_id=? AND status IN ('accepted','delivered')
            AND platform_id IS NOT NULL AND updated_at<=? {match}
            ORDER BY updated_at DESC, created_at DESC LIMIT 1''', values).fetchone()
    if target and not explicit and conn.execute('''SELECT 1 FROM kernel_inputs WHERE session_id=?
        AND source_id!=? AND origin='external' AND created_at>? AND created_at<=? LIMIT 1''',
        (session, source, target['at'], now)).fetchone():
        return None
    return target


def _answer_goal(state, target):
    from psyche.local_cognitive_kernel import key

    needs = [need for need in state.get('needs', ()) if need.get('mode') == 'answer'
             and not need.get('internal') and need.get('source_id') == target['basis']
             and need.get('quote') and (not target['need_id'] or need['id'] == target['need_id'])]
    if len(needs) != 1:
        return None
    need, = needs
    prompt = ' '.join(need['quote'].split()).strip('。！？.!?')
    return key([need['subject'], need['predicate'], prompt, need.get('expected')])


def observe(kernel, conn, session, state, source, fragment, proposal, *, native_dialogue=False, now):
    """Use one external receipt once, in the transaction recording its adoption."""
    from psyche.local_symbolization import language_units

    previous = state.get('experienced_communication', {}).get('events', {})
    if source in previous:
        return None
    material = conn.execute('''SELECT text,created_at FROM kernel_inputs
        WHERE session_id=? AND source_id=? AND origin='external' ''', (session, source)).fetchone()
    if not material or not material['created_at'] or fragment not in material['text']:
        return None
    try:
        report = annotation(proposal, language_units(fragment))
    except ValueError:
        return None
    if report is None and exact_gratitude(material['text']):
        report = {'kind': 'appreciation', 'quote': material['text'].strip()}
    if report is None:
        for need in proposal.get('needs', []):
            quote = need.get('quote')
            if not isinstance(quote, str) or not quote or quote not in fragment:
                continue
            repair = need.get('communication_feedback') or {}
            if repair.get('kind') in ('not_understood', 'off_topic'):
                report = {'kind': 'correction', 'quote': quote, 'target_source_id': repair.get('target_source_id')}
                break
            if need.get('predicate') == 'identity_beyond_name' and need.get('identity_context', {}).get('reply_message'):
                report = {'kind': 'correction', 'quote': quote,
                          'target_source_id': need['identity_context']['reply_message']}
                break
            if need.get('mode') == 'withdraw' and need.get('predicate') == 'conversation':
                report = {'kind': 'boundary', 'quote': quote}
                break
    if report is None:
        return None
    web = bool(native_dialogue and kernel.contact._web_speakers(conn, session))
    if web:
        turn = conn.execute('SELECT speaker_id FROM kernel_native_turns WHERE session_id=? AND source_id=?',
                            (session, source)).fetchone()
        if not turn or turn[0] not in kernel.contact._web_speakers(conn, session):
            return None
        mailbox = conn.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_mail'").fetchone()
        arrival = conn.execute('SELECT received FROM conversation_mail WHERE source=?', (source,)).fetchone() if mailbox else None
    else:
        arrival = conn.execute('''SELECT timestamp,content,
            CASE WHEN json_valid(raw_data_json) THEN json_extract(raw_data_json,'$._transport_origin') END AS transport
            FROM inbound_events WHERE event_id=?''', (source,)).fetchone()
        if not arrival or arrival['content'] != material['text'] or arrival['transport'] == 'simulated':
            return None
    observed_at = arrival[0] if arrival else material['created_at']
    person = kernel.relational_affect._participant(conn, session, source, report['quote'])
    if not person:
        return None
    understood = (report['kind'] == 'understood' or
                  report['kind'] == 'appreciation' and re.search(_UNDERSTOOD, report['quote']))
    target = _target(conn, session, source, observed_at, web, None if understood else report.get('target_source_id'))
    if not target:
        return None
    if understood:
        topic = understanding_topic(material['text'])
        explicit = report.get('target_source_id')
        if (topic is None or explicit and explicit not in (target['id'], target['basis'])
                or web and target['speaker_id'] != turn[0] or not _matches_understood_topic(target, topic)):
            return None
        report = {**report, 'kind': 'understood', 'qualities': []}
    if any(event['target'] == target['id'] and (
            not report.get('target_source_id') or
            (event['kind'], event['quote']) == (report['kind'], report['quote']))
           for event in previous.values()):
        return None
    # Avoid treating a real expression from before the current contact binding as
    # something that the current person received.
    binding = conn.execute('SELECT MAX(created_at) FROM session_bindings WHERE internal_session_id=? AND enabled=1',
                           (session,)).fetchone()[0]
    if binding and target['at'] < binding:
        return None

    quality_values = {'positive': 1., 'negative': -1., 'neutral': 0.}
    qualities = {kernel_preferences.quality_id(r['label']): {'label': r['label'], 'quote': r['quote'],
                 'value': quality_values[r['evaluation']]} for r in report.get('qualities', [])}
    kind = report['kind']
    if kind in ('boundary', 'neutral'):
        qualities = {}
    for quality in qualities.values():
        activation = kernel_preferences.observe_quality(state, quality['label'], quality['quote'], new_source=source)
        quality['concept'] = activation['concept'] if activation else None
        quality['activation'] = activation
    preference = kernel_preferences.appraise(None, state, (r['activation'] for r in qualities.values()))
    peer = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
    bond = relationship(state, peer, person=person, before=observed_at)
    closeness = bond['closeness']
    weight = 1 + .30 * closeness + .40 * preference['contribution']
    valence, arousal, caution, drives = {
        'understood': (.06, .015, 0., {'eros_curiosity': .04}),
        'appreciation': (.12, .055, -.055, {'eros_connection': .07, 'eros_curiosity': .02}),
        'correction': (-.055, .09, .025, {'eros_curiosity': .07}),
        'rejection': (-.13, .10, .095, {'eros_connection': -.055, 'thanatos_nirvana': .045}),
        'boundary': (0., .025, .085, {}),
        'neutral': (0., 0., 0., {}),
    }[kind]
    # A sourced direct boundary still belongs to the other person. Its scope and
    # veto are handled by the existing contact policy, independently of mood.
    deltas = tuple(weight * d for d in (valence, arousal, caution))
    drive_delta = {axis: weight * delta for axis, delta in drives.items()}
    home = kernel.continuity.home(session) if drive_delta else session
    store = kernel.orch.situation_engine.store
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    affect = store.apply_observed_event(conn, source_event_id='communication:' + source,
        owner_key=person, event_type='communication_' + kind, deltas=deltas, now_ts=now) if any(deltas) else None
    event = {'source': source, 'target': target['id'], 'observed_at': observed_at,
             'integrated_at': now, 'subject': state.get('self_id'), 'person': person, 'speaker': peer,
             'kind': kind, 'quote': report['quote'], 'expression': target['content'],
             'expression_source': target['basis'], 'qualities': qualities, 'preference': preference,
             'relationship_closeness': closeness, 'relationship_basis': bond,
             'mood': affect, 'drive_delta': drive_delta}
    if kind in ('correction', 'appreciation', 'understood'):
        event['answer_goal'] = _answer_goal(state, target)
    if report.get('resolves_obstruction'):
        event['resolves_obstruction'] = True
    if drive_delta:
        from psyche.experienced_drive import enqueue
        enqueue(conn, home, 'communication:' + source, observed_at, drive_delta)
    state.setdefault('experienced_communication', {}).setdefault('events', {})[source] = event
    event['revisions'] = kernel_preferences.learn(None, state, event)
    return event
