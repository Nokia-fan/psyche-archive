"""Private questions over recorded experience, with prospective evidence checks."""
from collections import defaultdict
from copy import deepcopy
from itertools import chain
import json

from psyche.grounded_reasoning import ident, retrieve
from psyche.kernel_preferences import quality_id, tendencies
from psyche.kernel_native_foundation import active_relation
from psyche.native_personality import parameters
from psyche.quiet_memory import focus_carry


class OpportunityProbe:
    """Reuse previews during adjacent idle polls of the same native session."""

    def __init__(self):
        self.previews = {}

    def preview(self, kernel, session, state, book, now):
        version = state['version']
        stored = self.previews.get(session)
        if stored is None or stored[0] != version or not 0 <= now - stored[1] < 5.:
            event = opportunity(kernel, session, state, book, now)
            self.previews[session] = (version, now, event)
        else:
            event = stored[2]
        if event is None:
            return None
        event = deepcopy(event)
        if event['kind'] == 'private_why_hypothesis':
            event['hypothesis']['created_at'] = now
        return event

    def refresh(self, kernel, session, state, book, now):
        self.previews.pop(session, None)
        return self.preview(kernel, session, state, book, now)


def _signature(atom, roles):
    return ident([atom['world'], atom['form'], atom['predicate'], roles])


def _grounded_records(kernel, session, reasoning, selected, now):
    origins = ('external', 'contact_observation', 'private_reading')
    source_ids = sorted({source for memory in selected.values() for source in memory['sources']})
    sources = {}
    with kernel.db._get_connection() as db:
        for offset in range(0, len(source_ids), 400):
            batch = source_ids[offset:offset + 400]
            marks = ','.join('?' for _ in batch)
            rows = db.execute(f"""SELECT source,text,origin,received FROM reasoning_inbox
                         WHERE session=? AND status='integrated' AND received<=?
                         AND origin IN (?,?,?) AND source IN ({marks})""", (session, now, *origins, *batch))
            sources.update((row['source'], row) for row in rows)
    for mid, memory in selected.items():
        atom = reasoning['atoms'].get(memory['head'])
        if not atom or memory['body'] or atom['form'] not in ('state', 'relation'):
            continue
        for source in memory['sources']:
            row = sources.get(source)
            quote = memory.get('source_quotes', {}).get(source)
            if quote is None and (source == memory.get('quote_source') or len(memory['sources']) == 1):
                quote = memory['quote']
            if not row or not quote or quote not in row['text']:
                continue
            yield dict(kind='grounded_observation', id=mid, source_id=source, quote=quote,
                       origin=row['origin'], at=row['received'], material_key=ident(row['text'].strip()),
                       signature=memory['head'][1:], polarity=memory['head'][0], atom=atom)


def _received_feedback(state, now):
    for event in state.get('experienced_communication', {}).get('events', {}).values():
        if (event.get('subject') != state.get('self_id') or not event.get('expression_source')
                or not event.get('target') or not (event['observed_at'] <= now)):
            continue
        for quality, report in event.get('qualities', {}).items():
            concept = report.get('concept', quality)
            if not report['value'] or not concept:
                continue
            yield dict(kind='firsthand_feedback', id=event['target'], source_id=event['source'],
                       quote=report['quote'], topic=report['label'], person=event['person'],
                       expression=event['expression'], expression_source=event['expression_source'],
                       signature=ident([event['person'], concept]), at=event['observed_at'],
                       polarity='+' if report['value'] > 0 else '-',
                       material_key=ident(event['expression'].strip()))


def _object_preference_records(kernel, state, now):
    ledger = state.get('object_preference', {})
    experiences = ledger.get('experiences', {})
    if not experiences:
        return []
    traits = tendencies(state)
    entities = state.get('entities', {})
    own = state.get('self_id')
    labels = {row.get('preference_object') or ref: row['name'] for ref, row in entities.items()
              if row.get('name') and not row.get('role') and not row.get('reference_candidates')}
    aspects = defaultdict(list)
    for episode in state.get('perspective_encounters', {}).values():
        report = episode.get('active_report') or {}
        aspect = report.get('aspect')
        subject = episode.get('subject')
        entity = entities.get(subject, {})
        if (episode.get('branch') != 'nonhuman' or episode.get('decision') != 'retain_private'
                or not aspect or not report.get('quote') or aspect not in report['quote']
                or report['at'] > now or entity.get('reference_candidates')):
            continue
        target = entity.get('preference_object') or subject
        activation = report.get('quality_activation')
        if activation is None and 'quality_activation' in report:
            continue
        quality = activation['concept'] if activation else quality_id(aspect)
        aspects[target].append(dict(quality=quality, topic=aspect, quote=report['quote'],
                                    aspect_source=report['source'], at=report['at']))
    action_ids = set()
    for episodes in experiences.values():
        for receipt, record in episodes.items():
            kind = (record.get('context') or {}).get('kind')
            if kind == 'measured_contact' and record.get('source_id'):
                action_ids.add(record['source_id'])
    actions = {}
    if action_ids:
        ids = sorted(action_ids)
        with kernel.db._get_connection() as db:
            for offset in range(0, len(ids), 400):
                batch = ids[offset:offset + 400]
                marks = ','.join('?' for _ in batch)
                rows = db.execute(f"""SELECT action_id,result_json,timestamp FROM actions
                                   WHERE action_id IN ({marks}) AND status='success' AND timestamp<=?""",
                                  (*batch, now))
                actions.update((row[0], (json.loads(row[1]), row[2])) for row in rows if row[1])
    records = []
    for target, episodes in experiences.items():
        for receipt, result in episodes.items():
            context = result.get('context') or {}
            kind = context.get('kind')
            source = result.get('source_id')
            reaction = result['pleasure'] - result['discomfort']
            if abs(reaction) <= .02 or not source:
                continue
            evidence = []
            owner = target
            if kind == 'description_response' and context.get('owner') == own:
                subject = context.get('subject')
                owner = entities.get(subject, {}).get('preference_object') or subject
                links = ledger.get('associations', {}).get(subject, {}).get(target, {})
                if source not in links or source in ledger.get('revocations', {}).get(subject, {}).get(target, {}):
                    continue
                concept = (context.get('tendency') or {}).get('concept') or quality_id(context['aspect'])
                evidence = [item for item in aspects[owner] if item['aspect_source'] == source
                            and item['quality'] == concept and item['quote'] == context.get('quote')]
            elif kind == 'measured_contact':
                action, at = actions.get(source, ({}, None))
                outcome = action.get('result') or {}
                if (action.get('success') is True and outcome.get('contacted_object') == target
                        and outcome.get('receipt_id') == receipt and 'interoception' in outcome):
                    evidence = [dict(item, at=at, aspect_at=item['at']) for item in aspects[target]]
            if not owner or not labels.get(owner):
                continue
            for item in evidence:
                independent = kind != 'description_response'
                records.append(dict(**item, kind='own_object_preference', id=owner, object_name=labels[owner],
                    source_id=receipt, response_source=source, sequence=result['sequence'],
                    signature=item['quality'], material_key=ident(item['quote'].strip()),
                    polarity='+' if reaction > 0 else '-', response_kind=kind,
                    independent_response=independent, pleasure=result['pleasure'], discomfort=result['discomfort'],
                    prior_tendency=context.get('tendency') if not independent else traits.get(item['quality'])))
    return sorted(records, key=lambda item: item['sequence'])


