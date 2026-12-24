"""Read a decision's original receipts without creating a new motive or fact."""
import json


_JUDGMENT_ACTS = frozenset(('判断', '认定', '推断', '得出', '认为', '断定'))
_UNCERTAIN = ('reference_questions', 'reference_suggestions', 'reference_ambiguities')


def judgment_target(graph, text, source, speaker, world):
    """Recognize a direct question about the addressee's judgment in the verified graph."""
    from psyche.concept_reference import normalized
    from psyche.grounded_reasoning import ident
    from psyche.kernel_proposition_query import graph_reports
    from psyche.local_symbolization import language_units

    units = graph['units']
    if len(language_units(text)) != 1 or len(units) != 2:
        return None
    questions = [(uid, unit) for uid, unit in units.items() if unit['act'] == 'ask']
    if len(questions) != 1:
        return None
    uid, question = questions[0]
    if (question.get('ask_for') != 'reason' or question['mode'] != 'plain'
            or question['polarity'] not in ('positive', 'open')
            or question['roles'] not in ({'agent': '@addressee'}, {'experiencer': '@addressee'})
            or set(question['links']) != {'content'} or len(question['links']['content']) != 1):
        return None
    child, = question['links']['content']
    target = units[child]
    def span(node):
        return text[slice(*graph['spans'][node])]

    if (not question.get('predicate') or normalized(span(question['predicate'])) not in _JUDGMENT_ACTS
            or span(uid).strip().rstrip('。？！.?!') != text.strip().rstrip('。？！.?!')
            or target['mode'] != 'plain' or target['polarity'] not in ('positive', 'negative')
            or target['form'] not in ('event', 'state', 'relation') or target['links']
            or not target['roles'] or any(graph.get(field, {}).get(node) for field in _UNCERTAIN
                                         for node in (uid, child))):
        return None
    reports = list(graph_reports(graph, text, source, speaker, world, act='ask'))
    if len(reports) != 1 or len(reports[0]['content']) != 1:
        return {'head': None}
    proposition, = reports[0]['content']
    roles = {role: value['ref'] for role, value in proposition['roles'].items()}
    if (not all(isinstance(ref, str) for ref in roles.values())
            or any(value.get('binding') != 'prior' for value in proposition['roles'].values())
            or target['predicate'] not in graph.get('bindings', {})):
        return {'head': None}
    return {'head': ('-' if proposition['polarity'] == 'negative' else '+') + ident(
        [world, target['form'], proposition['predicate_ref'], roles])}


def judgment_packet(graph, text, source, speaker, world):
    if judgment_target(graph, text, source, speaker, world):
        return {
            'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'}],
            'needs': [{'subject': 'self', 'predicate': 'historical_judgment_basis', 'mode': 'answer',
                       'quote': text, 'unit': 0}],
            'coverage': [{'kind': 'question', 'unit': 0}],
        }
    return None


