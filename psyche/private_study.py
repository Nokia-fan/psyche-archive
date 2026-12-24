"""Quiet work on attributed readings and explicitly invented mathematical problems."""
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from itertools import combinations, groupby, product
import json
from math import exp
from pathlib import Path
from types import SimpleNamespace

from psyche.attention_time import record_time
from psyche.grounded_reasoning import ident, incorporate, initial, reference_catalog, strength
from psyche.information_intake import read_information
from psyche.means_experience import RECALL_EXCERPT, SOURCE_BOUND_RECALL, forecast, recall_pressure, record_usage
from psyche.mind_blanking import note_work
from psyche.kernel_native_foundation import active_relation
from psyche import private_exploration
from psyche.quiet_memory import _competition_episode, focus_carry
from psyche.subject_activation import RECENT_EFFORT_HALF_LIFE, accessibility


_READING_APPRAISAL_LIMIT = 12
_ATTENTION_TAIL_START = 7200.
_ATTENTION_WINDOW = 21600.


def _attention_weight(now, at):
    age = now-at
    if not 0<=age<_ATTENTION_WINDOW:
        return 0.
    taper = min(1.,(_ATTENTION_WINDOW-age)/(_ATTENTION_WINDOW-_ATTENTION_TAIL_START))
    return taper/(1.+age/600.)


def _attention_entry(event, at):
    topic = event.get('world') or event.get('topic') or event.get('domain') or event['kind']
    entry = dict(activity=event['kind'],topic=topic,at=at)
    source = event.get('source')
    if isinstance(source,str) and source:
        entry['source'] = source
    if 'activity_context' in event:
        entry['activity_context'] = event['activity_context']
    elif event['kind'] in ('game_unresolved', 'solve_game'):
        moves = event.get('moves') or event.get('certificate', {}).get('moves')
        if moves:
            entry['activity_context'] = ident(moves)
    return entry


def composition_cue(book, source, now):
    """Find the latest actual source reading and its completed uses by this method."""
    history = book.get('exploration_attention') or ()
    encounter = max(((entry['at'], index) for index, entry in enumerate(history)
                     if entry['activity'] == 'study_reading' and entry.get('source') == source
                     and 0 <= now - entry['at'] < _ATTENTION_WINDOW), default=None)
    if encounter is None:
        return None
    uses = sum(entry['activity'] == 'compose_phrase' and entry.get('source') == source
               and encounter < (entry['at'], index) and entry['at'] <= now
               for index, entry in enumerate(history))
    available = .12 * _attention_weight(now, encounter[0])
    return dict(source=source, read_at=encounter[0], completed_uses=uses,
                unspent_relevance=available, remaining_relevance=available / (1. + uses))


def _restore_study_attention(kernel, session, book, now):
    if book.get('exploration_attention') is not None:
        return None
    with kernel.db._get_connection() as db:
        rows = db.execute("""SELECT id,created_at,detail_json FROM kernel_transitions
            WHERE session_id=? AND kind='private_study_advanced' AND created_at>? AND created_at<=?
            ORDER BY created_at,rowid""",(session,now-_ATTENTION_WINDOW,now)).fetchall()
    history, receipts = [], []
    for receipt, at, raw in rows:
        detail = json.loads(raw)
        if detail.get('kind'):
            history.append(_attention_entry(detail,at))
            receipts.append(receipt)
    history = history or book.get('attention_history',())
    book['exploration_attention'] = [entry for entry in history if _attention_weight(now,entry['at'])]
    return dict(episodes=len(book['exploration_attention']), activity_receipts=receipts, as_of=now)


def restore_exploration_attention(kernel, session, state, now):
    """Restore completed episodes before this session scores its first opportunity."""
    book = state.get('private_study')
    if book is not None and (detail := _restore_study_attention(kernel,session,book,now)) is not None:
        kernel.save(session,state,'private_exploration_attention_restored',detail)
    if restored := restore_reading_activity(kernel, session, state, now):
        kernel.save(session, state, 'private_reading_history_restored', restored)
    if book and book.get('next_game', 0) > 0 and 'recent_game_models' not in book:
        with kernel.db._get_connection() as conn:
            rows = conn.execute("""SELECT id,detail_json FROM kernel_transitions
                WHERE session_id=? AND kind='private_study_advanced' AND created_at<=?
                AND json_extract(detail_json,'$.kind')='solve_game'
                AND json_extract(detail_json,'$.operation_trace.result.status')='period_found'
                ORDER BY created_at DESC,rowid DESC LIMIT 2""", (session, now)).fetchall()
        models = []
        for receipt, raw in reversed(rows):
            event = json.loads(raw)
            rule = event.get('certificate')
            if rule and rule.get('moves') and rule.get('period'):
                models.append(dict(source=event.get('shared_action_id') or receipt, rule=rule))
        book['recent_game_models'] = models
        kernel.save(session, state, 'private_game_models_recalled', {'sources': [m['source'] for m in models]})


def _remember_study_attention(kernel, session, book, event, now):
    """Keep age-based exploration pressure separate from the short attention log."""
    if book.get('exploration_attention') is None:
        _restore_study_attention(kernel,session,book,now)
    retained = [entry for entry in book['exploration_attention'] if _attention_weight(now,entry['at'])]
    retained.append(_attention_entry(event,now))
    book['exploration_attention'] = retained
    note_work(book,event,now)


@lru_cache(maxsize=1)
def shelf():
    path = Path(__file__).resolve().parents[1] / 'tools/data/phi_open_reading_shelf.json'
    cards = json.loads(path.read_text(encoding='utf8'))['cards']
    return {card['id']:card for card in cards}


def material(card):
    return '\n'.join(u['text'] for u in card['units'])


def read_card(kernel, session, card, reasoning, now):
    text, world = material(card), card['topic']
    with kernel.db._get_connection() as db:
        prior = db.execute("""SELECT source FROM reasoning_inbox WHERE session=? AND world=? AND text=?
                              AND origin IN ('contact_observation','private_reading') AND status='integrated'
                              ORDER BY received,source LIMIT 1""",(session,world,text)).fetchone()
    if prior:
        return prior[0],True
    source = 'shelf_study_'+ident([card['url'],world,text,card['packet']])
    catalog = reference_catalog(reasoning,world,now)
    packet = deepcopy(card['packet'])
    for node in packet['nodes']:
        if 'ref' in node or 'identity' in node:
            continue
        matches = [ref for ref,t in catalog.items() if t['label']==node['quote'] and t['kind']==node['kind']]
        if len(matches)==1:
            node['ref']=matches[0]
        elif matches:
            node['identity']='unresolved'
    adapter = SimpleNamespace(orch=kernel.orch,_request=lambda *_:dict(status='interpreted',proposal=packet,call_id=source))
    read_information(adapter,session,source,text,'private_reading',None,world,catalog=catalog)
    kernel.reasoning.admit(session,source,text,'private_reading',None,world)
    return source,False


def _encoded_rule_wordings(kernel, session, reasoning, source, world, now):
    """Recover only spans processed in the original, verified reading receipt."""
    with kernel.db._get_connection() as db:
        row = db.execute("""SELECT i.material,i.graph_json,r.received
            FROM information_intake_v1 i JOIN reasoning_inbox r
              ON i.session_id=r.session AND i.source_id=r.source AND i.material=r.text AND i.world=r.world
            WHERE r.session=? AND r.source=? AND r.world=? AND r.status='integrated' AND r.received<=?
              AND r.origin IN ('contact_observation','private_reading') AND i.origin=r.origin""",
            (session,source,world,now)).fetchone()
    if not row or not row[1]:
        return {}
    encoded = initial()
    encoded['terms'] = deepcopy(reasoning.get('terms', {}))
    incorporate(encoded,json.loads(row[1]),row[0],source,world,None,row[2])
    return {mid:m['rule_source_quotes'][source] for mid,m in encoded['memories'].items()
            if source in m.get('rule_source_quotes', {})}


