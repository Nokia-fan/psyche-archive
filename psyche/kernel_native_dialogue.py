"""Durable dialogue processing with input semantics and local expression."""

import json
import re
import time
from psyche.kernel_expression import sentence_ended
from psyche import dialogue_time, mind_blanking, private_study, quiet_memory, relational_expectation, waiting_attention
from psyche import private_exploration
from psyche.attention_time import elapsed, record_time, remaining
from psyche.dialogue_time_cues import companionship_cue, contact_cue
from psyche.kernel_acquired_material import KernelAcquiredMaterial
from psyche.kernel_communication_affect import approach
from psyche.kernel_contact import NATIVE_ORIGINS
from psyche.kernel_relational_consequence import KernelRelationalConsequence
from psyche.kernel_requests import KernelRequests
from psyche.kernel_native_foundation import ready as orientation_ready
from psyche.native_personality import parameters
from psyche.subject_cycle import PERIOD_SECONDS, current_cycle


_NAME_CORRECTION = re.compile(r'(?:我)?问的(?:并)?不是(?:你(?:的)?)?(?:名字|姓名)[。！!]?')
_NAME_ONLY_REPLY = re.compile(r'(?:我叫|我的名字是)[^，,。！？!?\r\n]+[。！!]?')
_EXPLANATION_FOLLOWUP = re.compile(
    r'(?:(?:那|这)(?:个|段|句话)?(?:是)?什么意思|你刚才说的(?:是)?什么意思|'
    r'(?:能不能|能|可以)说得?(?:再)?(?:简单|明白)一点(?:吗)?)[？?。]?')


