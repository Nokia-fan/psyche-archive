"""A bounded proof view for explicitly quantified rules and concrete evidence."""

from collections import defaultdict

from psyche.alias_inference import project_atom, scoped_operator_memory, withdrawn_designations
from psyche.grounded_reasoning import ident, prove, retrieve, strength


_MAX_INSTANCES = 48
_MAX_WAVES = 4


def _naming_key(item):
    return item['source_id'],item['alias'],item['canonical']


def _binding(pattern, witness, variables, terms, prior):
    if (any(pattern[k]!=witness[k] for k in ('world','form','predicate','polarity'))
            or pattern['roles'].keys()!=witness['roles'].keys()):
        return None
    result = dict(prior)
    for role, expected in pattern['roles'].items():
        actual = witness['roles'][role]
        kind = variables.get(expected) if isinstance(expected,str) else None
        if kind:
            if (not isinstance(actual,str) or terms.get(actual, {}).get('kind')!=kind
                    or terms[actual].get('unresolved') or terms[actual].get('rule_variable')
                    or expected in result and result[expected]!=actual):
                return None
            result[expected] = actual
        elif actual != expected:
            return None
    return result


def _substitute(descriptor, binding):
    return {**descriptor, 'roles':{role:binding.get(value,value) if isinstance(value,str) else value
                                    for role,value in descriptor['roles'].items()}}


def _head(descriptor):
    return ('-' if descriptor['polarity']=='negative' else '+')+ident(
        [descriptor[k] for k in ('world','form','predicate','roles')])


def _matches(rule, available, descriptors, terms):
    rows = [({}, [])]
    for pattern in rule['body']:
        rows = [(found,[*trail,atom]) for binding,trail in rows for atom,witness in available
                if (found := _binding(descriptors[pattern],witness,rule['variables'],terms,binding)) is not None]
        if len(rows)>_MAX_INSTANCES:
            return None
    return rows


def _direct_counterexample(rule, descriptors, terms, direct, blocked):
    """Check observed contrary results first, independently of the forward join budget."""
    conclusion = descriptors[rule['head']]
    inverted = {**conclusion, 'polarity':'positive' if conclusion['polarity']=='negative' else 'negative'}
    indexed = defaultdict(list)

    def signature(row):
        return row['predicate'],row['form'],row['polarity'],tuple(sorted(row['roles']))

    for atom in direct:
        if atom in descriptors and atom[1:] not in blocked:
            indexed[signature(descriptors[atom])].append(atom)

    def satisfy(index, binding):
        if index==len(rule['body']):
            return binding,[]
        pattern = descriptors[rule['body'][index]]
        needed = {ref for ref in pattern['roles'].values()
                  if isinstance(ref,str) and ref in rule['variables']}
        if needed <= binding.keys():
            selected = _head(_substitute(pattern,binding))
            options = (selected,) if selected in direct and selected in descriptors and selected[1:] not in blocked else ()
        else:
            options = indexed[signature(pattern)]
        for atom in options:
            merged = _binding(pattern,descriptors[atom],rule['variables'],terms,binding)
            if merged is not None and (matched := satisfy(index+1,merged)):
                resolved, path = matched
                return resolved,[atom,*path]
        return None

    for contrary in indexed[signature(inverted)]:
        binding = _binding(inverted,descriptors[contrary],rule['variables'],terms,{})
        if binding is None or not (matched := satisfy(0,binding)):
            continue
        completed,premises = matched
        predicted = _head(_substitute(conclusion,completed))
        if predicted not in direct:
            return completed,premises,predicted,contrary
    return None