def recall_excerpt(reasoning, source, world, left, right, now, practice, *, cue_support=None,
                   encoded_rules=None, access=None, rereading=None):
    """Recall wording from one admitted source while keeping a condition visible."""
    candidates, matched_kinds = set(), set()
    accessible = False
    # A completed reread renews access to encoded wording from that source.
    # It supplies neither a second witness nor the answer to a missing span.
    reread_at = rereading.get('at') if rereading and rereading.get('source') == source else None
    refresh = (strength({'traces': [(reread_at, 1.)]}, now)
               if reread_at is not None and reread_at <= now else 0.)
    for memory_id, m in reasoning['memories'].items():
        if source not in m['sources'] or m['world']!=world:
            continue
        if m['body']:
            wordings = m.get('rule_source_quotes', {}).get(source)
            if not wordings and encoded_rules:
                wordings = encoded_rules().get(memory_id)
            if (not wordings and m.get('rule_quote_source')==source and m.get('rule_quote')
                    and (m.get('quote_source')==source or m['sources']==[source])):
                quote, consequent = m['rule_quote'], m['quote']
                first = quote.find(consequent)
                if first > 0 and quote.find(consequent,first+1)<0:
                    wordings = [(quote,first,first+len(consequent))]
            kind = 'conditional_quote'
        elif m['head'][1:] not in reasoning.get('disputed',{}):
            quote = m.get('source_quotes', {}).get(source)
            if quote is None and (m.get('quote_source')==source or m['sources']==[source]):
                quote = m['quote']
            wordings = [(quote,0,len(quote))] if quote else ()
            kind = 'plain_quote'
        else:
            continue
        for quote,start,end in wordings or ():
            stop = len(quote)-len(right)
            if (not quote.startswith(left) or not quote.endswith(right) or
                    not start <= len(left) < stop <= end):
                continue
            matched_kinds.add(kind)
            support = cue_support(memory_id, m) if cue_support else 0.
            if max(strength(m, now), refresh) + practice + support >= .2:
                accessible = True
                candidates.add(quote[len(left):stop])
    if access is not None:
        prompt_kind = next(iter(matched_kinds)) if len(matched_kinds)==1 else 'unresolved_quote'
        access.update(format_match=bool(matched_kinds), prompt_kind=prompt_kind, practice_bonus=practice,
                      cue_support=bool(cue_support), reread_at=reread_at if refresh else None,
                      reread_access=refresh,
                      reason='matched' if len(candidates)==1 else 'ambiguous' if accessible else
                             'below_access_threshold' if matched_kinds else 'no_eligible_memory')
    return next(iter(candidates)) if len(candidates)==1 else None


def _rule_reader(kernel, session, reasoning, source, world, now):
    return lru_cache(maxsize=1)(lambda: _encoded_rule_wordings(kernel,session,reasoning,source,world,now))


def ordinary_recall_source(book, source, left):
    indexed = {sid for hints in book.get('source_index', {}).values() for cue, sid in hints if cue in left}
    if len(indexed) == 1:
        return next(iter(indexed)), True
    return source, False


def scheduled_reading_due(book, now):
    return any(trial['due'] <= now
               for card, record in book.get('reading', {}).items() if card in shelf()
               for trial in record['trials'])


def work_on_readings(kernel,session,state,book,now, *, new_reading=True, check_card=None,
                     choice_appraisal=None, selected_card=None, selected_trial=None):
    cards = shelf()
    reading = book.setdefault('reading',{})
    # Successful tests can be spaced farther apart. A failed attempt requires a
    # return to the quoted passage, then another attempt after a shorter delay.
    due = [(delay,cid,i) for cid,record in reading.items() if cid in cards
           for i,trial in enumerate(record['trials']) if (delay := trial['due'] - now) <= 0]
    if selected_trial is not None:
        due = [entry for entry in due if entry[1:] == selected_trial]
        if not due:
            return None
    elif selected_card is not None:
        due = []
    if due:
        _,cid,i = min(due)
        card,record = cards[cid],reading[cid]
        trial = record['trials'][i]
        unit = card['units'][i]
        expected = unit['object']
        left,right = unit['text'].split(expected,1)
        practice = .12*min(trial['correct'],3)/(1+max(0.,now-trial['at'])/86400)
        chosen, used_index = ordinary_recall_source(book, record['source'], left)
        reasoning = kernel.reasoning.state(session)
        access = dict(format_match=False,prompt_kind='unresolved_quote',reason='wrong_source',
                      practice_bonus=practice,cue_support=False)
        answer = None
        if chosen == record['source']:
            answer = recall_excerpt(reasoning,chosen,card['topic'],left,right,now,practice,access=access,
                encoded_rules=_rule_reader(kernel,session,reasoning,chosen,card['topic'],now),
                rereading=record.get('last_rereading'))
        strategy = dict(recall_strategy='source_bound_text_v2',prompt_kind=access['prompt_kind'],recall_access=access)
        correct = answer==expected and chosen==record['source']
        review_interval = max(0., now - trial['at'])
        # Exposure is an event even when this attempt fails to retrieve its source.
        rereading = record.get('last_rereading') or {}
        reread_at = rereading.get('at') if rereading.get('source') == record['source'] else None
        intervening_reread = reread_at is not None and trial['at'] < reread_at <= now
        previous_anchor = trial.get('anchor_kind')
        if previous_anchor is None:
            prior_attempt = 'recall_access' in trial or 'misses' in trial or trial['correct'] > 0
            previous_anchor = 'prior_trial' if prior_attempt else 'legacy_unresolved'
        interval_anchor = 'rereading' if intervening_reread else previous_anchor
        retention_interval = now - reread_at if intervening_reread else review_interval
        trial['correct'] = trial['correct']+1 if correct else 0
        record_time(trial, 'at', now)
        trial['anchor_kind'] = 'prior_trial'
        # Space out repeated misses without treating a failed recall as a new reading.
        trial['misses'] = 0 if correct else trial.get('misses',0)+1
        trial['recall_access'] = access['reason']
        interval = (1800,7200,21600,86400,259200)[min(trial['correct'],4)] if correct else min(86400,900*2**min(trial['misses'],7))
        trial['due'] = now + interval
        trial.pop('due_cycle', None)
        prompt = left+'〔空〕'+right
        checks = private_exploration.recall_checks(book, dict(quote=prompt, excerpt_source=record['source'],
            chosen_source=chosen, used_source_index=used_index, interval_anchor=interval_anchor, **strategy))
        return dict(kind='test_reading',card=cid,world=card['topic'],source=record['source'],
                    prompt=left+'〔空〕'+right,answer=answer,expected=expected,correct=correct,
                    chosen_source=chosen,used_source_index=used_index,review_interval=review_interval,
                    retention_interval=retention_interval, interval_anchor=interval_anchor,
                    **strategy,
                    hypothesis_check_ids=checks,
                    operation_trace=dict(operation='test_reading', inputs=[
                        dict(kind='recall_prompt', id=cid, source_id=chosen, quote=left+'〔空〕'+right),
                        dict(kind='reference_excerpt', id=cid, source_id=record['source'], url=card['url'],
                             quote=unit['text'])],
                        result=dict(status='matched' if correct else 'no_recall' if answer is None else 'mismatch',
                                    answer=answer, expected=expected, new_evidence=False,
                                    **strategy,
                                    hypothesis_check_ids=checks)),
                    text='凭记忆补全「'+left+'〔空〕'+right+'」，再核对原文「'+unit['text']+'」。')
    options = reading_options(state, book, now, include_low_investment=selected_card is not None) if new_reading and not check_card else []
    if selected_card is not None:
        if not any(entry['card']['id'] == selected_card for entry in options):
            return None
        options.sort(key=lambda entry: entry['card']['id'] != selected_card)
    if choice_appraisal:
        allowed = set(choice_appraisal['eligible_readings'])
        selected_id = choice_appraisal['selected_card']
        options = sorted((entry for entry in options if entry['card']['id'] in allowed),
                         key=lambda entry: entry['card']['id'] != selected_id)
    card = (check_card or (options[0]['card'] if options else None)) if new_reading else None
    if not card:
        return None
    choice = None
    if options:
        selected = options[0]
        sequence = book.get('reading_choice_sequence', 0) + 1
        book['reading_choice_sequence'] = sequence
        offered = []
        for position, entry in enumerate(options):
            cid = entry['card']['id']
            option = dict(card=cid, revisit=entry['revisit'], original_source=reading.get(cid, {}).get('source'),
                          review_gap=entry['review_gap'])
            if position < _READING_APPRAISAL_LIMIT:
                option.update((key, entry[key]) for key in
                              ('focused', 'investment', 'basis', 'reconsideration', 'tie_break')
                              if key in entry)
            offered.append(option)
        choice = dict(sequence=sequence, selected=card['id'], option_count=len(offered), options=offered)
        tie = choice_appraisal.get('reading_tie_break') if choice_appraisal else selected.get('tie_break')
        if tie:
            choice['tie_break'] = tie
        if choice_appraisal:
            choice['reading_appraisals'] = choice_appraisal['reading_appraisals']
        past = book.setdefault('reading_choices', {})
        past[card['id']] = dict(sequence=sequence, revisit=selected['revisit'],
                                reconsideration=selected['reconsideration'], at=now)
    source,prior = read_card(kernel,session,card,kernel.reasoning.state(session),now)
    activity = book.setdefault('reading_activity', {}).setdefault(card['id'], [])
    activity.append(now)
    del activity[:-12]
    if card['id'] not in reading:
        trial = dict(correct=0, anchor_kind='initial_reading')
        record_time(trial, 'at', now)
        trial['due'] = now + 900
        reading[card['id']] = dict(source=source,trials=[trial.copy() for _ in card['units']])
    if prior and reading[card['id']]['source'] == source:
        reading[card['id']]['last_rereading'] = dict(source=source, at=now)
    return dict(kind='study_reading',card=card['id'],world=card['topic'],source=source,url=card['url'],
                previously_read=prior, reading_at=now, voluntary_choice=choice, operation_trace=dict(operation='study_reading', inputs=[
                    dict(kind='shelf_excerpt', id=card['id'], source_id=source, url=card['url'],
                         term=card['title'], quote=unit['text']) for unit in card['units'][:6]],
                    result=dict(status='already_integrated' if prior else 'submitted_for_integration',
                                excerpt_count=len(card['units']), voluntary_choice=choice)),
                text=('重读' if prior else '阅读')+'《'+card['title']+'》：'+material(card))


