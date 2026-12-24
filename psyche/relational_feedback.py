"""Situated interpersonal consequences, distinct from delivery and imagination.

This is an operational learning mechanism, not a measure of human attachment.
Language supplies attributed meanings; real inbound events supply consequences.
"""
from psyche.primary_process import PrimaryProcess
from psyche.kernel_native_foundation import retained_relation


def counts(episodes):
    positive=negative=0
    for episode in episodes:
        feedback=episode.get('relational_feedback',[])
        if feedback:
            positive+=sum(f['outcome']=='related_peer_response' for f in feedback)
            negative+=sum(f['outcome']=='peer_declined' for f in feedback)
        else:
            positive+=episode.get('outcome')=='related_peer_response'
            negative+=episode.get('outcome')=='peer_declined'
    return positive,negative


class RelationalFeedback:
    def __init__(self,kernel):self.k=kernel

    def delivery(self,session,need):
        intent=need.get('expression_receipt',{}).get('intent_id')
        if not intent:return None
        with self.k.db._get_connection() as c:
            row=c.execute('SELECT * FROM outbound_messages WHERE outbound_id=?',('act_'+str(intent),)).fetchone()
            if not row:
                row=c.execute('SELECT * FROM outbound_messages WHERE session_id=? AND source_event_id=? AND content=? ORDER BY created_at DESC LIMIT 1',
                    (session,need['source_id'],need.get('draft',''))).fetchone()
        return dict(row) if row and row['session_id']==session and row['status']=='accepted' and row['platform_id'] else None

    def interpretation(self,local,episode,need,row,own=None):
        source=row['source_id'];topic=episode['topic']
        # Use the meaning of THIS encounter, not today's global preference to
        # reinterpret an earlier welcoming message as a rejection (or vice versa).
        person=next((v['id'] for v in local['entities'].values() if v.get('role')=='interlocutor'),None)
        preferences=[r for r in local.get('relations',[]) if r.get('source_id')==source
            and r.get('subject')==person and r.get('predicate')=='expression_preference'
            and retained_relation(local, r) and r.get('mode')=='reported'
            and r.get('quote') and r['quote'] in row['text']]
        closed=any(v.get('closed_by')==source and (v.get('scope')=='encounter' or target==need.get('source_id'))
            for target,v in local.get('dialogue_closures',{}).items())
        closed=closed or any(v.get('closed_by')==source and topic in v.get('closed_topics',[])
            for v in local.get('ongoing_attention',{}).values())
        if closed or any(r['value'] in ('silence','ask_first') for r in preferences):
            scope='person' if any(r['value'] in ('silence','ask_first') for r in preferences) else 'topic'
            return {'outcome':'peer_declined','gain':0,'scope':scope,'basis':'sourced_withdrawal'}
        name=local['entities'].get(topic,{}).get('name') or (own or {}).get('entities',{}).get(topic,{}).get('name','')
        claims=[a for a in local.get('assertions',[]) if a.get('source_id')==source
            and a.get('quote') and a['quote'] in row['text'] and a.get('mode')=='reported']
        # Shared spelling is not object identity (e.g. love vs. lovely). Reuse
        # this input's grounded object references instead of keyword matching.
        relations=[r for r in local.get('relations',[]) if r.get('source_id')==source
            and retained_relation(local, r) and r.get('mode')=='reported' and r.get('status') in ('active','superseded')
            and r.get('quote') and r['quote'] in row['text']]
        related=any(a.get('subject')==topic or a.get('value')==topic or (name and a.get('value')==name)
            for a in claims+relations)
        related=related or any(v.get('source_id')==source and (v['id']==topic or topic in v.get('topics',[]))
            for v in local['entities'].values())
        if related:
            # Related engagement is not agreement, affection, or factual truth.
            return {'outcome':'related_peer_response','gain':1,'scope':'person','basis':'related_external_encounter'}
        return None

    def reconcile(self,home,state,p):
        contexts={home:state};delivered=[];changes=[]
        used={e.get('receipt_id') for e in p['episodes'].values()
            if e.get('outcome') in ('related_peer_response','peer_declined')}
        used.update(f['source_id'] for e in p['episodes'].values() for f in e.get('relational_feedback',[]))
        for eid,e in p['episodes'].items():
            if e.get('kind') not in ('ask','share'):continue
            session=e['session']
            if session not in contexts:contexts[session]=self.k.state(session)
            local=contexts[session];need=next((n for n in local['needs'] if n['id']==e['need_id']),None)
            delivery=self.delivery(session,need) if need else None
            if delivery:
                delivered.append((delivery['updated_at'],eid,e,need,delivery))
        if not delivered:return changes
        with self.k.db._get_connection() as c:
            rows=c.execute("SELECT i.source_id,i.text,i.session_id,i.created_at,b.timestamp FROM kernel_inputs i JOIN inbound_events b ON b.event_id=i.source_id WHERE i.origin='external' AND i.status='integrated' AND i.created_at>? AND b.timestamp>? ORDER BY b.timestamp,i.created_at,b.rowid",
                (min(d[0] for d in delivered),)*2).fetchall()
        dirty=set()
        for row in rows:
            if row['source_id'] in used:continue
            candidates=[]
            for at,eid,e,need,delivery in delivered:
                if e['session']!=row['session_id'] or row['timestamp']<=at or row['created_at']<=at:continue
                effect=self.interpretation(contexts[e['session']],e,need,row,state)
                if effect:candidates.append((at,eid,e,need,delivery,effect))
            if not candidates:continue
            # A conversational response is one observed event, not a reward
            # for every old expression about this person. Record the attribution.
            _,eid,e,need,delivery,effect=max(candidates,key=lambda item:item[:2])
            related=[other for other in p['episodes'].values()
                if other.get('person')==e.get('person') and other.get('topic')==e['topic']]
            r,d=counts(related);gain=effect['gain']
            before=list(e['before']);before[2]=r/(1+r+d)
            after=list(before);after[2]=(r+gain)/(2+r+d)
            correction={**e,'action_id':eid+':peer:'+row['source_id'],'before':before,
                'predicted_change':[0.]*len(before),'feedback_sources':[row['source_id']],
                'relational_scope':effect['scope'],'feedback_of':eid}
            # Delayed encounters happen in the relationship as it is now, not
            # eternally in the context of the original outbound message.
            correction['cue']=list(e['cue'])
            person_r,_=counts(other for other in p['episodes'].values() if other.get('person')==e.get('person'))
            correction['cue'][2]=person_r/(1+person_r)
            trace=PrimaryProcess.learn(p,correction,after,row['source_id'])
            feedback={'source_id':row['source_id'],'outcome':effect['outcome'],'scope':effect['scope'],
                'basis':effect['basis'],'trace_id':trace['trace_id'],'platform_id':delivery['platform_id'],
                'attribution':'most_recent_related_delivered_expression','observed_at':row['timestamp']}
            # Preserve an older single outcome before appending later evidence.
            if not e.get('relational_feedback') and e.get('outcome') in ('related_peer_response','peer_declined'):
                e['relational_feedback']=[{'source_id':e['receipt_id'],'outcome':e['outcome'],'scope':'legacy'}]
            e.setdefault('relational_feedback',[]).append(feedback)
            if e['kind']=='ask' and e['status']=='pending':
                e.update(status='integrated',outcome=effect['outcome'],receipt_id=row['source_id'],measured_gain=gain)
            need['contact_feedback']={**feedback,'question_fulfilled':False}
            dirty.add(e['session']);used.add(row['source_id'])
            changes.append({'episode_id':eid,**feedback,'relief':trace['relief']})
        for session in dirty-{home}:
            self.k.save(session,contexts[session],'relational_feedback_attached',
                {'sources':[f['source_id'] for f in changes if p['episodes'][f['episode_id']]['session']==session]})
        return changes
