"""Concept-bound tendencies and source-bound revisions made by the subject."""

import math
import re
from unicodedata import normalize
from psyche.kernel_native_foundation import active_relation


NATIVE_TENDENCIES = {'温暖': .40, '美': .28, '健康': .35, '刺耳': -.24}
TENDENCY = 'preference_tendency'
BASELINE_SOURCES = ('native_preference', 'local_maintenance')


def quality_id(label):
    return normalize('NFKC', label).casefold().strip()


def _concept_entity(entity):
    return (entity.get('kind') == 'concept' and not entity.get('role') and not entity.get('reference_candidates')
            and entity.get('referent_kind') not in ('individual', 'event')
            and not entity.get('context', {}).get('world'))


def _matching_designations(state, surface):
    from psyche.concept_reference import ConceptReference

    entities = state.get('entities', {})
    matches = [eid for eid, entity in entities.items()
            if not entity.get('context', {}).get('world')
            and not entity.get('reference_candidates')
            and surface in {quality_id(text) for text in ConceptReference.forms(entity)}]
    parents = {row['value']: row['subject'] for row in state.get('relations', ())
               if row.get('predicate') == 'same_referent' and active_relation(state, row)}
    roots = []
    for eid in matches:
        seen = set()
        while eid in parents and eid not in seen and parents[eid] in entities:
            seen.add(eid)
            eid = parents[eid]
        roots.append(eid)
    return list(dict.fromkeys(roots))


def resolve_quality(state, label):
    """Resolve a literal quality or its already adopted designation."""
    surface = quality_id(label)
    if not surface:
        return None
    matches = _matching_designations(state, surface)
    if len(matches) != 1 or not _concept_entity(state['entities'][matches[0]]):
        return None
    concept = matches[0]
    source = next((row['source_id'] for row in reversed(state['entities'][concept].get('designations', ()))
                   if row.get('status') == 'active' and quality_id(row['text']) == surface), None)
    return {'concept': concept, 'heard': label, 'designation_source': source}


def _seed_concept(state, label, source):
    from psyche.local_cognitive_kernel import key

    entities = state.setdefault('entities', {})
    existing = _matching_designations(state, quality_id(label))
    if len(existing) == 1 and _concept_entity(entities[existing[0]]):
        entities[existing[0]]['preference_quality'] = True
        return existing[0]
    concept = 'object_' + key(['preference_quality', label])
    entities.setdefault(concept, {'id': concept, 'kind': 'concept', 'name': label,
                                  'referent_kind': 'category', 'source_id': source, 'preference_quality': True})
    return concept


def observe_quality(state, label, quote, *, new_source=None):
    """Bind an affirmative described property. A named third party is no quality."""
    mentions = list(re.finditer(re.escape(label), quote)) if label else []
    if not mentions or all(
        re.search(r'(?:不|没|非|无|未)[^，。！？、；,!?;]{0,7}$', quote[:m.start()])
        or re.search(r'(?:如果|假如|假设|假想|想象|设想)[^。！？；.!?;]*$', quote[:m.start()])
        for m in mentions
    ):
        return None
    existing = resolve_quality(state, label)
    if existing or not new_source or _matching_designations(state, quality_id(label)):
        return existing
    concept = _seed_concept(state, label, new_source)
    return {'concept': concept, 'heard': label, 'designation_source': new_source}


def _append_tendency(state, concept, weight, source, receipts=(), *, maintenance=None):
    from psyche.local_cognitive_kernel import key

    owner = state['self_id']
    identity = [owner, concept, source, receipts]
    if maintenance:
        identity.append(maintenance['operation_id'])
    relation_id = 'preference_' + key(identity)
    relations = state.setdefault('relations', [])
    if any(row.get('id') == relation_id for row in relations):
        return False
    for previous in relations:
        if (previous.get('predicate') == TENDENCY and previous.get('owner') == owner
                and previous.get('subject') == concept and previous.get('status') in ('active', 'removed')
                and (previous.get('source') in BASELINE_SOURCES if source in BASELINE_SOURCES
                     else previous.get('source') == source)):
            previous.update(status='superseded', superseded_by=relation_id)
    direction = 'undetermined' if weight is None else 'neutral'
    if weight:
        direction = 'approach' if weight > 0 else 'avoid'
    relations.append({'id': relation_id, 'owner': owner, 'subject': concept, 'predicate': TENDENCY,
                      'value': direction,
                      'strength': abs(weight) if weight is not None else 0., 'mode': 'kernel',
                      'status': 'removed' if weight is None else 'active', 'source': source,
                      'source_id': relation_id, 'evidence_refs': list(receipts)})
    if maintenance:
        relations[-1]['maintenance'] = maintenance
    return True


