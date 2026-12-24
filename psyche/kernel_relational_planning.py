"""Finite, sourced composition of offered means. Associations are not entailments.

This is a qualitative affordance model: within the same stated context each
`enables` edge denotes an unconditional capability, not a probabilistic cause.
Only adopted current claims participate; imagined model links remain proposals.
"""
from collections import deque
from itertools import combinations
from psyche.concept_reference import applicable, context_of


def prepare(state, need):
    ctx = context_of(need, state['entities'].get(need['subject']))
    rows = [a for a in state.get('assertions', []) if a['status'] == 'active'
            and a.get('mode') == 'reported' and a.get('state_scope') == 'current'
            and applicable(a.get('context', {}), ctx)]
    def links(subject, predicate):
        return [(ref, a) for a in rows if a['subject'] == subject and a['predicate'] == predicate
                for ref in a.get('object_refs', []) if ref in state['entities']]
    people = links(need['subject'], 'beneficiary')
    owners = {p for p, _ in people}
    goals = links(next(iter(owners)), 'preferred_outcome') if len(owners) == 1 else []
    options = sorted({a['subject'] for a in rows if a['predicate'] == 'option_for'
                      and need['subject'] in a.get('object_refs', [])})
    return rows, links, people, goals, options


def coverage(state, need, resources):
    rows, links, people, goals, options = prepare(state, need)
    resources = list(resources)
    if not resources or len(set(resources)) != len(resources) or any(r not in options for r in resources):
        return {'valid': False, 'reason': 'unknown_or_duplicate_resource'}
    goal_ids = {g for g, _ in goals}
    if len({p for p, _ in people}) != 1 or not goal_ids:
        return {'valid': False, 'reason': 'unresolved_beneficiary_or_goals'}
    relevant = set(resources) | goal_ids | {need['subject']} | {p for p, _ in people}
    if any(state['entities'][r].get('reference_candidates') for r in relevant):
        return {'valid': False, 'reason': 'unresolved_referent'}
    premise_ids = set()
    established = links(need['subject'], 'established_condition')
    denied = links(need['subject'], 'absent_condition')
    avoided = links(people[0][0], 'avoids_outcome')
    for r in resources:
        if any(a['subject'] == r and a['predicate'] == 'availability' and a['value'] != 'available' for a in rows):
            return {'valid': False, 'reason': 'resource_unavailable'}
        for condition, requirement in links(r, 'requires_condition'):
            supports = [a for ref, a in established if ref == condition]
            contrary = [a for ref, a in denied if ref == condition]
            if contrary or not supports or state['entities'][condition].get('reference_candidates'):
                return {'valid': False, 'reason': 'precondition_unconfirmed', 'condition': condition,
                        'claim_ids': [requirement['id']] + [a['id'] for a in supports + contrary]}
            premise_ids.update([requirement['id'], *(a['id'] for a in supports)])
        for effect, consequence in links(r, 'incurs_outcome'):
            for unwanted, preference in avoided:
                if unwanted == effect:
                    return {'valid': False, 'reason': 'recipient_outcome_conflict', 'outcome': effect,
                            'claim_ids': [preference['id'], consequence['id']]}
    paths = {}
    for r in resources:
        queue = deque((node, [a['id']]) for node, a in links(r, 'content'))
        seen = set()
        while queue:
            node, proof = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            if state['entities'][node].get('reference_candidates'):
                continue
            if node in goal_ids:
                paths.setdefault(node, {'resource': r, 'claim_ids': proof})
            for nxt, claim in links(node, 'enables'):
                queue.append((nxt, proof + [claim['id']]))
    proof_ids = premise_ids | {a['id'] for _, a in people + goals}
    proof_ids.update(a['id'] for a in rows if a['predicate'] == 'option_for' and a['subject'] in resources
                     and need['subject'] in a.get('object_refs', []))
    proof_ids.update(a['id'] for a in rows if a['predicate'] == 'availability' and a['subject'] in resources)
    proof_ids.update(cid for p in paths.values() for cid in p['claim_ids'])
    by_id = {a['id']: a for a in rows}
    return {'valid': True, 'resources': resources, 'paths': paths,
            'covered_goals': sorted(paths), 'missing_goals': sorted(goal_ids - paths.keys()),
            'coverage': len(paths) / len(goal_ids), 'claim_ids': sorted(proof_ids),
            'source_ids': sorted({by_id[c]['source_id'] for c in proof_ids})}


def plan(state, need):
    rows, links, people, goals, options = prepare(state, need)
    base = {'owner': 'kernel', 'choice_set': need['subject'], 'claim_ids': [], 'source_ids': [],
            'metrics': {'options': len(options), 'goals': len({g for g, _ in goals}), 'evaluated': 0},
            'policy': 'complete_goal_coverage_then_minimum_resource_count; ties_remain_open'}
    if len({p for p, _ in people}) != 1 or not goals:
        return {**base, 'status': 'preference_unresolved'}
    base.update(beneficiary=people[0][0], criteria=sorted({g for g, _ in goals}))
    # The language model cannot enlarge this search by suggesting arbitrary IDs.
    # Large problems are explicitly deferred rather than silently truncated.
    if len(options) > 14:
        return {**base, 'status': 'search_deferred'}
    last_wait = None
    for width in range(1, len(options) + 1):
        complete = []
        for group in combinations(options, width):
            result = coverage(state, need, group)
            base['metrics']['evaluated'] += 1
            if result['valid'] and not result['missing_goals']:
                complete.append(result)
        if complete:
            if need.get('experiential'):
                from psyche.kernel_experiential_choice import rank
                situated = [{**c, 'beneficiary': base['beneficiary'], 'criteria': base['criteria']} for c in complete]
                ranked = rank(state, need, situated)
                if ranked['status'] in ('no_bound_means', 'experience_wait'):
                    if last_wait is None or ranked['status'] == 'experience_wait':
                        last_wait = ranked
                    continue
                return {**base, **ranked}
            if len(complete) != 1:
                return {**base, 'status': 'tie', 'candidates': complete}
            return {**base, **complete[0], 'status': 'selected_composition', 'resource_count': width}
    return {**base, **(last_wait or {'status': 'no_supported_composition'})}


def consider(kernel, session, need_id, proposal, receipt):
    """Model combinations are proposals, never observations or decision authority."""
    state = kernel.state(session)
    need = next(n for n in state['needs'] if n['id'] == need_id)
    records = []
    for candidate in proposal.get('combinations', []):
        resources = candidate.get('resources')
        checked = (coverage(state, need, resources) if isinstance(resources, list)
                   and all(isinstance(r, str) for r in resources)
                   else {'valid': False, 'reason': 'invalid_resource_list'})
        records.append({'candidate': candidate, 'kernel_check': checked,
                        'status': 'supported_candidate' if checked['valid'] and not checked['missing_goals']
                        else 'unadopted_candidate'})
    record = {'receipt': receipt, 'owner': 'kernel', 'origin': 'model_proposal',
              'candidates': records, 'associations': proposal.get('associations', []),
              'association_status': 'unconfirmed_not_world_facts',
              'decision': plan(state, need)}
    need.setdefault('reasoning_proposals', []).append(record)
    kernel.save(session, state, 'local_reasoning_proposal_considered', record)
    return record
