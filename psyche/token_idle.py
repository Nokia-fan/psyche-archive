"""Persistent rolling-token cooldown, independent of model-chosen rest."""
import math


class TokenIdleGuard:
    def __init__(self, ledger, config):
        self.ledger, self.config = ledger, config
        self._state = (0.0, 0.0, 0)
        if ledger.db:
            with ledger.db._get_connection() as conn:
                conn.execute('''CREATE TABLE IF NOT EXISTS token_idle_state (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    started_at REAL NOT NULL, until_at REAL NOT NULL,
                    trigger_tokens INTEGER NOT NULL)''')
                conn.execute('CREATE INDEX IF NOT EXISTS idx_budget_settled_at ON budget_reservations(settled_at)')

    def status(self):
        now = self.ledger.clock()
        window = float(getattr(self.config, 'token_idle_window_sec', 600))
        limit = int(getattr(self.config, 'token_idle_threshold', 300000))
        duration = float(getattr(self.config, 'token_idle_duration_sec', 600))
        enabled = (bool(getattr(self.config, 'enable_token_idle', False)) and
                   all(math.isfinite(v) and v > 0 for v in (window, limit, duration)))
        with self.ledger._lock:
            if self.ledger.db:
                with self.ledger.db._get_connection() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    row = conn.execute('SELECT started_at,until_at,trigger_tokens FROM token_idle_state WHERE singleton=1').fetchone()
                    state = tuple(row) if row else (0.0, 0.0, 0)
                    usage = conn.execute('''SELECT COALESCE(SUM(COALESCE(actual_units,reserved_units)),0),
                        COALESCE(SUM(CASE WHEN usage_known=0 THEN 1 ELSE 0 END),0)
                        FROM budget_reservations WHERE status='settled'
                        AND category IN ('input_tokens','output_tokens') AND settled_at>? AND settled_at<=?''',
                        (now-window, now)).fetchone()
                    updated = self._advance(state, enabled, now, duration, limit, usage[0])
                    if updated != state:
                        conn.execute('INSERT OR REPLACE INTO token_idle_state VALUES (1,?,?,?)', updated)
                    state = updated
            else:
                rows = [r for r in self.ledger._reservations.values() if r.status == 'settled'
                        and r.category in ('input_tokens', 'output_tokens')
                        and r.settled_at is not None and now-window < r.settled_at <= now]
                usage = (sum(r.actual_units if r.actual_units is not None else r.reserved_units for r in rows),
                         sum(r.actual_units is None for r in rows))
                state = self._advance(self._state, enabled, now, duration, limit, usage[0])
                self._state = state
        active = enabled and state[1] > now
        return {'enabled': enabled, 'active': active, 'window_sec': window,
                'threshold_tokens': limit, 'duration_sec': duration,
                'window_tokens': usage[0], 'unknown_usage_rows': usage[1],
                'started_at': state[0] or None, 'until_at': state[1] or None,
                'remaining_sec': max(0, state[1]-now) if active else 0,
                'trigger_tokens': state[2], 'reason': 'rolling_token_limit' if active else None,
                'scope': 'all model input + output; unknown usage uses reserved estimate'}

    @staticmethod
    def _advance(state, enabled, now, duration, limit, tokens):
        if not enabled:
            return (0.0, 0.0, 0)
        if state[1] > now:
            return state
        if tokens >= limit:
            return (now, now+duration, tokens)
        return state