def _reread_tie_order(state, book, now, options):
    contact = state.get('dialogue_time', {}).get('last_contact', {})
    history = [item for item in book.get('attention_history', ())
               if item.get('activity') in ('study_reading','test_reading','compare_readings','recall_with_acquired_material')
               and 'at' in item and item['at']<=now]
    episode = _competition_episode({
        'dialogue_time':{'last_contact':contact if contact.get('received',float('inf'))<=now else {}},
        'private_study':{'attention_history':history},
    })
    ranked = []
    for rank, tied in groupby(sorted(options,key=lambda row:row['rank']),key=lambda row:row['rank'][:3]):
        group = list(tied)
        slots = [i for i,row in enumerate(group) if row['revisit'] and isinstance(row['source'],str) and row['source']]
        tied_sources = sorted({group[i]['source'] for i in slots})
        if len(tied_sources)>1:
            rereads = []
            for i in slots:
                row = group[i]
                draw = ident(['reading_revisit_tie_v1',episode,row['source']])
                row['tie_break'] = dict(method='source_priority',episode=episode,priority=draw,
                    tied_sources=tied_sources[:_READING_APPRAISAL_LIMIT],tied_source_count=len(tied_sources),
                    comparison=dict(investment=-rank[0],coverage=rank[1],batch=rank[2]))
                rereads.append(row)
            for i,row in zip(slots,sorted(rereads,key=lambda row:row['tie_break']['priority'])):
                group[i] = row
        ranked.extend(group)
    return ranked


def reading_options(state, book, now, *, include_low_investment=False):
    cards = shelf()
    reading = book.get('reading', {})
    remembered = book.get('reading_choices', {})
    activity = book.get('reading_activity', {})
    attention = state.get('quiet_memory', {})
    focused = [event for event in reversed(attention.get('history', ()))
               if event.get('id') in attention.get('active', ()) and 'at' in event
               and event['at'] <= now and not event.get('internal_experience_origin')
               and event.get('activity_origin') not in ('internal_hypothesis', 'internal_inference')]
    interests = [state['entities'][r['value']]['name'] for r in state.get('relations', ())
                 if r.get('predicate') == 'interested_in' and active_relation(state, r)
                 and r['subject']==state.get('self_id') and r['value'] in state['entities']]
    options = []
    for cid, card in cards.items():
        revisit = cid in reading
        record = reading.get(cid, {})
        prior = remembered.get(cid, {})
        exposures = activity.get(cid) or ([prior['at']] if 'at' in prior else [])
        last_read = max(exposures, default=None)
        age = max(0., now - last_read) if last_read is not None else 0.
        review = max((trial for unit, trial in zip(card['units'], record.get('trials', ()))
                      if trial.get('misses') and trial.get('recall_access') not in
                      ('wrong_source', 'no_eligible_memory', 'ambiguous')
                      and (not unit.get('condition') or trial.get('recall_access'))),
                     key=lambda trial: trial.get('at', 0.), default=None)
        original_focus = next((event for event in focused if record.get('source') in event.get('sources', ())), None)
        focus_refs = original_focus.get('sources', ()) if original_focus else ()
        focus_bonus = .56 * focus_carry(original_focus, now) if original_focus else 0.
        last_review = review['at'] if review and review.get('at', 0.) <= now else None
        # An actual reread already addressed older retrieval difficulty. A new
        # failed attempt can give the same source a reason to return again.
        addressed = last_read if last_read is not None else prior.get('reconsideration', {}).get('review_at')
        gap_bonus = (.55 * exp(-(now - last_review) / 14400.) if last_review is not None
                     and (addressed is None or last_review > addressed) else 0.)
        inhibition = .58 * sum(exp(-max(0., now - at) / 1800.) for at in exposures if at <= now)
        reconsideration = dict(
            focus_at=original_focus['at'] if original_focus else None, review_at=last_review)
        overlap = max((focus_carry(event, now) for event in focused
                       if any(unit['subject'] in event.get('quote', '') for unit in card['units'])), default=0.)
        interest = any(term and (term in card['topic'] or term in card['title']) for term in interests)
        covered = sum(cards[key]['topic'] == card['topic'] for key in reading if key in cards)
        baseline = .18 + .30 * (1 - exp(-age / 7200.)) if revisit else .60
        basis = dict(baseline=baseline, focus=focus_bonus, recall_gap=gap_bonus, recent_exposure=-inhibition,
                     topical_cue=.12 * overlap, standing_interest=.09 * interest, focus_sources=list(focus_refs),
                     last_read_at=last_read)
        investment = sum(basis[key] for key in ('baseline', 'focus', 'recall_gap', 'recent_exposure',
                                                'topical_cue', 'standing_interest'))
        if investment <= 0 and not include_low_investment:
            continue
        rank = (-investment, covered, card.get('batch', 0), cid)
        options.append(dict(card=card, revisit=revisit, focused=bool(original_focus),
                            review_gap=gap_bonus > 0, reconsideration=reconsideration, rank=rank,
                            investment=investment,basis=basis,source=record.get('source')))
    return _reread_tie_order(state,book,now,options)


