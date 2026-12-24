"""Read sourced relations without changing their direction or scope."""

import re

from psyche.concept_reference import applicable, context_of, normalized
from psyche.kernel_native_foundation import configured_name, legacy_persona, orientation_row, ready, retained_relation, self_description


def witnesses(state, entity_id, predicate=None, *, context=None, role=None, exclude_source=None):
    """Yield incident edges from either end while preserving both original roles."""
    entities = state['entities']
    for row in state.get('relations', ()):
        source = row.get('source_id')
        configured = row.get('mode') == 'configured' and orientation_row(state, row)
        if (not source or source == exclude_source or row.get('status', 'active') != 'active'
                or not retained_relation(state, row)
                or not configured and (row.get('mode') != 'reported' or not row.get('quote'))
                or predicate is not None and row['predicate'] != predicate):
            continue
        subject, value = row['subject'], row['value']
        roles = {'subject': subject}
        if isinstance(value, str) and value in entities:
            roles['object'] = value
        scope = context_of(row, entities.get(subject))
        if context is not None and not applicable(scope, context):
            continue
        for matched_role, target in roles.items():
            if target != entity_id or role is not None and role != matched_role:
                continue
            quote = row.get('quote')
            if configured and 'object' in roles:
                first, second = entities[subject]['name'], entities[value]['name']
                if row['predicate'] == 'relationship':
                    quote = f'{first}的{row["label"]}是{second}'
                elif row['predicate'] == 'interested_in':
                    quote = f'{first}关注{second}'
            yield {**row, 'quote': quote, 'roles': roles, 'matched_role': matched_role, 'context': scope,
                   'other': value if matched_role == 'subject' else subject}


def card_description(state):
    if description := self_description(state):
        return {**description, 'quote': description['value']}
    persona = legacy_persona(state)
    if not persona.get('digest'):
        return
    source = 'persona_' + persona['digest']
    text = persona['card'].get('self_concept', '')
    for row in reversed(list(witnesses(state, state.get('self_id'), 'self_description', role='subject'))):
        if (row.get('source') == 'personality_card' and row['source_id'] == source
                and row['value'] == row['quote'] and row['quote'] in text):
            return row


def _record(text, source, *, quote=None, roles=None, **details):
    return {'text': text, 'source_id': source, 'quote': quote or text,
            'roles': roles or {}, **details}


def result(content, evidence=(), *, stance=None, intent='answer_from_evidence'):
    return {'content': content, 'evidence': list(evidence), 'intent': intent,
            'stance': stance or ('supported' if evidence else 'unknown')}


def cite_quotes(prefix, quotes):
    return prefix + '、'.join('「' + quote + '」' for quote in quotes) + (
        '' if quotes[-1].endswith(('。', '！', '？', '.', '!', '?')) else '。')


