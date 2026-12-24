"""Shared persistent concerns inside the existing cognitive session.

Bounded deliberation tasks execute portions of this state; a task or a wait is
not the lifetime of the session. Interpretations remain model assessments with
versioned source references, not verified events or measured emotions.
"""
import hashlib
import json
import math
import time


class CognitiveState:
    NEVER = 253402300799.0

    def __init__(self, db):
        self.db = db
        with db._get_connection() as conn:
            columns = {r[1] for r in conn.execute('PRAGMA table_info(cognitive_sessions)')}
            for name, declaration in [('concerns_json', "TEXT NOT NULL DEFAULT '[]'"),
                                      ('focus_concern_id', "TEXT NOT NULL DEFAULT ''"),
                                      ('state_version', 'INTEGER NOT NULL DEFAULT 0')]:
                if name not in columns:
                    conn.execute(f'ALTER TABLE cognitive_sessions ADD COLUMN {name} {declaration}')
            conn.execute('''CREATE TABLE IF NOT EXISTS cognitive_state_revisions (
                session_id TEXT NOT NULL, version INTEGER NOT NULL, source_json TEXT NOT NULL,
                state_json TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(session_id,version))''')

    def read(self, session):
        with self.db._get_connection() as conn:
            row = conn.execute('SELECT * FROM cognitive_sessions WHERE session_id=?', (session,)).fetchone()
        if not row:
            return {'concerns': [], 'focus_id': '', 'version': 0}
        return {'concerns': json.loads(row['concerns_json']), 'focus_id': row['focus_concern_id'],
                'version': row['state_version']}

    @staticmethod
    def _id(session, question):
        return 'concern_' + hashlib.sha256((session+'\0'+question).encode()).hexdigest()[:20]

    def _save(self, session, state, source, now):
        encoded = json.dumps(state['concerns'], ensure_ascii=False)
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            updated = conn.execute('''UPDATE cognitive_sessions SET concerns_json=?,focus_concern_id=?,
                state_version=state_version+1 WHERE session_id=? AND state_version=?''',
                (encoded, state['focus_id'], session, state['version'])).rowcount
            if not updated:
                raise RuntimeError('cognitive_state_version_conflict')
            conn.execute('INSERT INTO cognitive_state_revisions VALUES (?,?,?,?,?)',
                (session, state['version']+1,json.dumps(source,ensure_ascii=False),encoded,now))
        state['version'] += 1

    def ensure(self, row, now):
        """Migrate an existing trajectory as a trajectory, not as a new promise."""
        state = self.read(row['session_id'])
        if not state['concerns']:
            question = row['next_question'] or '结合经历与现实，选择值得继续理解和实践的问题。'
            concern = {'id': self._id(row['session_id'],question), 'question': question,
                'understanding': row['last_judgment'], 'status': 'active',
                'next_step': question, 'review_at': row['resume_at'], 'wait_for': '',
                'wish': '', 'internal_demands': '', 'reality': '', 'investment_reason': '',
                'source_kind': 'existing_trajectory_not_verified_fact',
                'source_refs': [], 'task_id': row['active_task_id'], 'last_focused_at': 0}
            state['concerns'].append(concern)
            state['focus_id'] = concern['id']
            self._save(row['session_id'],state,{'kind':'trajectory_migration','task_id':row['active_task_id']},now)
        return state

    def select(self, row, now, external=False):
        state = self.ensure(row,now)
        eligible = [c for c in state['concerns'] if c['status'] in ('active','waiting')
                    and c['review_at'] <= now]
        if external:
            # A real input first joins the existing foreground. Its meaning is
            # interpreted in the next turn, not guessed from a keyword here.
            current = next((c for c in state['concerns'] if c['id']==state['focus_id']),None)
            if current and current['status'] in ('active','waiting'):
                return current
        return min(eligible,key=lambda c:(c.get('last_focused_at',0),c['id'])) if eligible else None

    def bind(self, session, concern_id, task_id, now):
        state = self.read(session)
        for concern in state['concerns']:
            if concern['id'] == concern_id:
                concern.update(task_id=task_id,last_focused_at=now)
        state['focus_id'] = concern_id
        self._save(session,state,{'kind':'focus_selection','task_id':task_id,'concern_id':concern_id},now)

    def accept_input(self, session, event_id):
        state = self.read(session)
        if not state['concerns']:
            return
        changed = False
        for concern in state['concerns']:
            # Waiting for input can become relevant again. This does not claim
            # that the input confirmed an expectation or resolved a concern.
            if concern['status'] not in ('resolved','paused') and (
                    concern['id'] == state['focus_id'] or concern.get('wait_for') == 'external_input'):
                refs = concern.setdefault('source_refs',[])
                ref = {'kind':'uninterpreted_input','event_id':event_id}
                if ref not in refs:
                    refs.append(ref)
                    concern.update(status='active',review_at=0)
                    changed = True
        if not any(c['status'] in ('active','waiting') for c in state['concerns']):
            question='理解新输入，并判断它如何影响已有认识与关系。'
            cid=self._id(session,event_id)
            state['concerns'].append({'id':cid,'question':question,'understanding':'','next_step':question,
                'wish':'','internal_demands':'','reality':'','investment_reason':'',
                'status':'active','review_at':0,'wait_for':'','task_id':None,'last_focused_at':0,
                'source_kind':'uninterpreted_input','source_refs':[{'kind':'uninterpreted_input','event_id':event_id}]})
            state['focus_id']=cid
            changed=True
        if changed:
            self._save(session,state,{'kind':'external_input','event_id':event_id},time.time())

    def context(self, session):
        from psyche.cognitive_context import excerpt, select_records
        state=self.read(session)
        current=next((c for c in state['concerns'] if c['id']==state['focus_id']),None)
        focus=({key:excerpt(current.get(key,''),350) for key in (
            'id','question','understanding','next_step','wish','internal_demands','reality','investment_reason',
            'status','wait_for','source_kind')} if current else None)
        if focus:
            focus['source_refs']=current.get('source_refs',[])[-4:]
            focus['last_revision_source']=current.get('last_revision_source')
        index=[{'id':c['id'],'question':excerpt(c['question'],100),'status':c['status'],
                'review_at':c['review_at'],'wait_for':c['wait_for']} for c in state['concerns']
               if c['status'] in ('active','waiting') and c['id']!=state['focus_id']]
        return {'version':state['version'],'focus_id':state['focus_id'],'focus':focus,
                'other_concerns':select_records(index,'',max_items=12,max_bytes=3500),
                'total_concerns':len(state['concerns']),
                'verification':'interpretations and motivations; raw events and receipts remain separate',
                'full_access':'action=recall with a concern ID or its question'}

    def recall(self, session, query):
        from psyche.cognitive_context import select_records
        concerns=self.read(session)['concerns']
        exact=[c for c in concerns if c['id']==query]
        selected=exact or select_records(concerns,query,max_items=6,max_bytes=18000,recent_fallback=False)
        return [{'mem_id':c['id'],'raw_reference_id':c['id'],'raw_status':'available',
                 'summary':c['understanding'],'raw_content':json.dumps(c,ensure_ascii=False),
                 'source_kind':c.get('source_kind','model_interpretation_not_verified_fact')} for c in selected]

    @staticmethod
    def _delay(value, default):
        try:
            value = float(value)
            return value if math.isfinite(value) and value >= 0 else default
        except (ValueError,TypeError):
            return default

    def commit(self, task, decision, delay):
        now = time.time()
        state = self.read(task.session_id)
        if not state['concerns']:
            return None
        current = next((c for c in state['concerns'] if c.get('task_id')==task.task_id),None)
        if not current:
            return None
        source = {'kind':'committed_interpretation','task_id':task.task_id,'task_version':task.version,
                  'evidence_refs':list(task.evidence_refs),
                  'result_refs':[{'task_id':task.task_id,'audit_index':i} for i,entry in enumerate(task.audit_reasons)
                                 if entry.get('action') in ('request_tool','terminal_shell','recall','inspect')][-4:]}
        with self.db._get_connection() as conn:
            source['input_refs']=[r[0] for r in conn.execute(
                'SELECT event_id FROM cognitive_stimuli WHERE task_id=? AND session_id=?',
                (task.task_id,task.session_id))]
        current['understanding'] = str(decision.get('judgment') or current['understanding'])
        current['next_step'] = str(decision.get('next_question') or task.next_step or current['next_step'])
        current['source_kind'] = 'model_interpretation_not_verified_fact'
        if decision.get('action') in ('wait','finish','request_rest'):
            current.update(status='waiting',review_at=now+delay,wait_for='time')
        else:
            current.update(status='active',review_at=0,wait_for='')
        proposals = decision.get('concern_updates',[])
        for proposal in proposals if isinstance(proposals,list) else []:
            if not isinstance(proposal,dict):
                continue
            existing = next((c for c in state['concerns'] if c['id']==proposal.get('id')),None)
            question = proposal.get('question')
            if existing is None:
                if not isinstance(question,str) or not question.strip():
                    continue
                cid = self._id(task.session_id,question.strip())
                existing = next((c for c in state['concerns'] if c['id']==cid),None)
                if existing is None:
                    existing = {'id':cid,'question':question.strip(),'understanding':'','next_step':question.strip(),
                        'status':'active','review_at':0,'wait_for':'','task_id':None,'last_focused_at':0,
                        'wish':'','internal_demands':'','reality':'','investment_reason':'','source_refs':[]}
                    state['concerns'].append(existing)
            for field in ('question','understanding','next_step','wish','internal_demands','reality','investment_reason'):
                if isinstance(proposal.get(field),str):
                    existing[field] = proposal[field]
            if proposal.get('status') in ('active','waiting','resolved','paused'):
                existing['status'] = proposal['status']
            if existing['status'] in ('resolved','paused'):
                existing['review_at'] = self.NEVER
            elif existing['status'] == 'waiting':
                external = proposal.get('wait_for') == 'external_input'
                existing['wait_for'] = 'external_input' if external else 'time'
                existing['review_at'] = self.NEVER if external else now+self._delay(proposal.get('review_after_sec'),delay)
            else:
                existing.update(review_at=0,wait_for='')
            existing['source_kind'] = 'model_interpretation_not_verified_fact'
            existing['last_revision_source'] = source
        current['last_revision_source'] = source
        self._save(task.session_id,state,source,now)
        times = [c['review_at'] for c in state['concerns'] if c['status'] in ('active','waiting')]
        return min(times) if times else self.NEVER
