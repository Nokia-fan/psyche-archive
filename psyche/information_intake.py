"""Source-local semantic graphs. Reading does not adopt beliefs or dispatch work."""
from copy import deepcopy
from functools import cache
import json
import re
import unicodedata

from psyche.reference_comparison import reference_fits, semantic_preference


KINDS = 'person object concept place time value world group'.split()
ACTS = 'tell ask request commit express acknowledge embedded unknown'.split()
CONTENTS = 'event state relation definition regularity method preference intention utterance unknown'.split()
MODES = 'plain possible intended desired counterfactual unknown'.split()
ROLES = 'agent patient experiencer target value instrument location time recipient world'.split()
SCOPES = 'content condition consequence step'.split()

_BARE_REFERENCE = frozenset(('它', '牠', '他', '她', '它们', '它們', '他们', '他們', '她们', '她們',
                             '这个', '這個', '那个', '那個', '这一个', '這一個', '那一个', '那一個',
                             '那位', '那只', '那隻', '那辆', '那輛', '那本', '那台', '那件',
                             '这位', '這位', '这只', '這隻', '这辆', '這輛', '这本', '這本', '这台', '這台',
                             '这件', '這件', '那样', '那樣', '这样', '這樣'))
_BARE_CUE = re.compile(
    r'(?<![其另])(?:' + '|'.join(sorted(_BARE_REFERENCE, key=lambda phrase: (-len(phrase), phrase)))
    + r')(?![人乡国日处方])'
)
_TOPIC_SHIFT = re.compile(r'换个话题|換個話題|换件事|換件事|说另一件事|說另一件事|说回另一|說回另一')

CONVERSATION_REFERENCE_PROMPT = (
    "\n若 catalog 中条目有 antecedent 和 context，它来自同一发话者在此会话中已摄入的原文。"
    "按当前分句、语义角色、上下文摘录及前后顺序辨别所指，distance=1 是直接前一轮。"
    "这些摘录仅是指代证据，不在本轮重述或执行。不要仅因词形、最近提及或种类相符就认定同一对象。"
    "当前指称和 catalog.label 字面不同时，节点 quote 仍取当前原句的指称片段，"
    "同时填 ref，并原样复制该条目的 antecedent 对象（source、span、quote）。"
    "同一片段里明确回指前面的对象，用 same_as 指向其节点并把代词原样锚定在当前角色上。"
    "例如先述一盏落地灯，下一句的‘它’若唯一指这盏灯，可建以‘它’为 quote 的节点。"
    "若有多个同类对象，比较 context.actions 中原话的动作和语义角色，以及 context.focus_turns 的连续话题。"
    "有唯一贴合的经历或连续话题时可以提出所指；若线索竞争、语义不兼容或可能换了话题，"
    "保留代词节点及其当前语义角色，用 identity=unresolved，确实省略时才用 @unknown。"
    "省略主语的状态问句可直接填 roles.patient=\"@unknown\"；没有明说对象就不要用整句充当对象引文。"
    "持续副词‘还’修饰状态，只有明确说出的时间才填 time 角色。roles 的值必须是本次节点ID或带 @ 的保留值。"
)

PROMPT = f'''把 fragment 编译成一张来源局部的语义图。只转译原文明示的内容。返回 JSON：
{{"nodes":[{{"id":"n1","kind":"object","quote":"逐字片段"}}],
 "units":[{{"id":"p1","act":"tell","form":"event","mode":"plain","polarity":"positive",
 "quote":"该分句的逐字连续引文","predicate":"n2","roles":{{"patient":"n1"}},"links":{{}}}}]}}。
nodes.kind 取 {KINDS}。谓词也建 concept 节点，锚定原文中承载该义的词或短语。新词可原样建节点。
同一角色中的多个明示个体各建独立节点。当它们共同参与，用 kind=group 的节点及 members:[成员ID,...] 填该角色；
分配到每个个体的动作也可以逐人建命题。不可将多个明确个体作为一个 person 或 object。未指明成员的群体可只建 group。
同一材料内代词能唯一回指时，用 same_as 节点保留代词的引文并指向先前的参照物节点，也可在合适的省略处复用该节点ID。
相对位置或部分单建节点时，必须用该节点的 relative_to 字段指向明确的参照物节点；
需要参照物而有歧义时填 @unknown。不要把相对位置独立存成无参照地点。如果对原义等价，也可直接复用被指物的ID。
act 取 {ACTS}，表示这段话做什么；form 取 {CONTENTS}，表示内容。
mode 取 {MODES}。polarity 取 positive/negative/open，表示命题内部的肯否，是否问句用 act。
明确询问某个现象或选择“为什么”时，用 ask_for=reason 保留所问的是理由，仍照原文写出被解释的谓词和角色。
catalog 中的 declared_predicate 表示本谈话已有明确命名的同一谓词。翻译该别称时，在原文允许的地方用已见谓词的角色名称（例如感知用 experiencer），角色的参与者仍只取本次原文。
roles 的键取 {ROLES}，值是节点ID、@speaker、@addressee 或 @unknown。省略且不明的施事用 @unknown。
当前发话者在自己这一层以第一人称出现时，其角色直接填 @speaker，不能用单独的代词节点代替。引语内的人称归引语说话者。
作品、梦或设想的叙述范围用 world 节点及 world 角色，和物理 location 分开。手册面向它的读者，步骤不表示已经执行。
links 的键取 {SCOPES + ['before','corrects']}，值均为命题ID数组。根命题使用实际交际功能；
regularity 有多个条件时，原文明确全部需要或任一足够，分别填写 condition_op=all 或 any；关系不明填 unknown。
在原文明示“任何物体/每个人/任意一个地点”等普遍条件规则时，regularity 的 variables 数组只列这些逐字量词节点的 ID，和具体对象分别编码。同一变量在条件和结果中复用同一节点；如用“它”另锚，以 same_as 指向该量词节点。不要把“某个”“这个”或省略主语设为变量。仅支持原文明示的通类物体、人、地点；额外条件独立列出，不从名称猜分类。明确撤回同一普遍规则时，否定 regularity 整句，保持条件和后件本来的极性，不把撤回变成否定后件。
catalog.rule_shapes 给出同一谓词在已见规则里的 form 与角色名称。原句表达同一读法时复用其 form 和角色名称；明确过去发生一次、正在维持状态或其读法本来不同，保留原文区别。“正在”表示此动作的进行状态，不单作一个时间对象。提示中的角色名称没有给出此时的论元。
content/condition/consequence/step 的目标 act=embedded，不能另作为独立断言。
条件句的假定范围用这些链接表示；条件内部仅当原文明示可能或愿望时才加相应模态。把物体状态拆为状态谓词与承载该状态的 patient，在规则与单独叙述中保持同一论元结构。
报道、否认说过、猜想、虚构、条件和做法要保留作用域。否认说过只否定外层。条件规则分别连接条件和后件；
说明做法用 method，step 列表按文中顺序。记述某一次操作用 event，未实施的打算用 intention。
在每个可独立肯否、提问或纠正的分句建命题；根引文合起来覆盖全文，可重叠。明确先后才加 before，明确修正才加 corrects。
只绑定当次来源里的对象，原句无从判定时用 unknown。无法判读可用 form=unknown,predicate=null 并留下引文。
同一精确引文在原文重复时加 occurrence，从0计，按整个 fragment 中的匹配起点从左到右编号，
包括相互重叠的匹配。节点和命题各数自己的 quote；命题也可选择能唯一定位本分句的较长逐字引文。
引文仅供追溯，不补充动机、结论或下一步行动。'''

