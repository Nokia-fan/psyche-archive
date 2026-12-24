"""Persistent provider availability, separate from cognition, rest and token usage."""
import hashlib
import json
import time


class ModelCallControl:
    def __init__(self, db, config):
        self.db, self.config = db, config
        with db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS model_provider_holds (
                route_hash TEXT PRIMARY KEY, http_status INTEGER NOT NULL, created_at REAL NOT NULL)''')

    def _route(self):
        c = self.config
        mode = getattr(c.run_mode, 'value', c.run_mode)
        route = (mode, c.openai_base_url, c.openai_api_key, c.ego_model, c.meta_model) if mode == 'openai' else (
            mode, c.gemini_base_url, c.gemini_api_key, c.gemini_model)
        return hashlib.sha256(json.dumps(route).encode()).hexdigest()

    def status(self):
        if not self.config.remote_calls_enabled:
            return {'enabled': False, 'reason': 'user_paused', 'resume': 'explicit_enable'}
        with self.db._get_connection() as conn:
            row = conn.execute('SELECT http_status,created_at FROM model_provider_holds WHERE route_hash=?',
                               (self._route(),)).fetchone()
        return ({'enabled': False, 'reason': 'provider_http_' + str(row[0]),
                 'since': row[1], 'resume': 'credential_or_route_change_or_explicit_enable'} if row else
                {'enabled': True, 'reason': None})

    def hold_http(self, status):
        # These responses require account, credential or permission repair, not
        # another identical request. Timeouts/429/5xx retain transport recovery.
        if status in (401, 402, 403):
            with self.db._get_connection() as conn:
                conn.execute('INSERT OR IGNORE INTO model_provider_holds VALUES (?,?,?)',
                             (self._route(), status, time.time()))

    def resume(self):
        with self.db._get_connection() as conn:
            conn.execute('DELETE FROM model_provider_holds WHERE route_hash=?', (self._route(),))
            conn.execute("""UPDATE deliberation_tasks SET status='ready',stop_reason=NULL,
                claimed_by=NULL,claim_expires_at=NULL,version=version+1,updated_at=?
                WHERE status IN ('paused_error','paused_budget')
                AND (stop_reason LIKE '%model_calls_paused:%' OR stop_reason LIKE '%http_401%'
                     OR stop_reason LIKE '%http_402%' OR stop_reason LIKE '%http_403%')""", (time.time(),))