def seed(state):
    """Install the subject's four native tendencies once and import earlier revisions."""
    owner = state.get('self_id')
    if not owner or state.get('native_preferences_owner') == owner:
        return False
    for label, weight in NATIVE_TENDENCIES.items():
        concept = _seed_concept(state, label, 'native_preference')
        if concept:
            _append_tendency(state, concept, weight, 'native_preference')
    legacy = state.get('subject_preferences', {})
    history = legacy.get('history', ())
    current = legacy.get('current', {})
    for revision in [*history, *(row for row in current.values() if row not in history)]:
        concept = revision.get('concept') or _seed_concept(state, revision['label'], 'subject_revision')
        if concept:
            _append_tendency(state, concept, revision['weight'], 'subject_revision', tuple(revision['receipts']))
    state['native_preferences_owner'] = owner
    return True


def tendencies(state):
    baseline, learned = {}, {}
    owner = state.get('self_id')
    for relation in state.get('relations', ()):
        concept = relation.get('subject')
        if (not owner or relation.get('owner') != owner or relation.get('predicate') != TENDENCY
                or relation.get('status') not in ('active', 'removed') or relation.get('mode') != 'kernel'
                or relation.get('source') not in (*BASELINE_SOURCES, 'subject_revision')
                or not _concept_entity(state.get('entities', {}).get(concept, {}))):
            continue
        layer = learned if relation['source'] == 'subject_revision' else baseline
        layer[concept] = relation
    traits = {}
    for concept, relation in (baseline | learned).items():
        if relation['status'] == 'removed':
            continue
        entity = state['entities'][concept]
        traits[concept] = {'concept': concept, 'label': entity['name'], 'relation': relation['source_id'],
                           'source': relation['source'], 'receipts': relation['evidence_refs'],
                           'weight': relation['strength'] * (-1 if relation['value'] == 'avoid' else 1)}
        if 'maintenance' in relation:
            traits[concept]['maintenance'] = dict(relation['maintenance'])
    return traits


def maintain_baseline(kernel, session, *, concept_id, weight, operation_id, source_id):
    """Persist one operator edit through the running local kernel, never through chat."""
    if (any(not isinstance(value, str) or not value.strip() or len(value) > 256
            for value in (concept_id, operation_id, source_id))
            or weight is not None and (type(weight) not in (int, float)
                or not math.isfinite(weight) or not -1 <= weight <= 1)):
        raise ValueError('invalid_baseline_preference_operation')
    with kernel.lock:
        state = kernel.state(session)
        owner = state.get('self_id')
        if not owner:
            raise ValueError('baseline_preference_requires_initialized_subject')
        for row in state['relations']:
            operation = row.get('maintenance', {})
            if row.get('owner') == owner and operation.get('operation_id') == operation_id:
                if (row['subject'], operation['weight'], operation['source_id']) != (concept_id, weight, source_id):
                    raise ValueError('baseline_preference_operation_conflict')
                return {'relation_id': row['id'], 'applied': False}
        if not _concept_entity(state['entities'].get(concept_id, {})):
            raise ValueError('baseline_preference_requires_established_concept')
        seed(state)
        state['entities'][concept_id]['preference_quality'] = True
        operation = {'operation_id': operation_id, 'source_id': source_id, 'weight': weight}
        _append_tendency(state, concept_id, weight, 'local_maintenance', maintenance=operation)
        relation_id = state['relations'][-1]['id']
        kernel.save(session, state, 'baseline_preference_maintained',
                    {**operation, 'concept_id': concept_id, 'relation_id': relation_id})
        return {'relation_id': relation_id, 'applied': True}


