"""Make native study operations available to the resident's shared chooser."""

import json
import re
import time

from psyche import private_exploration, private_study as study, virtual_touch
from psyche.grounded_reasoning import ident, incorporate, initial


_MUSIC_CARD = 'music-string-2'
_SCOPE = 'conversation'


def _sources(kernel, session, book, now):
    sources = sorted({card['source'] for card in book.get('reading', {}).values() if card.get('source')})
    if not sources:
        return set()
    with kernel.db._get_connection() as conn:
        placeholders = ','.join('?' for _ in sources)
        rows = conn.execute("""SELECT source FROM reasoning_inbox
            WHERE session=? AND status='integrated' AND received<=?
            AND origin IN ('contact_observation','private_reading')
            AND source IN (""" + placeholders + ')', (session, now, *sources))
        return {source for (source,) in rows}


def _proposal(kind, topic, targets, token, *, readiness, relevance, cost, appraisal,
              information=.55, **operation):
    curiosity = appraisal['curiosity']
    interrupted_focus = appraisal['holding']
    method_load = appraisal.get('method_load', 0.)
    method_cost = .12 * method_load / (1. + method_load)
    competing = appraisal.get('competing')
    proposal = dict(
        kind=kind, scope=_SCOPE, basis=ident([kind, token]), targets=list(targets), topic=topic,
        readiness=readiness, relevance=relevance, preference=.38 * curiosity,
        cost=cost + .35 * interrupted_focus + method_cost, method_cost=method_cost,
        appraisal={'certainty': .80 if operation.get('source_id') else .65,
                   'control': .95, 'information': information},
        activity_context=appraisal['activity_context'],
        exploration_exposure={key: appraisal[key] for key in
                              ('method_load', 'context_load', 'route_load', 'recent_method_effort') if key in appraisal},
        **operation,
    )
    if competing:
        proposal['study_recovery'] = dict(sustained=max(competing['repose'], competing['current_focus']),
                                          recent=competing['recent_study'])
    return proposal


