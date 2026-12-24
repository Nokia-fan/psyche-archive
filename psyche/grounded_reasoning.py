"""Finite retrieval and signed, ground Horn inference over source-bound intake graphs."""
import hashlib
import json
import math


def ident(value):
    wire = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(wire.encode()).hexdigest()[:32]


def initial():
    return dict(terms={}, atoms={}, memories={}, questions={}, inquiries={}, expressions={}, assessments={},disputed={})


def strength(memory, now):
    # Relative accessibility, not truth or a biological retention percentage.
    return sum(weight / math.sqrt(1 + max(0,now-at)/3600)
               for at,weight in memory['traces'])


def _ground_terms(state, graph, material, source, world):
    nodes, spans = graph['nodes'], graph['spans']
    aliases = graph.get('same_as', {})
    relative = graph.get('relative_to', {})
    bindings = graph.get('bindings', {})
    identities = graph.get('identity', {})
    resolutions = graph.get('reference_resolutions', {})
    antecedents = graph.get('antecedents', {})
    labels = {n: material[slice(*spans[n])] for n in nodes}
    registered = state['terms']
    terms, grounded = {}, set()
    scoped_parts, labels_with_parts = {}, {}
    for ref, term in registered.items():
        if term.get('world') != world or term.get('unresolved') or 'relative_owner' not in term:
            continue
        key = term['kind'], term['label']
        labels_with_parts.setdefault(key, set()).add(ref)
        scoped_parts.setdefault((term['relative_owner'], *key), set()).add(ref)

    def register(node, ref, owner=None):
        entry = dict(kind=nodes[node], label=labels[node], world=world, source=source)
        if owner is not None:
            entry['relative_owner'] = owner
        registered.setdefault(ref, entry)
        terms[node] = ref

    def verified_reference(node, ref):
        resolution = resolutions.get(node, {})
        return (node in antecedents and resolution.get('ref') == ref
                and resolution.get('basis') == 'matching_discourse_action')

    for node, kind in nodes.items():
        if node in aliases or node in relative:
            continue
        bound = bindings.get(node)
        local_ref = 'term_'+ident([source, node])
        if identities.get(node) == 'unresolved':
            register(node, local_ref)
            registered[local_ref]['unresolved'] = True
            continue
        known = registered.get(bound, {})
        if 'relative_owner' in known:
            parts = labels_with_parts.get((kind, known['label']), set())
            if (bound not in parts or
                    (labels[node] != known['label'] or len(parts) != 1) and not verified_reference(node, bound)):
                continue
        register(node, bound or local_ref)
        if registered[terms[node]].get('world') == world and not registered[terms[node]].get('unresolved'):
            grounded.add(node)

    pending = set()
    guarded = set(graph.get('reference_suggestions', {})) | set(graph.get('reference_ambiguities', {}))
    for uid, unit in graph['units'].items():
        if (uid in guarded or unit['act'] not in ('tell', 'ask') or unit['mode'] != 'plain'
                or unit['links'].keys() - {'before'} or 'world' in unit['roles']):
            continue
        for node in unit['roles'].values():
            while node in relative and node not in pending:
                pending.add(node)
                node = aliases.get(relative[node], relative[node])
    while pending:
        ready = [node for node in nodes if node in pending and aliases.get(relative[node], relative[node]) not in pending]
        if not ready:
            break
        for node in ready:
            pending.remove(node)
            owner_node = relative[node]
            owner = aliases.get(owner_node, owner_node)
            if (nodes[node] != 'object' or owner not in grounded or nodes[owner] not in ('person', 'object', 'place')
                    or identities.get(node) == 'unresolved' or owner_node in resolutions or owner in resolutions):
                continue
            # The part identity requires an original owner–part phrase, with both
            # anchors adjacent directly or joined by an explicit possessive marker.
            owner_end, part_start = spans[owner_node][1], spans[node][0]
            if owner_end > part_start or material[owner_end:part_start].strip() not in ('', '的', '之'):
                continue
            owner_ref = terms[owner]
            key = nodes[node], labels[node]
            matches = scoped_parts.get((owner_ref, *key), set())
            bound = bindings.get(node)
            local_ref = 'term_'+ident([source, node])
            if bound:
                if (bound not in matches or identities.get(node) == 'new'
                        or len(matches) != 1 and not verified_reference(node, bound)):
                    continue
                ref = bound
            elif identities.get(node) == 'new' or not matches:
                ref = local_ref
            elif len(matches) == 1:
                ref = next(iter(matches))
            else:
                continue
            register(node, ref, owner_ref)
            # The original source-local ID may predate owner metadata.
            entry = registered[ref]
            if ref == local_ref and entry.get('source') == source:
                entry.setdefault('relative_owner', owner_ref)
            if entry.get('relative_owner') != owner_ref or entry.get('unresolved'):
                continue
            grounded.add(node)
            scoped_parts.setdefault((owner_ref, *key), set()).add(ref)
            labels_with_parts.setdefault(key, set()).add(ref)
    for alias, target in aliases.items():
        if target in grounded:
            terms[alias] = terms[target]
            grounded.add(alias)
    return terms, grounded


