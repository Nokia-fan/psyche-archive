"""Social cognition over the same symbols, needs and transition journal.

Language supplies attributed meanings; graph traversal, investment, expression
selection and receipt integration remain local. Association is not proof.
"""
import hashlib
import json
import time
from collections import deque
from models.schemas import ExpressionIntent
from psyche.kernel_native_foundation import active_relation, legacy_persona, present


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]


class SocialCognition:
    def __init__(self,kernel):
        self.kernel=kernel

    def restore_history_context(self):
        """Recalled events supply associations, not a new social encounter.

        Earlier kernel versions could create expression needs while importing
        those events. Retain their understanding and source graph, withdraw only
        the outstanding expression. Delivery receipts are never rewritten.
        """
        k=self.kernel
        with k.db._get_connection() as conn:
            rows=conn.execute("SELECT session_id,source_id FROM kernel_inputs WHERE origin='historical_external'").fetchall()
        sources={}
        for row in rows:sources.setdefault(row['session_id'],set()).add(row['source_id'])
        for session,history in sources.items():
            state=k.state(session);changed=[]
            for source in list(state.get('social_material',{})):
                if source in history:
                    state['social_material'].pop(source);changed.append(source)
            for need in state['needs']:
                if need.get('mode')=='social' and need['source_id'] in history and need['status'] not in ('satisfied','superseded'):
                    k.supersede(need,'historical_context_restored')
                    need['resolution']='association_retained_without_replaying_encounter'
                    changed.append(need['id'])
            if changed:k.save(session,state,'historical_expression_context_restored',{'items':changed})

    def persona(self):
        card=self.kernel.orch.ego.personality
        return {'self_concept':card.self_concept,'emotional_style':card.emotional_style}

    def local_persona(self,session):
        from psyche.local_symbolization import PERSONA_CONTRACT
        state=self.kernel.state(session)
        if present(state):
            return None
        card=self.persona()
        stored=legacy_persona(state)
        if stored.get('digest')==digest(card) and (stored.get('voice_contract')==PERSONA_CONTRACT or not card['emotional_style']):
            return None
        # Appearance is retained in the canonical card, but irrelevant to this
        # local question of relationships and interpersonal dispositions.
        text=card['self_concept']
        relevant=[line for line in text.splitlines() if not line.startswith('【形象认知】')]
        return {'source':'personality_card','self_concept':'\n'.join(relevant),
                'emotional_style':card['emotional_style']}

    def import_legacy(self,session):
        """Reuse scoped episode concepts without inventing personal preferences."""
        from psyche.local_cognitive_kernel import key
        k=self.kernel;state=k.state(session)
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        if not person:return
        with k.db._get_connection() as conn:
            rows=conn.execute('''SELECT m.*,i.content FROM qq_episodic_memory m
                JOIN session_bindings s ON s.bot_account=m.bot_account AND s.sender_id=m.sender_id
                JOIN inbound_events i ON i.event_id=m.event_id
                WHERE s.internal_session_id=?''',(session,)).fetchall()
        imported=state.setdefault('imported_episode_ids',[]);new=[]
        for row in rows:
            if row['event_id'] in imported:continue
            concepts=json.loads(row['concepts_json']);links=json.loads(row['links_json'])
            def entity(label):
                eid='object_'+key(['concept',label])
                state['entities'].setdefault(eid,{'id':eid,'kind':'concept','name':label,'source_id':row['event_id']})
                return eid
            base={'mode':'reported','status':'active','source_id':row['event_id'],
                  'source_kind':'legacy_model_annotation','call_id':'legacy:'+row['extraction']}
            for concept in concepts:
                state['relations'].append({**base,'subject':person,'predicate':'discussed','value':entity(concept)})
            for link in links:
                if len(link)==3 and link[1]=='related':
                    state['relations'].append({**base,'subject':entity(link[0]),'predicate':'associated_with','value':entity(link[2])})
            imported.append(row['event_id']);new.append(row['event_id'])
        if new:k.save(session,state,'legacy_symbols_imported',{'source_ids':new,'preferences_inferred':False})

    @staticmethod
    def active(state,predicate=None):
        return [r for r in state['relations'] if active_relation(state, r)
                and (predicate is None or r['predicate']==predicate)]

    def integrate(self,state,text,source_id,call_id):
        # These fields were already sourced and validated by the kernel.
        relations=self.active(state)
        self_id=state.get('self_id')
        values={r['value'] for r in relations if r['subject']==self_id and r['predicate']=='values'
                and isinstance(r['value'],str)}
        if not values.intersection({'understanding','connection'}):return []
        edges=[r for r in relations if r['predicate']=='associated_with' and isinstance(r['value'],str)
               and r['value'] in state['entities']]
        current=[r for r in edges if r['source_id']==source_id]
        interests=[r for r in relations if r['predicate'] in ('interested_in','discussed') and isinstance(r['value'],str)]
        formed=[]
        for interest in interests:
            person=state['entities'].get(interest['subject'],{})
            if person.get('role')!='interlocutor':continue
            for recent in current:
                path=self.path(edges,recent['subject'],interest['value'])
                if not path:continue
                evidence=list(dict.fromkeys([source_id,interest['source_id']]+[r['source_id'] for r in path]))
                nid='social_'+digest([source_id,interest['subject'],interest['value']])
                if any(n['id']==nid for n in state['needs']):continue
                need={'id':nid,'subject':interest['subject'],'predicate':'shared_understanding',
                      'mode':'social','expected':None,'source_id':source_id,'call_id':call_id,
                      'quote':text,'status':'open','phase':'reflect','last_selected':0,'failures':[],
                      'topic':interest['value'],'association_path':path,'evidence_refs':evidence,
                      'topic_basis':interest['predicate'],
                      'motivation':'understanding' if 'understanding' in values else 'connection',
                      'depends_on':[]}
                state['needs'].append(need);formed.append(nid)
        return formed

    @staticmethod
    def path(edges,start,target):
        queue=deque([(start,[])])
        seen={start}
        while queue:
            node,path=queue.popleft()
            if node==target and path:return path
            if len(path)>=3:continue
            for edge in edges:
                other=edge['value'] if edge['subject']==node else edge['subject'] if edge['value']==node else None
                if other and other not in seen:
                    seen.add(other);queue.append((other,path+[edge]))
        return None

    def preference(self,state,person):
        preferences=[r for r in self.active(state,'expression_preference') if r['subject']==person]
        return preferences[-1]['value'] if preferences else 'unspecified'

    def interpret_preference_scope(self,session,source,text):
        payload=json.loads(text)
        def validate(proposal):
            if not isinstance(proposal,dict) or proposal.get('scope') not in ('encounter','persistent','unclear'):
                raise ValueError('preference_scope_shape')
            if not isinstance(proposal.get('quote'),str) or not proposal['quote'] or proposal['quote'] not in payload['text']:
                raise ValueError('preference_scope_source')
        prompt='''只解释给定交流偏好的作用范围，不决定是否说话、不改偏好、不写回复。输出JSON {"scope":"encounter|persistent|unclear","quote":"逐字依据"}。encounter是当前一段交流的临时安排；persistent是以后持续适用、明确等待恢复许可的要求；不能把“先听这段讲述”扩大为永久静默。没有足够依据用unclear。'''
        return self.kernel.symbolizer._request(session,source,text,prompt,'interpret_preference_scope','background',None,200,validate)

    def adopt_preference_scope(self,session,source,proposal,call):
        k=self.kernel;state=k.state(session);record=state.get('preference_scope_requests',{}).get(source)
        if not record or record.get('status')=='interpreted':return []
        for r in state['relations']:
            if r.get('source_id')==record['source_id'] and r.get('predicate')=='expression_preference' and r['subject']==record['person']:
                r.update(scope=proposal['scope'],scope_quote=proposal['quote'],scope_call_id=call)
        record.update(status='interpreted',scope=proposal['scope'],call_id=call)
        k.save(session,state,'expression_preference_scope_understood',{'source_id':record['source_id'],'scope':proposal['scope'],'call_id':call})
        return []

    def reconcile_preference_scopes(self,session,state):
        """A local listening arrangement ends on a later substantive request.

        Persistent preferences do not expire with time or an ordinary message.
        Legacy language interpretations get a sourced, local scope review.
        """
        k=self.kernel;changed=[]
        preferences=self.active(state,'expression_preference')
        if not preferences:return changed
        with k.db._get_connection() as c:
            dates={r['source_id']:(r['at'],r['sequence']) for r in c.execute('''SELECT k.source_id,COALESCE(e.timestamp,k.created_at) at,k.rowid sequence
                FROM kernel_inputs k LEFT JOIN inbound_events e ON e.event_id=k.source_id WHERE k.session_id=?''',(session,))}
            for r in preferences:
                if r.get('scope') or r.get('value') not in ('silence','ask_first'):continue
                original=c.execute('SELECT input_json FROM local_symbolization_calls WHERE call_id=?',(r.get('call_id'),)).fetchone()
                event=c.execute('SELECT text FROM kernel_inputs WHERE source_id=?',(r['source_id'],)).fetchone()
                if not original or not event:continue
                source='preference_scope_'+digest([r['subject'],r['source_id'],r['quote']])
                if source in state.get('preference_scope_requests',{}):continue
                payload={'source_id':r['source_id'],'text':event['text'],'preference':r['value'],'quote':r['quote']}
                state.setdefault('preference_scope_requests',{})[source]={'source_id':r['source_id'],'person':r['subject'],'status':'pending'}
                k.ingest(session,source,json.dumps(payload,ensure_ascii=False),origin='preference_scope');changed.append(source)
        for r in preferences:
            if r.get('scope')!='encounter' or r['source_id'] not in dates:continue
            following=[q for q in state.get('requests',{}).values() if q['source_id']!=r['source_id']
                and dates.get(q['source_id'],(0,0))>dates[r['source_id']] and q.get('treatment')=='needs'
                and any(n['id'] in q.get('need_ids',[]) and n.get('mode')=='answer'
                    and n.get('response_kind')!='acknowledge_withdrawal' for n in state['needs'])]
            if following:
                boundary=min(following,key=lambda q:dates[q['source_id']])['source_id']
                r.update(status='expired',scope_ended_by=boundary);changed.append(r['source_id'])
        return changed

    def choose(self,state,need):
        values={r['value'] for r in self.active(state,'values') if r['subject']==state.get('self_id')}
        if not values.intersection({'understanding','connection'}):
            return {'operation':'wait_for_orientation','depends_on':[]}
        motivation='understanding' if 'understanding' in values else 'connection'
        if need['motivation']!=motivation:
            need.update(motivation=motivation,phase='reflect')
        preference=self.preference(state,need['subject'])
        if need['phase']=='reflect':return {'operation':'reflect','depends_on':[]}
        # The encounter already owns a deliberation. Feed its associations
        # into that process instead of demanding a fabricated relationship
        # label or creating a separate message for every graph path.
        if self.encounter(state,need):return {'operation':'integrate_association','depends_on':[]}
        if preference in ('silence','ask_first'):
            return {'operation':'wait_for_preference','depends_on':[],'preference':preference}
        relations=[r for r in self.active(state,'relationship')
                   if r['subject']==state.get('self_id') and r.get('value')==need['subject']]
        if preference!='welcome' and not relations:
            return {'operation':'wait_for_relationship','depends_on':[]}
        return {'operation':'express','depends_on':[]}

    @staticmethod
    def encounter(state,need):
        sources={need['source_id'],*need.get('evidence_refs',[])}
        return next((c for c in state.get('ongoing_attention',{}).values()
            if c['person']==need['subject'] and any(sources.intersection(e.get('source_ids',[])) for e in c.get('episodes',[]))),None)

    @staticmethod
    def relevant_association(state,candidate,note):
        if candidate.get('source_id') in note.get('evidence_refs',[]):return True
        labels={state['entities'].get(t,{}).get('name') for t in candidate.get('topic_ids',[])}
        return bool(labels.intersection(note['thought'].get('path',[])))

    def binding_source(self,session,entity):
        if entity.get('identity_source_id'):return entity['identity_source_id']
        # Older adopters kept the bound name but overwrote its source with
        # each new message. Recover the original binding event, not that query.
        with self.kernel.db._get_connection() as c:
            row=c.execute("SELECT detail_json FROM kernel_transitions WHERE session_id=? AND kind='participant_bound' AND json_extract(detail_json,'$.entity_id')=? ORDER BY created_at DESC LIMIT 1",
                (session,entity['id'])).fetchone()
        return json.loads(row[0])['source_id'] if row else entity.get('source_id')

    def corrected_self_identity(self, state):
        from psyche.kernel_relation_query import card_description
        if description := card_description(state):
            return '刚才我只回答了称呼。我是' + description['quote'] + '。', [description['source_id']]
        return '刚才我只回答了称呼。你想了解我是哪一种存在，还是我和你的关系？', []

    def identity_answer(self,session,state,need):
        """Answer an explicit query from grounded identity, without a planner."""
        from psyche.kernel_relation_query import IdentityQuery
        answer = IdentityQuery(self.kernel).answer(session, state, need)
        return answer['content'], list(dict.fromkeys(row['source_id'] for row in answer['evidence']))

    def answer(self,session,state,need):
        content,refs=self.identity_answer(session,state,need)
        need.update(draft=content,evidence_refs=refs,motivation='requested_answer',phase='express')
        return self.advance(session,state,need,{'operation':'express','depends_on':[]})

    def advance(self,session,state,need,choice):
        k=self.kernel
        action=choice['operation']
        if action=='integrate_association':
            concern=self.encounter(state,need)
            notes=concern.setdefault('associations',{})
            notes[need['id']]={'thought':need['thought'],'source_id':need['source_id'],
                'evidence_refs':need['evidence_refs'],'formed_at':time.time()}
            attached=[]
            for candidate in state['needs']:
                if (candidate.get('mode')=='answer' and candidate['status']=='open'
                        and candidate.get('source_id') in {s for e in concern['episodes'] for s in e['source_ids']}
                        and not candidate.get('draft') and not candidate.get('expression_frame')
                        and self.relevant_association(state,candidate,notes[need['id']])):
                    refs=candidate.setdefault('association_refs',[])
                    if need['id'] not in refs:refs.append(need['id'])
                    attached.append(candidate['id'])
            need.update(status='satisfied',phase='integrated_into_concern',resolution='association_retained_in_encounter')
            need.pop('wait_reason',None)
            k.save(session,state,'association_integrated_into_encounter',{'need_id':need['id'],
                'attached_needs':attached,'new_expression_forced':False,'relationship_invented':False})
            return {'handled':True,'action':'integrate_association','model_calls':0}
        if action=='express' and need.get('internal'):
            need.update(status='satisfied',phase='understood')
            k.save(session,state,'internal_understanding_formed',{'need_id':need['id'],
                'understanding':need.get('draft'),'expression_selected':False,'owner':'kernel'})
            return {'handled':True,'action':'form_understanding','need_id':need['id'],'model_calls':0}
        if action.startswith('wait_for_'):
            need.update(status='waiting',wait_reason=action)
            k.save(session,state,'social_wait',{'need_id':need['id'],'choice':choice})
            return {'handled':True,'action':action,'model_calls':0}
        if action=='reflect':
            labels=[]
            for edge in need['association_path']:
                for eid in (edge['subject'],edge['value']):
                    name=state['entities'].get(eid,{}).get('name',eid)
                    if name not in labels:labels.append(name)
            topic=state['entities'][need['topic']].get('name','这个问题')
            person=state['entities'][need['subject']].get('name','你')
            own=state['entities'].get(state.get('self_id'),{}).get('name','我')
            thought={'kind':'association_question','path':labels,'topic':topic,
                     'epistemic_status':'association_not_observed_causation',
                     'evidence_refs':need['evidence_refs'],'identity':own}
            # This is an explicit minimal verbalizer. It does not pretend to
            # be a second hidden LLM call or free-form human-like reasoning.
            basis='你关心的' if need.get('topic_basis')=='interested_in' else '此前谈过的'
            content=f'{person}，我把这次经历里的“'+ '—'.join(labels)+f'”联系到了{basis}“{topic}”。'
            content+=f'这条联系对你意味着什么？我还不能把联想当成事实。' if need['motivation']=='understanding' else '想把这个联系告诉你；它仍只是一个联想。'
            need.update(phase='express',thought=thought,draft=content)
            k.save(session,state,'social_reflection',{'need_id':need['id'],'thought':thought,'owner':'kernel'})
            return {'handled':True,'action':'reflect_association','thought':thought,'model_calls':0}
        verification=need.get('predicate')=='interpretation_check'
        from psyche.kernel_perspective import contact_open
        if verification and not contact_open(k,session,state,need):
            need.update(status='waiting',phase='consider',wait_reason='relational_context')
            k.save(session,state,'verification_retained',{'need_id':need['id']})
            return {'handled':True,'action':'retain_verification','model_calls':0}
        intent_id='expression_'+digest([session,need['id'],need['expression_version']]) if need.get('expression_version') else 'expression_'+digest([session,need['id']])
        origin=need.get('expression_origin') or ('kernel_requested' if need.get('mode') in ('answer','commitment') else 'kernel_autonomous')
        with k.db._get_connection() as conn:
            binding=conn.execute('SELECT * FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
        if not binding:
            need.update(status='blocked',gap={'kind':'missing_expression_binding'})
            k.save(session,state,'expression_gap',{'need_id':need['id']})
            return {'handled':True,'action':'retain_expression_gap','model_calls':0}
        if binding['channel']=='web':
            with k.db._get_connection() as conn:
                exists=conn.execute('SELECT 1 FROM messages WHERE message_id=?',(intent_id,)).fetchone()
            if not exists:
                k.db.add_message(session,'assistant',need['draft'],message_id=intent_id,
                    metadata={'expression_origin':origin,'need_id':need['id'],'fact_refs':need['evidence_refs']})
            receipt={'state':'stored','message_id':intent_id,'real_platform_delivery':False}
            need.update(status='satisfied',phase='expressed')
            if verification:
                need.update(status='waiting',phase='await_verification',wait_reason='verification_answer')
        elif binding['channel']=='qq':
            intent=ExpressionIntent(intent_id=intent_id,cycle_id=need['id'],source_event_id=need['source_id'],
                target=binding['sender_id'],content=need['draft'],fact_refs=need['evidence_refs'],
                metadata={'expression_origin':origin,'source_session':session,'need_id':need['id'],
                          'primary_episode':need.get('primary_episode')})
            k.db.save_expression_intent_if_absent(intent)
            receipt={'state':'queued','intent_id':intent_id,'real_platform_delivery':False}
            need.update(status='waiting',phase='await_receipt')
        else:
            need.update(status='blocked',gap={'kind':'unsupported_expression_channel'})
            receipt={'state':'unsupported_channel'}
        need['expression_receipt']=receipt
        for member in state['needs']:
            if member.get('conversation_leader')==need['id'] and member.get('phase')=='coalesced':
                member.update(status=need['status'],phase=need['phase'],expression_receipt=dict(receipt),
                    draft=need['draft'],served_by=need['id'])
        k.save(session,state,'expression_selected',{'need_id':need['id'],'owner':'kernel','receipt':receipt,
              'motivation':need['motivation'],'evidence_refs':need['evidence_refs'],'primary_episode':need.get('primary_episode')})
        return {'handled':True,'action':'express','content':need['draft'],'receipt':receipt,'model_calls':0}

    def reconcile(self,session):
        k=self.kernel;state=k.state(session);changed=[]
        changed.extend(self.reconcile_preference_scopes(session,state))
        notes={nid:item for concern in state.get('ongoing_attention',{}).values() for nid,item in concern.get('associations',{}).items()}
        for need in state['needs']:
            refs=need.get('association_refs',[])
            relevant=[r for r in refs if r in notes and self.relevant_association(state,need,notes[r])]
            if refs==relevant or need.get('expression_receipt'):continue
            need['association_refs']=relevant
            if need.get('draft'):need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],'reason':['unrelated_association_context']})
            if k.symbolizer.jobs:k.symbolizer.jobs.reject(need.get('realization_call'))
            for field in ('draft','draft_signature','expression_frame','reviewed_expression'):need.pop(field,None)
            need.update(phase='consider',retry_after=0)
            k.save(session,state,'association_context_revised',{'need_id':need['id'],'removed_refs':list(set(refs)-set(relevant)),
                'association_memory_retained':True})
        for need in state['needs']:
            if need.get('mode') not in ('social','answer','attention','commitment') or need['status']!='waiting':continue
            if need.get('predicate')=='interpretation_check' and need.get('wait_reason')=='relational_context':
                encounter=state.get('perspective_encounters',{}).get(need.get('perspective_episode'),{})
                from psyche.kernel_perspective import contact_open
                if (encounter.get('decision')=='verify' and not need.get('expression_receipt')
                        and contact_open(k,session,state,need)):
                    need.update(status='open',phase='consider',wait_reason=None)
                    changed.append(need['id'])
                continue
            if need.get('phase')=='coalesced':
                leader=next((n for n in state['needs'] if n['id']==need.get('conversation_leader')),None)
                if not leader or leader['status']=='superseded':
                    need.update(status='open',phase='consider');need.pop('conversation_leader',None);changed.append(need['id'])
                elif leader['status']=='blocked':
                    need.update(status='blocked',gap=leader.get('gap',{'kind':'expression_failed'}));changed.append(need['id'])
                continue
            if need.get('phase') in ('await_receipt','await_delivery'):
                intent=k.db.get_expression_intent(need['expression_receipt']['intent_id'])
                if intent and intent.status=='accepted' and need.get('mode')!='commitment':
                    # The speech act reached the platform. Its audience's
                    # response remains a different experience, not a fabricated
                    # read/relationship receipt or another pending send.
                    if need.get('phase')=='await_delivery':continue
                    need.update(status='waiting',phase='await_delivery',delivery_status='accepted',
                        expression_receipt={**need['expression_receipt'],**(intent.delivery_receipt or {}),
                            'state':'accepted','audience_observed':False})
                    changed.append(need['id']);continue
                if intent and intent.status in ('delivered','simulated','failed','cancelled'):
                    need['delivery_status']=intent.status
                    need['status']='satisfied' if intent.status=='delivered' else 'blocked'
                    if need.get('predicate')=='interpretation_check' and intent.status=='delivered':
                        need.update(status='waiting',phase='await_verification',wait_reason='verification_answer')
                    need['expression_receipt']=intent.delivery_receipt or {'state':intent.status}
                    changed.append(need['id'])
            elif need.get('mode')=='commitment' or need.get('mode')=='answer' and need.get('predicate') not in ('name','identity','relationship'):
                continue
            elif self.choose(state,need)['operation'] in ('express','reflect','integrate_association'):
                need['status']='open';changed.append(need['id'])
        if changed:k.save(session,state,'social_conditions_changed',{'needs':changed})
