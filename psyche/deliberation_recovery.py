"""Bounded persistent retries for model transport failures, never tool replay."""
import time


class DeliberationRecovery:
    DELAYS = (30, 120, 300)
    TRANSIENT = ('TimeoutError', 'URLError', 'ConnectionError', 'ConnectionResetError',
                 'http_408', 'http_425', 'http_429', 'http_500', 'http_502', 'http_503', 'http_504')

    def __init__(self, db, ledger, clock=None):
        self.db, self.ledger, self.clock = db, ledger, clock or time.time
        with db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS deliberation_error_waits (
                task_id TEXT PRIMARY KEY,error_count INTEGER NOT NULL,
                failed_version INTEGER NOT NULL,retry_after REAL,reason TEXT NOT NULL)''')

    def wake_due(self):
        now, count = self.clock(), 0
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rows = conn.execute("SELECT task_id,version,stop_reason,updated_at,dedup_key FROM deliberation_tasks WHERE status='paused_error' LIMIT 100").fetchall()
            for row in rows:
                reason = row['stop_reason'] or ''
                continuous = (row['dedup_key'] or '').startswith('continuity:')
                if any(code in reason for code in ('http_401','http_402','http_403','model_calls_paused:')):
                    continue
                if not continuous and not any(marker in reason for marker in self.TRANSIENT):
                    continue
                saved = conn.execute('SELECT * FROM deliberation_error_waits WHERE task_id=?', (row['task_id'],)).fetchone()
                if not saved or saved['failed_version'] != row['version']:
                    errors = (saved['error_count'] if saved else 0) + 1
                    retry = (row['updated_at'] + min(30, 2*errors) if continuous else
                             row['updated_at'] + self.DELAYS[errors - 1] if errors <= len(self.DELAYS) else None)
                    conn.execute('INSERT OR REPLACE INTO deliberation_error_waits VALUES (?,?,?,?,?)',
                                 (row['task_id'], errors, row['version'], retry, reason))
                else:
                    retry = saved['retry_after']
                if retry is None or retry > now:
                    continue
                # Keep original usage, task identity, evidence and receipts.
                # The next ordinary turn checks the same remaining budgets.
                count += conn.execute("""UPDATE deliberation_tasks SET status='ready',stop_reason=NULL,
                    claimed_by=NULL,claim_expires_at=NULL,version=version+1,updated_at=?
                    WHERE task_id=? AND version=? AND status='paused_error'""",
                    (now, row['task_id'], row['version'])).rowcount
        return count