def incorporate(state, graph, material, source, world, speaker, at):
    """The caller commits this change and consumption of the source atomically."""
    units, spans = graph['units'], graph['spans']
    terms, grounded = _ground_terms(state, graph, material, source, world)
    resolutions_by_unit = {}
    for resolution in graph.get('reference_resolutions', {}).values():
        for uid in resolution['units']:
            resolutions_by_unit.setdefault(uid, []).append(resolution)
    variable_nodes = {node for unit in units.values() for node in unit.get('variables', ())}
    for node in variable_nodes:
        if node in terms:
            state['terms'][terms[node]]['rule_variable'] = True
    def literal(unit, question=False, tentative=False, variables=None):
        if (unit['form'] not in ('state','event','relation','preference') or
                unit['mode']!='plain' or unit['links'].keys() - {'before'} or
                unit['polarity']=='open' and not question):
            return None
        roles = {}
        cues = set()
        for role,ref in unit['roles'].items():
            if ref in ('@unknown','@addressee') or role in ('time','world'):
                return None  # Relative dates and embedded worlds need separate grounding.
            if graph.get('identity',{}).get(ref)=='unresolved':
                return None
            root = graph.get('same_as', {}).get(ref,ref)
            if root in variable_nodes:
                if not variables or root not in variables:
                    return None
                roles[role] = variables[root]
                continue
            if ref=='@speaker':
                if not speaker:
                    return None
                roles[role] = ['speaker',speaker]
            else:
                # Structured identities require a grounded reference; plural group
                # identity still belongs to the source graph.
                if ref not in grounded or graph['nodes'][ref]=='group':
                    return None
                roles[role] = terms[ref]
                cues.add(terms[ref])
        pred = terms.get(unit['predicate'])
        if not pred or unit['predicate'] not in grounded:
            return None
        if not tentative:
            examples=state['terms'][pred].setdefault('roles_seen',[])
            if roles not in examples:
                examples.append(roles)
                del examples[:-4]
        atom = ('-' if unit['polarity']=='negative' else '+')+ident([world,unit['form'],pred,roles])
        return atom, cues, pred, dict(predicate=pred,roles=roles,form=unit['form'],world=world,
                                     polarity=unit['polarity'])

    additions = {}
    question_cues = set()
    handled = set()
    for uid,u in units.items():
        if u['act'] not in ('tell','ask') or uid in graph.get('reference_questions', {}):
            continue
        if u.get('ask_for')=='reason':
            # A truth judgement about the conclusion does not answer its why-question.
            continue
        resolutions = resolutions_by_unit.get(uid)
        if u['act'] == 'tell' and (resolutions or uid in graph.get('reference_suggestions', {})
                                   or uid in graph.get('reference_ambiguities', {})):
            continue
        req = []
        variables, variable_kinds, withdrawn = {}, {}, False
        if u['form']=='regularity' and u['act']=='tell':
            from psyche.rule_variables import is_withdrawal, kind_for
            links = u['links']
            binders = sorted(u.get('variables', ()),key=lambda ref:spans[ref])
            withdrawn = bool(binders and u['polarity']=='negative' and is_withdrawal(material[slice(*spans[uid])]))
            if (u['mode']!='plain' or (u['polarity']!='positive' and not withdrawn) or set(links)!={'condition','consequence'}
                    or len(links['consequence'])!=1):
                continue
            if binders and (not speaker or any(child in graph.get('reference_ambiguities', {})
                    or child in graph.get('reference_suggestions', {}) or child in resolutions_by_unit
                    for child in (*links['condition'],*links['consequence']))):
                continue
            variables = {node:'@rule_var_'+str(i) for i,node in enumerate(binders)}
            variable_kinds = {value:kind_for(material[slice(*spans[node])]) for node,value in variables.items()}
            parents = [literal(units[k],tentative=bool(variables),variables=variables) for k in links['condition']]
            if any(p is None for p in parents):
                continue
            req = sorted({p[0] for p in parents})
            if (len(req)>1 and u.get('condition_op') not in ('all','any')) or u.get('condition_op')=='unknown':
                continue
            head_id = links['consequence'][0]
            head = literal(units[head_id],tentative=bool(variables),variables=variables)
        else:
            head_id = uid
            head = literal(u,question=u['act']=='ask',tentative=bool(resolutions))
            parents = []
        if not head:
            continue
        conclusion,cues,pred,descriptor = head
        if variables:
            used = [{value for value in row[3]['roles'].values()
                     if isinstance(value,str) and value in variable_kinds} for row in parents]
            if (not set(variable_kinds)<=set().union(*used)
                    or any(not set(v for v in descriptor['roles'].values() if isinstance(v,str) and v in variable_kinds)
                           <= involved for involved in (used if u.get('condition_op')=='any' else [set().union(*used)]))):
                continue
        handled.add(uid)
        quote = material[slice(*spans[head_id])]
        atoms = state.setdefault('atoms',{})
        if u['act']=='ask':
            question = dict(source=source, quote=quote, **descriptor)
            if resolutions:
                question['reference_resolutions'] = resolutions
            prior_question = state['questions'].get(conclusion)
            if prior_question and prior_question['source'] != source:
                question['earlier_sources'] = list(dict.fromkeys(
                    [*prior_question.get('earlier_sources', ()), prior_question['source']]))
            state['questions'][conclusion] = question
            question_cues.update(cues)
            continue
        atoms.setdefault(conclusion,descriptor)
        terms_used = {pred}
        for premise,more,operator,descriptor in parents:
            atoms.setdefault(premise,descriptor)
            cues = cues | more
            terms_used.add(operator)
        alternatives = [[p] for p in req] if u.get('condition_op')=='any' else [req]
        for body in alternatives:
            mid = ident([body,conclusion,variable_kinds,speaker]) if variables else ident([body,conclusion])
            if withdrawn:
                if mid in state['memories']:
                    state.setdefault('rule_withdrawals',{}).setdefault(mid,[]).append(
                        dict(source_id=source,quote=material[slice(*spans[uid])],experienced_at=at))
                continue
            previous = additions.get(mid, {}).get('rule_wordings', [])
            additions[mid] = dict(body=body, head=conclusion, cues=sorted(cues), term_refs=sorted(terms_used|cues),
                                  quote=quote,quote_source=source,world=world)
            if variables:
                additions[mid].update(variables=variable_kinds,rule_speaker=speaker)
            if body:
                additions[mid].update(rule_quote=material[slice(*spans[uid])],rule_quote_source=source)
                start,end = spans[uid]
                first,last = spans[head_id]
                condition_end = max(spans[p][1] for p in links['condition'])
                if start <= condition_end <= first < last <= end:
                    for ref in units[head_id]['roles'].values():
                        if ref in spans and condition_end <= spans[ref][0] < spans[ref][1] <= end:
                            first,last = min(first,spans[ref][0]),max(last,spans[ref][1])
                    wording = [additions[mid]['rule_quote'], first-start, last-start]
                    additions[mid]['rule_wordings'] = [*previous, wording]
        if req and not variables:
            state.setdefault('inquiries',{}).setdefault(conclusion,dict(origin=source,status='open',proof=[]))

    stimulated = question_cues.union(*(m['cues'] for m in additions.values()))
    for mid,old in state['memories'].items():
        overlap = stimulated.intersection(old['cues'])
        if mid not in additions and overlap:
            weight = .25*len(overlap)/max(1,len(stimulated | set(old['cues'])))
            old['traces'].append([at,weight])
    for mid,new in additions.items():
        rule_wordings = new.pop('rule_wordings', ())
        mem = state['memories'].setdefault(mid,{**new,'sources':[],'traces':[]})
        for field in ('rule_quote','rule_quote_source'):
            if field in new:
                mem.setdefault(field,new[field])
        mem['sources'].append(source)
        if not new['body']:
            mem.setdefault('source_quotes', {})[source] = new['quote']
        elif rule_wordings:
            wordings = mem.setdefault('rule_source_quotes', {}).setdefault(source, [])
            wordings.extend(wording for wording in rule_wordings if wording not in wordings)
        mem['traces'].append([at,1.0])
        if not new['body']:
            head=new['head']
            inverse=('-' if head[0]=='+' else '+')+head[1:]
            other=ident([[],inverse])
            if other in state['memories']:
                state.setdefault('disputed',{})[head[1:]]=sorted([other,mid])
    return handled