def _withdraw_corrected_preference(state, hypothesis, now):
    bases = {item['aspect_source'] for item in hypothesis['basis']}
    for episode in state.get('perspective_encounters', {}).values():
        correction = episode.get('correction') or {}
        corrected = bases.intersection(report['source'] for report in episode.get('reports', {}).values())
        if (episode.get('decision') != 'withdrawn_private' or not corrected
                or not hypothesis['created_at'] < correction.get('at', 0.) <= now):
            continue
        source = correction['source']
        item = dict(kind='attribute_retracted', source_id=source, quote=correction['quote'], at=correction['at'],
                    retracts=sorted(corrected), polarity='-' if hypothesis['expected'] == '+' else '+')
        revised = dict(hypothesis, status='withdrawn', correction=item,
                       checked=[*hypothesis['checked'], source])
        return revised, [item]
    return None


def _assess_prior_preference(hypothesis):
    if hypothesis.get('preference_assessment'):
        return None
    excluded_basis = [item['source_id'] for item in hypothesis['basis']
                      if item.get('response_kind') == 'reading_recollection']
    excluded = [item['source_id'] for item in hypothesis['verdicts']
                if item.get('response_kind') == 'reading_recollection']
    if not (excluded_basis or excluded):
        return None
    votes = [item for item in hypothesis['verdicts'] if item['source_id'] not in excluded]
    prior_status = hypothesis['status']
    status = ('inconclusive' if excluded_basis else
              _verdict_status(hypothesis, votes) if votes else 'tentative')
    return dict(hypothesis, status=status, preference_assessment={
        'reason': 'curiosity_signal_not_independent_object_reaction',
        'prior_status': prior_status, 'excluded_basis': excluded_basis, 'excluded_receipts': excluded}), []


def _preference_comparison(book, records, sequence, now):
    prior = defaultdict(list)
    for item in records:
        peer = next((other for other in reversed(prior[item['signature']])
                     if other['source_id'] != item['source_id'] and other['response_source'] != item['response_source']
                     and other['aspect_source'] != item['aspect_source'] and other['material_key'] != item['material_key']
                     and (other['id'] != item['id'] or other['polarity'] != item['polarity'])), None)
        prior[item['signature']].append(item)
        if not peer:
            continue
        observed = [record for record in (peer, item) if record['independent_response']]
        expected = (observed or [item])[-1]['polarity']
        direction = '吸引' if expected == '+' else '有些不舒服'
        topic = item['topic']
        contrast = ('两次反应方向相反，可能还有别的条件在起作用。'
                    if item['polarity'] != peer['polarity'] else '')
        origin = ('目前的依据来自我接触后记下的反应。' if len(observed) == 2 else
                  '这里也有我按既有倾向作出的描述反应。' if observed else
                  '两次描述反应都受我原有倾向影响，实际接触时是否如此还不知道。')
        candidate = _new_hypothesis(
            book, dict(kind='own_preference_contrast', source_id=item['source_id']),
            f'为什么我接触或读到「{peer["object_name"]}」和「{item["object_name"]}」时，会对「{topic}」有这样的反应？',
            f'我猜「{topic}」可能让我觉得{direction}。{origin}{contrast}',
            f'下次独立接触确有「{topic}」的对象时，核对我实际记录的反应。',
            item['signature'], [peer, item], now, topic=topic, expected=expected)
        if candidate:
            candidate['test'] = dict(route='natural_independent_object_contact', after_sequence=sequence,
                                     independent_basis=len(observed), reaction_status='unknown',
                                     excluded_measures=['reading_recollection', 'scheduled_recall', 'work_completion'])
            yield candidate


def _retrieval_protocol(trial):
    access = trial.get('recall_access') or {}
    return ('source_rereading_refresh' if 'reread_access' in access
            else trial.get('recall_strategy', 'source_bound_text_v1'))