def _scope_view(state, dates, scope, now, limit, threshold, active):
    by_receipt, withdrawn = {}, {}
    atoms = state.get('atoms', {})
    descriptors, operator_links = dict(atoms), {}
    for mid, memory in state['memories'].items():
        projected = scoped_operator_memory(memory,atoms,scope,dates,active)
        if not projected:
            continue
        view,descriptions,naming = projected
        if view.get('variables'):
            if view['rule_speaker']!=scope[0]:
                continue
            recent = [item for item in state.get('rule_withdrawals', {}).get(mid, ())
                      if item['source_id'] in dates and dates[item['source_id']][0]==scope]
            if recent:
                choice = max(recent,key=lambda item:dates[item['source_id']][1])
                if dates[choice['source_id']][1] > max(dates[source][1] for source in view['sources']):
                    withdrawn[mid] = choice
                    continue
        by_receipt[mid] = view
        descriptors.update(descriptions)
        operator_links[mid] = naming
    direct = defaultdict(list)
    for mid,memory in by_receipt.items():
        if not memory['body']:
            direct[memory['head']].append(mid)
    all_facts = set(direct)
    blocked = {h[1:] for h in all_facts if '+'+h[1:] in all_facts and '-'+h[1:] in all_facts}
    visible = retrieve({'memories':by_receipt},now,limit,threshold)
    templates = [(mid,m) for mid,m in by_receipt.items() if m.get('variables') and strength(m,now)>=threshold]
    counterexamples = {}
    for mid,rule in templates:
        contrary = _direct_counterexample(rule,descriptors,state['terms'],direct,blocked)
        if contrary:
            binding,premises,predicted,opposing = contrary
            witness = sorted({item for atom in (*premises,opposing) for item in direct[atom]})
            counterexamples[mid] = dict(rule=mid,bindings=binding,predicted=predicted,observed=opposing,
                                        witnesses=witness,sources=sorted({by_receipt[item]['sources'][-1] for item in witness}))
    templates = [(mid,memory) for mid,memory in templates if mid not in counterexamples]
    proofs, conflicts = prove(visible,blocked)
    instances = {}
    instance_keys = defaultdict(set)
    saturated = set()

    def drop(mid):
        for instance in instance_keys.pop(mid, ()):
            instances.pop(instance)
            visible.pop(instance)

    for _ in range(_MAX_WAVES):
        available = [(atom,descriptors[atom]) for atom in sorted(proofs) if atom in descriptors]
        changed = set()
        for mid, rule in sorted(templates):
            if mid in saturated:
                continue
            rows = _matches(rule,available,descriptors,state['terms'])
            if rows is None:
                saturated.add(mid)
                if instance_keys[mid]:
                    changed.add(mid)
                    drop(mid)
                continue
            for binding, premises in rows:
                conclusion = _substitute(descriptors[rule['head']],binding)
                head = _head(conclusion)
                fresh = 'instance_'+ident([mid,sorted(binding.items())])
                if fresh in instances:
                    continue
                instances[fresh] = dict(template_id=mid,bindings=binding,premises=premises,head=head)
                descriptors[head] = conclusion
                visible[fresh] = {**rule, 'head':head, 'body':premises}
                instance_keys[mid].add(fresh)
                changed.add(mid)
                if len(instance_keys[mid])>_MAX_INSTANCES:
                    saturated.add(mid)
                    drop(mid)
                    break
        if not changed:
            break
        proofs, conflicts = prove(visible,blocked)
    else:
        for mid in changed:
            drop(mid)
        proofs,conflicts = prove(visible,blocked)
    return {**by_receipt, **visible},proofs,instances,withdrawn,counterexamples,operator_links


