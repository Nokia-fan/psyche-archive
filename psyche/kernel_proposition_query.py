"""Read what was reported, with its arguments, polarity and scope intact."""

import json
import re

from psyche.concept_reference import context_of, normalized
from psyche.conversation_recollection import _scoped_view
from psyche.grounded_reasoning import ident
from psyche.kernel_relation_query import IdentityQuery, cite_quotes, result, witnesses
from psyche.predicate_concepts import (
    concept_ref, explicit_name_apposition, is_naming, is_naming_operator, named_operators, naming_scope,
)


_DESCRIPTION = {'definition', 'category', 'explanation', 'explain', '认识', 'recognition', 'recognize'}
_EXPERIENCE = {
    'seeing': 'see', 'visual_perception': 'see', 'perception': 'see', 'see': 'see', '看到': 'see', '看见': 'see',
    'hearsay': 'hear_about', 'hear_about': 'hear_about', '听说': 'hear_about', '听别人说': 'hear_about',
    'imagination': 'imagine', 'imagine': 'imagine', '想象': 'imagine', '想像': 'imagine',
    'knowledge': 'know', 'know': 'know', '知道': 'know',
    'recognition': 'recognize', 'recognize': 'recognize', '认识': 'recognize', '认得': 'recognize',
}
_OPERATOR = {
    **_EXPERIENCE, '是': 'copula', '不是': 'copula', '为': 'copula',
    '在': 'location', '位于': 'location', '在里': 'location', '在中': 'location',
    '在里面': 'location', '在里面儿': 'location', '等于': 'equality', '不等于': 'equality',
    '想起': 'associate', '想到': 'associate', '想到了': 'associate', '联想': 'associate', '联想到': 'associate',
    '让': 'prompt', '使': 'prompt', '令': 'prompt',
    '也许': 'possible',
}
_VERIFICATION = {'verification', 'truth', 'is_true', 'truth_check'}
_PARTICIPANT = {'@speaker': 'speaker', '@addressee': 'addressee'}
_UNSAFE = ('reference_questions', 'reference_suggestions')
_CONJECTURES = ('猜', '猜测', '猜想', '推测', '推想', '猜到')
_DIRECT_MARKERS = re.compile(r'(?:(?:其实|当时|那时|昨天|刚才|刚刚|今天|前天|先前|起初|说实话)[，、\s]*)*')


def _inside_quote(text):
    delimiters = {'“': '”', '「': '」', '『': '』', '‘': '’', '"': '"'}
    closing = []
    for char in text:
        if closing and char == closing[-1]:
            closing.pop()
        elif char in delimiters:
            closing.append(delimiters[char])
    return bool(closing)


def direct_conjectures(graph, text, source, speaker):
    """Read the act of guessing even when the guessed referent is unresolved."""
    units = graph['units']
    embedded = {child for unit in units.values() for child in unit['links'].get('content', ())}
    for uid, unit in units.items():
        if (uid in embedded or unit['act'] != 'tell' or unit['polarity'] != 'positive' or unit['mode'] != 'plain'
                or any(uid in graph.get(field, {}) for field in _UNSAFE)):
            continue
        actor = unit['roles'].get('experiencer') or unit['roles'].get('agent')
        if actor != '@speaker' and not (graph['nodes'].get(actor) == 'person' and _span(graph, actor, text) == '我'):
            continue
        predicate = unit.get('predicate')
        if not predicate or normalized(_span(graph, predicate, text)) not in _CONJECTURES:
            continue
        if not (unit['links'].get('content') or unit['roles'].get('patient') or unit['roles'].get('target')):
            continue
        start, end = graph['spans'][uid]
        predicate_start, predicate_end = graph['spans'][predicate]
        if not start <= predicate_start < predicate_end <= end or _inside_quote(text[:start]):
            continue
        prefix = re.split(r'[。！？.!?；;\n]', text[:start])[-1].strip()
        quote = text[start:end]
        leading = quote.split('我', 1)
        # A nested quotation may contain the word 我, but it is not the
        # current speaker's conjecture. Direct utterance prefixes stay narrow.
        if len(leading) != 2 or not _DIRECT_MARKERS.fullmatch(prefix + leading[0]):
            continue
        if not re.fullmatch(r'(?:当时|那时|曾经|曾|一度|原先|之前|也|又|刚刚|刚才|昨天|今天|前天|先前|起初|\s)*',
                            text[start + len(leading[0]) + 1:predicate_start]):
            continue
        if end < len(text) and text[end] in '。！？.!?':
            quote = text[start:end + 1]
        yield {'source_id': source, 'speaker_id': speaker, 'quote': quote}


