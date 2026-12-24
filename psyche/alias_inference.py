"""Interpret proved names in a scoped view of stored propositions."""

from collections import defaultdict
import json

from psyche.concept_reference import normalized
from psyche.grounded_reasoning import ident, prove, retrieve
from psyche.kernel_proposition_query import _OPERATOR, graph_reports
from psyche.predicate_concepts import is_naming


_ACTOR_ROLES = {'agent','experiencer'}
_EXPERIENTIAL_OPERATIONS = {'see','recognize','imagine','know'}


def read_context(conn, session, state, now):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone():
        return {}, {}
    receipts, declarations = {}, defaultdict(list)
    rows = conn.execute("""SELECT r.source,r.speaker,r.world,r.received,r.rowid,r.text,i.graph_json
        FROM reasoning_inbox r LEFT JOIN information_intake_v1 i ON i.session_id=r.session
          AND i.source_id=r.source AND i.origin=r.origin AND i.world=r.world AND i.speaker=r.speaker
          AND i.material=r.text
        WHERE r.session=? AND r.origin='external' AND r.status='integrated'
          AND r.speaker IS NOT NULL AND r.received<=? ORDER BY r.received,r.rowid""", (session,now))
    for source, speaker, world, at, ordinal, text, graph in rows:
        scope = (speaker, world)
        order = (at, ordinal)
        receipts[source] = (scope, order, text)
        if graph and any(word in text for word in ('称作','称为','叫')):
            declarations[scope].extend((order,row) for row in graph_reports(json.loads(graph),text,source,speaker,world)
                                       if is_naming(row))
    if not declarations:
        return (receipts if any(m.get('variables') for m in state['memories'].values()) else {}), {}
    atoms = state.get('atoms', {})
    seen, actor_schemas = defaultdict(dict), defaultdict(lambda:defaultdict(list))
    for memory in state['memories'].values():
        for source in memory['sources']:
            if source not in receipts:
                continue
            scope, order, _ = receipts[source]
            for atom in [memory['head'], *memory['body']]:
                descriptor = atoms.get(atom, {})
                ref = descriptor.get('predicate')
                if ref:
                    seen[scope][ref] = min(order,seen[scope].get(ref,order))
                    actor_schemas[scope][ref].append((order,frozenset(descriptor['roles']) & _ACTOR_ROLES))
    scopes = {}
    for scope, rows in declarations.items():
        active, changes, introduced = defaultdict(dict), defaultdict(list), {}
        for order, row in rows:
            roles = row['roles']
            canonical = roles.get('patient') or roles.get('agent')
            alias = roles.get('value') or roles.get('target')
            if not canonical or not alias or canonical.get('binding')!='prior':
                continue
            ref, alias_ref = canonical['ref'], alias['ref']
            old, new = state['terms'].get(ref, {}), state['terms'].get(alias_ref, {})
            alias_operation = _OPERATOR.get(normalized(alias['label']))
            if (ref==alias_ref or old.get('kind')!='concept' or new.get('kind')!='concept'
                    or old.get('world')!=scope[1] or new.get('world')!=scope[1]
                    or old.get('unresolved') or new.get('unresolved')
                    or normalized(canonical['label'])!=normalized(old['label'])
                    or normalized(alias['label'])!=normalized(new['label'])
                    or normalized(old['label']) in ('不是','不等于')
                    or alias_operation and alias_operation != _OPERATOR.get(normalized(old['label']))
                    or ref not in seen[scope] or seen[scope][ref]>=order):
                continue
            proof = dict(source_id=row['source_id'],quote=row['quote'],canonical=ref,alias=alias_ref,
                         speaker=scope[0],world=scope[1],polarity=row['polarity'],naming_scope=row['naming_scope'],
                         unit=row['unit'])
            if _OPERATOR.get(normalized(old['label'])) in _EXPERIENTIAL_OPERATIONS:
                role_shapes = {roles for at,roles in actor_schemas[scope][ref] if at<order}
                if len(role_shapes)==1:
                    actor_roles, = role_shapes
                    if len(actor_roles)==1:
                        proof['established_actor_role'], = actor_roles
            changes[alias_ref].append(proof)
            if row['polarity']=='positive':
                introduced.setdefault(alias_ref,order)
                if ((alias_ref not in seen[scope] or seen[scope][alias_ref]>introduced[alias_ref])
                        and set(active[alias_ref]) <= {ref}):
                    proof['adopted_as_operator_declaration'] = True
                active[alias_ref].setdefault(ref,(order,proof))
            elif row['polarity']=='negative':
                if active[alias_ref].pop(ref,None):
                    proof['adopted_as_operator_declaration'] = True
        if changes:
            scopes[scope] = ({alias:next(iter(options.values())) for alias,options in active.items()
                              if len(options)==1 and (alias not in seen[scope] or
                                 seen[scope][alias] > introduced[alias])}, changes)
    return receipts, scopes