def _recorded_reading_starts(db, session, activity):
    # Older shared reads saved the choice clock in the exposure ledger and the
    # commit clock in the native receipt. Bind exact clocks by action and card.
    stamps = sorted({stamp for times in activity.values() for stamp in times})
    starts = {}
    for offset in range(0, len(stamps), 400):
        batch = stamps[offset:offset + 400]
        placeholders = ','.join('?' for _ in batch)
        rows = db.execute("""SELECT created_at, json_extract(detail_json,'$.action_id'),
            json_extract(detail_json,'$.choice.offer.card_id') FROM kernel_transitions
            WHERE session_id=? AND kind='subject_behavior_selected'
            AND json_extract(detail_json,'$.choice.kind')='study_reading'
            AND created_at IN (""" + placeholders + ')', (session, *batch))
        for started, action, card in rows:
            if action and started in activity.get(card, ()):
                starts[action, card] = started
    return starts


def restore_reading_activity(kernel, session, state, now):
    """Recover actual exposure times from this subject's completed read receipts."""
    book = state.get('private_study', {})
    reads = book.get('reading', {})
    if not reads or (book.get('reading_activity_restored') and book.get('reread_access_restored')
                     and book.get('reading_exposure_clocks_bound')):
        return None
    activity = book.setdefault('reading_activity', {})
    with kernel.db._get_connection() as db:
        starts = _recorded_reading_starts(db, session, activity)
        rows = db.execute("""SELECT t.id,t.created_at,t.detail_json,r.text
            FROM kernel_transitions t JOIN reasoning_inbox r
              ON r.session=t.session_id AND r.source=json_extract(t.detail_json,'$.source')
            WHERE t.session_id=? AND t.kind='private_study_advanced' AND t.created_at<=?
              AND json_extract(t.detail_json,'$.kind')='study_reading'
              AND r.status='integrated' AND r.origin IN ('private_reading','contact_observation')
            ORDER BY t.created_at DESC,t.rowid DESC""", (session, now)).fetchall()
    cards = shelf()
    restored, commit_clocks, references = {}, {}, []
    choices = book.get('reading_choices', {})
    for receipt, at, detail, original in rows:
        reading = json.loads(detail)
        cid, source = reading.get('card'), reading.get('source')
        if (cid not in cards or reads.get(cid, {}).get('source') != source
                or original != material(cards[cid])):
            continue
        action = reading.get('shared_action_id')
        occurred = reading.get('reading_at', starts.get((action, cid)))
        if type(occurred) not in (float, int) or not 0 <= occurred <= at:
            occurred = at
        last = reads[cid].get('last_rereading')
        if reading.get('previously_read') is True and (not last or last['at'] < at):
            reads[cid]['last_rereading'] = dict(source=source, at=at)
        times = restored.setdefault(cid, [])
        if len(times) < 12:
            times.append(occurred)
            if occurred != at and at in activity.get(cid, ()):
                commit_clocks.setdefault(cid, Counter())[at] += 1
            references.append(dict(card=cid, source_id=source, reading_receipt_id=receipt,
                                   at=occurred, committed=at, action_id=action))
        choice = choices.get(cid, {})
        selected = reading.get('voluntary_choice') or {}
        if 'at' not in choice and selected and selected.get('sequence') == choice.get('sequence'):
            choice['at'] = at
    for cid, times in restored.items():
        retained = Counter(activity.get(cid, ())) - commit_clocks.get(cid, Counter())
        activity[cid] = sorted((retained | Counter(times)).elements())[-12:]
    book['reading_activity_restored'] = True
    book['reread_access_restored'] = True
    book['reading_exposure_clocks_bound'] = True
    return dict(reading_receipts=references, sources_recovered=len(restored), new_reading=False,
                bound_commit_entries=sum(sum(counts.values()) for counts in commit_clocks.values()))


@lru_cache(maxsize=1)
def game_rules():
    return [(1,*middle,last) for last in range(2,21) for size in range(min(2,last-2)+1)
            for middle in combinations(range(2,last),size)]


def solve_game(moves):
    """Equal windows of the last max(moves) outcomes imply identical futures."""
    wins = [False]
    width = max(moves)
    seen = {}
    while len(wins)<=2048:
        if len(wins)>=width:
            start=len(wins)-width
            window=tuple(wins[start:])
            if window in seen:
                offset=seen[window]
                return dict(moves=list(moves),prefix=wins[:offset],period=wins[offset:start])
            seen[window]=start
        n=len(wins)
        wins.append(any(m<=n and not wins[n-m] for m in moves))
    return None


def prediction(rule,n):
    prefix=rule['prefix']
    return prefix[n] if n<len(prefix) else rule['period'][(n-len(prefix))%len(rule['period'])]


def game_position(book):
    """Only offer a branch on a rule whose challenge the resident actually solved."""
    index = book.get('next_game', 0) - 1
    rule = book.get('last_rule')
    if rule and 0 <= index < len(game_rules()) and tuple(rule['moves']) == game_rules()[index]:
        return index, rule
    return None


def compare_game_openings(book):
    position = game_position(book)
    if position is None:
        return None
    index, rule = position
    if book.get('compared_game_openings') == index:
        return None
    n = 257 + index
    lines = []
    for move in rule['moves']:
        left = n - move
        replies = [reply for reply in rule['moves'] if reply <= left and not prediction(rule, left - reply)]
        lines.append(dict(move=move, remaining=left, opponent_winning_replies=replies))
    book['compared_game_openings'] = index
    return dict(kind='compare_game_openings', domain='invented_game', moves=rule['moves'], challenge=n,
                operation_trace=dict(operation='compare_game_openings',
                    inputs=[dict(kind='solved_position', moves=rule['moves'], challenge=n)],
                    result=dict(status='openings_compared', lines=lines)),
                text=f'在同一取子局面的 {n} 枚上，逐一检查了各首步之后对手可用的制胜回应。')


def game_probe_plan(book):
    """Use rival previous certificates to choose a cheap discriminating position."""
    index = book.get('next_game', 0)
    models = book.get('recent_game_models', [])
    if len(models) != 2 or index >= len(game_rules()) or models[0]['source'] == models[1]['source']:
        return None
    moves = game_rules()[index]
    start = max(moves)
    initial = book.get('last_game_probe', {})
    followup = None
    if initial.get('index') == index:
        if (not initial.get('source') or initial.get('followup') or
                initial.get('model_sources') != [m['source'] for m in models] or
                type(initial.get('position')) is not int or not start <= initial['position'] < 256 or
                type(initial.get('winning')) is not bool):
            return None
        matched = [m for m in models if prediction(m['rule'], initial['position']) == initial['winning']]
        excluded = [m['source'] for m in models if m not in matched]
        if len(matched) != 1 or initial.get('contradicted_at_position') != excluded:
            return None
        start = initial['position'] + 1
        followup = dict(initial_trial=initial['source'], initial_position=initial['position'],
                        initial_winner=matched[0]['source'])
    for n in range(start, 257):
        predictions = [dict(source=model['source'], moves=model['rule']['moves'],
                            wins=prediction(model['rule'], n)) for model in models]
        if len({p['wins'] for p in predictions}) > 1:
            plan = dict(index=index, moves=list(moves), position=n, predictions=predictions)
            if followup:
                plan['transfer'] = dict(**followup, predicted=next(
                    p['wins'] for p in predictions if p['source'] == followup['initial_winner']))
            return plan
    return None


