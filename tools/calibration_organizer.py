"""Deterministic, read-only rendering of already compiled and judged material."""

from psyche.grounded_reasoning import incorporate, initial


_ACTS = {
    'tell': '陈述', 'ask': '提问', 'request': '请求', 'commit': '承诺', 'express': '表达',
    'acknowledge': '应答', 'embedded': '嵌入内容', 'unknown': '言语行为未定',
}
_FORMS = {
    'event': '事件', 'state': '状态', 'relation': '关系', 'definition': '定义',
    'regularity': '条件规则', 'method': '做法', 'preference': '偏好', 'intention': '意图',
    'utterance': '引述', 'unknown': '内容未定',
}
_MODES = {
    'plain': '直接表述', 'possible': '可能', 'intended': '打算', 'desired': '愿望',
    'counterfactual': '假设情形', 'unknown': '模态未定',
}
_POLARITY = {'positive': '肯定', 'negative': '否定', 'open': '肯否悬置'}
_ROLES = {
    'agent': '施事', 'experiencer': '感受者', 'patient': '受影响者', 'target': '所指对象', 'value': '内容值',
    'instrument': '工具', 'location': '地点', 'time': '时间', 'recipient': '接收者', 'world': '叙述范围',
}
_LINKS = {
    'content': '所述内容', 'condition': '条件', 'consequence': '条件成立时的后件',
    'step': '步骤', 'before': '早于', 'corrects': '纠正目标',
}
_ASSESSMENTS = {
    'supported': '已有可用依据支持', 'contradicted': '已有可用依据支持相反命题',
    'unknown': '现有内核判断悬置', 'conflict': '内核发现冲突，保留分歧',
    'open': '仍待条件依据',
}


def _quote(material, graph, node):
    span = graph['spans'].get(node)
    return material[slice(*span)] if span else None


def _label(material, graph, ref, speaker, quoted):
    if ref == '@speaker':
        if quoted:
            return '引述中的发话者（身份未直接标注）'
        return f'输入发话者〈{speaker}〉' if speaker else '输入发话者（身份未标注）'
    if ref == '@addressee':
        return '受话者（具体身份未标注）'
    if ref == '@unknown':
        return '未指明'
    name = _quote(material, graph, ref) or '引文未提供'
    if graph.get('identity', {}).get(ref) == 'unresolved':
        name += '（指代未定）'
    relative = graph.get('relative_to', {}).get(ref)
    if relative:
        name += '（参照：' + _label(material, graph, relative, speaker, quoted) + '）'
    members = graph.get('members', {}).get(ref, ())
    if members:
        name += '（成员：' + '、'.join(_label(material, graph, member, speaker, quoted) for member in members) + '）'
    return name


def _describe(material, graph, uid, order, speaker, *, quoted=False):
    unit = graph['units'][uid]
    role_items = unit['roles']
    subject = ['agent', 'experiencer']
    if unit['form'] == 'state' and not any(name in role_items for name in subject):
        subject.append('patient')
    other_roles = [name for name in _ROLES if name not in subject]

    def parts(names):
        return [{'role': name, 'label': '状态主体' if name == 'patient' and name in subject else _ROLES[name],
                 'ref': role_items[name],
                 'text': _label(material, graph, role_items[name], speaker, quoted)}
                for name in names if name in role_items]

    pred = unit['predicate']
    predicate = [{'role': 'predicate', 'label': '谓词', 'ref': pred,
                  'text': _label(material, graph, pred, speaker, quoted)}] if pred else []
    actors, objects = parts(subject), parts(other_roles)
    ordered = actors + predicate + objects if order == 'SVO' else actors + objects + predicate
    links = {}
    for relation, references in unit['links'].items():
        links[relation] = []
        for nested in references:
            if relation in ('before', 'corrects'):
                child = {'unit_id': nested, 'quote': _quote(material, graph, nested)}
            else:
                child = _describe(material, graph, nested, order, speaker, quoted=quoted or relation == 'content')
            links[relation].append(child)
    condition_op = unit.get('condition_op')
    polarity = _POLARITY[unit['polarity']]
    if unit['act'] == 'ask' and unit['polarity'] in ('positive', 'negative'):
        polarity = f'询问{polarity}命题'
    tags = [_ACTS[unit['act']], _FORMS[unit['form']], _MODES[unit['mode']], polarity]
    if links.get('condition'):
        condition_names = {'all': '条件须同时具备', 'any': '任一条件满足即可', 'unknown': '条件组合未定'}
        tags.append(condition_names.get(condition_op, '所列条件'))
    quote = _quote(material, graph, uid)
    body = ' '.join(f'[{part["label"]}] {part["text"]}' for part in ordered)
    segments = ['【' + '｜'.join(tags) + '】' + (' ' + body if body else ''), f'原文「{quote}」']
    for relation, links_to in links.items():
        nested = '；'.join(child.get('display') or f'「{child["quote"]}」' for child in links_to)
        segments.append(f'{_LINKS[relation]}〈{nested}〉')
    return {'unit_id': uid, 'quote': quote, 'parts': ordered, 'links': links, 'condition_op': condition_op,
            'act': unit['act'], 'form': unit['form'], 'mode': unit['mode'], 'polarity': unit['polarity'],
            'display': '｜'.join(segments)}


