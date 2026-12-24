"""Persistent interests in encounters, independently of message/reply turns.

Language labels material. The kernel integrates it, compares it with previous
encounters, invests in an expression or other work, and can return when its own
later observation changes what it has to say. No timer manufactures a thought.
"""
import time
from psyche.kernel_native_foundation import ready as orientation_ready


def update_understanding(concern,claims):
    """Compare a property's complete adopted content, independent of row order."""
    from psyche.local_cognitive_kernel import key
    grouped={};meaning_keys=[];novel=[];unshared=[]
    for claim in claims:
        scope=[claim.get('context',{}),claim.get('state_scope')]
        fingerprint=key([claim['subject'],claim['predicate'],claim['value'],claim.get('attribution'),*scope])
        slot=key([claim['subject'],claim['predicate'],claim.get('attribution'),*scope])
        grouped.setdefault(slot,[]).append((fingerprint,claim))
        meaning_keys.append(fingerprint)
        if fingerprint not in concern.get('expressed',[]):unshared.append(fingerprint)
    for slot,items in grouped.items():
        old=concern.setdefault('current_meanings',{}).get(slot,[])
        old={old} if isinstance(old,str) else set(old)
        for fingerprint,claim in items:
            if fingerprint not in old:
                concern.setdefault('seen',{})[fingerprint]={'claim_id':claim['id'],'source_id':claim['source_id']}
                novel.append(claim['id'])
        concern['current_meanings'][slot]=sorted({f for f,_ in items})
    return novel,unshared,meaning_keys


