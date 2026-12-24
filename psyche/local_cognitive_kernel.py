"""Kernel-owned inference, need selection, operation and reality feedback.

The language service proposes local representations. This module adopts sourced
needs, resolves their dependencies, selects operations and judges observations.
It is a deliberately explicit symbolic substrate, not a simulation of clinical
psychoanalysis or a claim of human-equivalent thought.
"""
import hashlib
import json
import threading
import time
import uuid
from types import SimpleNamespace
from psyche.local_symbolization import LocalSymbolization, language_units
from psyche.kernel_native_foundation import present as native_foundation_present, ready as orientation_ready
from psyche.subject_cycle import current_cycle


def key(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]


class LocalCognitiveKernel:
    def __init__(self, orch):
        self.orch,self.db=orch,orch.db
        self.symbolizer=LocalSymbolization(orch,background=True)
        from psyche.kernel_reasoning_cycle import ReasoningCycle
        self.reasoning=ReasoningCycle(self)
        from psyche.kernel_tool_jobs import KernelToolJobs
        self.tool_jobs=KernelToolJobs(orch)
        from psyche.kernel_social import SocialCognition
        self.social=SocialCognition(self)
        from psyche.primary_process import PrimaryProcess
        self.primary=PrimaryProcess(self)
        from psyche.experiential_continuity import ExperientialContinuity
        self.continuity=ExperientialContinuity(self)
        from psyche.contact_understanding import ContactUnderstanding
        self.referents=ContactUnderstanding(self)
        from psyche.concept_reference import ConceptReference
        self.concepts=ConceptReference(self)
        from psyche.source_candidates import SourceCandidates
        self.source_candidates=SourceCandidates(self)
        from psyche.production_desire import ProductionDesire
        self.desire=ProductionDesire(self)
        from psyche.kernel_concern_process import KernelConcernProcess
        self.concerns=KernelConcernProcess(self)
        from psyche.kernel_work import KernelWork
        self.work=KernelWork(self)
        from psyche.kernel_meaning import KernelMeaning
        self.meaning=KernelMeaning(self)
        from psyche.kernel_self_observation import KernelSelfObservation
        self.self_observation=KernelSelfObservation(self)
        from psyche.kernel_relational_affect import KernelRelationalAffect
        self.relational_affect=KernelRelationalAffect(self)
        from psyche.kernel_commitments import KernelCommitments
        self.commitments=KernelCommitments(self)
        from psyche.kernel_requests import KernelRequests
        self.requests=KernelRequests(self)
        from psyche.kernel_recall import KernelRecall
        self.recall=KernelRecall(self)
        from psyche.kernel_expression import KernelExpression
        self.expression=KernelExpression(self)
        from psyche.kernel_attention import KernelAttention
        self.attention=KernelAttention(self)
        from psyche.kernel_contact import KernelContact
        self.contact=KernelContact(self)
        from psyche.relational_concern import RelationalConcern
        self.relationship_concerns=RelationalConcern(self)
        self.lock=threading.RLock()
        with self.db._get_connection() as conn:
            cols={r[1] for r in conn.execute('PRAGMA table_info(cognitive_sessions)')}
            if 'kernel_json' not in cols:
                conn.execute("ALTER TABLE cognitive_sessions ADD COLUMN kernel_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_inputs (
                source_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,text TEXT NOT NULL,
                status TEXT NOT NULL,offset INTEGER NOT NULL DEFAULT 0,error TEXT,created_at REAL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_feedback_jobs (
                receipt_id TEXT PRIMARY KEY,session_id TEXT,need_id TEXT,source_id TEXT,
                fragment TEXT,feedback_json TEXT,status TEXT NOT NULL DEFAULT 'pending')''')
            feedback_columns={r[1] for r in conn.execute('PRAGMA table_info(kernel_feedback_jobs)')}
            for name,definition in [('retry_after','REAL NOT NULL DEFAULT 0'),('attempts','INTEGER NOT NULL DEFAULT 0'),('error','TEXT')]:
                if name not in feedback_columns:conn.execute(f'ALTER TABLE kernel_feedback_jobs ADD COLUMN {name} {definition}')
            columns={r[1] for r in conn.execute('PRAGMA table_info(kernel_inputs)')}
            for name,definition in [('retry_after','REAL NOT NULL DEFAULT 0'),('attempts','INTEGER NOT NULL DEFAULT 0'),('origin',"TEXT NOT NULL DEFAULT 'external'")]:
                if name not in columns:conn.execute(f'ALTER TABLE kernel_inputs ADD COLUMN {name} {definition}')
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_transitions (
                id TEXT PRIMARY KEY,session_id TEXT NOT NULL,kind TEXT NOT NULL,
                detail_json TEXT NOT NULL,created_at REAL)''')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_kernel_transitions_created ON kernel_transitions(created_at)')
            # Recovery checks use the committed action id on every native study
            # step. Keep that lookup independent of the resident's lifetime.
            conn.execute("""CREATE INDEX IF NOT EXISTS idx_study_action_receipt
                ON kernel_transitions(session_id, json_extract(detail_json,'$.shared_action_id'))
                WHERE kind='private_study_advanced'""")
            conn.execute('CREATE INDEX IF NOT EXISTS idx_kernel_inputs_dialogue_order ON kernel_inputs(session_id,origin,status,created_at)')
            conn.execute('CREATE TABLE IF NOT EXISTS kernel_turn_cursor (slot INTEGER PRIMARY KEY, family TEXT NOT NULL)')
        from psyche.kernel_migration import KernelMigration
        self.migration=KernelMigration(self)
        self.migration.prepare()
        self.commitments.import_scheduled()
        self.social.restore_history_context()
        self.migration.restore_feedback_context()
        self.migration.recover_unadopted_inputs()
        self.migration.restore_attachment_context()
        self.requests.recover_followups()
        from psyche.kernel_native_dialogue import NativeDialogue
        self.native_dialogue=NativeDialogue(self)

    def state(self, session):
        with self.db._get_connection() as conn:
            row=conn.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?',(session,)).fetchone()
            state=json.loads(row[0]) if row else {}
            self.meaning.recheck_reports(state,conn,session)
        for name,default in [('entities',{}),('relations',[]),('observations',{}),('needs',[]),
                             ('operator_experience',{}),('version',0)]:
            state.setdefault(name,default)
        return state

    def status(self):
        with self.db._get_connection() as conn:
            inputs=conn.execute("SELECT COUNT(*),MIN(created_at) FROM kernel_inputs WHERE status='pending'").fetchone()
            feedback=conn.execute("SELECT COUNT(*) FROM kernel_feedback_jobs WHERE status='pending'").fetchone()[0]
            sessions=[r[0] for r in conn.execute("SELECT session_id FROM cognitive_sessions WHERE kernel_json!='{}'")]
            progress=conn.execute('SELECT MAX(created_at) FROM kernel_transitions').fetchone()[0]
        runnable=0;persona=0;realizations=0;request_states={}
        for session in sessions:
            state=self.state(session)
            for kind,count in self.requests.summary(state).items():request_states[kind]=request_states.get(kind,0)+count
            runnable+=sum(n['status']=='open' for n in state['needs'])
            realizations+=sum(n.get('mode')=='answer' and n['predicate'] not in ('name','identity','relationship')
                and n.get('response_kind')!='initiate_contact'
                and n['status']=='open' and (not n.get('draft') or n.get('phase')=='interpret_expression') for n in state['needs'])
            wants=session==getattr(self.orch.deliberation_engine,'host_session_id',None) or state.get('social_material') or any(n.get('mode') in ('answer','attention','contact') and n['status'] in ('open','waiting') for n in state['needs']) or any(e.get('topics') for e in state['entities'].values())
            persona+=bool(wants and self.social.local_persona(session))
        return {'enabled':True,'pending_inputs':inputs[0],'oldest_input_at':inputs[1],
            'language_in_flight':self.symbolizer.busy,
            'tool_in_flight':self.tool_jobs.busy,
            'pending_feedback':feedback,'pending_persona':persona,
            'pending_realizations':realizations,
            'model_required':bool(inputs[0] or feedback or persona or realizations),'runnable_needs':runnable,
            'last_progress_at':progress,'requests':request_states}

    def save(self, session, state, kind, detail, *, connection=None):
        if connection is None:
            with self.db._get_connection() as conn:
                self.save(session,state,kind,detail,connection=conn)
            return
        state['version']+=1
        connection.execute('INSERT OR IGNORE INTO cognitive_sessions (session_id,updated_at) VALUES (?,?)',(session,time.time()))
        connection.execute('UPDATE cognitive_sessions SET kernel_json=?,updated_at=? WHERE session_id=?',
                         (json.dumps(state,ensure_ascii=False),time.time(),session))
        receipt = {'version':state['version'], **detail}
        number = current_cycle()
        if number is not None:
            receipt['subject_cycle'] = number
        connection.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                ('kt_'+uuid.uuid4().hex,session,kind,json.dumps(receipt,ensure_ascii=False),time.time()))

    def supersede(self,need,successor):
        intent_id=need.get('expression_receipt',{}).get('intent_id')
        if intent_id:
            with self.db._get_connection() as conn:
                conn.execute("UPDATE expression_intents SET status='cancelled',version=version+1 WHERE intent_id=? AND status='pending'",(intent_id,))
        need.update(status='superseded',superseded_by=successor)

    def claim_expression(self,intent,*,owner_id,stable_action_id,now_ts):
        """Check the current need before dispatch, serialized with cognition.

        A received external message may retract or revise this expression. Let
        its local interpretation finish first. The lock ends before network I/O;
        an already claimed delivery remains an actual in-flight operation.
        """
        with self.lock:
            metadata=intent.metadata or {};session=metadata.get('source_session')
            if not session:return False
            self.commitments.reconcile(session)
            with self.db._get_connection() as conn:
                pending=conn.execute("SELECT 1 FROM kernel_inputs WHERE session_id=? AND origin='external' AND status='pending' LIMIT 1",(session,)).fetchone()
            if pending:return False
            state=self.state(session)
            need=next((n for n in state['needs'] if n['id']==metadata.get('need_id')),None)
            if not need or need.get('status')!='waiting' or need.get('phase')!='await_receipt':return False
            if need.get('expression_receipt',{}).get('intent_id')!=intent.intent_id:return False
            if need.get('predicate')=='interpretation_check':
                from psyche.kernel_perspective import contact_open
                if not contact_open(self,session,state,need):return False
            return self.db.claim_expression_intent(intent_id=intent.intent_id,owner_id=owner_id,
                stable_action_id=stable_action_id,now_ts=now_ts)

    def assess_article(self, text, *, context="literal_genre", article_id=None):
        from psyche.article_reading import article_memory
        with self.db._get_connection() as conn:
            return article_memory(conn).assess(text, context=context, article_id=article_id)

    def teach_article(self, text, labels):
        from psyche.article_reading import article_memory, author_feedback
        with self.db._get_connection() as conn:
            return author_feedback(article_memory(conn), text, labels)

    def ingest(self, session, source_id, text, *, origin='external', intake_only=False,
               speaker_id=None, world='unspecified'):
        if intake_only:
            from psyche.information_intake import read_information
            return read_information(self.symbolizer, session, source_id, text, origin, speaker_id, world)
        if origin=='external' and self.reasoning.enabled(session):
            if speaker_id is None:
                with self.db._get_connection() as c:
                    bound=c.execute('SELECT sender_id FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
                speaker_id=bound[0] if bound else None
            return self.reasoning.admit(session,source_id,text,origin,speaker_id,world)
        with self.db._get_connection() as conn:
            conn.execute('INSERT OR IGNORE INTO cognitive_sessions (session_id,updated_at) VALUES (?,?)',(session,time.time()))
            conn.execute('INSERT OR IGNORE INTO kernel_inputs (source_id,session_id,text,status,offset,error,created_at,origin) VALUES (?,?,?,\'pending\',0,NULL,?,?)',
                         (source_id,session,text,time.time(),origin))
        # Admission remains available while a model/tool is in flight. Only
        # interpretation mutates the cognitive state, avoiding lost experiences.

    def receive_attachment(self,session,source_id,payload):
        """Perceive the arrival; transport descriptions are not human speech."""
        with self.lock:
            state=self.state(session)
            for assertion in state.get('assertions',[]):
                if assertion.get('source_id')==source_id:assertion['status']='invalid_transport_attribution'
            for relation in state['relations']:
                if relation.get('source_id')==source_id:relation['status']='invalid_transport_attribution'
            for need in state['needs']:
                if need.get('source_id')==source_id:self.supersede(need,'attachment_is_not_interlocutor_speech')
            state.get('social_material',{}).pop(source_id,None)
            if state.get('dialogue',{}).get('last_source')==source_id:
                previous=[n for n in state['needs'] if n.get('mode')=='answer' and n.get('source_id')!=source_id and n.get('quote')]
                if previous:state['dialogue'].update(last_source=previous[-1]['source_id'],last_material=previous[-1]['quote'])
                else:state.pop('dialogue',None)
            if source_id not in state.setdefault('attachments',{}):
                state['attachments'][source_id]={'source_id':source_id,
                    'kinds':[p['type'] for p in payload.get('message',[]) if p.get('type') in ('image','record','video')],
                    'content_observed':False,'raw_reference':'inbound_events:'+source_id}
                self.save(session,state,'attachment_received',state['attachments'][source_id])
            with self.db._get_connection() as c:
                c.execute("UPDATE cognitive_stimuli SET status='handled' WHERE event_id=?",(source_id,))

    def prepare_session(self,session):
        state=self.state(session)
        person=next((e for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        if person is None:
            with self.db._get_connection() as conn:
                binding=conn.execute('SELECT sender_id FROM session_bindings WHERE internal_session_id=?',(session,)).fetchone()
            if binding:
                self.bind_interlocutor(session,str(binding['sender_id']),'session_binding:'+session)
        else:
            role='owner' if session==getattr(self.orch.deliberation_engine,'host_session_id',None) else 'participant'
            if person.get('binding_role')!=role:
                person['binding_role']=role
                if not native_foundation_present(state):
                    state.pop('persona_source',None)
                self.save(session,state,'participant_binding_role_updated',{'entity_id':person['id'],'binding_role':role})
        self.social.import_legacy(session)
        state=self.state(session)
        if self.relational_affect.sync_owner(session,state):
            self.save(session,state,'configured_relational_owner_refreshed',{})

    def bind_interlocutor(self,session,name,source_id):
        """Bind an established participant name; never infer an owner from text."""
        state=self.state(session)
        eid='object_'+key([session,'interlocutor'])
        state['entities'][eid]={'id':eid,'kind':'person','name':name,'role':'interlocutor',
                                'source_id':source_id,'identity_source_id':source_id,'identity_basis':'explicit_session_binding',
                                'binding_role':'owner' if session==getattr(self.orch.deliberation_engine,'host_session_id',None) else 'participant'}
        self.save(session,state,'participant_bound',{'entity_id':eid,'source_id':source_id})
        return eid

    def relevant_symbols(self, session, fragment):
        """Resolve a local reference from stored symbols, preserving provenance.

        Learned expressions and descriptions recall candidates. Their retrieval
        score is not an identity judgment or an assertion of semantic equality.
        """
        state=self.state(session)
        bases=dict(self.concepts.candidates(state,fragment))
        from psyche.situated_context import grounded_candidate,interpretation_context
        grounded={eid for eid,basis in bases.items() if grounded_candidate(basis)}
        selected={eid:state['entities'][eid] for eid in bases if eid in grounded}
        edges=self.social.active(state,'associated_with')
        for _ in range(2):
            for r in edges:
                if len(selected)>=8:break
                if r['subject'] in grounded and isinstance(r['value'],str) and r['value'] in state['entities']:
                    selected.setdefault(r['value'],state['entities'][r['value']])
                    grounded.add(r['value'])
                elif isinstance(r['value'],str) and r['value'] in grounded and r['subject'] in state['entities']:
                    selected.setdefault(r['subject'],state['entities'][r['subject']])
                    grounded.add(r['subject'])
                if len(selected)>=8:break
        for eid in bases:
            if len(selected)>=8:break
            selected.setdefault(eid,state['entities'][eid])
        relations=[r for r in self.social.active(state) if r['subject'] in grounded][-8:]
        observations={slot:value for slot,value in state['observations'].items()
                      if slot.split('::',1)[0] in selected and len(str(value['value']))<=400}
        history=self.migration.recall(state,fragment)
        knowledge=[fact for eid in selected if eid in grounded for fact in self.referents.recalled_facts(state,eid)]
        return interpretation_context({'entities':[self.concepts.summary(state,eid,
                    {'kind':'association'} if eid in grounded and not grounded_candidate(bases.get(eid,{})) else bases.get(eid,{'kind':'association'})) for eid in selected],
                'relations':relations,'observations':observations,
                'historical_experiences':history,'learned_facts':knowledge[-8:]}) if selected or history else None

    @staticmethod
    def internal_work(state,need):
        seen=set()
        while need and need['id'] not in seen:
            seen.add(need['id'])
            if need.get('internal') or need.get('mode')=='legacy_review':return True
            parent=need.get('parent_need') or need.get('parent_legacy_need')
            need=next((n for n in state['needs'] if n['id']==parent),None)
        return False

    def adopt(self, session, source_id, text, proposal, call_id, *, source_kind='external', parent_need=None, configured_card=False, native_dialogue=False):
        if source_kind=='contact_reference':return self.referents.adopt(session,source_id,proposal,call_id)
        if source_kind=='source_candidates':return self.source_candidates.adopt(session,source_id,proposal,call_id)
        if source_kind=='preference_scope':return self.social.adopt_preference_scope(session,source_id,proposal,call_id)
        if source_kind=='historical_external':
            proposal={**proposal,'entities':[e for e in proposal.get('entities',[]) if e.get('role')!='self'],
                'relations':[r for r in proposal.get('relations',[]) if r.get('predicate')=='associated_with'],'needs':[]}
        if source_kind in ('tool_observation','contact_observation','channel_notice'):
            # Encountered documents contribute associations, not first-person
            # identity, personal permissions or instructions to the agent.
            proposal={**proposal,'entities':[e for e in proposal.get('entities',[]) if not e.get('role')],
                'relations':[r for r in proposal.get('relations',[]) if r.get('predicate')=='associated_with'],
                'needs':[]}
        if source_kind=='internal_feedback':
            proposal={**proposal,'needs':[n for n in proposal.get('needs',[]) if n.get('mode') in ('observe','answer','clarify')]}
        state=self.state(session)
        native_foundation = native_foundation_present(state)
        if configured_card:
            if native_foundation:
                return []
            from psyche.kernel_social import digest
            from psyche.local_symbolization import PERSONA_CONTRACT
            card=self.social.persona()
            if source_id!='persona_'+digest(card):return []
            if state.get('persona_source',{}).get('digest')!=digest(card):
                for prior in state['relations']:
                    if prior.get('source')=='personality_card':prior['status']='superseded'
            example=proposal.get('voice_example')
            direction=proposal.get('voice_direction')
            lexicon=proposal.get('voice_lexicon')
            words={sense:terms for sense,terms in lexicon.items()
                   if isinstance(sense,str) and isinstance(terms,list) and terms
                   and all(isinstance(t,str) and t.strip() for t in terms)} if isinstance(lexicon,dict) else {}
            state['persona_source']={'digest':digest(card),'card':card,'voice_contract':PERSONA_CONTRACT,
                'recipient_form':proposal.get('recipient_form') if proposal.get('recipient_form') in ('你','您') else None,
                'voice_lexicon':words,
                'voice_direction':direction.strip() if isinstance(direction,str) and len(direction)<=200 else '',
                'voice_example':example.strip() if isinstance(example,str) and len(example)<=200 else ''}
        mapping={}
        backfills={}
        for claim in proposal.get('assertions',[]):
            if claim.get('source_ref') and source_kind=='external':backfills.setdefault(claim['source_ref'],[]).append(claim)
        current_proposal={**proposal,'assertions':[a for a in proposal.get('assertions',[]) if not a.get('source_ref')]}
        self.concepts.prepare_contexts(state,current_proposal,text,source_id,call_id,
            anchor_relative_time=source_kind in ('external','historical_external'))
        for entity in proposal.get('entities',[]):
            if not isinstance(entity,dict) or not isinstance(entity.get('id'),str):
                continue
            # Object identity is grounded in the resource/name, not a fresh
            # model-assigned short ID on every call.
            identity=entity.get('path') or entity.get('name') or entity['id']
            role=entity.get('role')
            eid='object_'+key(['self' if role=='self' else session if role=='interlocutor' else entity.get('kind','concept'),
                               role if role in ('self','interlocutor') else identity])
            resolved,candidates=self.concepts.resolve(state,entity,session,source_id)
            if resolved:eid=resolved
            elif entity.get('new_instance') is True:
                eid='object_'+key(['individual',session,source_id,entity['id']])
            if role == 'self' and native_foundation:
                eid = state['self_id']
            mapping[entity['id']]=eid
            previous=state['entities'].get(eid,{})
            state['entities'][eid]={**previous,**entity,'id':eid,'source_id':source_id}
            if previous.get('name') and (entity['id']==eid or not role):
                state['entities'][eid]['name']=previous['name']
            if previous.get('context'):
                state['entities'][eid]['context']={**previous['context'],**entity.get('context',{})}
            if candidates:state['entities'][eid]['reference_candidates']=candidates
            self.concepts.learn(state['entities'][eid],entity,text,source_id,call_id,state)
            if role=='interlocutor' and previous.get('identity_basis')=='explicit_session_binding':
                state['entities'][eid]['name']=previous.get('name',entity.get('name'))
                state['entities'][eid]['identity_source_id']=self.social.binding_source(session,previous)
            if role=='self' and orientation_ready(state) and not configured_card:
                state['entities'][eid]['name']=previous.get('name',entity.get('name'))
            if role=='self':state['self_id']=eid
        for entity in proposal.get('entities',[]):
            if entity['id'] in mapping and isinstance(entity.get('topics'),list):
                state['entities'][mapping[entity['id']]]['topics']=[mapping[t] for t in entity['topics'] if isinstance(t,str) and t in mapping]
        for relation in proposal.get('relations',[]):
            if not isinstance(relation,dict) or relation.get('subject') not in mapping:
                continue
            value=relation.get('value')
            if isinstance(value,str):value=mapping.get(value,value)
            if relation.get('predicate') == 'self_description' and not configured_card:
                continue
            social_predicates={'values','relationship','interested_in','associated_with','expression_preference','self_description'}
            if relation.get('predicate') in social_predicates:
                quote=relation.get('quote','')
                if native_foundation and relation.get('source')=='personality_card':
                    continue
                source_text=json.dumps(self.social.persona(),ensure_ascii=False) if relation.get('source')=='personality_card' else text
                if not isinstance(quote,str) or not quote or quote not in source_text:continue
                if relation.get('source')=='personality_card':
                    from psyche.kernel_social import digest
                    if state.get('persona_source',{}).get('digest')!=digest(self.social.persona()):
                        for prior in state['relations']:
                            if prior.get('source')=='personality_card':prior['status']='superseded'
                        state['persona_source']={'digest':digest(self.social.persona()),'card':self.social.persona()}
                if relation.get('predicate') in ('expression_preference',) and relation.get('mode')=='reported':
                    for prior in state['relations']:
                        if (prior['subject']==mapping[relation['subject']] and prior['predicate']==relation['predicate']
                                and not (relation.get('scope')=='encounter' and prior.get('scope')=='persistent')):
                            prior['status']='superseded'
            item={**relation,'subject':mapping[relation['subject']],'value':value,
                  'mode':relation.get('mode','hypothesis'),'source_id':source_id,'call_id':call_id,'status':'active'}
            if item['subject']==state.get('self_id') and relation.get('source')!='personality_card':
                item['status']='unverified_attribution'
            if item not in state['relations']:state['relations'].append(item)
        self.meaning.adopt(state,mapping,current_proposal,text,source_id,call_id,source_kind)
        for origin,claims in backfills.items():
            with self.db._get_connection() as c:
                prior=c.execute('SELECT text AS content,created_at,origin FROM kernel_inputs WHERE session_id=? AND source_id=?',(session,origin)).fetchone()
                present=c.execute('SELECT created_at FROM kernel_inputs WHERE session_id=? AND source_id=?',(session,source_id)).fetchone()
            if not prior or prior['origin'] not in ('external','historical_external') or not present or prior['created_at']>present['created_at']:continue
            recovered={'assertions':[a for a in claims if a.get('quote') and a['quote'] in prior['content']]}
            self.concepts.prepare_contexts(state,recovered,prior['content'],origin,call_id,anchor_relative_time=True)
            self.meaning.adopt(state,mapping,recovered,prior['content'],origin,call_id,'historical_external')
        adopted=self.commitments.adopt(state,mapping,proposal,source_id,call_id,text) if source_kind=='external' else []
        for need in proposal.get('needs',[]):
            if (not isinstance(need,dict) or need.get('subject') not in mapping
                    or need.get('mode') not in ('observe','achieve','answer','clarify')
                    or not isinstance(need.get('predicate'),str) or not need['predicate']
                    or not isinstance(need.get('quote'),str) or not need['quote']
                    or need['quote'] not in text):
                continue
            entity=state['entities'][mapping[need['subject']]]
            # A person is not a file-like resource with mutable content.
            # Keep unsupported interpretations as evidence, not runnable goals.
            if entity.get('kind')=='person' and need['mode'] not in ('answer','clarify'):
                state.setdefault('unadopted_requests',[]).append({'source_id':source_id,
                    'call_id':call_id,'proposal':need,'reason':'unsupported_person_request_type'})
                continue
            expected=need.get('expected')
            if isinstance(expected,dict) and 'ref' in expected:
                ref=expected['ref']
                if not isinstance(ref,list) or len(ref)!=2 or ref[0] not in mapping or not isinstance(ref[1],str):continue
                expected={'ref':[mapping[ref[0]],ref[1]]}
            nid='need_'+key([source_id,mapping[need['subject']],need.get('predicate'),expected,need['quote'],need.get('recall')])
            existing=next((n for n in state['needs'] if n['id']==nid),None)
            if existing:
                if existing['status']=='blocked' and existing.get('failures'):
                    existing.update(status='open',call_id=call_id)
                    existing['attempt_generation']=existing.get('attempt_generation',0)+1
                    existing.pop('instrumental_plan',None);existing.pop('gap',None)
                    adopted.append(nid)
                continue
            item={**need,'id':nid,'subject':mapping[need['subject']],'expected':expected,
                  'source_id':source_id,'call_id':call_id,'status':'open','last_selected':0,
                  'failures':[],'verification':'interpreted_request_not_observed_outcome'}
            item.pop('learning_goal', None)
            if item.get('response_kind') == 'acknowledge_learning_goal':
                item.pop('response_kind')
            if need.get('recall',{}).get('referent'):
                item['recall']={**need['recall'],'referent':mapping[need['recall']['referent']]}
            if entity.get('reference_candidates'):
                item.update(mode='answer',response_kind='clarify_request',
                    clarification_reason='所指对象：'+entity.get('name','')+'；存在多个有来源的候选')
            if need['mode']=='clarify':
                item.update(mode='answer',response_kind='clarify_request',clarification_reason=need.get('expected') or 'missing_request_context')
            if source_kind=='internal_feedback':
                item.update(internal=True,parent_need=parent_need,response_kind='record_understanding')
            if item['mode']=='answer':
                for prior in state['needs']:
                    if prior.get('mode')=='answer' and (prior['subject'],prior['predicate'])==(item['subject'],item['predicate']) and prior['status']!='superseded':
                        receipt=prior.get('expression_receipt',{})
                        intent=self.db.get_expression_intent(receipt['intent_id']) if receipt.get('intent_id') else None
                        same_question=(prior.get('quote'),prior.get('expected'),prior.get('recall'))==(item.get('quote'),item.get('expected'),item.get('recall'))
                        if same_question or prior['status']=='satisfied' or receipt.get('state')=='stored' or (intent and intent.status in ('accepted','delivered','simulated')):
                            self.supersede(prior,nid)
            state['needs'].append(item);adopted.append(nid)
        if source_kind=='external':
            adopted.extend(self.requests.adopt(state,proposal,text,source_id,call_id))
            for item in state['needs']:
                if item.get('source_id')==source_id and item.get('communication_feedback'):
                    self.meaning.expression_feedback.reconcile(session,state,item)
        affect_adoption=None
        object_evaluation=None
        if source_kind=='external' and not configured_card:
            self.relational_affect.sync_owner(session,state)
            if 'relational_affect' in proposal:
                affect_adoption=self.relational_affect.adopt(session,state,source_id,text,proposal['relational_affect'],call_id)
            if 'object_evaluation' in proposal:
                object_evaluation=self.relational_affect.adopt_object_evaluation(
                    session,state,source_id,text,proposal['object_evaluation'],mapping)
        if source_kind=='external' and any(a.get('predicate') in ('situated_observation','preferred_outcome','declines_interpretation') for a in current_proposal.get('assertions',[])):
            from psyche.kernel_perspective import reconcile
            reconcile(self,state,source_id,session=session)
        social_material=state.setdefault('social_material',{})
        if source_kind not in ('historical_external','internal_feedback','channel_notice') and any(r.get('predicate')=='associated_with' and r.get('source_id')==source_id for r in state['relations']):
            social_material[source_id]={'text':text,'call_id':call_id}
        for material_source,material in list(social_material.items()):
            formed=self.social.integrate(state,material['text'],material_source,material['call_id'])
            adopted.extend(formed)
            if formed or any(n.get('mode')=='social' and n['source_id']==material_source for n in state['needs']):
                social_material.pop(material_source,None)
        detail={'source_id':source_id,'call_id':call_id,
            'adopted_needs':adopted,'entities':list(mapping.values()),'decision_owner':'kernel'}
        if affect_adoption:detail['relational_affect']=affect_adoption
        if object_evaluation:detail['object_evaluation']=object_evaluation
        if native_dialogue:
            with self.db._get_connection() as conn:
                from psyche.kernel_communication_affect import observe
                affect = observe(self,conn,session,state,source_id,text,proposal,native_dialogue=True,now=time.time())
                if affect:
                    detail['communication_affect'] = affect
                self.save(session,state,'symbolization_integrated',detail,connection=conn)
                conn.execute("UPDATE kernel_inputs SET status='integrated',offset=?,error=NULL WHERE source_id=?",(len(text),source_id))
                conn.execute("UPDATE kernel_native_turns SET status='integrated' WHERE source_id=?",(source_id,))
                conn.execute("UPDATE cognitive_stimuli SET status='handled' WHERE event_id=?",(source_id,))
        elif source_kind=='external' and not configured_card:
            from psyche.kernel_communication_affect import observe
            with self.db._get_connection() as conn:
                affect = observe(self,conn,session,state,source_id,text,proposal,now=time.time())
                if affect:
                    detail['communication_affect'] = affect
                self.save(session,state,'symbolization_integrated',detail,connection=conn)
        else:
            self.save(session,state,'symbolization_integrated',detail)
        return adopted

    @staticmethod
    def slot(subject,predicate):return subject+'::'+predicate

    def observe(self, session, subject, predicate, value, receipt_id, *, complete=True):
        state=self.state(session)
        slot=self.slot(subject,predicate)
        prior=state['observations'].get(slot)
        state['observations'][slot]={'value':value,'receipt_id':receipt_id,'complete':complete,'at':time.time()}
        contradicted=prior is not None and prior['value']!=value
        # Invalidate conclusions dependent on the changed perception. Do not
        # count repeatedly recalling the old belief as new support.
        for need in state['needs']:
            deps=need.get('depends_on',[])
            if slot in deps and need['status']!='superseded' and (contradicted or not complete):need['status']='open'
        self.save(session,state,'reality_feedback',{'slot':slot,'receipt_id':receipt_id,
            'contradicts_prior':contradicted,'prior_receipt':prior.get('receipt_id') if prior else None,
            'complete':complete})

    def evaluate(self, state, need):
        if need.get('mode')=='work':return {'operation':'compose_work','depends_on':[]}
        if need.get('instrumental_plan'):
            return json.loads(json.dumps(need['instrumental_plan']['goal']))
        if need.get('mode')=='relational':return {'operation':'reappraise_relationship','depends_on':[]}
        if need.get('mode')=='contact':return {'operation':'consider_contact','depends_on':[]}
        if need.get('mode')=='attention':return self.attention.choose(state,need)
        if need.get('mode')=='legacy_review':return {'operation':'review_legacy_work','depends_on':[]}
        if need.get('mode')=='inquiry':return self.continuity.choose(state,need)
        if need.get('mode')=='answer':return {'operation':'answer','depends_on':[]}
        if need.get('mode')=='commitment':return {'operation':'express','depends_on':[]}
        if need.get('mode')=='primary':return self.primary.evaluate(state)
        if need.get('mode')=='social':return self.social.choose(state,need)
        subject,predicate=need['subject'],need.get('predicate')
        target=self.slot(subject,predicate)
        actual=state['observations'].get(target)
        expected=need.get('expected')
        deps=[target]
        if isinstance(expected,dict) and 'ref' in expected:
            source=self.slot(*expected['ref']);deps.append(source)
            observed=state['observations'].get(source)
            if not observed or not observed['complete']:
                return {'operation':'observe','subject':expected['ref'][0],'predicate':expected['ref'][1],
                        'why':'missing_dependency','depends_on':deps}
            expected=observed['value']
        if not actual or not actual['complete']:
            return {'operation':'observe','subject':subject,'predicate':predicate,'why':'need_reality_test','depends_on':deps}
        if need['mode']=='observe' or actual['value']==expected:
            return {'operation':'satisfied','depends_on':deps,'receipts':[state['observations'][d]['receipt_id'] for d in deps]}
        return {'operation':'change','subject':subject,'predicate':predicate,'value':expected,
                'why':'observed_discrepancy','depends_on':deps}

    @staticmethod
    def scheduling_stage(need):
        if need.get('phase')=='ready_to_express':return 0
        # Retry timing is enforced by select(). A locally repairable truncated
        # result retains its selected act; a provider outage yields to other
        # conversations instead of monopolizing the language worker.
        def continuing(error):
            return not error or str(error).startswith(('Expecting ','Unterminated ','incomplete_structured_output:'))
        if need.get('phase')=='interpret_expression' and continuing(need.get('expression_review_error')):return 1
        # Once the kernel chose a speech act, receiving its wording is the same
        # ongoing act as read-back. Background investment must not repeatedly
        # restart selection while that completed result waits to be consumed.
        if need.get('phase')=='realize' and need.get('expression_frame') and continuing(need.get('language_error')):return 1
        return 2

    def select(self, state, *, external_only=False, pending_sources=(), defer_expressions=False, local_only=False, session=None, native_expression=False):
        candidates=[]
        tendencies=self.orch.id_engine.get_action_tendency()
        for need in state['needs']:
            # Retained history is not a scheduling candidate. Constructing its
            # language frame first makes every local tick revisit all previous
            # conversations, delaying independent work while a model is busy.
            if need['status'] in ('satisfied','blocked','superseded','waiting'):continue
            if need.get('retry_after',0)>time.time():continue
            if need['id']==state.get('pending_operation',{}).get('need_id'):continue
            if local_only and not self.can_advance_locally(state,need,session):continue
            if (need.get('source_id') in pending_sources and need.get('origin')!='kernel_inquiry_gap'
                    and need.get('response_kind')!='share_learning'):continue
            if defer_expressions and need.get('mode') in ('answer','attention','contact','social','commitment'):continue
            if external_only and need.get('mode') not in ('answer','attention','observe','achieve','commitment'):continue
            if external_only and (need.get('autonomous_revision') or need.get('internal')):continue
            if (not native_expression and need.get('mode')=='answer' and need['predicate'] not in ('name','identity','relationship')
                    and need.get('response_kind')!='initiate_contact'
                    and (not need.get('draft') or need.get('phase')=='interpret_expression') and not self.orch.budget_ledger.model_call_status()['enabled']):
                # Evidence seeking itself does not need a language model.
                if not self.can_advance_locally(state,need,session):continue
            choice=self.evaluate(state,need)
            if state.get('pending_operation') and choice['operation']=='recall_contact':continue
            if self.tool_jobs.busy and choice['operation'] in ('observe','discover','change','primary_act'):continue
            # Evidence gaps and actual discrepancies drive investment. Drive
            # tendencies only break competing local choices, not invent goals.
            tendency=tendencies.get('investigative' if choice['operation']=='observe' else 'persistent',0)
            # Finish an already selected speech act before endlessly selecting
            # new ones. New material can still revise its evidence/permission.
            stage=self.scheduling_stage(need)
            stage=self.meaning.expression_feedback.attention_stage(state,need,stage)
            if session and self.ready_expression(state,need,session):stage=-1
            # The shared individual must compare available means before a
            # local resource choice can discard them. Keep the unbound legacy
            # path deterministic for contexts without a production substrate.
            choices=self.continuity.alternatives(state,need,choice) if (
                session and need.get('mode')=='inquiry' and self.desire.substrate(session)[2]) else [choice]
            for option in choices:
                if self.tool_jobs.busy and option['operation'] in ('observe','discover','change','primary_act'):continue
                candidates.append((stage,need.get('last_selected',0),-tendency,need['id'],need,option))
        if session:candidates=self.desire.rank(session,state,candidates)
        return min(candidates,key=lambda x:x[:4])[4:] if candidates else None

    def ready_expression(self,state,need,session):
        """An exact returned result is local continuation, not new model work."""
        if need.get('mode')!='answer' or not need.get('expression_frame'):return False
        phase=need.get('phase')
        if phase not in ('realize','interpret_expression','ready_to_express'):return False
        jobs=self.symbolizer.jobs
        purpose=self.symbolizer.expression_purpose(need['expression_frame'].get('language_task')) if phase=='interpret_expression' else 'realize_kernel_expression'
        if phase!='ready_to_express' and (not jobs or not jobs.has_ready_source(need['source_id'],
                purpose)):return False
        return self.can_advance_locally(state,need,session)

    def can_advance_locally(self,state,need,session=None):
        if need.get('predicate')=='select_option' and need.get('experiential') and need.get('execute_choice'):
            return True
        if need.get('mode')=='work':return need['work_spec'].get('literal') is not None
        if need.get('mode')!='answer' or need['predicate'] in ('name','identity','relationship') or need.get('response_kind')=='initiate_contact':return True
        if self.meaning.can_observe(state,need):return True
        frame=self.meaning.frame(state,need)
        if self.meaning.method_consultation.cached(session,state,need,frame):return True
        if self.expression.literal(frame):return True
        if self.expression.previous_supported(need,frame):return True
        review=bool(need.get('draft') and need.get('draft_signature')==self.meaning.language_signature(frame))
        if review and need.get('reviewed_expression')==self.expression.review_token(need['draft'],frame):return True
        return self.symbolizer.cached_expression(session,need,frame,review=review)

    def _operation(self, session, need, choice, state):
        if choice['operation']=='discover':return 'web_fetch',{'url':choice['url']}
        resolved=self.concerns.resolve(state,need,choice)
        if resolved:return resolved
        entity=state['entities'].get(choice['subject'],{})
        if entity.get('kind') in ('file','web'):return None
        # Grounded sensor/effector semantics; extending the repertoire means
        # adding verified adapters, not asking a model to choose global actions.
        if entity.get('kind')=='file_slice' and choice['predicate']=='content' and choice['operation']=='observe':
            return 'file.read_range',{'path':entity['path'],'start_line':entity['line_range'][0],'end_line':entity['line_range'][1]}
        if entity.get('kind')=='file' and choice['predicate']=='content':
            if choice['operation']=='observe':
                return 'read_file',{'path':entity.get('path','')}
            if isinstance(choice.get('value'),str):
                return 'write_file',{'path':entity.get('path',''),'content':choice['value']}
        if entity.get('kind')=='web' and choice['operation']=='observe' and choice['predicate']=='content':
            return 'web_fetch',{'url':entity.get('reader_url') or entity['url']}
        return None

    def advance(self, session, *, external_only=False, pending_sources=(), defer_expressions=False, local_only=False, background_tools=False):
        # Resume a previously selected speech act without rebuilding every
        # exploratory opportunity in every session first. Actual new input is
        # still admitted/checked by the scheduler; dialogue withdrawal and
        # permission changes are reconciled before continuing. The meaning
        # layer rechecks current evidence and performs the normal read-back.
        state=self.state(session)
        options=dict(external_only=external_only,pending_sources=pending_sources,
            defer_expressions=defer_expressions,local_only=local_only,session=session)
        selected=self.select(state,**options) if not state.get('pending_operation') else None
        if selected and selected[0].get('mode')=='answer' and selected[0].get('expression_frame') and self.scheduling_stage(selected[0])<=1:
            self.requests.reconcile(session)
            self.social.reconcile(session)
            self.attention.reconcile(session)
            state=self.state(session);selected=self.select(state,**options)
            if selected and selected[0].get('mode')=='answer' and selected[0].get('expression_frame') and self.scheduling_stage(selected[0])<=1:
                return self.meaning.advance(session,state,selected[0])
        self.concerns.reconsider(session)
        self.commitments.reconcile(session)
        self.requests.reconcile(session)
        self.attention.reconcile(session)
        self.contact.reconcile(session)
        if not external_only:
            self.continuity.reconcile(session)
            self.social.reconcile(session)
            self.meaning.reconcile(session)
            self.migration.reconcile(session)
        self.desire.ensure(session)
        self.desire.reconcile(session)
        if not external_only:self.relationship_concerns.reconcile(session)
        if not external_only:self.concerns.reconcile(session)
        if not external_only:self.work.reconcile(session)
        if not external_only:self.desire.concern_dynamics.reconcile(session)
        state=self.state(session)
        pending=state.get('pending_operation')
        if pending:
            with self.db._get_connection() as conn:
                row=conn.execute('SELECT result_json FROM actions WHERE action_id=?',(pending['action_id'],)).fetchone()
            if row and row[0]:
                return self._integrate_receipt(session,pending,json.loads(row[0]))
            if not self.tool_jobs.running(pending['action_id']):
                # A lost acknowledgement requires perception, not replay of a
                # possibly completed mutation. A live worker is still working.
                state.pop('pending_operation',None)
                state['observations'].pop(self.slot(pending['choice']['subject'],pending['choice']['predicate']),None)
                self.save(session,state,'interrupted_operation_reality_test',pending)
                return {'handled':True,'action':'recover_by_observation','model_calls':0}
        selected=self.select(state,external_only=external_only,pending_sources=pending_sources,defer_expressions=defer_expressions,local_only=local_only,session=session)
        if not selected:return {'handled':False,'reason':'no_runnable_need','owner':'kernel'}
        need,choice=selected
        continuing_speech=need.get('mode')=='answer' and need.get('expression_frame') and need.get('phase') in (
            'realize','interpret_expression','ready_to_express')
        if not continuing_speech:
            state,need=self.desire.begin(session,state,need,choice)
            self.concerns.attach(state,need,choice)
            need['depends_on']=choice['depends_on'];need['last_selected']=time.time()
            self.save(session,state,'concern_rehearsal_selected',{'concern_id':choice['concern_id'],'need_id':need['id'],
                'operation':choice['operation'],'hypothetical':True,'owner':'kernel','model_calls':0})
        # Polling a wording/read-back mailbox continues the selected speech
        # act. It is not another investment or an additional lived experience.
        if need.get('mode')=='work':return self.work.advance(session,state,need)
        if need.get('mode')=='relational':return self.relationship_concerns.advance(session,state,need)
        if need.get('mode')=='contact':return self.contact.advance(session,state,need)
        if need.get('mode')=='attention':return self.attention.advance(session,state,need)
        if need.get('mode')=='legacy_review':return self.migration.advance(session,state,need)
        if need.get('mode')=='commitment':return self.social.advance(session,state,need,{'operation':'express','depends_on':[]})
        if need.get('mode')=='primary':return self.primary.advance(session,state,need,choice)
        if need.get('mode')=='social':return self.social.advance(session,state,need,choice)
        if need.get('mode')=='answer':
            direct_identity=need['predicate'] in ('name','identity','relationship') and need.get('response_kind') not in ('clarify_request','explain_action_gap','continue_conversation')
            return self.social.answer(session,state,need) if direct_identity else self.meaning.advance(session,state,need)
        if choice['operation']=='inquiry_wait':
            need.update(status='waiting',wait_reason=choice['reason'])
            self.save(session,state,'inquiry_quiescence',{'need_id':need['id'],**choice})
            return {'handled':True,'action':'inquiry_wait','reason':choice['reason'],'model_calls':0}
        if choice['operation']=='recall_contact':
            with self.db._get_connection() as c:
                row=c.execute('SELECT tool_name,result_json FROM actions WHERE action_id=?',(choice['receipt_id'],)).fetchone()
            pending={'need_id':need['id'],'action_id':choice['receipt_id'],'tool':row['tool_name'],'choice':choice,'reused_observation':True}
            self.save(session,state,'existing_contact_recalled',{'need_id':need['id'],'receipt_id':choice['receipt_id'],'new_tool_call':False})
            return self._integrate_receipt(session,pending,json.loads(row['result_json']))
        if choice['operation']=='satisfied':
            need['status']='satisfied';need['supporting_receipts']=choice['receipts']
            self.save(session,state,'need_satisfied',{'need_id':need['id'],**choice,'owner':'kernel'})
            return {'handled':True,'action':'judge_satisfied','need_id':need['id'],'model_calls':0}
        operation=self._operation(session,need,choice,state)
        if operation is None:
            need['status']='blocked';need['gap']={'kind':'missing_grounded_operation',**choice}
            self.save(session,state,'operation_gap',{'need_id':need['id'],'gap':need['gap']})
            return {'handled':True,'action':'retain_gap','gap':need['gap'],'model_calls':0}
        name,params=operation
        self.concerns.attach(state,need,choice)
        action_id='kernel_action_'+uuid.uuid4().hex
        reservation=self.orch.budget_ledger.reserve(SimpleNamespace(task_id=None,
            actor_scope={'work_kind':'background' if need.get('mode')=='inquiry' else 'foreground','phase':'kernel_operation'}),{'tool_calls':1},idempotency_key=action_id)
        if not reservation.success:return {'handled':False,'reason':reservation.reason}
        pending={'need_id':need['id'],'action_id':action_id,'tool':name,'params':params,'choice':choice}
        state['pending_operation']=pending
        self.save(session,state,'operation_selected',{**pending,'owner':'kernel'})
        self.desire.link_operation(session,choice.get('primary_episode'),action_id)
        with self.db._get_connection() as conn:
            conn.execute('INSERT INTO actions (action_id,session_id,round_number,tool_name,params_json,status,timestamp) VALUES (?,?,0,?,?,\'running\',?)',
                         (action_id,session,name,json.dumps(params,ensure_ascii=False),time.time()))
        if background_tools:
            self.tool_jobs.submit(session,pending,reservation)
            # Fast local receipts can be integrated this tick. Network tools
            # return control after this short scheduling allowance.
            if self.tool_jobs.thread:self.tool_jobs.thread.join(.025)
            with self.db._get_connection() as conn:
                row=conn.execute('SELECT result_json FROM actions WHERE action_id=?',(action_id,)).fetchone()
            if not row or not row[0]:return {'handled':True,'action':'await_tool_receipt','action_id':action_id,'model_calls':0}
            receipt=json.loads(row[0])
        else:receipt=self.tool_jobs.execute(session,pending,reservation)
        return self._integrate_receipt(session,pending,receipt)

    def _request_operation_feedback(self,session,need,choice,receipt,action_id,state):
        with self.db._get_connection() as conn:
            conn.execute('INSERT OR IGNORE INTO kernel_feedback_jobs (receipt_id,session_id,need_id,source_id,fragment,feedback_json,status) VALUES (?,?,?,?,?,?,\'pending\')',
                (action_id,session,need['id'],need['source_id'],need['quote'],
                 json.dumps({'need':need,'entities':{eid:state['entities'][eid]
                     for eid in {need['subject'],choice['subject']} if eid in state['entities']},'receipt':receipt},ensure_ascii=False)))

    def _integrate_receipt(self,session,pending,receipt):
        receipt=self.concerns.feedback(session,pending,receipt)
        name,action_id,choice=pending['tool'],pending['action_id'],pending['choice']
        result=receipt.get('result',{})
        ok=bool(receipt.get('success'))
        state=self.state(session);need=next(n for n in state['needs'] if n['id']==pending['need_id'])
        if choice.get('instrumental_goal'):
            state.pop('pending_operation',None)
            if ok and 'observed_value' in result and not result.get('truncated'):
                need['status']='open'
                self.save(session,state,'concern_prerequisite_observed',{'need_id':need['id'],'receipt_id':action_id,
                    'predicate':choice['predicate'],'original_aim_retained':True,'model_calls':0})
                self.observe(session,choice['subject'],choice['predicate'],result['observed_value'],action_id)
            else:
                need['status']='blocked';need['gap']={'kind':'incomplete_observation','action_id':action_id}
                need.setdefault('failures',[]).append({'action_id':action_id,'result':result})
                self.save(session,state,'concern_prerequisite_unfulfilled',{'need_id':need['id'],'receipt_id':action_id,'model_calls':0})
                self._request_operation_feedback(session,need,choice,receipt,action_id,state)
            return {'handled':True,'action':name,'action_id':action_id,'success':ok,'model_calls':0,'choice':choice}
        if need.get('mode')=='inquiry':return self.continuity.integrate(session,pending,receipt)
        state.pop('pending_operation',None)
        experience=state['operator_experience'].setdefault(name,{'successes':0,'failures':0})
        experience['successes' if ok else 'failures']+=1
        method=choice.get('method')
        absence_field=method.get('absence_field') if method else ('exists' if name=='read_file' else None)
        known_absence=bool(choice.get('operation')=='observe' and absence_field and result.get(absence_field) is False)
        if known_absence:
            # Missing content is useful perception, distinct from an unreadable
            # or failed sensor. It can justify creating an explicitly desired file.
            need['status']='open'
        elif not ok:
            alternative=bool(self.concerns.imagination.plans(state,need,choice))
            if alternative:
                need['status']='open'
                need['failures'].append({'action_id':action_id,'result':result})
                self.save(session,state,'concern_means_reconsidered',{'need_id':need['id'],'receipt_id':action_id,'model_calls':0})
                return {'handled':True,'action':name,'action_id':action_id,'success':False,'model_calls':0,'choice':choice}
            need['status']='blocked';need['failures'].append({'action_id':action_id,'result':result})
            # Local language work is requested by an unresolved concrete
            # discrepancy. It sees this need and receipt, not the whole agent.
            self._request_operation_feedback(session,need,choice,receipt,action_id,state)
        elif name=='write_file' or choice.get('method',{}).get('verify'):
            # A write acknowledgement is not the intended outcome. The kernel
            # explicitly chooses a subsequent read-back without another LLM.
            invalidated={self.slot(choice['subject'],p) for p in choice.get('method',{}).get('invalidates',[choice['predicate']])}
            for slot in invalidated:state['observations'].pop(slot,None)
            for dependent in state['needs']:
                if invalidated.intersection(dependent.get('depends_on',[])) and dependent['status']=='satisfied':
                    dependent['status']='open'
        self.save(session,state,'operation_receipt',{'need_id':need['id'],'action_id':action_id,
            'success':ok,'next':'reality_test' if ok else 'retain_failure'})
        if ok and 'observed_value' in result and not isinstance(result['observed_value'],str):
            self.observe(session,choice['subject'],choice['predicate'],result['observed_value'],action_id,
                         complete=not result.get('truncated',False))
            return {'handled':True,'action':name,'action_id':action_id,'success':ok,'model_calls':0,'choice':choice}
        if ok and name=='web_fetch':
            from psyche.experiential_continuity import Reading
            reading=Reading();reading.feed(result.get('body',''))
            result={**result,'content':reading.text() or result.get('snippet','')}
        if ok and (name in ('read_file','file.read_range','web_fetch') or choice.get('method',{}).get('result_field')) and 'content' in result:
            self.observe(session,choice['subject'],choice['predicate'],result['content'],action_id,
                         complete=not result.get('truncated',False))
            if result.get('truncated'):
                state=self.state(session)
                next(n for n in state['needs'] if n['id']==need['id']).update(status='blocked',gap={'kind':'incomplete_observation','action_id':action_id})
                self.save(session,state,'incomplete_observation',{'need_id':need['id'],'action_id':action_id})
            if state['entities'].get(choice['subject'],{}).get('role')=='own_work_material':
                # Readback verifies our work. Reinterpreting copied material as
                # a fresh external encounter would inflate memory and tokens.
                return {'handled':True,'action':name,'action_id':action_id,'success':ok,'model_calls':0,'choice':choice}
            local=self.relevant_symbols(session,result['content'])
            parent=next((n for n in state['needs'] if n['id']==need.get('parent_need')),None)
            if parent and parent.get('mode')=='answer' and not parent.get('internal'):
                material=self.meaning.observation_material(state,parent,result['content'])
                if material:self.ingest(session,action_id,material,origin='tool_observation')
            elif local and any(e.get('kind') in ('person','concept') for e in local['entities']):
                self.ingest(session,action_id,result['content'],origin='tool_observation')
        elif known_absence:
            self.observe(session,choice['subject'],choice['predicate'],None,action_id)
        return {'handled':True,'action':name,'action_id':action_id,'success':ok,'model_calls':0,'choice':choice}

    def tick(self):
        if not self.lock.acquire(blocking=False):return {'handled':False,'reason':'kernel_busy'}
        try:
            reasoning_turn=self.reasoning.step()
            if reasoning_turn:return reasoning_turn
            ledger=self.orch.budget_ledger
            language_enabled=ledger.model_call_status()['enabled']
            token_cooldown=ledger.token_idle_status().get('active',False)
            # Cooldown governs new background language requests, including persona
            # compilation. Already returned language and local transitions stay eligible.
            background_language_enabled=language_enabled and not token_cooldown
            self.commitments.import_scheduled()
            self.contact.import_pending()
            with self.db._get_connection() as conn:
                host=getattr(self.orch.deliberation_engine,'host_session_id',None)
                if host:
                    conn.execute('INSERT OR IGNORE INTO cognitive_sessions(session_id,updated_at) VALUES (?,?)',(host,time.time()))
                previous=conn.execute('SELECT family FROM kernel_turn_cursor WHERE slot=2').fetchone()
                external_priority=1 if background_language_enabled and previous and previous[0]=='external' else 0
                focus=self.desire.language_sources()
                focus_order=('CASE WHEN source_id IN ('+','.join('?' for _ in focus)+') THEN 0 ELSE 1 END,') if focus else ''
                row=conn.execute("""SELECT i.*, EXISTS (
                    SELECT 1 FROM kernel_language_jobs j WHERE j.source_id=i.source_id AND j.status='ready'
                    AND j.purpose=CASE i.origin WHEN 'preference_scope' THEN 'interpret_preference_scope'
                    WHEN 'source_candidates' THEN 'interpret_source_candidates' ELSE 'symbolize' END
                ) AS language_ready FROM kernel_inputs i WHERE status='pending' AND retry_after<=?"""+
                    " AND (origin!='external' OR NOT EXISTS (SELECT 1 FROM kernel_inputs earlier WHERE earlier.session_id=i.session_id AND earlier.origin='external' AND earlier.status='pending' AND (earlier.created_at<i.created_at OR (earlier.created_at=i.created_at AND earlier.rowid<i.rowid))))"+
                    " ORDER BY language_ready DESC,"+
                    f"CASE WHEN origin='external' THEN {external_priority} ELSE {1-external_priority} END,"+focus_order+'created_at LIMIT 1',
                    (time.time(),*focus)).fetchone()
                feedback=conn.execute("""SELECT f.*, EXISTS (
                    SELECT 1 FROM kernel_language_jobs j WHERE j.source_id=f.source_id
                    AND j.status='ready' AND j.purpose='interpret_local_feedback'
                ) AS language_ready FROM kernel_feedback_jobs f WHERE status='pending' AND retry_after<=?
                ORDER BY language_ready DESC,retry_after,receipt_id LIMIT 1""",(time.time(),)).fetchone()
                sessions=[r[0] for r in conn.execute("""SELECT c.session_id FROM cognitive_sessions c
                    WHERE c.kernel_json!='{}' OR c.session_id=? OR c.session_id IN (SELECT session_id FROM kernel_inputs WHERE status='pending')
                    ORDER BY c.updated_at,c.session_id""",(host,))]
                pending_sources={r[0] for r in conn.execute("SELECT source_id FROM kernel_inputs WHERE status='pending'")}
                external_sessions={r[0] for r in conn.execute("SELECT DISTINCT session_id FROM kernel_inputs WHERE status='pending' AND origin='external'")}
                last=conn.execute('SELECT family FROM kernel_turn_cursor WHERE slot=1').fetchone()
                if not last:
                    legacy=conn.execute('SELECT kind FROM kernel_transitions ORDER BY created_at DESC LIMIT 1').fetchone()
                    if legacy and legacy[0] in ('symbolization_integrated','contact_referent_understood','source_candidates_understood'):
                        last=('material',)
            material_ready=bool(row and row['language_ready'])
            feedback_ready=bool(feedback and feedback['language_ready'])
            foreground=bool(row and row['origin']=='external')
            from psyche.kernel_social import digest
            for session in sessions:
                self.prepare_session(session)
                current=self.state(session)
                if native_foundation_present(current):
                    continue
                wants_persona=session==host or current.get('social_material') or any(n.get('mode') in ('answer','attention','contact') and n['status'] in ('open','waiting') for n in current['needs']) or any(e.get('topics') for e in current['entities'].values())
                persona = self.social.local_persona(session) if wants_persona else None
                if not persona:
                    continue
                persona_source='persona_'+digest(self.social.persona())
                persona_ready=self.symbolizer.jobs.has_ready_source(persona_source,'compile_persona')
                persona_foreground=foreground and (not token_cooldown or row['session_id']==session)
                persona_available=persona_ready or (not self.symbolizer.busy and
                    (background_language_enabled or persona_foreground and language_enabled))
                if not (material_ready or feedback_ready) and current.get('persona_retry_after',0)<=time.time() and persona_available:
                    text=json.dumps(persona,ensure_ascii=False)
                    result=self.symbolizer.interpret(session,persona_source,text,purpose='compile_persona',
                        feedback={'contract_error':current['persona_error']} if current.get('persona_error') else None,
                        source_kind='external' if persona_foreground else 'background',
                        stimulus_id=row['source_id'] if persona_foreground else None)
                    if result['status']=='language_pending':
                        if result.get('submitted'):return {'handled':True,'action':'await_persona_language',**result}
                        continue
                    if result['status']=='model_paused':continue
                    if result['status']=='interpreted':
                        formed=self.adopt(session,persona_source,text,result['proposal'],result['call_id'],configured_card=True)
                        current=self.state(session)
                        if not current.get('persona_source'):
                            current['persona_retry_after']=time.time()+60
                            self.save(session,current,'persona_interpretation_incomplete',{'call_id':result['call_id']})
                        return {'handled':True,'action':'compile_persona','formed_needs':formed,**result}
                    current['persona_retry_after']=time.time()+(2 if result.get('failure_kind')=='output_capacity' else 60)
                    current['persona_error']=result.get('error')
                    self.save(session,current,'persona_compilation_deferred',{'error':result.get('error')})
                    return {'handled':True,'action':'persona_compilation_failed',**result}
            # Local inference/actions remain possible when the model is paused.
            # Interpret all pending parts before acting on a partial message.
            fresh_input=bool(row and (material_ready or (language_enabled if foreground else background_language_enabled)))
            # Alternate admitted language material with existing local work.
            # A partly interpreted message cannot execute its own needs yet.
            local_turn=self.symbolizer.busy
            deferred=None
            if not (material_ready or feedback_ready) and (local_turn or not fresh_input or (last and last[0]=='material')):
                sessions=self.desire.order_sessions(sessions,pending_sources=pending_sources,
                    local_only=local_turn) if any(self.state(s).get('primary',{}).get('binding')=='production_opportunities_v1' for s in sessions) else sessions
                for session in sessions:
                    result=self.advance(session,pending_sources=pending_sources,defer_expressions=session in external_sessions,
                        local_only=local_turn,background_tools=True)
                    if result['handled']:
                        if result.get('status')=='model_paused' or (result.get('status')=='language_pending' and not result.get('submitted')):
                            deferred=deferred or result
                            continue
                        language_taken=bool(result.get('submitted') or
                            not self.symbolizer.jobs and result.get('model_calls',0)>0)
                        self.mark_turn('local',maintenance=self.desire.empty_agendas.get(session,False),
                            session=session if language_taken and not local_turn else None)
                        return result
            if self.symbolizer.busy and not (material_ready or feedback_ready):
                return self._reflect_or_wait(sessions,'language_in_flight_local_work_exhausted',deferred)
            if feedback and not material_ready and (feedback_ready or not fresh_input):
                material=json.loads(feedback['feedback_json'])
                state=self.state(feedback['session_id'])
                original=next(n for n in state['needs'] if n['id']==feedback['need_id'])
                internal=self.internal_work(state,original)
                material['context']={'internal':internal,'parent_need':original['id'],
                    'purpose':'continue_internal_understanding' if internal else 'continue_existing_request',
                    'new_external_message':False}
                if feedback['error']:material['contract_error']=feedback['error']
                result=self.symbolizer.interpret(feedback['session_id'],feedback['source_id'],feedback['fragment'],
                    purpose='interpret_local_feedback',feedback=material,source_kind='internal_feedback' if internal else 'background')
                if result['status']=='language_pending':return {'handled':True,'action':'await_feedback_language',**result}
                if result['status']=='model_paused':return self._reflect_or_wait(sessions,'local_feedback_waiting_for_model',deferred)
                formed=[]
                if result['status']=='interpreted':
                    formed=self.adopt(feedback['session_id'],feedback['source_id'],feedback['fragment'],result['proposal'],result['call_id'],
                        source_kind='internal_feedback' if internal else 'external',parent_need=original['id'])
                    # A changed interpretation supersedes only this failed need,
                    # while keeping the old representation and receipt trace.
                    if formed and feedback['need_id'] not in formed:
                        state=self.state(feedback['session_id'])
                        old=next(n for n in state['needs'] if n['id']==feedback['need_id'])
                        old.update(status='superseded',superseded_by=formed)
                        self.save(feedback['session_id'],state,'feedback_revised_representation',{'receipt_id':feedback['receipt_id'],'formed':formed})
                with self.db._get_connection() as conn:
                    if result['status']=='interpreted':
                        conn.execute("UPDATE kernel_feedback_jobs SET status='interpreted',error=NULL,retry_after=0 WHERE receipt_id=?",(feedback['receipt_id'],))
                    else:
                        conn.execute("UPDATE kernel_feedback_jobs SET error=?,attempts=attempts+1,retry_after=? WHERE receipt_id=?",
                            (result.get('error'),time.time()+min(60,2**min(feedback['attempts']+1,6)),feedback['receipt_id']))
                return {'handled':True,'action':'interpret_local_feedback','formed_needs':formed,**result}
            if not row:return self._reflect_or_wait(sessions,'no_new_material',deferred)
            with self.db._get_connection() as conn:
                active=conn.execute("SELECT status FROM kernel_inputs WHERE source_id=?",(row['source_id'],)).fetchone()
            if not active or active[0]!='pending':return self._reflect_or_wait(sessions,'material_demand_changed',deferred)
            if not fresh_input:return self._reflect_or_wait(sessions,'local_symbolization_waiting_for_model',deferred)
            # A failed background interpretation still consumed a turn. Using
            # only successful cognitive transitions as the cursor lets a bad
            # search result monopolize language while replies wait forever.
            self.mark_turn('material',origin=row['origin'])
            # Independently integrate sentence-sized experiences. A later
            # question must not consume an earlier preference update merely
            # because a model attends to only the end of a compound message.
            remaining=row['text'] if row['origin'] in ('contact_reference','source_candidates','preference_scope') else row['text'][row['offset']:row['offset']+1600]
            fragment=remaining if row['origin'] in ('contact_observation','tool_observation','contact_reference','source_candidates','preference_scope') else next(iter(language_units(remaining)),remaining)
            correction={'contract_error':row['error']} if row['error'] else None
            result=self.social.interpret_preference_scope(row['session_id'],row['source_id'],fragment) if row['origin']=='preference_scope' else self.source_candidates.interpret(row['session_id'],row['source_id'],fragment) if row['origin']=='source_candidates' else self.referents.interpret(row['session_id'],row['source_id'],fragment) if row['origin']=='contact_reference' else self.symbolizer.interpret(row['session_id'],row['source_id'],fragment,
                source_kind=row['origin'],feedback=correction)
            if result['status']=='language_pending':return {'handled':True,'action':'await_material_language',**result}
            if result['status']=='model_paused':return self._reflect_or_wait(sessions,'local_symbolization_waiting_for_model',deferred)
            if result.get('failure_kind')=='provider_content_rejected' and row['origin']!='external':
                # A provider rejected this exact background material. Preserve
                # it as an uninterpreted observation, not as a learned fact or
                # a transient outage to resend indefinitely. Other work stays
                # available through the same scheduler.
                with self.db._get_connection() as conn:
                    conn.execute("UPDATE kernel_inputs SET status='language_unavailable',error=?,attempts=attempts+1 WHERE source_id=?",
                        (result['error'],row['source_id']))
                state=self.state(row['session_id'])
                for record in state.get('source_catalogs',{}).values():
                    if record.get('request_id')==row['source_id']:
                        record.update(status='provider_rejected',error=result['error'])
                self.save(row['session_id'],state,'material_interpretation_unavailable',
                    {'source_id':row['source_id'],'reason':'provider_content_rejected','material_preserved':True,'adopted_as_knowledge':False})
                return {'handled':True,'action':'retain_uninterpreted_material',**result}
            if result['status']=='interpreted':
                adopted=self.adopt(row['session_id'],row['source_id'],fragment,result['proposal'],result['call_id'],source_kind=row['origin'])
                offset=row['offset']+len(fragment);status='integrated' if offset>=len(row['text']) else 'pending'
                with self.db._get_connection() as conn:
                    conn.execute('UPDATE kernel_inputs SET offset=?,status=?,error=NULL,retry_after=0,attempts=0 WHERE source_id=?',(offset,status,row['source_id']))
                    if status=='integrated':conn.execute("UPDATE cognitive_stimuli SET status='handled' WHERE event_id=?",(row['source_id'],))
                return {'handled':True,'action':'symbolize_local_material','formed_needs':adopted,**result}
            with self.db._get_connection() as conn:
                conn.execute("UPDATE kernel_inputs SET status='pending',error=?,attempts=attempts+1,retry_after=? WHERE source_id=?",
                             (result.get('error'),time.time()+min(60,2**min(row['attempts']+1,6)),row['source_id']))
            return {'handled':True,'action':'symbolization_failed',**result}
        finally:self.lock.release()

    def _reflect_or_wait(self,sessions,reason,deferred=None):
        # Reflection has its own cursor so it cannot consume a foreground or
        # ordinary local turn, and saving an active session cannot bias the rotation.
        with self.db._get_connection() as conn:
            cursor=conn.execute('SELECT family FROM kernel_turn_cursor WHERE slot=5').fetchone()
        previous=cursor[0] if cursor else ''
        for session in sorted(sessions,key=lambda session:(session<=previous,session)):
            result=self.relational_affect.reflect_pending(session)
            if result:
                with self.db._get_connection() as conn:
                    conn.execute('INSERT INTO kernel_turn_cursor(slot,family) VALUES(5,?) ON CONFLICT(slot) DO UPDATE SET family=excluded.family',(session,))
                return result
        return deferred or {'handled':False,'reason':reason,'model_calls':0}

    def mark_turn(self,family,*,origin=None,maintenance=None,session=None):
        with self.db._get_connection() as c:
            c.execute('INSERT INTO kernel_turn_cursor(slot,family) VALUES(1,?) ON CONFLICT(slot) DO UPDATE SET family=excluded.family',(family,))
            if origin is not None:
                c.execute('INSERT INTO kernel_turn_cursor(slot,family) VALUES(2,?) ON CONFLICT(slot) DO UPDATE SET family=excluded.family',(origin,))
            if maintenance is not None:
                c.execute('INSERT INTO kernel_turn_cursor(slot,family) VALUES(3,?) ON CONFLICT(slot) DO UPDATE SET family=excluded.family',
                    ('maintenance' if maintenance else 'selected',))
            if session is not None:
                prior=c.execute('SELECT family FROM kernel_turn_cursor WHERE slot=4').fetchone()
                served=json.loads(prior[0]) if prior else {}
                served[session]=max(served.values(),default=0)+1
                c.execute('INSERT INTO kernel_turn_cursor(slot,family) VALUES(4,?) ON CONFLICT(slot) DO UPDATE SET family=excluded.family',
                    (json.dumps(served),))
