"""Read a translator's contrast between referents as a tentative interpretation."""


COMPARISON_PROMPT = (
    "\n只有本句存在确实未定所指的代词，且该代词有 2 到 8 个同类的可核验候选时，"
    "才比较当前动作、属性或部分与该组对象是否相配。各自指向当前参与者的我和你不用比较。"
    "已经明确点名的对象不用比较，同一个代词所在的同一分句只比较一次。若按日常词义有明显差别，"
    "保留代词节点并标 identity=unresolved；顶层可加 reference_comparisons 数组，"
    "每项含 unit（本次命题ID）、mention（代词原文）、predicate（该分句里的动作或属性原词）、"
    "candidates（列齐同 kind 的有 antecedent 的候选，各填 ref 和 fit）。fit 取 typical、possible、unlikely。"
    "两个对象都能做这件事就都标可行；时间、次序及物品名的修饰词都不构成排除依据。"
    "不补造先前经历，也不要因为必须选一个才给出比较。"
)


def reference_fits(packet, unit_id, mention, clause, catalog, candidate_refs):
    """Require a current cue and complete ratings for verifiable antecedents."""
    refs = set(candidate_refs)
    comparisons = packet.get('reference_comparisons')
    if not isinstance(comparisons, list) or not 2 <= len(refs) <= 8:
        return None
    rows = [r for r in comparisons if isinstance(r, dict) and r.get('unit') == unit_id
            and r.get('mention') == mention]
    if len(rows) != 1 or not all(ref in catalog for ref in refs):
        return None
    comparison = rows[0]
    cue = comparison.get('predicate')
    if not isinstance(cue, str) or not cue.strip() or cue == mention or cue not in clause:
        return None
    unit = next((u for u in packet['units'] if u['id'] == unit_id), None)
    if not unit:
        return None
    relevant = {unit.get('predicate'), *unit.get('roles', {}).values()}
    nodes = {n['id']: n for n in packet['nodes']}
    surfaces = [nodes[ref]['quote'] for ref in relevant if ref in nodes and nodes[ref]['quote'] != mention]
    for ref in unit['roles'].values():
        part = nodes.get(ref, {})
        owner = nodes.get(part.get('relative_to'), {})
        if owner.get('quote') == mention and unit['predicate'] in nodes:
            # A comparison can quote the contiguous part and predicate together (“盖子松了”).
            surfaces.append(part['quote'] + nodes[unit['predicate']]['quote'])
    if mention in cue or not any(cue in surface for surface in surfaces):
        return None
    candidates = comparison.get('candidates')
    if not isinstance(candidates, list) or len(candidates) != len(refs):
        return None
    fits = {}
    for item in candidates:
        if not isinstance(item, dict):
            return None
        ref, fit = item.get('ref'), item.get('fit')
        if not isinstance(ref, str) or ref not in refs or fit not in ('typical', 'possible', 'unlikely'):
            return None
        fits[ref] = fit
    if fits.keys() != refs:
        return None
    anchors = {}
    for ref in fits:
        term = catalog[ref]
        anchor = term.get('antecedent')
        if (term.get('context', {}).get('scope_incomplete') or not anchor
                or not term.get('label') or anchor.get('quote') != term['label']):
            return None
        anchors[ref] = anchor
    return cue, fits, anchors


def semantic_preference(mention, comparison, *, possessive=False):
    """Only a complete, asymmetric comparison can suggest what to confirm."""
    cue, fits, anchors = comparison
    typical = [ref for ref, fit in fits.items() if fit == 'typical']
    if len(typical) != 1 or ('possible' in fits.values() and not possessive):
        return None
    preferred, = typical
    label = anchors[preferred]['quote']
    # Bare pronouns carry no distinguishing modifier. If two Chinese names
    # share a final noun character, a model-only type contrast is too weak.
    if '\u3400' <= label[-1] <= '\u9fff' and any(
            ref != preferred and anchor['quote'].endswith(label[-1]) for ref, anchor in anchors.items()):
        return None
    return dict(ref=preferred, label=label, mention=mention, cue=cue, basis='semantic_fit',
                status='tentative', alternatives=[dict(ref=ref, fit=fits[ref], antecedent=anchor)
                                                  for ref, anchor in anchors.items()])