def judgment_basis(conn, session, source):
    """Read the witnesses committed with the prior publication, never a new proof."""
    from psyche.kernel_relation_query import cite_quotes, result

    origin = conn.execute("""SELECT i.material,i.graph_json,i.speaker,i.world,m.received
        FROM information_intake_v1 i JOIN conversation_mail m
        ON i.source_id=m.source AND i.material=m.material
        WHERE i.session_id=? AND i.source_id=? AND i.origin='external'""", (session, source)).fetchone()
    unknown = result('我没有找到这项判断及其依据的发言记录。')
    if not origin or not origin[1]:
        return unknown
    text, graph, speaker, world, cutoff = origin
    target = judgment_target(json.loads(graph), text, source, speaker, world)
    if not target or not target['head']:
        return unknown
    messages = conn.execute("""SELECT message_id,content,metadata_json,timestamp FROM messages
        WHERE session_id=? AND role='assistant' AND timestamp<?
          AND json_extract(metadata_json,'$.expression_origin')='kernel_grounded_inference'
          AND json_extract(metadata_json,'$.head')=?
        ORDER BY timestamp DESC,seq DESC""", (session, cutoff, target['head'])).fetchall()
    for mid, body, raw, published in messages:
        meta = _metadata(raw)
        if meta.get('general_scope', [speaker, world]) != [speaker, world] or meta.get('revision'):
            continue
        witnesses = meta.get('proof_witnesses', {})
        if not witnesses or set(witnesses) != set(meta.get('proof', [])):
            continue
        evidence = []
        named = [(None, item) for item in meta.get('operator_sources', ())]
        for witness_id, witness in [*witnesses.items(), *named]:
            sid, quote = witness.get('source_id'), witness.get('quote')
            receipt = conn.execute("""SELECT text FROM reasoning_inbox
                WHERE session=? AND source=? AND speaker=? AND world=?
                  AND origin='external' AND status='integrated' AND received<=?""",
                (session, sid, speaker, world, published)).fetchone()
            if (not receipt or not quote or quote not in receipt[0] or not (
                    sid in meta.get('sources', ()) or sid in witness.get('source_refs', ()))):
                break
            evidence.append(dict(source_id=sid, text=quote, quote=quote, memory_id=witness_id,
                                 is_rule=bool(witness.get('is_rule'))))
        else:
            rule_ids = {instance['template_id'] for instance in meta.get('general_instances', ())}
            rule_ids.update(item['memory_id'] for item in evidence if item['is_rule'])
            if not rule_ids and meta.get('inferred'):
                rule_ids.add(meta.get('terminal'))
            rules = [item['quote'] for item in evidence if item['memory_id'] and item['memory_id'] in rule_ids]
            premises = [item['quote'] for item in evidence if item['memory_id'] and item['memory_id'] not in rule_ids]
            namings = [item['quote'] for item in evidence if not item['memory_id']]
            wording = cite_quotes('我当时采用的规则是', rules) if rules else ''
            wording += cite_quotes('我当时依据的记录是', premises) if premises else ''
            if namings:
                wording += cite_quotes('我当时采用的用词依据是', namings)
            return result(wording, [dict(source_id=mid, text=body, quote=body), *evidence],
                          stance='supported')
    return unknown


def _metadata(raw):
    try:
        parsed=json.loads(raw or '{}')
    except (ValueError,TypeError):
        return {}
    return parsed if isinstance(parsed,dict) else {}


def _published_choice(conn, session, meta, published, cutoff):
    choice = meta.get('expression_choice') or {}
    if (not choice.get('receipt') or choice.get('head') != meta.get('head')
            or choice.get('proof') != meta.get('proof') or choice.get('decision') != 'express'
            or choice.get('should_express') is not True):
        return None
    binding = conn.execute("""SELECT binding_key,created_at FROM session_bindings
        WHERE internal_session_id=? AND channel='web' AND enabled=1""", (session,)).fetchall()
    if len(binding) != 1 or list(binding[0]) != choice.get('binding'):
        return None
    receipt = conn.execute("""SELECT detail_json FROM kernel_transitions
        WHERE id=? AND session_id=? AND kind='grounded_expression_considered'
          AND created_at<=? AND created_at<?""",
        (choice['receipt'], session, published, cutoff)).fetchone()
    if not receipt or _metadata(receipt[0]) != choice:
        return None
    encounter = conn.execute("""SELECT web_binding_key,web_binding_at,received
        FROM reasoning_inbox WHERE session=? AND source=? AND origin='external'
          AND status='integrated' AND received<=?""",
        (session, choice.get('encounter_source'), published)).fetchone()
    if not encounter or list(encounter[:2]) != choice['binding']:
        return None
    return choice