def effective(card, state):
    """Expose a label view for inspection. Decisions use concept IDs."""
    return {quality_id(row['label']): row for row in tendencies(state).values()}


def appraise(card, state, qualities):
    traits = tendencies(state)
    reasons = {}
    for cue in qualities:
        resolution = resolve_quality(state, cue) if isinstance(cue, str) else cue
        if resolution and (concept := resolution.get('concept')) in traits:
            reasons.setdefault(concept, {**traits[concept], 'activation': resolution})
    reasons = list(reasons.values())
    return {'contribution': math.fsum(r['weight'] for r in reasons) / max(1, len(reasons)),
            'reasons': reasons}


def object_account(kernel, state, need, session):
    """Return the subject's attitude to one resolved object with owned grounds."""
    from psyche import object_preference

    expected = need.get('expected')
    reference = expected.get('ref') if isinstance(expected, dict) else None
    if not isinstance(reference, list) or len(reference) != 2 or reference[1] != 'object':
        return None
    target = reference[0]
    entity = state.get('entities', {}).get(target, {})
    label = entity.get('name')
    if not label or entity.get('role') or entity.get('context', {}).get('world'):
        return None
    if entity.get('reference_candidates'):
        return ('你问的是哪一个“' + label + '”？', [need['source_id']], {})
    home = kernel.continuity.home(session)
    own = state if home == session else kernel.state(home)
    trait = tendencies(state).get(target)
    current = object_preference.appraise(state, entity.get('preference_object') or target)
    shared = None
    if own is not state:
        shared_entity = own.get('entities', {}).get(target, {})
        canonical = entity.get('preference_object') or shared_entity.get('preference_object') or target
        shared = object_preference.appraise(own, canonical)
    readings = [current] if shared is None else [current, shared]
    direct = [row for reading in readings for row in reading['evidence']['direct']]
    indirect = [row for reading in readings for row in reading['evidence']['indirect'].values()]
    reported = [objects[target] for objects in state.get('social_object_evaluations', {}).values() if target in objects]
    refs = [need['source_id']]
    for row in (*direct, *(anchor for link in indirect for anchor in link['anchor_experiences'])):
        refs.extend([row['receipt_id'], row['source_id'], *row.get('required_sources', ())])
    refs.extend(link['association_id'] for link in indirect)
    refs.extend(row['source_id'] for row in reported)
    if trait:
        refs.extend([trait['relation'], *trait['receipts']])
    name = '“' + label + '”'
    pleasure = max(row['direct_channels']['pleasure'] for row in readings)
    discomfort = max(row['direct_channels']['discomfort'] for row in readings)
    direct_balance = pleasure - discomfort
    descriptions = [row for link in indirect for row in link['anchor_experiences']
                    if (row.get('context') or {}).get('kind') == 'description_response']
    if pleasure > .02 and discomfort > .02:
        text = '我接触过的' + name + '，有让我喜欢的地方，也有让我不舒服的地方。'
    elif direct_balance > .02:
        text = '按我自己的接触经历，我偏喜欢' + name + '。'
    elif direct_balance < -.02:
        text = '按我自己的接触经历，我对' + name + '有些排斥。'
    elif descriptions:
        pleasant = any(row['pleasure'] > .02 for row in descriptions)
        uneasy = any(row['discomfort'] > .02 for row in descriptions)
        if pleasant and uneasy:
            text = '关于' + name + '的描述有吸引我的地方，也有让我不舒服的地方。'
        elif pleasant:
            text = '目前听到的' + name + '的描述里，有吸引我的地方。'
        elif uneasy:
            text = '目前听到的' + name + '的描述里，有让我不太舒服的地方。'
        else:
            text = '我对' + name + '还没有形成鲜明的喜恶。'
    elif trait and trait['weight']:
        prefix = '现在我偏喜欢' if trait['weight'] > 0 else '现在我不太喜欢'
        text = prefix + name + '。'
    elif indirect or reported:
        text = '我记得别人对' + name + '的看法。我自己还没有形成明确的喜恶。'
    else:
        text = '我对' + name + '还没有形成明确的喜恶。'
    if trait and trait['weight'] * direct_balance < -.02:
        text += ('这和我原先的倾向有些冲突。' if trait['source'] in BASELINE_SOURCES
                 else '这和我从另外一些经历形成的倾向有些冲突。')
    return text, refs, {'object': target, 'baseline': trait, 'local': current, 'shared': shared,
                        'owner': state['self_id'], 'reported_evaluations': reported}


