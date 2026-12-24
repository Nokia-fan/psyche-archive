"""Durable conversational ingress, independent language intake and kernel ticks."""
import contextlib
import json
import logging
import sqlite3
import threading
import time
import uuid

from psyche.conversation_kernel import ConversationError, ConversationKernel, SPEAKER, WORLD, encode
from psyche.conversation_reference import conversation_catalog, translate_with_reference_clarification
from psyche.information_intake import (compile_graph, recover_literal_recall_operators,
    recover_question_background, recover_reference_packet)
from psyche.kernel_communication_affect import exact_gratitude, native_understanding_packet, separate_understanding_from_praise
from psyche.subject_dynamics import SubjectDynamics, resident_memory
from psyche.subject_input import SubjectInput
from psyche import subject_cycle

# Leave space for another message in the current exchange before opening a topic.
CONVERSATION_PAUSE = 60.


class ConversationMailbox:
    def __init__(self, path):
        self.path = path

    @contextlib.contextmanager
    def connection(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=8)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def initialize(self, session):
        with self.connection() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS conversation_mail(
                seq INTEGER PRIMARY KEY, source TEXT UNIQUE NOT NULL, material TEXT NOT NULL,
                received REAL NOT NULL, status TEXT NOT NULL, packet TEXT, social TEXT,
                error TEXT, retry_stage TEXT);
              CREATE TABLE IF NOT EXISTS conversation_clock(
                id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL);
              INSERT OR IGNORE INTO conversation_clock VALUES(1,0);
              CREATE TRIGGER IF NOT EXISTS conversation_mail_insert AFTER INSERT ON conversation_mail
                BEGIN UPDATE conversation_clock SET version=version+1; END;
              CREATE TRIGGER IF NOT EXISTS conversation_mail_update AFTER UPDATE ON conversation_mail
                BEGIN UPDATE conversation_clock SET version=version+1; END;
              CREATE TRIGGER IF NOT EXISTS conversation_expression AFTER INSERT ON messages
                WHEN NEW.role='assistant' BEGIN UPDATE conversation_clock SET version=version+1; END;
            """)
            # Adopt existing calibration history with the original IDs and timestamps.
            c.execute("""INSERT OR IGNORE INTO conversation_mail(source,material,received,status)
                SELECT t.source,t.material,COALESCE(i.received,json_extract(t.raw,'$.recorded_at'),0),
                  CASE WHEN k.status='pending' THEN 'social_pending' ELSE 'done' END
                FROM calibration_turns t LEFT JOIN kernel_inputs k ON k.source_id=t.source
                LEFT JOIN reasoning_inbox i ON i.source=t.source AND i.session=? WHERE t.raw IS NOT NULL
                ORDER BY t.seq""",(session,))
            for running, pending in [('translating','queued'),('translating_social','social_pending')]:
                c.execute('UPDATE conversation_mail SET status=? WHERE status=?',(pending,running))
            c.execute('''CREATE TABLE IF NOT EXISTS conversation_time_cursor
                         (session TEXT PRIMARY KEY, seq INTEGER NOT NULL)''')
            c.execute('''INSERT OR IGNORE INTO conversation_time_cursor
                         SELECT ?, COALESCE(MIN(CASE WHEN status NOT IN ('done','error') THEN seq END)-1,
                                            MAX(seq),0) FROM conversation_mail''', (session,))

    def receive(self, text, request_id, *, retry=False):
        if not isinstance(text, str) or not text.strip() or len(text)>3000:
            raise ConversationError(400,'请输入 1 至 3000 字的内容。')
        try:
            source = str(uuid.UUID(str(request_id)))
        except ValueError:
            raise ConversationError(400,'请求编号需要使用 UUID。') from None
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute("""INSERT OR IGNORE INTO conversation_mail(source,material,received,status)
                         VALUES(?,?,?,'queued')""",(source,text,time.time()))
            row = c.execute('SELECT material,received,status,retry_stage FROM conversation_mail WHERE source=?',(source,)).fetchone()
            if row['material'] != text:
                raise ConversationError(409,'该请求编号已关联另一条消息。')
            status = row['status']
            if retry and status=='error' and row['retry_stage']:
                status = row['retry_stage']
                c.execute('UPDATE conversation_mail SET status=?,error=NULL WHERE source=?',(status,source))
            return dict(id=source,text=text,status=status,saved=True,created_at=row['received'])

    def revision(self):
        with self.connection() as c:
            return str(c.execute('SELECT version FROM conversation_clock WHERE id=1').fetchone()[0])

    def receive_subject(self, payload, request_id, *, retry=False):
        try:
            source = str(uuid.UUID(str(request_id)))
            event = SubjectInput.model_validate(payload).model_dump(mode='json')
        except ValueError as error:
            raise ConversationError(400, '结构化收件格式无效。' + str(error).split('\n')[0]) from None
        if event['encounter'] is None:
            del event['encounter']
        packet = json.dumps({'input_mode': 'subject_structured', 'input_model_calls': 0, 'event': event},
                            ensure_ascii=False, allow_nan=False, sort_keys=True)
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute("""INSERT OR IGNORE INTO conversation_mail(source,material,received,status,packet)
                         VALUES (?,'',?,'subject_ready',?)""", (source, time.time(), packet))
            row = c.execute('SELECT status,packet,received,retry_stage FROM conversation_mail WHERE source=?',
                            (source,)).fetchone()
            if row['packet'] != packet:
                raise ConversationError(409, '该请求编号已关联另一项经历。')
            status = row['status']
            if retry and status == 'error' and row['retry_stage'] == 'subject_ready':
                c.execute("UPDATE conversation_mail SET status='subject_ready',error=NULL WHERE source=?", (source,))
                status = 'subject_ready'
            return {'id': source, 'status': status, 'saved': True, 'created_at': row['received'],
                    'input_mode': 'subject_structured', 'input_model_calls': 0}


class ConversationRuntime:
    """Single kernel owner. Language I/O cannot block the independent cognition loop."""
    def __init__(self, kernel, session, translate_graph, translate_social, observer=None, *, intent_only=False):
        self.kernel = kernel
        self.session = session
        self.core = ConversationKernel(kernel,session)
        if intent_only:
            self.core.cycle.intent_only_session = session
            self.kernel.native_dialogue.intent_only_session = session
        self.core.recover()
        self.mail = ConversationMailbox(kernel.db.db_path)
        self.mail.initialize(session)
        self.subject = SubjectDynamics(session, SPEAKER, intent_only=intent_only)
        with self.mail.connection() as c:
            subject_cycle.install(c)
            self.subject.install(c)
            last = c.execute('SELECT source,status,social FROM conversation_mail ORDER BY seq DESC LIMIT 1').fetchone()
        if last and last['status'] == 'done' and last['social']:
            kernel.requests.revisit_learning_request(session, last['source'], json.loads(last['social']))
        self.translate_graph = translate_graph
        self.translate_social = translate_social
        self.observer = observer
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.input_wake = threading.Event()
        self.next_review = 0.
        self.next_contact_check = 0.
        self.idle_delay = .35

    def observe(self, source, material, *, idle=False):
        return self.observer.observe(source,material,idle=idle) if self.observer else contextlib.nullcontext()

    def _change(self, source, status, **fields):
        # All column names here are fixed internal state fields.
        with self.mail.connection() as c:
            assignments = ','.join(k+'=?' for k in ('status',*fields))
            c.execute('UPDATE conversation_mail SET '+assignments+' WHERE source=?',
                      (status,*fields.values(),source))
        self.wake.set()
        if status in ('done','error','social_pending'):
            self.input_wake.set()

    def _known_name_question(self, text):
        from psyche.concept_reference import ConceptReference
        from psyche.local_symbolization import language_units
        if len(language_units(text)) != 1 or not any(cue in text for cue in ('谁','姓名','名字','称呼','身份')):
            return None
        entities = self.kernel.state(self.session).get('entities', {})
        forms = {name.casefold() for entity in entities.values() if entity.get('kind')=='person'
                 for name in ConceptReference.forms(entity) if name.casefold() in text.casefold()}
        if not forms:
            return None
        try:
            proposal = self.translate_social(text, known_symbols=entities)
        except (RuntimeError, ValueError):
            return None
        needs = proposal.get('needs', ())
        if len(needs) != 1 or any(proposal.get(field) for field in (
                'relations','assertions','expression_outcome','relational_affect','object_evaluation')):
            return None
        need = needs[0]
        named = next((e for e in proposal.get('entities', ()) if e.get('id') == need.get('subject')), {})
        if (need.get('predicate') in ('name','identity') and need.get('mode')=='answer' and need.get('quote') == text
                and not named.get('role') and named.get('name', '').casefold() in forms
                and not need.get('expected') and not need.get('context')
                and proposal.get('coverage') == [dict(unit=0,kind='question')]):
            return proposal
        return None

    def _graph(self, text, source):
        from psyche.alias_inference import annotate_catalog, read_context
        from psyche.rule_variables import exact_withdrawal_packet
        state = self.core.cycle.state(self.session)
        with self.mail.connection() as c:
            now = time.time()
            catalog = conversation_catalog(c,self.session,SPEAKER,WORLD,source,state,now)
            annotate_catalog(catalog,state,read_context(c,self.session,state,now),SPEAKER,WORLD)
            recalled = exact_withdrawal_packet(c,self.session,SPEAKER,WORLD,text,state,catalog)
        if recalled:
            packet,catalog,rule = recalled
            return dict(input_packet=packet,catalog=catalog,input_model_calls=0,
                        validation_errors=[],input_mode='local_exact_rule_withdrawal',
                        withdrawal_rule_source=rule)
        local = self.kernel.requests.word_retention_graph(text,catalog)
        if local is not None:
            compile_graph(text,local,'external',catalog)
            return dict(input_packet=local,catalog=catalog,input_model_calls=0,
                        validation_errors=[],input_mode='local_word_retention')
        errors = []
        feedback = None
        for attempt in (1,2):
            packet = self.translate_graph(text,catalog,feedback=feedback)
            try:
                compile_graph(text,packet,'external',catalog)
                return dict(input_packet=packet,catalog=catalog,input_model_calls=attempt,
                            validation_errors=errors,input_mode='live_llm')
            except (ValueError,TypeError,KeyError,RecursionError) as exc:
                errors.append(dict(attempt=attempt,error=str(exc)[:200]))
                recovered = recover_question_background(text, packet, catalog, exc)
                if recovered:
                    packet, repairs = recovered
                    return dict(input_packet=packet, catalog=catalog, input_model_calls=attempt,
                                validation_errors=errors, input_mode='live_llm_question_scope_recovered',
                                scope_repairs=repairs)
                feedback = errors[-1]['error']
                if feedback == 'cross-source reference needs its supplied antecedent' and getattr(exc, 'node', None):
                    node = next((n for n in packet.get('nodes', ()) if isinstance(n, dict) and
                                 n.get('id') == exc.node), {})
                    if isinstance(node.get('quote'), str) and node['quote'] in text:
                        feedback = dict(error=feedback, failed_quote=node['quote'])
                if attempt == 2:
                    recovered = recover_reference_packet(text, packet, catalog, exc)
                    if recovered:
                        packet, repairs = recovered
                        return dict(input_packet=packet, catalog=catalog, input_model_calls=attempt,
                                    validation_errors=errors, input_mode='live_llm_reference_recovery',
                                    reference_repairs=repairs)
                    recovered = recover_literal_recall_operators(text, packet, catalog, exc)
                    if recovered:
                        packet, repairs = recovered
                        return dict(input_packet=packet,catalog=catalog,input_model_calls=attempt,
                                    validation_errors=errors,input_mode='live_llm_operator_reference_repaired',
                                    reference_repairs=repairs)
        raise ValueError('输入语义图未通过校验：'+errors[-1]['error'])

    def language_step(self):
        with self.mail.connection() as c:
            # A following turn can refer to a person introduced by a social packet.
            # Wait for adoption, without waiting for optional expression or private work.
            row = c.execute("""SELECT m.* FROM conversation_mail m
                WHERE m.status NOT IN ('done','error','thinking','inventory_pending')
                   OR (m.status='thinking' AND NOT EXISTS (
                       SELECT 1 FROM kernel_native_turns n WHERE n.session_id=?
                           AND n.source_id=m.source AND n.status='integrated'))
                ORDER BY m.seq LIMIT 1""", (self.session,)).fetchone()
        if not row or row['status'] not in ('queued','social_pending'):
            return False
        source,text,stage = row['source'],row['material'],row['status']
        try:
            with self.observe(source,text):
                if stage=='queued':
                    if exact_gratitude(text):
                        self._change(source, 'social_ready', social=encode({'coverage': [{'unit': 0, 'kind': 'statement'}]}),
                                     packet=encode({'input_mode': 'local_direct_gratitude', 'input_model_calls': 0}))
                        return True
                    understanding = native_understanding_packet(self.kernel, self.session, source, text, SPEAKER)
                    if understanding:
                        self._change(source, 'social_ready', social=encode(understanding),
                                     packet=encode({'input_mode': 'local_understanding_feedback', 'input_model_calls': 0}))
                        return True
                    correction = self.kernel.native_dialogue.identity_correction(self.session, source, text, SPEAKER)
                    if correction:
                        self._change(source, 'social_ready', social=encode(correction),
                                     packet=encode({'input_mode': 'local_identity_correction',
                                                    'input_model_calls': 0}))
                        return True
                    explanation = self.kernel.native_dialogue.explanation_followup(self.session, source, text, SPEAKER)
                    if explanation:
                        self._change(source, 'social_ready', social=encode(explanation),
                                     packet=encode({'input_mode': 'local_explanation_followup',
                                                    'input_model_calls': 0}))
                        return True
                    from psyche.kernel_perspective import native_denial_packet
                    denial = native_denial_packet(self.kernel, self.session, source, text, SPEAKER)
                    if denial:
                        self._change(source, 'social_ready', social=encode(denial),
                                     packet=encode({'input_mode': 'local_perspective_denial', 'input_model_calls': 0}))
                        return True
                    clarification = self.kernel.relational_affect.native_clarification_packet(
                        self.session, source, text, SPEAKER)
                    if clarification:
                        self._change(source, 'social_ready', social=encode(clarification),
                                     packet=encode({'input_mode': 'local_relational_clarification', 'input_model_calls': 0}))
                        return True
                    self._change(source,'translating')
                    named_question = self._known_name_question(text)
                    if named_question:
                        self._change(source,'social_ready',social=encode(named_question),
                                     packet=encode(dict(input_model_calls=1,input_mode='native_name_query')))
                    else:
                        self._change(source,'graph_ready',packet=encode(self._graph(text,source)))
                else:
                    self._change(source,'translating_social')
                    proposal = self.kernel.requests.word_retention_packet(text)
                    if proposal is None:
                        symbols = self.kernel.state(self.session).get('entities',{})
                        with self.mail.connection() as c:
                            saved = c.execute("""SELECT json_extract(raw,'$.graph'), json_extract(raw,'$.handled_units'),
                                                        json_extract(raw,'$.speaker'),json_extract(raw,'$.world')
                                                 FROM calibration_turns WHERE source=?""", (source,)).fetchone()
                        graph = json.loads(saved[0]) if saved and saved[0] else None
                        handled = json.loads(saved[1]) if saved and saved[1] else ()
                        if graph and saved[2] and saved[3]:
                            from psyche.experienced_reasons import judgment_packet
                            proposal = judgment_packet(graph, text, source, saved[2], saved[3])
                        if proposal is None:
                            proposal = translate_with_reference_clarification(text, graph, self.translate_social, symbols,
                                                                             handled_units=handled)
                            from psyche.kernel_perspective import bind_natural_denials
                            proposal = bind_natural_denials(self.kernel, self.session, source, text, SPEAKER, proposal)
                    self._change(source,'social_ready',social=encode(proposal))
        except Exception as exc:
            self._change(source,'error',error=str(exc)[:250],retry_stage=stage)
        return True

    def _integrate(self, row):
        source,text = row['source'],row['material']
        if row['status']=='social_ready':
            proposal = separate_understanding_from_praise(text, json.loads(row['social']))
            self.kernel.native_dialogue.admit(self.session,source,text,message_id=source,speaker_id=SPEAKER,
                                             proposal=proposal,contact_observed=True)
            self._change(source,'thinking')
            return
        with self.mail.connection() as c:
            saved = c.execute('SELECT prepared,raw FROM calibration_turns WHERE source=?',(source,)).fetchone()
        if saved and saved['raw']:
            raw=json.loads(saved['raw'])
        else:
            if saved:
                prepared=json.loads(saved['prepared'])
            else:
                prepared=json.loads(row['packet'])
                prepared['previous_heads']=list(self.core.cycle.state(self.session)['expressions'])
                with self.mail.connection() as c:
                    c.execute('INSERT INTO calibration_turns(source,material,prepared) VALUES(?,?,?)',
                              (source,text,encode(prepared)))
            raw=self.core.integrate(source,text,prepared)
        from psyche.experienced_reasons import judgment_packet
        if proposal := judgment_packet(raw['graph'], text, source, raw['speaker'], raw['world']):
            self._change(source, 'social_ready', social=encode(proposal))
            return
        units=raw['graph']['units']
        # Formal adoption of a question only records what was asked. If the
        # reasoner produced no answer, let the dialogue kernel consider the need.
        answered = {q['quote'] for item in raw['selected_expressions'] if item.get('asked')
                    for q in [raw['state'].get('questions',{}).get(item.get('question_head',item['head']),{})]
                    if q.get('source') == source}
        social=any(uid not in raw.get('operator_units', ()) and u['act']!='embedded' and (uid not in raw['handled_units'] or
                   (u['act']=='ask' and text[slice(*raw['graph']['spans'][uid])] not in answered) or
                   u['form']=='preference' or
                   any(ref in ('@speaker','@addressee') for ref in u['roles'].values()))
                   for uid,u in units.items())
        if not social:
            from psyche.kernel_perspective import needs_perspective_translation
            social = needs_perspective_translation(text, raw['graph'], excluded=raw.get('operator_units', ()))
        if not social and not self.kernel.requests.has_word_retention(text):
            from psyche.kernel_perspective import grounded_preference_packet
            report = grounded_preference_packet(self.kernel.state(self.session), text, raw['graph'], raw['handled_units'])
            if report:
                self._change(source, 'social_ready', social=encode(report))
                return
        self._change(source,'social_pending' if social or self.kernel.requests.has_word_retention(text) else 'done')

    def _observe_contacts(self, c):
        rows = c.execute('''SELECT m.seq,m.source,m.material,m.received FROM conversation_mail m
                            JOIN conversation_time_cursor t ON t.session=? AND m.seq>t.seq
                            ORDER BY m.seq''', (self.session,)).fetchall()
        if not rows:
            return
        # Ingress time includes quiet periods and excludes language processing latency.
        # Commit receipts and their cursor together so recovery cannot consume a wait twice.
        with self.kernel.lock, c:
            state = self.kernel.state(self.session)
            for row in rows:
                if not row['material']:
                    # Structured experiences own their contact information.
                    # There was no natural-language utterance to inspect.
                    continue
                with self.observe(row['source'], row['material']):
                    # Retain an explicitly offered example verbatim. A later input
                    # translation can fail without erasing what the person supplied.
                    if row['material'].lstrip().startswith(('比如', '例如', '举个例')):
                        previous = c.execute('SELECT source FROM conversation_mail WHERE seq<? ORDER BY seq DESC LIMIT 1',
                                             (row['seq'],)).fetchone()
                        message = c.execute("""SELECT metadata_json FROM messages WHERE session_id=? AND role='assistant'
                                               AND timestamp<=? ORDER BY seq DESC LIMIT 1""",
                                            (self.session, row['received'])).fetchone()
                        meta = json.loads(message[0] or '{}') if message else {}
                        if previous and meta.get('intent') == 'acknowledge_learning_goal' and previous[0] == meta.get('source_id'):
                            self.kernel.requests.receive_learning_example(state, previous[0], row['source'], row['material'])
                    self.kernel.native_dialogue.observe_contact(self.session, state, row['source'], SPEAKER,
                                                               row['received'], row['material'], c)
            c.execute('UPDATE conversation_time_cursor SET seq=? WHERE session=?', (rows[-1]['seq'], self.session))

    def _adopt_subject(self, row):
        from psyche.native_personality import parameters

        source = row['source']
        try:
            with self.kernel.lock, self.mail.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                pending = c.execute('SELECT status FROM conversation_mail WHERE source=?', (source,)).fetchone()
                if not pending or pending['status'] != 'subject_ready':
                    return False
                existing = None
                if not self.subject.active(c):
                    existing = resident_memory(c, self.session, WORLD, SPEAKER)
                event = json.loads(row['packet'])['event']
                self.subject.adopt(c, source, event, row['received'], existing=existing,
                                   disposition=parameters(self.kernel))
                status = 'inventory_structured_pending' if event.get('work_offer') else 'done'
                c.execute('UPDATE conversation_mail SET status=?,error=NULL,retry_stage=NULL WHERE source=?',
                          (status, source))
                self.kernel.native_dialogue.observe_structured_contact(
                    self.session, source, event, row['received'], c)
        except ValueError as error:
            self._change(source, 'error', error=str(error)[:250], retry_stage='subject_ready')
            return False
        return True

    def _advance_unified(self, now, work_step, allow_initiative, *, pending_id=None):
        from psyche.native_personality import parameters
        from psyche.study_activities import perform_activity, propose_activities

        dialogue = self.kernel.native_dialogue
        engine = getattr(self.kernel.orch, 'id_engine', None)
        drives = engine.state.drives if engine is not None else None
        situation = getattr(self.kernel.orch, 'situation_engine', None)
        affect = situation.store.load_affect_state(now) if situation is not None else None
        disposition = parameters(self.kernel)
        with self.mail.connection() as conn:
            pending = self.subject._read(conn).get('pending_activity')
        if pending_id and (not pending or pending['action_id'] != pending_id):
            return False
        if pending:
            selected = pending
        else:
            offers = []
            if work_step is not None:
                offers.extend({**offer, 'provider': 'work'} for offer in work_step.preview(now))
            state = self.kernel.state(self.session)
            if state.get('native_foundation'):
                persistence = getattr(disposition, 'attention_persistence', .5)
                offers.extend({**offer, 'provider': 'study'} for offer in propose_activities(
                    self.kernel, self.session, state, now, drives, persistence))
            if allow_initiative:
                dialogue.prepare_initiative(self.session)
                offers.extend({**offer, 'provider': 'contact'}
                              for offer in dialogue.preview_initiative(self.session, now))
            with self.kernel.lock, self.mail.connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                selected = self.subject.step(conn, now, drives=drives, offers=offers,
                                             affect=affect, disposition=disposition)
        if not isinstance(selected, dict):
            return bool(selected)
        # Selection was committed before executing native code that can write
        # through its own connection. Each provider can replay the ticket.
        if selected['provider'] == 'work':
            if work_step is None:
                return False
            outcome = work_step.perform(selected, now)
        elif selected['provider'] == 'study':
            outcome = perform_activity(self.kernel, self.session, selected, now)
        else:
            outcome = dialogue.perform_initiative(self.session, selected, now)
        with self.kernel.lock, self.mail.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.subject.finish_activity(conn, selected, outcome, time.time())
        return True

    def tick(self, *, settle_drives=None, work_step=None):
        with self.mail.connection() as c:
            self._observe_contacts(c)
            row = c.execute("""SELECT * FROM conversation_mail WHERE status IN ('graph_ready','social_ready','subject_ready')
                               ORDER BY seq LIMIT 1""").fetchone()
        absorbed = False
        if row and row['status'] == 'subject_ready':
            event = json.loads(row['packet'])['event']
            if event['feedback']:
                with self.mail.connection() as conn:
                    active = self.subject.active(conn)
                if active:
                    self._advance_unified(time.time(), work_step, False,
                                          pending_id=event['feedback']['action_id'])
            if self._adopt_subject(row) and event['feedback'] and settle_drives is not None:
                settle_drives(self.session)
            absorbed = True
            row = None
        if row:
            try:
                with self.observe(row['source'],row['material']):
                    self._integrate(row)
            except Exception as exc:
                logging.exception('Conversation integration failed')
                self._change(row['source'],'error',error=str(exc)[:250],retry_stage=row['status'])
        with self.mail.connection() as c:
            unified = self.subject.active(c)
        if unified and work_step is not None:
            work_step.maintenance()
        with self.mail.connection() as c:
            thinking=c.execute("SELECT source,material FROM conversation_mail WHERE status='thinking' ORDER BY seq LIMIT 1").fetchone()
            quiet_mail = not row and not thinking and not c.execute(
                "SELECT 1 FROM conversation_mail WHERE status NOT IN ('done','error') LIMIT 1").fetchone()
            opportunity = None
            number = subject_cycle.current_cycle()
            review_contact = time.monotonic() >= self.next_contact_check
            if not row and not thinking and review_contact:
                opportunity = c.execute("""SELECT
                    CASE WHEN EXISTS (
                        SELECT 1 FROM calibration_turns t WHERE t.source=m.source AND t.raw IS NOT NULL
                        AND m.received=t.seq
                        AND json_extract(t.raw,'$.recorded_at') IS NULL
                        AND NOT EXISTS (SELECT 1 FROM reasoning_inbox i
                                        WHERE i.source=m.source AND i.session=? AND i.received IS NOT NULL)
                    ) THEN NULL ELSE m.received END AS received,m.source,
                    (SELECT message_id FROM messages WHERE session_id=? AND role='assistant'
                     ORDER BY seq DESC LIMIT 1) AS last_expression_id,
                    (SELECT timestamp FROM messages WHERE session_id=? AND role='assistant'
                     ORDER BY seq DESC LIMIT 1) AS last_expression
                    FROM conversation_mail m WHERE (m.material!='' OR (m.status='done'
                      AND json_extract(m.packet,'$.input_mode')='subject_structured'
                      AND json_extract(m.packet,'$.event.scope')='conversation')) AND NOT EXISTS
                    (SELECT 1 FROM conversation_mail WHERE status NOT IN ('done','error'))
                    ORDER BY m.seq DESC LIMIT 1""",(self.session,self.session,self.session)).fetchone()
            allow_initiative = False
            if opportunity:
                elapsed = subject_cycle.quiet_seconds(
                    c, self.session, opportunity['source'], opportunity['last_expression_id'], time.time(),
                    received=opportunity['received'], expressed=opportunity['last_expression'])
                allow_initiative = elapsed >= CONVERSATION_PAUSE
        with self.observe(thinking['source'] if thinking else None, thinking['material'] if thinking else '', idle=not thinking) as trace:
            if unified:
                step = self.kernel.native_dialogue.step(
                    self.session, allow_initiative=False, allow_study=False,
                    allow_idle_recall=False, allow_autonomous_expression=False)
            else:
                step = self.kernel.native_dialogue.step(self.session, allow_initiative=allow_initiative,
                                                        allow_study=quiet_mail)
            if step and trace:
                trace.commit()
        if settle_drives is not None and step and step.get('action') == 'adopt_native_dialogue':
            settle_drives(self.session)
        if not step and opportunity:
            self.next_contact_check = time.monotonic()+5.
        if thinking and not step:
            # No selectable dialogue need remains in this pass. Future independent
            # steps can still select means or expressions; messages stay appendable.
            with self.mail.connection() as c:
                c.execute("""UPDATE conversation_mail AS m SET status='error', error=i.error, retry_stage=NULL
                              FROM kernel_native_turns n JOIN kernel_inputs i ON i.source_id=n.source_id
                              WHERE m.status='thinking' AND m.source=n.source_id AND n.session_id=?
                              AND n.status IN ('speaker_mismatch','unavailable')""", (self.session,))
                c.execute("""UPDATE conversation_mail SET status='done' WHERE status='thinking' AND source IN
                              (SELECT source_id FROM kernel_native_turns WHERE session_id=? AND status='integrated')""",
                          (self.session,))
        due=time.monotonic()
        reasoned = None
        if (number is not None or due>=self.next_review) and not row:
            self.next_review=due+1
            with self.observe(None,'',idle=True) as trace:
                if unified:
                    reasoned = self.core.cycle.step(allow_expression=False)
                elif self.kernel.native_dialogue.blank_deadlines.get(self.session):
                    reasoned = self.core.cycle.step(skip_session=self.session)
                else:
                    reasoned = self.core.cycle.step()
                if reasoned and trace:
                    trace.commit()
        selected = self._advance_unified(time.time(), work_step, quiet_mail and allow_initiative) if unified else False
        if not unified and work_step is not None:
            work_step()
        advanced = bool(row or step or reasoned or absorbed or selected)
        if advanced or thinking:
            self.idle_delay = .35
        else:
            self.idle_delay = max(.05,min(self.idle_delay*2,self.kernel.native_dialogue.idle_delay))
        return advanced

    def _run_language(self):
        delay = .16
        while not self.stop.is_set():
            self.input_wake.clear()
            try:
                with self.mail.connection() as c:
                    number = subject_cycle.read_cycle(c, self.session)
                with subject_cycle.in_cycle(number):
                    advanced = self.language_step()
            except sqlite3.Error:
                logging.exception('Cannot read the conversation input queue')
                self.stop.wait(1.)
                continue
            if advanced:
                delay = .16
            else:
                self.input_wake.wait(delay)
                delay = min(.8,2*delay)

    def run(self, *, settle_drives=None, work_step=None, check_owner=False):
        language=threading.Thread(target=self._run_language,name='conversation-input')
        language.start()
        try:
            while not self.stop.is_set():
                started = time.monotonic()
                try:
                    with self.mail.connection() as c:
                        number = subject_cycle.advance(c, self.session, check_owner=check_owner)
                except subject_cycle.ClockOwnerChanged:
                    self.stop.set()
                    break
                except Exception:
                    logging.exception('Cannot advance the resident clock')
                else:
                    with subject_cycle.in_cycle(number):
                        try:
                            if settle_drives is not None:
                                settle_drives(self.session)
                            self.tick(settle_drives=settle_drives, work_step=work_step)
                        except Exception:
                            logging.exception('Conversation tick failed')
                self.stop.wait(max(0., started + subject_cycle.TARGET_PERIOD_SECONDS - time.monotonic()))
        finally:
            self.stop.set()
            self.input_wake.set()
            language.join()