def check_game_prediction(book, plan):
    """Compute the new position under its own legal moves after the plan was chosen."""
    wins = [False]
    for n in range(1, plan['position'] + 1):
        wins.append(any(not wins[n - m] for m in plan['moves'] if m <= n))
    observed = wins[-1]
    excluded = [p['source'] for p in plan['predictions'] if p['wins'] != observed]
    result = dict(status='position_checked', position=plan['position'], winning=observed,
                  contradicted_at_position=excluded)
    trace = dict(index=plan['index'], model_sources=[p['source'] for p in plan['predictions']], **result)
    if transfer := plan.get('transfer'):
        result['transfer'] = dict(**transfer, agrees=transfer['predicted'] == observed)
        book['last_game_probe']['followup'] = trace
    else:
        book['last_game_probe'] = trace
    return dict(kind='check_game_prediction', domain='invented_game', moves=plan['moves'],
                operation_trace=dict(operation='check_game_prediction', inputs=plan['predictions'], result=result),
                text=f'旧规律对 {plan["position"]} 枚时能否取胜意见不同。按这关允许的取法逐步核对了这个位置。')


def investigate(book):
    index=book.get('next_game',0)
    rules=game_rules()
    if index>=len(rules):
        return None
    moves=rules[index]
    result=solve_game(moves)
    book['next_game']=index+1
    if result is None:
        return dict(kind='game_unresolved', moves=list(moves),
                    operation_trace=dict(operation='solve_game', inputs=[
                        dict(kind='invented_moves', term='、'.join(map(str,moves)))],
                        result=dict(status='computation_limit')),
                    text='已检查至计算上限，周期仍未证实。')
    previous=book.get('last_rule')
    # Check a fresh larger position using legal moves, including comparison
    # against the preceding rule's prediction when its move set changes.
    n=257+index
    move=next((m for m in moves if m<=n and not prediction(result,n-m)),None)
    assert (move is not None)==prediction(result,n)
    counterexample=next((i for i in range(n+1) if prediction(previous,i)!=prediction(result,i)),None) if previous else None
    book['last_rule']=result
    label='、'.join(map(str,moves))
    text=f'自拟取子题，每次可取{label}枚，取走最后一枚获胜。胜负序列从第{len(result["prefix"])}枚起以{len(result["period"])}为周期。'
    if counterexample is not None:
        text+=f'换了取法后，旧规律在{counterexample}枚时首次预测错误。'
    inputs = [dict(kind='invented_moves', term=label)]
    if previous:
        inputs.append(dict(kind='previous_moves', term='、'.join(map(str,previous['moves']))))
    return dict(kind='solve_game',domain='invented_game',certificate=result,challenge=n,winning_move=move,
                previous_moves=previous['moves'] if previous else None,first_difference=counterexample,
                operation_trace=dict(operation='solve_game', inputs=inputs,
                    result=dict(status='period_found', prefix_length=len(result['prefix']),
                                period_length=len(result['period']), challenge=n, winning_move=move,
                                first_difference=counterexample)), text=text)


def _comparable_readings(book):
    cards=shelf()
    reading=book.get('reading',{})
    index=book.get('source_index',{})
    for a,b in combinations(sorted(reading.keys() & cards.keys()),2):
        first,second=cards[a],cards[b]
        if first['topic']!=second['topic'] or first['url']==second['url'] or reading[a]['source']==reading[b]['source']:
            continue
        key=a+'/'+b
        if key in index:
            continue
        left=next((u for u in first['units'] if u['subject'] not in material(second)),None)
        right=next((u for u in second['units'] if u['subject'] not in material(first)),None)
        if not left or not right:
            continue
        yield a,b,first,second,left,right


def compare_readings(book, *, pair=None):
    """Find source-specific cues within one topic and retain their provenance."""
    reading=book.get('reading',{})
    for a,b,first,second,left,right in _comparable_readings(book):
        if pair is not None and (a,b) != pair:
            continue
        key=a+'/'+b
        sources=[reading[a]['source'],reading[b]['source']]
        hints=[left['subject'],right['subject']]
        book.setdefault('source_index',{})[key]=list(zip(hints,sources))
        return dict(kind='compare_readings',world=first['topic'],cards=[a,b],sources=sources,hints=hints,
                    operation_trace=dict(operation='compare_readings', inputs=[
                        dict(kind='compared_excerpt', id=card['id'], source_id=source, url=card['url'],
                             title=card['title'], quote=unit['text'], term=unit['subject'])
                        for card, source, unit in zip((first,second),sources,(left,right))],
                        result=dict(status='source_index_added', index_changed=True, new_evidence=False)),
                    text=f'同属{first["topic"]}，《{first["title"]}》提到「{left["text"]}」，'
                         f'《{second["title"]}》提到「{right["text"]}」。已记下两条线索各应回查哪篇。')
    return None


def revisit_question(state,book,kernel=None,session=None, *, need_id=None, preview=False):
    for need in state.get('needs',()):
        if need['status'] in ('superseded','blocked') or need_id is not None and need['id'] != need_id:
            continue
        inquiry=need.get('mode')=='inquiry' and need['status'] in ('open','waiting')
        unknown=need.get('mode')=='answer' and need.get('expression_frame',{}).get('stance')=='unknown'
        if not (inquiry or unknown):
            continue
        entity=state['entities'].get(need.get('topic') or need.get('subject'),{})
        name=entity.get('name')
        if not name or entity.get('role'):
            continue
        refs=[(c['source_id'],c['quote']) for c in state.get('assertions',())
              if c.get('status')=='active' and c.get('mode')=='reported' and c.get('source_kind')=='external'
              and c.get('source_id')!=need['source_id'] and name in c.get('quote','')]
        # Recheck the admitted source reasoning as well as the social assertion
        # index through the same role-checked retrieval used for public answers.
        reasoning_refs=[]
        if kernel is not None:
            from psyche.question_recall import question_evidence
            reasoning_refs=question_evidence(kernel,session,need['source_id'],state,need,
                                               include_after_source=True)
            reasoning_refs=[item for item in reasoning_refs if item['source_id']!=need['source_id']]
        prior_sources=set(need.get('evidence_refs', []))
        newly_supported=any(item['source_id'] not in prior_sources for item in reasoning_refs)
        if newly_supported and not preview:
            # The kernel can reconsider a prior answer with this scoped recall
            # explicitly enabled. Reconcile reopens the need; it does not speak.
            need['allow_later_source_recheck']=True
        from psyche.kernel_meaning import KernelMeaning
        stable_basis = KernelMeaning.answer_signature({'stance':'private_review', 'evidence':reasoning_refs})
        signature=ident([need['source_id'],sorted(set(refs)),stable_basis])
        prior_review = book.get('questions',{}).get(need['id'])
        if prior_review in (signature, ident([need['source_id'],refs,reasoning_refs])):
            continue
        if preview:
            return dict(need_id=need['id'], signature=signature,
                        topic=name, source=need['source_id'], supported=newly_supported)
        book.setdefault('questions',{})[need['id']]=signature
        text='回到有关「'+name+'」的问题。'
        text+=('找到已有陈述「'+refs[-1][1]+'」，这是一条待核实的线索。' if refs
               else '检查现有记录，暂时没有找到能说明这件事的线索。')
        if reasoning_refs:
            text+='重查原始经历时，还找到了带原始来源的说法：「'+reasoning_refs[-1]['quote']+'」。'
        question = need.get('question') or need['quote']
        inputs = [dict(kind='open_question', id=need['id'], source_id=need['source_id'],
                       term=name, quote=question)]
        inputs.extend(dict(kind='reported_clue', source_id=source, quote=quote) for source,quote in refs[-5:])
        inputs.extend(dict(kind='source_grounded_recall', source_id=item['source_id'],
                           quote=item['quote'], source_refs=item['evidence_refs'],
                           memory_id=item['memory_id'], path=item['recall_path'],
                           speaker_id=item['speaker_id'],speaker_roles=item['speaker_roles'],
                           polarity=item['polarity'],matched_role=item['matched_role'])
                       for item in reasoning_refs[-8:])
        return dict(kind='revisit_question',topic=name,question=question,
                    source=need['source_id'],related_sources=list(dict.fromkeys(
                        [s for s,_ in refs]+[item['source_id'] for item in reasoning_refs])),
                    recalled_evidence=reasoning_refs,answered=False,
                    operation_trace=dict(operation='revisit_question', inputs=inputs,
                        result=dict(status='clues_require_verification' if refs or reasoning_refs else 'no_related_clue',
                                    clue_count=len(refs)+len(reasoning_refs), answered=False,
                                    new_evidence=newly_supported, external_input_received=False,
                                    activity_origin='internal_recheck')), text=text)
    return None