def _quality_evidence(state, event, concept, identity):
    bound = []
    for label, entry in event.get('qualities', {}).items():
        # New observations explicitly preserve a failed resolution. A later
        # alias resolution may explain older data only when it had no binding.
        if 'concept' in entry:
            if entry['concept'] == concept:
                bound.append(entry)
        elif label == identity:
            candidate = resolve_quality(state, entry['label'])
            if candidate and candidate['concept'] == concept:
                bound.append(entry)
    if len({entry['value'] for entry in bound}) == 1:
        return bound[0]
    return None


def revise(state, label, weight, receipts):
    """Retain a subject decision and the first-hand episodes supporting it."""
    identity = quality_id(label)
    if not identity or len(label) > 80 or (weight is not None and (
            isinstance(weight, bool) or not isinstance(weight, (float, int))
            or not math.isfinite(weight) or not -1 <= weight <= 1)):
        raise ValueError('invalid_subject_preference')
    sources = tuple(dict.fromkeys(receipts))
    episodes = state.get('experienced_communication', {}).get('events', {})
    resolution = resolve_quality(state, label)
    concept = resolution and resolution['concept']
    if not concept or not sources or any(not _quality_evidence(state, episodes.get(source, {}), concept, identity)
                                        for source in sources):
        raise ValueError('preference_revision_requires_firsthand_evidence')
    preferences = state.setdefault('subject_preferences', {'current': {}, 'history': []})
    if any(row['quality'] == identity and row['receipts'] == list(sources)
           for row in preferences['history']):
        return None
    canonical = state['entities'][concept]['name']
    identity = quality_id(canonical)
    revision = {'quality': identity, 'concept': concept, 'label': canonical, 'weight': weight, 'receipts': list(sources)}
    if not _append_tendency(state, concept, weight, 'subject_revision', sources):
        return None
    preferences['history'].append(revision)
    preferences['current'][identity] = revision
    return revision


def learn(card, state, event):
    """Compare a quality's value with repeated, independently received outcomes."""
    traits = tendencies(state)
    remembered = state.get('experienced_communication', {}).get('events', {})
    changes = []
    for concept in dict.fromkeys(quality.get('concept') for quality in event['qualities'].values()):
        if not concept:
            continue
        canonical = state['entities'][concept]['name']
        canonical_id = quality_id(canonical)
        consumed = {ref for row in state.get('subject_preferences', {}).get('history', ())
                    if row.get('concept') == concept or row['quality'] == canonical_id for ref in row['receipts']}
        used_targets = {remembered[ref]['target'] for ref in consumed if ref in remembered}
        evidence = [(row, basis['value']) for row in remembered.values() if row['target'] not in used_targets
                    if (basis := _quality_evidence(state, row, concept, canonical_id)) and basis['value']]
        # Multiple evaluations of the same performed gesture are one context.
        independent = {row['target']: (row, value) for row, value in evidence}
        if len(independent) < 2:
            continue
        observed = math.fsum(value for _, value in independent.values()) / len(independent)
        if observed == 0:
            continue
        previous = traits.get(concept, {}).get('weight', 0.)
        moved = .75 * previous + .25 * observed
        # Remove an established tendency that lost its functional weight. A
        # later group of observations can establish a tendency again.
        weight = None if (concept in traits and abs(moved) < .08) else moved
        change = revise(state, canonical, weight, [row['source'] for row, _ in independent.values()])
        if change:
            changes.append(change)
    return changes