QUOTE_RETRY_GUIDANCE = {
    'ambiguous intake quote': (
        '逐个检查 nodes 和 units 的 quote。若在整个 fragment 中出现多次，'
        '为每项填写所指引文对应的 occurrence 整数，首处为0。'
        '即使两条命题的引文完全一样，也要分别标明各自所在的一处。'
        '命题也可使用能唯一定位其所在分句的较长逐字引文。'
    ),
    'invalid intake occurrence': (
        'occurrence 必须是从0开始的整数，且对应整个 fragment 中按起点从左到右数的实际匹配。'
    ),
    'ungrounded intake quote': (
        '逐项核对 quote 与 fragment 的原始字面内容及标点，并确认 occurrence 对应实际匹配。'
    ),
}


class UnreliableIntakeReference(ValueError):
    def __init__(self, message, node):
        super().__init__(message)
        self.node = node


def _pronoun_kinds(mention, kinds):
    kinds = kinds - {'concept'}
    if mention.endswith(('们', '們')):
        return kinds & {'group'}
    if mention.startswith(('他','她')):
        return kinds & {'person','group'}
    if mention.startswith(('它','牠')):
        return kinds - {'person'}
    return kinds


def _predicate_span_matches(text, span, question, offset=0):
    pred_start, pred_end = span
    lexical_start, lexical_end = question.span('predicate')
    lexical_start += offset
    lexical_end += offset
    return (offset + question.start() <= pred_start <= lexical_start < lexical_end <= pred_end
            <= offset + question.end()
            and text[pred_start:lexical_start] in ('', '还', '還', '还在', '還在')
            and text[lexical_end:pred_end] in ('', '着', '著', '了'))


def _discourse_evidence(catalog, candidates, matches_predicate, role, *, allow_focus=True,
                       allow_role_conflict=True):
    """Compare the current argument with anchored events and sustained focus."""
    if any(catalog[ref].get('context', {}).get('scope_saturated') for ref in candidates):
        return None
    actions = {}
    conflicts = set()
    for ref in candidates:
        context = catalog[ref].get('context', {})
        for action in context.get('actions', ()):
            if (not matches_predicate(action)
                    or not all(action.get(field) for field in ('source', 'quote'))):
                continue
            if action.get('role') == role:
                actions.setdefault(ref, []).append(action)
            else:
                conflicts.add(ref)
    if len(actions) == 1 and (allow_role_conflict or not conflicts):
        ref, evidence = next(iter(actions.items()))
        return dict(ref=ref, basis='matching_discourse_action', status='tentative', evidence=evidence)
    if actions or conflicts or not allow_focus:
        return None
    focused = []
    for ref in candidates:
        context = catalog[ref].get('context', {})
        turns = context.get('focus_turns', 0)
        if type(turns) is int and turns >= 2:
            focused.append(ref)
    if len(focused) == 1:
        ref = focused[0]
        context = catalog[ref]['context']
        age = context.get('age_seconds')
        if type(age) in (int, float) and 0 <= age <= 600:
            evidence = {field: context[field] for field in ('distance', 'age_seconds', 'focus_turns')}
            evidence['antecedent'] = catalog[ref]['antecedent']
            return dict(ref=ref, basis='sustained_discourse_focus', status='tentative', evidence=evidence)
    return None


def options(value, choices, field):
    if not isinstance(value, str) or value not in choices:
        raise ValueError('invalid intake ' + field)
    return value


def anchor(text, item):
    quote = item.get('quote')
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError('missing intake quote')
    start = text.find(quote)
    occurrence = item.get('occurrence', 0)
    if type(occurrence) is not int or occurrence < 0 or occurrence >= len(text):
        raise ValueError('invalid intake occurrence')
    if start >= 0 and 'occurrence' not in item and text.find(quote, start + 1) >= 0:
        raise ValueError('ambiguous intake quote')
    for _ in range(occurrence):
        if start < 0:
            break
        start = text.find(quote, start + 1)
    if start < 0:
        raise ValueError('ungrounded intake quote')
    return [start, start + len(quote)]


def indexed(items):
    if not isinstance(items, list):
        raise ValueError('invalid intake list')
    result = {}
    for item in items:
        key = item.get('id') if isinstance(item, dict) else None
        if not isinstance(key, str) or not key.strip() or key.startswith('@') or key in result:
            raise ValueError('invalid or duplicate intake id')
        result[key] = item
    return result


def proposition_spans(text, units):
    spans, pending = {}, {}
    for key, unit in units.items():
        try:
            spans[key] = anchor(text, unit)
        except ValueError as error:
            if str(error) != 'ambiguous intake quote' or unit.get('act') != 'embedded':
                raise
            pending[key] = unit['quote']
    parents = {key: [] for key in pending}
    for key, unit in units.items():
        links = unit.get('links')
        if not isinstance(links, dict):
            continue
        for edge in SCOPES:
            children = links.get(edge)
            if not isinstance(children, list):
                continue
            for child in children:
                if isinstance(child, str) and child in parents:
                    parents[child].append(key)
    while pending:
        found = {}
        for child, quote in pending.items():
            containers = parents[child]
            if not containers or not all(key in spans for key in containers):
                continue
            left = max(spans[key][0] for key in containers)
            right = min(spans[key][1] for key in containers)
            start = text.find(quote, left, right)
            if start >= 0 and text.find(quote, start + 1, right) < 0:
                found[child] = [start, start + len(quote)]
        if not found:
            raise ValueError('ambiguous intake quote')
        spans.update(found)
        for child in found:
            del pending[child]
    return spans


