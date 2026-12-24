"""Recognize analogous experiences with separate ownership and provenance."""
from collections import defaultdict
import re
from psyche.kernel_native_foundation import present as native_foundation_present, self_description
import time
from psyche import kernel_communication_affect, kernel_preferences, object_preference
from psyche.local_cognitive_kernel import key


PERSPECTIVE_PROMPT = '''
说话人明确陈述自己的实际处境时，可以用 interlocutor / situated_observation，value 为其实际处境；逐字出现的具体事件对象用 object_refs 指向独立实体；
明确说明在同一处境自己想要的结果时，用 interlocutor / preferred_outcome，object_refs 包含该结果对应概念 ID；
明确纠正接收者之前对某个事件的核对、没有逐字引用原问句时，用 interlocutor / perspective_correction_reference。
附 perspective_reference={"object":"当前原文中逐字出现的事件对象","event":"当前原文中逐字出现的事件属性","stance":"deny|uncertain"}。
对象和事件属性必须不同且都具体。实际否认用 deny，对自己指的哪件事说不准用 uncertain。不要猜过去的事件 ID。
说话人描述一只动物或一个非人对象的实际处境、属性或关系时，也可用 situated_observation，subject 为对象 ID，
不能用 interlocutor 冒充该对象，也不能补写它的心理或目标。具体对象用已有引用或明确的个体 ID。
可加 analogy_aspect，逐字摘取其属性、关系或遭遇，保留直接否定在同一短语内，不用对象名称代替性质。说话人明确更正或撤回自己先前关于该对象同一处境的叙述时，
对同一对象和 condition 用 declines_interpretation。value 保留原话明确报告的内容及否定，不能引用无关旧事。
这些断言都需要可辨识处境的 condition、逐字 quote 和 mode=reported。'''

PERSPECTIVE_PROMPT += '''
以下入口约定补充语义拆分。涉及自己经历的交流处境及对接收者解读的纠正，必须保留下列断言，即使还产生细分属性。
「我对工牌的第三次书面说明没有说清。」：
entities 须有“工牌”这个事件对象（related_symbols 有唯一同指对象时复用 ID），不要把说明本身替代对象。
assertions 至少有 {"subject":"interlocutor","predicate":"situated_observation","mode":"reported","unit":0,
"quote":"我对工牌的第三次书面说明没有说清。","value":"我对工牌的第三次书面说明没有说清。",
"context":{"condition":"第三次书面说明"},"object_refs":["工牌的实体ID"]}。
「工牌的书面说明，你理解错了。」是纠正一次理解，须额外有
{"subject":"interlocutor","predicate":"perspective_correction_reference","mode":"reported","unit":0,
"quote":"工牌的书面说明，你理解错了。","value":"工牌的书面说明，你理解错了。",
"perspective_reference":{"object":"工牌","event":"书面说明","stance":"deny"}}。
「工牌的书面说明，我不确定指的是哪一次。」同样保留 perspective_correction_reference，stance 改为 uncertain，
quote 和 value 保留本句。陈述自己不确定时 coverage=statement，具体澄清由内核决定。不添加旧事件、旧发言或推断。'''


_DENIAL = r'(?:我不是这个意思|不是这个意思|你理解错了|你想岔了|不是你想的那样)[。！!.]*'
_DIRECT_DENIAL = re.compile(_DENIAL)
_QUOTED_DENIAL = re.compile(
    r'(?:上次|之前|先前|刚才)?你(?:上次|之前|先前|刚才)?(?:问|说|提到)(?:的)?[：:]?'
    r'(?:「(?P<corner>[^」\r\n]{8,180})」|“(?P<curly>[^”\r\n]{8,180})”)'
    r'[，,、：:\s]*' + _DENIAL
)


def grounded_preference_packet(state, text, graph, handled):
    """Retain a literal object-quality report already interpreted by the reasoner."""
    if not native_foundation_present(state):
        return None
    entities, assertions = {}, []
    for uid, unit in graph['units'].items():
        if (uid not in handled or unit['act'] != 'tell' or unit['form'] != 'state' or unit['mode'] != 'plain'
                or unit['polarity'] != 'positive' or unit['links'] or len(unit['roles']) != 1):
            continue
        role, obj = next(iter(unit['roles'].items()))
        pred = unit['predicate']
        if (role not in ('agent', 'patient', 'experiencer') or graph['nodes'].get(obj) != 'object'
                or obj == pred or obj not in graph['spans'] or pred not in graph['spans']):
            continue
        quote = text[slice(*graph['spans'][uid])]
        name = text[slice(*graph['spans'][obj])]
        aspect = text[slice(*graph['spans'][pred])]
        if len(aspect) < 2 or not name or name == aspect or name not in quote:
            continue
        quality = kernel_preferences.observe_quality(state, aspect, quote)
        if not quality or quality['concept'] not in kernel_preferences.tendencies(state):
            continue
        entities.setdefault(obj, dict(id=obj, kind='concept', referent_kind='individual', name=name))
        assertions.append(dict(subject=obj, predicate='situated_observation', value=quote, quote=quote,
                               state_scope='event', mode='reported', analogy_aspect=aspect,
                               context={'condition': aspect}))
    return dict(entities=list(entities.values()), assertions=assertions) if assertions else None