def declared_units(context, source):
    return {item['unit'] for _,changes in context[1].values()
            for rows in changes.values() for item in rows
            if item['source_id']==source and item.get('adopted_as_operator_declaration')}


def scoped_memory(memory, sources, receipts):
    """Take an exact wording and exposure time from the selected source scope."""
    witnesses = {}
    for source in sources:
        whole, quote = None, None
        if memory['body']:
            wordings = memory.get('rule_source_quotes', {}).get(source, ())
            if wordings:
                whole, start, end = wordings[0]
                quote = whole[start:end]
            if memory.get('rule_quote_source')==source and memory.get('rule_quote'):
                whole = memory['rule_quote']
                if memory.get('quote_source')==source:
                    quote = memory['quote']
        else:
            quote = memory.get('source_quotes', {}).get(source)
        if not quote and memory.get('quote_source')==source:
            quote = memory['quote']
        if quote and quote in receipts[source][2] and (not memory['body'] or whole and whole in receipts[source][2]):
            witnesses[source] = (whole,quote)
    if not witnesses:
        return None
    witness = next(reversed(witnesses))
    whole, quote = witnesses[witness]
    return {**memory,'sources':list(witnesses),'quote':quote,'quote_source':witness,
            'rule_quote':whole,'rule_quote_source':witness if whole else None,
            'traces':memory['traces'] if len(witnesses)==len(memory['sources']) else
                     [(receipts[source][1][0],1.) for source in witnesses]}


def annotate_catalog(catalog, state, context, speaker, world):
    """Give translation the role names of an already established operation."""
    active, _ = context[1].get((speaker,world), ({},{}))
    for alias, (_,proof) in active.items():
        if alias not in catalog:
            continue
        operation = state['terms'][proof['canonical']]
        catalog[alias] = {**catalog[alias], 'declared_predicate':operation['label'],
                          'roles_seen':operation.get('roles_seen', ())}


def project_descriptor(descriptor, sources, receipts, active, world):
    ref = descriptor.get('predicate')
    if ref not in active or descriptor.get('world')!=world:
        return descriptor, None
    order, basis = active[ref]
    if any(receipts[source][1]<=order for source in sources):
        return descriptor, None
    roles = descriptor['roles']
    original_role = basis.get('established_actor_role')
    actor_roles = _ACTOR_ROLES & roles.keys()
    if original_role and len(actor_roles)==1 and original_role not in actor_roles:
        supplied_role, = actor_roles
        roles = {**roles}
        roles[original_role] = roles.pop(supplied_role)
        basis = {**basis,'aligned_actor_role':{'from':supplied_role,'to':original_role}}
    return {**descriptor,'predicate':basis['canonical'],'roles':roles},basis


def project_atom(atom, descriptor, sources, receipts, active, world):
    projected,basis = project_descriptor(descriptor,sources,receipts,active,world)
    return (atom[0]+ident([world,projected['form'],projected['predicate'],projected['roles']]),basis) if basis else (atom,None)