def clause_mentions(text, node, key, units, unit_spans):
    """Resolve repeated node quotes only when their referencing clauses supply unambiguous spans."""
    if 'occurrence' in node:
        return []
    quote = node.get('quote')
    if not isinstance(quote, str) or not quote.strip():
        return []
    starts = []
    start = text.find(quote)
    while start >= 0:
        starts.append(start)
        start = text.find(quote, start + 1)
    if len(starts) < 2:
        return []
    hits = set()
    only_predicate = node.get('kind') == 'concept'
    for uid, unit in units.items():
        predicate = unit.get('predicate') == key
        roles = unit.get('roles')
        argument = isinstance(roles, dict) and key in roles.values()
        if not (predicate or argument):
            continue
        only_predicate = only_predicate and predicate and not argument
        begin, end = unit_spans[uid]
        local = [i for i in starts if begin <= i and i + len(quote) <= end]
        if len(local) != 1:
            return []
        hits.add(local[0])
    if len(hits) == 1 or only_predicate and hits == set(starts):
        return [[i, i + len(quote)] for i in starts if i in hits]
    return []


def group_document_steps(text, graph, origin):
    """A single explicitly ordered chain of positive instructions in an identified manual."""
    if origin != 'instruction_manual':
        return
    units = graph['units']
    roots = {k:p for k,p in units.items() if p['act'] != 'embedded'}
    if len(roots) < 2 or any(p['act'] != 'request' or p['form'] != 'event'
                            or p['mode'] != 'plain' or p['polarity'] != 'positive'
                            or p['roles'].get('agent') != '@addressee' for p in roots.values()):
        return
    following = {k:p['links'].get('before',[]) for k,p in roots.items()}
    if any(len(targets)>1 or any(t not in roots for t in targets) for targets in following.values()):
        return
    starts = set(roots) - {t for targets in following.values() for t in targets}
    if len(starts) != 1:
        return
    current = starts.pop()
    order = [current]
    while following[current]:
        current = following[current][0]
        order.append(current)
    if len(order) != len(roots):
        return
    key = 'p' + str(max(int(k[1:]) for k in units)+1)
    units[key] = dict(act='request',form='method',mode='plain',polarity='positive',predicate=None,
                      roles={'agent':'@addressee'},links={'step':order})
    for k in roots:
        units[k]['act'] = 'embedded'
    graph['spans'][key] = [0,len(text)]
    graph['derivations'] = {key:{'basis':'ordered_directions_in_manual','inputs':order}}