def needs_perspective_translation(text, graph, *, excluded=()):
    """A first-person report can be embedded in a compound graph node."""
    return any(uid not in excluded and unit['act'] == 'tell' and unit['mode'] == 'plain'
               and re.match(r'我(?:的|对|这次|上次|刚才|当时)', text[slice(*graph['spans'][uid])].lstrip())
               for uid, unit in graph['units'].items())


def native_denial_packet(kernel, session, source, text, speaker):
    """Resolve a bare adjacent denial or a unique quotation of an actual check."""
    quote = text.strip()
    cited = _QUOTED_DENIAL.fullmatch(quote)
    if not cited and not _DIRECT_DENIAL.fullmatch(quote):
        return None
    state = kernel.state(session)
    with kernel.db._get_connection() as conn:
        if speaker not in kernel.contact._web_speakers(conn, session):
            return None
        current = conn.execute("SELECT received FROM conversation_mail WHERE source=? AND material=?",
                               (source, text)).fetchone()
        if not current:
            return None
        binding_start = conn.execute('''SELECT MAX(created_at) FROM session_bindings
            WHERE enabled=1 AND internal_session_id=?''', (session,)).fetchone()[0] or 0.
        if cited:
            anchor = cited['corner'] or cited['curly']
            matches = conn.execute("""SELECT message_id,json_extract(metadata_json,'$.need_id') need
                FROM messages WHERE session_id=? AND role='assistant' AND timestamp BETWEEN ? AND ?
                AND json_extract(metadata_json,'$.speaker_id')=?
                AND json_extract(metadata_json,'$.attribute')='interpretation_check'
                AND instr(content,?)>0 ORDER BY seq DESC LIMIT 2""",
                (session, binding_start, current['received'], speaker, anchor)).fetchall()
            last = matches[0] if len(matches) == 1 else None
        else:
            last = conn.execute("""SELECT message_id,timestamp,json_extract(metadata_json,'$.need_id') need,
                json_extract(metadata_json,'$.speaker_id') speaker,json_extract(metadata_json,'$.attribute') attribute
                FROM messages WHERE session_id=? AND role='assistant' AND timestamp BETWEEN ? AND ?
                ORDER BY seq DESC LIMIT 1""", (session, binding_start, current['received'])).fetchone()
            if not last or last['speaker'] != speaker or last['attribute'] != 'interpretation_check':
                return None
            if conn.execute("SELECT 1 FROM conversation_mail WHERE received>? AND received<? LIMIT 1",
                            (last['timestamp'], current['received'])).fetchone():
                return None
        if not last:
            return None
    need = next((row for row in state['needs'] if row['id'] == last['need']
                 and row.get('expression_receipt', {}).get('message_id') == last['message_id']), {})
    episode = state.get('perspective_encounters', {}).get(need.get('perspective_episode'), {})
    person = state['entities'].get(episode.get('person'), {})
    if person.get('role') != 'interlocutor' or episode.get('decision') != 'verify':
        return None
    return {'entities': [{'id': 'interlocutor', 'kind': 'person', 'role': 'interlocutor', 'name': person['name']}],
            'assertions': [{'subject': 'interlocutor', 'predicate': 'declines_interpretation',
                            'quote': quote, 'value': quote, 'unit': 0, 'mode': 'reported',
                            'context': episode['context'], 'perspective_reply': last['message_id']}],
            'coverage': [{'kind': 'statement', 'unit': 0}]}