def _expression_target(conn, session, need):
    """Find an object or full proposition in the verified speech question."""
    from psyche.concept_reference import normalized
    from psyche.grounded_reasoning import ident

    if not need.get('source_id') or not conn.execute("""SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='information_intake_v1'""").fetchone():
        return None
    row = conn.execute("""SELECT graph_json,material,world FROM information_intake_v1
        WHERE session_id=? AND source_id=? AND origin='external'""",
        (session, need['source_id'])).fetchone()
    graph = _metadata(row[0]) if row else {}
    units = graph.get('units', {})
    asks = [uid for uid, unit in units.items() if unit['act'] == 'ask' and unit.get('ask_for') == 'reason']
    if len(asks) != 1:
        return None
    ask_id, = asks
    ask = units[ask_id]
    if ask['mode'] != 'plain' or ask['polarity'] not in ('positive', 'open'):
        return None

    def bound(node):
        node = graph.get('same_as', {}).get(node, node)
        if any(node in graph.get(key, {}) for key in ('relative_to','reference_resolutions')):
            return None
        return graph.get('bindings', {}).get(node)

    def surface(unit):
        node = unit.get('predicate')
        if node not in graph['spans']:
            return ''
        wording = normalized(row[1][slice(*graph['spans'][node])])
        for qualifier in ('主动', '特意', '专门', '选择'):
            wording = wording.removeprefix(qualifier)
        return wording

    targets = []
    unresolved = False
    speech_acts = {'告知','告诉','说','说出','分享','提到','谈到','讲','讲出','表达'}
    for uid, unit in units.items():
        roles = unit['roles']
        if (unit['mode'] != 'plain' or unit['polarity'] not in ('positive','open')
                or roles.get('agent') != '@addressee' or roles.get('recipient','@speaker') != '@speaker'
                or surface(unit) not in speech_acts):
            continue
        children = unit['links'].get('content', ())
        role = roles.get('patient') or roles.get('target')
        if any(uid in graph.get(field, {}) for field in _UNCERTAIN):
            unresolved = True
            continue
        if len(children) == 1:
            child, = children
            event = units[child]
            polarity = event['polarity']
            arguments = {name:bound(ref) for name,ref in event['roles'].items()}
            predicate = bound(event.get('predicate'))
            if (event['mode'] == 'plain' and polarity in ('positive','negative') and predicate
                    and arguments and all(arguments.values()) and not event['links']
                    and not any(child in graph.get(field, {}) for field in _UNCERTAIN)):
                sign = '-' if polarity == 'negative' else '+'
                targets.append(('head', sign + ident([row[2],event['form'],predicate,arguments])))
            else:
                unresolved = True
        elif not children and role in graph['nodes'] and graph['nodes'][role] == 'object' and bound(role):
            targets.append(('object',bound(role)))
        elif children or role:
            unresolved = True
    heads = {target for target in targets if target[0] == 'head'}
    unique = heads or set(targets)
    if len(unique) == 1:
        return unique.pop()
    if unique:
        return ('ambiguous', None)
    return ('unbound', None) if unresolved else None


