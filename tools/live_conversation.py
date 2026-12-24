"""Local interface to a resident conversation kernel. Reads never step cognition."""
import json
import sqlite3
import subprocess
import sys
import time

from psyche.conversation_kernel import ConversationError
from psyche.conversation_runtime import ConversationMailbox
from psyche import kernel_preferences, object_preference
from psyche.situation_engine import AffectState
from psyche.subject_dynamics import mood_channels, subject_mood, target_appraisal
from psyche import subject_works
from psyche.id_engine import IdEngine
from models.schemas import DriveVector
from tools.calibration_session import CalibrationSession
from tools.kernel_function_monitor import KernelFunctionMonitorReader, _safe_material


class LiveConversation:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.mail = ConversationMailbox(self.root/'instance/db/psyche_history.db')
        if not self._online():
            with (self.root/'kernel-host.log').open('ab') as log:
                process = subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-m','tools.conversation_kernel_host',
                    '--root',str(self.root)],stdin=subprocess.DEVNULL,stdout=log,stderr=log,close_fds=True,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            deadline=time.monotonic()+45
            while not self._online():
                if time.monotonic()>=deadline or process.poll() is not None:
                    raise RuntimeError('无法连接内核，详情见 '+str(self.root/'kernel-host.log'))
                time.sleep(.15)
        self.monitor=KernelFunctionMonitorReader(self.root/'function-monitor.sqlite')

    def _online(self):
        if not self.mail.path.is_file():
            return False
        try:
            with self.mail.connection() as c:
                row=c.execute('SELECT heartbeat FROM conversation_service WHERE id=1').fetchone()
            return bool(row and time.time()-row[0]<9)
        except sqlite3.Error:
            return False

    def receive(self,text,source,*,retry=False):
        return self.mail.receive(text,source,retry=retry)

    def receive_subject(self, payload, source, *, retry=False):
        return self.mail.receive_subject(payload, source, retry=retry)

    def revision(self):
        return self.mail.revision()+('' if self._online() else '-offline')

    def supervision(self):
        """Read current operating values without settling or advancing the subject."""
        with self.mail.connection() as c:
            c.execute('BEGIN')
            service = c.execute('SELECT session,heartbeat FROM conversation_service WHERE id=1').fetchone()
            session = service['session']
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

            def saved(table, column='state_json', session_field='session'):
                if table not in tables:
                    return {}
                row = c.execute(f'SELECT {column} FROM {table} WHERE {session_field}=?', (session,)).fetchone()
                return json.loads(row[0]) if row else {}

            drives = saved('subject_drive_state')
            core = saved('cognitive_sessions', 'kernel_json', 'session_id')
            structured = saved('resident_subject_cognition')
            affect_row = (c.execute('SELECT * FROM affect_state_records WHERE id=1').fetchone()
                          if 'affect_state_records' in tables else None)
            affect_event = (c.execute("""SELECT event_type,delta_v,delta_a,delta_c,created_at
                FROM affect_event_ledger WHERE status='active' ORDER BY created_at DESC,rowid DESC LIMIT 1""").fetchone()
                if 'affect_event_ledger' in tables else None)
            now = time.time()
        affect = None
        if affect_row:
            values = dict(affect_row)
            mood = AffectState.from_dict(values).decayed(now)
            affect = mood.to_dict()
            affect['summary'] = mood.operational_mood()
            affect['last_updated_at'] = values['last_updated_at']
            if affect_event:
                affect['latest_event'] = dict(affect_event)
        if structured:
            approach, avoidance = mood_channels(structured, now)
            affect = {**(affect or {}), 'structured_mood': subject_mood(structured, now),
                      'structured_approach': approach, 'structured_avoidance': avoidance,
                      'selection_mood': subject_mood(structured, now, (affect or {}).get('valence', 0.))}
        preferences = [dict(label=row['label'], value=row['weight'],
                            kind='learned' if row['source'] == 'subject_revision' else 'baseline')
                       for row in kernel_preferences.tendencies(core).values()]
        entities = core.get('entities', {})
        object_labels = {entity.get('preference_object'): entity.get('name')
                         for entity in entities.values() if entity.get('preference_object') and entity.get('name')}
        for node in sorted(object_preference.recorded_objects(core)):
            account = object_preference.appraise(core, node)
            if account['known']:
                label = object_labels.get(node) or entities.get(node, {}).get('name') or '无名对象'
                preferences.append(dict(label=label, value=account['value'], kind='object',
                                        direct=account['direct'], indirect=account['indirect']))
        memory = structured.get('scopes', {}).get('conversation')
        if memory:
            for node in memory['preferences']:
                labels = memory['objects'].get(node, {}).get('labels', [])
                approach, avoidance = target_appraisal(memory, node, now)
                preferences.append(dict(label=labels[0] if labels else '无名对象', object_id=node,
                                        value=approach - avoidance, kind='structured',
                                        approach=approach, avoidance=avoidance))
        return dict(online=0 <= now-service['heartbeat'] < 9, sampled_at=now,
                    drives=drives.get('drives'), base_drives=drives.get('base_drives'),
                    weighted_activation=IdEngine.drive_activation(DriveVector(**drives['drives'])) if drives.get('drives') else None,
                    total_tension=drives.get('total_tension'), drive_updated_at=drives.get('last_update_ts'),
                    affect=affect, preferences=preferences)

    def works(self, identifier=None):
        with self.mail.connection() as c:
            session = c.execute('SELECT session FROM conversation_service WHERE id=1').fetchone()['session']
            if identifier is not None:
                return subject_works.lookup(c, session, identifier)
            return {'works': subject_works.recent(c, session)}

    def activity_history(self, before=None):
        """Read earlier saved activities independently of the rolling function trace."""
        with self.mail.connection() as c:
            rows = c.execute("""SELECT rowid, id, created_at, kind, detail_json
                FROM kernel_transitions WHERE session_id=(SELECT session FROM conversation_service WHERE id=1)
                AND kind IN ('private_study_advanced','quiet_memory_shifted')
                AND rowid < ? ORDER BY rowid DESC LIMIT 16""",
                (before if before is not None else 2**63-1,)).fetchall()
        entries = []
        for row in rows[:15]:
            d = json.loads(row['detail_json'])
            focus = d.get('focus') or {}
            refs = [d.get('source'), *(d.get('sources') or ()), *(focus.get('sources') or ())]
            review = focus.get('private_review') or {}
            entry = dict(id=row['id'], timestamp=row['created_at'], kind=d.get('kind',row['kind']),
                summary=_safe_material(d.get('text'))[:800], conclusion=_safe_material(review.get('conclusion'))[:300],
                assessment=review.get('status'), sources=list(dict.fromkeys(r[:160] for r in refs if _safe_material(r)))[:8])
            if d.get('kind')=='test_reading' and 'answer' in d and type(d.get('correct')) is bool:
                entry.update(answer=_safe_material(d['answer'])[:300], expected=_safe_material(d.get('expected'))[:300],
                             outcome='matched' if d['correct'] else 'no_recall' if d['answer'] is None else 'mismatch')
            entries.append(entry)
        return dict(entries=entries, before=rows[14]['rowid'] if len(rows)>15 else None)

    def snapshot(self,order):
        with self.mail.connection() as c:
            c.execute('BEGIN')
            revision=str(c.execute('SELECT version FROM conversation_clock WHERE id=1').fetchone()[0])
            service=c.execute('SELECT session,heartbeat FROM conversation_service WHERE id=1').fetchone()
            session=service['session']
            turns=c.execute("""SELECT m.*,t.raw FROM conversation_mail m LEFT JOIN calibration_turns t
                    ON t.source=m.source ORDER BY m.seq""").fetchall()
            messages=c.execute("""SELECT message_id,content,timestamp,metadata_json FROM messages
                    WHERE session_id=? AND role='assistant' ORDER BY seq,rowid""",(session,)).fetchall()
            graphs={}
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='information_intake_v1'").fetchone():
                for s,m,g,w,p in c.execute("""SELECT source_id,material,graph_json,world,speaker FROM information_intake_v1
                        WHERE session_id=? AND graph_json IS NOT NULL""",(session,)):
                    graphs[s]=dict(material=m,graph=json.loads(g),world=w,speaker=p)
        events=[]
        by_source={}
        source_for_message={}
        views=[]
        for row in turns:
            raw=json.loads(row['raw']) if row['raw'] else {}
            for selected in raw.get('selected_expressions',[]):
                source_for_message[selected['message_id']]=row['source']
            if raw:
                turn=CalibrationSession._render(raw,order,graphs)
                turn['lines']=[line for line in turn['lines'] if line['kind']!='runtime']
            else:
                packet=json.loads(row['packet']) if row['packet'] else {}
                turn=dict(id=row['source'],text=row['material'],raw={},lines=[],saved=True,order=order,
                          input_mode=packet.get('input_mode','live_llm'))
                if turn['input_mode']=='local_identity_correction':
                    turn['raw']['input_model_calls']=packet['input_model_calls']
                if turn['input_mode'] == 'subject_structured':
                    turn['raw']['input_model_calls'] = 0
                    event = packet.get('event', {})
                    if event.get('scope', '').startswith('scenario:'):
                        turn['text'] = '情景推演'
                        turn['raw']['scenario_input'] = event
                    else:
                        turn['text'] = '结构化经历'
            turn.update(status=row['status'],error=row['error'],created_at=row['received'],
                        retryable=bool(row['retry_stage']) and turn['input_mode'] != 'subject_structured')
            if row['social']:
                turn['raw']['social_input_packet']=json.loads(row['social'])
            views.append(turn)
        for msg in messages:
            meta=json.loads(msg['metadata_json'] or '{}')
            mid=msg['message_id']
            source=meta.get('source_id') or source_for_message.get(mid)
            e=dict(id=mid,text=msg['content'],source_id=source,created_at=msg['timestamp'],metadata=meta)
            if 'intent_output' in meta:
                e['intent_output'] = meta['intent_output']
            elif meta.get('expression_origin') == 'resident_work_receipt' and isinstance(meta.get('inventory'), dict):
                e['work_receipt'] = meta['inventory']
            events.append(e)
            by_source.setdefault(source,[]).append(e)
        for turn in views:
            late=[e for e in by_source.get(turn['id'],[]) if e['metadata'].get('expression_origin')
                  in ('kernel_native_dialogue', 'subject_dynamics')]
            if late:
                turn['raw']['subsequent_expressions']=late
                turn['lines'].extend(dict(kind='expression',status='selected_and_recorded',text=e.get('intent_output', e['text']),
                                          message_id=e['id'],metadata=e['metadata']) for e in late)
        online=time.time()-service['heartbeat']<9
        return dict(turns=views,events=events,revision=revision if online else revision+'-offline',online=online)