def bind_natural_denials(kernel, session, source, text, speaker, proposal):
    """Resolve source-local role cues against independently stored check receipts."""
    references = [row for row in proposal.get('assertions', ()) if row.get('predicate') == 'perspective_correction_reference']
    if not references:
        return proposal
    from psyche.concept_reference import ConceptReference

    state = kernel.state(session)
    with kernel.db._get_connection() as conn:
        if speaker not in kernel.contact._web_speakers(conn, session):
            return proposal
        incoming = conn.execute('SELECT received FROM conversation_mail WHERE source=? AND material=?',
                                (source, text)).fetchone()
        if not incoming:
            return proposal
        binding = conn.execute('SELECT MAX(created_at) FROM session_bindings WHERE internal_session_id=? AND enabled=1',
                               (session,)).fetchone()[0] or 0.
        expressions = {row['message_id']:row['need'] for row in conn.execute("""SELECT message_id,
            json_extract(metadata_json,'$.need_id') need FROM messages WHERE session_id=? AND role='assistant'
            AND timestamp BETWEEN ? AND ? AND json_extract(metadata_json,'$.speaker_id')=?
            AND json_extract(metadata_json,'$.attribute')='interpretation_check'""",
            (session, binding, incoming['received'], speaker))}
    episodes = state.get('perspective_encounters', {})
    claims = [a for a in state.get('assertions', ()) if a['predicate'] == 'situated_observation'
              and a.get('status') == 'active' and a.get('mode') == 'reported' and a.get('source_kind') == 'external']
    assertions = [row for row in proposal['assertions'] if row not in references]
    needs, entities = list(proposal.get('needs', ())), list(proposal.get('entities', ()))
    for row in references:
        refs = row['perspective_reference']
        noun, event = refs['object'], refs['event']
        targets = {eid for eid, entity in state['entities'].items()
                   if not entity.get('role') and not entity.get('context', {}).get('world')
                   and noun in ConceptReference.forms(entity)}
        candidates = []
        uncertain = re.search(r'不确定|说不准|记不清|如果|假如|假设', row['quote'])
        if refs['stance'] == 'deny' and not uncertain and len(targets) == 1:
            target, = targets
            for need in state['needs']:
                message = need.get('expression_receipt', {}).get('message_id')
                if not message or expressions.get(message) != need['id']:
                    continue
                episode = episodes.get(need.get('perspective_episode'), {})
                if episode.get('decision') != 'verify':
                    continue
                person = episode.get('person')
                if state['entities'].get(person, {}).get('role') != 'interlocutor':
                    continue
                if any(a['subject'] == person and a['attribution'] == person and a['source_id'] in episode['cues']
                       and a.get('context') == episode['context'] and target in a.get('object_refs', ())
                       and event in a['quote'] for a in claims):
                    candidates.append((message, episode))
        if len(candidates) == 1:
            message, episode = candidates[0]
            assertions.append({**row, 'predicate': 'declines_interpretation', 'context': episode['context'],
                               'perspective_reply': message})
        else:
            if not any(entity['id'] == 'self' for entity in entities):
                entities.append({'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'})
            question = '你指的是我哪一次核对？'
            needs.append({'subject': 'self', 'predicate': 'reference_clarification', 'mode': 'clarify',
                          'quote': row['quote'], 'expected': 'ambiguous_perspective_reference',
                          'selected_question': question, 'unit': row['unit'], 'perspective_reference': refs})
    result = {**proposal, 'assertions': assertions, 'needs': needs, 'entities': entities}
    # The generic affect packet targets the last expression by default. This
    # correction instead concerns the checked historical reference or none.
    result.pop('expression_outcome', None)
    return result


def fragments(text):
    return {s[i:i+2] for s in re.findall(r'[\w\u3400-\u9fff]+', text.casefold()) for i in range(len(s)-1)}


def own_resonance(state, observation, card=None, *, object_aspect=None, corrections=None):
    """Find analogous first-hand experiences without assigning them to the peer."""
    when = observation.get('experienced_at')
    if when is None:
        return {'owner': state.get('self_id'), 'peer': observation['subject'],
                'links': [], 'identifications': [], 'strength': 0., 'peer_state': 'unknown'}
    person = observation['subject']
    cue = fragments(observation['quote'])
    condition = object_aspect or observation.get('context', {}).get('condition', '')
    history = state.get('experienced_communication', {}).get('events', {})
    if corrections is None:
        corrections = state.get('empathic_corrections', {}).get(person, {})
    identifications = []
    if condition and condition in observation['quote']:
        activation = kernel_preferences.observe_quality(state, condition, observation['quote'])
        matches = kernel_preferences.appraise(card, state, [activation])['reasons']
        for trait in matches:
            identity = 'preference:' + trait['concept']
            legacy_id = 'preference:' + kernel_preferences.quality_id(trait['label'])
            refs = corrections.get(identity, corrections.get(legacy_id, ()))
            strength = .45 * abs(trait['weight']) * (.4 if refs else 1.)
            identifications.append({'basis': identity, 'preference': trait, 'strength': strength,
                                    'peer_source': observation['source_id'], 'correction_sources': list(refs)})
    if len(condition) >= 2 and condition in observation['quote']:
        configured = self_description(state)
        descriptions = ([{**configured, 'quote': configured['value']}] if configured else []) if native_foundation_present(state) else [
            row for row in state.get('relations', ()) if row.get('subject') == state.get('self_id')
            and row.get('predicate') == 'self_description' and row.get('source') == 'personality_card'
            and row.get('status') == 'active']
        for description in descriptions:
            if condition not in description.get('quote', ''):
                continue
            identity = 'self_description:' + description['source_id']
            refs = corrections.get(identity, ())
            identifications.append({'basis': identity, 'self_description_source': description['source_id'],
                                    'self_quote': description['quote'], 'strength': .25 if not refs else .10,
                                    'peer_source': observation['source_id'], 'correction_sources': list(refs)})
    links = []
    for event in history.values():
        if event['observed_at'] >= when or event['subject'] != state.get('self_id') or not event['mood']:
            continue
        terms = fragments(event['quote'] + ' ' + event['expression'])
        overlap = cue & terms
        same_condition = len(condition) > 1 and condition in event['expression']
        if object_aspect:
            same_condition = same_condition or object_aspect in event['quote']
            if not same_condition:
                continue
        similarity = len(overlap) / max(1, len(cue | terms))
        if not same_condition and (len(overlap) < 2 or similarity < .12):
            continue
        prior_corrections = corrections.get(event['source'], ())
        weight = max(similarity, .40 if same_condition else 0.) * (.4 if prior_corrections else 1.)
        before = event['mood']['before']['valence']
        after = event['mood']['after']['valence']
        links.append({'self_receipt': event['source'], 'self_expression': event['target'],
                      'peer_source': observation['source_id'], 'similarity': similarity,
                      'weight': weight, 'own_valence_change': after - before,
                      'correction_sources': list(prior_corrections)})
    links.sort(key=lambda link: (-link['weight'], link['self_receipt']))
    strength = max([0., *(item['strength'] for item in identifications),
                    *(link['weight'] * min(1., abs(link['own_valence_change']) * 7.) for link in links)])
    return {'owner': state.get('self_id'), 'peer': person, 'links': links[:4], 'strength': strength,
            'identifications': identifications, 'peer_state': 'unknown', 'status': 'provisional'}