def _sources_for_graphs(material, graph, state, source_id, graphs):
    sources = dict(graphs or {})
    supplied = sources.get(source_id, {})
    observed_worlds = {memory['world'] for memory in state['memories'].values()
                       if source_id in memory['sources']}
    observed_worlds.update(term['world'] for term in state['terms'].values() if term['source'] == source_id)
    world = supplied.get('world')
    if world is None and len(observed_worlds) == 1:
        world, = observed_worlds
    sources[source_id] = {**supplied, 'material': material, 'graph': graph, 'world': world}
    return sources


def _index(sources, order, memories, questions):
    """Identify projections by running the reasoner's own pure admission on each root."""
    by_memory, by_question = {}, {}
    for source, entry in sources.items():
        if not entry.get('world'):
            continue
        graph, material, speaker = entry['graph'], entry['material'], entry.get('speaker')
        units = graph['units']
        for uid, unit in units.items():
            if unit['act'] not in ('tell', 'ask'):
                continue
            rule_targets = [*unit['links'].get('condition', ()), *unit['links'].get('consequence', ())]
            scoped = {key: units[key] for key in rule_targets}
            scoped[uid] = unit
            probe = initial()
            incorporate(probe, {**graph, 'units': scoped}, material, source, entry['world'], speaker, 0.)
            matches = [mid for mid in probe['memories'] if mid in memories and source in memories[mid]['sources']]
            question_matches = [atom for atom in probe['questions'] if atom in questions]
            if not (matches or question_matches):
                continue
            structure = {**_describe(material, graph, uid, order, speaker), 'source_id': source}
            for mid in matches:
                by_memory.setdefault(mid, {})[source] = structure
            for atom in question_matches:
                if source == questions[atom]['source']:
                    by_question.setdefault(atom, structure)
    return by_memory, by_question


def _evidence(ids, memories, by_memory):
    result = []
    for mid in ids:
        memory = memories.get(mid)
        if memory is None:
            result.append({'memory_id': mid, 'status': 'missing'})
            continue
        projections = by_memory.get(mid, {})
        sources = list(dict.fromkeys(memory['sources']))
        newest = next((projections[source] for source in reversed(sources) if source in projections), None)
        result.append({'memory_id': mid, 'atom': memory['head'], 'conditions': list(memory['body']),
                       'quote': memory['quote'], 'sources': sources, 'world': memory['world'],
                       'structure': newest, 'status': 'aligned' if newest else 'quote_only'})
    return result


def _evidence_text(evidence):
    pieces = []
    for item in evidence:
        if item['status'] == 'missing':
            pieces.append(f'依据 {item["memory_id"]} 的记录未提供')
        elif item['structure']:
            source = item['structure']['source_id']
            pieces.append(f'{source}〈{item["structure"]["display"]}〉')
        else:
            source = '、'.join(item['sources']) or '未提供来源编号'
            pieces.append(f'{source}〈原记录「{item["quote"]}」，结构未对齐〉')
    return '；'.join(pieces)


def _related(atom, memories, *, conditional=False):
    return [mid for mid, memory in memories.items()
            if memory['head'][1:] == atom[1:] and (not conditional or memory['body'])]


def _assessment_text(kind, status, quote, source, proof, related, structure=None):
    material = structure['display'] if structure else f'原记录「{quote}」，结构未对齐'
    text = f'【内核{kind}】{_ASSESSMENTS.get(status, "判断未提供")}｜{source}〈{material}〉'
    if proof:
        text += '｜判断依据〈' + _evidence_text(proof) + '〉'
    if related:
        text += '｜相关材料〈' + _evidence_text(related) + '〉'
    return text


