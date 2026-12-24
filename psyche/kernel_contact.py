"""Owner-authorized contact is an opportunity, never a fabricated peer input."""
import json
import time

from psyche import private_study, relational_expectation
from psyche.kernel_communication_affect import approach
from psyche.kernel_native_foundation import orientation_row, ready as orientation_ready
from psyche.conversation_kernel import SPEAKER

NATIVE_ORIGINS = frozenset(('kernel_inquiry_gap', 'kernel_native_interest', 'kernel_recalled_perspective'))


class KernelContact:
    def __init__(self,kernel):
        self.k=kernel
        with kernel.db._get_connection() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS kernel_contact_requests (
                request_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,instruction TEXT NOT NULL,
                origin TEXT NOT NULL,status TEXT NOT NULL,created_at REAL NOT NULL)''')

    def request(self,session,instruction,request_id):
        with self.k.db._get_connection() as c:
            if not c.execute('SELECT 1 FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone():
                raise ValueError('Existing contact binding required')
            existing=c.execute('SELECT session_id,instruction FROM kernel_contact_requests WHERE request_id=?',(request_id,)).fetchone()
            if existing and tuple(existing)!=(session,instruction):raise ValueError('Contact request ID already has different content')
            c.execute("INSERT OR IGNORE INTO kernel_contact_requests VALUES (?,?,?,'owner_authorized_contact','pending',?)",
                (request_id,session,instruction,time.time()))
        self.k.orch.cognition.wake.set()
        return {'status':'admitted','request_id':request_id,'session_id':session,'automatic_send':False,'origin':'owner_authorized_contact'}

    def import_pending(self):
        with self.k.db._get_connection() as c:rows=c.execute("SELECT * FROM kernel_contact_requests WHERE status='pending'").fetchall()
        for row in rows:
            session=row['session_id'];self.k.prepare_session(session);state=self.k.state(session);nid='contact_'+row['request_id']
            if not any(n['id']==nid for n in state['needs']):
                state['needs'].append({'id':nid,'mode':'contact','subject':state.get('self_id'),'predicate':'contact',
                    'source_id':row['request_id'],'quote':row['instruction'],'status':'open','last_selected':0,
                    'depends_on':[],'origin':row['origin']})
                self.k.save(session,state,'contact_opportunity_admitted',{'need_id':nid,'origin':row['origin'],
                    'instruction':row['instruction'],'peer_message_fabricated':False})
            with self.k.db._get_connection() as c:c.execute("UPDATE kernel_contact_requests SET status='integrated' WHERE request_id=?",(row['request_id'],))

    def advance(self,session,state,need,*,now=None):
        k=self.k;person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        orientation=[r for r in k.social.active(state,'values') if r['subject']==state.get('self_id') and r['value'] in ('understanding','connection')]
        if not orientation_ready(state):return {'handled':False,'reason':'contact_waiting_for_persona'}
        if not orientation or k.social.preference(state,person) in ('silence','ask_first'):
            need.update(status='waiting',phase='contact_wait',wait_reason='orientation_or_peer_preference')
            k.save(session,state,'contact_considered',{'need_id':need['id'],'decision':'wait','model_calls':0})
            return {'handled':True,'action':'consider_contact','decision':'wait','model_calls':0}
        disposition = approach(k, state, person, orientation, now=now, session=session)
        if disposition and disposition['decision'] == 'wait':
            need.update(status='waiting', phase='contact_wait', wait_reason='experienced_contact_reserve')
            k.save(session,state,'contact_considered',{'need_id':need['id'],'decision':'wait',
                'disposition':disposition,'model_calls':0})
            return {'handled':True,'action':'consider_contact','decision':'wait','model_calls':0}
        closed={t for a in state.get('ongoing_attention',{}).values() for t in a.get('closed_topics',[])}
        interests=[r for r in k.social.active(state,'interested_in') if r['subject']==person and r['value'] not in closed and r['value'] in state['entities']] if not state.get('dialogue',{}).get('closed') else []
        interest=interests[-1] if interests else None
        if need.get('origin') in NATIVE_ORIGINS:
            question=need['contact_question'];evidence=need['contact_evidence']
        elif interest:
            topic=state['entities'][interest['value']]['name'];question='你最近还在关注'+topic+'吗，有什么想聊的新发现？'
            evidence=[{'source_id':interest['source_id'],'text':'对方此前表达过对'+topic+'的兴趣。',
                'quote':interest.get('quote',''),'epistemic_status':'reported'}]
        else:question='你最近怎么样，有什么想聊的近况吗？';evidence=[]
        need.update(mode='answer',subject=state['self_id'],phase='consider',response_kind='initiate_contact',
            motivation='seek_interlocutor_perspective' if need.get('origin') in NATIVE_ORIGINS else 'authorized_opportunity_and_own_connection_orientation',
            expression_origin={'kernel_inquiry_gap':'kernel_inquiry_continuation',
                'kernel_recalled_perspective':'kernel_memory_recollection',
                'kernel_native_interest':'kernel_own_interest'}.get(need.get('origin'),'kernel_authorized_contact'),
            contact_question=question,contact_evidence=evidence,autonomous_revision=True,
            appraisal={'own_feeling':'我愿意重新联系，了解对方愿意分享的近况。',
                'orientation_sources':[r['source_id'] for r in orientation],'trigger_origin':need['origin'],
                'contact_disposition':disposition})
        k.save(session,state,'contact_considered',{'need_id':need['id'],'decision':'express','question':question,
            'evidence':evidence,'orientation_sources':[r['source_id'] for r in orientation],'origin':need['origin'],'model_calls':0})
        return {'handled':True,'action':'consider_contact','decision':'express','model_calls':0}

    def reconcile(self,session,*,local_native=False):
        state=self.k.state(session)
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        orientation=[r for r in self.k.social.active(state,'values')
                     if r['subject']==state.get('self_id') and r['value'] in ('understanding','connection')]
        if local_native:
            return self._reconcile_native(session,state,person)
        if not orientation or self.k.social.preference(state,person) in ('silence','ask_first'):return
        disposition = approach(self.k, state, person, orientation, session=session)
        if disposition and disposition['decision'] == 'wait':return
        resumed=[]
        for need in state['needs']:
            if need.get('mode')=='contact' and need.get('phase')=='contact_wait' and need['status']=='waiting':
                need.update(status='open');resumed.append(need['id'])
        if resumed:self.k.save(session,state,'contact_conditions_changed',{'needs':resumed})
        self.consider_inquiry_contact(session,state,person)

    def consider_inquiry_contact(self,session,state,person,*,native_context=None):
        """Choose a known person as another source for an existing question.

        No inactivity timer, fake inbound stimulus or new permanent desire.
        An unanswered question stays one question across ticks and restarts.
        """
        k=self.k
        if state.get('dialogue',{}).get('closed'):return
        with k.db._get_connection() as c:
            authorized=c.execute('SELECT 1 FROM kernel_contact_requests WHERE session_id=? LIMIT 1',(session,)).fetchone()
        if not native_context and not authorized and session!=getattr(k.orch.deliberation_engine,'host_session_id',None):return
        if any(n.get('origin')=='kernel_inquiry_gap' and not n.get('contact_feedback') and n['status'] not in ('superseded','satisfied') for n in state['needs']):return
        interests=[r for r in k.social.active(state,'interested_in') if r['subject']==person]
        closed={t for a in state.get('ongoing_attention',{}).values() for t in a.get('closed_topics',[])}
        home=k.continuity.home(session);own=state if home==session else k.state(home)
        edges=k.social.active(own,'associated_with')
        own_interests={r['value']:r for r in self._persona_relations(own,'interested_in')} if native_context else {}
        candidates=[]
        for inquiry in own['needs']:
            production=bool(own.get('primary',{}).get('binding')=='production_opportunities_v1')
            if inquiry.get('mode')!='inquiry':continue
            if production:
                if inquiry['status'] in ('superseded','blocked','satisfied') or inquiry.get('wait_reason')=='interest_no_longer_supported':continue
            elif inquiry['status']!='waiting' or inquiry.get('wait_reason') not in ('no_untried_contact','no_supported_investment'):continue
            if inquiry['topic'] in closed:continue
            interest=next((r for r in interests if r['value']==inquiry['topic'] or k.social.path(edges,inquiry['topic'],r['value'])),None)
            if not interest and inquiry['topic'] not in own_interests:continue
            reads=[c for c in inquiry.get('contacts',[]) if c.get('success') and not c.get('reading_incomplete')]
            if native_context:
                reads=[read for read in reads if self._reading_text(home,own,read)]
            if not reads:continue
            # More documents do not make the same broad question new. Retain
            # its answer and let a genuinely different inquiry supply the next
            # question. Explicit requests to revisit still use the answer path.
            if any(n.get('contact_basis',{}).get('inquiry_id')==inquiry['id'] and n.get('contact_feedback')
                    for n in state['needs']):continue
            from psyche.local_cognitive_kernel import key
            basis=key([inquiry['id'],sorted(inquiry.get('knowledge',{})),[c['receipt_id'] for c in inquiry['contacts']]])
            if any(n.get('contact_basis',{}).get('signature')==basis for n in state['needs']):continue
            investment=k.desire.contact_priority(session,state,inquiry) if production else None
            if investment is not None and investment<=0:continue
            candidates.append((-investment if investment is not None else len(inquiry['knowledge']),inquiry['id'],inquiry,interest,basis,reads[-1]))
        if native_context:
            used={n.get('contact_basis',{}).get('topic') for n in state['needs'] if n.get('origin') in NATIVE_ORIGINS}
            candidates=[item for item in candidates if item[2]['topic'] not in used]
        if not candidates:return
        _,_,inquiry,interest,basis,read=min(candidates,key=lambda item:item[:2])
        name=own['entities'][inquiry['topic']]['name'];nid='curiosity_contact_'+basis
        question='我还想进一步了解'+name+'。你有没有相关的经历或线索愿意讲给我听？'
        need={'id':nid,'mode':'contact','subject':state.get('self_id'),'predicate':'contact',
            'source_id':read['receipt_id'],'quote':inquiry['question'],'status':'open','last_selected':0,
            'depends_on':[],'origin':'kernel_inquiry_gap','contact_question':question,
            'contact_basis':{'signature':basis,'inquiry_id':inquiry['id'],'topic':inquiry['topic'],'home_session':home,
                             'peer_interest_source':interest['source_id'] if interest else None},
            'contact_evidence':[{'source_id':read['receipt_id'],
                'text':'我已有关于'+name+'的持续问题，也读过相关资料，现在想了解对方的实际经历。','epistemic_status':'kernel_observed_gap'}]}
        if native_context:
            encounter,orientation=native_context
            need['native_local']=True
            need['contact_basis'].update(person=person,encounter_source=encounter['source_id'],
                orientation_sources=list(dict.fromkeys(r['source_id'] for r in orientation)))
            if interest:
                need['contact_evidence'].append({'source_id':interest['source_id'],'text':'对方此前表达过相关兴趣。','epistemic_status':'reported'})
            if own_interest:=own_interests.get(inquiry['topic']):
                need['contact_basis']['interest_source']=own_interest['source_id']
                need['contact_evidence'].append({'source_id':own_interest['source_id'],'text':'已保留的个人兴趣：'+name,
                                                 'quote':own_interest.get('quote',''),'epistemic_status':'kernel_self_interest'})
            need['contact_evidence'].append({'source_id':encounter['source_id'],'text':'这个联系人已有真实的本地交流。',
                                             'epistemic_status':'kernel_observed_state'})
        state['needs'].append(need)
        k.save(session,state,'inquiry_person_contact_selected',{'need_id':nid,'inquiry_id':inquiry['id'],
            'peer_interest_source':need['contact_basis']['peer_interest_source'],'question':question,'owner':'kernel','new_external_message_required':False,'model_calls':0})
        return nid

    def _native_context(self,session,state,person):
        if not person or not orientation_ready(state):
            return None
        with self.k.db._get_connection() as c:
            speakers=self._web_speakers(c,session)
            if not speakers:
                return None
            turns=c.execute('''SELECT r.source AS source_id,r.text,r.received AS created_at,r.speaker FROM reasoning_inbox r
                WHERE r.session=? AND r.origin='external' AND r.status='integrated'
                    AND r.speaker IN (?,?)
                UNION ALL
                SELECT n.source_id,i.text,m.timestamp AS created_at,n.speaker_id AS speaker FROM kernel_native_turns n
                JOIN kernel_inputs i ON i.source_id=n.source_id AND i.session_id=n.session_id
                JOIN messages m ON m.session_id=n.session_id AND m.message_id=n.message_id
                    AND m.role='user' AND m.content=i.text
                WHERE n.session_id=? AND n.status='integrated' AND i.origin='external'
                  AND n.speaker_id IN (?,?)
                  AND NOT EXISTS (SELECT 1 FROM reasoning_inbox r WHERE r.session=n.session_id AND r.source=n.source_id
                                  AND r.origin='external' AND r.status='integrated' AND r.speaker IN (?,?))
                ORDER BY created_at,source_id''',(session,*speakers,session,*speakers,*speakers)).fetchall()
            if speakers == ('local_user', SPEAKER) and c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='resident_subject_cognition'").fetchone():
                turns.extend(c.execute('''SELECT m.source AS source_id,m.received AS created_at,
                            '' AS text,? AS speaker FROM conversation_mail m
                    JOIN kernel_transitions t ON json_extract(t.detail_json,'$.source_id')=m.source
                    WHERE t.session_id=? AND t.kind='structured_experience_absorbed'
                      AND json_extract(t.detail_json,'$.scope')='conversation'
                      AND json_extract(t.detail_json,'$.speaker')=?
                      AND m.status='done' AND m.material=''
                      AND json_extract(m.packet,'$.input_mode')='subject_structured'
                    ORDER BY created_at,source_id''', (SPEAKER, session, SPEAKER)))
                turns.sort(key=lambda turn: (turn['created_at'] or 0., turn['source_id']))
        values=self._persona_relations(state,'values')
        values=[r for r in values if r['value'] in ('understanding','connection')]
        return (turns,values) if turns and values else None

    @staticmethod
    def _web_speakers(conn,session):
        rows=conn.execute('SELECT channel,bot_account,sender_id FROM session_bindings WHERE internal_session_id=? AND enabled=1',
                          (session,)).fetchall()
        if len(rows)!=1 or rows[0]['channel']!='web':
            return ()
        binding=rows[0]
        sender=binding['sender_id']
        # The original local Web ingress used a fixed speaker label.
        legacy = SPEAKER if (binding['bot_account'],sender)==('local_bot','local_user') else sender
        return sender,legacy

    @staticmethod
    def native_recipient(conn, session):
        rows = conn.execute('''SELECT binding_key,channel,bot_account,sender_id,created_at
            FROM session_bindings WHERE internal_session_id=? AND enabled=1''', (session,)).fetchall()
        if len(rows) != 1 or rows[0]['channel'] != 'web':
            return None
        return tuple(rows[0])

    def _reading_text(self,session,state,contact):
        """Confirm that an inquiry contact still identifies a complete local reading."""
        if not contact.get('success') or contact.get('reading_incomplete'):
            return ''
        resource=state['entities'].get(contact.get('resource'),{})
        route={'file':('read_file','path',resource.get('path')),
               'web':('web_fetch','url',resource.get('reader_url') or resource.get('url'))}.get(resource.get('kind'))
        if not route or not route[2]:
            return ''
        tool,parameter,location=route
        with self.k.db._get_connection() as c:
            row=c.execute("""SELECT params_json,result_json FROM actions
                WHERE session_id=? AND action_id=? AND status='success' AND tool_name=?""",
                (session,contact['receipt_id'],tool)).fetchone()
        if not row or not row['params_json'] or not row['result_json']:
            return ''
        try:
            params=json.loads(row['params_json'])
            receipt=json.loads(row['result_json'])
            result=receipt.get('result',{})
            if (params.get(parameter)!=location or receipt.get('action_id')!=contact['receipt_id']
                    or receipt.get('success') is not True or result.get('truncated') or result.get('error')
                    or result.get('status') in ('failed','error') or result.get('exists') is False):
                return ''
            text=self.k.continuity.reading_text(resource,result)
            return text if isinstance(text,str) and text.strip() else ''
        except (AttributeError,TypeError,ValueError):
            return ''

    def _persona_relations(self,state,predicate):
        return [r for r in self.k.social.active(state,predicate)
                if r['subject']==state.get('self_id') and orientation_row(state, r)]

    def native_contact_ready(self,session,state,person,need,*,now=None,recipient_since=None):
        basis=need['contact_basis']
        context=self._native_context(session,state,person)
        if (state.get('dialogue',{}).get('closed') or self.k.social.preference(state,person) in ('silence','ask_first')
                or not context or basis.get('person')!=person):
            return False
        turns,orientation=context
        decision = approach(self.k, state, person, orientation, now=now, session=session)
        if decision and decision['decision'] == 'wait':
            return False
        source=basis.get('peer_source') or basis.get('encounter_source')
        if not any(t['source_id'] == source and
                   (recipient_since is None or (t['created_at'] or 0.) >= recipient_since)
                   for t in turns):
            return False
        topic=basis['topic']
        closed={t for a in state.get('ongoing_attention',{}).values() for t in a.get('closed_topics',[])}
        if topic in closed:
            return False
        home=self.k.continuity.home(session)
        own=state if home==session else self.k.state(home)
        if need['origin']=='kernel_native_interest':
            return any(r['value']==topic and r['source_id']==need['contact_basis']['interest_source']
                       for r in self._persona_relations(own,'interested_in'))
        if need['origin']=='kernel_recalled_perspective':
            return self._perspective_ready(session,state,person,basis,turns,now=now)
        inquiry=next((n for n in own['needs'] if n['id']==basis['inquiry_id']),None)
        if (not inquiry or inquiry['status'] in ('superseded','satisfied','blocked')
                or inquiry.get('wait_reason')=='interest_no_longer_supported'):
            return False
        return any(self._reading_text(home,own,c) for c in inquiry['contacts'] if c['receipt_id']==need['source_id'])

    def _reconcile_native(self,session,state,person):
        k=self.k
        context=self._native_context(session,state,person)
        if not context:
            return None
        turns,orientation=context
        contacts=[n for n in state['needs'] if n.get('native_local') and n.get('origin') in NATIVE_ORIGINS]
        changed=[]
        for need in contacts:
            receipt=need.get('expression_receipt',{})
            if (not receipt.get('message_id') or need.get('contact_feedback')
                    or need['contact_basis'].get('person')!=person):
                continue
            recipient_topic=need['contact_basis']['topic']
            with k.db._get_connection() as c:
                sent=c.execute('SELECT timestamp FROM messages WHERE session_id=? AND message_id=? AND role=\'assistant\'',
                               (session,receipt['message_id'])).fetchone()
            if not sent:
                continue
            for turn in turns:
                if turn['created_at']<=sent[0]:
                    continue
                effect=k.desire.relationships.interpretation(state,{'topic':recipient_topic},need,turn)
                if effect:
                    need['contact_feedback']={**effect,'source_id':turn['source_id'],
                                              'observed_at':turn['created_at'],'question_fulfilled':False}
                    changed.append(need['id'])
                    break
        if changed:
            k.save(session,state,'native_contact_feedback_observed',{'needs':changed,'owner':'kernel','model_calls':0})
            return {'handled':True,'action':'integrate_native_contact_feedback','model_calls':0}
        revision = relational_expectation.revise(k,session,state,person,context)
        if revision:
            return revision
        if state.get('dialogue',{}).get('closed') or k.social.preference(state,person) in ('silence','ask_first'):
            return None
        disposition = approach(k, state, person, orientation, session=session)
        if disposition and disposition['decision'] == 'wait':
            old = state.get('experienced_contact_wait') or {}
            if old.get('source') != disposition['source']:
                state['experienced_contact_wait'] = disposition
                k.save(session,state,'experienced_contact_wait',disposition)
                return {'handled':True,'action':'wait_after_communication_feedback','model_calls':0}
            return None
        retired=[]
        for need in contacts:
            if (need['status']=='open' and not need.get('expression_receipt')
                    and not self.native_contact_ready(session,state,person,need)):
                k.supersede(need,'contact_basis_changed');retired.append(need['id'])
        if retired:
            k.save(session,state,'native_contact_basis_changed',{'needs':retired,'owner':'kernel','model_calls':0})
            return {'handled':True,'action':'retire_native_contact','model_calls':0}
        if any(not n.get('contact_feedback') and n['status']!='superseded' for n in contacts):
            return None
        recalled = self._recalled_perspective(session,state,person,contacts,orientation,turns)
        if recalled:
            return recalled
        inquiry=self.consider_inquiry_contact(session,state,person,native_context=(turns[-1],orientation))
        if inquiry:
            return {'handled':True,'action':'select_inquiry_contact','need_id':inquiry,'model_calls':0}
        return self._native_interest(session,state,person,contacts,turns[-1],orientation)

    def _perspective_ready(self,session,state,person,basis,turns,*,now=None):
        view = state.get('relational_expectation', {})
        if (view.get('person') != person or view.get('topic') != basis['topic']
                or view.get('peer_source') != basis['peer_source'] or view.get('decision') != 'consider_asking'):
            return False
        if not any(t['source_id']==basis['peer_source'] and basis['peer_quote'] in t['text'] for t in turns):
            return False
        last = state.get('dialogue_time', {}).get('last_contact', {})
        at = basis['at']
        welcome = view.get('preference') or {}
        if (view.get('previous_decision') in ('retain','respect_boundary') and welcome.get('value') == 'welcome'
                and last.get('source') == welcome['source']):
            at = max(at,welcome['at'])
        now = time.time() if now is None else now
        if not 0 <= now-at <= 300 or last.get('received',0) > at:
            return False
        if not any(a.get('source_id') == basis['peer_source'] and a.get('quote') == basis['peer_quote']
                   and a.get('attribution') == person and a.get('subject') == basis['topic']
                   and a.get('status') == 'active' and a.get('mode') == 'reported' for a in state['assertions']):
            return False
        closed = {topic for a in state.get('ongoing_attention', {}).values() for topic in a.get('closed_topics', ())}
        if basis['topic'] in closed:
            return False
        if card_id := basis.get('study_card'):
            card = private_study.shelf().get(card_id)
            record = state.get('private_study', {}).get('reading', {}).get(card_id, {})
            if not card or record.get('source') != basis['read_source']:
                return False
            with self.k.db._get_connection() as c:
                row = c.execute("""SELECT text FROM reasoning_inbox WHERE session=? AND source=? AND world=?
                    AND origin='private_reading' AND status='integrated'""",
                    (session,basis['read_source'],card['topic'])).fetchone()
            return bool(row and row[0] == private_study.material(card) and basis['read_quote'] in row[0])
        inquiry = next((n for n in state['needs'] if n['id'] == basis['inquiry_id']), None)
        if (not inquiry or inquiry['status'] in ('blocked','superseded','satisfied')
                or inquiry.get('wait_reason') == 'interest_no_longer_supported'):
            return False
        if inquiry['topic'] in closed:
            return False
        with self.k.db._get_connection() as c:
            row = c.execute("""SELECT text FROM reasoning_inbox WHERE session=? AND source=?
                AND origin='contact_observation' AND status='integrated'""",(session,basis['read_source'])).fetchone()
        return bool(row and basis['read_quote'] in row[0] and any(
            basis['read_quote'] in self._reading_text(session,state,c)
            for c in inquiry.get('contacts',()) if c['receipt_id']==basis['read_source']))

    def _recalled_perspective(self,session,state,person,contacts,orientation,turns):
        from psyche.local_cognitive_kernel import key

        basis = state.get('quiet_memory', {}).get('perspective')
        if not basis or not self._perspective_ready(session,state,person,basis,turns):
            return None
        topic = basis['topic']
        if any(n['contact_basis'].get('topic') == topic for n in contacts):
            return None
        label = state['entities'][topic]['name']
        peer_quote = basis['peer_quote'].rstrip('。')
        read_quote = basis['read_quote'].rstrip('。')
        question = f'你之前提过「{peer_quote}」。我读到的材料里有一句「{read_quote}」。关于{label}，你自己比较在意哪一点？'
        nid = 'recalled_contact_'+key([session,person,topic])
        state['needs'].append(dict(id=nid,mode='contact',subject=state['self_id'],predicate='contact',
            source_id=basis['read_source'],quote=basis['peer_quote'],status='open',last_selected=0,depends_on=[],
            origin='kernel_recalled_perspective',native_local=True,contact_question=question,
            contact_basis={**basis,'person':person,'orientation_sources':[r['source_id'] for r in orientation]},
            contact_evidence=[{'source_id':basis['read_source'],'text':basis['read_quote'],'epistemic_status':'recorded_material'},
                              {'source_id':basis['peer_source'],'text':basis['peer_quote'],'epistemic_status':'reported'}]))
        self.k.save(session,state,'recalled_perspective_selected',{'need_id':nid,'question':question,**basis})
        return {'handled':True,'action':'select_recalled_perspective','need_id':nid,'model_calls':0}

    def _native_interest(self,session,state,person,contacts,encounter,orientation):
        from psyche.local_cognitive_kernel import key

        k=self.k
        home=k.continuity.home(session)
        own=state if home==session else k.state(home)
        closed={t for a in state.get('ongoing_attention',{}).values() for t in a.get('closed_topics',[])}
        used={n.get('contact_basis',{}).get('topic') for n in contacts}
        # A topic about which the peer already supplied substantive material is
        # eligible only through a narrower inquiry with an actual evidence gap.
        covered={a['subject'] for a in state.get('assertions',[]) if a.get('attribution')==person
                 and a.get('predicate') not in ('name','interest','interested_in') and a.get('status')=='active'}
        interests=self._persona_relations(own,'interested_in')
        for interest in interests:
            topic=interest['value']
            name=own['entities'].get(topic,{}).get('name')
            if not name or topic in closed | used | covered:
                continue
            nid='native_contact_'+key([session,person,topic])
            if any(n['id']==nid for n in state['needs']):
                continue
            basis={'topic':topic,'person':person,'interest_source':interest['source_id'],'encounter_source':encounter['source_id'],
                   'orientation_sources':list(dict.fromkeys(r['source_id'] for r in orientation))}
            question='我对'+name+'还挺好奇。你有过和它有关的经历吗？愿意的话，可以讲给我听。'
            evidence=[{'source_id':interest['source_id'],'text':'已保留的个人兴趣：'+name,
                       'quote':interest.get('quote',''),'epistemic_status':'kernel_self_interest'},
                      {'source_id':encounter['source_id'],'text':'这个联系人已有真实的本地交流。',
                       'epistemic_status':'kernel_observed_state'}]
            state['needs'].append({'id':nid,'mode':'contact','subject':state['self_id'],'predicate':'contact',
                'source_id':interest['source_id'],'quote':interest.get('quote') or name,'status':'open','last_selected':0,
                'depends_on':[],'origin':'kernel_native_interest','native_local':True,
                'contact_question':question,'contact_evidence':evidence,'contact_basis':basis})
            k.save(session,state,'native_interest_contact_selected',{'need_id':nid,'basis':basis,'owner':'kernel','model_calls':0})
            return {'handled':True,'action':'select_native_interest_contact','need_id':nid,'model_calls':0}
        return None