def _preview(kernel, session, state, book, now, drives, persistence):
    cards = study.shelf()
    known = book.get('reading', {})
    integrated = _sources(kernel, session, book, now)

    def affect(kind, topic, context, **extra):
        candidate = dict(kind=kind, world=topic, activity_context=context, **extra)
        assessment = (study.exploration_appraisal(state, drives, persistence, now, candidate=candidate)
                      if drives is not None else dict(curiosity=0., holding=0.))
        return dict(assessment, activity_context=context)

    # Each eligible shelf source is a separate action. The existing appraisal
    # describes why it is relevant, and the resident decides what to do next.
    for entry in study.reading_options(state, book, now, include_low_investment=True):
        card = entry['card']
        card_id, topic = card['id'], card['topic']
        source = entry['source']
        if source is not None and source not in integrated:
            continue
        prior = entry['basis']['last_read_at']
        appraisal = affect('study_reading', topic, source or card_id, revisit=entry['revisit'], investment=entry['investment'])
        yield _proposal('study_reading', topic, [card_id, *([source] if source else [])],
                        [card_id, source, prior], readiness=.16,
                        relevance=min(.27, .30 * entry['investment']), cost=.16,
                        appraisal=appraisal, information=.30 if source else .85,
                        card_id=card_id, source_id=source, review_gap=entry['review_gap'],
                        positive_investment=entry['investment'] > 0.)

    for card_id, record in known.items():
        if card_id not in cards or record['source'] not in integrated:
            continue
        topic = cards[card_id]['topic']
        source = record['source']
        for index, trial in enumerate(record['trials'][:len(cards[card_id]['units'])]):
            if trial['due'] > now:
                continue
            yield _proposal('study_review', topic, [card_id, source],
                            [card_id, source, index, trial['due']], readiness=.24,
                            relevance=.20, cost=.16, appraisal=affect('test_reading', topic, source),
                            card_id=card_id, source_id=source, unit_index=index)

    for need in state.get('needs', ()):
        review = study.revisit_question(state, book, kernel, session, need_id=need['id'], preview=True)
        if review:
            topic, source = review['topic'], review['source']
            yield _proposal('study_revisit', topic, [source], review['signature'],
                            readiness=.18, relevance=.24 if review['supported'] else .07, cost=.15,
                            appraisal=affect('revisit_question', topic, need['id']), need_id=need['id'], source_id=source)

    for first, second, first_card, _, _, _ in study._comparable_readings(book):
        sources = [known[first]['source'], known[second]['source']]
        if not all(source in integrated for source in sources):
            continue
        topic = first_card['topic']
        yield _proposal('study_comparison', topic, [first, second, *sources],
                        [first, second, sources], readiness=.17, relevance=.15, cost=.16,
                        appraisal=affect('compare_readings', topic, ident(sources)), cards=[first, second], source_id=sources[0])

    music_source = known.get(_MUSIC_CARD, {}).get('source')
    phrase = book.get('next_phrase', 0)
    if music_source in integrated and study._phrase_pattern(phrase) is not None:
        topic = 'invented_music'
        cue = study.composition_cue(book, music_source, now)
        activated_source = cue['remaining_relevance'] if cue else 0.
        yield _proposal('study_composition', topic, [_MUSIC_CARD, music_source],
                        [music_source, phrase], readiness=.24, relevance=.13 + activated_source, cost=.21,
                        appraisal=affect('compose_phrase', topic, music_source), information=.20,
                        source_id=music_source, phrase_index=phrase, reading_cue=cue)

    touch_source = known.get(virtual_touch.READING_CARD, {}).get('source')
    if touch_source in integrated and (station_offer := virtual_touch.installed_offer(kernel, session)):
        tile_appraisals = {}
        for tile, point, site in virtual_touch.available(book):
            if tile not in tile_appraisals:
                tile_appraisals[tile] = affect('sample_virtual_surface', 'virtual_touch', tile)
            yield _proposal('study_virtual_touch', 'virtual_touch', [tile, site],
                            [station_offer, touch_source, site], readiness=.14, relevance=.07, cost=.18,
                            appraisal=tile_appraisals[tile], information=.65, learning_key='virtual_touch:contact',
                            source_id=touch_source, station_offer=station_offer, tile=tile, point=point)

    game = book.get('next_game', 0)
    if game < len(study.game_rules()):
        topic = 'invented_game'
        checked = book.get('last_game_probe', {})
        pending_check = checked.get('source') if checked.get('index') == game else None
        token = [game, pending_check] if pending_check else game
        if pending_check and (second := checked.get('followup', {}).get('source')):
            token.append(second)
        yield _proposal('study_investigation', topic, [], token,
                        readiness=.14, relevance=.07 + (.08 if pending_check else 0.), cost=.18,
                        appraisal=affect('solve_game', topic, ident(study.game_rules()[game])), game_index=game,
                        probe_source=pending_check)

    position = study.game_position(book)
    if position and book.get('compared_game_openings') != position[0]:
        index, rule = position
        context = ident(rule['moves'])
        yield _proposal('study_game_openings', 'invented_game', [context], [context, index],
                        readiness=.14, relevance=.07, cost=.18,
                        appraisal=affect('compare_game_openings', 'invented_game', context, compare_method_effort=True),
                        game_index=index)

    probe = study.game_probe_plan(book)
    if probe:
        context = ident(probe['moves'])
        yield _proposal('study_game_probe', 'invented_game', [context], probe,
                        readiness=.14, relevance=.07, cost=.18, information=.85,
                        appraisal=affect('check_game_prediction', 'invented_game', context, compare_method_effort=True),
                        game_probe=probe)

    why = private_exploration.opportunity(kernel, session, state, book, now)
    if why:
        topic, source = why['topic'], why['source']
        priority = .21 if why['kind'] == 'private_why_revision' else .10
        hypothesis = why['hypothesis']
        trace = why['operation_trace']['result']
        yield _proposal('study_reflection', topic, [source] if source else [],
                        [hypothesis['id'], trace['status'], hypothesis.get('revisions')],
                        readiness=.13, relevance=priority, cost=.17,
                        appraisal=affect(why['kind'], topic, hypothesis['id']), source_id=source)


def propose_activities(kernel, session, state, now, drives, persistence):
    """Read the existing study ledger and offer operations without performing them."""
    book = state.get('private_study') or {}
    if book.get('exploration_attention') is None:
        # Migration only enters the preview snapshot. The older stored session
        # must not lose recent activity when it competes for the first time.
        book = dict(book)
        study._restore_study_attention(kernel, session, book, now)
        state = {**state, 'private_study': book}
    return list(_preview(kernel, session, state, book, now, drives, persistence))


