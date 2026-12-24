"""Scope-local variable binders for explicitly universal Horn rules."""

import json
import re


_BINDER = re.compile(r'^(?:任意(?:一个|一位)?|任何(?:一个|一位)?|每(?:一)?[个位]|不论哪个|无论哪个)(物体|物件|物品|对象|人|人员|地点|地方)$')
_KINDS = {'人':'person','人员':'person','地点':'place','地方':'place'}


def kind_for(label):
    match = _BINDER.fullmatch(''.join(label.split()))
    return (_KINDS.get(match[1],'object') if match else None)


def is_withdrawal(quote):
    return bool(re.match(r'^\s*(?:我(?:现在)?)?(?:撤回|收回)',quote))


def exact_withdrawal_packet(conn, session, speaker, world, text, state, catalog):
    """Reuse one admitted, fully repeated rule without inferring a referent for '这条'."""
    from psyche.grounded_reasoning import ident
    from psyche.information_intake import compile_graph

    match = re.fullmatch(r'\s*(?:我(?:现在)?)?(?:撤回|收回)(?:这条)?规则\s*[:：]\s*(.+?)\s*',text,re.S)
    if not match:
        return None
    quoted = match[1]
    if quoted.startswith('「') and quoted.endswith('」') or quoted.startswith('“') and quoted.endswith('”'):
        quoted = quoted[1:-1]
    active_sources = {source for m in state['memories'].values() if m.get('variables')
                      and m['world']==world and m['rule_speaker']==speaker for source in m['sources']}
    if not active_sources or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='information_intake_v1'").fetchone():
        return None
    rows = conn.execute("""SELECT i.source_id,i.graph_json FROM information_intake_v1 i JOIN reasoning_inbox r
        ON r.session=i.session_id AND r.source=i.source_id AND r.text=i.material
        WHERE i.session_id=? AND i.speaker=? AND r.speaker=i.speaker AND i.world=? AND r.world=i.world
          AND i.origin='external' AND r.origin=i.origin AND r.status='integrated' AND i.material=?
        ORDER BY r.received DESC,r.rowid DESC""",(session,speaker,world,quoted))
    for source, raw in rows:
        if source not in active_sources or not raw:
            continue
        graph = json.loads(raw)
        units = graph['units']
        roots = [uid for uid,unit in units.items() if unit['act']!='embedded']
        if len(roots)!=1:
            continue
        root, = roots
        variables = set(units[root].get('variables', ()))
        if not variables or units[root]['polarity']!='positive' or graph.get('reference_resolutions'):
            continue
        spans, links = graph['spans'], graph.get('same_as', {})
        offset = text.index(quoted,match.start(1))
        augmented = dict(catalog)

        def field(identifier):
            left,right = spans[identifier]
            piece = quoted[left:right]
            matches = [item.start() for item in re.finditer(r'(?='+re.escape(piece)+')',text)]
            return dict(id=identifier,quote=piece,**({'occurrence':matches.index(offset+left)} if len(matches)>1 else {}))

        nodes = []
        for ref,kind in graph['nodes'].items():
            item = dict(field(ref),kind=kind)
            if ref in links:
                item['same_as'] = links[ref]
            elif ref not in variables:
                existing = graph.get('bindings', {}).get(ref,'term_'+ident([source,ref]))
                term = state['terms'].get(existing, {})
                if (term.get('label')==item['quote'] and term.get('kind')==kind and term.get('world')==world
                        and not term.get('unresolved') and not term.get('rule_variable')):
                    augmented.setdefault(existing,dict(label=term['label'],kind=kind))
                    item['ref'] = existing
            if relative := graph.get('relative_to', {}).get(ref):
                item['relative_to'] = relative
            nodes.append(item)
        clauses = []
        for uid, unit in units.items():
            clause = dict(field(uid),**unit)
            if uid==root:
                clause.pop('occurrence',None)
                clause.update(quote=text,polarity='negative')
            clauses.append(clause)
        packet = dict(nodes=nodes,units=clauses)
        try:
            compile_graph(text,packet,'external',augmented)
        except (ValueError,TypeError,KeyError):
            continue
        return packet,augmented,source
    return None