def _span(graph, node, text):
    start, end = graph['spans'][node]
    return text[start:end]


def graph_reports(graph, material, source, speaker, world, *, act='tell', state=None, names=None, spellings=()):
    """A single report can contain reports about experiences, with nested content."""
    aliases = graph.get('same_as', {})
    bindings = graph.get('bindings', {})
    unresolved = graph.get('identity', {})
    tentative = graph.get('reference_resolutions', {})
    foreign = graph.get('relative_to', {})
    units = graph['units']

    def argument(node):
        if node in _PARTICIPANT:
            role = _PARTICIPANT[node]
            return {'ref': [role, speaker] if role == 'speaker' else [role, world],
                    'label': node, 'kind': 'person'}
        if node == '@unknown':
            return {'ref': None, 'label': None, 'kind': 'unknown'} if act == 'ask' else None
        canonical = aliases.get(node, node)
        if (canonical in tentative or canonical in foreign or unresolved.get(canonical) == 'unresolved'
                or graph['nodes'].get(canonical) in (None, 'group', 'time', 'world')):
            return None
        anchor = _span(graph, canonical, material)
        kind = graph['nodes'][canonical]
        if kind == 'person' and anchor in ('我', '你'):
            return argument('@speaker' if anchor == '我' else '@addressee')
        return {'ref': bindings.get(canonical, 'term_' + ident([source, canonical])),
                'label': anchor, 'kind': kind, 'binding': 'prior' if canonical in bindings else
                'new' if unresolved.get(canonical) == 'new' else 'local'}

    def project(uid, *, embedded=False):
        unit = units[uid]
        modal = concept_ref(state or {}, 'possible') if unit['mode']=='possible' else None
        if (unit['act'] != ('embedded' if embedded else act)
                or any(uid in graph.get(field, {}) for field in _UNSAFE)
                or not embedded and not modal and unit['mode'] not in ('plain', 'unknown')
                or unit['mode'] == 'unknown' and (embedded or act != 'ask')
                or unit['form'] not in ('event', 'state', 'relation', 'definition', 'preference', 'utterance')
                or set(unit['links']) - {'content', 'before'}
                or 'world' in unit['roles']
                or unit['polarity'] == 'open' and act != 'ask'
                or not unit.get('predicate')):
            return None
        node = unit['predicate']
        quote = _span(graph, uid, material)
        surface = _span(graph, node, material)
        lexical = normalized(surface)
        untrimmed = lexical
        polarity = 'negative' if lexical in ('不是', '不等于') else unit['polarity']
        if polarity == 'negative':
            lexical = lexical.removeprefix('并').removeprefix('不').removeprefix('没')
        name_scope = naming_scope(graph, unit, material, quote) if is_naming_operator(lexical) else None
        if 'time' in unit['roles'] and not name_scope:
            return None
        if uid in graph.get('reference_ambiguities', {}) and not (
                name_scope and explicit_name_apposition(graph,unit,uid,material)):
            return None
        roles = {role: argument(ref) for role, ref in unit['roles'].items()
                 if not (name_scope and (role in ('location','time') or role=='agent' and ref=='@unknown'))}
        if ((not roles and not unit['links'].get('content') and unit.get('ask_for')!='reason')
                or any(value is None for value in roles.values())):
            return None
        namer = roles.get('agent')
        if namer and namer['kind']=='person' and namer['ref']!=['speaker',speaker]:
            name_scope = None
        if 'location' in roles and (target := roles['location']['label']):
            lexical = lexical.replace(normalized(target), '')
        possible_names = (names or {}).get((bindings.get(node), lexical), {})
        operator_source = None
        if lexical in spellings:
            if (len(possible_names)!=1 or unresolved.get(node) in ('unresolved', 'new')
                    or node in tentative or node in foreign):
                return None
            operator_source, = possible_names.values()
            if operator_source.get('inherent_polarity')=='negative':
                if untrimmed.removeprefix('并').startswith(('不','没')) and lexical!=untrimmed:
                    return None
                polarity = 'negative'
        operator = operator_source['operation'] if operator_source else _OPERATOR.get(lexical, lexical)
        semantic_ref = concept_ref(state or {}, operator)
        if semantic_ref and (unresolved.get(node) in ('new', 'unresolved') or node in tentative or node in foreign):
            return None
        children = [project(child, embedded=True) for child in unit['links'].get('content', ())]
        if children and any(child is None for child in children):
            return None
        if operator_source:
            actor = bool(set(roles) & {'agent', 'experiencer'})
            object_ = bool(set(roles) & {'patient', 'target'})
            if (operator=='possible' and len(children)!=1 or
                    operator=='copula' and not (object_ and 'value' in roles) or
                    operator not in ('possible','copula') and not (actor and (object_ or len(children)==1))):
                return None
        return {'unit': uid, 'source_id': source, 'speaker_id': speaker, 'world': world,
                'quote': quote, 'form': unit['form'], 'mode': unit['mode'], 'predicate': operator,
                'surface_predicate': surface, 'predicate_ref': bindings.get(node, 'term_' + ident([source,node])),
                'roles': roles, 'polarity': polarity, 'content': children,
                **({'scope_concept':modal} if modal else {}),
                **({'naming_scope':name_scope} if name_scope else {}),
                **({'operator_concept':semantic_ref} if semantic_ref else {}),
                **({'operator_source':operator_source} if operator_source else {})}

    for uid, unit in units.items():
        if unit['act'] == act:
            row = project(uid)
            if row:
                yield row