def _reading_observation(kernel, session, event, now):
    """Project an admitted shelf resource by role without retaining prose."""
    source, topic = event['source'], event['world']
    with kernel.db._get_connection() as conn:
        row = conn.execute("""SELECT material,graph_json FROM information_intake_v1
            WHERE session_id=? AND source_id=? AND world=?
            AND origin IN ('private_reading','contact_observation')""", (session, source, topic)).fetchone()
    if not row or not row[1]:
        return None
    raw, graph = row
    knowledge = initial()
    knowledge['terms'] = kernel.reasoning.state(session)['terms']
    incorporate(knowledge, json.loads(graph), raw, source, topic, None, now)
    def pattern(head):
        atom = knowledge['atoms'].get(head)
        if not atom:
            return None, ()
        refs = [atom['predicate'], *atom['roles'].values()]
        if not all(isinstance(ref, str) and ref in knowledge['terms'] and
                   not knowledge['terms'][ref].get('unresolved') for ref in refs):
            return None, ()
        predicate = knowledge['terms'][atom['predicate']].get('label', '')
        return dict(predicate=predicate if re.fullmatch(r'[\w.:-]{1,96}', predicate) else atom['predicate'],
                    roles=atom['roles'], negative=atom['polarity'] == 'negative'), refs

    relations, rules, nodes = [], [], {}
    for memory in knowledge['memories'].values():
        # Existing scoped variable types are richer than the shared interchange
        # format. Keep their native reading record until they can be projected
        # without losing that domain constraint.
        if memory.get('variables') or source not in memory.get('sources', ()):
            continue
        conclusion, head_refs = pattern(memory['head'])
        if conclusion is None:
            continue
        premises, refs = [], set(head_refs)
        for item in memory['body']:
            premise, premise_refs = pattern(item)
            if premise is None:
                break
            premises.append(premise)
            refs.update(premise_refs)
        if len(premises) != len(memory['body']) or len(nodes.keys() | refs) > 48:
            continue
        if premises and len(rules) < 12 and len(premises) <= 8:
            rules.append(dict(premises=premises, conclusion=conclusion))
        elif not premises and len(relations) < 48:
            relations.append(dict(**conclusion, mode='reported'))
        else:
            continue
        for ref in refs:
            label = knowledge['terms'][ref].get('label', '').strip()
            nodes.setdefault(ref, dict(id=ref, **({'label': label} if 0 < len(label) <= 96 else {})))
    return dict(objects=[nodes[ref] for ref in sorted(nodes)], relations=relations, rules=rules) if relations or rules else None


def _game_observation(action, plan, measured):
    position = 'game_position:' + ident([plan['moves'], plan['position']])
    def outcome(wins):
        return 'game:winning' if wins else 'game:losing'
    relations = [dict(predicate='measured_outcome', mode='observed',
                      roles=dict(trial=action, position=position, outcome=outcome(measured['winning'])))]
    for prediction in plan['predictions']:
        relations.append(dict(predicate='forecast_outcome', mode='observed',
                              roles=dict(trial=action, position=position, model=prediction['source'],
                                         outcome=outcome(prediction['wins']))))
    if transfer := measured.get('transfer'):
        relations.append(dict(predicate='tested_model_at_another_position', mode='observed', roles=dict(
            initial_trial=transfer['initial_trial'], trial=action, model=transfer['initial_winner'],
            agreement='game:agrees' if transfer['agrees'] else 'game:disagrees')))
    return dict(cues=[action, position], objects=[dict(id=position, form=dict(kind='sequence',
                value=json.dumps(dict(moves=plan['moves'], remaining=plan['position']))))], relations=relations)