@lru_cache(maxsize=1)
def rhythms():
    return [beats for count in (3,4,5) for beats in product((1,2,3,4),repeat=count) if sum(beats)==8]


@lru_cache(maxsize=3)
def other_contours(length):
    themes={(1,2,3,2,1)[:length],(3,2,1,2,3)[:length],(1,3,2,4,1)[:length]}
    return [line for line in product(range(1,5),repeat=length)
            if line not in themes and all(0<abs(a-b)<=2 for a,b in zip(line,line[1:]))]


def _phrase_pattern(index):
    patterns=rhythms()
    if index<len(patterns)*3:
        beats=patterns[index%len(patterns)]
        contour=index//len(patterns)
        notes=[(1,2,3,2,1),(3,2,1,2,3),(1,3,2,4,1)][contour][:len(beats)]
    else:
        # Keep both a rhythmic and a melodic choice available after the first
        # themes are exhausted. Enumerate new motifs without storing old scores.
        offset=index-len(patterns)*3
        for count in (3,4,5):
            meters=[p for p in patterns if len(p)==count]
            contours=other_contours(count)
            if offset<len(meters)*len(contours):
                pitch_id,rhythm_id=divmod(offset,len(meters))
                beats,notes=meters[rhythm_id],contours[pitch_id]
                break
            offset-=len(meters)*len(contours)
        else:
            return None
    return beats,notes


def compose(book):
    # The harmonics excerpt supplies the pitch ratios. The phrase, its beat
    # constraints and a chosen fundamental are explicitly the subject's construction.
    card='music-string-2'
    if card not in book.get('reading', {}):
        return None
    index=book.get('next_phrase',0)
    pattern=_phrase_pattern(index)
    if pattern is None:
        return None
    beats,notes=pattern
    motif=[dict(beats=b,harmonic=h) for b,h in zip(beats,notes)]
    # In the answer phrase, stretch the opening by one beat borrowed from
    # a later note where possible, and resolve the final note to the fundamental.
    variation=[dict(n) for n in motif]
    donor=next((n for n in variation[1:] if n['beats']>1),None)
    if donor:
        donor['beats']-=1
        variation[0]['beats']+=1
    variation[-1]['harmonic']=1
    if variation==motif:
        variation[-2]['harmonic']=1+variation[-2]['harmonic']%4
    book['next_phrase']=index+1
    source = book['reading'][card]['source']
    material_card = shelf()[card]
    return dict(kind='compose_phrase',domain='invented_music',source=source,
                fundamental_hz=220,motif=motif,variation=variation,
                operation_trace=dict(operation='compose_phrase', inputs=[
                    dict(kind='reference_excerpt', id=card, source_id=source, url=material_card['url'],
                         quote=unit['text']) for unit in material_card['units'][:6]],
                    result=dict(status='invented_phrase_composed', fundamental_hz=220,
                                motif=motif, variation=variation)),
                text='用读过的谐波关系写一个八拍动机，音高按基频的'+
                     '、'.join(map(str,notes))+'倍，时值为'+'、'.join(map(str,beats))+'拍，再写等长的回应句。')


def later_study(book, *, preview=False):
    # A preview can add one source-index entry and advance a creative counter.
    # The readings, prior certificate and other retained experiences are read only.
    target = {**book, 'source_index': dict(book.get('source_index', {}))} if preview else book
    compared = compare_readings(target)
    if compared:
        return compared
    prefer_music = target.get('next_phrase', 0) <= target.get('next_game', 0)
    first, second = (compose, investigate) if prefer_music else (investigate, compose)
    return first(target) or second(target)


def cue_appraisal(prior, source_group, record, index):
    related = [row for row in prior['receipts'] if row['used'] and row['source_group'] == source_group]
    concern = recall_pressure(record, index)
    pressure = concern['pressure']
    attributable = sum(row['attributable'] for row in related)
    familiarity = max(len(related), prior['independent_used_groups'])
    expected_progress = pressure * prior['value'] * (1. + attributable) / (1. + len(related))
    exploration = .08 * pressure / (1. + familiarity)
    return dict(**concern, familiarity=familiarity,
                expected_progress=expected_progress, exploration=exploration,
                exploration_scale=.08, value=expected_progress+exploration)


def natural_study_appraisal(event):
    # An available comparison adds a source index; a creative turn supplies a
    # new construction or observed computation. Each publishes one result.
    information = .04 if event and event['kind'] == 'compare_readings' else .035 if event else 0.
    return dict(kind=event['kind'] if event else None, new_results=int(event is not None),
                information_prior=information, value=information)