def _recall_trial_context(event, cards):
    strategy = event.get('recall_strategy', 'source_bound_text_v1')
    prompt = event['prompt']
    kind = event.get('prompt_kind')
    if not kind:
        for unit in cards.get(event.get('card'), {}).get('units', ()):
            left, right = unit['text'].split(unit['object'], 1)
            if prompt == left + '〔空〕' + right:
                kind = 'conditional_quote' if unit.get('condition') else 'plain_quote'
                break
    access = event.get('recall_access') or {}
    if not access:
        if kind == 'conditional_quote' and strategy == 'source_bound_text_v1':
            access = dict(format_match=False, reason='legacy_rule_body_excluded', retrospective=True)
        elif event.get('correct'):
            access = dict(format_match=True, reason='successful_logged_trial', retrospective=True)
        else:
            access = dict(format_match=None, reason='eligibility_not_logged', retrospective=True)
    selected = event.get('chosen_source', event.get('source'))
    return dict(recall_strategy=strategy, prompt_kind=kind or 'unknown', recall_access=access,
                interval_anchor=event.get('interval_anchor', 'prior_trial'),
                used_source_index=event.get('used_source_index', False), chosen_source=selected,
                practice_support=access.get('practice_bonus'))


def _recall_trials(kernel, session, book, now):
    readings = book.get('reading', {})
    if not readings:
        return []
    from psyche.private_study import shelf
    cards = shelf()
    with kernel.db._get_connection() as db:
        rows = db.execute("""SELECT id,created_at,detail_json FROM (
                    SELECT id,created_at,detail_json,rowid FROM kernel_transitions
                    WHERE session_id=? AND kind='private_study_advanced' AND created_at BETWEEN ? AND ?
                    AND json_extract(detail_json,'$.kind') IN ('study_reading','test_reading')
                    ORDER BY created_at DESC,rowid DESC LIMIT 192)
                    ORDER BY created_at,rowid""", (session, now - 30 * 86400., now)).fetchall()
    starts, previous, records = {}, {}, []
    first_readings = {}
    for receipt, at, detail in rows:
        event = json.loads(detail)
        card, source = event.get('card'), event.get('source')
        if not source or readings.get(card, {}).get('source') != source:
            continue
        if event['kind'] == 'study_reading':
            starts[card] = at
            if event.get('previously_read') is False:
                first_readings[card] = at
            continue
        if not event.get('prompt') or 'correct' not in event or not event.get('world'):
            continue
        key = ident([card, event['prompt']])
        prior_trial = previous.get(key)
        prior = previous.get(key, starts.get(card))
        previous[key] = at
        interval = event.get('retention_interval', event.get('review_interval'))
        context = _recall_trial_context(event, cards)
        if event.get('interval_anchor') in (None, 'prior_trial', 'legacy_unresolved'):
            exposure = starts.get(card)
            if exposure is not None and prior_trial is not None and prior_trial < exposure:
                context['interval_anchor'], interval = 'rereading', at-exposure
            elif prior_trial is None and card in first_readings:
                context['interval_anchor'] = 'initial_reading' if exposure == first_readings[card] else 'rereading'
                if context['interval_anchor'] == 'rereading':
                    interval = at-exposure
            elif prior_trial is not None:
                context['interval_anchor'] = 'prior_trial'
            elif event.get('interval_anchor') is None:
                context['interval_anchor'] = 'legacy_unresolved'
        if interval is None and prior is not None:
            interval = at - prior
        if interval is None or interval <= 0:
            continue
        records.append(dict(kind='own_recall_trial', id=key, source_id=receipt, excerpt_source=source,
                            quote=event['prompt'], at=at, topic=event['world'], signature=event['world'],
                            interval=interval, recalled=event.get('answer'), correct=event['correct'],
                            material_key=key, planned_checks=event.get('hypothesis_check_ids', []),
                            **context))
    return records


def _source_choice_trials(kernel, session, book, now):
    if not book.get('reading_choices'):
        return []
    from psyche.private_study import material, shelf
    cards = shelf()
    with kernel.db._get_connection() as db:
        rows = db.execute("""SELECT t.id,t.created_at,t.detail_json,r.text,r.received
                 FROM kernel_transitions t JOIN reasoning_inbox r
                   ON r.session=t.session_id AND r.source=json_extract(t.detail_json,'$.source')
                 WHERE t.session_id=? AND t.kind='private_study_advanced' AND t.created_at BETWEEN ? AND ?
                   AND r.status='integrated' AND r.origin IN ('private_reading','contact_observation')
                   AND json_type(t.detail_json,'$.voluntary_choice')='object'
                 ORDER BY t.created_at DESC,t.rowid DESC LIMIT 64""", (session, now - 30 * 86400., now)).fetchall()
    records = []
    for receipt, at, detail, original, received in reversed(rows):
        event = json.loads(detail)
        choice = event['voluntary_choice']
        if event.get('shared_action_id') and choice.get('comparison_origin') != 'shared_selection':
            continue
        card_id = event.get('card')
        card = cards.get(card_id)
        options = {entry['card']: entry for entry in choice['options']}
        source = event.get('source')
        if (not card or received > at or len(options) < 2 or choice['selected'] != card_id
                or card_id not in options or original != material(card) or event.get('hypothesis_check_id')
                or book['reading'].get(card_id, {}).get('source') != source):
            continue
        selected = options[card_id]
        if selected['revisit'] and selected.get('original_source') != source:
            continue
        records.append(dict(kind='own_source_choice', id=card_id, topic=card['title'], world=card['topic'],
                            source_id=receipt, excerpt_source=source, quote=card['title'], at=at,
                            material_key=receipt, signature=card_id, choice=choice, revisit=selected['revisit']))
    return records