def _object_report(state, row):
    subject = state.get('entities', {}).get(row['subject'], {})
    narrator = state.get('entities', {}).get(row.get('attribution'), {})
    return (subject.get('kind') in ('concept', 'file', 'web') and not subject.get('role')
            and not subject.get('reference_candidates') and narrator.get('role') == 'interlocutor'
            and not row.get('context', {}).get('world') and not subject.get('context', {}).get('world'))


def _object_aspect(state, row):
    aspect = row.get('analogy_aspect', row['context']['condition'])
    subject = state['entities'][row['subject']]
    names = {subject['name'], *(name['text'] for name in subject.get('designations', ()))}
    if not isinstance(aspect, str) or not 2 <= len(aspect) <= 80 or aspect not in row['quote'] or aspect in names:
        return None
    return aspect


def _description_response(state, row, aspect, card):
    """Give a sourced description a first-person evaluation of its own."""
    if not aspect:
        return None
    activation = kernel_preferences.observe_quality(state, aspect, row['quote'])
    appraisal = kernel_preferences.appraise(card, state, [activation])
    if not appraisal['reasons']:
        return None
    owner = state.get('self_id') or 'object_' + key(['self', 'self'])
    subject, source = row['subject'], row['source_id']
    anchor = 'described_aspect_' + key([owner, row['id']])
    weight = .55 * appraisal['contribution']
    object_preference.record_experience(
        state, anchor, source, pleasure=max(0., weight), discomfort=max(0., -weight),
        source_id=source, required_sources=[appraisal['reasons'][0]['relation']],
        context={'kind': 'description_response', 'owner': owner, 'subject': subject,
            'narrator': row['attribution'], 'aspect': aspect, 'quote': row['quote'], 'tendency': appraisal['reasons'][0]})
    object_preference.associate(state, subject, anchor, source)
    return {'anchor': anchor, 'source': source, 'weight': weight}


