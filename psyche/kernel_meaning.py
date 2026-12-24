"""Sourced beliefs and open questions in the kernel's ordinary action loop.

Language labels a local assertion or realizes an already selected answer frame.
The kernel owns attribution, revision, evidence selection, observation requests,
waiting and the decision to express a changed understanding.
"""
import json
import re
import time
from psyche.concept_reference import context_of,applicable
from psyche.kernel_native_foundation import legacy_persona, ready as orientation_ready, self_description, source_revision


_QUALIFIED_CLAUSE = re.compile(
    r"并非|没有|没|未|不|讨厌|否认|怀疑|猜测|或许|可能|也许|据说|听说|传闻|如果|假如|假设|是否|能否|会不会|[?？]"
    r"|\b(?:not|never|dislike|hate|deny|doubt|might|maybe|possibly|if|whether|allegedly)\b", re.I)
_QUOTED_REPORTS = {'external','historical_external','tool_observation','contact_observation','channel_notice'}


def historical_activity_question(need):
    """These readers explicitly stop at the timestamp of this question."""
    recall = need.get('recall') or {}
    return need.get('predicate') == 'memory' and (recall.get('view') == 'internal_history'
           or recall.get('view') == 'history' and recall.get('activity') == 'hypothesis')


def _reported_gap(value, quote, source, *, context=None):
    """A matching quotation cannot authorize a new value or drop a qualification."""
    if value not in quote:
        return 'value_not_grounded_in_quote'
    world = (context or {}).get('world', '')
    clauses = [clause for clause in re.split(r'(?<=[。！？!?；;\n])', source) if quote in clause]
    for clause in clauses or [quote]:
        if clause.rstrip().endswith(('?', '？')):
            return 'question_not_a_report'
        world_mentions = (
            tuple(re.finditer(r'在(?:这[个一]|那个|该)?(?P<world>' + re.escape(world) + r')(?:里(?:面)?|中)', clause))
            if isinstance(world, str) and '假设' in world and len(world) > len('假设') else ()
        )
        for marker in _QUALIFIED_CLAUSE.finditer(clause):
            if marker.group().lower() in value.lower():
                continue
            # The world name already carries this qualification. A separate
            # supposition or condition in the same clause still needs support.
            if marker.group() == '假设' and any(
                mention.start('world') <= marker.start() < marker.end() <= mention.end('world')
                for mention in world_mentions
            ):
                continue
            return 'qualification_not_in_value'
    return None


