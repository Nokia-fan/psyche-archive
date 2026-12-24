"""Bind interpersonal feedback to a performed expression and a new decision.

Language interprets the peer's report. The kernel owns whether to take that
report as a situated appraisal and revise its still-unspoken conversational act.
This never revises the fact that an old utterance was actually sent.
"""
import time


class ExpressionFeedback:
    def __init__(self,kernel):self.k=kernel

    def understanding_feedback(self,session,state,need):
        """Ground a local language annotation in this contact's delivered act."""
        report=need.get('communication_feedback')
        if (not isinstance(report,dict) or report.get('kind') not in ('not_understood','off_topic')
                or need.get('internal') or need.get('mode')!='answer'
                or need.get('subject')!=state.get('self_id')):return []
        with self.k.db._get_connection() as c:
            event=c.execute('''SELECT b.content,b.timestamp FROM kernel_inputs i
                JOIN inbound_events b ON b.event_id=i.source_id
                WHERE i.session_id=? AND i.source_id=? AND i.origin='external' ''',
                (session,need['source_id'])).fetchone()
            if not event or not need.get('quote') or need['quote'] not in event['content']:return []
            target=c.execute('''SELECT outbound_id AS id,content,created_at AS at,source_event_id
                FROM outbound_messages WHERE session_id=? AND status IN ('accepted','delivered')
                AND platform_id IS NOT NULL AND created_at<=?
                AND (outbound_id=? OR source_event_id=?) ORDER BY created_at DESC LIMIT 1''',
                (session,event['timestamp'],report.get('target_source_id'),report.get('target_source_id'))).fetchone()
            if not target:
                channel=c.execute('SELECT channel FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
                if channel and channel[0]=='web':
                    prior=next((n for n in state['needs'] if n.get('source_id')==report.get('target_source_id')
                        and n.get('expression_receipt',{}).get('message_id')),None)
                    mid=prior['expression_receipt']['message_id'] if prior else report.get('target_source_id')
                    target=c.execute('''SELECT message_id AS id,content,timestamp AS at,NULL AS source_event_id
                        FROM messages WHERE session_id=? AND message_id=? AND role='assistant' AND timestamp<=?''',
                        (session,mid,event['timestamp'])).fetchone()
                    if target and prior:target={**dict(target),'source_event_id':prior['source_id']}
            if not target:return []
        original=next((n for n in reversed(state['needs']) if n.get('source_id')==target['source_event_id']
            and n['id']!=need['id'] and n.get('draft')==target['content']),None)
        appraisal={'claim_id':'communication:'+need['id'],'source_id':need['source_id'],
            'quote':need['quote'],'assessment':('对方表示未理解这次表达' if report['kind']=='not_understood'
                else '对方指出这次表达没有回应所问'),'received_at':event['timestamp'],
            'expression':dict(target),'feedback_kind':report['kind']}
        if original:
            frame=original.get('expression_frame',{})
            evidence=frame.get('evidence',[])
            # A record of unfinished work is evidence about work, not affect.
            # Detect this type mismatch locally, rather than asking the wording
            # model to invent a feeling that would complete the old answer.
            gap=(original.get('predicate')=='feeling' and evidence and
                all(e.get('epistemic_status')=='kernel_observed_state' for e in evidence))
            appraisal['original_question']={'need_id':original['id'],'source_id':original['source_id'],
                'quote':original['quote'],'attribute':original['predicate'],
                'evidence_gap':'operational_state_does_not_establish_feeling' if gap else None,
                'selected_evidence':[] if gap else evidence}
            if report['kind']=='off_topic' and not gap:
                # Re-query the original attribute using current memory. Do not
                # freeze the old answer's evidence as the only possible repair.
                revised={**original,'id':need['id']+':reconsider','source_id':need['source_id']}
                for field in ('communication_adjustment','self_observation','method_consultation'):
                    revised.pop(field,None)
                appraisal['original_question']['selected_evidence']=self.k.meaning.evidence(state,revised)
        return [appraisal]

    @staticmethod
    def attention_stage(state,need,stage):
        """Yield background work to an adopted repair, then resume it unchanged."""
        focus=state.get('communication_focus',{})
        active=next((n for n in state['needs'] if n['id']==focus.get('need_id')
            and n.get('status')=='open' and not n.get('expression_receipt')
            and n.get('retry_after',0)<=time.time()),None)
        if not active:return stage
        if active['id']==need['id']:return min(stage,1)
        if need.get('mode') in ('inquiry','relational','work') or need.get('response_kind')=='share_learning':
            return max(stage,3)
        return stage

    def candidates(self,session,state,need):
        if need.get('internal') or need.get('expression_receipt'):return []
        understanding=self.understanding_feedback(session,state,need)
        if understanding:return understanding
        own=state.get('self_id')
        peer=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        direct={need['source_id']}
        direct.update(n['source_id'] for n in state['needs'] if n['id'] in need.get('conversation_members',[]))
        followup=need.get('predicate') in ('interaction','expression_style') and not (need.get('recall') or {}).get('terms')
        with self.k.db._get_connection() as c:
            start=c.execute('SELECT created_at FROM kernel_inputs WHERE source_id=? AND session_id=?',
                (need['source_id'],session)).fetchone()
            results=[]
            for claim in state.get('assertions',[]):
                if not (claim.get('status')=='active' and claim.get('mode')=='reported'
                        and claim.get('subject')==own and claim.get('attribution')==peer
                        and claim.get('predicate')=='expression_style' and claim.get('style_role','feedback')=='feedback'):
                    continue
                event=c.execute('''SELECT i.created_at,b.timestamp,b.content FROM kernel_inputs i
                    JOIN inbound_events b ON b.event_id=i.source_id
                    WHERE i.source_id=? AND i.session_id=? AND i.origin='external' ''',
                    (claim['source_id'],session)).fetchone()
                if not event or not claim.get('quote') or claim['quote'] not in event['content']:continue
                if claim['source_id'] not in direct and not (followup and start and event['created_at']>=start[0]):continue
                # Bind to an actually delivered utterance preceding this
                # feedback, never to a draft or a different contact's speech.
                target=c.execute('''SELECT outbound_id AS id,content,created_at AS at,source_event_id
                    FROM outbound_messages WHERE session_id=? AND status IN ('accepted','delivered')
                    AND platform_id IS NOT NULL AND created_at<=? ORDER BY created_at DESC LIMIT 1''',
                    (session,event['timestamp'])).fetchone()
                if not target:
                    channel=c.execute('SELECT channel FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
                    if channel and channel[0]=='web':
                        target=c.execute('''SELECT message_id AS id,content,timestamp AS at,NULL AS source_event_id
                            FROM messages WHERE session_id=? AND role='assistant' AND timestamp<=?
                            ORDER BY timestamp DESC LIMIT 1''',(session,event['timestamp'])).fetchone()
                if target:results.append({'claim_id':claim['id'],'source_id':claim['source_id'],
                    'quote':claim['quote'],'assessment':claim['value'],'received_at':event['timestamp'],
                    'expression':dict(target)})
        return results

    def reconcile(self,session,state,need):
        from psyche.local_cognitive_kernel import key
        feedback=self.candidates(session,state,need)
        if not feedback:return False
        orientation=[r for r in self.k.social.active(state,'values') if r['subject']==state.get('self_id')
            and r['value'] in ('connection','understanding')]
        if not orientation:return False
        peer=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        if self.k.social.preference(state,peer) in ('silence','ask_first'):return False
        identity=key([(f['claim_id'],f['expression']['id']) for f in feedback])
        previous=need.get('communication_adjustment',{})
        if previous.get('id')==identity:return False
        if need.get('draft'):
            need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],
                'reason':['actual_expression_feedback_changed_the_selected_meaning']})
        assessment={'id':identity,'feedback':feedback,'orientation_sources':[r['source_id'] for r in orientation],
            'decision':'acknowledge_and_adjust_expression','scope':'this_conversation',
            'owner':'kernel','created_at':time.time(),'previous_assessment':previous.get('id')}
        need['communication_adjustment']=assessment
        semantic=next((f for f in feedback if f.get('feedback_kind')),None)
        if semantic:
            assessment['decision']='reconsider_original_question' if semantic.get('original_question',{}).get('evidence_gap') or semantic['feedback_kind']=='off_topic' else 'clarify_selected_meaning'
            state['communication_focus']={'need_id':need['id'],'feedback_source':semantic['source_id'],
                'expression_id':semantic['expression']['id'],'decision':assessment['decision'],
                'release_condition':'repair_delivered_or_no_longer_runnable','background_needs_retained':True}
        need.update(phase='consider',retry_after=0,response_kind='repair_conversation')
        for field in ('draft','draft_signature','expression_frame','reviewed_expression','expression_mismatch',
                'expression_review_error','language_error'):
            need.pop(field,None)
        # Several feedback turns can describe one failed exchange. Joining
        # them retains their sources and obligations instead of sending one
        # isolated acknowledgement for each sentence.
        sources={f['source_id'] for f in feedback};members=set(need.get('conversation_members',[]))
        for other in state['needs']:
            if (other['id']!=need['id'] and other.get('source_id') in sources
                    and other.get('status')=='open' and not other.get('expression_receipt')
                    and (other.get('predicate')=='expression_style' or other.get('response_kind')=='continue_conversation')):
                other.update(status='waiting',phase='coalesced',conversation_leader=need['id'])
                members.add(other['id'])
        need['conversation_members']=sorted(members)
        self.k.save(session,state,'expression_feedback_integrated',{'need_id':need['id'],
            'assessment':assessment,'coalesced_needs':sorted(members),'model_calls':0})
        return True

    @staticmethod
    def evidence(need):
        appraisal=need.get('communication_adjustment')
        if not appraisal:return []
        evidence=[]
        for item in appraisal['feedback']:
            # An adopted, local appraisal is neither an objective personality
            # trait nor an invented feeling. It is about a verified speech act
            # and the effect the recipient actually reported.
            evidence.append({'source_id':'appraisal:'+appraisal['id']+':'+item['claim_id'],
                'text':'我对刚才已发出表达的情境判断：'+item['assessment']+'。这项判断来自对方这次反馈，限于这次表达。',
                'epistemic_status':'kernel_expression_appraisal',
                'expression_receipt':item['expression']['id'],'feedback_source':item['source_id'],
                'feedback_quote':item['quote'],'assessment_scope':'this_conversation'})
            original=item.get('original_question')
            if original:
                evidence.append({'source_id':original['source_id'],'text':original['quote'],
                    'epistemic_status':'recorded_interlocutor_message'})
                if original.get('evidence_gap'):
                    evidence.append({'source_id':'gap:'+appraisal['id'],
                        'text':'先前用未完成的关注和行动状态回答了感受问题；这些记录不能说明所问的感受，原问题尚未得到对应依据的回答。',
                        'epistemic_status':'kernel_observed_gap'})
                else:evidence.extend(original.get('selected_evidence',[]))
            elif item.get('feedback_kind'):
                evidence.append({'source_id':item['expression']['id'],'text':item['expression']['content'],
                    'epistemic_status':'recorded_outbound_message'})
        evidence.append({'source_id':'decision:'+appraisal['id'],
            'text':('我已把当前交流目标改为重新核对原问题与回答的对应关系，先前的其他关注仍保留在背景。'
                if appraisal['decision']=='reconsider_original_question' else
                '我已决定承接对方对刚才表达的反馈，调整这次表达，让当前交流继续；没有由此推断新的情绪、生活经历或未来承诺。'),
            'epistemic_status':'kernel_expression_adjustment'})
        return evidence