def compile_graph(text, packet, origin=None, catalog=None):
    if (not isinstance(packet, dict) or not {'nodes', 'units'} <= packet.keys()
            or packet.keys() - {'nodes', 'units', 'reference_comparisons'}):
        raise ValueError('invalid intake packet')
    packet = deepcopy(packet)
    catalog = catalog or {}
    nodes = indexed(packet['nodes'])
    units = indexed(packet['units'])
    if nodes.keys() & units.keys():
        raise ValueError('ambiguous intake reference')
    if not units:
        raise ValueError('empty intake packet')
    spans = proposition_spans(text, units)
    graph_nodes, propositions, referents, groups, bindings, mentions = {}, {}, {}, {}, {}, {}
    aliases, antecedents = {}, {}
    for key, node in nodes.items():
        if set(node) - {'id','kind','quote','occurrence','relative_to','members','ref','identity','antecedent','same_as'}:
            raise ValueError('unsupported intake node field')
        local = clause_mentions(text, node, key, units, spans)
        if len(local) > 1:
            mentions[key] = local
        spans[key] = local[0] if local else anchor(text, node)
        graph_nodes[key] = options(node.get('kind'), KINDS, 'node kind')
        if 'identity' in node:
            options(node['identity'],('new','unresolved'),'reference disposition')
            if 'ref' in node:
                raise ValueError('intake reference both resolved and unbound')
        if key in (catalog or {}) and (node.get('ref',key)!=key or 'identity' in node):
            raise ValueError('conflicting known identifier and reference')
        if 'ref' in node or key in (catalog or {}):
            ref = node.get('ref',key)
            entry = (catalog or {}).get(ref,{}) if isinstance(ref,str) else {}
            if entry.get('kind') != graph_nodes[key]:
                raise ValueError('unknown or incompatible cross-source reference')
            evidence = entry.get('antecedent')
            if ('antecedent' in node and (not evidence or node['antecedent'] != evidence)
                    or (evidence or entry.get('lexical_only')) and node['quote'] != entry['label']
                    and 'antecedent' not in node):
                raise UnreliableIntakeReference('cross-source reference needs its supplied antecedent', key)
            if 'antecedent' in node:
                antecedents[key] = evidence
            bindings[key] = ref
        elif 'antecedent' in node:
            raise UnreliableIntakeReference('cross-source reference needs its supplied antecedent', key)
        if 'same_as' in node:
            target = node['same_as']
            if (not isinstance(target,str) or target == key or target not in nodes or
                    key in bindings or {'identity','relative_to','members'} & node.keys()):
                raise ValueError('invalid local identity reference')
            aliases[key] = target
        if 'members' in node:
            members = node['members']
            if (graph_nodes[key] != 'group' or not isinstance(members,list) or not members or
                    any(not isinstance(m,str) or m not in nodes for m in members) or len(set(members)) != len(members)):
                raise ValueError('invalid intake group members')
            groups[key] = members
        if 'relative_to' in node:
            target = node['relative_to']
            if not isinstance(target,str) or target == key or target != '@unknown' and target not in nodes:
                raise ValueError('invalid intake referent')
            referents[key] = target
    for alias, target in aliases.items():
        if (graph_nodes[alias] != graph_nodes[target] or graph_nodes[target] in ('group','world')
                or spans[target][1] > spans[alias][0] or target in aliases or target in referents
                or nodes[target].get('identity') == 'unresolved'):
            raise ValueError('invalid local identity reference')
    def prior_candidates(mention, kinds, start):
        kinds = _pronoun_kinds(mention, kinds)
        context_refs = {ref for ref, entry in catalog.items()
                        if entry.get('antecedent') and entry['kind'] in kinds}
        local_refs = set()
        for other in nodes:
            if spans[other][1] > start or other in aliases or nodes[other]['quote'] in _BARE_REFERENCE:
                continue
            if graph_nodes[other] == 'group':
                local_refs.add(other)
            if graph_nodes[other] in kinds and other not in referents and nodes[other].get('identity') != 'unresolved':
                local_refs.add(bindings.get(other, other))
        return context_refs, local_refs - context_refs

    def ambiguous_bare(mention, kinds, start):
        context_refs, local_refs = prior_candidates(mention, kinds, start)
        return (len(context_refs | local_refs) > 1
                or any(graph_nodes.get(ref) == 'group' for ref in local_refs)
                or incomplete_scope(context_refs)
                or any(catalog[ref].get('context', {}).get('remote_only') for ref in context_refs))

    def incomplete_scope(refs):
        return any(any(catalog[ref].get('context', {}).get(field)
                       for field in ('scope_incomplete', 'scope_saturated')) for ref in refs)
    for key in referents:
        seen = set()
        while key in referents:
            if key in seen:
                raise ValueError('cyclic intake reference')
            seen.add(key)
            key = referents[key]
    # Membership may be nested. Every represented group must bottom out.
    remaining = set(groups)
    while remaining:
        ready = {k for k in remaining if remaining.isdisjoint(groups[k])}
        if not ready:
            raise ValueError('cyclic intake membership')
        remaining -= ready

    scoped = set()
    coverage = set()
    anchored_references = set()
    reference_questions = {}
    reference_ambiguities = {}
    reference_options = {}
    reference_suggestions = {}
    reference_resolutions = {}
    discarded_nodes = set()
    recent_kinds = {entry['kind'] for entry in (catalog or {}).values() if entry.get('antecedent')}
    quantified_children = {}
    quantified_parents = {}
    for parent in units.values():
        variables = parent.get('variables')
        links = parent.get('links')
        if not isinstance(variables,list) or not all(isinstance(ref,str) for ref in variables) or not isinstance(links,dict):
            continue
        for edge in ('condition','consequence'):
            for child in links.get(edge, ()) if isinstance(links.get(edge, ()),list) else ():
                if isinstance(child,str):
                    quantified_children.setdefault(child,set()).update(variables)
                    quantified_parents.setdefault(child,set()).add(parent['id'])
    inline_variable_cues = {}
    for child, binders in quantified_children.items():
        if len(binders)!=1 or child not in units or not isinstance(units[child].get('roles'),dict):
            continue
        binder, = binders
        allowed = {'object':{'它','牠'},'person':{'他','她'}}.get(graph_nodes.get(binder),set())
        if binder not in units[child]['roles'].values() or not allowed:
            continue
        cues = list(_BARE_CUE.finditer(text,*spans[child]))
        if len(cues)==1 and cues[0][0] in allowed:
            for unit_id in {child,*quantified_parents[child]}:
                inline_variable_cues.setdefault(unit_id,set()).add(cues[0].span())
    for key, unit in units.items():
        if set(unit) - {'id','act','form','mode','polarity','quote','occurrence','predicate','roles','links','condition_op','ask_for','variables'}:
            raise ValueError('unsupported intake unit field')
        start, end = spans[key]
        inline_cues = inline_variable_cues.get(key,())
        act = options(unit.get('act'), ACTS, 'act')
        form = options(unit.get('form'), CONTENTS, 'form')
        mode = options(unit.get('mode'), MODES, 'mode')
        polarity = options(unit.get('polarity'), ('positive','negative','open'), 'polarity')
        pred = unit.get('predicate')
        if not (form == 'unknown' and pred is None) and (
                not isinstance(pred, str) or graph_nodes.get(pred) != 'concept'):
            raise ValueError('unbound intake predicate')
        if pred in aliases:
            raise ValueError('invalid local identity reference')
        roles, links = unit.get('roles'), unit.get('links')
        if not isinstance(roles, dict) or not isinstance(links, dict):
            raise ValueError('invalid intake arguments')
        for role, ref in roles.items():
            options(role, ROLES, 'role')
            if not isinstance(ref, str) or ref not in nodes and ref not in ('@speaker','@addressee','@unknown'):
                raise ValueError('unbound intake role')
            if role == 'world' and ref != '@unknown' and graph_nodes.get(ref) != 'world':
                raise ValueError('invalid intake world')
            if role == 'location' and graph_nodes.get(ref) == 'world':
                raise ValueError('world used as physical location')
        name_apposition = None
        if origin=='external' and act=='tell' and form in ('definition','relation') and pred:
            from psyche.predicate_concepts import name_apposition_span
            graph_view = dict(nodes=graph_nodes,spans=spans,bindings=bindings,same_as=aliases,
                              identity={ref:node.get('identity') for ref,node in nodes.items()})
            name_apposition = name_apposition_span(graph_view,unit,key,text)
        # A copied quote proves that the antecedent exists. Compare candidates before
        # accepting it as the referent of a bare mention in this clause.
        bare_roles = []
        past_episode = None
        continued_state = None
        if origin == 'external' and act == 'ask' and recent_kinds:
            from psyche.conversation_reference import (
                adnominal_episode, continued_state_reference, matches_episode_stem,
            )

            past_episode = adnominal_episode(text, start, end)
            if form == 'state':
                continued_state = continued_state_reference(text, start, end)
        for role, argument in roles.items():
            ref = referents.get(argument, argument)
            owner_of = argument if argument in referents else None
            if aliases.get(ref) in quantified_children.get(key, ()):
                continue
            if (ref in nodes and nodes[ref]['quote'] in _BARE_REFERENCE
                    and start <= spans[ref][0] < spans[ref][1] <= end):
                bare_roles.append((role, ref, nodes[ref]['quote'], spans[ref][0], owner_of))
            elif ref in nodes and past_episode and spans[ref] == list(past_episode.span()):
                bare_roles.append((role, ref, past_episode['mention'], past_episode.start('mention'), owner_of))
            elif owner_of and ref == '@unknown':
                cues = [cue for cue in _BARE_CUE.finditer(text,start,spans[owner_of][0])
                        if cue.span()!=name_apposition and cue.span() not in inline_cues]
                if len(cues) == 1:
                    bare_roles.append((role, ref, cues[0][0], cues[0].start(), owner_of))
        if not bare_roles and recent_kinds:
            cues = [cue for cue in _BARE_CUE.finditer(text,start,end)
                    if cue.span()!=name_apposition and cue.span() not in inline_cues]
            unknown = [role for role, ref in roles.items() if ref == '@unknown']
            if len(cues) == 1 and len(unknown) == 1 and unknown[0] != 'world':
                cue = cues[0]
                if text[cue.end():cue.end() + 1] != '的' and not any(
                           ref in nodes and spans[ref][0] <= cue.start() < cue.end() <= spans[ref][1]
                           for ref in roles.values()):
                    bare_roles.append((unknown[0], '@unknown', cue[0], cue.start(), None))
        implicit_predicate = None
        implicit_surfaces = set()
        if (origin == 'external' and act == 'ask' and mode == 'plain' and pred
                and not links and not bare_roles and recent_kinds):
            from psyche.conversation_reference import elliptical_reference

            elliptical = elliptical_reference(text, start, end)
            if elliptical and (elliptical['cue'] or form == 'state'):
                implicit_predicate = elliptical['predicate']
                implicit_surfaces = {implicit_predicate + aspect for aspect in ('', '着', '著', '了')}
                if (not text[start:elliptical.start()].strip() and not text[elliptical.end():end].strip()
                        and _predicate_span_matches(text, spans[pred], elliptical)):
                    # The recognizer confirms the clause has no explicit subject.
                    # A translation may reuse the whole clause as a noun or call 还 an explicit time.
                    for role, argument in list(roles.items()):
                        if argument not in nodes:
                            continue
                        argument_quote = nodes[argument]['quote']
                        if (role == 'time' and graph_nodes[argument] == 'time' and elliptical['cue']
                                and spans[argument] == list(elliptical.span('cue'))):
                            roles.pop(role)
                        elif (role not in ('time', 'world') and graph_nodes[argument] in recent_kinds
                              and argument_quote.rstrip('？?') == text[start:end].strip().rstrip('？?')):
                            roles[role] = '@unknown'
                        else:
                            continue
                        discarded_nodes.add(argument)
                        antecedents.pop(argument, None)
                        bindings.pop(argument, None)
                        nodes[argument]['identity'] = 'unresolved'
                    implicit_start = elliptical.start('cue') if elliptical['cue'] else elliptical.start('predicate')
                    candidates, _ = prior_candidates('', recent_kinds, implicit_start)
                    roles_seen = {action['role'] for candidate in candidates
                                  for action in catalog[candidate].get('context', {}).get('actions', ())
                                  if action.get('predicate') in implicit_surfaces and action.get('role') in ROLES
                                  and action['role'] not in ('time', 'world')}
                    implied_role = (next(iter(roles)) if len(roles) == 1 else
                                    next(iter(roles_seen)) if not roles and len(roles_seen) == 1 else None)
                    if set(roles.values()) <= {'@unknown'}:
                        bare_roles.append((implied_role, '@unknown', '', implicit_start, None))
        unresolved_cues = {}
        for role, ref, mention, left, owner_of in bare_roles:
            kinds = recent_kinds if ref == '@unknown' else {graph_nodes[ref]}
            if ref in antecedents and not _pronoun_kinds(mention, kinds):
                raise UnreliableIntakeReference('incompatible bare intake reference', ref)
            context_refs, local_refs = prior_candidates(mention, kinds, left)
            episode_descriptor = bool(past_episode and left == past_episode.start('mention') and context_refs)
            continued_core = None
            if continued_state:
                subject, continuation = continued_state
                if (subject.start('subject') == left and subject['subject'] == mention
                        and _predicate_span_matches(text, spans[pred], continuation, subject.end())):
                    continued_core = continuation['predicate']
            ambiguous = episode_descriptor or ambiguous_bare(mention, kinds, left)
            decision = None
            if (origin == 'external' and len(bare_roles) == 1 and role and context_refs and not local_refs
                    and (ambiguous or ref not in antecedents or continued_core) and act in ('tell', 'ask')
                    and form in ('event', 'state', 'relation', 'preference')
                    and mode == 'plain' and set(links) <= {'before'} and 'world' not in roles
                    and not owner_of and role != 'time'):
                predicate = implicit_predicate if not mention else continued_core or nodes[pred]['quote']
                predicate_surfaces = {predicate} if mention else implicit_surfaces
                if continued_core:
                    predicate_surfaces = {continued_core + aspect for aspect in ('', '着', '著', '了')}
                if episode_descriptor:
                    def matches_episode(action):
                        actor = past_episode['actor']
                        expected_agent = {'我': '@speaker', '你': '@addressee'}.get(actor)
                        if actor and (not expected_agent or action.get('agent') != expected_agent):
                            return False
                        return matches_episode_stem(
                            action.get('predicate'), past_episode['predicate'], action.get('quote', ''),
                        )

                    decision = _discourse_evidence(catalog, context_refs, matches_episode, 'patient',
                                                   allow_focus=False, allow_role_conflict=False)
                    if decision:
                        decision['descriptor'] = past_episode[0]
                elif predicate in text[start:end]:
                    decision = _discourse_evidence(catalog, context_refs,
                                                   lambda action: action.get('predicate') in predicate_surfaces,
                                                   role, allow_focus=bool(mention))
                    if (decision and decision['basis'] == 'sustained_discourse_focus'
                            and _TOPIC_SHIFT.search(text, 0, left)):
                        decision = None
            suggestion = None
            if (origin == 'external' and len(bare_roles) == 1 and mention and ambiguous and not episode_descriptor
                    and not local_refs and not incomplete_scope(context_refs)
                    and packet.get('reference_comparisons')):
                comparison = reference_fits(packet, key, mention, text[start:end], catalog, context_refs)
                if comparison:
                    suggestion = semantic_preference(mention, comparison, possessive=bool(owner_of))
                    _, fits, _ = comparison
                    if (decision and decision['basis'] == 'sustained_discourse_focus'
                            and fits.get(decision['ref']) == 'unlikely'):
                        decision = None
            if (decision and ref not in aliases and
                    (ref not in bindings or bindings[ref] == decision['ref']) and
                    (ref == '@unknown' or ref not in referents and ref not in groups)):
                target = decision['ref']
                if ref == '@unknown':
                    ref = f'{key}_{role}'
                    while ref in nodes or ref in units or ref in catalog:
                        ref += '_'
                    nodes[ref] = {'id': ref, 'kind': catalog[target]['kind'], 'quote': mention}
                    graph_nodes[ref] = catalog[target]['kind']
                    spans[ref] = [left, left + len(mention)]
                    roles[role] = ref
                    if not mention:
                        decision['implicit'] = True
                        anchored_references.add(ref)
                nodes[ref].pop('identity', None)
                bindings[ref] = target
                antecedents[ref] = catalog[target]['antecedent']
                reference_resolutions[ref] = decision
                if (act == 'ask' and pred not in bindings
                        and (not mention or continued_core or nodes[pred].get('identity') != 'new')
                        and sum(u.get('predicate') == pred for u in units.values()) == 1
                        and start <= spans[pred][0] < spans[pred][1] <= end):
                    if (not mention or continued_core) and decision['basis'] == 'matching_discourse_action':
                        predicate_surfaces = {row['predicate'] for row in decision['evidence']}
                    predicates = [identifier for identifier, entry in catalog.items()
                                  if entry['kind'] == 'concept' and entry['label'] in predicate_surfaces
                                  and any(example.get(role) == target for example in entry.get('roles_seen', ()))]
                    if len(predicates) == 1:
                        bindings[pred] = predicates[0]
                        nodes[pred].pop('identity', None)
                continue
            if suggestion:
                reference_suggestions[key] = suggestion
            if ambiguous and (ref in aliases or ref in antecedents):
                if not suggestion or ref in aliases or ref in reference_resolutions:
                    raise UnreliableIntakeReference('ambiguous bare intake reference', ref)
                antecedents.pop(ref)
                bindings.pop(ref)
                nodes[ref]['identity'] = 'unresolved'
            if ref in aliases or ref in antecedents:
                anchored_references.add(ref)
            elif ambiguous and (episode_descriptor or ref == '@unknown' or nodes[ref].get('identity') == 'unresolved'):
                if episode_descriptor and ref in nodes:
                    nodes[ref]['identity'] = 'unresolved'
                unresolved_cues.setdefault(mention, (kinds, left))
        for role, ref in roles.items():
            if (origin == 'external' and ref in nodes and nodes[ref]['quote'] in _BARE_REFERENCE
                    and ref not in aliases and ref not in antecedents
                    and nodes[ref].get('identity') != 'unresolved'):
                raise UnreliableIntakeReference('ambiguous bare intake reference', ref)
            if ref in aliases or ref in antecedents:
                left, right = spans[ref]
                if start <= left < right <= end:
                    anchored_references.add(ref)
        if act in ('ask', 'tell', 'embedded') and recent_kinds and not unresolved_cues:
            role_refs = set(roles.values())
            role_refs.update(referents[ref] for ref in roles.values() if ref in referents)
            if unit.get('variables'):
                for child, binders in quantified_children.items():
                    if child not in units or not any(child in links.get(edge, ()) for edge in ('condition','consequence')):
                        continue
                    child_roles = units[child].get('roles')
                    if isinstance(child_roles,dict):
                        role_refs.update(ref for ref in child_roles.values()
                                         if isinstance(ref,str) and aliases.get(ref) in binders)
            for match in _BARE_CUE.finditer(text, start, end):
                hit = match.span()
                if hit==name_apposition or hit in inline_cues:
                    continue
                resolved_role = any(ref in nodes and spans[ref][0] <= hit[0] < hit[1] <= spans[ref][1]
                                    and nodes[ref].get('identity') != 'unresolved' for ref in role_refs)
                kinds = _pronoun_kinds(match[0], recent_kinds)
                if not resolved_role and ambiguous_bare(match[0], kinds, hit[0]):
                    unresolved_cues[match[0]] = (kinds, hit[0])
                    break
        if unresolved_cues and act in ('ask', 'tell', 'embedded'):
            mention, (kinds, hit) = next(iter(unresolved_cues.items()))
            if act == 'ask':
                reference_questions[key] = mention
            else:
                reference_ambiguities[key] = mention
            if act != 'embedded':
                context_refs, local_refs = prior_candidates(mention, kinds, hit)
                labels = sorted({catalog[ref]['antecedent']['quote'] for ref in context_refs})
                if (not local_refs and not incomplete_scope(context_refs)
                        and len(labels) == len(context_refs) and 2 <= len(labels) <= 3):
                    reference_options[key] = labels
        if pred in antecedents:
            left, right = spans[pred]
            if start <= left < right <= end:
                anchored_references.add(pred)
        for relation, refs in links.items():
            options(relation, SCOPES + ['before','corrects'], 'link')
            if not isinstance(refs, list) or not refs or any(not isinstance(r,str) or r not in units for r in refs):
                raise ValueError('unbound intake link')
            if key in refs or len(set(refs)) != len(refs):
                raise ValueError('invalid intake link')
            if relation in SCOPES:
                scoped.update(refs)
        if act != 'embedded':
            coverage.update(range(start,end))
        propositions[key] = dict(act=act, form=form, mode=mode, polarity=polarity,
                                 predicate=pred, roles=roles, links=links)
        if 'ask_for' in unit:
            if act != 'ask' or unit['ask_for'] != 'reason':
                raise ValueError('invalid question purpose')
            propositions[key]['ask_for']='reason'
        if 'condition_op' in unit:
            if form!='regularity' or not links.get('condition'):
                raise ValueError('condition operator without rule conditions')
            propositions[key]['condition_op']=options(unit['condition_op'],('all','any','unknown'),'condition operator')
        if 'variables' in unit:
            from psyche.rule_variables import kind_for
            variables = unit['variables']
            if (act!='tell' or form!='regularity' or mode!='plain' or not isinstance(variables,list)
                    or not 1<=len(variables)<=2 or any(not isinstance(ref,str) for ref in variables)
                    or len(set(variables))!=len(variables)
                    or any(ref not in nodes or ref in bindings or ref in referents or ref in aliases
                           or nodes[ref].get('identity')=='unresolved' or graph_nodes[ref]!=kind_for(nodes[ref]['quote'])
                           or not start<=spans[ref][0]<spans[ref][1]<=end for ref in variables)):
                raise ValueError('invalid explicit universal rule variables')
            propositions[key]['variables'] = variables
    if scoped != {k for k,p in propositions.items() if p['act'] == 'embedded'}:
        raise ValueError('invalid intake scope')
    if (aliases.keys() | antecedents.keys()) - anchored_references:
        raise ValueError('intake reference is outside its using clause')
    if catalog:
        known_predicates={t['label'] for t in catalog.values() if 'roles_seen' in t}
        for u in propositions.values():
            pred=u['predicate']
            if pred and nodes[pred]['quote'] in known_predicates and pred not in bindings and 'identity' not in nodes[pred]:
                raise ValueError('known predicate surface: bind ref using roles_seen or state identity=new/unresolved')
    # Dependency order must exist for scope, sequence and correction edges separately.
    for relations in (SCOPES, ['before'], ['corrects']):
        pending = {k:{r for rel, refs in p['links'].items() if rel in relations for r in refs}
                   for k,p in propositions.items()}
        while pending:
            ready = {k for k,refs in pending.items() if not refs}
            if not ready:
                raise ValueError('cyclic intake graph')
            pending = {k:refs-ready for k,refs in pending.items() if k not in ready}
    if any(i not in coverage and not (c.isspace() or unicodedata.category(c).startswith('P'))
           for i,c in enumerate(text)):
        raise ValueError('uncovered intake material')
    used_nodes = set(referents) | set(referents.values()) | set(groups) | set(aliases) | set(aliases.values())
    used_nodes.update(member for group in groups.values() for member in group)
    for unit in propositions.values():
        used_nodes.update(unit['roles'].values())
        used_nodes.add(unit['predicate'])
    for unused in discarded_nodes - used_nodes:
        nodes.pop(unused)
        graph_nodes.pop(unused)
        spans.pop(unused)
        mentions.pop(unused, None)
    # Local identifiers are bound variables. Their spelling carries no meaning.
    names = {**{k:f'n{i}' for i,k in enumerate(nodes,1)}, **{k:f'p{i}' for i,k in enumerate(units,1)}}
    if reference_resolutions:
        @cache
        def references_in_unit(uid):
            unit = propositions[uid]
            refs = set()
            pending = [*unit['roles'].values(), unit['predicate']]
            while pending:
                node = pending.pop()
                if node in refs:
                    continue
                refs.add(node)
                pending.extend(groups.get(node, ()))
                if node in referents:
                    pending.append(referents[node])
            for relation in SCOPES:
                for scoped_id in unit['links'].get(relation, ()):
                    refs.update(references_in_unit(scoped_id))
            return refs

        for uid in propositions:
            for ref in references_in_unit(uid) & reference_resolutions.keys():
                reference_resolutions[ref].setdefault('units', []).append(names[uid])
    for p in propositions.values():
        p['predicate'] = names.get(p['predicate'])
        p['roles'] = {r:names.get(v,v) for r,v in p['roles'].items()}
        p['links'] = {r:[names[v] for v in targets] for r,targets in p['links'].items()}
        if 'variables' in p:
            p['variables'] = [names[v] for v in p['variables']]
    graph = {'version':1, 'nodes':{names[k]:v for k,v in graph_nodes.items()},
             'relative_to':{names[k]:names.get(v,v) for k,v in referents.items()},
             'units':{names[k]:v for k,v in propositions.items()}, 'spans':{names[k]:v for k,v in spans.items()}}
    if groups:
        graph['members'] = {names[k]:[names[m] for m in members] for k,members in groups.items()}
    if bindings:
        graph['bindings'] = {names[k]:v for k,v in bindings.items()}
    if aliases:
        graph['same_as'] = {names[k]:names[v] for k,v in aliases.items()}
    if antecedents:
        graph['antecedents'] = {names[k]:v for k,v in antecedents.items()}
    if reference_questions:
        graph['reference_questions'] = {names[k]:v for k,v in reference_questions.items()}
    if reference_ambiguities:
        graph['reference_ambiguities'] = {names[k]:v for k,v in reference_ambiguities.items()}
    if reference_options:
        graph['reference_options'] = {names[k]:v for k,v in reference_options.items()}
    if reference_suggestions:
        graph['reference_suggestions'] = {names[k]:v for k,v in reference_suggestions.items()}
    if reference_resolutions:
        graph['reference_resolutions'] = {names[k]:v for k,v in reference_resolutions.items()}
    dispositions={names[k]:node['identity'] for k,node in nodes.items() if 'identity' in node}
    if dispositions:
        graph['identity']=dispositions
    if mentions:
        graph['mentions'] = {names[k]:v for k,v in mentions.items()}
    group_document_steps(text, graph, origin)
    return graph