def _source_choice_comparison(book, records, now):
    ledger = book.get('exploration', {})
    if any(row['lane'] == 'own_source_choice' and row['status'] == 'tentative'
           for row in ledger.get('hypotheses', {}).values()):
        return
    for item in records:
        title = item['topic']
        candidate = _new_hypothesis(
            ledger, dict(kind='voluntary_source_choice', source_id=item['source_id']),
            f'此前有其他材料可选时，我选了《{title}》。以后有机会，还会选它吗？',
            f'如果同一来源再次可选，我可能会回来重读《{title}》。实际选择之外，我对它有什么感受仍未确定。',
            '只在同一来源和其他可读材料都进入正常候选时，核对我实际打开了哪一份。',
            item['id'], [item], now, topic=title)
        if candidate:
            candidate['test'] = dict(route='ordinary_source_choice', object_card=item['id'],
                                     original_source=item['excerpt_source'], reaction_status='unknown')
            yield candidate


def _recall_comparison(book, records, now):
    prior = defaultdict(list)
    for item in records:
        if (item['prompt_kind'] not in ('plain_quote', 'conditional_quote')
                or item['recall_access'].get('format_match') is not True
                or item['recall_access'].get('reason') == 'ambiguous'
                or item['chosen_source'] != item['excerpt_source']):
            continue
        topic = item['topic']
        cohort = [item[key] for key in ('id', 'excerpt_source', 'recall_strategy', 'prompt_kind', 'used_source_index')]
        protocol = _retrieval_protocol(item)
        if protocol != item['recall_strategy']:
            cohort.append(protocol)
        anchor = item.get('interval_anchor', 'prior_trial')
        if anchor == 'legacy_unresolved':
            continue
        if anchor != 'prior_trial':
            cohort.append(anchor)
        for older in reversed(prior[tuple(cohort)]):
            shorter, longer = sorted((item, older), key=lambda trial: trial['interval'])
            if (shorter['interval'] * 1.5 > longer['interval']
                    or shorter['correct'] == longer['correct']):
                continue
            threshold = (shorter['interval'] + longer['interval']) / 2
            short_result = '能补全' if shorter['correct'] else '未能补全'
            long_result = '能补全' if longer['correct'] else '未能补全'
            direction = short_result + '、较长间隔后' + long_result
            candidate = _new_hypothesis(
                book, dict(kind='own_recall_difference', source_id=item['source_id']),
                f'为什么我在「{topic}」对同一句做自测时，较短间隔后{direction}？',
                f'我暂时猜在相同检索方式下，这道题可能出现较短间隔后{direction}。此前练习仍可能影响结果。',
                f'下次用相同来源和检索方式自测这句原文，按约{round(threshold)}秒区分间隔，并记下练习支持。',
                ident(['recall_interval', *cohort]), [shorter, longer], now, topic=topic)
            if candidate:
                candidate['test'] = dict(route='scheduled_source_bound_recall', threshold_seconds=threshold,
                                         short_interval_correct=shorter['correct'],
                                         same_excerpt_comparison=True, comparison='same_excerpt_same_strategy',
                                         prompt=item['quote'], excerpt_source=item['excerpt_source'],
                                         strategy=item['recall_strategy'], prompt_kind=item['prompt_kind'],
                                         interval_anchor=anchor,retrieval_protocol=protocol,
                                         used_source_index=item['used_source_index'])
                yield candidate
        prior[tuple(cohort)].append(item)


def _strategy_comparison(book, records, now):
    for item in records:
        if item['recall_access'].get('reason') != 'legacy_rule_body_excluded' or item['correct']:
            continue
        topic = item['topic']
        candidate = _new_hypothesis(
            book, dict(kind='own_recall_strategy_difference', source_id=item['source_id']),
            f'我在「{topic}」没有补全这条条件句，旧检索还能找到它的完整原句吗？',
            '旧检索只读无前提的记忆，无法用完整条件规则填这道题。遗漏可能来自检索范围。',
            '下次正常排到同一条条件句时，核对新检索是否从原来源找到整条规则，并检查答题结果。',
            ident(['conditional_recall', item['id'], item['excerpt_source']]), [item], now,
            topic=topic)
        if candidate:
            candidate['test'] = dict(route='scheduled_recall_strategy_check', comparison='rule_access',
                                     prompt=item['quote'], excerpt_source=item['excerpt_source'],
                                     strategy='source_bound_text_v2', prompt_kind='conditional_quote')
            yield candidate


def _review_legacy_recall(hypothesis, records, cards):
    if hypothesis['status'] == 'inconclusive':
        return None
    comparison = hypothesis['test'].get('comparison')
    if comparison:
        basis = hypothesis['basis']
        if comparison != 'same_excerpt_same_strategy' or len({_retrieval_protocol(r) for r in basis}) < 2:
            return None
        assessment = dict(reason='different_retrieval_protocols', prior_status=hypothesis['status'],
                          compared_receipts=[r['source_id'] for r in basis],
                          protocols=[_retrieval_protocol(r) for r in basis],trials=basis)
        return dict(hypothesis,status='inconclusive',recall_assessment=assessment), []
    by_source = {item['source_id']: item for item in records}
    audit = []
    for item in hypothesis['basis']:
        trial = by_source.get(item['source_id'])
        if not trial:
            inferred = {'prompt': item['quote'], 'source': item.get('excerpt_source'),
                        'card': next((card for card, data in cards.items() if any(
                            unit['text'].replace(unit['object'], '〔空〕', 1) == item['quote']
                            for unit in data['units'])), None)}
            trial = {**item, **_recall_trial_context(inferred, cards)}
        audit.append(trial)
    excluded = any(item['recall_access'].get('reason') == 'legacy_rule_body_excluded' for item in audit)
    assessment = dict(reason='different_prompt_accessibility' if excluded else 'comparison_not_controlled',
                      prior_status=hypothesis['status'], compared_receipts=[item['source_id'] for item in audit],
                      trials=audit)
    revised = dict(hypothesis, status='inconclusive', recall_assessment=assessment,
                   observation='用同一道题、同一来源和同一检索方式比较间隔。另查当时检索是否容许目标原句的格式。')
    return revised, []