def _reconcile_objects(state, reports, card):
    """Compare a third-person report with self-owned evidence for private attention."""
    if not reports:
        return
    episodes = state.setdefault('perspective_encounters', {})
    # A correction and replacement in one report keep both statements.
    for row in sorted(reports, key=lambda item: item['predicate'] != 'declines_interpretation'):
        subject, narrator, context = row['subject'], row['attribution'], row['context']
        eid = key(['nonhuman', narrator, subject, context])
        episode = episodes.get(eid)
        if episode is None and row['predicate'] == 'declines_interpretation':
            continue
        if episode is None:
            episode = episodes[eid] = {'branch': 'nonhuman', 'subject': subject, 'narrator': narrator,
                'context': context, 'reports': {}, 'cues': [], 'appraisal': weigh([]), 'corrections': {}}
        if row['id'] in episode['reports']:
            continue
        source = row['source_id']
        report = {'source': source, 'claim_id': row['id'], 'quote': row['quote'], 'at': row['experienced_at'],
                  'predicate': row['predicate'], 'narrator': narrator, 'subject': subject}
        episode['reports'][row['id']] = report
        episode['cues'] = list(dict.fromkeys([*episode['cues'], source]))
        if (episode.get('active_report') or {}).get('at', float('-inf')) > report['at']:
            continue
        if row['predicate'] == 'declines_interpretation':
            for response in episode.get('description_responses', ()):
                if response['source'] != source:
                    object_preference.revoke_association(
                        state, subject, response['anchor'], response['source'], revocation_id=source)
            resonance = episode.get('resonance', {})
            grounds = [item['self_receipt'] for item in resonance.get('links', ())]
            grounds.extend(item['basis'] for item in resonance.get('identifications', ()))
            for ground in grounds:
                refs = episode['corrections'].setdefault(ground, [])
                if source not in refs:
                    refs.append(source)
            episode.update(decision='withdrawn_private', correction=report, cue=source, active_report=report)
            if resonance:
                resonance.update(status='withdrawn', correction_source=source)
            continue
        aspect = _object_aspect(state, row)
        response = _description_response(state, row, aspect, card)
        if response:
            episode.setdefault('description_responses', []).append(response)
        resonance = (own_resonance(state, row, card, object_aspect=aspect, corrections=episode['corrections'])
                     if aspect else {'links': [], 'identifications': [], 'strength': 0.})
        resonance.pop('peer', None)
        resonance.pop('peer_state', None)
        for basis in [*resonance['links'], *resonance['identifications']]:
            basis['reported_source'] = basis.pop('peer_source')
        resonance.update(owner=state.get('self_id'), subject=subject, narrator=narrator, aspect=aspect,
                         object_state='unknown', status='private_provisional')
        report.update(aspect=aspect, resonance=resonance,
                      quality_activation=kernel_preferences.observe_quality(state, aspect, row['quote']) if aspect else None)
        episode.update(decision='retain_private', cue=source, active_report=report, resonance=resonance)

    # Rank only private understandings. A narrative alone does not open an
    # expression, and cannot borrow a person's contact permission.
    candidates = {}
    for eid, episode in episodes.items():
        if episode.get('decision') != 'retain_private':
            continue
        response = object_preference.appraise(state, episode['subject'])
        # Attraction invites further attention. Dislike can leave a memory
        # while reducing willingness to dwell on that object.
        weight = max(0., episode['resonance']['strength'] + .5 * response['value'])
        if weight:
            candidates[eid] = weight
    selected = max(candidates, key=candidates.get, default=None)
    state['object_perspective_attention'] = {'selected': selected, 'candidates': candidates,
                                             'operation': 'compare_with_own_experience'}

    private_claims = {row['id'] for row in reports}
    for need in state['needs']:
        if (need.get('mode') == 'attention' and need.get('predicate') == 'conversation_turn'
                and need.get('status') == 'open' and need.get('claim_ids')
                and set(need['claim_ids']).issubset(private_claims)):
            need.update(status='satisfied', phase='retained_private_object_perspective')


def linked_accounts(kernel, session):
    from psyche.contact_policy import get_contact_policy
    get_contact_policy(kernel.db)
    with kernel.db._get_connection() as conn:
        return conn.execute("""
            SELECT peer.internal_session_id, link.source, here.binding_key, peer.binding_key
            FROM session_bindings AS here
            JOIN identity_links AS link ON link.owner_key = here.binding_key
            JOIN session_bindings AS peer ON peer.binding_key = link.linked_key
            WHERE here.internal_session_id = ? AND here.enabled = 1 AND peer.enabled = 1
              AND peer.internal_session_id != here.internal_session_id
        """, (session,)).fetchall()


def linked_experiences(kernel, session, person):
    """Only a recorded link between two enabled private account bindings admits a peer's episodes."""
    if person != 'object_' + key([session, 'interlocutor']):
        return [], {}
    assertions, names = [], {}
    for remote, source, here, there in linked_accounts(kernel, session):
        history = kernel.state(remote)
        speaker = 'object_' + key([remote, 'interlocutor'])
        for row in history.get('assertions', []):
            if (row['subject'] != speaker or row.get('attribution') != speaker
                    or row.get('source_kind') != 'external' or row.get('mode') != 'reported'
                    or row['predicate'] not in ('situated_observation', 'preferred_outcome')):
                continue
            assertions.append({**row, 'subject': person, 'attribution': person,
                               'identity_link': [here, there, source], 'original_subject': speaker})
            for target in row.get('object_refs', []):
                if target in history['entities']:
                    names[target] = history['entities'][target]['name']
    return assertions, names


def contact_open(kernel, session, state, need):
    if (state.get('dialogue', {}).get('closed') or
            kernel.social.preference(state, need['subject']) in ('silence', 'ask_first')):
        return False
    episode = state.get('perspective_encounters', {}).get(need.get('perspective_episode'), {})
    evidence = episode.get('appraisal', {}).get('evidence', [])
    required = {tuple(link['identity_link']) for link in evidence if link.get('identity_link')}
    if required:
        available = {(here, there, source) for _, source, here, there in linked_accounts(kernel, session)}
        if not required.issubset(available):
            return False
    return True