def recover_question_background(text, packet, catalog, error):
    """Reattach a report that the graph already places wholly inside a question."""
    from psyche.local_symbolization import language_units

    if str(error) != 'invalid intake scope' or len(language_units(text)) != 1:
        return None
    repaired = deepcopy(packet)
    try:
        units = indexed(repaired['units'])
        parents = {}
        for key, unit in units.items():
            for relation, children in unit['links'].items():
                if relation in SCOPES:
                    for child in children:
                        parents.setdefault(child, []).append((key, relation))
        roots = [key for key in units if key not in parents]
        if len(roots) != 1:
            return None
        root, = roots
        question = units[root]
        if (question['act'] != 'ask' or question.get('ask_for') != 'reason'
                or question['mode'] != 'plain' or question['polarity'] not in ('positive','open')):
            return None
        start, end = anchor(text, question)
        repairs = []
        for key, unit in units.items():
            if key == root or unit['act'] == 'embedded':
                continue
            if (parents.get(key) not in ([(root, 'condition')], [(root, 'content')])
                    or unit['act'] != 'tell' or unit['form'] != 'utterance' or unit['mode'] != 'plain'
                    or unit['roles'].get('agent') != '@addressee'
                    or unit['roles'].get('recipient') != '@speaker'
                    or len(unit['links'].get('content', ())) != 1):
                return None
            left, right = anchor(text, unit)
            if not start <= left < right < end:
                return None
            unit['act'] = 'embedded'
            repairs.append(dict(unit=key, quote=unit['quote'], reason='question_scoped_report'))
        if len(repairs) != 1:
            return None
        compile_graph(text, repaired, 'external', catalog)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    return repaired, repairs