def _new_hypothesis(book, trigger, question, hypothesis, observation, signature, basis, now,
                    *, topic, expected='+'):
    lane = basis[0]['kind']
    key = ident([lane, signature])
    if key in book.get('hypotheses', {}):
        return None
    return dict(id=key, lane=lane, trigger=trigger, question=question, hypothesis=hypothesis,
                observation=observation, topic=topic, signature=signature, expected=expected,
                basis=basis, created_at=now, status='tentative', checked=[], verdicts=[])


def _self_comparison(book, feedback, now):
    # Match the same quality and person, and require two genuinely different
    # expressions. A reply alone does not demonstrate why it was appreciated.
    previous = defaultdict(list)
    for item in feedback:
        older = next((other for other in previous[item['signature']]
                      if other['polarity'] == item['polarity'] and other['id'] != item['id']
                      and other['expression'] != item['expression']
                      and other['source_id'] != item['source_id']), None)
        previous[item['signature']].append(item)
        if not older:
            continue
        topic = item['topic']
        direction = '肯定' if item['polarity'] == '+' else '批评'
        candidate = _new_hypothesis(
            book, dict(kind='own_communication_experience', source_id=item['source_id']),
            f'为什么这位联系人在我两次不同的表达里都{direction}了「{topic}」？',
            f'对方可能在不同表达中都对「{topic}」有相近评价。两次回执无法说明评价的成因。',
            f'等待这位联系人对我另一条独立表达中的「{topic}」给出明确评价，比较评价方向。',
            item['signature'], [older, item], now, topic=topic, expected=item['polarity'])
        if candidate:
            yield candidate


def _interest_sources(state):
    interests = {rel.get('value'): rel.get('source_id') for rel in state.get('relations', ())
                 if rel.get('predicate') == 'interested_in' and active_relation(state, rel)
                 and rel.get('subject') == state.get('self_id')}
    for need in state.get('needs', ()):
        if (need.get('mode') == 'inquiry' and need.get('status') in ('open', 'waiting')
                and need.get('wait_reason') != 'interest_no_longer_supported'):
            interests.setdefault(need.get('topic'), need.get('source_id'))
    names = {}
    for obj, source in interests.items():
        name = state['entities'].get(obj, {}).get('name')
        same_name = sum(entity.get('name') == name for entity in state['entities'].values()) if name else 0
        if name and len(name) >= 2 and source and same_name == 1:
            names[name] = source
    return names


def _concept_comparison(book, focus, names, reasoning, records, accessible, now):
    terms = reasoning['terms']
    memories = reasoning['memories']
    grounded_names = defaultdict(set)
    for ref, term in terms.items():
        if term['label'] in names and term['kind'] in ('person', 'object', 'place') and not term.get('unresolved'):
            grounded_names[(term['world'], term['label'])].add(ref)
    by_pattern, by_subject = defaultdict(list), defaultdict(list)
    anchors = []
    for item in records:
        if (item['polarity'] != '+' or item['id'] not in accessible
                or item['signature'] in reasoning.get('disputed', {})):
            continue
        atom = item['atom']
        roles = atom['roles']
        subjects = [(role, roles[role]) for role in ('agent', 'experiencer', 'patient') if role in roles]
        if len(subjects) != 1:
            continue
        role, subject = subjects[0]
        if not isinstance(subject, str) or subject not in terms:
            continue
        pattern = _signature(atom, {**roles, role: None})
        by_pattern[(role, pattern)].append((subject, item))
        by_subject[(atom['world'], role, subject)].append(item)
        recalled = item['quote'] == focus.get('quote') and item['source_id'] in focus.get('sources', ())
        name = terms[subject]['label']
        named_cue = grounded_names[(atom['world'], name)] == {subject}
        if recalled or named_cue:
            trigger = (dict(kind='recalled_experience', memory_id=focus['id'], source_id=item['source_id'])
                       if recalled else dict(kind='own_interest_cue', source_id=names[name], term_ref=subject))
            anchors.append((item, role, subject, pattern, trigger))
    for target, role, subject, pattern, trigger in reversed(anchors):
        world = target['atom']['world']
        for other, analogy in by_pattern[(role, pattern)]:
            if (other == subject or analogy['source_id'] == target['source_id']
                    or analogy['material_key'] == target['material_key']
                    or terms[other]['kind'] != terms[subject]['kind']
                    or terms[other]['label'] == terms[subject]['label']):
                continue
            for feature in by_subject[(world, role, other)]:
                atom = feature['atom']
                if (feature['source_id'] == target['source_id'] or atom['predicate'] == target['atom']['predicate']
                        or atom['form'] != 'state'):
                    continue
                roles = {**atom['roles'], role: subject}
                expected = _signature(atom, roles)
                if any(ident([[], sign + expected]) in memories for sign in ('+', '-')):
                    continue
                name = terms[subject]['label']
                candidate = _new_hypothesis(
                    book, trigger,
                    f'为什么「{target["quote"]}」让我想到「{analogy["quote"]}」？它们还会有哪项相同的性质？',
                    f'基于两段记载的共同关系，我猜「{feature["quote"]}」里的状态也可能适用于{name}。',
                    f'找一条关于{name}的独立原始记载，看它明确支持还是否定这个状态。',
                    expected, [target, analogy, feature], now, topic=name)
                if candidate:
                    candidate['expected_atom'] = {**atom, 'roles': roles}
                    candidate['test'] = dict(route='read_attributed_local_material',
                        world=world, subject=name, feature=terms[atom['predicate']]['label'],
                        fallback='await_original_observation')
                    yield candidate