def weigh(links):
    support = defaultdict(float)
    for link in links:
        support[link['target']] += link['weight']
    total = .35 + sum(support.values())
    return {'scores': {g: support[g]/total for g in sorted(support, key=lambda g: (-support[g], g))},
            'unknown': .35/total, 'evidence': links}


def recall(state, observation, associations=()):
    cues = fragments(observation['quote'])
    # Replaying an earlier perception must use the disclosures available then.
    # A new perception can use later evidence through its own timestamp.
    when = observation.get('experienced_at')
    rows = [a for a in state['assertions'] if when is not None and a.get('experienced_at') is not None
            and a['experienced_at'] <= when and a['subject'] == observation['subject']
            and a.get('attribution') == observation['subject'] and a.get('source_kind') == 'external'
            and a['mode'] == 'reported' and a['status'] == 'active']
    by_context = defaultdict(list)
    for row in rows:
        if row.get('context') and row['context'] != observation['context']:
            by_context[tuple(sorted(row['context'].items()))].append(row)
    proposals = [m for m in associations if isinstance(m,dict) and
                 all(isinstance(m.get(k),str) and len(m[k].strip())>=2 for k in ('anchor','prior'))
                 and m['anchor'] in observation['quote']]
    links = []
    for episode in by_context.values():
        # Each past incident contributes once per confirmed aim; several descriptions
        # or replays of one incident cannot multiply its weight.
        best = None
        for event in episode:
            if event['predicate'] != 'situated_observation':
                continue
            other = fragments(event['quote'])
            lexical = len(cues & other) / max(1, len(cues | other))
            link=next((m for m in proposals if m.get('id')==event['source_id'] and m['prior'] in event['quote']),None)
            weight = max(lexical, .18 if link else 0)
            if weight >= .07 and (not best or weight > best[0]):
                best = weight, event, lexical, link
        if not best:
            continue
        weight, event, lexical, link = best
        seen = set()
        aims = [r for r in episode if r['predicate'] == 'preferred_outcome']
        latest = max((r['experienced_at'] for r in aims), default=0)
        for report in episode:
            if (report['predicate'] != 'preferred_outcome' or report['experienced_at'] < event['experienced_at']
                    or report.get('state_scope') == 'current' and report['experienced_at'] < latest):
                continue
            for target in report['object_refs']:
                if target in seen:
                    continue
                seen.add(target)
                links.append(dict(cue=event['source_id'], disclosure=report['source_id'], target=target,
                                  lexical=lexical, weight=weight, model_link=bool(link),
                                  past_context=event['context'], observed_cue=observation['source_id'],
                                  **({'identity_link': report.get('identity_link') or event.get('identity_link')}
                                     if report.get('identity_link') or event.get('identity_link') else {}),
                                  **({'anchors': [link['anchor'], link['prior']]} if link else {})))
    # Unknown is an explicit competing interpretation. Shares are descriptive
    # weights, not calibrated probabilities about a person's inner state.
    return weigh(links)


def contact_disposition(kernel, state, person, appraisal, resonance=None, *, session=None):
    values=[r for r in kernel.social.active(state,'values') if r['subject']==state.get('self_id')]
    orientations={r['value'] for r in values}
    relationships=[r for r in kernel.social.active(state,'relationship') if
                   r['subject']==state.get('self_id') and r['value']==person]
    now = time.time()
    mood=kernel.orch.situation_engine.store.load_affect_state(now)
    caution=mood.social_caution
    drives=kernel.orch.id_engine.state.drives
    # Use the same dispositions as encounter appraisal. Confidence in a prior
    # makes asking relevant; it never grants confirmation on the peer's behalf.
    curiosity=drives.eros_curiosity*(1.-appraisal['unknown']) if 'understanding' in orientations else 0.
    bond = kernel_communication_affect.relationship(
        state, person, person=kernel_communication_affect.bound_participant(kernel, session))
    feeling = kernel_communication_affect.relational_feeling(state, person, bond, now)
    obstruction = kernel_communication_affect.frustration(state, person, now, bound_person=bond['person'])
    affiliation=drives.eros_connection*(1+bool(relationships))*(1.-caution) if 'connection' in orientations else 0.
    encounter = state.get('relational_affect', {}).get('people', {}).get(person, {})
    openness = bond['openness']
    # A person's prior encounters modulate an existing reason to ask. They
    # contribute no evidence about what that person meant this time.
    motivation = curiosity + affiliation
    contact_adjustment = 0.5 * openness * motivation + .3 * bond['closeness'] * affiliation - bond['reserve']
    possible_aim = encounter.get('possible_peer_aim', {}).get('weights', {})
    perspective_adjustment = .20 * motivation * (possible_aim.get('care', 0) - possible_aim.get('guard', 0))
    empathy_adjustment = .30 * motivation * (resonance or {}).get('strength', 0.) * (1. + .25 * bool(relationships))
    mood_adjustment = .25 * getattr(mood, 'valence', 0.) + .20 * feeling.get('pleasure', 0.)
    mood_adjustment -= .30 * feeling.get('discomfort', 0.) + .30 * obstruction['level']
    return {'curiosity':curiosity,'affiliation':affiliation,'social_caution':caution,
            'relational_openness':openness, 'contact_adjustment':contact_adjustment,
            'relationship':bond, 'relational_feeling':feeling, 'frustration':obstruction,
            'perspective_adjustment':perspective_adjustment, 'empathy_adjustment':empathy_adjustment,
            'mood_adjustment':mood_adjustment,
            'approach_margin':motivation + contact_adjustment + perspective_adjustment + empathy_adjustment + mood_adjustment - caution,
            'persona_sources':list(dict.fromkeys(r['source_id'] for r in values+relationships))}