class KernelMeaning:
    def __init__(self,kernel):
        self.k=kernel
        from psyche.expression_feedback import ExpressionFeedback
        self.expression_feedback=ExpressionFeedback(kernel)
        from psyche.method_consultation import MethodConsultation
        self.method_consultation=MethodConsultation(kernel)

    def recheck_reports(self, state, conn, session):
        for claim in state.get('assertions', []):
            if (claim.get('source_kind') not in _QUOTED_REPORTS or claim.get('status') != 'active'
                    or claim.get('mode') != 'reported' or claim.get('report_grounding_version') == 1):
                continue
            quote, value = claim.get('quote'), claim.get('value')
            row = conn.execute('SELECT text FROM kernel_inputs WHERE session_id=? AND source_id=?',
                               (session,claim.get('source_id'))).fetchone()
            source = row[0] if row else quote
            gap = 'missing_source_quote'
            if isinstance(value,str) and value and isinstance(quote,str) and quote and source and quote in source:
                gap = _reported_gap(value,quote,source,context=claim.get('context'))
            if gap:
                claim.update(mode='hypothesis',status='hypothesis',epistemic_status='unconfirmed',adoption_gap=gap)
            claim['report_grounding_version'] = 1

    def adopt(self,state,mapping,proposal,text,source_id,call_id,source_kind):
        from psyche.local_cognitive_kernel import key
        claims=state.setdefault('assertions',[])
        def clause(subject,item):
            return (subject,item.get('predicate'),item.get('value'),item.get('mode','hypothesis'),
                    json.dumps(context_of(item,state['entities'].get(subject)),sort_keys=True,ensure_ascii=False),item.get('state_scope'))
        # Co-assertions in one interpretation jointly describe the new state.
        # Their order is not a temporal correction (e.g. X and not Y).
        batch={clause(mapping.get(i.get('subject')),i) for i in proposal.get('assertions',[])
               if all(isinstance(i.get(k),str) for k in ('predicate','value','quote'))}
        experienced_at=time.time()
        if source_kind in ('external','historical_external'):
            with self.k.db._get_connection() as conn:
                event=conn.execute('SELECT timestamp FROM inbound_events WHERE event_id=?',(source_id,)).fetchone()
            if event:experienced_at=event[0]
            elif source_kind=='historical_external':experienced_at=0
        for item in proposal.get('assertions',[]):
            quote=item.get('quote');subject=mapping.get(item.get('subject'))
            if (not subject or not isinstance(quote,str) or not quote or quote not in text
                    or not isinstance(item.get('predicate'),str) or not item['predicate']
                    or not isinstance(item.get('value'),str) or not item['value']):continue
            mode=item.get('mode','hypothesis')
            # Preserve an explicit style request even when its compressed label
            # cannot be checked. Keep the speaker's actual instruction.
            if (source_kind in ('external','historical_external') and mode == 'reported'
                    and item['predicate'] == 'expression_style' and item['value'] not in quote
                    and quote.strip().startswith(('请', '希望你', '我希望你'))
                    and any(c.get('unit') == item.get('unit') and c.get('kind') == 'preference'
                            for c in proposal.get('coverage', []))):
                item = {**item, 'value':quote}
            if (source_kind in ('external','historical_external') and mode == 'reported'
                    and item['predicate'] == 'feeling' and item['value'] not in quote
                    and state['entities'].get(subject,{}).get('role') == 'interlocutor'
                    and '我' in quote and any(word in quote for word in ('难过','开心','高兴','害怕','伤心','失望','生气','紧张'))):
                item = {**item, 'value':quote}
            # A correction can invalidate a previous account without assigning a new
            # proper name. Preserve the interpretation, but don't overwrite a known
            # name using a replacement label absent from the cited words.
            context=context_of(item,state['entities'].get(subject))
            name_gap=(mode=='reported' and source_kind in ('external','historical_external')
                and item['predicate']=='name' and item.get('state_scope')=='current'
                and item['value'] not in quote and any(c['subject']==subject and c['predicate']=='name'
                    and c['status']=='active' and c['value']!=item['value']
                    and c.get('context',{})==context for c in claims))
            gap = None
            if mode == 'reported' and source_kind in _QUOTED_REPORTS:
                gap = 'replacement_name_not_grounded_in_quote' if name_gap else _reported_gap(
                    item['value'], quote, text, context=context)
                if gap:
                    mode = 'hypothesis'
            style_role=None
            if item['predicate']=='expression_style':
                # A description of our manner is feedback, not an instruction
                # to keep behaving that way. Preserve explicit preferences
                # independently of later observations of the same attribute.
                style_role='preference' if any(c.get('unit')==item.get('unit')
                    and c.get('kind') in ('preference','request') for c in proposal.get('coverage',[])) else 'feedback'
            equivalent=next((c for c in claims if c.get('source_id')==source_id and
                (c['subject'],c['predicate'],c['value'],c.get('mode'),c.get('context',{}),c.get('state_scope'),c.get('style_role'))==
                (subject,item['predicate'],item['value'],mode,context,item.get('state_scope'),style_role)),None)
            if equivalent:
                if quote!=equivalent['quote'] and quote not in equivalent.setdefault('supporting_quotes',[]):
                    equivalent['supporting_quotes'].append(quote)
                continue
            cid='assertion_'+key([source_id,subject,item['predicate'],item['value'],quote]+([context] if context else [])+([style_role] if style_role else [])+([item['state_scope']] if item.get('state_scope') else []))
            if any(c['id']==cid for c in claims):continue
            speaker=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
            attribution=speaker if source_kind in ('external','historical_external') else source_id
            successor=None
            # A participant's changed statement revises that participant's
            # earlier statement. Another source remains independent evidence.
            if mode=='reported' and item.get('state_scope')!='event':
                for old in claims:
                    if old.get('source_id')==source_id and clause(old['subject'],old) in batch:continue
                    if (old['subject'],old['predicate'],old['attribution'],old.get('context',{}),old.get('state_scope'))==(subject,item['predicate'],attribution,context,item.get('state_scope')) and old['status']=='active' and (not style_role or old.get('style_role','feedback')==style_role):
                        if old.get('experienced_at',0)>experienced_at:successor=old['id']
                        else:old.update(status='superseded',superseded_by=cid)
            claims.append({**item,'object_refs':[mapping[x] for x in item.get('object_refs',[]) if x in mapping],
                'id':cid,'subject':subject,'source_id':source_id,'call_id':call_id,'context':context,
                'attribution':attribution,'mode':mode,'status':'superseded' if successor else 'active' if mode=='reported' else 'hypothesis',
                'experienced_at':experienced_at,'superseded_by':successor,
                'epistemic_status':'reported' if source_kind in ('external','historical_external') else 'observed_text',
                'source_kind':source_kind,**({'report_grounding_version':1} if source_kind in _QUOTED_REPORTS else {}),
                **({'adoption_gap':gap,'epistemic_status':'unconfirmed'} if gap else {}),
                **({'style_role':style_role} if style_role else {})})
            if source_kind=='external' and mode=='reported' and subject==speaker and item['predicate']=='feeling':
                nid='ack_'+key([source_id,cid])
                if not any(n['id']==nid for n in state['needs']):
                    for prior in state['needs']:
                        if prior.get('mode')=='answer' and (prior['subject'],prior['predicate'])==(subject,'feeling') and prior['status']!='superseded':
                            self.k.supersede(prior,nid)
                    state['needs'].append({'id':nid,'mode':'attention','subject':subject,'predicate':'feeling',
                        'quote':quote,'source_id':source_id,'status':'open','last_selected':0,'failures':[],
                        'response_kind':'acknowledge_experience','depends_on':[]})

    def evidence(self,state,need):
        if retained := need.get('word_retention'):
            quote = retained['word']
            expectation = retained['future_understanding']['expectation_quote']
            text = '我先把“'+quote+'”这个词记下了。'
            if expectation:
                text += '它的意思还要慢慢理解。'
            return [{'source_id':need['source_id'], 'epistemic_status':'kernel_observed_state',
                     'text':text, 'quote':need['quote'],
                     'evidence_refs':[row['source_id'] for row in retained['antecedents']]}]
        if goal := need.get('learning_goal'):
            return [{'source_id':need['source_id'], 'epistemic_status':'kernel_observed_state',
                     'text':'你希望我'+goal['action']+'。我已经把这件事记为待学习的目标。'}]
        if need.get('predicate') == 'learning_progress' and need.get('subject') == state.get('self_id'):
            target = need.get('expected')
            if not isinstance(target, str) or not target.strip() or target not in need['quote']:
                return []
            for prior in reversed(state['needs']):
                goal = prior.get('learning_goal')
                if not goal:
                    continue
                labels = {state['entities'][tid]['name'] for tid in goal['topic_ids'] if tid in state['entities']}
                labels.update(goal['action'].removeprefix(verb).strip() for verb in ('学会','学习','练习'))
                if target not in labels | {goal['action']}:
                    continue
                evidence = [{'source_id':prior['source_id'], 'epistemic_status':'kernel_observed_state',
                             'text':'我记得你希望我'+goal['action']+'。这个目标还在，目前没有验证我已学会的记录。'}]
                if example := goal.get('example'):
                    evidence.append({'source_id':example['source_id'], 'epistemic_status':'kernel_observed_state',
                                     'text':'你给我的例子是：“'+example['quote']+'”'})
                return evidence
            return []
        if need['predicate']=='select_option' and need.get('mode')=='answer':
            from psyche.kernel_relational_choice import decide
            choice=decide(state,need)
            if choice['status'] not in ('selected','selected_composition','selected_experiential'):return []
            names=lambda ref:state['entities'][ref]['name']
            if choice['status'] in ('selected_composition','selected_experiential'):
                return [{'source_id':'kernel:'+need['id'],
                    'text':' + '.join(names(r) for r in choice['resources'])+' / '+names(choice['beneficiary'])+' / '+' + '.join(names(g) for g in choice['criteria']),
                    'epistemic_status':'kernel_observed_state','evidence_refs':choice['claim_ids'],'decision':choice}]
            return [{'source_id':'kernel:'+need['id'],'text':names(choice['selected'])+' / '+names(choice['beneficiary'])+' / '+names(choice['criterion']),
                     'epistemic_status':'kernel_observed_state','evidence_refs':choice['claim_ids'],'decision':choice}]
        if need.get('memory_members'):
            evidence=self.evidence(state,{k:v for k,v in need.items() if k!='memory_members'})
            for other in state['needs']:
                if other['id'] in need['memory_members']:evidence+=self.evidence(state,other)
            return list({(e['source_id'],e.get('claim_id'),e['text']):e for e in evidence}.values())
        if need.get('communication_adjustment'):return self.expression_feedback.evidence(need)
        if need.get('method_consultation',{}).get('selected'):return self.method_consultation.evidence(need)
        if self.k.self_observation.applies(state,need):
            return self.k.self_observation.evidence(state,need)
        if need['predicate'] in ('activity','current_activity') and need['subject']==state.get('self_id'):
            return self.k.recall.activity(state,need)
        if need['predicate']=='interaction' and not need.get('internal'):
            return self.k.recall.interaction(need)
        if need['predicate']=='memory' and not need.get('internal'):
            recall = need.get('recall') or {}
            if recall.get('view')=='internal_history':
                return self.k.recall.evidence(need) if need['subject']==state.get('self_id') else []
            if recall.get('view') == 'history' and recall.get('activity') == 'hypothesis':
                if state['entities'].get(need['subject'], {}).get('role') != 'interlocutor':
                    return []
                from psyche.kernel_proposition_query import PropositionQuery
                from psyche.kernel_recall import input_receipt
                with self.k.db._get_connection() as conn:
                    receipt = input_receipt(conn, need['source_id'])
                return (PropositionQuery(self.k, receipt['session_id'], state, need).reported_hypotheses()
                        if receipt else [])
            from psyche.kernel_current_understanding import object_evidence
            if need.get('mode') == 'answer' and need.get('source_id'):
                with self.k.db._get_connection() as conn:
                    current = conn.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',
                                           (need['source_id'],)).fetchone()
                if current:
                    from psyche.question_recall import question_evidence
                    recalled = question_evidence(self.k, current[0], need['source_id'], state, need,
                        include_after_source=bool(need.get('allow_later_source_recheck')))
                    if recalled:
                        return recalled
            current=object_evidence(self.k,state,need)
            if current is not None:return current
            return self.k.recall.evidence(need)
        context=context_of(need,state['entities'].get(need['subject']))
        rows=[c for c in state.get('assertions',[]) if c['status']=='active'
              and c['subject']==need['subject'] and c['predicate']==need['predicate'] and applicable(c.get('context',{}),context)]
        evidence=[{'source_id':c['source_id'],'claim_id':c['id'],'text':c['value'],
                 'quote':c['quote'],'epistemic_status':c['epistemic_status'],'context':c.get('context',{})} for c in rows]
        evidence.extend(self.k.referents.recalled_facts(state,need['subject'],need['predicate'],context=context))
        if need.get('source_id'):
            with self.k.db._get_connection() as c:
                origin=c.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',(need['source_id'],)).fetchone()
            if origin:
                home=self.k.continuity.home(origin[0])
                if home!=origin[0]:
                    evidence.extend(self.k.referents.recalled_facts(self.k.state(home),need['subject'],need['predicate'],context=context))
        evidence=list({(e['source_id'],e.get('claim_id'),e['text']):e for e in evidence}.values())
        # Formal dialogue and quiet review share role-checked source recall.
        if need.get('mode') == 'answer' and need.get('source_id'):
            with self.k.db._get_connection() as conn:
                current = conn.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',
                                       (need['source_id'],)).fetchone()
            if current:
                from psyche.question_recall import question_evidence
                evidence.extend(question_evidence(self.k, current[0], need['source_id'], state, need,
                    include_after_source=bool(need.get('allow_later_source_recheck'))))
        from psyche.kernel_relation_query import witnesses
        for relation in witnesses(state,need['subject'],need['predicate'],context=context,
                                  role=need.get('relation_role','subject'),exclude_source=need.get('source_id')):
            value=relation['other']
            if isinstance(value,str):
                label=state['entities'].get(value,{}).get('name',value)
                incoming=relation['matched_role']=='object'
                own_interest = (need['predicate']=='interested_in' and relation['subject']==state.get('self_id')
                                and not incoming)
                evidence.append({'source_id':relation['source_id'],'text':relation['quote'] if incoming else label,
                    'quote':relation['quote'],'roles':relation['roles'],'matched_role':relation['matched_role'],
                    **({'source_kind': 'native_foundation', 'evidence_basis': 'configured_baseline'}
                       if relation.get('mode') == 'configured' else {}),
                    'epistemic_status':'kernel_self_interest' if own_interest
                        else 'configured_baseline' if relation.get('mode')=='configured'
                        else 'source_grounded_recall' if incoming and relation.get('source')!='personality_card'
                        else 'reported'})
        if need['predicate']=='interested_in' and need['subject']==state.get('self_id'):
            with self.k.db._get_connection() as c:row=c.execute('SELECT session_id,created_at FROM kernel_inputs WHERE source_id=?',(need['source_id'],)).fetchone()
            own=self.k.state(self.k.continuity.home(row[0])) if row else state
            inquiries={n['id']:n for n in own['needs'] if n.get('mode')=='inquiry' and n.get('wait_reason')!='interest_no_longer_supported'}
            for episode in sorted(own.get('primary',{}).get('episodes',{}).values(),key=lambda e:e.get('created_at',0),reverse=True):
                if row and episode.get('created_at',0)>row['created_at']:continue
                inquiry=inquiries.get(episode.get('need_id'));receipt=episode.get('tool_action_id')
                if not inquiry or not receipt:continue
                with self.k.db._get_connection() as c:action=c.execute('SELECT status FROM actions WHERE action_id=?',(receipt,)).fetchone()
                if not action or action[0]!='success':continue
                topic=own['entities'][inquiry['topic']]['name']
                evidence.append({'source_id':receipt,'text':'我最近实际投入了对“'+topic+'”的探索。这是当前在推进的关注，不能直接说成永久的喜好。',
                    'epistemic_status':'kernel_observed_action','performed_by':'self','actual_operation':'explore_interest'})
                break
        for nid in need.get('observation_needs',[]):
            observation=next((n for n in state['needs'] if n['id']==nid),None)
            if not observation:continue
            value=state['observations'].get(self.k.slot(observation['subject'],'content'))
            if not value or not value['complete']:continue
            text=self.observation_material(state,need,value['value'])
            if text:evidence.append({'source_id':value['receipt_id'],'text':text,'quote':text,'epistemic_status':'observed_text'})
        # Keep a contrary recollection even when many newer sources repeat one
        # answer. Truncating solely by recency would turn disagreement into fact.
        selected=evidence[-5:];values={e['text'] for e in selected}
        for item in reversed(evidence[:-5]):
            if item['text'] not in values:
                selected.append(item);values.add(item['text'])
        return selected

    def frame(self,state,need, *, intent_only=False):
        evidence=self.evidence(state,need)
        entity=state['entities'].get(need['subject'],{})
        if need.get('domain')=='embodied_experience' and entity.get('role')=='self':
            evidence=[{'source_id':'runtime:embodiment','text':'当前通过文字和软件工具交互，没有现实身体和相应身体执行器，不能亲身完成这类现实动作。',
                'epistemic_status':'runtime_capability'}]
        if need['predicate'] in ('presence','greeting') and entity.get('role')=='self':
            evidence=[{'source_id':'runtime:current','text':'此刻正在处理这条消息，可以继续交流。','epistemic_status':'runtime_capability'}]
        if (need['predicate']=='response_capability' and entity.get('role')=='self'
                and need.get('domain')!='embodied_experience'):
            evidence=[{'source_id':'runtime:response','text':'我能在这里用文字回应。具体问题要看我掌握了哪些信息。',
                'epistemic_status':'runtime_capability'}]
        conversation=need['predicate']=='conversation' and entity.get('role')=='self' and not need.get('internal')
        if conversation:
            evidence=[{'source_id':need['source_id'],'text':'对方邀请此刻交谈。可以自然接话；尚未指定话题时可询问对方想聊什么。','quote':need['quote'],'epistemic_status':'current_conversation_request'}]
        kind=need.get('response_kind')
        if kind=='initiate_contact':evidence=need['contact_evidence']
        if kind=='share_learning':evidence=need['share_evidence']
        if kind=='relational_expression':evidence=need['relationship_evidence']
        if kind=='share_work':evidence=need['work_evidence']
        members=[n for n in state['needs'] if n['id'] in need.get('conversation_members',[])]
        if need['predicate']=='interaction' and not need.get('internal') and not (need.get('recall') or {}).get('participant'):
            kind='clarify_request'
            need['clarification_reason']='所问的谈话对象'
        if kind=='continue_conversation' or kind=='acknowledge_experience' and need.get('claim_ids'):
            claim_ids=set(need.get('claim_ids',[]))
            for member in members:claim_ids.update(member.get('claim_ids',[]))
            evidence=[{'source_id':a['source_id'],'claim_id':a['id'],'state_scope':a.get('state_scope'),
                'text':a['value'] if a['status']=='active' else '对方此前说过：'+a['quote'],
                'quote':a['quote'],'epistemic_status':a['epistemic_status'] if a['status']=='active' else 'recorded_interlocutor_message'}
                for a in state.get('assertions',[]) if a['id'] in claim_ids and a['status'] in ('active','superseded')]
            if need.get('topic_ids') and not evidence:
                evidence.append({'source_id':need['source_id'],'text':need['quote'],'quote':need['quote'],
                    'epistemic_status':'current_conversation_topic'})
            for member in members:
                if member.get('response_kind')=='acknowledge_withdrawal' and member['source_id'] in state.get('encounter_closures_applied',{}):
                    evidence.append({'source_id':'closure:'+member['source_id'],
                        'text':'此前请求结束的议题已经放下，不再追问该议题；这不表示结束后来继续的交流。',
                        'epistemic_status':'kernel_observed_action','performed_by':'self',
                        'actual_operation':'close_prior_topic','evidence_refs':[member['source_id']]})
        if kind in ('clarify_request','explain_action_gap'):
            evidence=[{'source_id':need['source_id'],'text':need['quote'],'epistemic_status':'request_not_completed'},
                {'source_id':'kernel:'+need['id'],'text':('请求缺少明确的信息：'+str(need.get('clarification_reason','对象或条件')))
                    if kind=='clarify_request' else '当前没有完成请求所需的可执行操作或完整观察，尚未完成。',
                    'epistemic_status':'kernel_observed_gap'}]
        if kind=='acknowledge_withdrawal':
            evidence=[{'source_id':need['source_id'],'text':need['quote'],'epistemic_status':'requested_topic_closure'},
                {'source_id':'kernel:'+need['id'],'text':'当前议题已结束；原先经历仍保留，不继续追问。','epistemic_status':'kernel_observed_action'}]
        values={e.get('matched_value',e['text']) for e in evidence
                if e.get('epistemic_status')!='source_grounded_counterevidence'}
        own=state['entities'].get(state.get('self_id'),{}).get('name')
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        style_claims=[a for a in state.get('assertions',[]) if a['status']=='active' and a['predicate']=='expression_style'
            and (a['subject']==person or a['subject']==state.get('self_id') and a.get('attribution')==person)]
        styles=[a['value'] for a in style_claims if a.get('style_role')=='preference']
        style_feedback=[{'text':a['value'],'quote':a['quote'],'source_id':a['source_id']}
            for a in style_claims if a.get('style_role','feedback')=='feedback']
        relationships=[r['label'] for r in self.k.social.active(state,'relationship')
            if r['subject']==state.get('self_id') and r.get('value')==person and r.get('label')]
        context=self.k.recall.context(need) if not need.get('internal') else []
        # A joined encounter retains the preceding speakers/objects of each
        # clause, not only the last message's context. This is dialogue memory,
        # not permission to repeat every old document recalled alongside it.
        for member in members:
            context.extend(e for e in self.k.recall.context(member) if e.get('epistemic_status')=='recorded_interlocutor_message')
        context=list({(e['source_id'],e.get('text')):e for e in context}.values())
        for concern in state.get('ongoing_attention',{}).values():
            for nid,item in concern.get('associations',{}).items():
                if nid not in need.get('association_refs',[]):continue
                context.append({'source_id':nid,'text':'我把这些已有线索联系起来：'+'—'.join(item['thought']['path'])+'。这只是联想，不证明因果关系。',
                    'epistemic_status':'kernel_association','evidence_refs':item['evidence_refs']})
        if not need.get('internal'):
            with self.k.db._get_connection() as c:
                current=c.execute('SELECT event_id,content,timestamp,raw_data_json FROM inbound_events WHERE event_id=?',
                                  (need['source_id'],)).fetchone()
            if current:context.append({**self.k.recall.incoming(current),'context_role':'whole_current_experience'})
        references=set(need.get('topic_ids',[]))
        cited=' '.join(a['value'] for a in state.get('assertions',[]) if a.get('source_id')==need['source_id'] and a.get('status')=='active')
        references.update(e['id'] for e in state['entities'].values() if e.get('kind')=='person' and not e.get('role')
            and (e.get('source_id')==need['source_id'] or e.get('name') and e['name'] in cited))
        for topic in sorted(references)[:2]:
            person_topic=state['entities'].get(topic,{})
            if person_topic.get('kind')=='person':
                context.extend(self.k.recall.interaction({**need,'recall':{'terms':[],'participant':person_topic['name']}})[-4:])
        if entity.get('kind')=='concept':
            with self.k.db._get_connection() as c:
                binding=c.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',(need['source_id'],)).fetchone()
            if binding:context.extend(self.k.continuity.learned_context(binding[0],need['subject']))
        biography_requested=any(n.get('subject')==state.get('self_id') and n.get('predicate') in
            ('identity','self_description','self_concept','appearance','personality') for n in [need,*members])
        persona = legacy_persona(state)
        native_identity = self_description(state) if biography_requested else None
        if native_identity:
            context.append({'source_id':native_identity['source_id'], 'text':native_identity['value'],
                            'epistemic_status':'configured_self_description'})
        if persona and (biography_requested or need.get('subject')==state.get('self_id')):
            description=persona.get('card',{}).get('self_concept','')
            if not biography_requested:
                from psyche.cognitive_context import select_records
                clauses=re.findall(r'[^。！？!?\n]+[。！？!?]?',description)
                relevant=select_records(clauses,need.get('quote',''),max_items=2,max_bytes=1500,
                                        recent_fallback=False) if not evidence and kind in (None,'answer_from_evidence') and need.get('predicate') not in ('request','conversation') else []
                description=''.join(relevant)
        else:description=''
        if description:
            context.append({'source_id':'personality:'+persona['digest'],
                'text':description[:1500],
                'epistemic_status':'configured_self_description'})
        question=(need['question_context']+'\n当前补充：'+need['quote']) if need.get('question_context') else need['quote']
        if kind=='relational_expression':question='把重新形成的理解与对方交流；依据是以下实际经历，变化的原因尚不确定。'
        if kind=='share_work':question='分享自己已经写好并核对的文字，保留创作与真实经历的区别。'
        if kind=='initiate_contact':question=need['contact_question']
        if members:question='\n'.join(n['quote'] for n in state['needs'] if n['id'] in {need['id'],*need['conversation_members']})
        if need.get('communication_adjustment'):
            evidence=self.expression_feedback.evidence(need)
            context=[];values={e['text'] for e in evidence}
            kind='repair_conversation'
            question=need['quote']
        elif need.get('method_consultation',{}).get('selected'):
            evidence=self.method_consultation.evidence(need)
            context=[];values={e['text'] for e in evidence};kind='offer_considered_method'
        frame={'question':question,'subject':entity.get('name',entity.get('path','')),
            'resolved_question':question if need.get('question_context') else None,
            'attribute':need['predicate'],'stance':'clarification' if kind=='clarify_request' else 'capability_gap' if kind=='explain_action_gap'
                else 'supported' if kind in ('offer_considered_method','repair_conversation','continue_conversation','acknowledge_experience','acknowledge_withdrawal','share_learning','initiate_contact','relational_expression','share_work') or evidence and all(e.get('epistemic_status')=='kernel_observed_state' for e in evidence) else 'conflict' if len(values)>1 and need['predicate'] not in ('interested_in','finding','memory','interaction','activity','current_activity') else 'supported' if values else 'unknown',
            'evidence':evidence,'identity':own,'intent':'accept_conversation' if conversation else kind or 'answer_from_evidence',
            'context':context,'knowledge_scope':'Evidence is a partial selection, not an inventory of all memory. It does not establish reading an original work, exhausting sources, or absence of other knowledge.',
            'relationship_to_interlocutor':relationships,
            'emotional_style':persona.get('card',{}).get('emotional_style',''),
            'expression_preferences':styles[-2:],
            'expression_feedback':style_feedback[-2:],
            'closed_topics':list(state.get('dialogue_closures',{}).values())[-3:],
            'prior_material':need.get('prior_material') if kind in ('continue_conversation','share_learning') else None,
            'continuity':'revise_previous_answer' if need.get('autonomous_revision') else 'answer_current_question'}
        if kind=='initiate_contact':
            frame.update(recipient_name=state['entities'].get(person,{}).get('name'),contact_origin=need['origin'],
                         continuity='initiate_contact_with_named_recipient')
        if kind=='clarify_request' and need.get('selected_question'):
            frame['selected_question']=need['selected_question']
        if kind=='clarify_request' and need.get('predicate')=='interpretation_check':
            encounters=state.get('perspective_encounters',{})
            episode=encounters.get(need.get('perspective_episode')) or next(
                (e for e in encounters.values() if e.get('question_id')==need.get('id')),{})
            if episode.get('decision')=='verify' and episode.get('question_id')==need['id']:
                frame['selected_question']=episode['question']
                frame['question_sources']=list(dict.fromkeys([*episode.get('cues',[episode['cue']]),*(s for link in
                    episode['appraisal']['evidence'] for s in (link['cue'],link['disclosure']))]))
        frame['revisiting_interest']=need['predicate']=='interested_in' and any(n.get('predicate')=='interested_in'
            and n['id']!=need.get('id') and n.get('expression_receipt') for n in state['needs'])
        if (frame['stance']=='unknown' and frame['intent']=='answer_from_evidence'
                and need.get('mode')=='answer' and not entity.get('role') and need.get('source_id')):
            from psyche.conversation_recollection import possible_referents
            candidates=possible_referents(self.k,need,entity.get('name'))
            if candidates:
                labels='、'.join('「'+c['label']+'」' for c in candidates)
                frame.update(intent='clarify_request',stance='clarification',
                             selected_question=('你说的是'+labels+'吗？' if len(candidates)==1 else
                                                '我想到'+labels+'。你指的是其中哪一个，还是别的？'),
                             question_sources=list(dict.fromkeys(ref for c in candidates
                                                   for ref in c.get('evidence_refs',[c['source_id']]))),
                             recall_candidates=candidates)
        if intent_only:
            return frame
        planned=self.k.expression.plan(state,need,frame)
        planned['persona_digest']=source_revision(state)
        planned['grounded_self_receipts']=sorted({e['source_id'] for e in context if e.get('performed_by')=='self'})
        selected=need.get('expression_frame')
        # Independent reading may continue while wording is in flight. Its
        # changing appraisal belongs to a later thought, not a silent rewrite
        # of the meaning currently being realized/read back.
        if (selected and need.get('phase') in ('realize','interpret_expression','ready_to_express')
                # A cached decision may keep its style while wording is in flight, but it
                # cannot continue to authorize biographical content withdrawn by the kernel.
                and {m['id'] for m in selected.get('speech_meanings',[]) if m['kind']=='self_description'}
                    == {m['id'] for m in planned.get('speech_meanings',[]) if m['kind']=='self_description'}
                and self.signature(selected)==self.signature(planned)
                and selected.get('language_task',{}).get('expression',{}).get('voice_example')==planned.get('language_task',{}).get('expression',{}).get('voice_example')
                and selected.get('language_task',{}).get('expression',{}).get('voice_direction')==planned.get('language_task',{}).get('expression',{}).get('voice_direction')
                and selected.get('language_task',{}).get('expression',{}).get('voice_lexicon')==planned.get('language_task',{}).get('expression',{}).get('voice_lexicon')
                and selected.get('language_task',{}).get('expression',{}).get('recipient_form')==planned.get('language_task',{}).get('expression',{}).get('recipient_form')
                and selected.get('language_task',{}).get('reference_basis')==planned.get('language_task',{}).get('reference_basis')
                and all(selected.get(k)==planned.get(k) for k in ('question','intent','identity','persona_digest','grounded_self_receipts','relationship_to_interlocutor','closed_topics','background_only_meanings','selection_version'))):
            return {**selected,**({'previous_meaning_mismatch':need['expression_mismatch'],
                'rejected_candidates':[{'text':x['text'],'reason':x['reason']} for x in need.get('unadopted_expressions',[]) if x.get('text')][-3:]}
                if need.get('expression_mismatch') else {})}
        return planned

    @staticmethod
    def signature(frame):
        from psyche.local_cognitive_kernel import key
        material=[frame['stance'],frame['evidence']]
        if frame.get('resolved_question'):material.append(frame['resolved_question'])
        return key(material)

    @staticmethod
    def proposition_frame_selected(frame):
        return frame.get('answer_reader')=='scoped_proposition' or any(
            meaning.get('id','').startswith('grounded_answer:') for meaning in frame.get('speech_meanings', ()))

    @staticmethod
    def answer_signature(frame):
        """Compare sourced meanings independently of how recall reached them."""
        from psyche.local_cognitive_kernel import key
        basis = set()
        for item in frame['evidence']:
            evidence = {k: v for k, v in item.items() if k not in ('recall_path', 'indirect_candidates')}
            if isinstance(evidence.get('evidence_refs'), list):
                evidence['evidence_refs'] = sorted(set(evidence['evidence_refs']))
            basis.add(key(evidence))
        content = [m['text'] for m in frame['speech_meanings']] if KernelMeaning.proposition_frame_selected(frame) else None
        return key([frame['stance'], frame.get('intent'), sorted(basis), frame.get('resolved_question'),
                    frame.get('selected_question'), sorted(set(frame.get('question_sources', ()))), content])

    @staticmethod
    def language_signature(frame):
        """Wording context can change without creating a new answered fact."""
        from psyche.local_cognitive_kernel import key
        evidence=KernelMeaning.signature(frame)
        return key([evidence,frame['language_task']['basis_id']]) if frame.get('language_task') else evidence

    def reconcile(self,session):
        k=self.k;state=k.state(session);changed=[];reviews=[]
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        for need in state['needs']:
            if need['status']=='superseded':continue
            if need.get('mode')!='answer' or need['predicate'] in ('name','identity','relationship'):continue
            if need.get('wait_reason')=='situated_choice_pending':
                from psyche.kernel_relational_choice import decide
                if decide(state,need).get('status')=='selected_experiential':
                    need.update(status='open',phase='consider',wait_reason=None)
                    changed.append(need['id'])
                continue
            # A completed question about current interests is an encounter,
            # not a subscription to repeat its answer after every new read.
            if need['predicate']=='interested_in' and need.get('answered_signature'):continue
            if need.get('answered_signature') and historical_activity_question(need):
                continue
            if need.get('answered_signature') and (k.self_observation.applies(state,need) or
                    need['subject']==state.get('self_id') and need['predicate'] in ('activity','current_activity')):continue
            # A conversational turn or clarification is a situated speech act,
            # not a standing factual answer to revise whenever a claim changes.
            if need.get('response_kind') in ('repair_conversation','continue_conversation','clarify_request','explain_action_gap','acknowledge_withdrawal','acknowledge_learning_goal','share_learning','relational_expression','share_work'):continue
            if need.get('phase') in ('await_receipt','await_delivery'):continue
            if not need.get('answered_signature') and need.get('wait_reason') not in ('observations_pending','persona_orientation'):
                continue
            previous=need.get('expression_frame') or {}
            frame=None
            if self.proposition_frame_selected(previous):
                if (previous.get('situated') or previous.get('intent')=='clarify_request' or
                        any(e.get('retrieval')=='prompted_association' for e in previous.get('evidence', ()))):
                    continue
                from psyche.kernel_proposition_query import proposition_frame
                frame=proposition_frame(k,session,state,need)
            frame=frame or self.frame(state,need)
            signature=self.answer_signature(frame)
            answered=need.get('answered_basis_signature')
            if 'evidence' in previous and 'stance' in previous and self.signature(previous)==need.get('answered_signature'):
                answered=self.answer_signature(previous)
            answered=answered or need.get('answered_signature')
            resumed=need.get('wait_reason')=='expression_preference' and k.social.preference(state,person) not in ('silence','ask_first')
            if answered and signature!=answered and (signature!=need.get('considered_basis_signature') or resumed):
                need.update(status='open',phase='consider',wait_reason=None,autonomous_revision=True,
                            considered_basis_signature=signature)
                need.pop('draft',None);need.pop('draft_signature',None)
                changed.append(need['id'])
                reviews.append({'need_id':need['id'], 'prior_basis':answered, 'current_basis':signature,
                                'source_refs':sorted({e['source_id'] for e in frame['evidence']})})
            elif need.get('wait_reason')=='observations_pending':
                pending=[n for n in state['needs'] if n.get('parent_need')==need['id'] and n['status']=='open']
                if not pending:
                    need.update(status='open',phase='consider',wait_reason=None);changed.append(need['id'])
            elif need.get('wait_reason')=='persona_orientation' and any(r['subject']==state.get('self_id')
                    and r['value'] in ('understanding','connection') for r in k.social.active(state,'values')):
                need.update(status='open',phase='consider',wait_reason=None);changed.append(need['id'])
        if changed:k.save(session,state,'meaning_reconsidered',{'needs':changed,'owner':'kernel',
            'activity_origin':'internal_evidence_review','expression_selected':False,'reviews':reviews})

    def request_observations(self,state,need):
        from psyche.local_cognitive_kernel import key
        formed=[]
        for entity in list(state['entities'].values()):
            if entity.get('kind') not in ('file','web') or need['subject'] not in entity.get('topics',[]):continue
            nid='question_read_'+key([need['id'],entity['id']])
            if any(n['id']==nid for n in state['needs']):continue
            state['needs'].append({'id':nid,'subject':entity['id'],'predicate':'content','mode':'observe',
                'expected':None,'quote':need['quote'],'source_id':need['source_id'],'status':'open',
                'last_selected':0,'failures':[],'parent_need':need['id'],'depends_on':[]})
            formed.append(nid)
        return formed

    def can_observe(self,state,need):
        observed={n['subject'] for n in state['needs'] if n.get('parent_need')==need['id']}
        return any(e.get('kind') in ('file','web') and need['subject'] in e.get('topics',[])
                   and e['id'] not in observed for e in state['entities'].values())

    @staticmethod
    def observation_material(state,need,text):
        name=state['entities'].get(need['subject'],{}).get('name','')
        parts=[s for s in re.split(r'(?<=[。！？!?])|[\r\n]+',text) if s.strip()]
        matches=[s for s in parts if name and name.casefold() in s.casefold()]
        return '\n'.join((matches or parts)[:3])[:600]

    def advance(self,session,state,need):
        k=self.k
        if need.get('predicate')=='memory' and not need.get('internal') and not need.get('memory_members'):
            members=[n for n in state['needs'] if n['id']!=need['id'] and n.get('predicate')=='memory'
                     and n.get('source_id')==need.get('source_id') and n.get('quote')==need.get('quote')
                     and n.get('status')=='open']
            if members:
                need['memory_members']=[n['id'] for n in members]
                for member in members:member.update(status='waiting',phase='coalesced',conversation_leader=need['id'])
                k.save(session,state,'memory_question_joined',{'leader':need['id'],'members':need['memory_members'],'model_calls':0})
        if not need.get('internal') and not need.get('affective_basis') and orientation_ready(state):
            from psyche.kernel_encounter_affect import appraise
            claims=[c for c in state.get('assertions',[]) if c['source_id']==need.get('source_id') and c['status']=='active']
            affect=appraise(k,state,need,claims)
            if affect:
                k.save(session,state,'expression_affect_situated',{'need_id':need['id'],'affect':affect,'model_calls':0})
        if self.expression_feedback.reconcile(session,state,need):
            return {'handled':True,'action':'integrate_expression_feedback','model_calls':0}
        if need.get('response_kind')=='continue_conversation' and not need.get('internal') and not need.get('topic_ids'):
            merged=[]
            for other in state['needs']:
                if (other['id']!=need['id'] and other.get('response_kind')=='continue_conversation'
                        and other.get('subject')==need.get('subject') and not other.get('internal')
                        and other['status']=='open' and not other.get('expression_receipt')
                        and not other.get('autonomous_revision') and not other.get('topic_ids')):
                    other.update(status='waiting',phase='coalesced',conversation_leader=need['id'])
                    merged.append(other['id'])
            if merged:
                need['conversation_members']=list(dict.fromkeys(need.get('conversation_members',[])+merged))
                k.save(session,state,'conversation_turn_joined',{'leader':need['id'],'members':merged})
        frame=self.frame(state,need)
        if need['predicate']=='select_option' and need.get('mode')=='answer':
            from psyche.kernel_relational_choice import decide
            choice=decide(state,need)
            if choice!=need.get('choice_decision'):
                need['choice_decision']=choice
                if need.get('execute_choice') and need.get('experiential') and choice.get('status')!='selected_experiential':
                    need.update(status='waiting',wait_reason='situated_choice_pending')
                k.save(session,state,'relational_choice_evaluated',{'need_id':need['id'],**choice,'model_calls':0})
                return {'handled':True,'action':'evaluate_relational_choice','decision':choice,'model_calls':0}
            if choice.get('status')=='selected_experiential' and need.get('execute_choice'):
                from psyche.kernel_experiential_choice import execute
                return execute(k,session,need['id'],choice)
            if need.get('execute_choice') and need.get('experiential'):
                return {'handled':False,'reason':choice['status'],'model_calls':0}
            if need.get('internal') and need.get('plan_family'):
                supported=choice.get('status') in ('selected','selected_composition','selected_experiential')
                need.update(status='satisfied' if supported else 'waiting',phase='considered',
                            wait_reason=None if supported else 'situated_choice_pending')
                k.save(session,state,'situated_means_considered',{'need_id':need['id'],'decision':choice,
                       'expression_selected':False,'action_executed':False})
                return {'handled':True,'action':'retain_situated_means','decision':choice,'model_calls':0}
            consultation=None
        else:consultation=self.method_consultation.prepare(session,state,need,frame)
        if consultation:return consultation
        signature=self.language_signature(frame)
        if (need.get('phase')=='interpret_expression' and need.get('realization_call')
                and need.get('realization_contract')!=k.symbolizer.realization_contract):
            with k.db._get_connection() as c:
                recorded=c.execute("SELECT 1 FROM local_symbolization_calls WHERE call_id=? AND purpose='realize_kernel_expression'",
                    (need['realization_call'],)).fetchone()
            if recorded:
                # A wording contract changed while this draft was still being
                # checked. Keep the old proposal in history, then realize the
                # same kernel selection under the current contract once.
                need.setdefault('unadopted_expressions',[]).append({'text':need.get('draft'),
                    'call_id':need['realization_call'],'reason':['wording_contract_changed_before_adoption']})
                need.pop('draft_signature',None);need.pop('expression_review_error',None)
                need.pop('reviewed_expression',None);need.update(phase='realize',retry_after=0)
                k.save(session,state,'unreviewed_wording_contract_changed',{'need_id':need['id'],'old_call':need['realization_call']})
        if need.get('response_kind')=='share_learning':
            sources={e['source_id'] for e in need.get('share_evidence',[])}
            if not any(m['kind'] in ('sourced_content','observation','self_action','self_knowledge') and m['source_id'] in sources for m in frame['speech_meanings']):
                need.update(status='satisfied',phase='retained_without_repetition')
                k.save(session,state,'expression_not_repeated',{'need_id':need['id'],'reason':'selected_content_already_communicated',
                    'memory_retained':True,'model_calls':0})
                return {'handled':True,'action':'retain_without_repetition','model_calls':0}
        literal=k.expression.literal(frame)
        from psyche.local_cognitive_kernel import key
        if literal and (need.get('draft')!=literal['text'] or need.get('draft_signature')!=signature
                or need.get('reviewed_expression')!=k.expression.review_token(literal['text'],frame)):
            if need.get('draft'):
                need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],'reason':['complete_kernel_meaning_available']})
            need.update(draft=literal['text'],draft_signature=signature,expression_frame=frame,
                expression_version=signature,evidence_refs=literal['evidence_refs'],expression_interpretation=literal['projection'],
                reviewed_expression=k.expression.review_token(literal['text'],frame),
                phase='ready_to_express',retry_after=0,realization_method='literal_kernel_meanings')
            k.save(session,state,'kernel_meanings_realized',{'need_id':need['id'],'text':need['draft'],
                'method':'literal_kernel_meanings','model_calls':0,'meaning_ids':[
                    p['claims'][0]['meaning_id'] for p in literal['projection']['segments']]})
            return {'handled':True,'action':'realize_kernel_meanings','model_calls':0}
        if need.get('reviewed_expression')!=k.expression.review_token(need.get('draft'),frame):
            retained=k.expression.previous_supported(need,frame)
            if retained:
                refs={c['meaning_id'] for part in retained['projection']['segments'] for c in part['claims']}
                need.update(draft=retained['text'],draft_signature=signature,expression_version=signature,
                    expression_frame=frame,expression_interpretation=retained['projection'],
                    evidence_refs=list(dict.fromkeys(m['source_id'] for m in frame['speech_meanings'] if m['id'] in refs)),
                    reviewed_expression=k.expression.review_token(retained['text'],frame),
                    expression_review_call=retained['call_id'],phase='ready_to_express',retry_after=0)
                need.pop('expression_mismatch',None)
                k.save(session,state,'prior_supported_expression_recovered',{'need_id':need['id'],
                    'text':retained['text'],'readback_call_id':retained['call_id'],'owner':'kernel','model_calls':0})
                return {'handled':True,'action':'recover_supported_expression','model_calls':0}
        if need.get('response_kind')=='acknowledge_experience':
            own=state.get('self_id')
            orientation=any(r['subject']==own and r['value'] in ('connection','understanding') for r in k.social.active(state,'values'))
            if not orientation:
                need.update(status='waiting',phase='orientation_wait',wait_reason='persona_orientation')
                k.save(session,state,'affective_response_wait',{'need_id':need['id']})
                return {'handled':True,'action':'wait_for_orientation','model_calls':0}
        if frame['stance']=='unknown':
            formed=self.request_observations(state,need)
            if formed:
                need.update(status='waiting',wait_reason='observations_pending')
                k.save(session,state,'question_observation_selected',{'need_id':need['id'],'formed_needs':formed})
                return {'handled':True,'action':'seek_question_evidence','formed_needs':formed,'model_calls':0}
        if need.get('autonomous_revision'):
            person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
            if k.social.preference(state,person) in ('silence','ask_first'):
                need.update(status='waiting',wait_reason='expression_preference')
                k.save(session,state,'meaning_expression_wait',{'need_id':need['id']})
                return {'handled':True,'action':'wait_for_preference','model_calls':0}
        if need.get('draft_signature')!=signature:
            # Persist selection before the small language operation. A restart
            # retains the question and never turns a draft into a sent message.
            if need.get('phase')!='realize' or need.get('expression_version')!=signature or need.get('expression_frame')!=frame:
                need.update(expression_frame=frame,expression_version=signature,phase='realize')
                k.save(session,state,'meaning_expression_selected',{'need_id':need['id'],'frame':frame,'owner':'kernel'})
            result=k.symbolizer.realize(session,need['source_id'],frame,
                source_kind='background' if need.get('autonomous_revision') or need.get('internal') else 'external')
            state=k.state(session);need=next(n for n in state['needs'] if n['id']==need['id'])
            if result['status']=='language_pending':
                return {'handled':True,'action':'await_expression_language',**result}
            if result['status']!='interpreted':
                need.update(retry_after=time.time()+min(60,2**min(need.get('language_attempts',0)+1,6)),
                    language_attempts=need.get('language_attempts',0)+1,language_error=result.get('error',result['status']))
                k.save(session,state,'meaning_language_deferred',{'need_id':need['id'],'status':result['status']})
                return {'handled':True,'action':'meaning_language_deferred',**result}
            need.update(draft=result['proposal']['text'],draft_signature=signature,
                        realization_call=result['call_id'],
                        realization_contract=k.symbolizer.realization_contract,
                        evidence_refs=result['proposal']['evidence_ids'],retry_after=0,language_attempts=0,phase='interpret_expression')
            need.pop('language_error',None)
            k.save(session,state,'meaning_expression_realized',{'need_id':need['id'],'call_id':result['call_id']})
            return {'handled':True,'action':'realize_meaning','call_id':result['call_id'],'model_calls':1}
        review=k.expression.review(session,state,need,frame)
        if review:return review
        if need.get('predicate')=='interpretation_check' and frame.get('selected_question'):
            need['motivation']='understanding'
        need.update(motivation=need.get('motivation') or ('revised_understanding' if need.get('autonomous_revision') else 'requested_answer'),
                    answered_signature=self.signature(frame),answered_basis_signature=self.answer_signature(frame),phase='express')
        if need.get('internal'):
            need.update(status='satisfied' if frame['stance']=='supported' else 'waiting',phase='understood',
                understanding={'text':need['draft'],'evidence_refs':need['evidence_refs'],'status':'sourced_interpretation'},
                wait_reason=None if frame['stance']=='supported' else 'new_evidence')
            k.save(session,state,'internal_understanding_formed',{'need_id':need['id'],'understanding':need['understanding'],
                'expression_selected':False,'owner':'kernel'})
            return {'handled':True,'action':'form_understanding','need_id':need['id'],'model_calls':0}
        result=k.social.advance(session,state,need,{'operation':'express','depends_on':[]})
        if (frame['stance']=='unknown' or any(e.get('knowledge_gap') for e in frame['evidence'])) and result.get('receipt',{}).get('state')=='stored':
            state=k.state(session);need=next(n for n in state['needs'] if n['id']==need['id'])
            need.update(status='waiting',phase='knowledge_wait',wait_reason='new_evidence')
            k.save(session,state,'question_retained_after_expression',{'need_id':need['id']})
        return result
