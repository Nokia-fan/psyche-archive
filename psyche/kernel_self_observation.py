"""Read the same persisted concerns and consequences that guide action.

This is an operational self account, not a classifier of human emotions.
It cannot create a drive, an experience, or a new action by describing one.
"""
import copy
import json
import time
from psyche import dialogue_time, relational_expectation
from psyche.kernel_recall import input_receipt
from psyche import experienced_reasons


class KernelSelfObservation:
    attributes=frozenset(('feeling','current_state','current_thought','motivation','elapsed_wait','local_time','companionship_gap',
                          'object_liking','felt_closeness','thought_reason','expression_reason','repeated_expression_reason','intended_expression'))

    def __init__(self,kernel):self.k=kernel

    def applies(self,state,need):
        return (need.get('subject')==state.get('self_id') and need.get('predicate') in self.attributes
            and not need.get('internal') and need.get('domain')!='embodied_experience')

    def evidence(self,state,need):
        if not self.applies(state,need):return []
        # One situated answer keeps its observation across wording/restart.
        # A later question takes a fresh snapshot, rather than revising every
        # past answer whenever this individual's attention changes.
        snapshot=need.get('self_observation')
        if snapshot:return copy.deepcopy(snapshot['evidence'])
        with self.k.db._get_connection() as c:
            source=input_receipt(c,need['source_id'])
        if not source:return []
        session=source[0]
        observed_at=time.time();evidence=[]
        def add(text,refs,observation):
            from psyche.local_cognitive_kernel import key
            evidence.append({'source_id':'self_observation_'+key([need['id'],observation,refs,text]),
                'text':text,'epistemic_status':'kernel_observed_state','observation':observation,
                'evidence_refs':list(dict.fromkeys(r for r in refs if r)),
                'observed_at':observed_at,'performed_by':'self'})
        predicate = need.get('predicate')
        if predicate=='felt_closeness':
            from psyche.kernel_communication_affect import relationship
            peer=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
            with self.k.db._get_connection() as c:
                person=self.k.relational_affect._participant(c,session,need['source_id'],need['quote'])
            if peer and person:
                bond=relationship(state,peer,person=person,before=source[1])
                refs=[*bond['sources'],bond.get('gesture_source')]
                owner=state.get('relational_affect',{}).get('owner',{})
                if any(refs):
                    if bond['development']*bond['openness']<0:
                        text='我们的相处给我留下了两种倾向：有些接触让我愿意靠近，也有让我迟疑的地方。'
                    elif bond['development']>0 or bond['openness']>0:
                        text='从我们先前的相处看，我比原来更愿意接近你。'
                    elif bond['development']<0 or bond['openness']<0:
                        text='从我们先前的相处看，我现在接近你时更谨慎。'
                    else:
                        text='我记得我们相处过；这段经历还看不出亲近意愿有明确变化。'
                    if bond['boundary_sources']:
                        text+='我也记得你表达过的界限。'
                    add(text,refs,'experienced_closeness')
                    evidence[-1]['relationship']=bond
                elif owner.get('person')==person and owner.get('source_id'):
                    add('我本来就有亲近你的倾向。关于后来相处带来的变化，我还没有足够的记录。',
                        [owner['source_id']],'configured_closeness')
            need['self_observation']={'observed_at':observed_at,'owner':'kernel','evidence':copy.deepcopy(evidence)}
            return evidence
        if predicate=='intended_expression':
            drafts=[n for n in state['needs'] if n['id']!=need['id'] and n.get('draft')
                    and n.get('mode') in ('answer','social','contact') and not n.get('expression_receipt')
                    and n.get('status')=='open' and n.get('phase')=='ready_to_express'
                    and 0<n.get('last_selected',0)<=source[1]]
            if drafts:
                chosen=max(drafts,key=lambda n:n['last_selected'])
                add('你问起时，我有一段选好但还没发出的内容：'+chosen['draft'],
                    [chosen['id'],chosen['source_id']],'retained_expression_intention')
            else:
                add('我没找到在你提问之前就已经选好、等着说的内容。',[need['source_id']],'no_retained_expression')
            need['self_observation']={'observed_at':observed_at,'owner':'kernel','evidence':copy.deepcopy(evidence)}
            return evidence
        if predicate in ('expression_reason','repeated_expression_reason'):
            with self.k.db._get_connection() as conn:
                report=experienced_reasons.expression_reason(conn,session,need,source[1])
            if report:
                text,refs,decision=report
                add(text,refs,'experienced_expression_reason')
                evidence[-1]['decision_receipt']=decision
            need['self_observation']={'observed_at':observed_at,'owner':'kernel','evidence':copy.deepcopy(evidence)}
            return evidence
        if predicate == 'object_liking':
            from psyche.kernel_preferences import object_account
            if account := object_account(self.k, state, need, session):
                text, refs, appraisal = account
                add(text, refs, 'object_liking')
                evidence[-1]['object_appraisal'] = appraisal
                need['self_observation'] = {'observed_at': observed_at, 'owner': 'kernel',
                                            'evidence': copy.deepcopy(evidence)}
            return evidence
        blank=state.get('mind_blanking',{}).get('last',{})
        if predicate in ('current_state','current_thought','thought_reason') and blank.get('source')==need['source_id']:
            add('你刚发消息时，我在放空，当时没有具体的念头。',[blank['id'],need['source_id']],'mind_blanking')
            need['self_observation']=dict(observed_at=observed_at,owner='kernel',evidence=copy.deepcopy(evidence))
            return evidence
        if predicate == 'local_time':
            add(dialogue_time.local_time(observed_at), ['clock:system'], 'local_time')
        companionship = None
        if predicate in ('feeling', 'companionship_gap'):
            peer = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
            companionship = relational_expectation.observe_companionship_state(
                state, peer, observed_at, recall=predicate == 'companionship_gap')
            if companionship:
                text, refs, appraisal = companionship
                add(text, refs, 'companionship_gap')
                evidence[-1]['companionship_appraisal'] = appraisal
        if predicate in ('feeling', 'current_state', 'elapsed_wait'):
            timed = dialogue_time.observation(state, observed_at, recall=predicate == 'elapsed_wait')
            if timed:
                text, refs, appraisal = timed
                add(text, refs, 'dialogue_time')
                evidence[-1]['temporal_appraisal'] = appraisal
            clock = state.get('dialogue_time', {})
            episode = clock.get('wait') or clock.get('last_wait', {})
            if timed and predicate in ('current_state', 'feeling'):
                kinds = ('body_notice',) if predicate == 'feeling' else ('recall','number_association','topic_association')
                event = next((e for e in reversed(episode.get('attention', {}).get('history', []))
                              if e['kind'] in kinds), None)
                if event:
                    add('刚才等消息时，' + event['text'].removeprefix('等消息的时候，'),
                        [episode['source'], *event['refs']], 'waiting_attention')
        if predicate in ('elapsed_wait', 'local_time', 'companionship_gap'):
            if evidence:
                need['self_observation'] = {'observed_at':observed_at, 'owner':'kernel',
                                            'evidence':copy.deepcopy(evidence)}
            return evidence
        if predicate=='feeling':
            from psyche.kernel_communication_affect import (FRUSTRATION_HALF_LIFE_SECONDS, bound_participant,
                frustration, latest_appraised_feedback)
            bound = bound_participant(self.k, session)
            exchange = latest_appraised_feedback(state, peer, received_before=source[1] or observed_at,
                                                  bound_person=bound)
            if exchange:
                mood = self.k.orch.situation_engine.store.load_affect_state(observed_at)
                add(mood.self_report(), [exchange['source'], exchange['target'], exchange['mood']['ledger_id']],
                    'experienced_communication_affect')
                evidence[-1]['mood'] = mood.to_dict()
                evidence[-1]['feedback_kind'] = exchange['kind']
            obstruction = frustration(state, peer, observed_at, bound_person=bound,
                                      received_before=source[1] or observed_at)
            if obstruction['level'] >= .04:
                add('同一个问题几次没说清楚，我还有一点烦躁。', obstruction['sources'],
                    'experienced_frustration')
                evidence[-1]['frustration'] = obstruction
            elif (resolution := obstruction['resolved']) and observed_at - resolution['at'] < FRUSTRATION_HALF_LIFE_SECONDS:
                add('这次回应终于被确认说清楚了，刚才反复受阻带来的烦躁缓了下来。',
                    [resolution['source'], resolution['target'], *resolution['resolved_sources']],
                    'experienced_frustration_relief')
                evidence[-1]['frustration'] = obstruction
            elif exchange and '烦躁' in need.get('quote', ''):
                add('这会儿没有反复受阻带来的那种烦躁。', [exchange['source'], exchange['target']],
                    'no_active_frustration_from_repeated_obstruction')
                evidence[-1]['frustration'] = obstruction
            recalled=self.k.relational_affect.internal_feeling(session,observed_at,source_id=need['source_id'])
            if recalled:
                feeling=recalled['feeling']
                if feeling['pleasure'] and feeling['discomfort']:
                    description='有一点愉快，也有一点不舒服'
                elif feeling['discomfort']:
                    description='有一点不舒服'
                elif feeling['pleasure']:
                    description='有一点愉快'
                else:
                    description='心里还有一点波动'
                add('刚才的回想让我'+description+'。',[recalled['id'],*recalled['evidence_refs']],'internal_affect')
                evidence[-1].update(feeling=feeling,appraisal_id=recalled['id'])
            feeling=self.k.relational_affect.self_evidence(session,state,need['source_id'],observed_at)
            if feeling is not None:
                pleasure, discomfort = feeling['pleasure'], feeling['discomfort']
                if pleasure >= 0.15 and discomfort >= 0.15:
                    text='和你这段交流让我有些愉快，同时也感到一点不自在。'
                elif pleasure >= 0.15:
                    text='和你这段交流让我觉得愉快。'
                elif discomfort >= 0.15:
                    text='和你这段交流让我有点不自在。'
                elif feeling['arousal'] >= 0.15:
                    text='这段交流还牵动着我，一时说不清是什么感受。'
                else:
                    text='这段交流带来的情绪现在已经淡下来了。'
                latest=state['relational_affect_latest']
                add(text,[latest['id'],latest['interpretation'].get('clarifies')],'relational_affect')
                evidence[-1].update(feeling=feeling, interaction_disposition=latest['choice'],appraisal_id=latest['id'])
            if not evidence:return []
            need['self_observation']={'observed_at':observed_at,'owner':'kernel',
                'evidence':copy.deepcopy(evidence),'epistemic_status':'operational_internal_affect' if exchange or recalled or timed or companionship else 'operational_relational_affect'}
            return evidence
        home=self.k.continuity.home(session)
        own=state if home==session else self.k.state(home)
        # Read retained aims, not the scalar tension or persona's adjectives.
        candidates=[]
        for context in ([state] if own is state else [state,own]):
            for root in context['needs']:
                if root.get('mode') not in ('inquiry','relational','work'):continue
                if root.get('status') not in ('open','waiting','blocked'):continue
                if root.get('driving_concern') or root.get('verified_receipt'):continue
                if root.get('wait_reason') in ('interest_no_longer_supported','retained_authored_work','aim_already_met'):continue
                if root.get('last_selected',0)>observed_at:continue
                topic=context['entities'].get(root.get('topic'),{}).get('name')
                if not topic or not root.get('source_id'):continue
                # Preserve actual selection recency; an open aim precedes a
                # dormant one, without inventing an investment score.
                candidates.append((root.get('status')=='open',root.get('last_selected',0),root['id'],context,root,topic))
        focus=max(candidates,key=lambda x:x[:3]) if candidates else None
        if focus and predicate not in ('current_thought','thought_reason'):
            _,_,_,context,root,topic=focus
            waiting=root.get('wait_reason')
            if root['mode']=='inquiry':
                text='我还保留着关于“'+topic+'”的疑问。'
            elif root['mode']=='relational':
                peer=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
                text=('我们相处时留下的一些事情，我还记着。' if root.get('topic')==peer else
                    '与“'+topic+'”有关的相处经历，我还记着。')
            else:text='我还留着与“'+topic+'”有关的创作打算。'
            if waiting=='no_untried_contact':text+='目前还没有新的可用线索，暂时没有继续探索。'
            elif waiting=='no_supported_investment':text+='目前还没找到值得继续尝试的办法，先保留着。'
            elif root['status']=='blocked':text+='这件事现在受阻，还没有完成。'
            elif root['status']=='waiting':text+='眼下先保留着，暂时没有继续推进。'
            else:text+='这个方向还没有结束。'
            add(text,[root['id'],root['source_id']],'retained_concern')
            episodes=own.get('primary',{}).get('episodes',{})
            needs={n['id']:n for n in context['needs']}
            relevant=[]
            for eid,e in episodes.items():
                member=needs.get(e.get('need_id'))
                if not member or self.k.concerns.root(member)!=root['id']:continue
                if e.get('status')!='integrated' or not e.get('receipt_id') or e.get('created_at',0)>observed_at:continue
                if e.get('kind') not in ('read','seek_source','reflect','prepare','compose'):continue
                relevant.append((e.get('created_at',0),eid,e))
            if relevant:
                _,eid,e=max(relevant,key=lambda x:x[:2])
                outcome=e.get('outcome');gain=e.get('reassessed_gain',e.get('measured_gain',0))
                if outcome in ('understood_observation','question_progress_from_discovery'):
                    text=('上一次接触给这个问题带来了新线索。' if gain else '上一次接触还没有给这个问题带来新的有效线索。')
                elif outcome=='sourced_experience_comparison':text='我已经对照过相关的前后经历，更新了自己的理解。'
                elif outcome in ('verified_recoverable_work','verified_authored_work'):text='相关的整理已经保存并核对过。'
                elif outcome in ('preparation_attempt_failed','preparation_unfinished'):text='上一次整理没有完成，这个结果还需要面对。'
                else:text=None
                if text:add(text,[eid,e['receipt_id'],root['id']],'experienced_consequence')
        if predicate in ('current_thought','thought_reason','motivation','current_state') and (not focus or predicate in ('current_thought','thought_reason')):
            with self.k.db._get_connection() as c:
                # Language intake can take time. Constrain the remembered act to
                # the instant the question arrived, before it shifted attention.
                cutoff=source[1]
                prior=c.execute("""SELECT id,kind,detail_json,created_at FROM kernel_transitions
                    WHERE session_id=? AND created_at<=? AND (kind IN ('private_study_advanced','grounded_inference_considered')
                    OR (kind='quiet_memory_shifted' AND json_type(detail_json,'$.focus')='object'))
                    ORDER BY created_at DESC,rowid DESC LIMIT 1""",(session,cutoff)).fetchone()
            if prior:
                event=json.loads(prior[2])
                recalled=event.get('focus') or {}
                description=event.get('text')
                if prior[1]=='grounded_inference_considered' and event.get('conclusion'):
                    description='检查能否从当时的材料推出「'+event['conclusion']+'」。'
                if description:
                    refs=[prior[0],event.get('source'),*event.get('sources',()),*recalled.get('sources',())]
                    if predicate=='motivation':
                        prefix='我最近自己做过的一件事是'
                    else:
                        prefix='你问起之前，我最近一次记下的念头是'
                    add(prefix+'：'+description,refs,'experienced_mental_activity')
                    evidence[-1].update(activity_kind=event.get('kind',prior[1]),activity_at=prior[3],
                                        activity_trace=event.get('operation_trace',{}))
                    if event.get('motivation_basis'):
                        evidence[-1]['decision_at_the_time']=event['motivation_basis']
                    if predicate=='thought_reason':
                        reason,refs,decision=experienced_reasons.thought_reason(event)
                        add(reason,[prior[0],*refs],'experienced_thought_reason')
                        evidence[-1]['decision_receipt']=decision
                if predicate=='motivation' and state.get('private_study') and not focus:
                    from psyche.private_study import exploration_appraisal
                    engine=getattr(self.k.orch,'id_engine',None)
                    if engine and 'native_attention_persistence' in state:
                        choice=exploration_appraisal(state,engine.state.drives,state['native_attention_persistence'],observed_at)
                        aims={'solve_game':'试试另一种取法，看看原来的规律还成立吗',
                              'compose_phrase':'试着续写一个乐句','study_reading':'再读一点关于'+str(choice.get('topic') or '这个问题')+'的材料',
                              'compare_readings':'比较读过的材料之间有什么联系'}
                        aim=aims.get(choice.get('kind'))
                        if aim and choice['eligible']:
                            add('照我现在的兴趣，我倾向于'+aim+'。',[prior[0],need['source_id']],'current_inclination')
                            evidence[-1]['decision_basis']=choice
                        elif not choice['eligible']:
                            add('此刻另开一件事的意愿还不强。',[prior[0],need['source_id']],'current_inclination')
                            evidence[-1]['decision_basis']=choice
        if predicate=='current_state' and not evidence:
            add('此刻我把注意转回了我们这段交流。',[need['source_id']],'current_attention')
        snapshot={'observed_at':observed_at,'owner':'kernel','home':home,
            'state_versions':{session:state['version'],home:own['version']},
            'focus_id':focus[4]['id'] if focus else None,'evidence':copy.deepcopy(evidence),
            'epistemic_status':'operational_self_observation_not_human_emotion'}
        need['self_observation']=snapshot
        return evidence