def _revision(hypothesis, records):
    source_choice = hypothesis['lane'] == 'own_source_choice'
    if source_choice and any(item['polarity'] == '+' for item in hypothesis['verdicts']):
        # An ordinary return answers "will I ever come back?". Later choices
        # still enter the reading history without reopening this question.
        return None
    checked = set(hypothesis['checked'])
    used_sources = checked | {item['source_id'] for item in hypothesis['basis']}
    used_material = {item['material_key'] for item in (*hypothesis['basis'], *hypothesis['verdicts'])}
    used_feedback = {item['id'] for item in (*hypothesis['basis'], *hypothesis['verdicts'])
                     if item['kind'] == 'firsthand_feedback'}
    used_aspects = {item['aspect_source'] for item in (*hypothesis['basis'], *hypothesis['verdicts'])
                    if 'aspect_source' in item}
    used_responses = {item['response_source'] for item in (*hypothesis['basis'], *hypothesis['verdicts'])
                      if 'response_source' in item}
    preference_objects = {item['id'] for item in (*hypothesis['basis'], *hypothesis['verdicts'])
                          if item['kind'] == 'own_object_preference'}
    test = hypothesis.get('test')
    if hypothesis['lane'] == 'own_recall_trial':
        # A new spaced trial can revisit an old excerpt. Count each excerpt
        # only once per side of the threshold when evaluating the conjecture.
        used_material = {item['material_key'] for item in hypothesis['verdicts']}
    new = []
    for item in records:
        if hypothesis['lane'] == 'own_object_preference':
            if (not item['independent_response'] or item['sequence'] <= test['after_sequence']
                    or item['aspect_source'] in used_aspects or item['response_source'] in used_responses
                    or (item['id'] in preference_objects and item['polarity'] == hypothesis['expected'])):
                continue
        elif item['at'] <= hypothesis['created_at']:
            continue
        if hypothesis['lane'] == 'own_source_choice':
            target = test['object_card']
            offered = next((option for option in item['choice']['options']
                            if option['card'] == target and option['revisit']
                            and option.get('original_source') == test['original_source']), None)
            if not offered:
                continue
            # Older return predictions were made for ordinary opportunities.
            # Passing up a recently depleted source is weak evidence about a
            # later return. Actually choosing it is still an observed return.
            if item['id'] != target and not offered.get('positive_investment', True):
                continue
            item = dict(item, signature=hypothesis['signature'], offered_target=offered,
                        polarity='+' if item['id'] == target else '-', reaction_status='unknown')
        if hypothesis['lane'] == 'own_recall_trial':
            if (hypothesis['id'] not in item['planned_checks'] or not _matches_recall_plan(test, item, hypothesis['basis'])
                    or item['recall_access'].get('format_match') is not True
                    or item['recall_access'].get('reason') == 'ambiguous'):
                continue
            if test['comparison'] == 'rule_access':
                item = dict(item, prediction='full_rule_access', polarity='+',
                            signature=hypothesis['signature'])
            else:
                short = item['interval'] <= test['threshold_seconds']
                predicted = test['short_interval_correct'] if short else not test['short_interval_correct']
                item = dict(item, predicted=predicted, polarity='+' if item['correct'] == predicted else '-',
                            signature=hypothesis['signature'],
                            material_key=ident([item['material_key'], short, item['correct']]))
        if (item['signature'] != hypothesis['signature']
                or item['source_id'] in used_sources or item['material_key'] in used_material
                or item['id'] in used_feedback):
            continue
        new.append(item)
        used_sources.add(item['source_id'])
        used_material.add(item['material_key'])
        if item['kind'] == 'firsthand_feedback':
            used_feedback.add(item['id'])
        if 'aspect_source' in item:
            used_aspects.add(item['aspect_source'])
            used_responses.add(item['response_source'])
            preference_objects.add(item['id'])
    if not new:
        return None
    if source_choice:
        first_return = next((i for i,item in enumerate(new) if item['polarity']=='+'),None)
        if first_return is not None:
            new = new[:first_return+1]
        elif hypothesis['status'] == 'weakened':
            return None
    verdicts = hypothesis['verdicts'] + new
    excluded = set(hypothesis.get('preference_assessment', {}).get('excluded_receipts', ()))
    if source_choice:
        status = 'supported' if first_return is not None else 'weakened'
    else:
        status = _verdict_status(hypothesis, [item for item in verdicts if item['source_id'] not in excluded])
    revised = dict(hypothesis, verdicts=verdicts, status=status,
                   checked=hypothesis['checked'] + [item['source_id'] for item in new])
    return revised, new


def _verdict_status(hypothesis, verdicts):
    contrary = sum(item['polarity'] != hypothesis['expected'] for item in verdicts)
    return 'withdrawn' if contrary >= 2 else 'weakened' if contrary else 'supported'


def _candidate_kind(candidate):
    return candidate.get('test', {}).get('comparison') or candidate['lane']