def expression_reason(conn, session, need, cutoff):
    # Explicit quotes can refer past the most recent statement. Bind the quote
    # as a literal substring, within the question and the same dialogue.
    quote = need.get('expected')
    if quote is not None and (not isinstance(quote, str) or not quote or quote not in need['quote']):
        return None
    repeated = need['predicate']=='repeated_expression_reason'
    literal = bool(quote and any(f'{left}{quote}{right}' in need['quote']
                                 for left,right in (('「','」'),('『','』'),('“','”'),('"','"'))))
    target = None if literal or repeated else _expression_target(conn, session, need)
    text_filter = None if target else quote
    rows = conn.execute("""SELECT message_id,content,metadata_json,timestamp FROM messages
        WHERE session_id=? AND role='assistant' AND timestamp<=?
        AND (? IS NULL OR instr(content,?)>0) ORDER BY timestamp DESC,seq DESC""",(session,cutoff,text_filter,text_filter))
    if repeated:
        groups={}
        for mid, body, raw, _ in rows:
            meta=_metadata(raw)
            if meta.get('expression_origin')!='kernel_native_dialogue' or not meta.get('source_id'):
                continue
            key=meta['source_id'],body
            if key not in groups:
                groups[key]=[]
            groups[key].append((mid,meta))
        found=next(((source,body,items) for (source,body),items in groups.items()
                    if len(items)>1 and any(m.get('autonomous_revision') for _,m in items)),None)
        if not found:return None
        source,body,items=found
        same_refs=len({tuple(sorted(m.get('evidence_refs') or [])) for _,m in items})==1
        text=f'我对同一次输入重复说了 {len(items)} 次「{body}」。'
        text+='记录里有自动修订。'
        if same_refs:text+='这些发言引用的是同一组来源。'
        text+='这些回执没有给出我每次都产生了新想法的依据。'
        return text,[source,items[-1][0],items[0][0]],{'count':len(items),'same_sources':same_refs}
    if quote and not target:
        exact = [item for item in rows if quote in (item[1], _metadata(item[2]).get('quote'))]
        if len(exact) > 1:
            return '我还不能确定你指的是哪一次发言。你能说说是哪一次吗？', [], {'status':'ambiguous'}
        row = exact[0] if exact else None
    elif target:
        kind, value = target
        def matches(meta):
            if kind == 'head':
                return meta.get('head') == value
            return kind == 'object' and any(value in instance.get('bindings', {}).values()
                            for instance in meta.get('general_instances', ()))
        matched = [item for item in rows if matches(_metadata(item[2]))]
        if kind == 'ambiguous' or len(matched) > 1:
            return '我还不能确定你指的是哪一次发言。你能引一下我当时说的那句话吗？', [], {'status':'ambiguous'}
        row = matched[0] if matched else None
    else:
        row = rows.fetchone()
    if not row:return None
    mid,body,raw,published=row
    meta=_metadata(raw)
    if meta.get('expression_origin')=='kernel_grounded_inference':
        choice = _published_choice(conn, session, meta, published, cutoff)
        reason = '我有这次发言的记录，但没留下足够的依据说明当时为什么选择说出来。'
        if not choice:
            return reason, [mid], {'status':'choice_unavailable'}
        if choice['mode'] == 'offer_new_connection':
            reason = '我想把刚发现的联系和你分享。当时我比较了说出来、给对话留一点空白、继续自己想，最后选了说出来。'
        elif choice['mode'] == 'answer_current_question':
            reason = '当时你正在等这个问题的答案，我选择把有依据的结论告诉你。'
        elif choice['mode'] == 'correct_public_conclusion':
            reason = '我已经把先前的结论告诉过你，所以当时选择把修订也告诉你。'
        refs = [mid, choice['receipt'], choice.get('encounter_source'), choice.get('question_source'),
                choice.get('previous_expression'), *choice.get('orientation_sources', ())]
        decision = {name: choice[name] for name in ('receipt','mode','decision','reason','alternatives') if name in choice}
        return reason, list(dict.fromkeys(ref for ref in refs if ref)), decision
    if meta.get('expression_origin')!='kernel_native_dialogue':return None
    source=meta.get('source_id')
    refs=[mid,source,*(meta.get('evidence_refs') or [])]
    if meta.get('autonomous_revision'):
        reason='当时我在重新处理先前的答复。'
        refs.append(meta.get('revision_of'))
    elif meta.get('intent')=='clarify_request':
        reason='当时有一处信息还不够明确，我选了向你核实。'
    elif meta.get('contact_origin') and meta.get('contact_basis'):
        reason='当时有一项我自己选来和你谈的内容。'
    elif meta.get('intent')=='answer_from_evidence' and source:
        reason='当时我选了用已有记录回答你的问题。'
    else:
        reason='这条发言没有留下更具体的动机依据。'
    return reason+'我说的是「'+body+'」。',refs,{'intent':meta.get('intent'),'selection':meta.get('selection')}