def perform_activity(kernel, session, offer, now):
    """Perform the exact offered native operation or recover its settled receipt."""
    action_id = offer['action_id']
    with kernel.lock:
        with kernel.db._get_connection() as conn:
            previous = conn.execute("""SELECT id,detail_json FROM kernel_transitions WHERE session_id=?
                AND kind='private_study_advanced' AND json_extract(detail_json,'$.shared_action_id')=?
                ORDER BY rowid LIMIT 1""", (session, action_id)).fetchone()
        if previous:
            receipt = json.loads(previous[1])
            if receipt['shared_basis'] != offer['basis'] or receipt['shared_result']['kind'] != offer['kind']:
                return None
            result = receipt['shared_result']
            if offer['kind'] == 'study_composition':
                result['work_id'] = 'work:' + previous[0]
            return result

        state = kernel.state(session)
        book = state.setdefault('private_study', {})
        study._restore_study_attention(kernel, session, book, now)
        current = next((candidate for candidate in _preview(kernel, session, state, book, now, None, 0.)
                        if candidate['kind'] == offer['kind'] and candidate['basis'] == offer['basis']), None)
        if current is None:
            return None
        kind = current['kind']
        if kind == 'study_reading':
            event = study.work_on_readings(kernel, session, state, book, now, selected_card=current['card_id'])
        elif kind == 'study_review':
            event = study.work_on_readings(kernel, session, state, book, now,
                                           selected_trial=(current['card_id'], current['unit_index']))
        elif kind == 'study_revisit':
            event = study.revisit_question(state, book, kernel, session, need_id=current['need_id'])
        elif kind == 'study_comparison':
            event = study.compare_readings(book, pair=tuple(current['cards']))
        elif kind == 'study_composition':
            event = study.compose(book)
        elif kind == 'study_virtual_touch':
            event = virtual_touch.sample(book, current['tile'], current['point'], action_id,
                                         current['source_id'], current['station_offer'])
        elif kind == 'study_investigation':
            event = study.investigate(book)
        elif kind == 'study_game_openings':
            event = study.compare_game_openings(book)
        elif kind == 'study_game_probe':
            event = study.check_game_prediction(book, current['game_probe'])
        else:
            event = private_exploration.opportunity(kernel, session, state, book, now)
            if event:
                private_exploration.retain(book, event)
        if not event:
            return None

        operation_result = event['operation_trace']['result']
        effect = 'observed'
        if kind == 'study_review':
            effect = 'success' if event['correct'] else 'failure'
        elif kind == 'study_composition':
            effect = 'success'
        elif kind == 'study_reading' and not event['previously_read']:
            effect = 'progress'
        result = dict(action_id=action_id, kind=kind, native_kind=event['kind'], completed_at=max(now, time.time()),
                      effect=effect, source_id=event.get('source') or current.get('source_id'),
                      targets=current['targets'], status=operation_result['status'])
        event['activity_context'] = current['activity_context']
        if kind == 'study_reading':
            event['activity_context'] = event['source']
            choice = event['voluntary_choice']
            choice.pop('tie_break', None)  # The shared chooser settles its own ties.
            if 'reading_opportunities' in offer:
                choice.update(options=offer['reading_opportunities'], option_count=len(offer['reading_opportunities']),
                              comparison_origin='shared_selection')
            else:
                choice['comparison_origin'] = 'execution_shelf'
            if observation := _reading_observation(kernel, session, event, now):
                result['semantic_event'] = observation
        elif kind == 'study_composition':
            result.update(motif=event['motif'], variation=event['variation'], fundamental_hz=event['fundamental_hz'])
        elif kind == 'study_virtual_touch':
            result['contact_reading'] = operation_result
            result['semantic_event'] = virtual_touch.observation(operation_result)
        elif kind == 'study_review':
            result['correct'] = event['correct']
        elif kind in ('study_investigation', 'study_game_openings'):
            result.update(source_id=action_id, game_index=current['game_index'], game_result=operation_result)
            if kind == 'study_investigation' and event.get('certificate'):
                models = book.setdefault('recent_game_models', [])
                models.append(dict(source=action_id, rule=event['certificate']))
                del models[:-2]
                if current.get('probe_source'):
                    probe = book['last_game_probe']
                    semantic = dict(cues=[], relations=[])
                    for field, trial in [('earlier_test', probe), ('followup_test', probe.get('followup'))]:
                        if not trial or not trial.get('source'):
                            continue
                        agrees = study.prediction(event['certificate'], trial['position']) == trial['winning']
                        operation_result[field] = dict(source=trial['source'], position=trial['position'], agrees=agrees)
                        semantic['cues'].append(trial['source'])
                        semantic['relations'].append(dict(predicate='checked_against_certificate', mode='observed',
                            roles=dict(trial=trial['source'], certificate=action_id,
                                       agreement='game:agrees' if agrees else 'game:disagrees')))
                    result['semantic_event'] = semantic
        elif kind == 'study_game_probe':
            probe = book['last_game_probe']
            recorded = probe['followup'] if current['game_probe'].get('transfer') else probe
            recorded['source'] = action_id
            result.update(source_id=action_id, game_index=current['game_probe']['index'], game_result=operation_result)
            result['semantic_event'] = _game_observation(action_id, current['game_probe'], operation_result)
        event.update(activity_origin='internal_study', shared_action_id=action_id, shared_basis=offer['basis'],
                     shared_result=result,
                     motivation_basis=dict(activity=event['kind'], reason='shared_action_selected'))
        study._remember_study_attention(kernel, session, book, event, now)
        with kernel.db._get_connection() as conn:
            kernel.save(session, state, 'private_study_advanced', event, connection=conn)
            if kind == 'study_composition':
                receipt_id, = conn.execute('SELECT id FROM kernel_transitions WHERE rowid=last_insert_rowid()').fetchone()
                result['work_id'] = 'work:' + receipt_id
        return result
