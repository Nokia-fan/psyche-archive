"""Kernel-owned speech meanings; language proposes a reversible realization.

Reading a draft is another local language task, not permission to change the
individual's biography, affect, commitments or choice to address someone.
"""
import json
import re


def sentence_ended(text):
    return text.rstrip('」』”’"').endswith(('。','！','？','!','?','.'))


def matches_authorized_wording(text, authorized):
    """Compare the actual surface with wording assembled by the kernel."""
    def normalize(value):
        value=value.strip()
        return value[:-1] if value.endswith('。') else value
    return bool(isinstance(text,str) and normalize(text) and any(
        normalize(text)==normalize(option) for option in authorized))


class KernelExpression:
    CLAIM_MEANING_KINDS={
        'self_history':{'self_action'},'self_action':{'self_action'},
        'self_feeling':{'self_appraisal'},'self_intention':{'self_orientation','self_appraisal'},
        'self_disposition':{'self_orientation'},
        'self_description':{'self_description'},'self_capability':{'self_capability','epistemic_boundary'},
        'self_knowledge':{'self_knowledge','sourced_content','observation','self_action','self_appraisal','self_capability','epistemic_boundary'},
        'commitment':{'commitment'},'question':{'question'},
        'reported_utterance':{'utterance_history','sourced_content','epistemic_boundary'},
        'external_fact':{'sourced_content','observation','selected_assertion'},
        'explicit_inference':{'sourced_content','observation','self_knowledge'},
        'recommendation':{'recommendation'},
    }

    def __init__(self,kernel):self.k=kernel

    def communicated(self,state):
        """Actual sent meaning units, never every item offered to a realizer."""
        used=set()
        for previous in state['needs']:
            receipt=previous.get('expression_receipt',{})
            if not receipt:continue
            intent=self.k.db.get_expression_intent(receipt['intent_id']) if receipt.get('intent_id') else None
            if receipt.get('state') not in ('stored','accepted','delivered') and not (intent and intent.status in ('accepted','delivered')):continue
            projection=previous.get('expression_interpretation',{})
            used.update(c.get('meaning_id') for part in projection.get('segments',[]) for c in part.get('claims',[])
                if c.get('match')=='entailed')
        return used

    def meanings(self,state,need,frame):
        from psyche.local_cognitive_kernel import key
        items=[]
        need_id=need.get('id') or key([need.get('source_id'),frame['question']])
        def add(kind,text,source):
            if text:items.append({'id':'m_'+key([kind,text,source])[:10],'kind':kind,'text':text,'source_id':source})
        current_sources={e['source_id'] for e in frame['evidence'] if e.get('knowledge_view')=='current_object' or e.get('claim_id')}
        contextual=[e for e in frame.get('context',[]) if not (e.get('epistemic_status')=='recorded_interlocutor_message' and e['source_id'] in current_sources)]
        for e in frame['evidence']+contextual:
            if e.get('epistemic_status')=='source_grounded_counterevidence':
                continue
            start=len(items)
            epistemic=e.get('epistemic_status','');text=e.get('text','')
            qualifiers=e.get('context',{})
            if qualifiers:
                labels={'world':'语境','condition':'条件','time':'时段','perspective':'观点来源'}
                text='（'+'；'.join(labels[k]+'：'+v for k,v in qualifiers.items() if k in labels)+'）'+text
            if epistemic=='kernel_understanding_change':
                delta=need.get('understanding_delta')
                if delta and delta.get('relation')=='same_object':
                    quote=json.dumps(delta['after']['value'],ensure_ascii=False)
                    add('sourced_content','材料中的原文是'+quote+'。这段材料尚未独立核实。',e['source_id'])
                    add('self_action','我实际读取材料，并把这条材料所述纳入已有理解。',e['source_id'])
                    add('epistemic_boundary','这仍是材料所述，尚未独立核实。',e['source_id'])
                    for source in delta.get('prior_sources',[]):
                        add('utterance_history','对方此前说过：'+delta['before'],source)
                else:add('self_knowledge',text,e['source_id'])
            elif e.get('performed_by')=='self' and e.get('actual_operation')=='read_source':
                add('self_action','我通过实际读取接触到这段材料：'+text+'；它是材料所述，尚不等于事实已核实。',e['source_id'])
                add('sourced_content',text,e['source_id'])
                add('epistemic_boundary','这些内容来自实际读到的材料，目前未独立核实，不能视为已证实的结论。',e['source_id'])
            elif epistemic=='observed_text_not_verified_truth':
                add('sourced_content',text,e['source_id'])
                add('epistemic_boundary','这是材料所述，尚未独立核实。',e['source_id'])
            elif epistemic=='kernel_self_interest':add('self_orientation','我对'+text+'有持续的兴趣，愿意进一步理解。',e['source_id'])
            elif epistemic=='kernel_association':add('self_knowledge',text,e['source_id'])
            elif epistemic=='source_grounded_recall':
                # A recalled proposition is still the other speaker's past
                # statement. Preserve its exact wording and attribution.
                wording='你之前说过：「'+(e.get('quote') or text)+'」'
                add('sourced_content',wording,e['source_id'])
                items[-1].update(requires_attribution=True,attributed_quote=e.get('quote') or text,
                                 authorized_wording=[wording])
            elif epistemic=='kernel_observed_state':add('self_knowledge',text,e['source_id'])
            elif epistemic=='kernel_expression_appraisal':
                add('self_knowledge',text,e['source_id'])
                add('self_action',text,e['source_id'])
                for item in items[start:]:
                    item['appraisal_scope']=e['assessment_scope']
                    item['expression_receipt']=e['expression_receipt']
                    item['feedback_source']=e['feedback_source']
            elif epistemic=='kernel_expression_adjustment':add('self_orientation',text,e['source_id'])
            elif epistemic=='considered_method_proposal':
                add('recommendation',text,e['source_id'])
                for item in items[start:]:
                    item.update(certainty='unverified_method',performed_by='not_performed')
            elif epistemic=='recorded_outbound_message':
                add('utterance_history','我曾说过：'+text+'；这只证明说过，不证明内容属实。',e['source_id'])
            elif epistemic=='recorded_interlocutor_message':
                from datetime import datetime
                when=datetime.fromtimestamp(e['experienced_at']).astimezone().isoformat(timespec='minutes') if e.get('experienced_at') else '此前'
                add('utterance_history','对方在'+when+'说过：'+text+'；相对时间属于当时的发言。',e['source_id'])
            elif epistemic=='configured_self_description':add('self_description',text,e['source_id'])
            elif epistemic=='runtime_capability':add('self_capability',text,e['source_id'])
            elif epistemic=='received_attachment_unobserved':add('observation',text,e['source_id'])
            elif epistemic=='kernel_observed_action':add('self_action',text,e['source_id'])
            elif epistemic=='authored_work_quote':add('self_action',text,e['source_id'])
            elif epistemic=='request_not_completed':add('utterance_history','对方提出的请求：'+text,e['source_id'])
            elif epistemic=='kernel_observed_gap':add('self_knowledge',text,e['source_id'])
            elif epistemic=='current_conversation_request':
                add('sourced_content',text,e['source_id'])
                items[-1]['authorized_wording']=['好呀，我们聊聊。','在呢。']
            else:add('sourced_content',text,e['source_id'])
            if epistemic=='reported' and qualifiers and any(a.get('source_id')==e['source_id']
                    and a.get('status')=='active' and state['entities'].get(a.get('subject'),{}).get('role') not in ('self','interlocutor')
                    for a in state.get('assertions',[])):
                add('epistemic_boundary','这条有语境的信息来自此前陈述，属于保存的说法，不是本体独立核验的结果。',e['source_id'])
            # An interlocutor's account is already attributed to that person.
            # Storing it does not turn it into independently verified world
            # knowledge, nor require us to doubt their own reported feelings.
            if any(a.get('status')=='active' and a.get('source_id')==e['source_id']
                    and a.get('source_kind') not in ('external','historical_external') for a in state.get('assertions',[])):
                add('self_knowledge','我保存了这段有来源的理解：'+text+'；这不等于已独立核实材料内容。',e['source_id'])
            # The memory's owner and the experience's subject are different.
            # Preserve the adopted proposition for wording and read-back,
            # rather than asking language to reconstruct actors from a value.
            claims=[a for a in state.get('assertions',[]) if (a.get('status')=='active' or epistemic=='recorded_interlocutor_message')
                    and a.get('source_id')==e['source_id'] and (a['id']==e['claim_id'] if e.get('claim_id') else a.get('value')==e.get('text') or a.get('quote')==e.get('quote'))]
            if claims:
                if e.get('claim_id'):
                    for item in items[start:]:
                        item['claim_id']=e['claim_id']
                        item['id']='m_'+key([item['kind'],item['text'],item['source_id'],e['claim_id']])[:10]
                perspectives=[{'subject_id':a['subject'],'subject_role':state['entities'].get(a['subject'],{}).get('role','other'),
                    'speaker_id':a.get('attribution'),'predicate':a['predicate'],'state_scope':a.get('state_scope'),
                    'quote':a['quote'],'value':a['value'],
                    'epistemic_status':a.get('epistemic_status','reported'),'context':a.get('context',{})} for a in claims]
                for item in items[start:]:item['propositions']=perspectives
            if qualifiers:
                for item in items[start:]:item['reference_context']=qualifiers
            for item in items[start:]:
                if item['kind'] not in ('sourced_content','observation'):continue
                props=item.get('propositions',[])
                own_report=props and all(p['subject_id']==p['speaker_id'] and p['subject_role']=='interlocutor' for p in props)
                deictic=re.search(r'我|你|自己|\b(?:I|me|my|you|your)\b',item['text'],re.IGNORECASE)
                if (qualifiers or epistemic in ('observed_text','observed_text_not_verified_truth',
                        'received_attachment_unobserved') or e.get('actual_operation')=='read_source'
                        or epistemic=='reported' and props and not own_report):
                    item['requires_attribution']=True
                elif item['kind']=='sourced_content' and epistemic=='reported' and own_report:
                    quote=e.get('quote','').strip().removesuffix('。')
                    if quote.startswith('我') and not re.search(r'[我你。！？!?；;：“”"\r\n]',quote[1:]):
                        item['authorized_wording']=([] if deictic else [item['text']])+['你说你'+quote[1:]+'。']
                    elif deictic:
                        item['requires_attribution']=True
                elif epistemic=='reported' and deictic:
                    item['requires_attribution']=True
                if item.get('requires_attribution'):
                    item['attributed_quote']=e.get('quote') or item['text']
            if e.get('knowledge_view')=='current_object':
                for item in items[start:]:
                    item['required']=item['kind']=='sourced_content'
                    item['claim_id']=e['claim_id']
            # Saying a fact, recalling it and saying we read it can express the
            # same content unit. Different wording roles do not make it new.
            for item in items[start:]:
                if item['kind'] in ('sourced_content','observation','self_action','self_knowledge','utterance_history'):
                    item['content_unit']=key([e['source_id'],text]+([e['claim_id']] if e.get('claim_id') else []))
        # Instructions about accuracy are not facts about what this individual
        # knows, feels or has promised. Keep them in speech_rule, outside the
        # evidence catalog; otherwise a generic rule can falsely license
        # "I have no evidence" even when the peer just supplied that evidence.
        if frame['stance']=='unknown':
            add('self_knowledge','关于“'+frame['question']+'”，目前没有可确认的直接依据；不能把不知道说成确定的生活经历。','kernel:'+need_id)
            items[-1].update(required=True,authorized_wording=['我目前还不确定。',
                '目前没有可确认的直接依据。','尚无可靠资料，问题仍保留。'])
        elif frame['stance']=='conflict':
            add('self_knowledge','现有记录不一致，我还不能确认。','kernel:'+need_id)
            items[-1]['required']=True
        if frame['intent']=='acknowledge_learning_goal':
            add('question','能举个具体的例子吗？我想知道在那种情况下，你希望我怎么做。','kernel:'+need_id)
            items[-1]['required']=True
        elif frame['intent']=='clarify_request':
            selected_question=frame.get('selected_question')
            if not selected_question:
                reason = need.get('clarification_reason')
                if reason == '待查看对象的具体位置或可访问材料':
                    selected_question = '要我查看的内容在哪里？你可以给我文件名或地址。'
                elif need['predicate'] == 'interaction':
                    selected_question = '你想问我和谁的那段交谈？'
                else:
                    fragment = need['quote'].strip('。？！!? \r\n')
                    excerpt = fragment[:32] + ('…' if len(fragment) > 32 else '')
                    selected_question = f'你说「{excerpt}」，具体指哪一句或哪件事？'
            add('question',selected_question,'kernel:'+need_id)
            items[-1].update(required=True,authorized_wording=[selected_question])
        elif frame['intent']=='initiate_contact':
            add('question',need['contact_question'],'kernel:'+need_id)
        elif frame['intent']=='accept_conversation' and not state.get('dialogue',{}).get('prior_topic'):
            add('question','对方此刻想聊的话题','kernel:'+need_id)
            items[-1]['authorized_wording']=['你想聊什么？','想聊些什么？']
        elif frame['intent']=='acknowledge_withdrawal':
            add('self_orientation','当前已放下这个议题，不打算继续追问。','kernel:'+need_id)
        for r in self.k.social.active(state,'values'):
            if r['subject']!=state.get('self_id'):continue
            value={'connection':'我愿意保持联系、倾听交流。','understanding':'我希望理解和核实尚不清楚的事情。'}.get(r['value'])
            if value:add('self_orientation',value,r['source_id'])
        if need.get('appraisal'):
            if need['appraisal'].get('own_feeling'):add('self_appraisal',need['appraisal']['own_feeling'],'appraisal:'+need_id)
            if need['appraisal'].get('own_intention'):add('self_orientation',need['appraisal']['own_intention'],'appraisal:'+need_id)
            if need['appraisal'].get('own_understanding'):add('self_action',need['appraisal']['own_understanding'],'appraisal:'+need_id)
        # Inquiry appraisal uses measured contact outcomes. It is not a
        # transformation of the interlocutor's feeling into our own feeling.
        text=frame['question']+' '+str(frame.get('prior_material') or '')
        for inquiry in state['needs']:
            if need.get('response_kind')=='relational_expression':break
            if inquiry.get('mode')!='inquiry' or inquiry['status']=='superseded':continue
            topic=state['entities'].get(inquiry['topic'],{}).get('name','')
            if not topic or topic not in text:continue
            contacts=inquiry.get('contacts',[])
            if contacts:
                last=contacts[-1]
                add('self_action','我接触了关于'+topic+'的一份材料；这次读取本身不等于已经理解或核实其中的说法。',last['receipt_id'])
            if inquiry.get('status')=='open':
                add('self_orientation','我保留着关于'+topic+'的待解问题，准备从实际线索中继续了解。',inquiry['id'])
            # A question comes from an existing inquiry, not a wording model's
            # automatic addition. Repeating an already expressed question is
            # not licensed merely because another message arrived.
            asked=any((n.get('expression_frame',{}).get('question_owner')==inquiry['id']
                or n.get('contact_basis',{}).get('inquiry_id')==inquiry['id']) and n.get('expression_receipt') for n in state['needs'])
            if inquiry.get('status')=='open' and not asked:add('question','我想进一步了解'+topic+'，还有哪些与你的经历相关的线索？',inquiry['id'])
        return list({i['id']:i for i in items}.values())

    def plan(self,state,need,frame):
        catalog=self.meanings(state,need,frame)
        # Remembering a source does not select it for another lecture. Explicit
        # questions may need the same evidence again; casual continuations do
        # not gain that intent merely because recall returned the old material.
        casual=need.get('response_kind') in ('continue_conversation','acknowledge_experience','share_learning')
        communicated=self.communicated(state) if casual else set()
        shared_units={m['content_unit'] for m in catalog if m['id'] in communicated and m.get('content_unit')}
        current={e['source_id'] for e in frame['evidence']}
        background_sources={e['source_id'] for e in frame.get('context',[])
            if e.get('epistemic_status')=='recorded_outbound_message' or e.get('actual_operation')=='read_source'
            or (need.get('response_kind')=='acknowledge_experience' and e.get('epistemic_status')=='recorded_interlocutor_message')}
        omitted=[];selected=[]
        orientation_sources={r['source_id'] for r in self.k.social.active(state,'values') if r['subject']==state.get('self_id')}
        inquiry_ids={n['id'] for n in state['needs'] if n.get('mode')=='inquiry'}
        concrete_answer=bool(current and frame['stance']=='supported' and frame['intent'] in ('answer_from_evidence','offer_considered_method'))
        for meaning in catalog:
            old_content=meaning['kind'] in ('sourced_content','observation','self_action','self_knowledge','utterance_history','epistemic_boundary')
            recalled=meaning['source_id'] not in current and meaning['source_id'] in background_sources and old_content
            # A value can motivate answering without itself being the answer.
            # Retain it in the individual, but only select it for speech when
            # it is part of the questioned content or the situated speech act.
            background_orientation=((concrete_answer or casual) and meaning['kind']=='self_orientation'
                and meaning['source_id'] in orientation_sources and meaning['source_id'] not in current)
            # Activation of a related inquiry is not a decision to ask it now.
            # Its contact intention remains runnable separately. Likewise a
            # persona can shape an act without being selected for each report.
            unselected_inquiry=(casual and meaning['source_id'] in inquiry_ids
                and meaning['kind'] in ('question','self_orientation')
                and frame['intent']!='initiate_contact')
            unselected_description=casual and meaning['kind']=='self_description' and meaning['source_id'] not in current
            background_content=(concrete_answer and meaning['source_id'] not in current
                and meaning['kind'] in ('sourced_content','observation','self_action','self_knowledge',
                    'utterance_history','epistemic_boundary','self_description','question'))
            if background_orientation or background_content or unselected_inquiry or unselected_description or casual and (recalled or (meaning['id'] in communicated or meaning.get('content_unit') in shared_units) and old_content):omitted.append(meaning['id'])
            else:selected.append(meaning)
        from psyche.kernel_expression_vocabulary import compile_vocabulary
        catalog,vocabulary=compile_vocabulary(state,need,frame,selected)
        for meaning in catalog:
            if meaning.get('requires_attribution'):
                meaning['authorized_wording']=self.authorized_wording(meaning)
        frame['vocabulary']=vocabulary
        omitted.extend(x['meaning_id'] for x in vocabulary['omitted'])
        frame['speech_meanings']=catalog
        frame['already_communicated_meanings']=sorted(communicated)
        frame['background_only_meanings']=omitted
        frame['selection_basis']='current_experience_or_explicit_question; recalled_history_is_not_automatically_selected_speech'
        frame['selection_version']=10
        frame['question_owner']=next((m['source_id'] for m in catalog if m['kind']=='question'),None)
        frame['speech_rule']='只表达已选定意义；如有 authorized_wording，使用其中一种。未知可坦言未知。措辞不能新增自传、情绪、行动、承诺或追问。'
        if need.get('expression_mismatch'):
            frame['previous_meaning_mismatch']=need['expression_mismatch']
            frame['rejected_candidates']=[{'text':x['text'],'reason':x['reason']} for x in need.get('unadopted_expressions',[]) if x.get('text')][-3:]
        from psyche.kernel_language_task import compile_task
        # QQ encounters belong to separate sessions, but selected investments
        # belong to one individual. Resolve only the explicitly linked episode;
        # a local empty primary map must not erase the actual choice's basis.
        investment_state=state
        if need.get('primary_episode') and need['primary_episode'] not in state.get('primary',{}).get('episodes',{}) and need.get('primary_home'):
            investment_state=self.k.state(need['primary_home'])
        frame['language_task']=compile_task(state,need,frame,investment_state=investment_state)
        return frame

    @staticmethod
    def literal(frame):
        """Realize already complete kernel speech units, without paraphrasing.

        Open-ended conversation still uses language. Here the core owns both
        the selected meaning and its complete canonical wording.
        """
        catalog=frame['speech_meanings'];units=[]
        if frame['intent']=='acknowledge_learning_goal':
            observed={(e['source_id'],e['text']) for e in frame['evidence']}
            units=[m for m in catalog if m['kind']=='self_knowledge' and (m['source_id'],m['text']) in observed]
            units.extend(m for m in catalog if m['kind']=='question' and m.get('required'))
        elif frame['intent']=='initiate_contact':
            units=[m for m in catalog if m['kind']=='question' and m['text']==frame['question']]
        elif frame['intent']=='clarify_request' and frame.get('selected_question'):
            units=[m for m in catalog if m['kind']=='question' and m['text']==frame['selected_question']]
        elif frame['intent']=='answer_from_evidence' and frame['stance']=='supported' and frame['evidence'] and all(
                e.get('epistemic_status')=='kernel_observed_state' for e in frame['evidence']):
            observed={(e['source_id'],e['text']) for e in frame['evidence']}
            units=[m for m in catalog if m['kind']=='self_knowledge' and (m['source_id'],m['text']) in observed]
        elif frame['intent']=='share_work' and frame['stance']=='supported':
            verified={(e['source_id'],e['text']) for e in frame['evidence']
                      if e.get('epistemic_status') in ('kernel_observed_action','authored_work_quote')}
            units=[m for m in catalog if m['kind']=='self_action' and (m['source_id'],m['text']) in verified]
        elif frame['intent']=='answer_from_evidence' and frame.get('attribute') in ('activity','current_activity') and frame['stance']=='supported':
            observed={(e['source_id'],e['text']) for e in frame['evidence'] if e.get('actual_operation') in ('report_completed_activity','attend_message')}
            units=[m for m in catalog if m['kind']=='self_action' and (m['source_id'],m['text']) in observed]
        elif frame['intent']=='answer_from_evidence' and not frame.get('revisiting_interest') and frame['stance']=='supported' and frame['evidence'] and all(e.get('epistemic_status')=='kernel_self_interest' for e in frame['evidence']):
            for evidence in frame['evidence']:
                expected='我对'+evidence['text']+'有持续的兴趣，愿意进一步理解。'
                meaning=next((m for m in catalog if m['kind']=='self_orientation' and m['source_id']==evidence['source_id'] and m['text']==expected),None)
                if not meaning:return None
                if meaning not in units:units.append(meaning)
        if not units:return None
        projection={'segments':[{'text':m['text'],'act':'question' if m['kind']=='question' else 'statement',
            'claims':[{'kind':m['kind'] if m['kind'] in ('question','self_action','self_knowledge') else 'self_disposition','meaning_id':m['id'],'match':'entailed'}]} for m in units]}
        text=''.join(m['text'] for m in units)
        if frame.get('selected_question') and KernelExpression.check(text,projection,catalog):return None
        return {'text':text,'projection':projection,'evidence_refs':list(dict.fromkeys(
            [*(m['source_id'] for m in units),*frame.get('question_sources',[])]))}

    @staticmethod
    def check(text,projection,catalog):
        """Adopt meanings by kind/identity, never by a valid-looking source ID."""
        parts=projection.get('segments') if isinstance(projection,dict) else None
        if not isinstance(parts,list) or not parts:return ['missing_draft_interpretation']
        compact=lambda s:''.join(s.split())
        if any(not isinstance(p,dict) or not isinstance(p.get('text'),str) for p in parts):return ['invalid_draft_segments']
        if compact(''.join(p['text'] for p in parts))!=compact(text):return ['incomplete_draft_interpretation']
        meanings={m['id']:m for m in catalog};errors=[]
        represented={c.get('meaning_id') for p in parts for c in (p['claims'] if isinstance(p.get('claims'),list) else []) if isinstance(c,dict) and c.get('match')=='entailed'}
        errors.extend('missing_required_meaning:'+m['id'] for m in catalog if m.get('required') and m['id'] not in represented)
        compatible=KernelExpression.CLAIM_MEANING_KINDS
        for part in parts:
            claims=part.get('claims')
            if not isinstance(claims,list):errors.append('missing_claims');continue
            if part.get('act') not in ('social','statement','question','imagination'):
                errors.append('unknown_speech_act');continue
            if part['act'] in ('statement','question') and not claims:errors.append('unrepresented_claim:'+part['text'])
            for claim in claims:
                if not isinstance(claim,dict):errors.append('invalid_claim');continue
                kind=claim.get('kind');ref=claim.get('meaning_id');item=meanings.get(ref)
                if kind=='imagination' and part['act']=='imagination' and claim.get('explicitly_marked') is True:continue
                if not item or item['kind'] not in compatible.get(kind,set()):
                    errors.append(str(kind)+':'+part['text']);continue
                if claim.get('match')!='entailed':errors.append('meaning_not_supported:'+part['text'])
                if kind=='explicit_inference' and item['kind']!='self_knowledge' and claim.get('explicitly_marked') is not True:
                    errors.append('unmarked_inference:'+part['text'])
        return errors

    @staticmethod
    def authorized_wording(item):
        """Expose selected speech units, with quotation for unverified text."""
        if 'authorized_wording' in item:return item['authorized_wording']
        if item['kind'] in ('sourced_content','observation') and item.get('requires_attribution'):
            quote=json.dumps(item.get('attributed_quote',item['text']),ensure_ascii=False)
            return ['记录中的文字是'+quote+'。这段记录尚未独立核实。']
        if item['kind']=='sourced_content' and item['text'].startswith('对方说'):
            return [item['text'],'你说'+item['text'][len('对方说'):]]
        return [item['text']]

    @classmethod
    def check_wording(cls,text,projection,catalog):
        """Require local evidence for every segment in addition to readback."""
        parts=projection['segments']
        if ''.join(part['text'] for part in parts).strip()!=text.strip():
            return ['draft_surface_not_covered']
        meanings={item['id']:item for item in catalog}
        social=('你好','您好','谢谢','谢谢你','谢谢你告诉我','嗯','好的','在呢','好呀')
        for index,part in enumerate(parts):
            wording=part['text'].strip()
            if index<len(parts)-1 and not sentence_ended(wording):
                return ['draft_segment_not_independent']
            claims=part['claims']
            if len(claims)==1 and claims[0].get('meaning_id') in meanings:
                allowed=cls.authorized_wording(meanings[claims[0]['meaning_id']])
            elif not claims and part['act']=='social':
                allowed=social
            else:
                return ['draft_wording_not_locally_supported']
            if not matches_authorized_wording(wording,allowed):
                return ['draft_wording_not_locally_supported']
        return []

    @classmethod
    def faithful_answer(cls,frame):
        """Render selected answers when the proposed wording cannot be verified."""
        if frame['intent'] not in ('answer_from_evidence','explain_action_gap','offer_considered_method',
                                   'share_learning','continue_conversation','acknowledge_experience',
                                   'accept_conversation','clarify_request'):
            return None
        current={e['source_id'] for e in frame['evidence']}
        kinds={'sourced_content':'external_fact','observation':'external_fact','self_action':'self_action',
               'self_knowledge':'self_knowledge','self_description':'self_description',
               'self_capability':'self_capability','recommendation':'recommendation','question':'question'}
        if frame['stance'] in ('unknown','conflict'):
            items=[m for m in frame['speech_meanings'] if m.get('required') and m['kind']=='self_knowledge']
        elif frame['intent']=='clarify_request':
            items=[m for m in frame['speech_meanings'] if m.get('required') and m['kind']=='question']
        elif frame['stance'] in ('supported','capability_gap'):
            available=[m for m in frame['speech_meanings'] if m['kind'] in kinds and m['source_id'] in current]
            items=[m for m in available if m.get('required')]
            if not items and available:items=available[:1]
        else:
            return None
        if not items:return None
        parts=[]
        for item in items:
            wording=cls.authorized_wording(item)[0]
            if len(items)>1 and not sentence_ended(wording):wording+='。'
            parts.append({'text':wording,'act':'question' if item['kind']=='question' else 'statement','claims':[
                {'kind':kinds[item['kind']],'meaning_id':item['id'],'match':'entailed'}]})
        projection={'segments':parts};text=''.join(p['text'] for p in parts)
        if cls.check(text,projection,frame['speech_meanings']) or cls.check_wording(text,projection,frame['speech_meanings']):return None
        return text,projection

    @staticmethod
    def review_token(text,frame):
        from psyche.local_cognitive_kernel import key
        material=[text,frame['speech_meanings'],'local_wording_v1']
        if frame.get('language_task'):material.append(frame['language_task']['basis_id'])
        return key(material)

    def review(self,session,state,need,frame):
        token=self.review_token(need['draft'],frame)
        if need.get('reviewed_expression')==token:return None
        question=next((m for m in frame['speech_meanings'] if m['kind']=='question' and m['text']==need['draft']),None)
        if need.get('response_kind')=='initiate_contact' and need.get('realization_method')=='literal_kernel_question' and question:
            projection={'segments':[{'text':need['draft'],'act':'question','claims':[
                {'kind':'question','meaning_id':question['id'],'match':'entailed'}]}]}
            need.update(reviewed_expression=token,expression_interpretation=projection,phase='ready_to_express')
            self.k.save(session,state,'expression_meaning_adopted',{'need_id':need['id'],'owner':'kernel',
                'method':'exact_selected_question','model_calls':0})
            return {'handled':True,'action':'interpret_selected_expression','model_calls':0}
        result=self.k.symbolizer.interpret_expression(session,need['source_id'],need['draft'],frame['speech_meanings'],
            source_kind='background' if need.get('autonomous_revision') or need.get('internal') else 'external',
            language_task=frame.get('language_task'))
        state=self.k.state(session);need=next(n for n in state['needs'] if n['id']==need['id'])
        if result['status']=='language_pending':return {'handled':True,'action':'await_expression_readback',**result}
        if result['status']!='interpreted':
            import time
            need.update(retry_after=time.time()+15,expression_review_error=result.get('error',result['status']))
            self.k.save(session,state,'expression_interpretation_deferred',{'need_id':need['id'],'call_id':result.get('call_id')})
            return {'handled':True,'action':'expression_interpretation_deferred','error':result.get('error'),'model_calls':1}
        need.pop('expression_review_error',None)
        errors=self.check(need['draft'],result['proposal'],frame['speech_meanings'])
        if not errors:errors=self.check_wording(need['draft'],result['proposal'],frame['speech_meanings'])
        if result['proposal'].get('verdict') in ('not_preserved','unresolved'):
            witness=result['proposal']['counterexample']
            errors=['expression_'+result['proposal']['verdict']+':'+witness['dimension']+':'+witness['text']]
        if errors:
            if self.k.symbolizer.jobs:self.k.symbolizer.jobs.reject(need.get('realization_call'))
            need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],'interpretation':result['proposal'],
                'reason':errors,'call_id':result['call_id'],'language_basis_id':frame.get('language_task',{}).get('basis_id')})
            retained=self.supported_sentences(need['draft'],result['proposal'],frame)
            fallback=None if retained else self.faithful_answer(frame)
            if fallback:retained=fallback
            if retained:
                text,projection=retained
                refs={c['meaning_id'] for part in projection['segments'] for c in part['claims']}
                need.update(draft=text,expression_interpretation=projection,
                    evidence_refs=list(dict.fromkeys(m['source_id'] for m in frame['speech_meanings'] if m['id'] in refs)),
                    reviewed_expression=self.review_token(text,frame),expression_review_call=result['call_id'],
                    phase='ready_to_express',expression_frame=frame,
                    realization_method='faithful_kernel_wording' if fallback else 'supported_complete_sentences')
                need.pop('expression_mismatch',None)
                self.k.save(session,state,'supported_expression_retained',{'need_id':need['id'],
                    'text':text,'omitted_errors':errors,'call_id':result['call_id'],
                    'whole_draft_preserved':text==need['unadopted_expressions'][-1]['text'],
                    'owner':'kernel','additional_model_calls':0})
                return {'handled':True,'action':'retain_supported_expression','model_calls':1}
            candidate=self.prefix_for_readback(need['draft'],result['proposal'],frame)
            if candidate:
                need.update(draft=candidate,phase='interpret_expression',retry_after=0,
                    realization_method='prefix_candidate_needs_readback',expression_frame=frame)
                need.pop('reviewed_expression',None)
                self.k.save(session,state,'expression_prefix_selected_for_readback',{'need_id':need['id'],
                    'text':candidate,'rejected_call':result['call_id'],'omitted_errors':errors,
                    'adopted':False,'owner':'kernel'})
                return {'handled':True,'action':'review_supported_prefix_candidate','model_calls':1}
            need.update(expression_mismatch=errors,phase='realize')
            need.pop('draft',None);need.pop('draft_signature',None)
            self.k.save(session,state,'expression_meaning_not_adopted',{'need_id':need['id'],'errors':errors,'call_id':result['call_id']})
            return {'handled':True,'action':'reconsider_expression_meaning','errors':errors,'model_calls':1}
        need.update(reviewed_expression=token,expression_interpretation=result['proposal'],expression_review_call=result['call_id'],phase='ready_to_express')
        need.pop('expression_mismatch',None)
        self.k.save(session,state,'expression_meaning_adopted',{'need_id':need['id'],'call_id':result['call_id'],'owner':'kernel'})
        return {'handled':True,'action':'interpret_selected_expression','model_calls':1}

    def prefix_for_readback(self,text,projection,frame):
        """Propose a contiguous supported prefix, never adopt it without review.

        Removing a clause can change qualifications or reference. The new text
        therefore goes through the ordinary full interpretation/check again.
        No truth rule is relaxed, and an all-social prefix cannot replace an act.
        """
        parts=projection.get('segments',[])
        if ''.join(p.get('text','') for p in parts)!=text:return None
        kept=[]
        for part in parts:
            if self.check(part['text'],{'segments':[part]},frame['speech_meanings']):break
            kept.append(part)
        prefix=''.join(p['text'] for p in kept)
        if not prefix or prefix==text or not re.search(r'[，,；;]\s*$',prefix):return None
        used={c.get('meaning_id') for p in kept for c in p.get('claims',[])}
        current={e['source_id'] for e in frame.get('evidence',[])}
        if not any(m['id'] in used and m['source_id'] in current and m['kind'] not in ('speech_policy','epistemic_boundary')
                   for m in frame['speech_meanings']):return None
        if frame.get('intent') in ('initiate_contact','clarify_request') and not any(
                m['id'] in used and m['kind']=='question' for m in frame['speech_meanings']):return None
        if frame.get('stance')!='supported':return None
        return prefix.rstrip('，,；; \r\n')+'。'

    def supported_sentences(self,text,projection,frame):
        """Keep a supported prefix of complete sentences, never splice clauses.

        This changes no truth/attribution rule. A direct unknown answer or an
        intended question must survive, so a greeting cannot replace the act.
        The complete rejected draft remains a recorded, unadopted proposal.
        """
        parts=projection.get('segments') if isinstance(projection,dict) else None
        if not isinstance(parts,list) or any(not isinstance(p,dict) or not isinstance(p.get('text'),str) for p in parts):return None
        compact=lambda s:''.join(s.split())
        if compact(''.join(p['text'] for p in parts))!=compact(text):return None
        groups=[];pending=[]
        for part in parts:
            pending.append(part)
            if re.search(r'[。！？!?][”’」』）)]*\s*$',part['text']):
                groups.append(pending);pending=[]
        # An unterminated tail may depend on a removed clause: don't promote it.
        kept=[]
        for group in groups:
            sentence=''.join(p['text'] for p in group)
            if self.check(sentence,{'segments':group},frame['speech_meanings']) or self.check_wording(
                    sentence,{'segments':group},frame['speech_meanings']):break
            kept.extend(group)
        claims=[c for part in kept for c in part['claims']]
        used={c.get('meaning_id') for c in claims}
        if not claims:return None
        meanings=frame['speech_meanings']
        if frame.get('stance')=='unknown':
            unknown={m['id'] for m in meanings if m['kind']=='self_knowledge' and m['source_id'].startswith('kernel:')}
            if not unknown.intersection(used):return None
        if frame.get('intent') in ('initiate_contact','clarify_request'):
            questions={m['id'] for m in meanings if m['kind']=='question'}
            if not questions.intersection(used):return None
        elif frame.get('stance')=='supported':
            current={e['source_id'] for e in frame.get('evidence',[])}
            substantive={m['id'] for m in meanings if m['source_id'] in current
                and m['kind'] not in ('speech_policy','epistemic_boundary')}
            if not substantive.intersection(used):return None
        retained=''.join(p['text'] for p in kept)
        if not retained or retained==text:return None
        return retained,{'segments':kept}

    def previous_supported(self,need,frame):
        """A prior read-back remains usable evidence under today's selection."""
        for previous in reversed(need.get('unadopted_expressions',[])):
            if not previous.get('interpretation') or not previous.get('call_id'):continue
            if previous.get('language_basis_id') and previous['language_basis_id']!=frame.get('language_task',{}).get('basis_id'):continue
            retained=self.supported_sentences(previous['text'],previous['interpretation'],frame)
            if retained:return {'text':retained[0],'projection':retained[1],'call_id':previous['call_id']}
        return None