def scoped_operator_memory(memory, atoms, scope, receipts, active):
    """Project only read-time predicate identities, keeping their source's literal wording."""
    if memory['world']!=scope[1]:
        return None
    sources = [source for source in memory['sources'] if source in receipts and receipts[source][0]==scope]
    predicates = {atoms.get(atom,{}).get('predicate') for atom in (memory['head'],*memory['body'])}
    orders = [active[ref][0] for ref in predicates if ref in active]
    if orders:
        sources = [source for source in sources if receipts[source][1]>max(orders)] or sources
    view = scoped_memory(memory,sources,receipts)
    if not view:
        return None
    results, descriptions, witnesses = [], {}, []
    for atom in (view['head'],*view['body']):
        descriptor,basis = project_descriptor(atoms.get(atom,{}),view['sources'],receipts,active,scope[1])
        if basis:
            atom = atom[0]+ident([scope[1],descriptor['form'],descriptor['predicate'],descriptor['roles']])
            descriptions[atom] = descriptor
            witnesses.append(basis)
        results.append(atom)
    return {**view,'head':results[0],'body':results[1:]},descriptions,witnesses


def withdrawn_designations(naming,receipts,active,changes):
    for basis in naming:
        alias = basis['alias']
        old = receipts.get(basis['source_id'])
        if not old or alias in active and active[alias][1]['source_id']==basis['source_id']:
            continue
        yield from (change for change in changes.get(alias,()) if receipts[change['source_id']][1]>old[1])


def variants(state, now, context, *, limit=24, threshold=.20):
    """Return evidence per scoped naming convention without changing the stored atoms."""
    receipts, scopes = context
    all_memories = state['memories']
    for scope, (active, changes) in scopes.items():
        if not active:
            continue

        def substitute(atom, sources):
            descriptor = state.get('atoms', {}).get(atom) or state['questions'].get(atom, {})
            return project_atom(atom,descriptor,sources,receipts,active,scope[1])

        scoped, links = {}, {}
        facts = set()
        for mid, memory in all_memories.items():
            projected = scoped_operator_memory(memory,state.get('atoms',{}),scope,receipts,active)
            if not projected:
                continue
            view,_,links[mid] = projected
            scoped[mid] = view
            if not view['body']:
                facts.add(view['head'])
        blocked = {head[1:] for head in facts if '+'+head[1:] in facts and '-'+head[1:] in facts}
        visible = retrieve({'memories':scoped},now,limit,threshold)
        proofs, conflicts = prove(visible,blocked)
        questions = {}
        for head, question in state['questions'].items():
            source = question['source']
            if source in receipts and receipts[source][0]==scope:
                questions[head] = substitute(head,[source])
        yield scope, scoped, links, proofs, conflicts, questions