def retrieve(state, now, limit=24, threshold=.20):
    ranked = sorted(((strength(m,now),k) for k,m in state['memories'].items() if not m.get('variables')),
                    key=lambda pair:(-pair[0],pair[1]))
    return {k:state['memories'][k] for score,k in ranked[:limit] if score>=threshold}


def reference_catalog(state,world,now,limit=64):
    scores, rule_shapes = {}, {}
    for memory in state['memories'].values():
        if memory['world']==world:
            activation=strength(memory,now)
            for ref in memory.get('term_refs',memory['cues']):
                scores[ref]=max(scores.get(ref,0),activation)
            if memory.get('variables'):
                for atom in (memory['head'],*memory['body']):
                    descriptor = state.get('atoms', {}).get(atom)
                    if not descriptor:
                        continue
                    examples = rule_shapes.setdefault(descriptor['predicate'],[])
                    shape = dict(form=descriptor['form'],roles=sorted(descriptor['roles']))
                    if shape not in examples:
                        examples.append(shape)
    refs=[r for r,t in reversed(state['terms'].items()) if t['world']==world and not t.get('unresolved') and not t.get('rule_variable')]
    refs.sort(key=lambda r:-scores.get(r,0))
    result = {r:{k:v for k,v in state['terms'][r].items() if k in ('label','kind','roles_seen')} for r in refs[:limit]}
    for ref in result.keys() & rule_shapes.keys():
        result[ref]['rule_shapes'] = rule_shapes[ref][:4]
        result[ref].setdefault('roles_seen',[])
    return result