def _choose_candidate(candidates, state, book, focus, interests, personality, now):
    """Compare proposed questions using the subject's retained attention and receipts."""
    ranked = {}
    topic_repetition = defaultdict(float)
    for entry in book.get('attention_history', ()):
        topic_repetition[entry['topic']] += focus_carry(entry, now)
    kind_repetition = defaultdict(float)
    for prior in book.get('exploration', {}).get('hypotheses', {}).values():
        kind_repetition[_candidate_kind(prior)] += focus_carry({'at': prior['created_at']}, now)
    active_focus = (focus and focus.get('id') in state.get('quiet_memory', {}).get('active', ())
                    and 'at' in focus)
    focus_strength = (focus_carry(focus, now) * min(1., focus.get('score', 1.))
                      * getattr(personality, 'attention_persistence', 0.) if active_focus else 0.)
    for candidate in candidates:
        topic = candidate['topic']
        basis = candidate['basis']
        # A name can cue what to explore. Only exact source IDs establish a
        # connection to the current remembered experience.
        names = {topic, *(item['object_name'] for item in basis if item.get('object_name'))}
        concern = sorted({source for name, source in interests.items() if name in names})
        sources = {item['source_id'] for item in basis}
        sources.update(item[key] for item in basis for key in ('excerpt_source', 'aspect_source')
                       if item.get(key))
        focused_refs = sorted(sources.intersection(focus.get('sources', ()))) if active_focus else []
        focused_topic = bool(active_focus and (focus.get('topic') in names or focus.get('world') in names))
        newest = max((item['at'] for item in basis if item.get('at') is not None), default=None)
        freshness = focus_carry({'at': newest}, now) if newest is not None else 0.
        firsthand = {item['source_id'] for item in basis if item.get('independent_response', True)}
        components = dict(own_concern=.7 * bool(concern), current_focus=.75 * focus_strength
                          if focused_refs or focused_topic else 0., recent_basis=.25 * freshness,
                          sourced_basis=.16 * min(1., len(firsthand) / 2),
                          recent_topic=-.18 * min(2., topic_repetition[topic]),
                          recent_question_kind=-.11 * min(2., kind_repetition[_candidate_kind(candidate)]))
        score = round(sum(components.values()), 6)
        appraisal = dict(id=candidate['id'], topic=topic, lane=candidate['lane'], score=score,
                         components=components, concern_sources=concern, focus_sources=focused_refs,
                         focus_topic_match=focused_topic, latest_basis_at=newest)
        tie_break = ident([candidate['id'], sorted(sources)])
        entry = (score, tie_break, candidate, appraisal)
        best = ranked.get(candidate['id'])
        if best is None or entry[:2] > best[:2]:
            ranked[candidate['id']] = entry
    if not ranked:
        return None, None
    ordered = sorted(ranked.values(), key=lambda entry: entry[:2], reverse=True)
    chosen = ordered[0]
    return chosen[2], dict(selected=chosen[3], alternatives=[entry[3] for entry in ordered[1:6]],
                           available_candidates=len(ordered))


def opportunity(kernel, session, state, book, now):
    """Preview a bounded private comparison or a review of changed evidence."""
    ledger = book.get('exploration', {})
    hypotheses = ledger.get('hypotheses', {})
    preferences = _object_preference_records(kernel, state, now)
    feedback = sorted(_received_feedback(state, now), key=lambda item: (item['at'], item['source_id']))
    recall = _recall_trials(kernel, session, book, now)
    source_choices = _source_choice_trials(kernel, session, book, now)
    history = state.get('quiet_memory', {}).get('history', ())
    focus = history[-1] if history else {}
    names = _interest_sources(state)
    check_concept = focus or names or any(
        hypothesis['lane'] == 'grounded_observation' and hypothesis['status'] != 'withdrawn'
        for hypothesis in hypotheses.values())
    reasoning = kernel.reasoning.state(session) if check_concept else {}
    memories = reasoning.get('memories', {})
    accessible = retrieve(reasoning, now) if memories and (focus or names) else {}
    selected = dict(accessible)
    for hypothesis in hypotheses.values():
        if hypothesis['lane'] == 'grounded_observation' and hypothesis['status'] != 'withdrawn':
            for sign in ('+', '-'):
                memory_id = ident([[], sign + hypothesis['signature']])
                if memory_id in memories:
                    selected[memory_id] = memories[memory_id]
    records = list(_grounded_records(kernel, session, reasoning, selected, now)) if selected else []
    observed = {'firsthand_feedback': feedback, 'grounded_observation': records,
                'own_recall_trial': recall, 'own_object_preference': preferences,
                'own_source_choice': source_choices}
    for hypothesis in hypotheses.values():
        if hypothesis['lane'] == 'own_object_preference' and not hypothesis.get('correction'):
            if reassessed := _assess_prior_preference(hypothesis):
                revised, inputs = reassessed
                return _event(revised, inputs, previous=hypothesis['status'])
        if hypothesis['status'] in ('withdrawn', 'inconclusive'):
            continue
        if hypothesis['lane'] == 'own_recall_trial':
            from psyche.private_study import shelf
            if reassessed := _review_legacy_recall(hypothesis, recall, shelf()):
                revised, inputs = reassessed
                return _event(revised, inputs, previous=hypothesis['status'])
        revision = (_withdraw_corrected_preference(state, hypothesis, now)
                    if hypothesis['lane'] == 'own_object_preference' else None)
        revision = revision or _revision(hypothesis, observed.get(hypothesis['lane'], []))
        if revision:
            revised, new = revision
            return _event(revised, new, previous=hypothesis['status'])
    candidates = chain(
        _preference_comparison(ledger, preferences, state.get('object_preference', {}).get('sequence', 0), now),
        _self_comparison(ledger, feedback, now),
        _strategy_comparison(ledger, recall, now),
        _recall_comparison(ledger, recall, now),
        _source_choice_comparison(book, source_choices, now),
        _concept_comparison(ledger, focus, names, reasoning, records, accessible, now)
        if records and (focus or names) else ())
    candidate, appraisal = _choose_candidate(candidates, state, book, focus, names, parameters(kernel), now)
    return _event(candidate, [], appraisal=appraisal) if candidate else None