class IdentityQuery:
    def __init__(self, kernel):
        self.k = kernel

    def _claims(self, state, entity, predicates, need):
        scope = context_of(need, entity)
        return [row for row in state.get('assertions', ())
                if row['subject'] == entity.get('id') and row['predicate'] in predicates
                and row.get('status') == 'active' and row.get('mode') == 'reported'
                and row.get('source_id') != need.get('source_id')
                and row.get('state_scope') != 'plan'
                and applicable(row.get('context', {}), scope)]

    def _name(self, session, state, entity, need):
        role = entity.get('role')
        if name := configured_name(state, entity.get('id')):
            return [_record(name['value'], name['source_id'], roles={'named': entity['id']},
                            source_kind='native_foundation')]
        if role == 'self' and (digest := legacy_persona(state).get('digest')):
            return [_record(entity['name'], 'persona_' + digest, roles={'named': entity['id']})]
        if entity.get('identity_basis') == 'explicit_session_binding':
            if source := self.k.social.binding_source(session, entity):
                return [_record(entity['name'], source, roles={'named': entity['id']})]
        return [_record(row['value'], row['source_id'], quote=row['quote'],
                        roles={'named': row['subject']}, claim_id=row['id'])
                for row in self._claims(state, entity, {'name'}, need)]

    def _relations(self, state, entity, need, *, counterpart=None):
        scope = context_of(need, entity)
        found = {}
        for row in witnesses(state, entity.get('id'), 'relationship', context=scope,
                             role=need.get('relation_role'), exclude_source=need.get('source_id')):
            if (not row.get('label') or row.get('polarity', 'positive') != 'positive'
                    or need.get('relation_label') and row['label'] != need['relation_label']
                    or counterpart is not None and row['other'] != counterpart):
                continue
            key = row['source_id'], row['quote'], row['matched_role']
            found[key] = _record(row['label'], row['source_id'], quote=row['quote'],
                                 roles=row['roles'], matched_role=row['matched_role'],
                                 predicate=row['predicate'], source_kind=row.get('source', 'reported'))
        return list(found.values())

    def _named_candidates(self, state, entity, need, named_sources):
        surface = entity.get('name', '')
        spelling = normalized(surface)
        text = need.get('quote', '')
        if not spelling:
            return []
        if re.fullmatch(r'[a-z0-9_]+', spelling):
            if not re.search(r'(?<![a-z0-9_])'+re.escape(spelling)+r'(?![a-z0-9_])', text.casefold()):
                return []
        elif spelling not in normalized(text):
            return []
        scope = context_of(need, entity)
        candidates = []
        for eid, known in state['entities'].items():
            if not applicable(context_of({}, known), scope):
                continue
            forms = {normalized(known.get('name', ''))}
            forms.update(normalized(d['text']) for d in known.get('designations', ())
                         if d.get('status') == 'active' and d.get('source_id') != need.get('source_id'))
            if normalized(surface) not in forms:
                continue
            if ((known.get('role') == 'self' and ready(state))
                    or configured_name(state, eid)
                    or known.get('identity_basis') == 'explicit_session_binding'
                    or self._claims(state, known, {'name', 'identity', 'definition', 'category'}, need)
                    or self._relations(state, known, need)
                    or eid in named_sources):
                candidates.append(known)
        return candidates

    def answer(self, session, state, need, *, named_sources=None):
        entity = state['entities'].get(need['subject'], {})
        original = entity
        predicate = need['predicate']
        own = state.get('self_id')
        person = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
        if not entity.get('role') and predicate in ('name', 'identity'):
            named_sources = named_sources or {}
            candidates = self._named_candidates(state, entity, need, named_sources)
            if len(candidates) > 1:
                evidence = []
                for candidate in candidates:
                    evidence.extend(self._name(session, state, candidate, need)
                                    or self._relations(state, candidate, need)
                                    or named_sources.get(candidate['id'], ()))
                label = entity['name']
                return result(f'“{label}”有多个有记录的所指。你说的是其中哪一个？', evidence,
                              stance='clarification', intent='clarify_request')
            if candidates:
                entity = candidates[0]
        role = entity.get('role')
        eid = entity.get('id')
        owner = None
        expected = need.get('expected')
        expected_other = expected['ref'][0] if isinstance(expected, dict) and expected.get('ref') else None
        owner_question = (predicate == 'relationship' and eid in (own, person)
                          and need.get('relation_label') in (None, '主人')
                          and expected_other in (None, person if eid == own else own)
                          and need.get('relation_role') in (None, 'subject' if eid == own else 'object'))
        if role == 'interlocutor' and predicate in ('name', 'identity') or owner_question:
            owner = self.k.relational_affect.owner_for_answer(session, need.get('source_id'))
        if owner:
            name = owner['display_name']
            content = '你是'+name+'。'
            if predicate in ('identity', 'relationship'):
                content = '你是'+name+'，也是我的主人。'
            if predicate == 'relationship':
                orientations = []
                if owner['initial_closeness'] > 0:
                    orientations.append('亲近')
                if owner['admiration'] > 0:
                    orientations.append('仰慕')
                if orientations:
                    content += '我对你有' + '和'.join(orientations) + '的倾向。'
            return result(content, [_record(name, owner['source_id'],
                                            roles={'subject': own, 'object': person},
                                            predicate=predicate)])
        names = self._name(session, state, entity, need)
        unique_names = {row['text'] for row in names}
        if predicate == 'name':
            if len(unique_names) > 1:
                return result('关于这个名字，现有记录不一致，我还不能确认。', names, stance='conflict')
            if not names:
                return result('我还没有可靠的姓名记录。')
            prefix = '我叫' if role == 'self' else '你是' if role == 'interlocutor' else '记录里的名字是'
            return result(prefix + names[0]['text'] + '。', names)
        if predicate == 'identity' and eid == own:
            description = card_description(state)
            if description:
                reverse = original.get('id') != eid
                matched_name = entity['name']
                name_evidence = self._name(session, state, entity, need) if reverse else []
                if reverse and normalized(original['name']) != normalized(matched_name):
                    matched_name = original['name']
                    name_evidence = [_record(d['text'], d['source_id'], roles={'named':eid}, quote=d.get('quote', ''))
                                     for d in entity.get('designations', ()) if d.get('status')=='active'
                                     and d.get('source_id') != need.get('source_id')
                                     and normalized(d['text'])==normalized(matched_name)]
                opening = (matched_name + '是我。' if reverse else '')
                return result(opening + '我是' + description['value'] + '。', [
                    *name_evidence,
                    _record(description['value'], description['source_id'], quote=description['quote'],
                            roles=description['roles'], matched_role=description['matched_role'],
                            predicate='self_description', source_kind=description['source'])])
            return result('我的身份还没有足够的记录可以说明。')
        counterpart = None
        if predicate == 'relationship':
            if expected_other:
                counterpart = expected_other
            elif not need.get('relation_role') and not need.get('relation_label'):
                counterpart = person if eid == own else own if eid == person else None
                if eid == own and person is None and not self_description(state):
                    return result('我还没有足够的可靠记录确认这段关系。')
        relations = self._relations(state, entity, need, counterpart=counterpart)
        if predicate == 'identity' and role == 'interlocutor':
            relations = [row for row in relations if row['roles'].get('subject') == own
                         and row['source_kind'] in ('personality_card', 'native_foundation')]
            if names and len(unique_names) == 1:
                suffix = ''.join('你也是我的' + row['text'] + '。' for row in relations)
                return result('你是' + names[0]['text'] + '。' + suffix, [*names, *relations])
        if relations:
            # Keep the original proposition. Looking up the object cannot turn
            # the source's subject into its object or change whose relation it is.
            content = []
            for row in relations:
                if (row['source_kind'] in ('personality_card', 'native_foundation') and row['roles'].get('subject') == own
                        and row['roles'].get('object') == person):
                    content.append('你是我的' + row['text'] + '。')
                else:
                    prefix = '我的人格记录写的是' if row['source_kind'] == 'personality_card' else '已有记录写的是'
                    content.append(cite_quotes(prefix, [row['quote']]))
            return result(''.join(dict.fromkeys(content)), relations)
        claims = self._claims(state, entity, {'identity', 'category', 'definition'}, need)
        if claims:
            evidence = [_record(row['value'], row['source_id'], quote=row['quote'],
                                roles={'subject': eid}, predicate=row['predicate']) for row in claims]
            return result(cite_quotes('先前的记录有', [row['quote'] for row in evidence]), evidence)
        if predicate == 'relationship':
            return result('我还没有足够的可靠记录确认这段关系。')
        if named_sources and eid in named_sources:
            rows = named_sources[eid][-3:]
            content = cite_quotes('我还不能确认这个人是谁。先前的记录有', [row['quote'] for row in rows])
            return result(content, rows, stance='partial')
        return result('我还没有足够的记录确认这里指的是谁。')