def recover_reference_packet(text, packet, catalog, error):
    """Recover a question for clarification if a malformed reference survives the retry."""
    if not isinstance(error, UnreliableIntakeReference):
        return None
    candidate_counts = {}
    uncertain = set()
    for entry in catalog.values():
        if entry.get('antecedent'):
            kind = entry['kind']
            candidate_counts[kind] = candidate_counts.get(kind, 0) + 1
            if any(entry.get('context', {}).get(field) for field in ('scope_incomplete', 'remote_only')):
                uncertain.add(kind)
    competing = {kind for kind, count in candidate_counts.items() if count > 1} | uncertain
    if not competing:
        return None
    repaired = deepcopy(packet)
    repairs = []
    try:
        nodes, units = indexed(repaired['nodes']), indexed(repaired['units'])
        while isinstance(error, UnreliableIntakeReference):
            key = error.node
            node = nodes.get(key)
            if node is None or key in catalog or any(r['node'] == key for r in repairs):
                return None
            using = [unit for unit in units.values() if unit.get('predicate') == key
                     or key in unit.get('roles', {}).values()]
            if not using:
                return None
            for unit in using:
                if unit.get('act') != 'ask':
                    return None
                start, end = anchor(text, unit)
                if not any(_pronoun_kinds(match[0], competing)
                           for match in _BARE_CUE.finditer(text, start, end)):
                    return None
            if (node['quote'] not in _BARE_REFERENCE
                    and not all(unit.get('predicate') == key for unit in using)):
                return None
            for field in ('ref','antecedent','same_as'):
                node.pop(field,None)
            node['identity'] = 'unresolved'
            repairs.append(dict(node=key, quote=node['quote'], reason=str(error)))
            try:
                graph = compile_graph(text, repaired, 'external', catalog)
            except UnreliableIntakeReference as next_error:
                error = next_error
                continue
            if graph.get('reference_questions') or graph.get('reference_resolutions'):
                return repaired, repairs
            return None
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return None
    return None


