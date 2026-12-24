"""Appraise adopted experience using the existing individual and affect ledger.

This is a computational appraisal, not a measurement of human consciousness.
Language can symbolize the chosen appraisal; it cannot author its causes.
"""
import time

from psyche import kernel_communication_affect, kernel_preferences


def appraise(kernel, state, need, claims, *, novel=(), preference='unspecified', session=None):
    previous = need.get('affective_basis')
    if previous:
        return previous
    own = state.get('self_id')
    person = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
    values = [r for r in kernel.social.active(state, 'values') if r['subject'] == own]
    orientations = {r['value'] for r in values}
    relationships = [r for r in kernel.social.active(state, 'relationship')
                     if r['subject'] == own and r['value'] == person]
    engine = getattr(kernel.orch, 'situation_engine', None)
    if engine is None:
        return None
    from psyche.situation_engine import AffectState

    store = engine.store
    now = time.time()
    drives = kernel.orch.id_engine.state.drives
    curiosity = drives.eros_curiosity if 'understanding' in orientations else 0.
    connection = drives.eros_connection if 'connection' in orientations else 0.
    gain = len(novel) / (1 + len(novel))
    # Changed understanding is an actual encounter outcome, not a sentiment
    # guessed from the peer's wording. Replays never reward it twice.
    superseded = [c for c in state.get('assertions', []) if c.get('superseded_by') in novel]
    source = 'kernel_encounter:' + need['source_id']
    deltas = (.12 * gain * curiosity + .06 * connection * bool(relationships),
              .15 * gain * curiosity, -.06 * gain * curiosity)
    with store.db._get_connection() as conn:
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        settlement = store.apply_observed_event(conn, source_event_id=source, owner_key=person or '',
            event_type='adopted_understanding', deltas=deltas, now_ts=now)
    if settlement:
        before = AffectState.from_dict(settlement['before'])
        after = AffectState.from_dict(settlement['after'])
    else:
        before = after = store.load_affect_state(now)
    recall = (kernel.relational_affect.internal_feeling(session, now, source_id=need['source_id'])
              if session is not None else None)
    caution = after.social_caution
    if recall:
        # A recalled feeling can color this encounter without becoming evidence
        # about the listener or being deposited again into the affect ledger.
        feeling = recall['feeling']
        caution = max(0., min(1., caution + .5 * (feeling['discomfort'] - feeling['pleasure'])))
    bond = kernel_communication_affect.relationship(
        state, person, person=kernel_communication_affect.bound_participant(kernel, session))
    obstruction = kernel_communication_affect.frustration(state, person, now, bound_person=bond['person'])
    connection_weight = connection * (1 + bool(relationships) + .4 * bond['closeness']) * (1 - caution)
    curiosity_weight = curiosity * gain * (1. + .3 * after.arousal)
    feedback = state.get('experienced_communication', {}).get('events', {}).get(need['source_id'], {})
    own_resonance = next((episode.get('resonance', {}) for episode in state.get('perspective_encounters', {}).values()
                          if need['source_id'] in episode.get('cues', ())
                          and episode.get('resonance', {}).get('status') == 'provisional'), {})
    qualities = [row.get('activation') for row in feedback.get('qualities', {}).values()]
    qualities.extend(row['preference'].get('activation') for row in own_resonance.get('identifications', ())
                     if row.get('preference') and not row['correction_sources'])
    preferences = kernel_preferences.appraise(None, state, qualities)
    empathy = .18 * connection_weight * own_resonance.get('strength', 0.)
    investment = connection_weight + curiosity_weight + empathy + .15 * preferences['contribution'] + .25 * after.valence
    investment -= bond['reserve'] + .35 * obstruction['level']
    # Affect changes how much of an adopted encounter is chosen for contact.
    # It cannot turn a plan into a completed act or override an explicit pause.
    if preference in ('silence', 'ask_first'):
        mode = 'retain_for_later'
    elif caution > investment:
        mode = 'careful_acknowledgment'
    elif connection_weight + curiosity_weight:
        mode = 'engaged_acknowledgment'
    else:
        mode = 'factual_acknowledgment'
    appraisal = {'owner': 'kernel', 'source_ids': [need['source_id']],
        'claim_ids': [c['id'] for c in claims], 'revised_claim_ids': [c['id'] for c in superseded],
        'persona_sources': list(dict.fromkeys(r['source_id'] for r in values + relationships)),
        'relationships': [r.get('label') for r in relationships],
        'objects': list(dict.fromkeys(next((a['value'] for a in state.get('assertions',[]) if a['subject']==c['subject'] and a['predicate']=='name' and a['status']=='active'),state['entities'].get(c['subject'],{}).get('name',''))
                    for c in claims if not state['entities'].get(c['subject'],{}).get('role'))),
        'before': before.to_dict(), 'after': after.to_dict(), 'ledger_source': source,
        'decision': mode, 'basis': {'curiosity': curiosity, 'connection': connection,
                                   'knowledge_gain': gain, 'connection_weight': connection_weight,
                                   'relationship': bond, 'frustration': obstruction},
        'disposition': {'curiosity': curiosity_weight, 'affiliation': connection_weight,
                        'caution': caution, 'investment': investment, 'empathic_attention': empathy},
        'interpretation': 'kernel appraisal of adopted experience; not inferred peer emotion'}
    if preferences['reasons']:
        appraisal['basis']['preferences'] = preferences
    if feedback:
        appraisal['basis']['communication_receipt'] = feedback['source']
    if own_resonance:
        appraisal['basis']['own_empathic_experience'] = [link['self_receipt'] for link in own_resonance['links']]
        appraisal['basis']['own_empathic_identifications'] = own_resonance.get('identifications', [])
    if recall:
        appraisal['basis']['internal_feeling_source'] = recall['id']
    need['affective_basis'] = appraisal
    return appraisal


def selected_meaning(appraisal):
    """A small semantic specification, not a finished conversational reply."""
    if not appraisal or appraisal['decision'] != 'engaged_acknowledgment':
        return None
    parts = []
    if appraisal['disposition']['curiosity']:
        topic='、'.join(appraisal.get('objects',[])) or '本次新了解的内容'
        parts.append('对'+topic+'有好奇和兴趣')
    if appraisal['relationships'] and appraisal['disposition']['affiliation']:
        parts.append('对与这位已有关系的对话者交流感到亲近')
    return '当下交流评价（轻度，不是强烈情绪）：' + '；'.join(parts) if parts else None