class KernelAttention:
    def __init__(self,kernel):self.k=kernel

    def choose(self,state,need):
        return {'operation':'integrate_encounter','depends_on':[]}

    def advance(self,session,state,need,*,integrate_without_orientation=False):
        from psyche.local_cognitive_kernel import key
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),need['subject'])
        cid='attention_'+key([state.get('self_id'),person])
        concern=state.setdefault('ongoing_attention',{}).setdefault(cid,{'person':person,'seen':{},'episodes':[],
            'topics':[],'shared_knowledge':[],'purpose':'understand_and_relate','created_at':time.time()})
        members=[n for n in state['needs'] if n.get('mode')=='attention' and n['status']=='open']
        if not orientation_ready(state) and not integrate_without_orientation:
            for member in members:member.update(status='waiting',wait_reason='persona_orientation')
            self.k.save(session,state,'encounter_retained_for_orientation',{'needs':[n['id'] for n in members]})
            return {'handled':True,'action':'retain_encounter','model_calls':0}
        sources={n['source_id'] for n in members}
        claims=[a for a in state.get('assertions',[]) if a.get('source_id') in sources and a['status']=='active']
        novel,unshared,meaning_keys=update_understanding(concern,claims)
        material='\n'.join(n['quote'] for n in members)
        topics={e['id'] for e in state['entities'].values() if e.get('kind')=='concept' and
                (e.get('source_id') in sources or (e.get('name') and e['name'] in material))}
        for r in self.k.social.active(state,'interested_in'):
            if r['subject']==person and r.get('source_id') in sources:topics.add(r['value'])
        # Preserve the objects supplied by each interpreted encounter. Later
        # references may use a pronoun or a different surface form, and an
        # entity's latest source must not erase its earlier encounter grounds.
        topic_sources=concern.setdefault('topic_sources',{})
        for topic in topics:
            refs={state['entities'].get(topic,{}).get('source_id')}&sources
            refs.update(r['source_id'] for r in self.k.social.active(state)
                if r.get('source_id') in sources and r['subject']==person and r.get('value')==topic)
            topic_sources[topic]=list(dict.fromkeys(topic_sources.get(topic,[])+sorted(refs)))
        new_topics=topics-set(concern['topics']);concern['topics']=list(dict.fromkeys(concern['topics']+sorted(topics)))
        concern['followup_suspended']=False
        concern['closed_topics']=[t for t in concern.get('closed_topics',[]) if t not in topics]
        own=state.get('self_id');orientation=[r for r in self.k.social.active(state,'values') if r['subject']==own
            and r['value'] in ('understanding','connection')]
        preference=self.k.social.preference(state,person)
        gain=bool(novel or new_topics)
        # Material novelty is measured against this individual's integrated
        # experiences, not a counter incremented by each incoming message.
        motive='share_new_understanding' if (gain or unshared) and orientation else None
        if preference in ('silence','ask_first'):motive=None
        from psyche.kernel_encounter_affect import appraise, selected_meaning
        affect=appraise(self.k,state,need,claims,novel=novel,preference=preference,session=session)
        if affect and affect['decision']=='retain_for_later':motive=None
        appraisal={'source_ids':sorted(sources),'new_claim_ids':novel,'new_topics':sorted(new_topics),
            'orientation_sources':[r['source_id'] for r in orientation],
            'meaning_keys':meaning_keys,'unshared_meanings':unshared,
            'change':'new_understanding' if gain else 'already_understood',
            'selected':'express' if motive else 'continue_other_work',
            'own_understanding':('这次接触增加了已记录的对象信息。' if gain else '这次没有增加新的对象信息。'),
            'own_intention':('考虑把尚未表达的理解与对方交流。' if motive else '当前继续其他工作。')}
        if affect:
            appraisal['affective_decision']=affect['decision']
            feeling=selected_meaning(affect)
            if feeling:appraisal['own_feeling']=feeling
        concern['episodes'].append(appraisal);concern['appraisal']=appraisal
        concern['last_material']='\n'.join(n['quote'] for n in members)
        concern['last_sources']=sorted(sources)
        for member in members:
            member.update(attention_concern=cid,appraisal=appraisal)
            if affect:member['affective_basis']=affect
            if member['id']!=need['id']:
                member.update(status='waiting',phase='coalesced',conversation_leader=need['id'])
        if motive:
            need.update(mode='answer',phase='consider',response_kind='acknowledge_experience' if any(n.get('response_kind')=='acknowledge_experience' for n in members) else 'continue_conversation',
                claim_ids=[a['id'] for a in claims],topic_ids=sorted(topics),
                conversation_members=[n['id'] for n in members if n['id']!=need['id']],
                motivation=motive,expression_origin='kernel_encounter_decision')
            need['association_refs']=[nid for nid,item in concern.get('associations',{}).items()
                if set(item['thought'].get('path',[])).intersection(state['entities'].get(t,{}).get('name') for t in topics)]
            self.join_applied_closures(session,state,need,sources)
        else:
            for member in members:member.update(status='satisfied',phase='integrated_without_expression')
        self.k.save(session,state,'encounter_appraised',{'concern_id':cid,'need_ids':[n['id'] for n in members],
            'appraisal':appraisal,'owner':'kernel','model_calls':0})
        return {'handled':True,'action':'integrate_encounter','decision':appraisal['selected'],'appraisal':appraisal,'model_calls':0}

    def join_applied_closures(self,session,state,need,sources):
        """An applied closure and subsequent encounter can share one expression.

        Closing the old topic is retained as an actual decision. A delayed
        acknowledgement must not appear later as closing the new conversation.
        """
        with self.k.db._get_connection() as c:
            dates={r[0]:(r[1],r[2]) for r in c.execute('SELECT source_id,created_at,rowid FROM kernel_inputs WHERE session_id=?',(session,))}
        latest=max((dates.get(s,(0,0)) for s in sources),default=(0,0))
        joined=set(need.get('conversation_members',[]))
        for old in state['needs']:
            if (old.get('response_kind')!='acknowledge_withdrawal' or old.get('status')!='open'
                    or old.get('expression_receipt') or old.get('source_id') in sources):continue
            applied=state.get('encounter_closures_applied',{}).get(old.get('source_id'))
            if not applied or not (0,0)<dates.get(old['source_id'],(0,0))<latest:continue
            old.update(status='waiting',phase='coalesced',conversation_leader=need['id'])
            joined.add(old['id'])
        need['conversation_members']=sorted(joined)

    def reconcile(self,session):
        """Revisit a shared concern after our own actual contact, without input."""
        from psyche.local_cognitive_kernel import key
        k=self.k;state=k.state(session)
        resumed=[]
        if orientation_ready(state):
            for need in state['needs']:
                if need.get('mode')=='attention' and need.get('wait_reason')=='persona_orientation':
                    need.update(status='open');need.pop('wait_reason');resumed.append(need['id'])
        if resumed:k.save(session,state,'encounter_orientation_available',{'needs':resumed})
        if not state.get('ongoing_attention'):return
        # An evolving encounter is one continuing context. Do not leave an
        # independent canned acknowledgement waiting for every earlier clause.
        # Explicit questions, commitments and already dispatched speech retain
        # their own obligations; only unsent conversational appraisals join.
        groups={}
        for n in state['needs']:
            if (n.get('response_kind') in ('continue_conversation','acknowledge_experience')
                    and n['status']=='open' and n.get('attention_concern') and not n.get('expression_receipt')):
                groups.setdefault(n['attention_concern'],[]).append(n)
        joined=[]
        for cid,group in groups.items():
            with k.db._get_connection() as c:
                dates={r[0]:r[1] for r in c.execute('SELECT source_id,created_at FROM kernel_inputs WHERE session_id=?',(session,))}
            leader=max(group,key=lambda n:(dates.get(n['source_id'],0),state['needs'].index(n)))
            previous_members=set(leader.get('conversation_members',[]))
            self.join_applied_closures(session,state,leader,{n['source_id'] for n in group})
            if len(group)<2 and set(leader['conversation_members'])==previous_members:continue
            members=set(leader.get('conversation_members',[]))
            for n in group:
                members.update(n.get('conversation_members',[]))
                if n is leader:continue
                members.add(n['id']);n.update(status='waiting',phase='coalesced',conversation_leader=leader['id'])
            members.discard(leader['id']);leader['conversation_members']=sorted(members)
            if leader.get('draft'):leader.setdefault('unadopted_expressions',[]).append({'text':leader['draft'],'reason':['encounter_continued_before_expression']})
            for field in ('draft','draft_signature','expression_frame','reviewed_expression','expression_mismatch'):leader.pop(field,None)
            leader.update(phase='consider',retry_after=0)
            joined.append({'leader':leader['id'],'members':sorted(members),'concern':cid})
        if joined:k.save(session,state,'unexpressed_encounter_joined',{'groups':joined,'explicit_requests_preserved':True})
        home=k.continuity.home(session);own_state=state if home==session else k.state(home)
        formed=[];changed=False;own_changed=False
        person=next((e for e in state['entities'].values() if e.get('role')=='interlocutor'),{})
        with k.db._get_connection() as c:
            binding=c.execute('SELECT channel FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
        local_audience=bool(binding and binding['channel']=='web') or person.get('binding_role')=='owner'
        # Reconsider intentions when their actual curiosity basis is withdrawn;
        # retain observations and rejected intentions rather than erase history.
        withdrawn=[]
        unsupported=[n for n in own_state['needs'] if n.get('mode')=='inquiry' and n.get('wait_reason')=='interest_no_longer_supported']
        for need in state['needs']:
            if need.get('response_kind')!='share_learning' or need['status'] in ('superseded','satisfied') or need.get('expression_receipt'):continue
            basis=[n for n in own_state['needs'] if n.get('mode')=='inquiry' and
                (n['id']==need.get('origin_inquiry') or not need.get('origin_inquiry') and own_state['entities'].get(n['topic'],{}).get('name','\0') in need.get('quote',''))]
            for inquiry in basis:
                item=next((v for v in inquiry.get('knowledge',{}).values() if v['receipt_id']==need.get('source_id')),None)
                concern=state.get('ongoing_attention',{}).get(need.get('attention_concern'))
                if item and concern:
                    revised,queued=k.referents.prepare_expression(home,own_state,need,concern,inquiry,item)
                    changed|=revised;own_changed|=queued
            if basis and not any(v['receipt_id']==need.get('source_id') for n in basis for v in k.continuity.focused_knowledge(own_state,n).values()):
                k.supersede(need,'no_current_question_evidence');withdrawn.append(need['id']);changed=True
                continue
            if any(need.get('origin_inquiry')==n['id'] or (need.get('source_id') in {v['receipt_id'] for v in n.get('knowledge',{}).values()}
                and own_state['entities'][n['topic']]['name'] in need.get('quote','')) for n in unsupported):
                k.supersede(need,'curiosity_basis_withdrawn');withdrawn.append(need['id']);changed=True
        for cid in state.get('ongoing_attention',{}):
            pending=[n for n in state['needs'] if n.get('attention_concern')==cid and n.get('response_kind')=='share_learning'
                and n['status']=='open' and not n.get('expression_receipt')]
            pending.sort(key=lambda n:(not bool(n.get('draft')),n.get('last_selected',0),n['id']))
            for n in pending[1:]:
                k.supersede(n,pending[0]['id']);n['coalesced_for_attention']=True;changed=True
        for need in state['needs']:
            cid=need.get('attention_concern');receipt=need.get('expression_receipt',{})
            if cid not in state['ongoing_attention'] or not receipt:continue
            intent=k.db.get_expression_intent(receipt['intent_id']) if receipt.get('intent_id') else None
            if receipt.get('state')!='stored' and not (intent and intent.status in ('accepted','delivered')):continue
            concern=state['ongoing_attention'][cid];old=concern.setdefault('expressed',[])
            if need.get('understanding_delta'):
                unit=need['understanding_delta']['unit']
                if unit not in concern.setdefault('understood_units',[]):concern['understood_units'].append(unit);changed=True
            for meaning in need.get('appraisal',{}).get('meaning_keys',[]):
                if meaning not in old:old.append(meaning);changed=True
        for cid,concern in state['ongoing_attention'].items():
            if concern.get('followup_suspended'):continue
            if k.social.preference(state,concern['person']) in ('silence','ask_first'):continue
            if any(n.get('attention_concern')==cid and n.get('response_kind')=='share_learning' and n['status']=='open'
                   and not n.get('expression_receipt') for n in state['needs']):continue
            for inquiry in own_state['needs']:
                if (inquiry.get('mode')!='inquiry' or inquiry['status']=='superseded'
                    or inquiry.get('wait_reason')=='interest_no_longer_supported'
                    or inquiry['topic'] in concern.get('closed_topics',[])):continue
                edges=k.social.active(own_state,'associated_with')
                associated=next((k.social.path(edges,inquiry['topic'],t) for t in concern['topics']
                    if t!=inquiry['topic'] and k.social.path(edges,inquiry['topic'],t)),None)
                if inquiry['topic'] not in concern['topics'] and not associated:continue
                # The source contact must have happened after the encounter.
                # Importing historical knowledge does not manufacture a new
                # lived event or cause a backlog of unsolicited replay.
                shared_receipts={n.get('source_id') for n in state['needs'] if n.get('attention_concern')==cid and n.get('response_kind')=='share_learning'}
                for fingerprint,item in reversed(list(k.continuity.focused_knowledge(own_state,inquiry).items())):
                    resource=own_state['entities'].get(item.get('resource'),{})
                    if not local_audience and resource.get('sharing_scope')!='public_web':continue
                    token=key([inquiry['topic'],fingerprint])
                    if token in concern['shared_knowledge']:continue
                    with k.db._get_connection() as c:
                        receipt=c.execute('SELECT timestamp,status FROM actions WHERE action_id=?',(item['receipt_id'],)).fetchone()
                    if not receipt or receipt['timestamp']<concern['created_at']:continue
                    if item['receipt_id'] in shared_receipts:continue
                    nid='reflection_'+key([cid,token]);concern['shared_knowledge'].append(token);shared_receipts.add(item['receipt_id'])
                    if any(n['id']==nid for n in state['needs']):continue
                    topic=own_state['entities'][inquiry['topic']]['name']
                    created_need={'id':nid,'mode':'answer','subject':state['self_id'],'predicate':'shared_learning',
                        'source_id':item['receipt_id'],'quote':'关于'+topic+'，我后来得到的一条新观察。',
                        'response_kind':'share_learning','status':'open','phase':'consider','last_selected':0,'depends_on':[],
                        'failures':[],'autonomous_revision':True,'attention_concern':cid,'motivation':'new_observation_for_ongoing_concern',
                        'expression_origin':'kernel_self_continuation','prior_material':concern['last_material'],
                        'origin_inquiry':inquiry['id'],
                        'association_sources':[r['source_id'] for r in associated] if associated else [],
                        'share_evidence':[{'source_id':item['receipt_id'],'text':item['quote'],'quote':item['quote'],
                            'epistemic_status':'observed_text','performed_by':'self','actual_operation':'read_source'}]}
                    _,queued=k.referents.prepare_expression(home,own_state,created_need,concern,inquiry,item)
                    own_changed|=queued
                    state['needs'].append(created_need)
                    formed.append(nid)
                    break
                if formed:break
        if own_changed and home!=session:k.save(home,own_state,'contact_reference_requested',{'audience_session':session,'owner':'kernel'})
        if formed or changed or own_changed:k.save(session,state,'ongoing_concern_revisited',{'needs':formed,'expression_history_updated':changed,
            'withdrawn_intentions':withdrawn,'new_external_message_required':False,'owner':'kernel'})
