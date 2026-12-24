"""Evaluate social situations within an explicitly hypothetical subject scope."""

from psyche import relational_affect
from psyche.grounded_reasoning import ident


def _consequences(row, impact):
    feeling = dict(row['feeling'])
    scores = dict(row['choices'])
    consequences = {}
    if impact:
        responsibility = impact['self_responsibility']
        harm = responsibility * impact['harm_to_other']
        standard = impact['self_standard_gap']
        visibility = .35 + .65 * (row['effective_context']['audience'] == 'public')
        misstep = visibility * responsibility * impact['public_misstep']
        repair = impact['repair_possible']
        significance = .40 * harm + .32 * standard + .26 * misstep
        feeling['discomfort'] += (1. - feeling['discomfort']) * significance
        feeling['arousal'] += (1. - feeling['arousal']) * .45 * significance
        scores['reciprocate'] -= .28 * significance
        scores['acknowledge'] -= .18 * significance
        scores.update(repair_harm=.95 * harm * (.25 + .75 * repair),
                      reconsider_conduct=.64 * standard + .25 * harm * (1. - repair),
                      acknowledge_misstep=.78 * misstep)
        consequences = dict(impact=impact, responsibility_for_harm=harm,
                            self_standard_gap=standard, visible_misstep=misstep)
    return feeling, scores, consequences


def adopt(memory, source, encounter, received, disposition):
    scene = memory.setdefault('scenario', {'events': {}, 'people': {}})
    person = encounter['person']
    saved = scene['people'].get(person, {})
    previous = scene['events'].get(encounter['clarifies'])
    if encounter['signal'] == 'clarification' and not previous:
        raise ValueError('澄清需要引用本情景中已经发生的事件。')
    history = previous or saved
    settings = {name: value if value is not None else history.get(name, 0.)
                for name, value in (('affinity', encounter['affinity']), ('admiration', encounter['admiration']))}
    impact = previous['impact'] if previous else encounter['impact']
    profile = getattr(disposition, 'relational_affect_profile', None) or {}
    event = {key: encounter[key] for key in ('person', 'signal', 'context', 'audience', 'response_space')}
    if previous:
        event.update(clarifies=encounter['clarifies'], meaning=encounter['meaning'])
    event.update(id=source, text='', profile=profile, relationship=settings['affinity'],
                 configured_affinity=settings['affinity'], admiration=settings['admiration'])
    scene['ledger'], row = relational_affect.apply_event(scene.get('ledger', {}), event, received)
    scene['events'][source] = {**settings, 'impact': impact}
    if previous is None:
        scene['people'][person] = settings
    feeling, scores, consequences = _consequences(row, impact)
    result = dict(mode='hypothetical', person=person, encounter=source,
                  feeling=feeling, action_tendency=max(scores, key=scores.get), alternatives=scores,
                  interpretation=dict(hypothesis=row['interpretation']['hypothesis'],
                                      uncertainty=row['interpretation']['uncertainty']),
                  context=row['effective_context'], relationship=settings, consequences=consequences,
                  evidence=[source, *([encounter['clarifies']] if previous else [])])
    appraisal_id = 'appraisal:' + ident(source)
    return appraisal_id, result