def augment_general(state, now, receipts, candidates, *, limit, threshold, operator_scopes=None):
    scopes = sorted({(m['rule_speaker'],m['world']) for m in state['memories'].values() if m.get('variables')})
    for scope in scopes:
        active,changes = (operator_scopes or {}).get(scope, ({},{}))
        memories,proofs,instances,withdrawn,counterexamples,operator_links = _scope_view(
            state,receipts,scope,now,limit,threshold,active)
        direct = {m['head'] for m in memories.values() if not m['body']}
        witnessed_conflicts = {atom[1:] for atom in direct
                              if '+'+atom[1:] in direct and '-'+atom[1:] in direct}
        questions = defaultdict(list)
        for atom, query in state['questions'].items():
            if query['source'] in receipts and receipts[query['source']][0]==scope:
                projected,basis = project_atom(atom,query,[query['source']],receipts,active,scope[1])
                questions[projected[1:]].append((atom,projected,basis))
        for head, keys in sorted(proofs.items()):
            used = [instances[key] for key in sorted(keys) if key in instances]
            if not used:
                continue
            proof = sorted({instances[key]['template_id'] if key in instances else key for key in keys})
            terminal_key = next(mid for mid in sorted(keys) if memories[mid]['head']==head)
            terminal = instances[terminal_key]['template_id'] if terminal_key in instances else terminal_key
            sources = sorted({memories[mid]['sources'][-1] for mid in proof})
            if len(sources)<2 and head[1:] not in questions:
                continue
            matched = questions[head[1:]]
            for question,projected,_ in matched:
                state['assessments'][question] = 'supported' if projected==head else 'contradicted'
            if head in candidates:
                continue
            quote = memories[terminal_key]['quote']
            witness = {mid:dict(source_id=memories[mid]['rule_quote_source'] or memories[mid]['quote_source'],
                                quote=memories[mid]['rule_quote'] or memories[mid]['quote'],
                                source_refs=memories[mid]['sources']) for mid in proof}
            candidates[head] = dict(head=head,proof=proof,terminal=terminal,sources=sources,factual_sources=sources,
                quote=quote,inferred=True,asked=bool(matched),general_scope=list(scope),
                general_instances=used,proof_witnesses=witness)
            naming = {_naming_key(item):item for mid in proof for item in operator_links.get(mid,())}
            if matched:
                question,_,basis = matched[0]
                candidates[head]['question_head'] = question
                if basis:
                    naming.setdefault(_naming_key(basis),basis)
            if naming:
                candidates[head].update(operator_sources=list(naming.values()),
                                        sources=list(dict.fromkeys([*sources,*(key[0] for key in naming)])))
        for head, prior in state['expressions'].items():
            if prior.get('general_scope')!=list(scope) or prior.get('revision') or head in proofs:
                continue
            corrections = {withdrawn[inst['template_id']]['source_id']:withdrawn[inst['template_id']]
                           for inst in prior['general_instances'] if inst['template_id'] in withdrawn}
            contrary_cases = {inst['template_id']:counterexamples[inst['template_id']]
                              for inst in prior['general_instances'] if inst['template_id'] in counterexamples}
            prior_atoms = {head[1:], *(atom[1:] for inst in prior['general_instances'] for atom in inst['premises']),
                           *(state['memories'][mid]['head'][1:] for mid in prior['proof'] if mid in state['memories'])}
            opposing = {mid for mid,m in memories.items()
                        if not m['body'] and m['head'][1:] in prior_atoms & witnessed_conflicts}
            opposing.update(mid for case in contrary_cases.values() for mid in case['witnesses'])
            revoked_names = {_naming_key(proof):proof for proof in
                             withdrawn_designations(prior.get('operator_sources',()),receipts,active,changes)}
            if not (corrections or opposing or revoked_names):
                continue
            marker = 'revision:'+head
            correction_names = {_naming_key(item):item for mid in sorted(opposing) for item in operator_links.get(mid,())}
            for mid in contrary_cases:
                correction_names.update((_naming_key(item),item) for item in operator_links.get(mid,()))
            sources = list(dict.fromkeys([*prior['sources'],*corrections,*(key[0] for key in (*revoked_names,*correction_names)),
                                          *(memories[mid]['sources'][-1] for mid in sorted(opposing))]))
            witness = {mid:dict(source_id=memories[mid]['quote_source'],quote=memories[mid]['quote'],
                                source_refs=memories[mid]['sources']) for mid in opposing}
            candidates[marker] = dict(prior,head=marker,revision=True,asked=True,sources=sources,
                 proof=sorted(set(prior['proof'])|opposing),rule_corrections=list(corrections.values()),
                 revision_reason=('general_rule_withdrawn' if corrections else
                                  'general_counterexample' if contrary_cases else
                                  'operator_scope_changed' if revoked_names else 'general_premise_conflict'),
                 operator_corrections=list(revoked_names.values()),
                 operator_sources=list({_naming_key(item):item for item in
                                        [*prior.get('operator_sources',()),*correction_names.values()]}.values()),
                 counterexamples=list(contrary_cases.values()),
                 proof_witnesses={**prior['proof_witnesses'],**witness})
