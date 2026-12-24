"""Finite forward reasoning over role-bearing observations."""

from collections import defaultdict

from psyche.grounded_reasoning import ident, prove


def relation_key(predicate, roles):
    return ident([predicate, roles])


def supported(memory, node_scores):
    premises = {}
    claims = {}
    sources = {}

    def signed(key):
        return ('-' if key[1] else '+') + key[0]

    for key, record in memory['relations'].items():
        for field, negative in (('positive', False), ('negative', True)):
            if record[field]:
                head = signed((key, negative))
                premises[head] = {'head': head, 'body': []}
                claims[head] = {'predicate': record['predicate'], 'roles': record['roles'], 'negative': negative}
                sources[head] = record[field]
    for key, inference in memory['inferences'].items():
        head = signed(inference['key'])
        premises[key] = {'head': head, 'body': [signed(ref) for ref in inference['premises']]}
        claims[head] = inference['claim']
        sources[key] = [inference['rule_source']]
    proofs, blocked = prove(premises)
    accepted = {(head[1:], head[0] == '-'): {
        **claims[head], 'sources': sorted({source for member in members for source in sources[member]}),
    } for head, members in proofs.items()}
    attention = {}
    for key, claim in accepted.items():
        attention[key] = max((node_scores.get(ref, 0.) for ref in claim['roles'].values()), default=0.)
    return accepted, blocked, attention


def _bindings(pattern, matches, existing):
    for key, claim in matches:
        if pattern['roles'].keys() != claim['roles'].keys():
            continue
        binding = dict(existing)
        for role, value in pattern['roles'].items():
            actual = claim['roles'][role]
            expected = binding.setdefault(value, actual) if value.startswith('?') else value
            if actual != expected:
                break
        else:
            yield key, binding


def next_inferences(memory, accepted, blocked, attention, *, visits=1400):
    if not memory['rules'] or not accepted or visits <= 0:
        return {}
    needed = {(p['predicate'], p['negative']) for rule in memory['rules'].values() for p in rule['premises']}
    by_predicate = defaultdict(list)
    by_role = defaultdict(list)
    for key in sorted(accepted, key=lambda key: (-attention[key], key)):
        claim = accepted[key]
        group = claim['predicate'], claim['negative']
        if group in needed:
            entry = key, claim
            by_predicate[group].append(entry)
            for role, value in claim['roles'].items():
                by_role[group, role, value].append(entry)

    def candidates(pattern, binding):
        group = pattern['predicate'], pattern['negative']
        matches = by_predicate[group]
        for role, term in pattern['roles'].items():
            value = binding.get(term) if term.startswith('?') else term
            if value is not None:
                indexed = by_role.get((group, role, value), ())
                if len(indexed) < len(matches):
                    matches = indexed
        return matches

    def rule_priority(rule):
        matches = [by_predicate[pattern['predicate'], pattern['negative']]
                   for pattern in rule['premises']]
        if not all(matches):
            return 0.
        return max(attention[group[0][0]] for group in matches)

    result = {}
    remaining = visits
    ranked_rules = [(rule_priority(rule), key, rule) for key, rule in memory['rules'].items()]
    for priority, _, rule in sorted(ranked_rules, key=lambda row: (-row[0], row[1])):
        if not priority:
            break
        partial = [((), {}, 0.)]
        for pattern in rule['premises']:
            expanded = []
            for premises, binding, priority in partial:
                # Spend the visit budget on the known object or context first.
                # _bindings still checks every role, its shape and repeated variables.
                view = candidates(pattern, binding)[:remaining]
                remaining -= len(view)
                for key, bound in _bindings(pattern, view, binding):
                    expanded.append(((*premises, key), bound, max(priority, attention[key])))
                if remaining <= 0:
                    break
            partial = expanded
            if not partial:
                break
        conclusion = rule['conclusion']
        for premises, bindings, priority in partial:
            if not priority:
                continue
            roles = {role: bindings.get(ref, ref) for role, ref in conclusion['roles'].items()}
            key = relation_key(conclusion['predicate'], roles), conclusion['negative']
            proof_id = ident([key, premises, rule['source']])
            if key[0] in blocked or key in accepted or proof_id in memory['inferences']:
                continue
            proof = {
                'id': proof_id, 'key': key, 'claim': {**conclusion, 'roles': roles}, 'premises': premises,
                'rule_source': rule['source'], 'priority': priority,
            }
            if key not in result or priority > result[key]['priority']:
                result[key] = proof
        if remaining <= 0:
            break
    return result
