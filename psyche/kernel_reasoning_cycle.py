"""Durable admission, reflection and expression on the local kernel's worker."""
import json
import time

from psyche.grounded_reasoning import ident, incorporate, initial, reference_catalog, think
from psyche.information_intake import read_information


def record_inferences(conn, session, state, candidates, now):
    """Keep the occurrence of an inference, apart from all premise exposures."""
    for candidate in candidates.values():
        if not candidate['inferred']:
            continue
        head = candidate['head'].removeprefix('revision:')
        proof = {mid: state['memories'][mid] for mid in candidate['proof']}
        rule = candidate.get('terminal') or next(mid for mid,memory in proof.items() if memory['head']==head and memory['body'])
        terminal = proof[rule]
        factual = candidate.get('factual_sources',candidate['sources'])
        status = 'conflict' if candidate.get('revision') else 'supported' if len(factual)>1 else 'single_source'
        term_ids = list(dict.fromkeys(terminal.get('term_refs', ())))
        inputs = []
        for mid, memory in proof.items():
            conditional = bool(memory['body'])
            quote = (memory.get('rule_quote') if conditional else None) or memory['quote']
            source = (memory.get('rule_quote_source') if conditional else None) or memory.get('quote_source')
            witness = candidate.get('proof_witnesses', {}).get(mid)
            inputs.append(dict(kind='rule' if conditional else 'premise', memory_id=mid,
                               **(witness or dict(quote=quote,source_id=source,source_refs=list(memory['sources'])))))
        for item in candidate.get('operator_sources', ()):
            inputs.append(dict(kind='predicate_designation', **item))
        for item in candidate.get('operator_corrections', ()):
            inputs.append(dict(kind='predicate_designation_correction', **item))
        for item in candidate.get('rule_corrections', ()):
            inputs.append(dict(kind='general_rule_withdrawal',**item))
        instances = candidate.get('general_instances', ())
        term_ids = list(dict.fromkeys([*term_ids,*(ref for row in instances for ref in row['bindings'].values())]))
        terms = [state['terms'][ref]['label'] for ref in term_ids if ref in state['terms']]
        sources = list(dict.fromkeys([*candidate['sources'], *(item['source_id'] for item in inputs if item['source_id'])]))
        detail = dict(rule=rule, head=head, status=status, world=terminal['world'], conclusion=candidate['quote'],
                      terms=terms, term_ids=term_ids, sources=sources, activity_origin='internal_inference',
                      operation_trace=dict(operation='consider_grounded_inference', inputs=inputs,
                          result=dict(status=status, proof=list(proof), new_evidence=False,
                                      **({'general_instances':instances,
                                          'counterexamples':candidate.get('counterexamples',[])} if instances else {}))))
        receipt = 'kt_inference_'+ident([session,rule,status,list(proof),sources,*([head] if instances else [])])
        conn.execute('INSERT OR IGNORE INTO kernel_transitions(id,session_id,kind,detail_json,created_at) VALUES (?,?,?,?,?)',
                     (receipt,session,'grounded_inference_considered',json.dumps(detail,ensure_ascii=False),now))


