"""Stable concepts for proposition operations the reader already understands."""

import re

from psyche.concept_reference import normalized


CONCEPTS = {
    'recognize': ('认识', ('experiencer', 'patient'), 'object'),
    'see': ('看到', ('experiencer', 'patient'), 'reported_experience'),
    'imagine': ('想象', ('experiencer', 'patient'), 'imagined_content'),
    'know': ('知道', ('experiencer', 'patient'), 'epistemic_content'),
    'copula': ('是', ('patient', 'value'), 'attribution'),
    'possible': ('也许', (), 'possible_content'),
}
ANSWER_FACETS = {
    'name': ('名字', '姓名', '称呼'),
    'named': ('名字', '姓名', '称呼'),
    'identity': ('身份', '身份说明'),
    'self_description': ('身份', '自我描述'),
    'reason': ('原因', '理由', '缘由'),
    'thought_reason': ('原因', '理由', '缘由'),
    'expression_reason': ('原因', '理由', '缘由'),
    'time': ('时间', '日期', '时刻'),
    'local_time': ('时间', '日期', '时刻'),
    'elapsed_wait': ('时间', '时长'),
    'content': ('材料', '内容', '原文'),
    'observed_text': ('材料', '内容', '原文'),
    'relationship': ('关系',),
    'definition': ('定义', '含义'),
}
_NAME_MARKERS = {'称作', '称为', '叫作', '叫做', '叫'}
_ORIGIN = 'native_proposition_semantics'
_DISCOURSE = {'本对话', '本对话里', '本对话中', '这次对话', '这次对话里', '这次对话中',
              '本次对话', '本次对话里', '本次对话中', '本次谈话', '本次谈话里', '本次谈话中',
              '这次谈话', '这次谈话里', '这次谈话中', '本段', '本段里', '本段中', '下文'}
_SCOPE_PREFIX = re.compile(r'^(?:我(?:们)?[，,\s]*)?(?:就在|在|于)([^。！？；，,!?;]{1,48}?)(?=把|将|称|叫|[，,])')
_EXPLICIT_SCOPE = re.compile(r'^(?:'+'|'.join(sorted(_DISCOURSE, key=len, reverse=True))+r')(?=\s|把|将|称|叫|[，,])')
_AMBIGUOUS_LOCATION = re.compile(r'^(?:我(?:们)?\s*)?(?:这[里儿]|那[里儿]|此处|彼处)(?=\s|把|将|称|叫|[，,])')
_NONDECLARATION = re.compile(r'^(?:我(?:们)?\s*)?(?:如果|假如|假设|设想|也许|可能|听说|据说|猜想)')
_APPOSITION = re.compile(r'^[”」』"\s]*(?P<cue>这个|這個|这一|這一)(?:动作|動作|操作|谓词|謂詞|概念|词语|詞語|说法|說法)\s*$')


def seed(state):
    """Admit operation concepts without asserting any instance of the operation."""
    changed = False
    entities = state.setdefault('entities', {})
    concepts = state.setdefault('predicate_concepts', {})
    for operation, (label, roles, scope) in CONCEPTS.items():
        if operation in concepts:
            continue
        root = 'native_proposition:' + operation
        ref = root
        suffix = 2
        while ref in entities:
            ref = root + ':' + str(suffix)
            suffix += 1
        entities[ref] = dict(id=ref, kind='concept', name=label, source_id=ref, source=_ORIGIN)
        concepts[operation] = dict(ref=ref, source_id=ref, source=_ORIGIN, roles=list(roles), scope=scope,
                                   polarity=['positive', 'negative'],
                                   content_is_independent_fact=False)
        changed = True
    return changed


def concept_ref(state, operation):
    row = state.get('predicate_concepts', {}).get(operation, {})
    if row.get('source') == _ORIGIN:
        return row['ref']
    return None


def is_naming_operator(operator):
    return operator in _NAME_MARKERS


def is_naming(row):
    return bool(row.get('naming_scope'))