def acquired_recall(kernel, session, state, book, now):
    """Try one verified, new cue for an unresolved source-bound reading."""
    items = state.get('acquired_materials', {}).get('items', {})
    tried = book.setdefault('acquired_recall_attempts', {}) if items else {}
    rejected = []
    history = book.get('attention_history') or [{}]
    if not items or history[-1].get('activity') == 'recall_with_acquired_material':
        return None, rejected
    from psyche.resident_acquired_material import verify_material

    prior = forecast(state, SOURCE_BOUND_RECALL, RECALL_EXCERPT)
    reasoning = None
    candidates = []
    cards = shelf()
    for experience_id, item in items.items():
        card_id, source = item.get('card_id'), item.get('source_id')
        card = cards.get(card_id)
        record = book.get('reading', {}).get(card_id)
        index = item.get('unit_index')
        if (not card or not record or record['source'] != source or type(index) is not int
                or not 0 <= index < min(len(card['units']), len(record['trials']))
                or record['trials'][index]['correct']):
            continue
        unit = card['units'][index]
        expected = unit['object']
        left, right = unit['text'].split(expected, 1)
        prompt = left + '〔空〕' + right
        if item.get('prompt') != prompt:
            continue
        raw_cue = item.get('cue')
        cue = raw_cue.strip() if isinstance(raw_cue, str) else ''
        signature = ident([card_id, source, index, prompt, cue])
        if signature in tried:
            continue
        trace = dict(experience_id=experience_id, receipt_id=item.get('receipt_id'), source_id=source,
                     card_id=card_id, unit_index=index, prompt=prompt, cue=cue)
        if (not cue or cue in prompt or expected in cue
                or not any(cue in other['text'] for number, other in enumerate(card['units']) if number != index)):
            rejected.append(dict(**trace, reason='no_new_answer_free_cue'))
            tried[signature] = 'no_new_answer_free_cue'
            continue
        if not verify_material(kernel, item):
            rejected.append(dict(**trace, reason='material_verification_failed'))
            continue
        if reasoning is None:
            reasoning = kernel.reasoning.state(session)
        world = card['topic']
        anchors = [(memory_id, memory) for memory_id, memory in reasoning['memories'].items()
                   if source in memory['sources'] and memory['world'] == world
                   and cue in memory['quote']
                   and not (memory['quote'].startswith(left) and memory['quote'].endswith(right))
                   and memory['head'][1:] not in reasoning.get('disputed', {})]
        source_group = ident([source, card_id, index])
        appraisal = cue_appraisal(prior, source_group, record, index)
        candidates.append(dict(item=item, index=index, card_id=card_id, source=source,
                               signature=signature, trace=trace, appraisal=appraisal, left=left,
                               right=right, expected=expected, world=world, anchors=anchors,
                               source_group=source_group))
    if candidates:
        chosen = max(candidates, key=lambda candidate: candidate['appraisal']['value'])
        natural = later_study(book, preview=True)
        natural_appraisal = natural_study_appraisal(natural)
        if chosen['appraisal']['value'] < natural_appraisal['value']:
            rejected.extend(dict(**candidate['trace'], reason='weaker_than_available_native_activity',
                                 appraisal=candidate['appraisal'], natural_appraisal=natural_appraisal)
                            for candidate in candidates)
            return None, rejected
        item, index, card_id, source = (chosen[key] for key in ('item', 'index', 'card_id', 'source'))
        signature, trace, left, right, expected, world, anchors, source_group = (
            chosen[key] for key in ('signature', 'trace', 'left', 'right', 'expected', 'world',
                                    'anchors', 'source_group'))
        record = book['reading'][card_id]
        prompt = trace['prompt']
        experience_id = trace['experience_id']
        ordinary_source, used_index = ordinary_recall_source(book, source, left)
        encoded_rules = _rule_reader(kernel,session,reasoning,source,world,now)
        rereading = record.get('last_rereading')
        direct = recall_excerpt(reasoning, source, world, left, right, now, 0.,encoded_rules=encoded_rules,
                                rereading=rereading)
        ordinary = direct if ordinary_source == source else None
        direct_matches = direct == expected
        paths = []

        def linked_support(memory_id, memory):
            target_refs = set(memory.get('term_refs', ()))
            support = 0.
            for anchor_id, anchor in anchors:
                shared = target_refs.intersection(anchor.get('term_refs', ()))
                if not shared or anchor_id == memory_id:
                    continue
                association = len(shared) / len(target_refs)
                weight = min(.12, .12 * association * strength(anchor, now))
                paths.append(dict(anchor=anchor_id, target=memory_id, shared_term_refs=sorted(shared),
                                  support=weight))
                support = max(support, weight)
            return support

        answer = recall_excerpt(reasoning, source, world, left, right, now, 0.,
                                cue_support=linked_support,encoded_rules=encoded_rules,rereading=rereading)
        helped = not direct_matches and answer == expected
        status = ('recalled_with_cue' if helped else
                  'already_recalled_without_cue' if direct_matches else 'still_not_recalled')
        natural_choice = ({key: natural[key] for key in ('kind', 'domain', 'cards', 'source', 'moves')
                           if key in natural} if natural else None)
        observation_id = 'native_cue_' + ident([session, signature])
        receipt = dict(id=observation_id, at=now, **trace,
                       measurement='source_bound_recall_with_verified_cue',
                       response=answer, without_cue_response=direct, result=status,
                       goal_was_met=answer==expected, newly_helped=helped)
        application = item.get('id') or experience_id
        record_usage(state, method=SOURCE_BOUND_RECALL, goal_kind=RECALL_EXCERPT, receipt=receipt,
                     used=True, advanced=answer == expected, attributable=helped, source_group=source_group,
                     application=application)
        baseline = dict(id=observation_id+'_without_cue', paired_receipt_id=observation_id,
                        at=now, **trace, measurement='same_state_computation_without_cue',
                        response=direct, goal_was_met=direct_matches)
        record_usage(state, method=SOURCE_BOUND_RECALL, goal_kind=RECALL_EXCERPT, receipt=baseline,
                     used=False, advanced=direct_matches, source_group=source_group, application=application)
        tried[signature] = status
        event = dict(kind='recall_with_acquired_material', card=card_id, source=source, world=world,
                     prompt=prompt, unit_index=index, receipt_id=item.get('receipt_id'),
                     experience_id=experience_id, artifact=item.get('artifact'), sha256=item.get('sha256'),
                     origin=item.get('origin'), natural_choice=natural_choice,
                     means_receipt_id=observation_id, baseline_receipt_id=baseline['id'],
                     method_forecast={key: prior[key] for key in (
                         'value', 'independent_used_groups', 'independent_baseline_groups',
                         'attributed_advances', 'unattributed_advances')},
                     route_appraisal=dict(material=chosen['appraisal'], natural=natural_appraisal),
                     unselected_routes=[
                         dict(kind='independent_recall', source_id=ordinary_source,
                              used_source_index=used_index, recalled=ordinary),
                         dict(kind='ordinary_spaced_review', due_at=record['trials'][index]['due']),
                     ] + [dict(kind='other_verified_cue', appraisal=candidate['appraisal'], **candidate['trace'])
                          for candidate in candidates if candidate is not chosen],
                     operation_trace=dict(operation='recall_with_acquired_material',
                         inputs=[dict(kind='verified_companion_excerpt', **trace)],
                         result=dict(status=status, recalled=answer, direct_recalled=direct,
                                     baseline_source_id=source, ordinary_recalled=ordinary,
                                     cue_helped=helped, cue_paths=paths,
                                     cue_support=max((path['support'] for path in paths), default=0.),
                                     new_evidence=False)),
                     text='用已有材料里的另一段原文作为线索，尝试回想同一处内容。')
        return event, rejected
    return None, rejected


