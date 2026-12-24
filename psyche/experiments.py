"""Host-pinned experiments: proposing, executing and verifying are separate facts."""
import csv
import hashlib
import io
import json
from pathlib import Path
import time
import uuid


class ExperimentService:
    MAX_BYTES = 1024 * 1024

    def __init__(self, orchestrator):
        self.orch = orchestrator
        self.db = orchestrator.db
        with self.db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS runtime_experiments (
                experiment_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,task_id TEXT NOT NULL,
                motivation_id TEXT,source_event_id TEXT,input_path TEXT NOT NULL,
                output_path TEXT NOT NULL,script_path TEXT NOT NULL,predicate TEXT NOT NULL,
                source_bytes BLOB NOT NULL,source_sha256 TEXT NOT NULL,state TEXT NOT NULL,
                execution_id TEXT,output_sha256 TEXT,reason TEXT,created_at REAL NOT NULL,updated_at REAL NOT NULL)''')

    def path(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Nonempty workspace path required')
        workspace = Path(self.orch.tools.workspace_root).resolve()
        path = Path(value)
        path = (path if path.is_absolute() else workspace / path).resolve()
        if path == workspace or not path.is_relative_to(workspace):
            raise PermissionError('Experiment path outside workspace')
        return path

    def read(self, path):
        with path.open('rb') as stream:
            data = stream.read(self.MAX_BYTES + 1)
        if len(data) > self.MAX_BYTES:
            raise ValueError('Experiment input/output exceeds one MiB')
        return data

    def propose(self, params, context):
        session, task = context.get('session_id'), context.get('task_id')
        if not session or not task:
            raise PermissionError('Host-bound task and session required')
        predicate = params.get('predicate')
        if predicate not in ('csv_roundtrip', 'byte_copy'):
            raise ValueError('Supported predicates: csv_roundtrip, byte_copy')
        source, output, script = (self.path(params.get(key)) for key in ('input_path', 'output_path', 'script_path'))
        if output.exists() or output == source or script in (source, output) or script.suffix.lower() != '.py':
            raise ValueError('Fresh distinct output and a Python script path are required')
        data = self.read(source)
        script_content = params.get('script_content')
        if script_content is not None and (not isinstance(script_content, str)
                or len(script_content.encode('utf-8')) > self.MAX_BYTES or script.exists()):
            raise ValueError('Optional model-authored script must be bounded and use a fresh path')
        if predicate == 'csv_roundtrip':
            list(csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True))
        digest = hashlib.sha256(data).hexdigest()
        exp_id = 'experiment_' + uuid.uuid4().hex
        now = time.time()
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            previous = conn.execute('''SELECT experiment_id FROM runtime_experiments
                WHERE session_id=? AND task_id=? AND input_path=? AND output_path=?
                    AND script_path=? AND predicate=? AND source_sha256=?''',
                (session, task, str(source), str(output), str(script), predicate, digest)).fetchone()
            if previous:
                return {'experiment_id': previous[0], 'state': 'existing_proposal'}
            candidate = conn.execute('''SELECT e.event_key,e.payload_json FROM runtime_experience_candidates c
                JOIN runtime_experience_events e ON e.seq=c.event_seq
                WHERE c.deliberation_id=? AND e.session_id=? AND c.state IN ('scheduled','waiting_error') ''', (task, session)).fetchone()
            motivation_id = source_event = None
            if candidate:
                payload = json.loads(candidate['payload_json'])
                if payload.get('kind') == 'knowledge_gap':
                    motivation_id = 'gap_' + candidate['event_key']
                    source_event = payload['source_event_id']
                    conn.execute('''UPDATE motivation_episodes SET expected_outcome_json=?,version=version+1,updated_at=?
                        WHERE motivation_id=? AND state IN ('active','held')''',
                        (json.dumps({'predicate_type': 'verified_experiment', 'experiment_id': exp_id}), now, motivation_id))
            conn.execute('''INSERT INTO runtime_experiments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (exp_id, session, task, motivation_id, source_event, str(source), str(output), str(script),
                 predicate, data, digest, 'proposed', None, None, None, now, now))
            if script_content is not None:
                # This is the model's proposed code, never a tester template.
                # Exclusive creation preserves unknown/partial failures for
                # inspection instead of overwriting another action's output.
                with script.open('x', encoding='utf-8') as target:
                    target.write(script_content)
        return {'experiment_id': exp_id, 'state': 'proposed', 'predicate': predicate,
                'source_sha256': digest, 'verified': False,
                'script_path': str(script), 'input_path': str(source), 'output_path': str(output)}

    def prepare_execution(self, context, action_id, script_path):
        """An output written by an earlier tool must not count as script output."""
        if not context.get('session_id') or not context.get('task_id'):
            return
        script = self.path(script_path)
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rows = conn.execute('''SELECT * FROM runtime_experiments WHERE session_id=? AND task_id=?
                AND state='proposed' AND script_path=?''',
                (context['session_id'], context['task_id'], str(script))).fetchall()
            for row in rows:
                fresh = not self.path(row['output_path']).exists()
                conn.execute('''UPDATE runtime_experiments SET state=?,execution_id=?,reason=?,updated_at=?
                    WHERE experiment_id=? AND state='proposed' ''',
                    ('armed' if fresh else 'unknown', action_id,
                     None if fresh else 'output_existed_before_execution', time.time(), row['experiment_id']))

    def capture_execution(self, context, action_id, receipt):
        """Called immediately by the host after python.run, before another model action."""
        if not context.get('session_id') or not context.get('task_id'):
            return
        with self.db._get_connection() as conn:
            rows = conn.execute('''SELECT * FROM runtime_experiments WHERE session_id=? AND task_id=?
                AND state='armed' AND execution_id=? ''', (context['session_id'], context['task_id'], action_id)).fetchall()
            for row in rows:
                if receipt.get('source_script') != row['script_path']:
                    continue
                verified_run = (receipt.get('status') == 'success' and receipt.get('exit_code') == 0
                    and receipt.get('token_verified_by_host') is True
                    and receipt.get('active_processes_after_cleanup') == 0)
                state, digest, reason = 'unknown', None, 'execution_not_verified'
                try:
                    source = self.read(self.path(row['input_path']))
                    output = self.read(self.path(row['output_path']))
                    if verified_run and hashlib.sha256(source).hexdigest() == row['source_sha256']:
                        state, digest, reason = 'executed', hashlib.sha256(output).hexdigest(), None
                except (OSError, ValueError):
                    reason = 'output_missing_or_source_changed'
                conn.execute('''UPDATE runtime_experiments SET state=?,execution_id=?,output_sha256=?,reason=?,updated_at=?
                    WHERE experiment_id=? AND state='armed' AND execution_id=? ''',
                    (state, action_id, digest, reason, time.time(), row['experiment_id'], action_id))

    def verify(self, params, context):
        # A prior verification may have committed immediately before a crash
        # interrupted outcome attachment. Reusing its historical proof must
        # repair that durable projection without executing the script again.
        with self.db._get_connection() as conn:
            previous = conn.execute('''SELECT * FROM runtime_experiments WHERE experiment_id=?
                AND session_id=? AND task_id=?''', (params.get('experiment_id'),
                context.get('session_id'), context.get('task_id'))).fetchone()
        if previous and previous['state'] == 'verified':
            return {'experiment_id': previous['experiment_id'], 'state': 'verified',
                    'verified': True, 'reused': True,
                    'motivation_outcome': self._attach_verified_outcome(previous)}
        with self.db._get_connection() as conn:
            row = conn.execute('''SELECT * FROM runtime_experiments WHERE experiment_id=?
                AND session_id=? AND task_id=?''', (params.get('experiment_id'),
                context.get('session_id'), context.get('task_id'))).fetchone()
            if not row:
                raise PermissionError('Experiment missing or outside current task')
            if row['state'] == 'verified':
                # A concurrent verifier committed first. The normal runtime
                # reconciliation repairs its projection after this read ends.
                return {'experiment_id': row['experiment_id'], 'state': 'verified', 'verified': True, 'reused': True}
            if row['state'] != 'executed':
                return {'experiment_id': row['experiment_id'], 'state': row['state'], 'verified': False}
            state, reason = 'refuted', 'independent_predicate_mismatch'
            try:
                source = self.read(self.path(row['input_path']))
                actual = self.read(self.path(row['output_path']))
                unchanged = (hashlib.sha256(source).hexdigest() == row['source_sha256']
                             and hashlib.sha256(actual).hexdigest() == row['output_sha256'])
                expected = row['source_bytes']
                if row['predicate'] == 'csv_roundtrip':
                    decode = lambda value: list(csv.reader(io.StringIO(value.decode('utf-8-sig'), newline=''), strict=True))
                    matched = decode(actual) == decode(expected)
                else:
                    matched = actual == expected
                if unchanged and matched:
                    state, reason = 'verified', 'host_independent_predicate_match'
                elif not unchanged:
                    reason = 'source_or_output_changed_after_execution'
            except (OSError, ValueError, csv.Error):
                reason = 'artifact_unreadable_or_invalid'
            changed = conn.execute("UPDATE runtime_experiments SET state=?,reason=?,updated_at=? WHERE experiment_id=? AND state='executed'",
                (state, reason, time.time(), row['experiment_id'])).rowcount
            if not changed:
                return {'experiment_id': row['experiment_id'], 'state': 'stale', 'verified': False}
            if state == 'verified':
                content = json.dumps({'predicate': row['predicate'], 'verified': True,
                    'scope': 'this pinned input and this captured execution only; not a universal rule',
                    'source_sha256': row['source_sha256'], 'output_sha256': row['output_sha256'],
                    'execution_id': row['execution_id']}, ensure_ascii=False)
                conn.execute('''INSERT OR IGNORE INTO evidences
                    (evidence_id,session_id,round_number,source,content,verified,timestamp,metadata_json)
                    VALUES (?,?,0,'tool_result',?,1,?,?)''',
                    (row['experiment_id'], row['session_id'], content, time.time(),
                     json.dumps({'session_id': row['session_id'], 'origin_kind': 'real_tool',
                         'source_event_id': row['source_event_id'], 'experiment_id': row['experiment_id']})))
        outcome = self._attach_verified_outcome(row) if state == 'verified' else None
        return {'experiment_id': row['experiment_id'], 'state': state, 'verified': state == 'verified',
                'reason': reason, 'execution_id': row['execution_id'], 'motivation_outcome': outcome}

    def _attach_verified_outcome(self, row):
        if not row['motivation_id']:
            return None
        from psyche.experience_service import ExperienceService
        mot = self.db.get_motivation_episode(row['motivation_id'])
        if mot:
            # attach_outcome rechecks the authoritative experiment and current
            # expectation inside its write transaction, including deletion races.
            return ExperienceService(self.db).attach_outcome(
                mot.motivation_id, [row['experiment_id']], mot.version)
        return None

    def reconcile_outcomes(self, limit=64):
        """Repair interrupted projections from proof; never run a tool/model."""
        with self.db._get_connection() as conn:
            rows = conn.execute('''SELECT e.* FROM runtime_experiments e
                JOIN motivation_episodes m ON m.motivation_id=e.motivation_id
                WHERE e.state='verified' AND m.state IN ('active','held')
                    AND json_extract(m.expected_outcome_json,'$.predicate_type')='verified_experiment'
                    AND json_extract(m.expected_outcome_json,'$.experiment_id')=e.experiment_id
                ORDER BY e.updated_at,e.experiment_id LIMIT ?''',
                (max(1, min(128, int(limit))),)).fetchall()
        return [self._attach_verified_outcome(row) for row in rows]