def naming_scope(graph, unit, material, quote):
    """Separate a naming convention from a report about when or where people used a word."""
    if (unit['act']!='tell' or unit['form'] not in ('definition','relation') or unit['mode']!='plain'
            or unit['links'] or _NONDECLARATION.match(quote.strip())):
        return None
    roles = unit['roles']
    wording = quote.strip()
    marker = _SCOPE_PREFIX.match(wording)
    explicit_discourse = bool(_EXPLICIT_SCOPE.match(wording) or marker and normalized(marker[1]) in _DISCOURSE)
    if (marker or _AMBIGUOUS_LOCATION.match(wording)) and not explicit_discourse:
        return None
    for scope_role in ('location','time'):
        location = roles.get(scope_role)
        if not location:
            continue
        spans = graph['spans']
        if (location not in spans or location in graph.get('bindings', {})
                or location in graph.get('reference_resolutions', {})):
            return None
        surface = normalized(material[slice(*spans[location])])
        if not explicit_discourse or surface not in _DISCOURSE:
            return None
    return 'conversation' if explicit_discourse else 'direct'


def name_apposition_span(graph, unit, uid, material):
    """Find the gloss on an independently anchored operation in a naming clause."""
    old = unit['roles'].get('patient')
    alias = unit['roles'].get('value')
    predicate = unit['predicate']
    spans = graph['spans']
    if (old==alias or old not in graph.get('bindings', {}) or not is_naming_operator(
            normalized(material[slice(*spans[predicate])]).removeprefix('不'))
            or any(graph['nodes'].get(node)!='concept' or node in graph.get('same_as', {})
                   or node in graph.get('reference_resolutions', {})
                   or graph.get('identity', {}).get(node)=='unresolved' for node in (old,alias))):
        return None
    start,end = spans[uid]
    quote = material[start:end]
    if not naming_scope(graph,unit,material,quote):
        return None
    first,left = spans[old]
    right,last = spans[predicate]
    alias_start,alias_end = spans[alias]
    if not start <= first < left <= right < last <= alias_start < alias_end <= end:
        return None
    match = _APPOSITION.fullmatch(material[left:right])
    return (left+match.start('cue'),left+match.end('cue')) if match else None


def explicit_name_apposition(graph, unit, uid, material):
    """Read a legacy graph whose only recorded ambiguity was this resolved gloss."""
    from psyche.information_intake import _BARE_CUE

    span = name_apposition_span(graph,unit,uid,material)
    if not span or graph['reference_ambiguities'][uid]!=material[slice(*span)]:
        return False
    start,end = graph['spans'][uid]
    return [cue.span() for cue in _BARE_CUE.finditer(material,start,end)]==[span]


def named_operators(state, named_rows, observed, operator_labels, *, before=None):
    """Only a scoped, grounded naming report can add a name to an operator."""
    if not named_rows:
        return {}, set()
    definitions = {label: operation for label,operation in operator_labels.items() if concept_ref(state, operation)}
    operator_refs = {concept_ref(state, operation): operation for operation in definitions.values()}
    names, spellings = {}, set()
    for at, row in sorted(named_rows, key=lambda item: item[0]):
        if before is not None and at >= before:
            continue
        roles = row['roles']
        canonical = roles.get('patient') or roles.get('agent')
        alias = roles.get('value') or roles.get('target')
        if (not canonical or not alias or canonical['kind']!='concept'
                or alias['kind'] not in ('concept','value') or canonical.get('binding')=='new'):
            continue
        original = normalized(canonical['label'])
        operation = definitions.get(original) or operator_refs.get(canonical['ref'])
        if not operation:
            continue
        if canonical.get('binding')=='prior' and canonical['ref'] != concept_ref(state, operation):
            meanings = {seen_operation for seen_at,seen_operation in observed.get(canonical['ref'], ())
                        if seen_at<at}
            if meanings != {operation}:
                continue
        spelling = normalized(alias['label'])
        if not spelling or spelling in definitions:
            continue
        spellings.add(spelling)
        by_ref = names.setdefault((alias['ref'], spelling), {})
        if row['polarity']=='positive':
            proof = {'operation':operation, 'source_id':row['source_id'], 'quote':row['quote']}
            if row['naming_scope']=='conversation':
                proof['scope'] = 'conversation'
            if original=='不是':
                proof['inherent_polarity'] = 'negative'
            by_ref[operation, original=='不是'] = proof
        elif row['polarity']=='negative':
            by_ref.pop((operation, original=='不是'), None)
    return names, spellings
