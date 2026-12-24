"""Timed, retractable commitments in the same persisted need process."""
import math
import time


class KernelCommitments:
    def __init__(self,kernel):self.k=kernel

    def adopt(self,state,mapping,proposal,source_id,call_id,text):
        from psyche.local_cognitive_kernel import key
        formed=[]
        with self.k.db._get_connection() as conn:
            event=conn.execute('SELECT timestamp FROM inbound_events WHERE event_id=?',(source_id,)).fetchone()
        at=event[0] if event else time.time()
        for item in proposal.get('needs',[]):
            mode=item.get('mode');person=mapping.get(item.get('subject'))
            if mode not in ('remind','withdraw') or not person or state['entities'][person].get('role')!='interlocutor':continue
            if not item.get('quote') or item['quote'] not in text:continue
            if mode=='withdraw':
                target=next((n for n in state['needs'] if n['id']==item.get('expected') and n.get('mode')=='commitment'
                             and n['subject']==person),None)
                if target and target['status'] not in ('satisfied','superseded'):
                    self.k.supersede(target,source_id);target['withdrawal_source']=source_id
                continue
            when=item.get('when',{});content=item.get('expected')
            if not isinstance(when,dict) or not isinstance(content,str) or not content.strip():continue
            due=when.get('at') if 'at' in when else at+when['after_seconds'] if isinstance(when.get('after_seconds'),(int,float)) else None
            if not isinstance(due,(int,float)) or not math.isfinite(due):continue
            nid='commitment_'+key([source_id,person,content,when])
            if any(n['id']==nid for n in state['needs']):continue
            state['needs'].append({'id':nid,'mode':'commitment','subject':person,'predicate':'reminder',
                'source_id':source_id,'call_id':call_id,'quote':item['quote'],'draft':content,'due_at':due,
                'status':'waiting','phase':'scheduled','last_selected':0,'depends_on':[],
                'evidence_refs':[source_id],'motivation':'explicit_commitment'})
            formed.append(nid)
        return formed

    def reconcile(self,session):
        k=self.k;state=k.state(session);changed=[];now=time.time()
        for need in state['needs']:
            if need.get('mode')!='commitment':continue
            if need.get('legacy_proactive_id'):
                with k.db._get_connection() as conn:
                    original=conn.execute('SELECT status FROM proactive_tasks WHERE trigger_id=?',(need['legacy_proactive_id'],)).fetchone()
                    if original and original[0] in ('cancelled','expired') and need['status'] not in ('satisfied','superseded'):
                        k.supersede(need,need['legacy_proactive_id'])
                        need['resolution']=original[0];changed.append(need['id'])
                    if original and original[0]=='pending' and need['status'] in ('satisfied','superseded'):
                        conn.execute('UPDATE proactive_tasks SET status=?,updated_at=? WHERE trigger_id=? AND status=\'pending\'',
                            ('delivered' if need['status']=='satisfied' else 'cancelled',now,need['legacy_proactive_id']))
            if need['status'] in ('satisfied','superseded'):continue
            unclaimed=need.get('phase') in ('scheduled','express')
            if need.get('phase')=='await_receipt':
                intent=k.db.get_expression_intent(need.get('expression_receipt',{}).get('intent_id'))
                unclaimed=bool(intent and intent.status=='pending')
            if need.get('expires_at') and now>=need['expires_at'] and unclaimed:
                k.supersede(need,'commitment_expired')
                need['resolution']='expired_without_delivery';changed.append(need['id'])
            elif need.get('phase')=='scheduled' and need['due_at']<=now:
                need.update(status='open',phase='express');changed.append(need['id'])
        if changed:k.save(session,state,'commitment_conditions_changed',{'needs':changed})

    def import_scheduled(self):
        k=self.k
        with k.db._get_connection() as conn:
            rows=[dict(r) for r in conn.execute("SELECT * FROM proactive_tasks WHERE status='pending' AND task_type='reminder'")]
        for row in rows:
            session=row['session_id'];k.prepare_session(session);state=k.state(session)
            person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
            with k.db._get_connection() as conn:
                binding=conn.execute('SELECT sender_id FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
            if not person or not binding or binding[0]!=row['contact_id']:continue
            nid='commitment_legacy_'+row['trigger_id']
            if any(n['id']==nid for n in state['needs']):continue
            state['needs'].append({'id':nid,'mode':'commitment','subject':person,'predicate':'reminder',
                'source_id':row['trigger_id'],'quote':row['content'],'draft':row['content'],'due_at':row['due_time'],
                'expires_at':row['expire_time'],'legacy_proactive_id':row['trigger_id'],
                'status':'waiting','phase':'scheduled','last_selected':0,'depends_on':[],
                'evidence_refs':[row['trigger_id']],'motivation':'explicit_commitment'})
            k.save(session,state,'scheduled_commitment_imported',{'need_id':nid})