def thought_reason(event):
    """Describe only causes present when the private act happened."""
    basis=event.get('motivation_basis') or {}
    focus=event.get('focus') or {}
    trigger=(focus.get('retention_basis') or {}).get('reason') or basis.get('reason')
    choice=basis.get('exploration') or {}
    if trigger=='curiosity_outweighed_competing_attention' and choice.get('eligible'):
        reason='当时我更倾向于试一试这个方向，继续原活动或休息的倾向都较弱。'
    else:
        reason={'spaced_recall_due':'当时已到了复习这段材料的时间，我试着从记忆里补全它。',
                'new_association':'前一个念头和这段经历有共同的线索，它让我联想到这里。',
                'current_purpose':'这段记忆与我还在关心的事有关。',
                'assessment_changed':'重查依据时，我发现先前的判断需要调整。',
                'changed_question_basis':'我还留着这个问题，这次回头检查了手头的依据。',
                'accessibility_renewed':'这段经历淡出注意后，又重新进入了我能想起的范围。',
                'memory_basis_changed':'这段材料在当时的记忆记录里有可追溯的变化。',
                'verified_cue_selected':'当时选中了一条已核实来源的线索，我用它试着回想原文。'}.get(trigger)
    # New analysis modules own the wording of their question and the actual
    # comparison. Preserve their epistemic status and source references.
    trace=event.get('operation_trace') or {}
    result=trace.get('result') or {}
    assessment=result.get('recall_assessment') or {}
    selected=(result.get('candidate_appraisal') or {}).get('selected') or {}
    topic=selected.get('topic')
    recorded_choice=bool(topic and selected.get('id') and selected['id']==(event.get('hypothesis') or {}).get('id'))
    if assessment.get('compared_receipts') and event.get('kind')=='private_why_revision':
        # Older activity receipts called every revision an independent observation.
        # The recorded audit can identify a reinspection of the very same trials.
        trigger='reexamined_original_comparison'
        reason='我又比较了原来的两次自测。'
        reason+=('其中一道题当时的检索方法读不到，原来的比较分不清间隔的作用。'
                 if assessment.get('reason')=='different_prompt_accessibility' else
                 '题目和检索条件有差异，原来的比较分不清间隔的作用。')
    elif recorded_choice:
        if selected.get('concern_sources'):
            reason=(reason or '')+'当时关于「'+topic+'」的这个问题牵涉到我已经在关心的对象。'
        elif selected.get('focus_sources'):
            reason=(reason or '')+'当时我正在回想的经历，也出现在「'+topic+'」这个问题的依据里。'
    if not reason and event.get('question') and event.get('hypothesis'):
        test=result.get('distinguishing_observation')
        reason='当时我在比较这个问题的几种可能。'+('我留下的检验办法是：'+test if test else event['question'])
    if not reason and event.get('activity_origin')=='internal_inference':
        quotes=[i.get('quote') for i in trace.get('inputs',()) if isinstance(i,dict) and i.get('quote')]
        if quotes:
            reason='当时检查过的依据有'+ '、'.join('「'+q+'」' for q in dict.fromkeys(quotes))+'。'
    if not reason:
        reason='那次活动确实有记录，但当初为什么选它，我没有足够的依据说明。'
    refs=[event.get('source'),*focus.get('sources',()),*focus.get('cue_sources',())]
    refs.extend(assessment.get('compared_receipts', ()))
    if recorded_choice:
        refs.extend([*selected.get('concern_sources', ()), *selected.get('focus_sources', ())])
    refs.extend(i.get('source_id') for i in trace.get('inputs',()) if isinstance(i,dict))
    review = focus.get('private_review') or {}
    namings = review.get('operator_sources', ())
    if namings:
        reason += '当时采用的用词记录有' + '、'.join('「'+item['quote']+'」' for item in namings) + '。'
        refs.extend(item['source_id'] for item in namings)
    return reason,refs,dict(trigger=trigger,appraisal=choice,result=result.get('status'))