def consider_analogies(kernel,session,source,proposal,call_id):
    """Admit a local model proposal against the persisted encounter and history."""
    matches=proposal.get('matches') if isinstance(proposal,dict) else None
    if not isinstance(matches,list):return []
    with kernel.lock:
        state=kernel.state(session)
        if not any(e['cue']==source and e['decision']=='retain'
                   for e in state.get('perspective_encounters',{}).values()):return []
        reconcile(kernel,state,source,matches,session=session)
        links=[link for e in state.get('perspective_encounters',{}).values() if e['cue']==source
               for link in e['appraisal']['evidence'] if link.get('model_link')]
        kernel.save(session,state,'perspective_analogy_considered',{'source':source,'call_id':call_id,
                    'accepted_links':links,'status':'provisional'})
        return links


def reconcile(kernel, state, source, associations=(), *, session=None):
    from psyche.kernel_relational_planning import plan
    reports = [a for a in state.get('assertions', []) if a['source_id'] == source and a['status']=='active'
               and a['mode']=='reported' and a.get('source_kind')=='external'
               and a.get('context',{}).get('condition')]
    _reconcile_objects(state, [a for a in reports if a['predicate'] in ('situated_observation', 'declines_interpretation')
                               and _object_report(state, a)], None)
    current = [a for a in reports if a.get('attribution') == a['subject']
               and (session is None or state['entities'].get(a['subject'], {}).get('role') == 'interlocutor')]
    for a in current:
        if a['predicate'] not in ('situated_observation','preferred_outcome','declines_interpretation'):
            continue
        person=a['subject'];ctx=a['context']
        eid=key([person,ctx])
        episodes=state.setdefault('perspective_encounters',{})
        if a['predicate']=='situated_observation':
            previous=episodes.get(eid)
            if previous and (previous['decision']!='retain' or
                    (source in previous.get('cues',[previous['cue']]) and not associations)):
                continue
            cues=list(dict.fromkeys([*(previous.get('cues',[previous['cue']]) if previous else []),source]))
            remote, names = linked_experiences(kernel, session, person) if session else ([], {})
            history = {**state, 'assertions': state['assertions'] + remote}
            earlier_proposals = previous.get('associations', {}) if previous else {}
            proposals = {**earlier_proposals, **({source: list(associations)} if associations else {})}
            # Recall each perception as of its own arrival. Rehearing one event
            # never counts as another past experience.
            strongest = {}
            for perception in state['assertions']:
                if (perception['source_id'] not in cues or perception['subject'] != person or
                        perception['context'] != ctx or perception['predicate'] != 'situated_observation'
                        or perception['status'] != 'active' or perception.get('attribution') != person
                        or perception.get('source_kind') != 'external' or perception.get('mode') != 'reported'):
                    continue
                for link in recall(history, perception, proposals.get(perception['source_id'], ()))['evidence']:
                    slot = (tuple(sorted(link['past_context'].items())), link['target'])
                    if slot not in strongest or strongest[slot]['weight'] < link['weight']:
                        strongest[slot] = link
            appraisal = weigh(list(strongest.values()))
            for target in appraisal['scores']:
                if target not in state['entities'] and target in names:
                    state['entities'][target]={'id':target,'kind':'concept','name':names[target],
                        'source_id':next(l['disclosure'] for l in strongest.values() if l['target']==target)}
            resonance = own_resonance(state, a)
            episode={'cue':source,'cues':cues,'person':person,'context':ctx,'appraisal':appraisal,
                     'resonance':resonance,'decision':'retain'}
            if proposals:episode['associations']=proposals
            episodes[eid]=episode
            ranked=list(appraisal['scores'])
            if not ranked and not (resonance['links'] or resonance['identifications']):continue
            disposition=contact_disposition(kernel,state,person,appraisal,resonance,session=session)
            episode['disposition']=disposition
            if (not ranked or disposition['approach_margin']<=0 or state.get('dialogue', {}).get('closed')
                    or kernel.social.preference(state,person) in ('silence','ask_first')):
                continue
            options=ranked[:2] if len(ranked)>1 and appraisal['scores'][ranked[1]]>=.65*appraisal['scores'][ranked[0]] else ranked[:1]
            labels=[state['entities'][g]['name'] for g in options]
            question='我想到你以前提过'+ '和'.join('“'+n+'”' for n in labels)+'。这次也有关系吗，还是我想岔了？'
            nid='perspective_'+eid
            episode.update(decision='verify',question=question,question_id=nid,provisional=options)
            state['needs'].append(dict(id=nid,mode='answer',predicate='interpretation_check',subject=person,
                response_kind='clarify_request',clarification_reason=question,quote=a['quote'],source_id=source,
                perspective_episode=eid,expression_origin='kernel_perspective_verification',evidence_refs=list(dict.fromkeys(
                    [*cues,*(ref for link in appraisal['evidence'] for ref in (link['cue'],link['disclosure']))])),
                status='open',depends_on=[],failures=[],last_selected=0))
        elif eid in episodes:
            ep=episodes[eid]
            if a['predicate']=='declines_interpretation':
                ep.update(decision='retain_after_denial',rejected=list(ep.get('provisional',[])),feedback=source)
                if a.get('perspective_reply'):
                    ep['corrected_expression'] = a['perspective_reply']
                if resonance := ep.get('resonance'):
                    resonance.update(status='rejected_by_peer', correction=source)
                    corrections = state.setdefault('empathic_corrections', {}).setdefault(person, {})
                    grounds = [link['self_receipt'] for link in resonance['links']]
                    grounds.extend(item['basis'] for item in resonance.get('identifications', ()))
                    for ground in grounds:
                        refs = corrections.setdefault(ground, [])
                        if source not in refs:
                            refs.append(source)
            else:
                ep.update(decision='grounded_preference',feedback=source)
                ep['peer_report'] = {'owner': person, 'source': source, 'quote': a['quote'],
                                     'object_refs': list(a.get('object_refs', ()))}
            for n in state['needs']:
                if n['id']==ep.get('question_id') and n['status']!='superseded':
                    n.update(status='satisfied',phase='settled',wait_reason=None,settled_by=source)
    # A disclosure can contain several clauses including a denial. Evaluate all
    # clauses together; a denial alone does not authorize a plan.
    for a in current:
        if a['predicate']!='preferred_outcome':
            continue
        ep=state.get('perspective_encounters',{}).get(key([a['subject'],a['context']]))
        if not ep:continue
        groups={r['subject'] for r in state['assertions'] if r['predicate']=='beneficiary' and r['status']=='active'
                and r['mode']=='reported' and r['context']==a['context'] and a['subject'] in r['object_refs']}
        if len(groups)==1:
            group=next(iter(groups));family='situated_plan_'+key([group,a['context']])
            prior=next((n for n in reversed(state['needs']) if n.get('plan_family',n['id'])==family
                        and n['status']!='superseded'),None)
            goals=sorted({ref for claim in state['assertions'] if claim['status']=='active'
                          and claim['predicate']=='preferred_outcome' and claim['subject']==a['subject']
                          and claim.get('attribution')==a['subject'] and claim['context']==a['context']
                          for ref in claim.get('object_refs',[])})
            same=prior is not None and (prior.get('desired_outcomes')==goals or prior['source_id']==source)
            nid=prior['id'] if same else family+'_'+key(source) if prior else family
            need=dict(id=nid,plan_family=family,desired_outcomes=goals,mode='answer',predicate='select_option',composition=True,subject=group,context=a['context'],
                      quote=a['quote'],source_id=source,status='open',depends_on=[],failures=[],last_selected=0)
            choice=plan(state,need)
            ep.update(decision='consider_means',feedback=source,proposal=choice)
            if same:
                prior['desired_outcomes']=goals
            else:
                # An outstanding assignment can predate the conversation that
                # resolves its missing criterion. Preserve its authority and
                # executor without turning a preference into a new commission.
                if prior is None:
                    prior=next((n for n in reversed(state['needs']) if n.get('composition')
                                and n.get('execute_choice') and n['subject']==group
                                and n.get('context')==a['context'] and n['status'] in ('open','waiting')),None)
                if prior:
                    kernel.supersede(prior,nid)
                    need['assignment_source']=prior.get('assignment_source',prior['source_id'])
                    for field in ('experiential','execute_choice'):
                        if field in prior:need[field]=prior[field]
                # Considering an available means is private until a separate
                # decision selects expression. A preference is not a request
                # for a verbal account of the planner's selected materials.
                if not need.get('execute_choice'):
                    need['internal']=True
                state['needs'].append(need)