def _event(hypothesis, evidence, *, previous=None, appraisal=None):
    status = hypothesis['status']
    text = '我在追问「' + hypothesis['question'] + '」'
    support = sum(item['polarity'] == hypothesis['expected'] for item in evidence)
    if previous:
        assessment = hypothesis.get('recall_assessment')
        if assessment and assessment['reason'] == 'different_retrieval_protocols':
            update = '两次自测采用的重读提取方式不同，已有结果无法分辨间隔的作用。'
        elif assessment:
            update = ('原比较含有旧检索不容许的条件句，无法判断是间隔还是检索范围造成了差异。'
                      if assessment['reason'] == 'different_prompt_accessibility'
                      else '原比较没有控制题目及当时检索方式，已有结果无法分辨间隔的作用。')
        elif not evidence and hypothesis.get('preference_assessment'):
            update = '旧阅读回想的反应来自当时的求知倾向。我重新检查了这些记录，目前仍需独立的实际接触来核对喜恶。'
        elif hypothesis.get('test', {}).get('comparison') == 'rule_access':
            outcome = '这次实际补全了原句。' if evidence[-1]['correct'] else '这次仍未能补全原句。'
            update = '新检索识别出同一来源里的完整条件句。' + outcome + '间隔的影响仍不明确。'
        elif hypothesis['lane'] == 'own_source_choice':
            title = evidence[-1]['topic']
            if evidence[-1]['polarity'] == '+':
                update = f'有别的材料可读时，我再次打开了《{title}》。'
            else:
                update = f'同一份材料仍可选，但这次我打开了《{title}》。'
            update += '这记录的是我的实际选择，我对材料的感受仍未确定。'
        elif hypothesis.get('correction'):
            update = '原来作为比较依据的一项性质已被更正，我撤回这个猜想。'
        elif support and status == 'weakened':
            update = '有新的支持，但已有反例仍使这个猜想存疑。'
        else:
            update = {'supported': '新增的依据暂时支持这个猜想。',
                      'weakened': '新增的反例削弱了这个猜想。',
                      'withdrawn': '已有独立反例，我撤回这个猜想。'}[status]
        text += '。' + update
    else:
        text += '。' + hypothesis['hypothesis']
    world = hypothesis.get('expected_atom', {}).get('world')
    if hypothesis['lane'] == 'own_recall_trial':
        world = hypothesis['topic']
    return dict(
        kind='private_why_revision' if previous else 'private_why_hypothesis',
        topic=hypothesis['topic'], world=world,
        source=hypothesis['trigger']['source_id'], question=hypothesis['question'], text=text,
        hypothesis=hypothesis, operation_trace=dict(
            operation='private_why_exploration', inputs=[*hypothesis['basis'], *evidence], result=dict(
                status=status, previous_status=previous, hypothesis_id=hypothesis['id'],
                trigger=hypothesis['trigger'], hypothesis=hypothesis['hypothesis'],
                distinguishing_observation=hypothesis['observation'],
                verification_route=hypothesis.get('test', {}).get('route'),
                candidate_appraisal=appraisal,
                recall_assessment=hypothesis.get('recall_assessment'),
                preference_assessment=hypothesis.get('preference_assessment'),
                supporting_receipts=support, opposing_receipts=len(evidence) - support,
                independently_received=bool(evidence), new_evidence=False,
                epistemic_status='private_conjecture', expression_selected=False)))


def retain(book, event):
    hypothesis = event['hypothesis']
    book.setdefault('exploration', {}).setdefault('hypotheses', {})[hypothesis['id']] = hypothesis


def _matches_recall_plan(test, trial, basis=()):
    if test.get('comparison') == 'same_excerpt_same_strategy':
        protocols = {_retrieval_protocol(row) for row in basis}
        if expected := test.get('retrieval_protocol'):
            protocols.add(expected)
        if protocols and protocols != {_retrieval_protocol(trial)}:
            return False
    return (test.get('prompt') == trial['quote'] and test.get('excerpt_source') == trial['excerpt_source']
            and trial['chosen_source'] == trial['excerpt_source'] and test.get('strategy') == trial['recall_strategy']
            and test.get('prompt_kind') == trial['prompt_kind']
            and (test['comparison'] == 'rule_access' or
                 (test['used_source_index'] == trial['used_source_index'] and
                  test.get('interval_anchor', 'prior_trial') == trial.get('interval_anchor', 'prior_trial'))))


def recall_checks(book, trial):
    """Identify previously retained predictions a regularly scheduled trial can test."""
    return [hypothesis['id'] for hypothesis in book.get('exploration', {}).get('hypotheses', {}).values()
            if hypothesis['lane'] == 'own_recall_trial' and hypothesis['status'] not in ('withdrawn', 'inconclusive')
            and hypothesis['test'].get('comparison') and _matches_recall_plan(hypothesis['test'], trial, hypothesis['basis'])]


def reading_check(book, cards, material):
    """Find a checkable excerpt in an existing reading channel, if one exists."""
    read = book.get('reading', {})
    hypotheses = book.get('exploration', {}).get('hypotheses', {}).values()
    for hypothesis in hypotheses:
        test = hypothesis.get('test', {})
        if hypothesis['status'] == 'withdrawn' or test.get('route') != 'read_attributed_local_material':
            continue
        for card in cards.values():
            if card['id'] in read or card['topic'] != test['world']:
                continue
            if any(test['subject'] in unit['text'] and test['feature'] in unit['text'] for unit in card['units']):
                # Existing reading admission, source-identity and role checks
                # still determine whether the resulting passage bears on it.
                if all(item['material_key'] != ident(material(card).strip()) for item in hypothesis['basis']):
                    return hypothesis, card
    return None