class NativeDialogue:
    def __init__(self, kernel):
        self.k = kernel
        self.acquired_material = KernelAcquiredMaterial(kernel)
        self.relational_consequences = KernelRelationalConsequence(kernel)
        self.why_probe = private_exploration.OpportunityProbe()
        self.next_recollection = {}
        self.blank_deadlines = {}
        self.idle_delay = 0.
        with self.k.db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_native_turns (
                source_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                message_id TEXT, speaker_id TEXT, proposal_json TEXT,
                status TEXT NOT NULL, created_at REAL NOT NULL)''')
            conn.execute('''CREATE INDEX IF NOT EXISTS idx_native_turns_session
                ON kernel_native_turns(session_id,status,created_at)''')

    def admitted(self, session, source_id):
        with self.k.db._get_connection() as conn:
            return conn.execute('''SELECT 1 FROM kernel_native_turns
                WHERE session_id=? AND source_id=?''', (session, source_id)).fetchone() is not None

    def owns(self, session):
        with self.k.db._get_connection() as conn:
            return conn.execute('SELECT 1 FROM kernel_native_turns WHERE session_id=? LIMIT 1', (session,)).fetchone() is not None

    def identity_correction(self, session, source, text, speaker):
        """Resolve a restricted metalinguistic correction against the visible exchange."""
        quote = text.strip()
        if not speaker or not _NAME_CORRECTION.fullmatch(quote):
            return None
        with self.k.db._get_connection() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_mail'").fetchone():
                return None
            current = conn.execute('SELECT seq,received FROM conversation_mail WHERE source=? AND material=?',
                                   (source, text)).fetchone()
            if not current:
                return None
            prior = conn.execute("""SELECT source,speaker_id FROM conversation_mail
                LEFT JOIN kernel_native_turns ON source_id=source AND session_id=?
                WHERE seq<? ORDER BY seq DESC LIMIT 1""", (session, current['seq'])).fetchone()
            reply = conn.execute("""SELECT message_id,content,metadata_json FROM messages
                WHERE session_id=? AND role='assistant' AND timestamp<=?
                ORDER BY seq DESC LIMIT 1""", (session, current['received'])).fetchone()
        if not prior or not reply or not _NAME_ONLY_REPLY.fullmatch(reply['content'].strip()):
            return None
        meta = json.loads(reply['metadata_json'] or '{}')
        if (meta.get('source_id') != prior['source'] or prior['speaker_id'] != speaker
                or meta.get('speaker_id') != speaker
                or meta.get('expression_origin') != 'kernel_native_dialogue'
                or meta.get('attribute') not in ('identity', 'name')):
            return None
        return {
            'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'}],
            'needs': [{'subject': 'self', 'predicate': 'identity_beyond_name', 'mode': 'answer',
                       'quote': quote, 'unit': 0, 'identity_context': {
                           'question_source': prior['source'], 'reply_message': reply['message_id'],
                           'need_id': meta.get('need_id')}}],
            'coverage': [{'kind': 'question', 'unit': 0}],
        }

    def explanation_followup(self, session, source, text, speaker):
        """Pick up an explanation request only when its visible antecedent is bound."""
        quote = text.strip()
        if not speaker or not _EXPLANATION_FOLLOWUP.fullmatch(quote):
            return None
        with self.k.db._get_connection() as conn:
            current = conn.execute('SELECT seq,received,material FROM conversation_mail WHERE source=?', (source,)).fetchone()
            if not current or current['material'].strip() != quote:
                return None
            reply = conn.execute("""SELECT message_id,content,metadata_json FROM messages
                WHERE session_id=? AND role='assistant' AND timestamp<=?
                ORDER BY seq DESC LIMIT 1""", (session, current['received'])).fetchone()
            previous = conn.execute('SELECT source FROM conversation_mail WHERE seq<? ORDER BY seq DESC LIMIT 1',
                                    (current['seq'],)).fetchone()
        if not reply or not previous:
            return None
        meta = json.loads(reply['metadata_json'] or '{}')
        if (meta.get('source_id') != previous['source'] or meta.get('speaker_id') != speaker
                or meta.get('expression_origin') != 'kernel_native_dialogue'
                or meta.get('intent') != 'answer_from_evidence' or meta.get('stance') != 'supported'):
            return None
        return {
            'entities': [{'id': 'self', 'kind': 'person', 'role': 'self', 'name': '接收者'}],
            'needs': [{'subject': 'self', 'predicate': 'explanation', 'mode': 'answer',
                       'quote': quote, 'unit': 0, 'explained_reply': reply['message_id']}],
            'coverage': [{'kind': 'question', 'unit': 0}],
        }

    def _explain_reply(self, session, state, need):
        mid = need['explained_reply']
        with self.k.db._get_connection() as conn:
            current = conn.execute('SELECT speaker_id FROM kernel_native_turns WHERE session_id=? AND source_id=?',
                                   (session, need['source_id'])).fetchone()
            if not current:
                return None
            reply = conn.execute("""SELECT content,metadata_json FROM messages
                WHERE session_id=? AND role='assistant' AND message_id=?""", (session, mid)).fetchone()
        context = self.explanation_followup(session, need['source_id'], need['quote'], current['speaker_id'])
        if not context or context['needs'][0]['explained_reply'] != mid:
            return None
        if not reply:
            return None
        meta = json.loads(reply['metadata_json'] or '{}')
        prior = next((n for n in state['needs'] if n['id'] == meta.get('need_id')
                      and n.get('expression_receipt', {}).get('message_id') == mid), {})
        public_refs = set(meta.get('evidence_refs', ()))
        for evidence in prior.get('self_observation', {}).get('evidence', ()):
            trace = evidence.get('activity_trace', {})
            if evidence['source_id'] not in public_refs or trace.get('operation') != 'compose_phrase':
                continue
            result = trace.get('result', {})
            motif, variation = result.get('motif'), result.get('variation')
            if not motif or not variation:
                continue
            opening = sum(note['beats'] for note in motif)
            response = sum(note['beats'] for note in variation)
            length = '同样长的' if opening == response else f'{response}拍的'
            text = (f'我刚才是在构思一小段旋律，先写{opening}拍作为开头，再写一段{length}旋律来回应。'
                    '前面说的倍数是各个音的频率和基准音的比例，拍数是每个音持续多久。')
            refs = list(dict.fromkeys([mid, evidence['source_id'], *evidence.get('evidence_refs', ())]))
            return text, refs, 'self_knowledge'
        excerpt = reply['content'].strip().split('\n', 1)[0].strip('。！？!?')
        if not excerpt:
            return None
        excerpt = excerpt[:44] + ('…' if len(excerpt) > 44 else '')
        return f'我刚才说到「{excerpt}」。你想让我解释里面哪个词，还是这句话整体的意思？', [mid], 'question'

    def admit(self, session, source_id, text, *, message_id=None, speaker_id=None, proposal=None,
              contact_observed=False):
        """Keep the original input ID and material while handing it to this processor."""
        with self.k.lock, self.k.db._get_connection() as conn:
            speakers = self.k.contact._web_speakers(conn,session)
            if speakers and speaker_id is not None and speaker_id not in speakers:
                raise ValueError('native_speaker_binding_mismatch')
            original = conn.execute('''SELECT session_id,text,status,created_at FROM kernel_inputs
                WHERE source_id=?''', (source_id,)).fetchone()
            if original and (original['session_id'] != session or original['text'] != text):
                raise ValueError('native_source_identity_mismatch')
            known = conn.execute('SELECT 1 FROM kernel_native_turns WHERE source_id=?', (source_id,)).fetchone()
            if known:
                return False
            clock_state = None if contact_observed else self.k.state(session)
            if message_id is None:
                event = conn.execute('SELECT raw_reference_id FROM events WHERE event_id=? AND session_id=?', (source_id,session)).fetchone()
                message_id = event[0] if event else None
            now = time.time()
            integrated = original and original['status'] == 'integrated'
            conn.execute('''INSERT INTO kernel_native_turns VALUES (?,?,?,?,?,?,?)''', (
                source_id,session,message_id,speaker_id,
                json.dumps(proposal,ensure_ascii=False) if proposal is not None else None,
                'integrated' if integrated else 'pending', original['created_at'] if original and original['created_at'] else now))
            if not original:
                conn.execute('INSERT OR IGNORE INTO cognitive_sessions(session_id,updated_at) VALUES (?,?)', (session,now))
                conn.execute('''INSERT INTO kernel_inputs(source_id,session_id,text,status,created_at,origin)
                    VALUES (?,?,?,'native_pending',?,'external')''', (source_id,session,text,now))
            elif not integrated:
                conn.execute("UPDATE kernel_inputs SET status='native_pending' WHERE source_id=?", (source_id,))
            if clock_state is not None and not integrated:
                received = original['created_at'] if original and original['created_at'] else now
                self.observe_contact(session, clock_state, source_id, speaker_id, received, text, conn)
        return True

    def observe_contact(self, session, state, source, peer, received, text, conn):
        if mind_blanking.finish(self.k,session,state,received,'contact',source,connection=conn):
            self.blank_deadlines[session]={}
        cue, interval = contact_cue(text)
        speakers = self.k.contact._web_speakers(conn,session)
        dialogue_time.receive(state, source, self._contact_clock_peer(state,peer,speakers), received, cue, interval)
        person = None
        if peer in speakers:
            person = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
        gap = relational_expectation.observe_companionship(
            state, source, peer, received, text, companionship_cue(text, cue), interval, person=person)
        self.k.save(session, state, 'contact_time_observed',
                    {'source_id': source, 'cue': cue, 'clock': state['dialogue_time']}, connection=conn)
        if gap:
            self.k.save(session, state, 'companionship_expectation_updated', gap, connection=conn)

    @staticmethod
    def _contact_clock_peer(state, peer, speakers):
        waiting_for = state.get('dialogue_time', {}).get('wait', {}).get('peer')
        # The two established labels of one Web binding name the same peer.
        return waiting_for if peer in speakers and waiting_for in speakers else peer

    def _anchor_retained_attention(self, session, state, now):
        cycle = current_cycle()
        if cycle is None:
            return
        persistence = parameters(self.k).attention_persistence
        if state.get('attention_clock_migrated'):
            if state.get('native_attention_persistence') != persistence:
                state['native_attention_persistence'] = persistence
                self.k.save(session, state, 'attention_persistence_observed', dict(value=persistence))
            return
        state['attention_clock_migrated'] = True
        state['native_attention_persistence'] = persistence
        self.k.save(session, state, 'attention_clock_initialized', dict(cycle=cycle, retained_schedule=False))

    def _idle_attention(self, session, state, person, now, *, allow_study, responsive, allow_recall=True):
        persistence = parameters(self.k).attention_persistence
        if allow_recall and state.get('dialogue_time', {}).get('last_contact'):
            recall = quiet_memory.advance(self.k, session, state, person, now,
                                          persistence=persistence if responsive else None)
            if recall:
                return recall
        if not allow_study or not orientation_ready(state):
            return None
        engine = getattr(self.k.orch, 'id_engine', None)
        drives = engine.state.drives if responsive and engine is not None else None
        if responsive:
            work = private_study.advance(self.k, session, state, now, drives=drives,
                                         persistence=persistence, why_probe=self.why_probe)
            if work:
                return work
        episode = mind_blanking.opportunity(session, state, persistence, now, responsive=responsive)
        if episode:
            with self.k.db._get_connection() as db:
                pending = db.execute("""SELECT 1 FROM reasoning_sessions WHERE session=? AND
                    (phase!='rest' OR EXISTS(SELECT 1 FROM reasoning_inbox WHERE session=? AND status='pending'
                    AND retry<=?))""", (session, session, now)).fetchone()
            if not pending:
                state.setdefault('mind_blanking', {})['active'] = episode
                self.k.save(session, state, 'mind_blank_started', episode)
                self.blank_deadlines[session] = episode
                return dict(action='mind_blank_started', handled=True, **episode)
        if not responsive:
            return private_study.advance(self.k, session, state, now, why_probe=self.why_probe)
        return None

    @staticmethod
    def _work_since_blank(conn, session, episode):
        start = episode.get('started_cycle')
        if start is None:
            return False
        tables = {row[0] for row in conn.execute("""SELECT name FROM sqlite_master WHERE type='table'
            AND name IN ('resident_effort_receipts','resident_inventory_resource','resident_inventory_agenda')""")}
        if 'resident_effort_receipts' in tables and conn.execute("""SELECT 1 FROM resident_effort_receipts
            WHERE session=? AND typeof(step_id)='integer' AND step_id>=0
            AND json_extract(body,'$.step_id')=step_id AND json_extract(body,'$.order_id')=order_id
            AND json_type(body,'$.subject_cycle')='integer'
            AND json_extract(body,'$.subject_cycle')>=? LIMIT 1""", (session, start)).fetchone():
            return True
        if not {'resident_inventory_resource', 'resident_inventory_agenda'} <= tables:
            return False
        columns = {row[1] for row in conn.execute('PRAGMA table_info(resident_inventory_resource)')}
        if 'observed_cycle' not in columns:
            return False
        return bool(conn.execute("""SELECT 1 FROM resident_inventory_resource r
            JOIN resident_inventory_agenda a ON a.id=r.order_id
            WHERE a.session=? AND r.charge>0 AND r.observed_cycle>=? LIMIT 1""", (session, start)).fetchone())

    def step(self, session=None, *, allow_initiative=False, allow_study=False,
             allow_idle_recall=True, allow_autonomous_expression=True):
        """Advance one adoption, encounter, or expression through persisted state."""
        with self.k.lock:
            with self.k.db._get_connection() as conn:
                next_input = conn.execute('''SELECT n.*, i.text FROM kernel_native_turns n
                    JOIN kernel_inputs i ON i.source_id=n.source_id
                    WHERE n.status='pending' AND (? IS NULL OR n.session_id=?)
                    ORDER BY n.created_at,n.rowid LIMIT 1''', (session,session)).fetchone()
                turns = [] if next_input else conn.execute('''SELECT source_id,session_id,message_id,speaker_id
                    FROM kernel_native_turns WHERE status='integrated' AND (? IS NULL OR session_id=?)
                    ORDER BY created_at,rowid''', (session,session)).fetchall()
            if next_input:
                return self._integrate(next_input)
            sessions = {session:{}} if session is not None else {}
            for turn in turns:
                sessions.setdefault(turn['session_id'], {})[turn['source_id']] = turn
            for current, sources in sessions.items():
                if current not in self.blank_deadlines:
                    blank_state = self.k.state(current)
                    active = blank_state.get('mind_blanking',{}).get('active',{})
                    self.blank_deadlines[current]=active
                deadline=self.blank_deadlines[current]
                if deadline:
                    now=time.time()
                    bounded = 'until' in deadline
                    delay = remaining(deadline, 'until', now) if bounded else PERIOD_SECONDS
                    if allow_study and delay > 0:
                        with self.k.db._get_connection() as db:
                            incoming=db.execute("""SELECT 1 FROM reasoning_inbox
                                WHERE session=? AND status='pending' AND retry<=? LIMIT 1""",(current,now)).fetchone()
                            work_started = not bounded and self._work_since_blank(db, current, deadline)
                        if not incoming and not bounded:
                            blank_state = self.k.state(current)
                            person = next((e['id'] for e in blank_state['entities'].values() if e.get('role') == 'interlocutor'), None)
                            persistence = parameters(self.k).attention_persistence
                            focus = None
                            if allow_idle_recall:
                                _, _, _, focus = quiet_memory.assess(self.k, current, blank_state, person, now, persistence)
                            book = blank_state.get('private_study', {})
                            preview = {'questions': book.get('questions', {}).copy()}
                            incoming = (focus or private_study.scheduled_reading_due(book, now)
                                        or private_study.revisit_question(blank_state, preview, self.k, current))
                            engine = getattr(self.k.orch, 'id_engine', None)
                            if not incoming and orientation_ready(blank_state):
                                why = self.why_probe.preview(self.k, current, blank_state, book, now)
                                incoming = why and (why['kind'] == 'private_why_revision' or
                                    (engine is not None and private_study.wants_exploration(
                                        blank_state, engine.state.drives, persistence, now, candidate=why)))
                                if not incoming and engine is not None:
                                    check = private_exploration.reading_check(book, private_study.shelf(),
                                                                              private_study.material)
                                    if check:
                                        candidate = dict(kind='study_reading', world=check[1]['topic'])
                                        incoming = private_study.wants_exploration(
                                            blank_state, engine.state.drives, persistence, now, candidate=candidate)
                            if not incoming and engine is not None:
                                incoming = private_study.wants_exploration(blank_state, engine.state.drives, persistence, now)
                        if not (incoming or work_started):
                            self.idle_delay=min(5.,delay)
                            continue
                    detail=mind_blanking.finish(self.k,current,self.k.state(current),now,'work_ready')
                    self.blank_deadlines[current]={}
                    self.next_recollection[current]=now
                    if detail:
                        return dict(action='mind_blank_ended',handled=True,**detail)
                self.k.requests.reconcile(current)
                self.k.attention.reconcile(current)
                self.k.meaning.reconcile(current)
                self.k.relationship_concerns.reconcile(current)
                state = self.k.state(current)
                self._anchor_retained_attention(current, state, time.time())
                acquired = self.acquired_material.consume(current, state)
                self.relational_consequences.consume(current, state)
                clarified = relational_expectation.reconcile_companionship(self.k, current, state)
                if clarified:
                    self.k.save(current, state, 'companionship_receipt_clarified', {'episodes': clarified})
                    return dict(action='companionship_receipt_clarified', handled=True, episodes=clarified, model_calls=0)
                transition = dialogue_time.advance(state, time.time())
                if transition:
                    if transition.pop('anchor_only', False):
                        self.k.save(current, state, 'waiting_cycle_anchored', transition)
                        transition = None
                    else:
                        self.k.save(current, state, 'waiting_affect_changed', transition)
                gaps = relational_expectation.advance_companionship(state, time.time())
                if gaps:
                    self.k.save(current, state, 'companionship_gap_observed', {'episodes': gaps})
                    return dict(action='companionship_gap_observed', handled=True, episodes=gaps, model_calls=0)
                person = next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
                may_initiate = (allow_autonomous_expression
                                and self.k.social.preference(state,person) not in ('silence','ask_first'))
                eligible = []
                for n in state['needs']:
                    if n['status'] != 'open':
                        continue
                    if n.get('autonomous_revision') and not allow_autonomous_expression:
                        continue
                    if n.get('native_local') and n.get('response_kind')=='initiate_contact':
                        continue
                    if n.get('mode') == 'relational':
                        eligible.append(n)
                    elif not n.get('internal') and n.get('mode') in ('answer','attention'):
                        if n.get('autonomous_revision') and not may_initiate:
                            continue
                        if n.get('expression_receipt') and not n.get('autonomous_revision'):
                            continue
                        if n.get('source_id') in sources or (n.get('autonomous_revision') and n.get('response_kind') in (
                                'share_learning','share_work','relational_expression')):
                            eligible.append(n)
                selected = self.k.select({**state,'needs':eligible}, native_expression=True)
                if selected:
                    need, choice = selected
                    if choice['operation'] == 'integrate_encounter':
                        return self.k.attention.advance(current,state,need,integrate_without_orientation=True)
                    if choice['operation'] == 'reappraise_relationship':
                        return self.k.relationship_concerns.advance(current,state,need)
                    return self._express(current,state,need,sources.get(need['source_id']),selection=choice)
                reflected = self.k.relational_affect.reflect_pending(current) if allow_autonomous_expression else None
                if reflected:
                    return reflected
                reflected = relational_expectation.reflect_wait(self.k,current,state,person,time.time())
                if reflected:
                    return reflected
                focus = waiting_attention.shift(state, time.time())
                if focus:
                    self.k.save(current, state, 'waiting_attention_shifted', focus)
                    return {'handled':True, 'action':'waiting_attention_shifted', **focus, 'model_calls':0}
                if allow_initiative and allow_autonomous_expression and not dialogue_time.awaiting(state):
                    contact = self._initiative(current,state,person)
                    if contact:
                        return contact
                if transition:
                    return {'handled':True,'action':'waiting_affect_changed',**transition,'model_calls':0}
                now = time.time()
                contact = state.get('dialogue_time', {}).get('last_contact', {})
                last = contact.get('received')
                cycle = current_cycle()
                study_ready = allow_study and orientation_ready(state)
                if cycle is not None:
                    if last and 'received_cycle' not in contact:
                        record_time(contact, 'received', last)
                        self.k.save(current, state, 'contact_cycle_anchored', dict(cycle=cycle))
                    recollection_delay = 0.
                else:
                    if not last and study_ready:
                        self.next_recollection.setdefault(current,now+quiet_memory.INTERVAL)
                    recollection_delay = self.next_recollection.get(current, 0) - now
                    if last:
                        recollection_delay = max(recollection_delay, quiet_memory.INTERVAL - elapsed(contact, 'received', now))
                if ((allow_idle_recall and last) or study_ready) and recollection_delay <= 0:
                    if cycle is None:
                        self.next_recollection[current] = now + quiet_memory.INTERVAL
                    idle = self._idle_attention(current, state, person, now, allow_study=allow_study,
                                                responsive=cycle is not None, allow_recall=allow_idle_recall)
                    if idle:
                        return idle
                if current == session:
                    # A long quiet spell can skip repeated selections. Keep explicit
                    # short waits precise and wake in time for the next recollection.
                    wait = state.get('dialogue_time', {}).get('wait')
                    delay = 5.
                    if cycle is not None:
                        delay = PERIOD_SECONDS
                    elif wait and wait['phase'] != 'set_aside':
                        focus = wait.get('attention', {})
                        delay = min(delay,max(.35,wait['horizon']/20.))
                        # An exhausted recall search can have a past next time.
                        # The next glance and the expected return still matter.
                        for due in (focus.get('next',wait['started']+1.),
                                    focus.get('glance_at',0),wait['started']+wait['horizon']):
                            if due > now:
                                delay = min(delay,due-now)
                    if recollection_delay > 0:
                        delay = min(delay, recollection_delay)
                    self.idle_delay = delay
                if acquired:
                    return {'handled':True, 'action':'work_deliveries_indexed', **acquired, 'model_calls':0}
        return None

    @staticmethod
    def _initiative_inputs_clear(conn, session):
        mailbox = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_mail'").fetchone()
        if mailbox and conn.execute("SELECT 1 FROM conversation_mail WHERE status NOT IN ('done','error') LIMIT 1").fetchone():
            return False
        return not conn.execute('''SELECT 1 FROM reasoning_inbox WHERE session=? AND origin='external' AND status='pending'
            UNION ALL SELECT 1 FROM kernel_native_turns WHERE session_id=? AND status='pending' LIMIT 1''',
            (session,session)).fetchone()

    def prepare_initiative(self, session):
        """Refresh existing contact opportunities without making an expression."""
        with self.k.lock:
            with self.k.db._get_connection() as conn:
                if (not self.k.contact.native_recipient(conn, session)
                        or not self._initiative_inputs_clear(conn, session)):
                    return None
            if dialogue_time.awaiting(self.k.state(session)):
                return None
            # The first read of the affect store may install its baseline.
            # Keep that initialization in preparation, never in preview.
            situation = getattr(self.k.orch, 'situation_engine', None)
            if situation is not None:
                situation.store.load_affect_state(time.time())
            return self.k.contact.reconcile(session, local_native=True)

    def observe_structured_contact(self, session, source, packet, received, conn):
        """Observe an admitted local encounter in the original input transaction."""
        if packet['scope'] != 'conversation' or not conn.execute(
                """SELECT 1 FROM conversation_mail WHERE source=? AND received=?
                AND status IN ('done','inventory_structured_pending') AND material=''
                AND json_extract(packet,'$.input_mode')='subject_structured'
                AND json_extract(packet,'$.event.scope')='conversation'""",
                (source,received)).fetchone():
            return None
        recipient = self.k.contact.native_recipient(conn, session)
        if not recipient or recipient[2:4] != ('local_bot','local_user') or received < recipient[-1]:
            return None
        state = self.k.state(session)
        peer = recipient[3]
        clock_updated = received >= state.get('dialogue_time', {}).get('last_contact', {}).get('received', 0.)
        if clock_updated:
            if mind_blanking.finish(self.k,session,state,received,'contact',source,connection=conn):
                self.blank_deadlines[session] = {}
            speakers = self.k.contact._web_speakers(conn,session)
            dialogue_time.receive(state, source, self._contact_clock_peer(state,peer,speakers), received, None, None)
        feedback = packet.get('feedback')
        need_id = None
        if feedback:
            action = feedback['action_id']
            row = conn.execute("""SELECT message_id,metadata_json FROM messages WHERE session_id=?
                AND role='assistant' AND timestamp<=? AND json_extract(metadata_json,'$.subject_action_id')=?
                AND json_extract(metadata_json,'$.intent')='initiate_contact'""", (session,received,action)).fetchone()
            if row:
                meta = json.loads(row['metadata_json'] or '{}')
                for need in state['needs']:
                    if (need['id'] == meta.get('need_id') and not need.get('contact_feedback')
                            and need.get('expression_receipt', {}).get('message_id') == row['message_id']
                            and meta.get('subject_action_recipient') == list(recipient)):
                        need['contact_feedback'] = {
                            'outcome':'structured_expression_feedback', 'scope':'expression', 'gain':0,
                            'basis':'structured_action_receipt', 'evaluation':feedback['evaluation'],
                            'source_id':source, 'observed_at':received, 'question_fulfilled':False,
                        }
                        need_id = need['id']
                        break
        if clock_updated or need_id:
            detail = {'source_id':source, 'peer':peer, 'clock_updated':clock_updated, 'need_id':need_id}
            self.k.save(session,state,'structured_contact_observed',detail,connection=conn)
            return detail
        return None

    def _eligible_initiatives(self, session, state, recipient, now):
        if not recipient or dialogue_time.awaiting(state):
            return
        person = next((e['id'] for e in state['entities'].values() if e.get('role') == 'interlocutor'), None)
        for need in state['needs']:
            if (need.get('native_local') and need.get('origin') in NATIVE_ORIGINS
                    and need['status'] == 'open' and not need.get('expression_receipt')
                    and (need.get('mode') == 'contact' or need.get('response_kind') == 'initiate_contact')
                    and self.k.contact.native_contact_ready(
                        session, state, person, need, now=now, recipient_since=recipient[-1])):
                yield person, need

    def preview_initiative(self, session, now):
        """Offer only currently eligible contacts, with the recipient snapshot."""
        with self.k.lock:
            state = self.k.state(session)
            with self.k.db._get_connection() as conn:
                if (not self._initiative_inputs_clear(conn, session)
                        or not conn.execute("SELECT 1 FROM affect_state_records WHERE id=1").fetchone()):
                    return []
                recipient = self.k.contact.native_recipient(conn, session)
            orientation = [row for row in self.k.contact._persona_relations(state, 'values')
                           if row['value'] in ('understanding', 'connection')]
            engine = getattr(self.k.orch, 'id_engine', None)
            drives = engine.state.drives if engine is not None else None
            affiliation = drives.eros_connection if drives is not None else 0.
            choices = []
            for person, need in self._eligible_initiatives(session, state, recipient, now):
                basis = need['contact_basis']
                disposition = approach(self.k, state, person, orientation, now=now, session=session)
                targets = list(dict.fromkeys([person, basis['topic']]))
                choices.append(dict(kind='native_contact', scope='conversation', basis=need['id'],
                                    recipient=list(recipient), targets=targets, readiness=.17, relevance=.20,
                                    preference=.25 * (disposition['margin'] if disposition else affiliation),
                                    appraisal={'certainty': .55 + .20 * max(0., disposition['margin'] if disposition else 0.),
                                               'control': .55, 'exposure': .75},
                                    cost=.17))
            return choices

    def perform_initiative(self, session, offer, now):
        """Execute the exact selected contact and return its real public receipt."""
        from psyche.local_cognitive_kernel import key

        if offer.get('kind') != 'native_contact' or offer.get('scope') != 'conversation' or not offer.get('basis'):
            return None
        basis = offer['basis']
        expected = tuple(offer.get('recipient', ()))
        action_id = offer.get('action_id') or 'subject_native_contact_' + key([session,basis,expected])
        message_id = 'msg_native_' + key([session,basis,None])

        def receipt(conn):
            row = conn.execute('''SELECT timestamp,metadata_json FROM messages
                WHERE session_id=? AND message_id=? AND role='assistant' ''', (session,message_id)).fetchone()
            if not row:
                return None
            meta = json.loads(row['metadata_json'] or '{}')
            if meta.get('subject_action_id') != action_id or meta.get('intent') != 'initiate_contact':
                return None
            return dict(effect='observed', action_id=action_id, receipt_id=message_id, message_id=message_id,
                        source_id=meta['source_id'], completed_at=row['timestamp'],
                        targets=meta['subject_action_targets'])

        with self.k.lock:
            with self.k.db._get_connection() as conn:
                if result := receipt(conn):
                    return result
                recipient = self.k.contact.native_recipient(conn, session)
                if recipient != expected or not self._initiative_inputs_clear(conn,session):
                    return None
            state = self.k.state(session)
            selected = next(((person, need) for person, need in
                             self._eligible_initiatives(session,state,recipient,now) if need['id'] == basis), None)
            if selected is None:
                return None
            person, need = selected
            if need['mode'] == 'contact':
                self.k.contact.advance(session,state,need,now=now)
            if need.get('response_kind') != 'initiate_contact' or need['status'] != 'open':
                return None
            targets = list(dict.fromkeys([person, need['contact_basis']['topic']]))
            self._express(session,state,need,None,initiative_selection={
                'action_id':action_id, 'recipient':expected, 'targets':targets,
            })
            with self.k.db._get_connection() as conn:
                return receipt(conn)

    def _initiative(self,session,state,person):
        # Recheck after every selection; newer input may cancel permission
        # between the retained opportunity and the actual stored expression.
        for need in state['needs']:
            if not need.get('native_local') or need['status']!='open' or need.get('expression_receipt'):
                continue
            if not self.k.contact.native_contact_ready(session,state,person,need):
                continue
            if need['mode']=='contact':
                return self.k.contact.advance(session,state,need)
            if need.get('response_kind')=='initiate_contact':
                return self._express(session,state,need,None)
        return self.k.contact.reconcile(session,local_native=True)

    def _integrate(self, turn):
        from psyche.local_cognitive_kernel import key
        source, session, text = turn['source_id'], turn['session_id'], turn['text']
        with self.k.db._get_connection() as conn:
            speakers = self.k.contact._web_speakers(conn,session)
            if speakers and turn['speaker_id'] is not None and turn['speaker_id'] not in speakers:
                conn.execute("UPDATE kernel_native_turns SET status='speaker_mismatch' WHERE source_id=?", (source,))
                conn.execute("""UPDATE kernel_inputs SET status='language_unavailable',
                    error='native_speaker_binding_mismatch' WHERE source_id=?""", (source,))
                return {'handled':True,'action':'retain_unattributed_native_input','source_id':source,'model_calls':0}
        if turn['proposal_json'] is None:
            with self.k.db._get_connection() as conn:
                conn.execute("UPDATE kernel_native_turns SET status='unavailable' WHERE source_id=?", (source,))
                conn.execute("UPDATE kernel_inputs SET status='language_unavailable',error='native_input_semantics_unavailable' WHERE source_id=?", (source,))
            return {'handled':True,'action':'retain_uninterpreted_native_input','source_id':source,'model_calls':0}
        proposal = json.loads(turn['proposal_json'])
        if any(n.get('predicate') == 'identity_beyond_name' for n in proposal.get('needs', [])):
            grounded = self.identity_correction(session, source, text, turn['speaker_id'])
            if grounded is None:
                proposal['needs'] = [n for n in proposal['needs'] if n.get('predicate') != 'identity_beyond_name']
            else:
                proposal = grounded
        call_id = 'native_input_'+key([source,proposal])
        self.k.prepare_session(session)
        state = self.k.state(session)
        if KernelRequests.has_word_retention(text):
            proposal = self.k.requests.without_word_retention_units(state, source, text, proposal)
        names = {e['role']:e['name'] for e in state['entities'].values() if e.get('role') and e.get('name')}
        for entity in proposal.get('entities', []):
            role = entity.get('role')
            if role in names:
                entity['name'] = names[role]
        formed = self.k.adopt(session,source,text,proposal,call_id,native_dialogue=True)
        return {'handled':True,'action':'adopt_native_dialogue','source_id':source,'formed_needs':formed,'model_calls':0}

    def _wording(self, session, state, need):
        if need.get('explained_reply') and (explanation := self._explain_reply(session, state, need)):
            text, refs, kind = explanation
            question = kind == 'question'
            meaning = {'id': 'explanation:'+need['id'], 'text': text, 'source_id': refs[0],
                       'kind': kind, 'evidence_refs': refs}
            frame = {'intent': 'clarify_request' if question else 'answer_from_evidence',
                     'stance': 'clarification' if question else 'supported', 'question': need['quote'],
                     'attribute': 'explanation', 'speech_meanings': [meaning]}
            return text, refs, [{**meaning, 'meaning_id': meaning['id']}], frame
        if (need['predicate'] == 'identity_beyond_name' and need['subject'] == state.get('self_id')
                and need.get('identity_context')):
            content, refs = self.k.social.corrected_self_identity(state)
            context = need['identity_context']
            kind = 'self_knowledge' if refs else 'question'
            basis = [*refs, context['question_source'], context['reply_message']]
            meaning = {'id': 'identity:'+need['id'], 'text': content, 'kind': kind,
                       'source_id': basis[0], 'evidence_refs': basis}
            frame = {'intent': 'answer_from_evidence' if refs else 'clarify_request',
                     'stance': 'supported' if refs else 'clarification',
                     'question': need['quote'], 'attribute': need['predicate'], 'speech_meanings': [meaning]}
            return content, basis, [{**meaning, 'meaning_id': meaning['id']}], frame
        from psyche.kernel_proposition_query import proposition_frame
        if frame := proposition_frame(self.k, session, state, need):
            meaning, = frame['speech_meanings']
            return meaning['text'], meaning['evidence_refs'], [{**meaning,'meaning_id':meaning['id']}], frame
        frame = self.k.meaning.frame(state,need)
        literal = self.k.expression.literal(frame)
        if literal:
            catalog = {m['id']:m for m in frame['speech_meanings']}
            parts = []
            for segment in literal['projection']['segments']:
                meaning = catalog[segment['claims'][0]['meaning_id']]
                parts.append({**segment,'meaning_id':meaning['id'],'source_id':meaning['source_id'],'kind':meaning['kind']})
            refs = literal['evidence_refs']
            if need.get('self_observation'):
                cited=set(refs)
                refs=list(dict.fromkeys([*refs,*(ref for e in frame['evidence'] if e['source_id'] in cited
                                                for ref in e.get('evidence_refs',()) if ref)]))
            if frame['intent']=='initiate_contact':
                refs = list(dict.fromkeys([*refs,*(e['source_id'] for e in frame['evidence']),
                                           *need.get('contact_basis',{}).get('orientation_sources',[])]))
            if need.get('word_retention'):
                refs = list(dict.fromkeys([*refs, *(ref for e in frame['evidence'] for ref in e.get('evidence_refs', []))]))
            return literal['text'],refs,parts,frame
        if frame['intent']=='initiate_contact':
            return None
        catalog = frame['speech_meanings']
        if frame['intent'] == 'accept_conversation':
            spoken = []
            invite = next((m for m in catalog if m['kind']=='sourced_content' and m['source_id']==need['source_id']),None)
            if invite:
                spoken.append(invite)
            prompt = next((m for m in catalog if m['kind']=='question' and m.get('authorized_wording')),None)
            if prompt:
                spoken.append(prompt)
        elif frame['intent'] == 'acknowledge_withdrawal':
            spoken = [m for m in catalog if m['kind']=='self_action' and m['source_id']=='kernel:'+need['id']]
        elif frame['stance'] in ('unknown','conflict','clarification'):
            kind = 'question' if frame['stance']=='clarification' else 'self_knowledge'
            spoken = [m for m in catalog if m['kind']==kind and m.get('required')]
        else:
            evidence = {e['source_id'] for e in frame['evidence']}
            spoken = [m for m in catalog if m['source_id'] in evidence and m['kind'] in (
                'self_capability','self_knowledge','self_action','self_orientation','sourced_content','observation')]
            spoken = [m for m in spoken if m.get('required')] or spoken[:3]
        if not spoken:
            return None
        parts = []
        for meaning in spoken:
            wording = self.k.expression.authorized_wording(meaning)[0]
            if meaning.get('reference_context') and meaning.get('requires_attribution'):
                wording = meaning['text'].split('）',1)[0]+'）'+wording
            if not sentence_ended(wording):
                wording += '。'
            parts.append({'text':wording,'meaning_id':meaning['id'],'kind':meaning['kind'],'source_id':meaning['source_id']})
        return ''.join(p['text'] for p in parts),list(dict.fromkeys(p['source_id'] for p in parts)),parts,frame

    def _intent_data(self, session, state, need, turn):
        from psyche.local_cognitive_kernel import key

        frame = self.k.meaning.frame(state, need, intent_only=True)
        evidence = frame['evidence']
        explained = need.get('explained_reply')
        if explained and turn:
            context = self.explanation_followup(session, need['source_id'], need['quote'], turn['speaker_id'])
            if context and context['needs'][0]['explained_reply'] == explained:
                prior = next((item for item in state['needs']
                              if item.get('expression_receipt', {}).get('message_id') == explained), {})
                evidence = prior.get('self_observation', {}).get('evidence', ())
                frame.update(intent='answer_from_evidence' if evidence else 'clarify_request',
                             stance='supported' if evidence else 'clarification',
                             question_sources=[explained], evidence=list(evidence))
            else:
                explained = None
        entities = state.get('entities', {})
        subjects = {need['subject'], *need.get('topic_ids', ())}
        fields = ('source_id', 'epistemic_status', 'claim_id', 'predicate', 'subject', 'value',
                  'roles', 'polarity', 'matched_value', 'observation', 'observed_at', 'mood', 'feeling',
                  'activity_kind', 'activity_at', 'actual_operation', 'evidence_refs')
        material = [{name: row[name] for name in fields if name in row} for row in evidence]
        for row, item in zip(evidence, material):
            trace = row.get('activity_trace', {})
            if trace.get('operation'):
                item['operation'] = trace['operation']
                item['result'] = trace.get('result')
        claims = {row['claim_id'] for row in material if row.get('claim_id')}
        relations = [{name: claim[name] for name in ('id', 'source_id', 'subject', 'predicate', 'value',
                      'attribution', 'context', 'epistemic_status') if name in claim}
                     for claim in state.get('assertions', ()) if claim.get('id') in claims]
        subjects.update(item['subject'] for item in relations if item.get('subject'))
        refs = list(dict.fromkeys([*frame.get('question_sources', ()),
                                   *(ref for row in material for ref in
                                     [row.get('source_id'), *row.get('evidence_refs', ())] if ref)]))
        payload = {
            'intent': frame['intent'], 'stance': frame['stance'], 'predicate': need['predicate'],
            'subject': need['subject'], 'objects': {identifier: {
                name: entities[identifier][name] for name in ('name', 'kind') if name in entities[identifier]
            } for identifier in sorted(subjects) if identifier in entities},
            'relations': relations, 'observations': material, 'sources': refs,
        }
        if explained:
            payload['refers_to'] = explained
        if frame.get('recall_candidates'):
            payload['candidates'] = [
                {name: row[name] for name in ('label', 'source_id', 'evidence_refs') if name in row}
                for row in frame['recall_candidates']]
        if frame['intent'] == 'clarify_request':
            payload['unresolved'] = ['referent' if explained or need.get('clarification_reason')
                                     == 'missing_request_context' else need['predicate']]
        if need.get('contact_basis'):
            payload['contact_basis'] = {name: need['contact_basis'][name] for name in
                                        ('topic','inquiry_id','orientation_sources') if name in need['contact_basis']}
        part = {'meaning_id': 'intent:'+key(payload), 'source_id': refs[0] if refs else need['source_id'],
                'kind': 'question' if frame['intent'] in ('clarify_request','initiate_contact') else 'self_knowledge'}
        return '', refs, [part], frame, payload

    def _express(self, session, state, need, turn, *, selection=None, initiative_selection=None):
        from psyche.local_cognitive_kernel import key
        from psyche.kernel_meaning import historical_activity_question
        source = need['source_id']
        prior = need.get('expression_receipt',{}).get('message_id')
        if prior and need.get('autonomous_revision') and historical_activity_question(need):
            # A queued pre-upgrade revision may outlive the answer it was based on.
            need.update(status='satisfied', phase='retained_after_review', wait_reason=None)
            self.k.save(session, state, 'native_revision_retained', {
                'source_id':source, 'need_id':need['id'], 'prior_message_id':prior,
                'reason':'answered_at_question_time', 'expression_selected':False, 'model_calls':0})
            return {'handled':True, 'action':'retain_native_revision', 'source_id':source, 'model_calls':0}
        intent_only = session == getattr(self, 'intent_only_session', None)
        result = self._intent_data(session, state, need, turn) if intent_only else self._wording(session,state,need)
        wording = result[:4] if result else None
        if not wording:
            if need.get('response_kind') == 'share_learning':
                need.update(status='satisfied',phase='retained_without_repetition')
                self.k.save(session,state,'expression_not_repeated',{'source_id':source,'need_id':need['id']})
                return {'handled':True,'action':'retain_without_repetition','source_id':source,'model_calls':0}
            need.update(status='waiting',wait_reason='native_expression_evidence_unavailable')
            self.k.save(session,state,'native_expression_deferred',{'source_id':source,'need_id':need['id']})
            return {'handled':True,'action':'defer_native_expression','source_id':source,'model_calls':0}
        text, refs, meanings, frame = wording
        message_id = 'msg_native_'+key([session,need['id'],prior])
        metadata = {'expression_origin':'kernel_native_dialogue','source_id':source,
                    'input_message_id':turn['message_id'] if turn else None,'need_id':need['id'],
                    'speaker_id':turn['speaker_id'] if turn else None,'attribute':need['predicate'],
                    'intent':frame['intent'],'stance':frame['stance'],'evidence_refs':refs,
                    'selected_meanings':meanings,'autonomous_revision':bool(need.get('autonomous_revision')),
                    'revision_of':prior,'model_calls':0}
        if intent_only:
            metadata['intent_output'] = result[4]
        if selection:
            metadata['selection']={k:selection[k] for k in ('operation','why','depends_on') if k in selection}
        if need.get('identity_context'):
            metadata['identity_context'] = need['identity_context']
        if need.get('native_local') and frame['intent']=='initiate_contact':
            metadata.update(contact_origin=need['origin'],initiative_origin=need['expression_origin'],
                            contact_basis=need['contact_basis'])
            if initiative_selection:
                metadata.update(subject_action_id=initiative_selection['action_id'],
                                subject_action_recipient=list(initiative_selection['recipient']),
                                subject_action_targets=initiative_selection['targets'])
        if prior and need.get('autonomous_revision'):
            with self.k.db._get_connection() as conn:
                row = conn.execute("""SELECT metadata_json FROM messages
                    WHERE message_id=? AND session_id=? AND role='assistant'""", (prior, session)).fetchone()
                if row and self._public_meaning(json.loads(row[0] or '{}')) == self._public_meaning(metadata):
                    need.update(status='satisfied', phase='retained_after_review', wait_reason=None)
                    if 'evidence' in frame:
                        need['considered_basis_signature'] = self.k.meaning.answer_signature(frame)
                    self.k.save(session, state, 'native_revision_retained', {
                        'source_id':source, 'need_id':need['id'], 'prior_message_id':prior,
                        'reason':'public_meaning_unchanged', 'expression_selected':False, 'model_calls':0,
                    }, connection=conn)
                    return {'handled':True, 'action':'retain_native_revision', 'source_id':source, 'model_calls':0}
        projection = {'segments': [part if 'claims' in part else {**part, 'claims': [
            {'meaning_id':part['meaning_id'],'kind':part['kind'],'match':'entailed'}]} for part in meanings]}
        need.update(status='satisfied', phase='native_expressed', last_selected=time.time(), draft=text,
                    expression_frame=frame, expression_interpretation=projection,
                    evidence_refs=refs, expression_receipt={'state':'stored','message_id':message_id,
                                                            'origin':'kernel_native_dialogue'})
        if 'evidence' in frame:
            need['answered_signature'] = self.k.meaning.signature(frame)
            need['answered_basis_signature'] = self.k.meaning.answer_signature(frame)
        members = set(need.get('conversation_members',[]))
        for member in state['needs']:
            if member['id'] in members and member.get('conversation_leader') == need['id']:
                member.update(status='satisfied',phase='native_expression_coalesced')
        self.k.db.ensure_session(session)
        now = time.time()
        encoded = json.dumps(metadata,ensure_ascii=False)
        with self.k.db._get_connection() as conn:
            if metadata.get('contact_origin'):
                conn.execute('BEGIN IMMEDIATE')
                if not self._initiative_inputs_clear(conn,session):
                    return None
                if (initiative_selection
                        and self.k.contact.native_recipient(conn,session) != initiative_selection['recipient']):
                    return None
            conn.execute('''INSERT INTO messages
                (message_id, session_id, seq, role, content, timestamp, metadata_json)
                SELECT ?, ?, COALESCE(MAX(seq),0)+1, 'assistant', ?, ?, ? FROM messages WHERE session_id=?''',
                (message_id,session,text,now,encoded,session))
            conn.execute('''INSERT INTO events
                (event_id,owner_id,session_id,source_platform,source_account,source_message_id,timestamp,
                 raw_content,raw_reference_id,version,metadata_json)
                VALUES (?,'default_user',?,'assistant_reply','assistant',?,?,?,?,1,?)''',
                ('evt_'+message_id,session,message_id,now,text,message_id,encoded))
            conn.execute('UPDATE sessions SET updated_at=?,version=version+1 WHERE session_id=?',(now,session))
            if frame['intent'] == 'initiate_contact' or any(m['kind'] == 'question' for m in meanings):
                clock = state.setdefault('dialogue_time', {})
                if not dialogue_time.awaiting(state):
                    peer = turn['speaker_id'] if turn else clock.get('last_contact', {}).get('peer')
                    if initiative_selection:
                        peer = initiative_selection['recipient'][3]
                    kind = 'inquiry' if need.get('origin') == 'kernel_inquiry_gap' else 'question'
                    dialogue_time.begin(clock, message_id, peer, now, kind)
            self.k.save(session,state,'native_expression_stored',{'message_id':message_id,**metadata},connection=conn)
        return {'handled':True,'action':'store_native_expression','source_id':source,'message_id':message_id,'model_calls':0}

    @staticmethod
    def _public_meaning(metadata):
        if 'intent_output' in metadata:
            return json.dumps(metadata['intent_output'], ensure_ascii=False, sort_keys=True)
        parts = set()
        for part in metadata.get('selected_meanings', ()):
            meaning = part.get('meaning_id') or ''
            content = meaning if meaning.startswith('m_') else part.get('text')
            parts.add((part.get('kind'), part.get('source_id'), content))
        return (metadata.get('intent'), metadata.get('stance'), frozenset(metadata.get('evidence_refs', ())),
                frozenset(parts))