def recover_literal_recall_operators(text, packet, catalog, error):
    """Recover the local operators of an open recall question, not its referents."""
    if not isinstance(error, UnreliableIntakeReference):
        return None
    operators = {'猜', '猜想', '猜测', '推想', '推测', '说', '提', '讲', '告诉', '记得', '记起', '想起'}

    def spelling(node):
        return node.get('quote', '').strip().removesuffix('过')

    repaired = deepcopy(packet)
    changes = []
    try:
        nodes, units = indexed(repaired['nodes']), indexed(repaired['units'])
        if len(units) != 2:
            return None
        question, = (unit for unit in units.values() if unit['act'] == 'ask')
        event, = (unit for unit in units.values() if unit['act'] == 'embedded')
        parent_roles, event_roles = question['roles'], event['roles']
        actors = [event_roles[role] for role in ('agent', 'experiencer') if role in event_roles]
        targets = [event_roles[role] for role in ('target', 'patient') if role in event_roles]
        if (question['links'] != {'content': [event['id']]} or event['links']
                or parent_roles not in ({'experiencer': '@addressee'}, {'agent': '@addressee'})
                or actors != ['@speaker'] or targets != ['@unknown']
                or event_roles.keys() - {'agent', 'experiencer', 'target', 'patient', 'time'}
                or spelling(nodes[question['predicate']]) not in ('记得', '记起', '想起')
                or spelling(nodes[event['predicate']]) not in operators - {'记得', '记起', '想起'}):
            return None
        while isinstance(error, UnreliableIntakeReference):
            key = error.node
            node = nodes.get(key, {})
            if (key in catalog or not node.get('ref') or node.get('kind') != 'concept'
                    or {'relative_to', 'members', 'same_as', 'identity'} & node.keys()
                    or any(key in unit['roles'].values() for unit in units.values())):
                return None
            uses = [unit for unit in (question, event) if unit['predicate'] == key]
            if len(uses) != 1:
                return None
            start, end = anchor(text, node)
            unit_start, unit_end = anchor(text, uses[0])
            if not unit_start <= start < end <= unit_end:
                return None
            word = spelling(node)
            matching = {ref for ref, term in catalog.items() if term.get('kind') == 'concept'
                        and term.get('label', '').strip().removesuffix('过') == word}
            prior = node['ref']
            if (matching != {prior} or not catalog[prior].get('lexical_only')
                or catalog[prior].get('declared_predicate') or any(
                catalog[prior].get('context', {}).get(field) for field in ('scope_incomplete', 'remote_only')
            )):
                return None
            node.pop('ref')
            node.pop('antecedent', None)
            changes.append(dict(node=key, quote=node['quote'], reason=str(error), prior=prior))
            try:
                compile_graph(text, repaired, 'external', catalog)
            except UnreliableIntakeReference as next_error:
                error = next_error
                continue
            return repaired, changes
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    return None