def prove(memories,disputed=()):
    """Conservative four-valued evaluation. Conflicted premises cannot support a downstream proof."""
    def closure(blocked):
        known = {}
        changed = True
        while changed:
            changed = False
            for mid,m in memories.items():
                h = m['head']
                if h in known or h[1:] in blocked or not all(p in known for p in m['body']):
                    continue
                proof = {mid}
                for p in m['body']:
                    proof.update(known[p])
                known[h] = proof
                changed = True
        return known
    all_heads = closure(set(disputed))
    conflicts = set(disputed) | {h[1:] for h in all_heads if '+'+h[1:] in all_heads and '-'+h[1:] in all_heads}
    return closure(conflicts),conflicts


def think(state, now, limit=24, threshold=.20, *, operator_context=None):
    memories = retrieve(state,now,limit,threshold)
    proofs,conflicts = prove(memories,state.get('disputed',{}))
    assessments = {}
    for query in state['questions']:
        opposite = ('-' if query[0]=='+' else '+')+query[1:]
        assessments[query] = ('conflict' if query[1:] in conflicts else 'supported' if query in proofs
                              else 'contradicted' if opposite in proofs else 'unknown')
    state['assessments'] = assessments
    for atom,inquiry in state.get('inquiries',{}).items():
        inquiry['status'] = ('conflict' if atom[1:] in conflicts else
                             'supported' if atom in proofs else 'open')
        inquiry['proof'] = sorted(proofs.get(atom,()))
    candidates = {}
    for head,proof in proofs.items():
        sources = sorted({memories[k]['sources'][-1] for k in proof})
        asked = any(q[1:]==head[1:] for q in state['questions'])
        if not asked and (len(proof)<2 or len(sources)<2):
            continue
        terminal_id = next(k for k,m in memories.items() if k in proof and m['head']==head)
        terminal = memories[terminal_id]
        witnesses = {
            mid: dict(source_id=memories[mid].get('rule_quote_source') or memories[mid].get('quote_source'),
                      quote=memories[mid].get('rule_quote') or memories[mid]['quote'],
                      source_refs=list(memories[mid]['sources']), is_rule=bool(memories[mid]['body']))
            for mid in sorted(proof)
        }
        candidates[head] = dict(head=head, proof=sorted(proof), sources=sources,
                                terminal=terminal_id, proof_witnesses=witnesses,
                                quote=terminal['quote'], inferred=bool(terminal['body']), asked=asked)
    for head,prior in state['expressions'].items():
        if prior.get('revision') or head in proofs or not prior['inferred']:
            continue
        disrupted = {state['memories'][k]['head'][1:] for k in prior['proof']} & conflicts
        opposing = {k for k,m in memories.items() if not m['body'] and m['head'][1:] in disrupted}
        if opposing:
            evidence = sorted(set(prior['proof']) | opposing)
            sources = sorted(set(prior['sources']) | {memories[k]['sources'][-1] for k in opposing})
            marker = 'revision:'+head
            candidates[marker] = dict(head=marker,revision=True,proof=evidence,sources=sources,
                                      quote=prior['quote'],inferred=True,asked=True)
    if operator_context and operator_context[1]:
        from psyche.alias_inference import augment
        augment(state,now,operator_context,candidates,limit=limit,threshold=threshold)
    if operator_context and any(m.get('variables') for m in state['memories'].values()):
        from psyche.general_rule_inference import augment_general
        augment_general(state,now,operator_context[0],candidates,limit=limit,threshold=threshold,
                        operator_scopes=operator_context[1])
    return candidates