def _expression_row(atom, proposal, order, memories, by_memory, *, selected=False):
    proof = _evidence(proposal['proof'], memories, by_memory)
    kind = '冲突修订' if proposal.get('revision') else '推论' if proposal['inferred'] else '按材料作答'
    terminal = next((item for item in proof if item.get('atom') == atom and item['structure']), None)
    structure = terminal['structure'] if terminal else None
    if structure and structure['form'] == 'regularity':
        structure = structure['links']['consequence'][0]
    original = f'原记录「{proposal["quote"]}」，结构未对齐'
    summary = structure['display'] if structure else original
    evidence = _evidence_text(proof) or '内核未提供依据条目'
    status = 'selected_and_recorded' if selected else 'candidate_not_delivered'
    label = '实际选中并记录' if selected else '候选｜待表达'
    polarity = 'negative' if atom.startswith('-') else 'positive' if atom.startswith('+') else None
    return {'kind': 'expression' if selected else 'proposal', 'layer': 'kernel', 'order': order,
            'atom': atom, 'status': status, 'delivered': selected, 'inferred': proposal['inferred'],
            'asked': proposal['asked'], 'revision': bool(proposal.get('revision')),
            'quote': proposal['quote'], 'sources': list(proposal['sources']), 'proof': proof,
            'message_id': proposal.get('message_id'), 'structure': structure, 'polarity': polarity,
            'text': f'【内核{kind}｜{label}】{summary}｜依据〈{evidence}〉'}


def organize(material, graph, state, handled, proposals, *, source_id, order='SVO', graphs=None, selected=()):
    """Present native inputs, judgments and unsent candidates without creating any."""
    if order not in ('SVO', 'SOV'):
        raise ValueError('order must be SVO or SOV')
    sources = _sources_for_graphs(material, graph, state, source_id, graphs)
    memories, questions = state['memories'], state['questions']
    by_memory, by_question = _index(sources, order, memories, questions)
    speaker = sources[source_id].get('speaker')
    rows = []
    for uid, unit in graph['units'].items():
        if unit['act'] == 'embedded':
            continue
        structure = _describe(material, graph, uid, order, speaker)
        status = 'integrated' if uid in handled else 'retained'
        note = '进入原生推理处理' if status == 'integrated' else '保留在输入图'
        rows.append({'kind': 'input', 'layer': 'intake', 'order': order, 'source_id': source_id, 'status': status,
                     **structure, 'text': f'【输入解读】{structure["display"]}｜来源 {source_id}｜{note}'})

    for atom, question in questions.items():
        status = state['assessments'].get(atom, 'unknown')
        opposite = ('-' if atom[0] == '+' else '+') + atom[1:]
        proposal = proposals.get(opposite if status == 'contradicted' else atom, {})
        proof = _evidence(proposal.get('proof', ()) if status in ('supported', 'contradicted') else (), memories, by_memory)
        related = _evidence(_related(atom, memories) if status == 'conflict' else (), memories, by_memory)
        structure = by_question.get(atom)
        rows.append({'kind': 'judgment', 'layer': 'kernel', 'order': order, 'atom': atom, 'status': status,
                     'source_id': question['source'], 'quote': question['quote'], 'structure': structure,
                     'proof': proof, 'supporting_material': related,
                     'text': _assessment_text('判断', status, question['quote'], question['source'], proof, related,
                                              structure)})

    for atom, inquiry in state.get('inquiries', {}).items():
        status = inquiry['status']
        related_ids = _related(atom, memories, conditional=status != 'conflict')
        related = _evidence(related_ids, memories, by_memory)
        proof = _evidence(inquiry.get('proof', ()) if status == 'supported' else (), memories, by_memory)
        quote = next((entry['quote'] for entry in related if entry.get('quote')), '结论引文未提供')
        rows.append({'kind': 'inquiry', 'layer': 'kernel', 'order': order, 'atom': atom, 'status': status,
                     'source_id': inquiry['origin'], 'quote': quote, 'proof': proof, 'supporting_material': related,
                     'text': _assessment_text('条件探究', status, quote, inquiry['origin'], proof, related)})

    for atom, proposal in proposals.items():
        rows.append(_expression_row(atom, proposal, order, memories, by_memory))
    for expression in selected:
        rows.append(_expression_row(expression['head'], expression, order, memories, by_memory, selected=True))
    return rows