class ReasoningCycle:
    def __init__(self,kernel):
        self.k = kernel
        self.db = kernel.db
        self.clock = time.time
        self.yield_legacy = False
        with self.db._get_connection() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS reasoning_sessions(
                session TEXT PRIMARY KEY, enabled INTEGER NOT NULL, state TEXT NOT NULL,
                phase TEXT NOT NULL, last_turn INTEGER NOT NULL DEFAULT 0, review_at REAL)''')
            if 'review_at' not in {r[1] for r in c.execute('PRAGMA table_info(reasoning_sessions)')}:
                c.execute('ALTER TABLE reasoning_sessions ADD COLUMN review_at REAL')
            c.execute('''CREATE TABLE IF NOT EXISTS reasoning_inbox(
                session TEXT, source TEXT, text TEXT, origin TEXT, speaker TEXT, world TEXT,
                received REAL, status TEXT, retry REAL DEFAULT 0, error TEXT,
                web_binding_key TEXT, web_binding_at REAL,
                PRIMARY KEY(session,source))''')
            fields = {row[1] for row in c.execute('PRAGMA table_info(reasoning_inbox)')}
            for name, kind in (('web_binding_key','TEXT'), ('web_binding_at','REAL')):
                if name not in fields:
                    c.execute(f'ALTER TABLE reasoning_inbox ADD COLUMN {name} {kind}')
            c.execute('CREATE INDEX IF NOT EXISTS reasoning_pending ON reasoning_inbox(status,session,retry)')
            c.execute('CREATE INDEX IF NOT EXISTS reasoning_session_origin ON reasoning_inbox(session,origin)')

    def enable(self,session):
        with self.db._get_connection() as c:
            c.execute("INSERT INTO reasoning_sessions(session,enabled,state,phase) VALUES (?,1,?,'rest') "
                      "ON CONFLICT(session) DO UPDATE SET enabled=1",(session,json.dumps(initial())))

    def enabled(self,session):
        with self.db._get_connection() as c:
            if c.execute('SELECT enabled FROM reasoning_sessions WHERE session=? AND enabled=1',(session,)).fetchone():
                return True
            if not getattr(self.k.orch.dyn_params,'enable_web_grounded_reasoning',False):
                return False
            web=c.execute("SELECT 1 FROM session_bindings WHERE internal_session_id=? AND channel='web'",(session,)).fetchone()
            if web:
                c.execute("INSERT OR IGNORE INTO reasoning_sessions(session,enabled,state,phase) VALUES (?,0,?,'rest')",
                          (session,json.dumps(initial())))
            return bool(web)

    def admit(self,session,source,text,origin,speaker,world):
        with self.db._get_connection() as c:
            binding = c.execute("""SELECT binding_key,created_at FROM session_bindings
                WHERE internal_session_id=? AND enabled=1 AND channel='web'""", (session,)).fetchone()
            key, stamp = tuple(binding) if (origin == 'external' and binding and
                speaker in self.k.contact._web_speakers(c,session)) else (None,None)
            c.execute("""INSERT OR IGNORE INTO reasoning_inbox
                (session,source,text,origin,speaker,world,received,status,web_binding_key,web_binding_at)
                VALUES (?,?,?,?,?,?,?,'pending',?,?)""",(session,source,text,origin,speaker,world,self.clock(),key,stamp))
            existing = c.execute('SELECT text,origin,speaker,world FROM reasoning_inbox WHERE session=? AND source=?',
                                 (session,source)).fetchone()
            if tuple(existing)!=(text,origin,speaker,world):
                raise ValueError('reasoning source collision')
        return {'status':'admitted','source_id':source,'automatic_reply':False}

    def state(self,session):
        with self.db._get_connection() as c:
            row = c.execute('SELECT state FROM reasoning_sessions WHERE session=?',(session,)).fetchone()
        return json.loads(row[0]) if row else initial()

    @staticmethod
    def save(c,session,state,phase):
        c.execute('''UPDATE reasoning_sessions SET state=?,phase=?,
                  last_turn=(SELECT COALESCE(MAX(last_turn),0)+1 FROM reasoning_sessions) WHERE session=?''',
                  (json.dumps(state,ensure_ascii=False),phase,session))

    def operator_context(self, session, state, now):
        from psyche.alias_inference import read_context
        with self.db._get_connection() as c:
            return read_context(c,session,state,now)

    def consider(self, session, state, now):
        return think(state,now,operator_context=self.operator_context(session,state,now))

    def step(self, *, skip_session=None, allow_expression=True):
        if self.yield_legacy:
            self.yield_legacy = False
            return None
        now = self.clock()
        with self.db._get_connection() as c:
            row = c.execute('''SELECT * FROM reasoning_sessions s WHERE (? IS NULL OR s.session!=?) AND (phase!='rest' OR review_at<=? OR EXISTS
                (SELECT 1 FROM reasoning_inbox i WHERE i.session=s.session AND status='pending' AND retry<=?
                 AND (json_extract(s.state,'$.delivery_barrier') IS NULL OR source=json_extract(s.state,'$.delivery_barrier'))))
                ORDER BY last_turn,session LIMIT 1''',(skip_session,skip_session,now,now)).fetchone()
            if not row:
                return None
            session,phase = row['session'],row['phase']
            state = json.loads(row['state'])
            barrier = state.get('delivery_barrier')
            item = c.execute("SELECT * FROM reasoning_inbox WHERE session=? AND status='pending' AND retry<=? "
                             "AND (? IS NULL OR source=?) ORDER BY received,rowid LIMIT 1",(session,now,barrier,barrier)).fetchone()
        # After every admission finish an independent thought turn. Before delivery,
        # offer one new input a turn, then revalidate the proof against adopted evidence.
        if item and phase in ('rest','offer_input'):
            from psyche.alias_inference import annotate_catalog
            awaiting = state.get('delivery_barrier')
            catalog = reference_catalog(state,item['world'],now)
            if item['origin']=='external' and item['speaker']:
                annotate_catalog(catalog,state,self.operator_context(session,state,now),item['speaker'],item['world'])
            read = read_information(self.k.symbolizer,session,item['source'],item['text'],item['origin'],
                                    item['speaker'],item['world'],catalog=catalog,feedback=item['error'])
            if read['status']=='recorded':
                from psyche.alias_inference import declared_units, read_context
                graph=read['graph']
                handled=incorporate(state,graph,item['text'],item['source'],item['world'],item['speaker'],item['received'])
                with self.db._get_connection() as c:
                    c.execute("UPDATE reasoning_inbox SET status='integrated',error=NULL WHERE session=? AND source=?",
                              (session,item['source']))
                    if item['origin']=='external' and any(word in item['text'] for word in ('称作','称为','叫')):
                        handled.update(declared_units(read_context(c,session,state,max(now,item['received'])),item['source']))
                    other_work=any(u['act']!='embedded' and uid not in handled for uid,u in graph['units'].items())
                    if other_work:
                        # Requests, intentions and open discourse still reach the full
                        # social/action kernel through its original admission queue.
                        c.execute("""INSERT OR IGNORE INTO kernel_inputs
                            (session_id,source_id,text,origin,created_at,status) VALUES (?,?,?,?,?,'pending')""",
                            (session,item['source'],item['text'],item['origin'],item['received']))
                    else:
                        c.execute("UPDATE cognitive_stimuli SET status='handled' WHERE event_id=? AND session_id=?",
                                  (item['source'],session))
                    state.pop('delivery_barrier',None)
                    if item['origin'] == 'external':
                        state['expression_turn'] = item['source']
                    else:
                        state.pop('expression_turn', None)
                    next_phase = 'think_and_send' if phase == 'offer_input' or awaiting else 'think'
                    self.save(c,session,state,next_phase if allow_expression else 'rest')
                action = 'integrate_reasoning_memory'
            else:
                with self.db._get_connection() as c:
                    delay = .15 if read['status']=='language_pending' else 2 if read['status']=='model_paused' else 30
                    c.execute('UPDATE reasoning_inbox SET retry=?,error=COALESCE(?,error) WHERE session=? AND source=?',
                              (now+delay,read.get('error'),session,item['source']))
                    if phase=='offer_input':
                        state['delivery_barrier']=item['source']
                    self.save(c,session,state,'rest')
                if read['status']!='language_pending' or not read.get('submitted'):
                    return None
                action = 'await_reasoning_language'
        else:
            candidates = self.consider(session,state,now)
            sent = state['expressions']
            selected = sorted((v for key,v in candidates.items() if key not in sent),
                              key=lambda v:(1 if v.get('revision') else 0 if v['asked'] else 2,
                                            len(v['proof']),v['head']))
            reviews = []
            if allow_expression and phase in ('offer_input','send','think_and_send') and selected:
                from psyche.grounded_expression_choice import GroundedExpressionChoice

                evaluator = GroundedExpressionChoice(self.k, session, state, now, selected)
                message = None
                for candidate in selected:
                    review = evaluator.decide(candidate)
                    receipt = 'kt_grounded_choice_'+ident([session, review['head'], review['proof'],
                        review['encounter_source'], review['binding'], review['mode'], review['reason'], review['decision']])
                    review['receipt'] = receipt
                    reviews.append(review)
                    if review['should_express']:
                        proposal = {**candidate, 'expression_choice': review}
                        message = self.publish(session,proposal,state)
                        review['publication'] = ({'state':'stored','message_id':message['message_id']}
                                                 if message else {'state':'not_stored'})
                        break
                if message:
                    sent[proposal['head']] = message
                    if review['mode'] == 'offer_new_connection':
                        state.pop('expression_turn', None)
                    if not (proposal.get('operator_sources') or proposal.get('operator_corrections')
                            or proposal.get('general_instances')):
                        for mid in proposal['proof']:
                            state['memories'][mid]['traces'].append([now,.15])
                action = 'express_reasoned_conclusion' if message else 'retain_reasoned_conclusion'
                next_phase = 'offer_input' if message and len(selected)>1 else 'rest'
            else:
                action = 'consider_accessible_evidence'
                next_phase = 'offer_input' if allow_expression and selected and not state.get('delivery_barrier') else 'rest'
            with self.db._get_connection() as c:
                record_inferences(c,session,state,candidates,now)
                for review in reviews:
                    c.execute('INSERT OR IGNORE INTO kernel_transitions VALUES (?,?,?,?,?)',
                              (review['receipt'], session, 'grounded_expression_considered',
                               json.dumps(review,ensure_ascii=False),now))
                if next_phase == 'rest':
                    state.pop('expression_turn', None)
                self.save(c,session,state,next_phase)
                revisit = (any(v in ('supported','contradicted') for v in state['assessments'].values())
                           or any(i['status']=='supported' for i in state.get('inquiries',{}).values()))
                c.execute('UPDATE reasoning_sessions SET review_at=? WHERE session=?',
                          (now+3600 if revisit else None,session))
        self.yield_legacy = True
        return {'handled':True,'action':action,'session':session}

    def publish(self,session,proposal,state):
        # Web delivery is local and idempotent. Other channels keep their existing
        # permission and delivery pipeline until that adapter is explicitly selected.
        with self.db._get_connection() as c:
            binding = c.execute('''SELECT binding_key,created_at FROM session_bindings
                WHERE internal_session_id=? AND enabled=1 AND channel='web' ''', (session,)).fetchone()
        if not binding or list(binding) != proposal['expression_choice']['binding']:
            return None
        mid = 'reasoned_'+ident([session,proposal['head']])
        if not self.db.get_message(mid,session):
            if session == getattr(self, 'intent_only_session', None):
                payload = {key: proposal[key] for key in ('head', 'asked', 'inferred', 'revision_reason',
                           'proof', 'general_instances', 'operator_sources', 'sources') if key in proposal}
                payload['intent'] = proposal['expression_choice']['mode']
                payload['stance'] = 'revised' if proposal.get('revision') else 'supported'
                memories = {mid: state['memories'][mid] for mid in proposal['proof']}
                payload['proof_relations'] = {mid: {key: row[key] for key in ('head','body','sources','variables')
                                                   if key in row} for mid,row in memories.items()}
                atoms = {proposal['head'], *(atom for row in memories.values() for atom in (row['head'], *row['body']))}
                payload['relations'] = {atom: state['atoms'][atom] for atom in sorted(atoms) if atom in state['atoms']}
                nodes = {ref for row in memories.values() for ref in row.get('term_refs', ())}
                payload['objects'] = {ref: {key: state['terms'][ref][key] for key in ('label','kind')
                                           if key in state['terms'][ref]}
                                      for ref in sorted(nodes) if ref in state['terms']}
                self.db.add_message(session, 'assistant', '', message_id=mid, metadata={
                    'expression_origin': 'kernel_grounded_inference', **proposal, 'intent_output': payload})
                return {'message_id': mid, **proposal}
            prefix = '根据已记录的说法和条件，可以推出' if proposal['inferred'] else '已有材料记载'
            if proposal.get('revision'):
                prefix = {'operator_scope_changed':'先前推演采用的命名约定已发生变化，现在不能确定',
                          'general_rule_withdrawn':'先前推演所用的规则已撤回，现在不能确定',
                          'general_counterexample':'先前推演用到的规则已有记录中的反例，现在不能确定'}.get(
                              proposal.get('revision_reason'),'新材料与原推演的依据有冲突，现在不能确定')
            world = state['memories'][proposal['proof'][0]]['world']
            context = '（材料范围：'+world+'）' if world not in ('everyday','unspecified') else ''
            objects = list(dict.fromkeys(state['terms'][ref]['label'] for instance in proposal.get('general_instances', ())
                                         for ref in instance['bindings'].values()))
            if objects:
                context += '（规则应用于：'+'、'.join(objects)+'）'
            text = prefix+context+'「'+proposal['quote']+'」。'
            self.db.add_message(session,'assistant',text,message_id=mid,
                                metadata={'expression_origin':'kernel_grounded_inference',**proposal})
        return {'message_id':mid,**proposal}
