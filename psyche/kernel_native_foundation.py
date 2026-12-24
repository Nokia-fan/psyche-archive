"""The initial identity and orientation of the configured Phi subject."""


_SCHEMA = 1
_ORIGIN = 'native_foundation'
_PREFIX = 'phi_foundation_v1:'


def present(state):
    return state.get('native_foundation', {}).get('version') == _SCHEMA


def legacy_persona(state):
    """Select the older configuration only for subjects without a foundation."""
    return {} if present(state) else state.get('persona_source', {})


def ready(state):
    return present(state) or bool(legacy_persona(state))


def orientation_row(state, row):
    origin = row.get('source')
    if present(state):
        foundation = state['native_foundation']
        return (origin == _ORIGIN and row.get('mode') == 'configured'
                and row.get('source_id') in foundation['relation_sources'])
    return origin == 'personality_card'


def retained_relation(state, row):
    """Keep legacy seed rows in history while selecting the current origin."""
    origin = row.get('source')
    return origin not in ('personality_card', _ORIGIN) or orientation_row(state, row)


def active_relation(state, row):
    return (row.get('status', 'active') == 'active' and row.get('mode') != 'hypothesis'
            and retained_relation(state, row))


def source_revision(state):
    return state['native_foundation']['source_id'] if present(state) else legacy_persona(state).get('digest')


def _entity(state, reference, **defaults):
    entity = state['entities'].setdefault(reference, {})
    entity.setdefault('id', reference)
    for field, value in defaults.items():
        entity.setdefault(field, value)
    return reference


def _legacy_reference(state, own, predicate, *, name, kind):
    for row in reversed(state['relations']):
        if (row.get('source') != 'personality_card' or row.get('subject') != own
                or row.get('status', 'active') != 'active' or row.get('predicate') != predicate):
            continue
        ref = row.get('value')
        entity = state['entities'].get(ref, {}) if isinstance(ref, str) else {}
        if (entity.get('name') == name and entity.get('kind') == kind
                and (not entity.get('role') or entity.get('binding_role') == 'owner')):
            return ref
    return None


def install(kernel, session):
    """Persist the seed facts once, leaving all previous evidence in place."""
    from psyche.local_cognitive_kernel import key
    from psyche.kernel_preferences import seed
    from psyche.predicate_concepts import seed as seed_predicates

    with kernel.lock:
        state = kernel.state(session)
        if present(state):
            added_tendencies = seed(state)
            added_predicates = seed_predicates(state)
            if added_tendencies or added_predicates:
                kernel.save(session, state, 'native_concepts_seeded', {
                    'source_id': state['native_foundation']['source_id'],
                    'self_id': state['self_id'], 'epistemic_status': 'configured_baseline',
                    'added_tendencies': added_tendencies, 'added_predicates': added_predicates,
                })
                return True
            return False
        entities = state['entities']
        own = state.get('self_id') or next((eid for eid, entity in entities.items()
                                          if entity.get('role') == 'self'), None)
        own = own or 'object_' + key(['self', 'self'])
        _entity(state, own, name='phi', kind='person', role='self', source_id=_PREFIX + 'name')
        state['self_id'] = own
        owner = (_legacy_reference(state, own, 'relationship', name='Lu', kind='person')
                 or 'object_' + key(['person', 'Lu']))
        # The declared identity is distinct from an unverified speaker who
        # happens to use that name in this conversation.
        if entities.get(owner, {}).get('role') == 'interlocutor' and entities[owner].get('binding_role') != 'owner':
            owner = 'object_' + key([_PREFIX, 'owner', 'Lu'])
        _entity(state, owner, name='Lu', kind='person', source_id=_PREFIX + 'owner')
        human_world = (_legacy_reference(state, own, 'interested_in', name='人类世界', kind='concept')
                       or 'object_' + key(['concept', '人类世界']))
        _entity(state, human_world, name='人类世界', kind='concept', source_id=_PREFIX + 'interest')
        settings = [
            ('understanding', 'values', 'understanding'),
            ('connection', 'values', 'connection'),
            ('owner', 'relationship', owner),
            ('interest', 'interested_in', human_world),
        ]
        rows = [dict(id=_PREFIX + slot, subject=own, predicate=predicate, value=value,
                     mode='configured', source=_ORIGIN, source_kind=_ORIGIN,
                     source_id=_PREFIX + slot, status='active')
                for slot, predicate, value in settings]
        next(row for row in rows if row['predicate'] == 'relationship')['label'] = '主人'
        state['relations'].extend(rows)
        state['native_foundation'] = {
            'version': _SCHEMA, 'source_id': _PREFIX + 'schema',
            'self_id': own, 'owner_id': owner,
            'name': {'value': 'phi', 'source_id': _PREFIX + 'name'},
            'identity': {'kind': 'cognitive_agent', 'presentation': 'girl',
                         'learning_from': 'humans', 'source_id': _PREFIX + 'identity'},
            'relation_sources': [row['source_id'] for row in rows],
        }
        seed(state)
        seed_predicates(state)
        kernel.save(session, state, 'native_foundation_installed', {
            'source_id': _PREFIX + 'schema', 'self_id': own, 'owner_id': owner,
            'relation_sources': state['native_foundation']['relation_sources'],
            'epistemic_status': 'configured_baseline',
        })
        return True


def configured_name(state, entity_id):
    if not present(state):
        return None
    foundation = state['native_foundation']
    if entity_id == foundation['self_id']:
        return foundation['name']
    if entity_id == foundation['owner_id']:
        return {'value': 'Lu', 'source_id': _PREFIX + 'owner'}
    return None


def self_description(state):
    if not present(state):
        return None
    foundation = state['native_foundation']
    identity = foundation['identity']
    if identity['kind'] != 'cognitive_agent':
        return None
    noun = '少女心智体' if identity['presentation'] == 'girl' else '心智体'
    orientation = '正在努力向人类学习的' if identity['learning_from'] == 'humans' else ''
    return {'value': '一个' + orientation + noun, 'source_id': identity['source_id'],
            'roles': {'subject': foundation['self_id']}, 'matched_role': 'subject', 'source': _ORIGIN}