def exploration_appraisal(state, drives, persistence, now, *, candidate=None):
    book = state.get('private_study', {})
    traces = [(entry,weight) for entry in book.get('exploration_attention',book.get('attention_history',()))
              if (weight := _attention_weight(now,entry['at']))]
    attention = state.get('quiet_memory', {})
    focuses = attention.get('history', ())
    focus = 0.
    if focuses and focuses[-1]['id'] in attention.get('active', ()):
        focus = focuses[-1]['score'] * focus_carry(focuses[-1], now)
    competing = dict(repose=drives.thanatos_nirvana, current_focus=persistence * focus,
                     recent_study=persistence * max((w for _, w in traces), default=0.))
    holding = max(competing.values())
    def score(option):
        kind = option['kind'] if option else None
        topic = (option.get('world') or option.get('topic') or option.get('domain') or kind) if option else None
        by_source, unbound = {}, []
        for entry,weight in traces:
            if topic and entry['topic']==topic:
                if entry.get('source'):
                    by_source.setdefault(entry['source'],[]).append(weight)
                else:
                    unbound.append(weight)
        grouped = [{'source':source,'episodes':len(weights),'weight':sum(
            weight*.5**index for index,weight in enumerate(sorted(weights,reverse=True)))}
            for source,weights in by_source.items()]
        repetition = sum(unbound)+sum(group['weight'] for group in grouped)
        pressure = repetition
        exposure = {}
        competing_here = competing
        if option and 'activity_context' in option:
            # One completed episode can share a method, a problem, or both.
            # Term and receipt IDs alone must not manufacture fresh problems.
            method_load = context_load = route_load = 0.
            recent_method = 0.
            context = option['activity_context']
            for entry, weight in traces:
                same_method = entry['activity'] == kind or (kind == 'solve_game' and entry['activity'] == 'game_unresolved')
                if same_method:
                    method_load += weight
                    if option.get('compare_method_effort'):
                        recent_method += accessibility(1., now - entry['at'], RECENT_EFFORT_HALF_LIFE)
                if entry.get('activity_context', entry.get('source')) == context:
                    context_load += weight
                    if same_method:
                        route_load += weight
            # A familiar problem still has something to teach through a fresh method.
            pressure = route_load + .5 * context_load / (1. + context_load)
            exposure = dict(method_load=method_load, context_load=context_load, route_load=route_load)
            if option.get('compare_method_effort'):
                exposure['recent_method_effort'] = min(8., recent_method)
            latest = max((entry['at'] for entry, _ in traces), default=None)
            recovery = accessibility(1., now - latest, RECENT_EFFORT_HALF_LIFE) if latest is not None else 0.
            competing_here = dict(competing, recent_study=persistence * recovery)
        holding_here = max(competing_here.values())
        curiosity = drives.eros_curiosity / (1. + pressure)
        if option and option.get('revisit'):
            curiosity *= max(0., min(1., .85 + option['investment']))
        return dict(eligible=bool(option and curiosity > holding_here), kind=kind, topic=topic,
                    curiosity=curiosity, holding=holding_here, drive_curiosity=drives.eros_curiosity,
                    competing=competing_here,repetition=repetition, **exposure,
                    repetition_source_count=len(grouped),repetition_unbound_episodes=len(unbound),
                    repetition_sources=sorted(grouped,key=lambda group:-group['weight'])[:_READING_APPRAISAL_LIMIT])

    if candidate is not None:
        return score(candidate)
    readings = [dict(kind='study_reading', world=entry['card']['topic'], card=entry['card']['id'],
                    investment=entry['investment'],revisit=entry['revisit'],source=entry['source'],
                    tie_break=entry.get('tie_break'))
                for entry in reading_options(state, book, now)]
    evaluated_readings = [(option,score(option)) for option in readings]
    qualified, disqualified = [], []
    for option, appraisal in evaluated_readings:
        if not option['revisit'] and not appraisal['eligible']:
            continue
        row = dict(card=option['card'],source=option['source'],investment=option['investment'],
                   curiosity=appraisal['curiosity'],holding=appraisal['holding'],eligible=appraisal['eligible'])
        (qualified if appraisal['eligible'] else disqualified).append(row)
    reading_appraisals = dict(evaluated_count=len(readings),eligible_count=len(qualified),
        ineligible_count=len(readings)-len(qualified),ineligible_reread_count=len(disqualified),
        eligible=qualified[:_READING_APPRAISAL_LIMIT],ineligible_rereads=disqualified[:_READING_APPRAISAL_LIMIT])
    if drives.eros_curiosity <= holding:
        return dict(score(None),reading_appraisals=reading_appraisals)
    other = later_study(book, preview=True)
    evaluated = [*evaluated_readings, (other,score(other))] if other else evaluated_readings
    eligible = [(option, appraisal) for option, appraisal in evaluated if appraisal['eligible']]
    pool = eligible or evaluated or [(None,score(None))]

    def value(pair):
        return pair[1]['curiosity'] * (pair[0] or {}).get('investment',.42)

    chosen, appraisal = max(pool,key=value)
    selected = dict(appraisal,selected_card=chosen.get('card') if chosen else None,
                eligible_readings=[option['card'] for option, _ in eligible if 'card' in option],
                available_activity=other['kind'] if other else None,reading_appraisals=reading_appraisals)
    tie = chosen.get('tie_break') if chosen and appraisal['eligible'] else None
    if tie:
        finalists = list(dict.fromkeys(option['source'] for option,item in eligible
            if option.get('tie_break') and option['tie_break']['comparison']==tie['comparison']
            and value((option,item))==value((chosen,appraisal))))
        if len(finalists)>1:
            selected['reading_tie_break'] = dict(tie,finalist_sources=finalists[:_READING_APPRAISAL_LIMIT],
                                                 finalist_count=len(finalists))
    return selected


def wants_exploration(state, drives, persistence, now, *, candidate=None):
    return exploration_appraisal(state, drives, persistence, now, candidate=candidate)['eligible']


def advance(kernel,session,state,now, *, drives=None, persistence=0., why_probe=None):
    restore_exploration_attention(kernel,session,state,now)
    book=state.get('private_study',{})
    if drives is None and book.get('next_at', 0.) > now:
        return None
    exploration = exploration_appraisal(state, drives, persistence, now) if drives is not None else None
    exploring = exploration is None or exploration['eligible']
    event=revisit_question(state,book,kernel,session)
    reading_due = scheduled_reading_due(book, now)
    check = private_exploration.reading_check(book, shelf(), material) if not reading_due else None
    check_appraisal = (exploration_appraisal(state, drives, persistence, now,
                        candidate=dict(kind='study_reading', world=check[1]['topic']))
                       if check and drives is not None else None)
    reading_check_ready = check and (check_appraisal is None or check_appraisal['eligible'])
    if event is None:
        preview = why_probe.preview if why_probe else private_exploration.opportunity
        why = preview(kernel,session,state,book,now)
        if why and why['kind'] == 'private_why_revision':
            event = why
        elif why and not (reading_due or reading_check_ready):
            appraisal = (exploration_appraisal(state, drives, persistence, now, candidate=why)
                         if drives is not None else None)
            if appraisal is None or appraisal['eligible']:
                event, exploration = why, appraisal
        if event:
            # The preview can survive a few adjacent idle polls. Recheck
            # against the current archive before adopting a cached comparison.
            if why_probe:
                confirmed = why_probe.refresh(kernel,session,state,book,now)
                if (not confirmed or confirmed['kind'] != event['kind']
                        or confirmed['hypothesis']['id'] != event['hypothesis']['id']):
                    event = None
                else:
                    event = confirmed
            if event:
                private_exploration.retain(book, event)
    if event is None:
        if reading_check_ready:
            hypothesis, card = check
            event = work_on_readings(kernel,session,state,book,now,check_card=card)
            event['hypothesis_check_id'] = hypothesis['id']
            event['operation_trace']['result']['hypothesis_check_id'] = hypothesis['id']
            exploration = check_appraisal
        if event is None:
            reading_selected = exploring and (exploration is None or bool(exploration.get('selected_card')))
            event=work_on_readings(kernel,session,state,book,now,new_reading=reading_selected,
                                   choice_appraisal=exploration if reading_selected else None)
    rejected = []
    if event is None and exploring:
        event,rejected=acquired_recall(kernel,session,state,book,now)
    if event is None and exploring:
        event=later_study(book)
    if event is None:
        return None
    event['activity_origin'] = 'internal_study'
    kind = event['kind']
    reason = {'revisit_question':'changed_question_basis', 'test_reading':'spaced_recall_due',
              'private_why_revision':('reexamined_original_comparison' if not
                  event.get('operation_trace', {}).get('result', {}).get('independently_received')
                                      else 'new_independent_observation'),
              'recall_with_acquired_material':'verified_cue_selected'}.get(kind)
    if reason is None:
        if event.get('hypothesis_check_id'):
            reason = 'distinguishing_observation_available_in_reading'
        else:
            reason = 'curiosity_outweighed_competing_attention' if exploration else 'scheduled_study_opportunity'
    event['motivation_basis'] = dict(activity=kind, reason=reason, exploration=exploration)
    if rejected:
        event['acquired_material_rejections'] = rejected
    if drives is None:
        book['next_at'] = now + 90.
        book.pop('next_at_cycle', None)
    _remember_study_attention(kernel,session,book,event,now)
    state['private_study']=book
    kernel.save(session,state,'private_study_advanced',event)
    if event.get('kind')=='revisit_question' and event.get('operation_trace',{}).get('result',{}).get('new_evidence'):
        # New sourced material may reopen a prior answer for consideration.
        # reconcile only updates the kernel's pending decision; it does not send.
        kernel.meaning.reconcile(session)
    return dict(action='private_study',handled=True,model_calls=0,**event)
