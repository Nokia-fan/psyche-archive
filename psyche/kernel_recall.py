"""Bounded local retrieval of actual experiences for a kernel-selected question."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import PurePath
from urllib.parse import urlsplit,parse_qs


def input_receipt(conn, source):
    """Resolve when and where an actual question arrived, including older web turns."""
    receipt = conn.execute('SELECT session_id,created_at FROM kernel_inputs WHERE source_id=?',(source,)).fetchone()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_mail'").fetchone():
        rows = conn.execute("""SELECT i.session AS session_id,m.received AS created_at
            FROM conversation_mail m JOIN reasoning_inbox i ON i.source=m.source AND i.text=m.material
            WHERE m.source=? AND i.origin='external'""",(source,)).fetchall()
        if len(rows)==1 and (not receipt or rows[0]['session_id']==receipt['session_id']):
            return rows[0]
    return receipt


class KernelRecall:
    def __init__(self,kernel):self.k=kernel

    def activity(self,state,need):
        """Report this individual's recorded acts, not a guessed self-description.

        A question snapshots the latest completed act before its arrival.
        Later activity cannot silently become what we were doing then.
        """
        if need['subject']!=state.get('self_id'):return []
        with self.k.db._get_connection() as c:
            source=input_receipt(c,need['source_id'])
            if not source:return []
            event=c.execute('SELECT timestamp FROM inbound_events WHERE event_id=?',(need['source_id'],)).fetchone()
        cutoff=event[0] if event else source['created_at']
        home=self.k.continuity.home(source['session_id']);own=self.k.state(home)
        receipts={e.get('tool_action_id') for e in own.get('primary',{}).get('episodes',{}).values()
            if e.get('created_at',0)<=cutoff}
        # Include ordinary executed work in the same individual, even when it
        # did not originate in an autonomous primary-process investment.
        with self.k.db._get_connection() as c:
            actions=c.execute("SELECT action_id,tool_name,params_json,timestamp,status FROM actions WHERE session_id IN (?,?) AND timestamp<=? ORDER BY timestamp DESC",
                (home,source['session_id'],cutoff)).fetchall()
        evidence=[]
        for action in actions:
            if action['status']!='success':continue
            params=json.loads(action['params_json'] or '{}');name=action['tool_name'];description=None
            if name=='web_fetch':
                query=parse_qs(urlsplit(params.get('url','')).query)
                if query.get('srsearch'):description='查找了“'+query['srsearch'][0]+'”的资料'
                elif query.get('titles'):description='读取了“'+query['titles'][0]+'”的网页资料'
                else:description='读取了一个网页'
            elif name in ('read_file','file.read_range'):description='读取了文件“'+PurePath(params.get('path','')).name+'”'
            elif name in ('write_file','file.write'):description='写入了文件“'+PurePath(params.get('path','')).name+'”'
            if not description:continue
            evidence.append({'source_id':action['action_id'],'text':'你这条消息之前，我'+description+'。',
                'experienced_at':action['timestamp'],'epistemic_status':'kernel_observed_action',
                'performed_by':'self','actual_operation':'report_completed_activity',
                'autonomous_investment':action['action_id'] in receipts})
            break
        # Speaking is also actual activity. A tool-only view omitted the
        # message sent seconds before "what are you doing?" in production.
        with self.k.db._get_connection() as c:
            binding=c.execute('SELECT channel,bot_account FROM session_bindings WHERE internal_session_id=?',(source['session_id'],)).fetchone()
            spoken=c.execute('''SELECT o.* FROM outbound_messages o JOIN session_bindings b
                ON b.internal_session_id=o.session_id AND b.channel=o.channel AND b.sender_id=o.contact_id
                WHERE b.channel=? AND b.bot_account=? AND o.created_at<=? AND o.status IN ('accepted','delivered')
                ORDER BY o.created_at DESC LIMIT 1''',(binding['channel'],binding['bot_account'],cutoff)).fetchone() if binding else None
        if spoken and (not evidence or spoken['created_at']>evidence[0]['experienced_at']):
            other=self.k.state(spoken['session_id'])
            person=next((e for e in other['entities'].values() if e.get('role')=='interlocutor'),{})
            name=person.get('name')
            target='你' if spoken['session_id']==source['session_id'] else name if name and name!=spoken['contact_id'] else '一位联系人'
            evidence=[{'source_id':spoken['outbound_id'],'text':'你这条消息之前，我刚给'+target+'回了消息。',
                'experienced_at':spoken['created_at'],'epistemic_status':'kernel_observed_action',
                'performed_by':'self','actual_operation':'report_completed_activity','delivery_status':spoken['status']}]
        with self.k.db._get_connection() as c:
            studied=c.execute("""SELECT id,created_at,detail_json FROM kernel_transitions
                WHERE session_id=? AND kind='private_study_advanced' AND created_at<=?
                ORDER BY created_at DESC,rowid DESC LIMIT 1""",(source['session_id'],cutoff)).fetchone()
        if studied and (not evidence or studied['created_at']>evidence[0]['experienced_at']):
            activity=json.loads(studied['detail_json'])
            evidence=[dict(source_id=studied['id'],experienced_at=studied['created_at'],
                text='你这条消息之前，我做的事是：'+activity['text'],epistemic_status='kernel_observed_action',
                performed_by='self',actual_operation='report_completed_activity')]
        evidence.append({'source_id':need['source_id'],'text':'现在正在回应你这条消息。',
            'epistemic_status':'kernel_observed_action','performed_by':'self','actual_operation':'attend_message'})
        return evidence

    @staticmethod
    def incoming(row,limit=500):
        from psyche.channel_material import attachments_only
        attachment=attachments_only(json.loads(row['raw_data_json'] or '{}'))
        return {'source_id':row['event_id'],'text':row['content'][:limit],'experienced_at':row['timestamp'],
            'speaker':'channel_observation' if attachment else 'interlocutor',
            'epistemic_status':'received_attachment_unobserved' if attachment else 'recorded_interlocutor_message'}

    def interaction(self,need):
        """Recall this individual's actual exchanges with an identified contact.

        Name resolution uses observed sender metadata, never a model-guessed ID.
        Multiple matching people remain ambiguous rather than mixed together.
        """
        query=need.get('recall') or {};label=query.get('participant')
        if not label:return []
        with self.k.db._get_connection() as c:
            source=c.execute('SELECT * FROM inbound_events WHERE event_id=?',(need['source_id'],)).fetchone()
            if not source:return []
            if label in ('interlocutor','current_interlocutor'):label=source['sender_id']
            people={r[0] for r in c.execute('''SELECT DISTINCT sender_id FROM inbound_events
                WHERE channel=? AND bot_account=? AND timestamp<=? AND
                (sender_id=? OR json_extract(raw_data_json,'$.sender.nickname')=? OR json_extract(raw_data_json,'$.sender.card')=?)''',
                (source['channel'],source['bot_account'],source['timestamp'],label,label,label))}
            for row in c.execute('SELECT contact_id FROM contacts WHERE name=? AND revoked=0',(label,)):
                people.add(row[0])
            if len(people)!=1:return []
            peer=people.pop();args=[source['channel'],source['bot_account'],peer,source['timestamp']]
            start=0
            if query.get('days_ago') is not None:
                day=datetime.fromtimestamp(source['timestamp'],timezone(timedelta(hours=8)))-timedelta(days=query['days_ago'])
                start=day.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
            incoming=c.execute('''SELECT event_id,content,timestamp,raw_data_json FROM inbound_events WHERE channel=? AND bot_account=?
                AND sender_id=? AND timestamp<=? AND timestamp>=? ORDER BY timestamp DESC,rowid DESC LIMIT 8''',(*args,start)).fetchall()
            outgoing=c.execute('''SELECT o.* FROM outbound_messages o JOIN session_bindings b ON b.internal_session_id=o.session_id
                AND b.channel=o.channel AND b.sender_id=o.contact_id WHERE o.channel=? AND b.bot_account=? AND o.contact_id=?
                AND o.created_at<=? AND o.created_at>=? AND o.status IN ('accepted','delivered')
                ORDER BY o.created_at DESC LIMIT 8''',(*args,start)).fetchall()
        result=[self.incoming(r) for r in incoming if r['event_id']!=need['source_id']]
        result.extend({'source_id':r['outbound_id'],'text':r['content'][:500],'experienced_at':r['created_at'],
                       'speaker':'self','delivery_status':r['status'],'epistemic_status':'recorded_outbound_message'} for r in outgoing)
        result=sorted(result,key=lambda r:r['experienced_at'])[-10:]
        # The act of exchanging messages is independently observable even
        # when the truth of the things said is unknown. Quotation history
        # alone cannot authorize a wording model to infer that act.
        address='你' if peer==source['sender_id'] else label
        before=datetime.fromtimestamp(source['timestamp']).astimezone().isoformat(timespec='minutes')
        for speaker,operation in (('self','sent_message'),('interlocutor','received_message')):
            recent=next((r for r in reversed(result) if r.get('speaker')==speaker),None)
            if not recent:continue
            when=datetime.fromtimestamp(recent['experienced_at']).astimezone().isoformat(timespec='minutes')
            text=('我在'+when+'向'+address+'发出了消息，渠道已接受。' if speaker=='self' else
                  '我在'+when+'收到'+address+'发来的消息。')
            result.append({'source_id':recent['source_id']+':exchange','text':text+'这是截至'+before+'这条提问时的收发记录。',
                'experienced_at':recent['experienced_at'],'epistemic_status':'kernel_observed_action',
                'performed_by':'self','actual_operation':'report_completed_interaction',
                'evidence_refs':[recent['source_id']],'contact_id':peer,'as_of':source['timestamp']})
        return result

    def context(self,need):
        with self.k.db._get_connection() as conn:
            source=conn.execute('SELECT * FROM inbound_events WHERE event_id=?',(need['source_id'],)).fetchone()
            if not source:return []
            rows=conn.execute("""SELECT event_id,content,timestamp,raw_data_json FROM inbound_events
                WHERE channel=? AND bot_account=? AND sender_id=? AND session_type='private'
                AND event_id!=? AND timestamp<=? ORDER BY timestamp DESC,rowid DESC LIMIT 2""",
                (source['channel'],source['bot_account'],source['sender_id'],source['event_id'],source['timestamp'])).fetchall()
            outgoing=conn.execute('''SELECT o.outbound_id,o.content,o.created_at,o.status,o.source_event_id,o.session_id FROM outbound_messages o
                JOIN session_bindings b ON b.internal_session_id=o.session_id AND b.channel=o.channel AND b.sender_id=o.contact_id
                WHERE o.channel=? AND b.bot_account=? AND o.contact_id=? AND o.created_at<=?
                AND o.status IN ('accepted','delivered') ORDER BY o.created_at DESC LIMIT 2''',
                (source['channel'],source['bot_account'],source['sender_id'],source['timestamp'])).fetchall()
        result=[self.incoming(r) for r in reversed(rows)]
        result.extend({'source_id':r['outbound_id'],'text':r['content'][:500],'experienced_at':r['created_at'],
            'speaker':'self','delivery_status':r['status'],'epistemic_status':'recorded_outbound_message'} for r in outgoing)
        for row in outgoing:
            spoken_state=self.k.state(row['session_id'])
            selected=next((n for n in spoken_state['needs'] if n.get('source_id')==row['source_event_id']
                and n.get('draft')==row['content'] and n.get('understanding_delta')),None)
            if selected:
                own=self.k.state(self.k.continuity.home(row['session_id']))
                inquiry=next((n for n in own['needs'] if n['id']==selected.get('origin_inquiry')),None)
                if inquiry:
                    topic=own['entities'][inquiry['topic']]['name'];delta=selected['understanding_delta']
                    result.append({'source_id':row['outbound_id']+':kernel_choice','experienced_at':row['created_at'],
                        'text':'我当时围绕“'+topic+'”选择了这段内容，内核采用的联系是“'+delta['after']['value']+'”。',
                        'epistemic_status':'kernel_observed_action','performed_by':'self','actual_operation':'select_expression',
                        'need_id':selected['id'],'actual_receipt':row['outbound_id']})
                    # A recorded selection and the limits of what that
                    # selection proves are different kinds of knowledge.
                    # Keeping the limit inside a self-action made a faithful
                    # qualification fail the expression type check forever.
                    result.append({'source_id':row['outbound_id']+':kernel_choice_scope','experienced_at':row['created_at'],
                        'text':'这段实际选择记录只说明我当时为什么取用材料，不能证明它符合对方当时想聊的方向。',
                        'epistemic_status':'kernel_observed_gap','performed_by':'self','actual_operation':'inspect_selection_record',
                        'need_id':selected['id'],'actual_receipt':row['outbound_id']})
            # Saying we read something is insufficient. Reconnect the same
            # actual receipt and source-located observation behind that message.
            with self.k.db._get_connection() as c:
                action=c.execute('SELECT tool_name,result_json,timestamp FROM actions WHERE action_id=?',(row['source_event_id'],)).fetchone()
            if not action or action['tool_name'] not in ('web_fetch','read_file','file.read_range'):continue
            receipt=json.loads(action['result_json'] or '{}')
            if not receipt.get('success'):continue
            own=self.k.state(self.k.continuity.home(row['session_id']))
            observations={v['quote']:v for n in own['needs'] if n.get('mode')=='inquiry' for v in n.get('knowledge',{}).values()
                if v['receipt_id']==row['source_event_id']}
            for quote in list(observations)[:2]:
                result.append({'source_id':row['source_event_id'],'text':quote[:500],'quote':quote[:500],
                    'performed_by':'self','actual_operation':'read_source','epistemic_status':'observed_text',
                    'experienced_at':action['timestamp'],'previous_expression_id':row['outbound_id']})
        return sorted(result,key=lambda r:r['experienced_at'])

    def evidence(self,need):
        from psyche.conversation_recollection import memory_reminders, own_memory_reminders
        query=need.get('recall') or {'terms':[]}
        if query.get('view')=='internal_history':
            return own_memory_reminders(self.k,need)
        terms=query.get('terms',[]);days=query.get('days_ago')
        with self.k.db._get_connection() as conn:
            source=conn.execute('SELECT * FROM inbound_events WHERE event_id=?',(need['source_id'],)).fetchone()
            if not source:
                binding=conn.execute('SELECT session_id FROM kernel_inputs WHERE source_id=?',
                                     (need['source_id'],)).fetchone()
                return memory_reminders(self.k,binding[0],need) if binding else []
            clauses=["channel=?","bot_account=?","sender_id=?","session_type='private'",
                'event_id!=?','timestamp<=?',"content!=''"]
            args=[source['channel'],source['bot_account'],source['sender_id'],source['event_id'],source['timestamp']]
            if days is not None:
                date=datetime.fromtimestamp(source['timestamp'],timezone(timedelta(hours=8)))-timedelta(days=days)
                start=date.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
                clauses.extend(['timestamp>=?','timestamp<?']);args.extend([start,start+86400])
            base_clauses=list(clauses);base_args=list(args);expansions={}
            binding=conn.execute('SELECT internal_session_id FROM session_bindings WHERE channel=? AND bot_account=? AND sender_id=?',
                (source['channel'],source['bot_account'],source['sender_id'])).fetchone()
            state=self.k.state(binding[0]) if binding else {'entities':{},'relations':[]}
            for term in terms:
                from psyche.concept_reference import normalized
                matches=[e for e in state['entities'].values() if not e.get('role')
                    and normalized(term) in {normalized(f) for f in self.k.concepts.forms(e)}]
                forms=[term]
                if len(matches)==1:
                    entity=matches[0];forms=list(dict.fromkeys(forms+self.k.concepts.forms(entity)))[:8]
                    if len(forms)>1:expansions[term]={'referent':entity['id'],'expressions':forms,
                        'source_ids':list(dict.fromkeys(b['source_id'] for b in entity.get('designations',[]) if b.get('status')=='active'))}
                clauses.append('('+' OR '.join('instr(lower(content),lower(?))>0' for _ in forms)+')');args.extend(forms)
            rows=conn.execute('SELECT event_id,content,timestamp,raw_data_json FROM inbound_events WHERE '+
                ' AND '.join(clauses)+' ORDER BY timestamp DESC,rowid DESC LIMIT 6',args).fetchall()
            exact=bool(rows)
            if not rows and terms:
                reminders=memory_reminders(self.k,binding[0],need) if binding else []
                if reminders:
                    return reminders
                # A failed exact cue is not proof that memory is empty. Offer
                # nearby scoped records as candidates, explicitly not matches.
                rows=conn.execute('SELECT event_id,content,timestamp,raw_data_json FROM inbound_events WHERE '+
                    ' AND '.join(base_clauses)+' ORDER BY timestamp DESC,rowid DESC LIMIT 6',base_args).fetchall()
        return [{**self.incoming(r,600),'quote':r['content'][:600],
            'retrieval_match':('learned_designation_candidate' if expansions and not all(t.casefold() in r['content'].casefold() for t in terms) else 'requested_scope') if exact else 'nearby_candidate_not_confirmed_topic',
            **({'reference_basis':expansions} if expansions and exact else {}),
            'meaning':'这条消息曾实际收到；提问或要求本身不证明事情已经发生或完成。'} for r in reversed(rows)]
