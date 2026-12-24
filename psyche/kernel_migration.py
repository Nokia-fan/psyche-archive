"""Resume sourced legacy work inside the kernel, without replaying actions.

Old questions remain questions. A search receipt can support reading its files;
an outbound queue acknowledgement cannot support claiming delivery. Original
task rows are retained for rollback, and every conversion is idempotent.
"""
import json
import time


class KernelMigration:
    def __init__(self,kernel):
        self.k=kernel

    def restore_attachment_context(self):
        from psyche.channel_material import attachments_only
        with self.k.db._get_connection() as c:
            rows=c.execute("""SELECT k.session_id,k.source_id,i.raw_data_json FROM kernel_inputs k
                JOIN inbound_events i ON i.event_id=k.source_id WHERE k.origin='external'
                AND i.raw_data_json LIKE '%"image"%'""").fetchall()
        for row in rows:
            payload=json.loads(row['raw_data_json'] or '{}')
            if not attachments_only(payload):continue
            self.k.receive_attachment(row['session_id'],row['source_id'],payload)
            with self.k.db._get_connection() as c:
                c.execute("UPDATE kernel_inputs SET origin='attachment_observation',status='integrated',offset=length(text),error=NULL WHERE source_id=?",(row['source_id'],))

    def restore_feedback_context(self):
        """Recover the parent context of feedback produced before inheritance."""
        k=self.k
        with k.db._get_connection() as conn:
            jobs=[dict(r) for r in conn.execute('SELECT * FROM kernel_feedback_jobs')]
        for job in jobs:
            state=k.state(job['session_id'])
            original=next((n for n in state['needs'] if n['id']==job['need_id']),None)
            if not k.internal_work(state,original):continue
            with k.db._get_connection() as conn:
                calls={r[0] for r in conn.execute("SELECT call_id FROM local_symbolization_calls WHERE session_id=? AND source_id=? AND purpose='interpret_local_feedback'",(job['session_id'],job['source_id']))}
            changed=[]
            for need in state['needs']:
                if need.get('call_id') in calls and not need.get('internal'):
                    k.supersede(need,'internal_feedback_context_restored')
                    need.update(internal=True,resolution='internal_feedback_context_restored',parent_need=original['id'])
                    changed.append(need['id'])
            if changed:k.save(job['session_id'],state,'internal_feedback_context_restored',{'needs':changed,'receipt_id':job['receipt_id']})

    def recover_unadopted_inputs(self):
        """Retry a recorded external request that the old adopter silently lost."""
        k=self.k
        with k.db._get_connection() as conn:
            sessions=[r[0] for r in conn.execute("SELECT session_id FROM cognitive_sessions WHERE kernel_json!='{}'")]
        for session in sessions:
            state=k.state(session);recovered=[]
            for item in state.get('unadopted_requests',[]):
                source=item['source_id']
                if item.get('recovery') or item.get('reason')!='unsupported_person_request_type':continue
                if any(n.get('source_id')==source for n in state['needs']):continue
                with k.db._get_connection() as conn:
                    updated=conn.execute("UPDATE kernel_inputs SET status='pending',offset=0,error=?,retry_after=0 WHERE source_id=? AND session_id=? AND origin='external' AND status='integrated'",
                        (item['reason'],source,session)).rowcount
                if updated:
                    item['recovery']='requeued_for_valid_interpretation';recovered.append(source)
            if recovered:k.save(session,state,'unadopted_request_requeued',{'source_ids':recovered,'original_text_unchanged':True})

    def prepare(self):
        k=self.k
        with k.db._get_connection() as conn:
            tasks=[dict(r) for r in conn.execute("SELECT * FROM deliberation_tasks WHERE status NOT IN ('completed','aborted') ORDER BY created_at,task_id")]
            tasks.extend({**dict(r),'trigger_event_id':r['source_event_id'],'question':r['goal'],'legacy_kind':'action'}
                for r in conn.execute("SELECT * FROM tasks WHERE status NOT IN ('completed','abandoned') ORDER BY created_at,task_id"))
        count=0
        for task in tasks:
            session=task['session_id']
            if not session:continue
            state=k.state(session)
            nid='legacy_'+task['task_id']
            if any(n['id']==nid for n in state['needs']):continue
            state['needs'].append({'id':nid,'mode':'legacy_review','subject':session,
                'predicate':'unfinished_work','source_id':task['trigger_event_id'] or task['task_id'],
                'quote':task['question'],'status':'open','last_selected':0,'failures':[],
                'legacy_task_id':task['task_id'],'legacy_snapshot':task,'depends_on':[]})
            k.save(session,state,'legacy_work_admitted',{'need_id':nid,'task_id':task['task_id'],
                'previous_status':task['status'],'completed':False})
            count+=1
        return count

    def evidence(self,session,need):
        k=self.k;task=need['legacy_snapshot'];source=task['trigger_event_id']
        with k.db._get_connection() as conn:
            clue=conn.execute('SELECT * FROM learning_clues WHERE clue_id=? AND session_id=?',(source,session)).fetchone()
            trajectory=conn.execute('SELECT * FROM cognitive_sessions WHERE session_id=?',(session,)).fetchone()
            events=[]
            if clue:
                binding=conn.execute('SELECT * FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
                for eid in dict.fromkeys([clue['source_event_id'],clue['feedback_event_id']]):
                    event=conn.execute('SELECT * FROM inbound_events WHERE event_id=?',(eid,)).fetchone()
                    if event and binding and (event['bot_account'],event['sender_id'])==(binding['bot_account'],binding['sender_id']):
                        events.append({'source_id':event['event_id'],'text':event['content'],'role':'interlocutor','at':event['timestamp']})
                events.sort(key=lambda e:e['at'])
            elif source:
                event=conn.execute('SELECT * FROM inbound_events WHERE event_id=?',(source,)).fetchone()
                binding=conn.execute('SELECT * FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
                if event and binding and (event['bot_account'],event['sender_id'])==(binding['bot_account'],binding['sender_id']):
                    events.append({'source_id':event['event_id'],'text':event['content'],'role':'interlocutor','at':event['timestamp']})
            candidates=conn.execute('''SELECT e.payload_json FROM runtime_experience_candidates c
                JOIN runtime_experience_events e ON e.seq=c.event_seq
                WHERE c.deliberation_id=? AND e.session_id=?''',(task['task_id'],session)).fetchall()
            action_steps=conn.execute('''SELECT a.action_id,a.tool_name,a.result_json FROM task_steps s
                JOIN actions a ON a.action_id=s.action_id WHERE s.task_id=? AND a.result_json IS NOT NULL
                ORDER BY s.created_at''',(task['task_id'],)).fetchall() if task.get('legacy_kind')=='action' else []
        steps=json.loads(trajectory['last_steps_json']) if trajectory and trajectory['active_task_id']==task['task_id'] else []
        steps.extend({'result':{**json.loads(row['result_json']),'tool':row['tool_name'],'action_id':row['action_id']}} for row in action_steps)
        return {'source_events':events,'clue':dict(clue) if clue else None,
            'experience_payloads':[json.loads(r[0]) for r in candidates], 'last_steps':steps}

    def advance(self,session,state,need):
        from psyche.local_cognitive_kernel import key
        k=self.k;evidence=self.evidence(session,need);formed=[]
        # A tool receipt identifies a concrete object to perceive next. Reading
        # is selected by the kernel, not by replaying a saved model tool request.
        for step in evidence['last_steps']:
            receipt=step.get('result',{})
            if not receipt.get('success') or receipt.get('tool')!='file.search':continue
            action_id=receipt.get('action_id')
            if not action_id:continue
            for match in receipt.get('result',{}).get('matches',[]):
                path=match.get('path')
                if not isinstance(path,str) or not path:continue
                line=match.get('line',1)
                if not isinstance(line,int) or line<1:continue
                span=[max(1,line-8),line+32]
                eid='object_'+key(['file_slice',path,span]);nid='legacy_read_'+key([need['id'],path,span])
                state['entities'].setdefault(eid,{'id':eid,'kind':'file_slice','path':path,'name':path,'line_range':span,
                    'source_id':action_id,'legacy_question':need['quote']})
                if any(n['id']==nid for n in state['needs']):continue
                state['needs'].append({'id':nid,'mode':'observe','subject':eid,'predicate':'content',
                    'expected':None,'source_id':action_id,'quote':need['quote'],'status':'open',
                    'last_selected':0,'failures':[],'depends_on':[],'parent_need':need['id']})
                formed.append(nid)
        need['evidence']=evidence
        sources=[]
        for event in evidence['source_events']:
            if not event['text'].strip():continue
            k.ingest(session,event['source_id'],event['text'],origin='historical_external')
            sources.append(event['source_id'])
        need['memory_sources']=sources
        need['continuation_needs']=formed
        if formed:
            topic='legacy_topic_'+key(need['id'])
            search=next((s.get('result',{}).get('result',{}).get('query') for s in evidence['last_steps']
                         if s.get('result',{}).get('tool')=='file.search'),None)
            state['entities'].setdefault(topic,{'id':topic,'kind':'concept','name':search or need['quote'],
                'source_id':need['source_id']})
            nid='legacy_understanding_'+key(need['id'])
            state['needs'].append({'id':nid,'mode':'answer','subject':topic,'predicate':'finding',
                'source_id':need['source_id'],'quote':need['quote'],'status':'waiting',
                'phase':'consider','wait_reason':'observations_pending','observation_needs':formed,
                'last_selected':0,'failures':[],'depends_on':[],'internal':True,
                'response_kind':'record_understanding','parent_legacy_need':need['id']})
            for observation in state['needs']:
                if observation['id'] in formed:observation['parent_need']=nid
            need['understanding_need']=nid
        need.update(status='waiting',wait_reason='derived_observations' if formed else 'historical_meaning_pending' if sources else 'new_source_or_receipt',
                    reviewed_at=time.time())
        # The legacy question is not declared solved by importing it, or even
        # by observing a referenced file. Its unresolved meaning stays visible.
        k.save(session,state,'legacy_work_reviewed',{'need_id':need['id'],
            'formed_needs':formed,'source_ids':[e['source_id'] for e in evidence['source_events']],
            'wait_reason':need['wait_reason'],'completed':False,'model_calls':0})
        return {'handled':True,'action':'review_legacy_work','need_id':need['id'],
                'formed_needs':formed,'model_calls':0}

    def reconcile(self,session):
        k=self.k;state=k.state(session);changed=[]
        for need in state['needs']:
            if need.get('mode')!='legacy_review':continue
            if need.get('memory_sources') and need.get('wait_reason')=='historical_meaning_pending':
                with k.db._get_connection() as conn:
                    statuses=[conn.execute('SELECT status FROM kernel_inputs WHERE source_id=?',(source,)).fetchone() for source in need['memory_sources']]
                if all(row and row[0]=='integrated' for row in statuses):
                    is_action=need['legacy_snapshot'].get('legacy_kind')=='action'
                    need.update(status='waiting' if is_action else 'satisfied',wait_reason='historical_question_open' if is_action else None,
                        resolution={'kind':'historical_experience_integrated','source_ids':need['memory_sources'],
                            'old_requests_replayed':False,'original_action_completed':False})
                    changed.append(need['id'])
            if not need.get('understanding_need'):continue
            understanding=next((n for n in state['needs'] if n['id']==need['understanding_need']),None)
            if understanding and understanding['status']=='satisfied' and need['status']!='satisfied':
                need.update(status='satisfied',resolution={'kind':'sourced_interpretation',
                    'need_id':understanding['id'],'evidence_refs':understanding['evidence_refs']})
                changed.append(need['id'])
        if changed:k.save(session,state,'legacy_question_resolved',{'needs':changed,'external_effects_claimed':False})

    def recall(self,state,fragment):
        """Expose original experience only when its local question is relevant."""
        found=[]
        for need in state['needs']:
            if need.get('mode')!='legacy_review':continue
            evidence=need.get('evidence',{})
            events=evidence.get('source_events',[])
            if any(e['text'] and (e['text'] in fragment or fragment in e['text']) for e in events):
                found.append({'task_id':need['legacy_task_id'],'question':need['quote'],
                    'source_events':events,'status':need['status'],'wait_reason':need.get('wait_reason'),
                    'verification':'historical_statements_not_current_instructions'})
        return found[-3:]