def read_information(symbolizer, session, source_id, text, origin, speaker, world, *, catalog=None, feedback=None):
    """Idempotent intake-only admission, with the source kept even while language is paused."""
    if not all(isinstance(v,str) and v.strip() for v in (session,source_id,text,origin,world)):
        raise ValueError('missing intake source')
    if speaker is not None and (not isinstance(speaker,str) or not speaker.strip()):
        raise ValueError('invalid intake speaker')
    db = symbolizer.orch.db
    source = (text,origin,speaker,world)
    key = (session,source_id)
    provenance = dict(session_id=session,source_id=source_id,origin=origin,speaker_id=speaker,world=world)
    with db._get_connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS information_intake_v1 (
            session_id TEXT, source_id TEXT, material TEXT NOT NULL, origin TEXT NOT NULL,
            speaker TEXT, world TEXT NOT NULL, graph_json TEXT, call_id TEXT,
            PRIMARY KEY(session_id,source_id))''')
        conn.execute('INSERT OR IGNORE INTO information_intake_v1 VALUES (?,?,?,?,?,?,NULL,NULL)', key + source)
        row = conn.execute('''SELECT material,origin,speaker,world,graph_json,call_id
                              FROM information_intake_v1 WHERE session_id=? AND source_id=?''', key).fetchone()
        if tuple(row[:4]) != source:
            raise ValueError('intake source id reused for different material or provenance')
        if row[4]:
            return {'status':'recorded','source':provenance,'graph':json.loads(row[4]),'call_id':row[5],'model_calls':0}
    material = {'fragment':text,'origin':origin,'world':world}
    prompt = PROMPT
    if feedback and not feedback.startswith('remote_error:'):
        material['contract_error'] = feedback[:250]
        if feedback in QUOTE_RETRY_GUIDANCE:
            material['contract_guidance'] = QUOTE_RETRY_GUIDANCE[feedback]
    if catalog:
        material['catalog'] = catalog
        prompt += ('\nnode.ref 指向 catalog 中确为同一对象或同一谓词的编号。先绑定论元，再用 roles_seen 的论元编号辨别同形谓词。'
                   '当谓词先前出现过同形词，明确同义时必须填 ref；是新义用 identity=new，仍不确定用 identity=unresolved。'
                   '同一材料中同一含义的谓词，即使论元不同，也请复用节点。条件、愿望仍保留其范围。')
    payload = json.dumps(material,ensure_ascii=False)
    result = symbolizer._request(session,source_id,payload,prompt,'information_intake_v1',origin,None,
                                 4096,lambda packet: compile_graph(text,packet,origin,catalog))
    if result.get('status') != 'interpreted':
        return result
    graph = compile_graph(text,result['proposal'],origin,catalog)
    with db._get_connection() as conn:
        conn.execute('''UPDATE information_intake_v1 SET graph_json=?,call_id=?
                        WHERE session_id=? AND source_id=? AND graph_json IS NULL''',
                     (json.dumps(graph),result['call_id'],*key))
        row = conn.execute('SELECT graph_json,call_id FROM information_intake_v1 WHERE session_id=? AND source_id=?',key).fetchone()
    return {**{k:v for k,v in result.items() if k!='proposal'},'status':'recorded',
            'source':provenance,'graph':json.loads(row[0]),'call_id':row[1]}