def augment(state, now, context, candidates, *, limit, threshold):
    """Add scoped proofs and their naming witnesses to the ordinary inference turn."""
    receipts, scopes = context
    current = set()
    conflict_views = {}
    challenged = {}
    for scope, memories, links, proofs, conflicts, questions in variants(state,now,context,limit=limit,threshold=threshold):
        conflict_views[scope] = (memories,links,conflicts)
        for head, candidate in {**state['expressions'], **candidates}.items():
            if (candidate.get('revision') or candidate.get('general_instances') or not candidate['inferred']
                    or not set(candidate['proof']) <= memories.keys()):
                continue
            disrupted = {memories[mid]['head'][1:] for mid in candidate['proof']} & conflicts
            opposing = {mid for mid,m in memories.items() if not m['body'] and m['head'][1:] in disrupted}
            if opposing and any(links[mid] for mid in opposing):
                challenged[head] = (scope,opposing)
                candidates.pop(head,None)
                inquiry = state.get('inquiries', {}).get(head)
                if inquiry and inquiry['origin'] in receipts and receipts[inquiry['origin']][0]==scope:
                    inquiry.update(status='open',proof=[])
                for question in questions:
                    if question[1:]==head[1:] and state['assessments'].get(question) in ('supported','contradicted'):
                        state['assessments'][question] = 'unknown'
        answers = defaultdict(list)
        for original, (head,basis) in questions.items():
            opposite = ('-' if head[0]=='+' else '+')+head[1:]
            operator_used = basis or any(links[mid] for mid in proofs.get(head, set()) | proofs.get(opposite, set()))
            if not operator_used and head[1:] in conflicts:
                operator_used = any(links[mid] and m['head'][1:]==head[1:] for mid,m in memories.items())
            if not operator_used:
                continue
            assessments = state['assessments']
            assessment = ('conflict' if head[1:] in conflicts else 'supported' if head in proofs
                          else 'contradicted' if opposite in proofs else 'unknown')
            if assessment!='unknown':
                assessments[original] = assessment
            if head in proofs or opposite in proofs:
                answers[head if head in proofs else opposite].append((original,basis))
        for head, ids in proofs.items():
            proof = sorted(ids)
            terminal_id = next(mid for mid in proof if memories[mid]['head']==head)
            terminal = state['memories'][terminal_id]
            matched = answers.get(head, ())
            original_question, question_basis = matched[0] if matched else (None,None)
            naming = [basis for mid in proof for basis in links[mid]]
            if question_basis:
                naming.append(question_basis)
            if not naming or not terminal['body']:
                continue
            facts = sorted({memories[mid]['sources'][-1] for mid in proof})
            if not matched and len(facts)<2:
                continue
            original_head = terminal['head']
            current.add((scope,original_head))
            inquiry = state.get('inquiries', {}).get(original_head)
            if inquiry and inquiry['origin'] in receipts and receipts[inquiry['origin']][0]==scope:
                inquiry.update(status='supported',proof=proof)
            naming = list({basis['source_id']:basis for basis in naming}.values())
            candidate = dict(head=original_head, proof=proof, terminal=terminal_id, quote=terminal['quote'],
                             sources=[*facts, *(basis['source_id'] for basis in naming if basis['source_id'] not in facts)],
                             factual_sources=facts, operator_sources=naming, inferred=True, asked=bool(matched),
                             proof_witnesses=_witnesses(memories,proof))
            candidate['quote'] = memories[terminal_id]['quote']
            if original_question:
                candidate['question_head'] = original_question
            prior = candidates.get(original_head)
            if not prior or candidate['asked'] and not prior['asked']:
                candidates[original_head] = candidate
    for head, prior in state['expressions'].items():
        if prior.get('general_instances'):
            continue
        naming = prior.get('operator_sources')
        challenge = challenged.get(head)
        if not (naming or challenge) or prior.get('revision') or head in candidates:
            continue
        scope = challenge[0] if challenge else (naming[0]['speaker'],naming[0]['world'])
        if scope not in scopes or (scope,head) in current:
            continue
        active, changes = scopes[scope]
        withdrawn = list(withdrawn_designations(naming or (),receipts,active,changes))
        supported = set(prior['proof'])
        memories, links, conflicts = conflict_views.get(scope, ({},{},set()))
        disrupted = {memories[mid]['head'][1:] for mid in supported if mid in memories} & conflicts
        opposing = {mid for mid,m in memories.items() if not m['body'] and m['head'][1:] in disrupted}
        if withdrawn or opposing:
            correction = {basis['source_id']:basis for basis in [*withdrawn,*(item for mid in sorted(opposing) for item in links[mid])]}
            proofs = sorted(supported | opposing)
            sources = list(dict.fromkeys([*prior['sources'], *(memories[mid]['sources'][-1] for mid in sorted(opposing)), *correction]))
            marker = 'revision:' + head
            candidates[marker] = dict(prior,head=marker,revision=True,asked=True,proof=proofs,sources=sources,
                                      revision_reason='operator_scope_changed' if withdrawn else 'operator_premise_conflict',
                                      operator_corrections=list(correction.values()),
                                      proof_witnesses={**prior.get('proof_witnesses', {}), **_witnesses(memories,opposing)})


def _witnesses(memories, proof):
    return {mid: dict(source_id=memories[mid]['rule_quote_source'] or memories[mid]['quote_source'],
                      quote=memories[mid]['rule_quote'] or memories[mid]['quote'],
                      source_refs=memories[mid]['sources']) for mid in proof}