def _same_value(left, right):
    if left['ref'] is None or right['ref'] is None:
        return False
    return left['ref'] == right['ref']


def _same_proposition(query, report, *, embedded=False):
    if (query['predicate'] != report['predicate'] or query['roles'].keys() != report['roles'].keys()
            or len(query['content']) != len(report['content'])
            or 'possible' in (query['mode'],report['mode']) and query['mode'] != report['mode']
            or embedded and (query['polarity'] != report['polarity'] or query['mode'] != report['mode'])):
        return False
    return (all(_same_value(value, report['roles'][role]) for role, value in query['roles'].items())
            and all(_same_proposition(left, right, embedded=True)
                    for left, right in zip(query['content'], report['content'])))


def _record(row, *, role=None):
    return {**row, 'text': row['quote'], **({'matched_role': role} if role else {})}


def _quoted(row):
    return cite_quotes('你先前说过', [row['quote']])


class PropositionQuery:
    def __init__(self, kernel, session, state, need):
        self.k, self.session, self.state, self.need = kernel, session, state, need
        self._evidence = None

    def _graphs(self, *, conjectures_only=False):
        if not conjectures_only and self._evidence is not None:
            return self._evidence
        source = self.need['source_id']
        reasoning, world, speaker, receipts = _scoped_view(self.k, self.session, source,
            include_after_source=not conjectures_only and bool(self.need.get('allow_later_source_recheck')))
        self._receipts=receipts
        self._evidence = reasoning, (), ()
        if not world or not speaker:
            return self._evidence
        with self.k.db._get_connection() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone():
                return self._evidence
            rows = conn.execute('''SELECT source_id,material,graph_json FROM information_intake_v1
                WHERE session_id=? AND world=? AND speaker=? AND origin='external' AND graph_json IS NOT NULL''',
                (self.session, world, speaker)).fetchall()
        queries, reports = [], []
        scoped = [(sid,material,json.loads(graph)) for sid,material,graph in rows
                  if sid==source or (sid in receipts and receipts[sid][0]==material)]
        if conjectures_only:
            reports = [row for sid, material, graph in scoped if sid != source
                       for row in direct_conjectures(graph, material, sid, speaker)]
            self._evidence = None
            return reasoning, [], reports
        named_rows, observed = [], {}
        if self.state.get('predicate_concepts'):
            for sid, material, graph in scoped:
                if sid not in receipts or receipts[sid][1] is None:
                    continue
                at = receipts[sid][1]
                for row in graph_reports(graph, material, sid, speaker, world, state=self.state):
                    if is_naming(row):
                        named_rows.append((at,row))
                    elif row['mode']=='plain':
                        observed.setdefault(row['predicate_ref'], []).append((at,row['predicate']))
        for sid, material, graph in scoped:
            when = reasoning.get('scope_time') if sid==source else receipts[sid][1]
            names, spellings = named_operators(self.state,named_rows,observed,_OPERATOR,before=when)
            if sid == source:
                queries.extend(graph_reports(graph, material, sid, speaker, world, act='ask',
                                             state=self.state,names=names,spellings=spellings))
            else:
                reports.extend(graph_reports(graph, material, sid, speaker, world,
                                             state=self.state,names=names,spellings=spellings))
        quote = self.need['quote']
        self._evidence = reasoning, [q for q in queries if q['quote'] in quote or quote in q['quote']], reports
        return self._evidence

    def reported_hypotheses(self):
        """Only a prior speaker's own, explicitly expressed conjecture is observable."""
        from psyche.conversation_recollection import _TIME_RESTRICTION
        from psyche.question_recall import utterance_period
        state, _, reports = self._graphs(conjectures_only=True)
        cutoff = state.get('scope_time')
        if cutoff is None:
            return []
        recall = self.need['recall']
        question = self.need['quote']
        period = utterance_period(question, cutoff, recall.get('days_ago'))
        if period is None:
            time_cue = re.search(r'(刚才|刚刚|今天|昨天|前天)(?:我)?(?:曾经|曾|又|也)?(?:猜|推测|推想)', question)
            if time_cue:
                marker = time_cue[1]
                period = ((cutoff - 600., cutoff) if marker in ('刚才', '刚刚') else
                          utterance_period(question, cutoff, {'今天': 0, '昨天': 1, '前天': 2}[marker]))
        if period is None and _TIME_RESTRICTION.search(question):
            return []
        selected = []
        for row in reports:
            received = self._receipts[row['source_id']][1]
            if (received is None or received > cutoff or period and not period[0] <= received <= period[1]
                    or not all(term in question and term in row['quote'] for term in recall['terms'])):
                continue
            selected.append(dict(source_id=row['source_id'], quote=row['quote'], experienced_at=received,
                                 text=cite_quotes('你当时说过', [row['quote']]), epistemic_status='kernel_association',
                                 retrieval_match='reported_conjecture', evidence_refs=[row['source_id']]))
        return sorted(selected, key=lambda item: item['experienced_at'], reverse=True)[:2]

    def _anchors(self, label):
        _, questions, reports = self._graphs()
        norm = normalized(label)
        mentions = [value for q in questions for value in q['roles'].values()
                    if isinstance(value['ref'], str) and normalized(value['label']) == norm]
        bound = {value['ref'] for value in mentions if value.get('binding') == 'prior'}
        prior = {value['ref'] for row in reports for value in row['roles'].values()
                 if isinstance(value['ref'], str) and normalized(value['label']) == norm}
        if bound:
            return bound & prior
        if mentions and all(value.get('binding') == 'new' for value in mentions):
            return set()
        return prior

    def _incident(self, label):
        _, _, reports = self._graphs()
        anchors = self._anchors(label)
        if len(anchors) != 1:
            return []
        target = next(iter(anchors))
        return [_record(row, role=role) for row in reports for role, value in row['roles'].items()
                if value['ref'] == target]

    def identity(self):
        entity = self.state['entities'].get(self.need['subject'], {})
        label = entity.get('name')
        named_sources = {}
        if label and not entity.get('role'):
            for item in self._incident(label):
                if item['roles'][item['matched_role']]['kind'] == ('person' if self.need['predicate'] == 'identity'
                                                                  else entity.get('kind')):
                    named_sources.setdefault(entity['id'], []).append(item)
        return IdentityQuery(self.k).answer(self.session, self.state, self.need, named_sources=named_sources)

    def _description(self, predicate):
        state, need = self.state, self.need
        entity = state['entities'].get(need['subject'], {})
        label = entity.get('name', '')
        explicit = {'definition', 'category', 'explanation'}
        query_scope = context_of(need, entity)
        claims = [c for c in state.get('assertions', ()) if c.get('subject') == need['subject']
                  and c.get('predicate') in explicit and c.get('status') == 'active'
                  and c.get('mode') == 'reported' and c.get('source_id') != need['source_id']
                  and c.get('state_scope') != 'plan' and c.get('context', {}) == query_scope]
        direct = [{'source_id': c['source_id'], 'text': c['value'], 'quote': c['quote'], 'claim_id': c['id'],
                   'predicate': c['predicate'], 'roles': {'subject': c['subject']}} for c in claims]
        hints = []
        if not query_scope and label:
            for row in self._incident(label):
                if (row['form'] == 'definition' and row['mode']=='plain'
                        and row['matched_role'] in ('patient', 'target', 'agent') and not row['content']):
                    if row['polarity'] == 'positive':
                        direct.append(row)
                    elif row['polarity'] == 'negative':
                        hints.append(row)
                elif row['polarity'] in ('positive', 'negative'):
                    hints.append(row)
        if not direct and len(self._anchors(label)) > 1:
            return result(f'“{label}”有多个有记录的所指。你说的是哪一个？',
                          stance='clarification', intent='clarify_request')
        if direct:
            quotes = list(dict.fromkeys(row['quote'] for row in direct))
            return result(cite_quotes('我保存的说明是', quotes[:3]), direct)
        for row in witnesses(state, need['subject'], context=query_scope, exclude_source=need['source_id']):
            if row['predicate'] not in ('values', 'expression_preference'):
                hints.append(row)
        hints = list({(row['source_id'], row['quote']): row for row in hints}.values())[-3:]
        recognizing = _EXPERIENCE.get(predicate) == 'recognize'
        if hints:
            boundary = '我能认出这个称呼。' if recognizing else '我还不能确认它是什么。'
            return result(cite_quotes(boundary + '先前的记录有', [row['quote'] for row in hints]), hints,
                          stance='supported' if recognizing else 'partial')
        return result('我还没有足够的记录认出你指的是谁。' if recognizing
                      else '我还没有足够的记录确认它是什么。')

    def _reason_for_event(self, query):
        from psyche.grounded_reasoning import prove, retrieve
        if not query or query['content'] or query['mode']=='possible':
            return result('我还没能确定你想解释的是哪件事。')
        if derived := self._general_rule_answer(query, reason=True):
            return derived
        reasoning,_,_=self._graphs()
        roles={key:argument['ref'] for key,argument in query['roles'].items()}
        if None in roles.values():
            return result('我还没能确定你指的是哪件事。')
        atom=ident([query['world'],query['form'],query['predicate_ref'],roles])
        head=('-' if query['polarity']=='negative' else '+')+atom
        now=reasoning.get('scope_access_time',0)
        memories=retrieve(reasoning,now) if reasoning.get('memories') else {}
        proofs,conflicts=prove(memories)
        naming_links, query_basis = {}, None
        operator_context = getattr(self.k.reasoning,'operator_context',None)
        if operator_context and reasoning.get('memories'):
            from psyche.alias_inference import project_atom, variants
            context = operator_context(self.session,reasoning,now)
            receipts,scopes = context
            scope = (query['speaker_id'],query['world'])
            source = query['source_id']
            if scope in scopes and source in receipts:
                descriptor = dict(predicate=query['predicate_ref'],roles=roles,world=query['world'],form=query['form'])
                projected,basis = project_atom(head,descriptor,[source],receipts,scopes[scope][0],scope[1])
                for selected, view, links, scoped_proofs, scoped_conflicts, _ in variants(reasoning,now,context):
                    if selected != scope:
                        continue
                    visible = retrieve({'memories':view},now)
                    for mid, rule in visible.items():
                        if rule['head']!=projected or not rule['body']:
                            continue
                        witnesses = {mid, *(item for p in rule['body'] for item in scoped_proofs.get(p, ()))}
                        disrupted = {p[1:] for p in (*rule['body'],projected)} & scoped_conflicts
                        witnesses.update(item for item,m in view.items() if m['head'][1:] in disrupted)
                        if basis or any(links[item] for item in witnesses):
                            memories,proofs,conflicts = visible,scoped_proofs,scoped_conflicts
                            head,atom,naming_links,query_basis = projected,projected[1:],links,basis
                            break
                    break
        rules=[]
        for mid,memory in memories.items():
            if memory['head']!=head or not memory['body']:
                continue
            quote=memory.get('rule_quote')
            source=memory.get('rule_quote_source')
            if not quote or source not in self._receipts or quote not in self._receipts[source][0]:
                continue
            established=atom not in conflicts and all(p in proofs for p in memory['body'])
            rules.append((established,source,quote,mid,memory))
        if not rules:
            return result('关于这件事，我还没有找到能解释原因的条件记录。')
        established,source,quote,rule_id,rule=max(rules,key=lambda candidate:(candidate[0],self._receipts[candidate[1]][1]))
        evidence=[{'source_id':source,'quote':quote,'text':quote,'predicate':'conditional_rule'}]
        checked = {rule_id, *(mid for p in rule['body'] for mid in proofs.get(p, ()))}
        disputed = {p[1:] for p in (*rule['body'],head)} & conflicts
        contrary = {mid:m for mid,m in memories.items() if not m['body'] and m['head'][1:] in disputed}
        checked.update(contrary)
        designations = {item['source_id']:item for mid in checked for item in naming_links.get(mid, ())}
        if query_basis:
            designations[query_basis['source_id']] = query_basis
        evidence.extend({**item,'text':item['quote'],'predicate':'predicate_designation'}
                        for key,item in sorted(designations.items()) if key in self._receipts)
        premises=[]
        if established:
            for mid in sorted(set().union(*(proofs[p] for p in rule['body']))):
                witness=memories[mid]
                sid=witness.get('rule_quote_source') if witness['body'] else witness['quote_source']
                wording=witness.get('rule_quote') if witness['body'] else witness['quote']
                if not wording or sid not in self._receipts or wording not in self._receipts[sid][0]:
                    established=False
                    break
                premises.append({'source_id':sid,'text':wording,'quote':wording,'predicate':'premise_evidence'})
        if established:
            evidence.extend(premises)
            content=cite_quotes('我依据的条件是',[quote])+cite_quotes('用到的前提有',
                        list(dict.fromkeys(row['text'] for row in premises)))
            return result(content+'按这些记录可以推出这个结果。',evidence)
        for memory in contrary.values():
            wording, sid = memory['quote'], memory.get('quote_source')
            if sid in self._receipts and wording in self._receipts[sid][0]:
                evidence.append(dict(source_id=sid,text=wording,quote=wording,predicate='conflicting_premise'))
        return result(cite_quotes('有一条相关的条件记录',[quote])+'这些前提是否在这次事情中成立，我还不能确认。',
                      evidence,stance='partial')

    def _general_rule_answer(self, query, *, reason=False):
        """Give the scoped conditional proof without treating its result as a perception."""
        from copy import deepcopy
        reasoning, _, _ = self._graphs()
        consider = getattr(self.k.reasoning,'consider',None)
        if (not consider or query['mode']!='plain' or query['content']
                or not any(m.get('variables') for m in reasoning.get('memories', {}).values())):
            return None
        roles = {name:value['ref'] for name,value in query['roles'].items()}
        if None in roles.values():
            return None
        atom = ident([query['world'],query['form'],query['predicate_ref'],roles])
        requested = ('-' if query['polarity']=='negative' else '+')+atom
        scope = query['speaker_id'],query['world']
        query_basis = None
        context_reader = getattr(self.k.reasoning,'operator_context',None)
        if context_reader:
            from psyche.alias_inference import project_atom
            receipts, operators = context_reader(self.session,reasoning,reasoning['scope_access_time'])
            if query['source_id'] in receipts and scope in operators:
                descriptor = dict(world=query['world'],form=query['form'],predicate=query['predicate_ref'],roles=roles)
                requested,query_basis = project_atom(requested,descriptor,[query['source_id']],
                                                     receipts,operators[scope][0],scope[1])
                atom = requested[1:]
        scoped = deepcopy(reasoning)
        candidates = consider(self.session,scoped,reasoning['scope_access_time'])
        alternatives = [requested] if reason else [requested,('-' if requested[0]=='+' else '+')+atom]
        for head in alternatives:
            candidate = candidates.get(head, {})
            if (candidate.get('general_scope') != list(scope)
                    or not candidate.get('general_instances')):
                continue
            evidence = [{**witness,'text':witness['quote'],'memory_id':mid,
                         'general_instances':candidate['general_instances']}
                        for mid,witness in candidate['proof_witnesses'].items()
                        if witness['source_id'] in self._receipts]
            if len(evidence)!=len(candidate['proof_witnesses']):
                continue
            named_rows = [*candidate.get('operator_sources', ()), *([query_basis] if query_basis else [])]
            naming = {(item['source_id'],item['quote']):item for item in named_rows}
            if any(ref not in self._receipts or quote not in self._receipts[ref][0] for ref,quote in naming):
                continue
            conditionals = [item['quote'] for item in evidence
                            if reasoning['memories'][item['memory_id']]['body']]
            observations = [item['quote'] for item in evidence
                            if not reasoning['memories'][item['memory_id']]['body']]
            text = cite_quotes('我采用的条件规则是',conditionals)+cite_quotes('这次对应的前提记录是',observations)
            if naming:
                text += cite_quotes('理解前提时采用的用词记录是',[item['quote'] for item in naming.values()])
                evidence.extend({**item,'text':item['quote'],'predicate':'predicate_designation'} for item in naming.values())
            return result(text+('按这些记录可以推出这个结果。' if head==requested else
                                '按这些记录可以推出相反结果。'),evidence,
                          stance='supported' if head==requested else 'contradicted')
        return None

    def _yes_no(self, query, reports, *, knowledge=False):
        related = [_record(row) for row in reports if _same_proposition(query, row)]
        if not related:
            return None
        polarity = {row['polarity'] for row in related}
        if len(polarity) > 1:
            return result('这件事在先前的记录里有相反的说法，我还不能确认。', related, stance='conflict')
        supported = (next(iter(polarity)) == 'negative') == (query['polarity'] == 'negative')
        if knowledge:
            content = '我记得这个说法。' if supported else '我有一条说法指向相反结论。'
        else:
            content = '按已有说法，是的。' if supported else '按已有说法，答案是否定的。'
        return result(content + _quoted(related[-1]), related, stance='supported' if supported else 'contradicted')

    def _about_object(self, query, *, recognition):
        targets = [v for r, v in query['roles'].items() if r in ('patient', 'target')]
        if len(targets) != 1 or not (label := targets[0]['label']):
            return None
        rows = self._incident(label)
        if not rows:
            return None
        prefix = '我认得这个称呼。' if recognition else '我有关于这个对象的记录。'
        return result(prefix + _quoted(rows[-1]), rows[-3:])

    def _association(self, query):
        if query['predicate'] != 'prompt' or len(query['content']) != 1:
            return None
        prompted = query['content'][0]
        addressee = ['addressee', query['world']]
        recipient = query['roles'].get('patient', {}).get('ref')
        actor = prompted['roles'].get('experiencer', {}).get('ref')
        cue = query['roles'].get('agent', {})
        label = cue.get('label')
        if (prompted['predicate'] != 'associate' or prompted['polarity'] != 'open'
                or recipient != addressee or actor != addressee or not label or not isinstance(cue['ref'], str)):
            return None
        evidence = self._incident(label)
        entity = self.state['entities'].get(self.need['subject'], {})
        if normalized(label) == normalized(entity.get('name', '')):
            identity_need = {**self.need, 'predicate': 'identity'}
            sources = {entity['id']: evidence} if evidence else {}
            identity = IdentityQuery(self.k).answer(self.session, self.state, identity_need, named_sources=sources)
            if identity['intent'] == 'clarify_request':
                return identity
            description = next((row for row in identity['evidence']
                                if row.get('predicate') == 'self_description'), None)
            if description:
                return result('这个称呼让我联想到自己的身份。我是' + description['text'] + '。',
                              [{**description, 'retrieval': 'prompted_association'}])
        if evidence:
            return result('这个线索让我联想到先前你提到的内容。' + _quoted(evidence[-1]),
                          [{**evidence[-1], 'retrieval': 'prompted_association'}])
        return result('我暂时没有从这个线索找到明确的联系。')

    def _answer(self):
        predicate = self.need['predicate']
        if predicate == 'historical_judgment_basis':
            from psyche.experienced_reasons import judgment_basis
            with self.k.db._get_connection() as conn:
                return judgment_basis(conn, self.session, self.need['source_id'])
        if predicate in ('name', 'identity', 'relationship'):
            return self.identity()
        experience = _EXPERIENCE.get(predicate)
        _, queries, reports = self._graphs()
        query = queries[0] if len(queries) == 1 else None
        if predicate == 'reason_for_event':
            return self._reason_for_event(query)
        if query and (association := self._association(query)):
            return {**association, 'situated': True}
        if query and (query.get('scope_concept') or query.get('operator_concept') and
                      query['predicate']=='possible' and len(query['content'])==1):
            related = [_record(row) for row in reports if _same_proposition(query, row)
                       and row['polarity']==query['polarity']]
            if related:
                return result('我有相关的不确定表述。'+_quoted(related[-1]), related, stance='partial')
            return result('我还没有足够的记录确认这种可能性。')
        if query and query['predicate'] in set(_EXPERIENCE.values()) and (
                query['content'] or all(v['ref'] is not None for v in query['roles'].values())):
            experience = query['predicate']
        if experience and query and query['predicate'] == experience:
            target_roles = [v['ref'] for r, v in query['roles'].items() if r in ('agent', 'experiencer')]
            own = ['addressee', query['world']] in target_roles
            if own and experience == 'know' and len(query['content']) == 1 and query['polarity'] != 'negative':
                answer = self._yes_no(query['content'][0], reports, knowledge=True)
                if answer:
                    return answer
            if own and experience in ('know', 'recognize') and not query['content'] and query['polarity'] != 'negative':
                answer = self._about_object(query, recognition=experience == 'recognize')
                if answer:
                    return answer
            known = self._yes_no(query, reports)
            if known:
                if own:
                    return result(_quoted(known['evidence'][-1]) + '我还没有独立的记录核对这项经历。',
                                  known['evidence'], stance='partial')
                return known
            if experience != 'recognize' or self.need['subject'] == self.state.get('self_id'):
                return result('我还没有足够的记录确认这项经历。')
        if predicate in _DESCRIPTION:
            return self._description(predicate)
        if (query and query['form'] in ('event', 'state', 'relation') and query['polarity'] in ('positive', 'negative')
                and not query['content'] and all(v['ref'] is not None for v in query['roles'].values())):
            answer = self._yes_no(query, reports)
            if answer:
                return answer
            if answer := self._general_rule_answer(query):
                return answer
        if predicate in _VERIFICATION or experience:
            return result('我还没有足够的记录确认。')
        return None

    def answer(self):
        answer = self._answer()
        if not answer or not self._evidence or not answer['evidence']:
            return answer
        _, queries, _ = self._evidence

        def bases(row):
            if row.get('operator_source'):
                yield row['operator_source']
            for child in row.get('content', ()):
                yield from bases(child)

        rows = [*(queries if len(queries)==1 else ()), *answer['evidence']]
        proofs = {item['source_id']:item for row in rows for item in bases(row)}
        if proofs:
            answer['operator_sources'] = list(proofs.values())
        return answer


def proposition_frame(kernel, session, state, need):
    if need.get('mode') != 'answer' or need.get('response_kind'):
        return None
    if need.get('subject')==state.get('self_id'):
        from psyche.kernel_self_observation import KernelSelfObservation
        if need.get('predicate') in KernelSelfObservation.attributes:
            return None
    answer = PropositionQuery(kernel, session, state, need).answer()
    if not answer:
        return None
    evidence = answer['evidence']
    refs = list(dict.fromkeys(row['source_id'] for row in [*evidence, *answer.get('operator_sources',())])) or ['kernel:' + need['id']]
    kind = 'question' if answer['intent'] == 'clarify_request' else 'self_knowledge'
    meaning = {'id': 'grounded_answer:' + need['id'], 'text': answer['content'], 'kind': kind,
               'source_id': refs[0], 'evidence_refs': refs, 'propositions': evidence,
               **({'operator_sources':answer['operator_sources']} if answer.get('operator_sources') else {})}
    return {'intent': answer['intent'], 'stance': answer['stance'], 'evidence': evidence,
            'question': need['quote'], 'attribute': need['predicate'], 'speech_meanings': [meaning],
            'answer_reader': 'scoped_proposition', 'situated': bool(answer.get('situated'))}
