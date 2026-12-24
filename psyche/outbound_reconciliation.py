"""Read-only platform reconciliation of unknown effects; never resends.

Missing receipts and unsupported adapters terminate in an explicit manual
disposition. A missing platform message is not proof that a send did not occur.
"""
import hashlib
import json
import time


def verifies_message(observed, *, message_id, bot_account, content, target):
    return (observed.get('status') == 'found' and not observed.get('is_mock', True)
        and observed.get('message_type') == 'private'
        and str(observed.get('message_id')) == str(message_id)
        and str(observed.get('sender_id')) == str(bot_account)
        and observed.get('content') == content
        and str(observed.get('target_id')) == str(target))


class OutboundReconciler:
    def __init__(self, db, registry, max_attempts=6):
        self.db, self.registry = db, registry
        self.max_attempts = max_attempts
        with db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS outbound_reconciliation (
                outbound_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL, reason TEXT, evidence_json TEXT,
                updated_at REAL NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS outbound_reconciliation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, outbound_id TEXT NOT NULL,
                origin TEXT NOT NULL, status TEXT NOT NULL, evidence_json TEXT,
                created_at REAL NOT NULL)''')

    def record(self, outbound_id, origin, status, evidence, now=None):
        with self.db._get_connection() as conn:
            conn.execute('''INSERT INTO outbound_reconciliation_events
                (outbound_id, origin, status, evidence_json, created_at) VALUES (?, ?, ?, ?, ?)''',
                (outbound_id, origin, status, json.dumps(evidence, ensure_ascii=False), time.time() if now is None else now))

    def tick(self, now=None, limit=4):
        now = time.time() if now is None else now
        results = []
        with self.db._get_connection() as conn:
            identifiers = [row[0] for row in conn.execute('''SELECT o.outbound_id FROM outbound_messages o
                LEFT JOIN outbound_reconciliation r ON r.outbound_id=o.outbound_id
                WHERE o.status='unknown' AND (r.outbound_id IS NULL OR r.state NOT IN ('manual','verified')
                    OR o.updated_at>r.updated_at OR json_extract(r.evidence_json,'$.platform_id') IS NOT o.platform_id)
                ORDER BY o.created_at DESC LIMIT 100''')]
        for outbound_id in identifiers:
            message = self.db.get_outbound_message(outbound_id)
            if not message or message.status != 'unknown':
                continue
            if len(results) >= limit:
                break
            device = self.registry.get_device(message.channel)
            fingerprint = hashlib.sha256(json.dumps([message.channel, message.contact_id,
                message.content, message.platform_id, message.source_event_id, message.session_id,
                getattr(getattr(device, 'config', None), 'bot_qq', None)], ensure_ascii=False).encode()).hexdigest()
            with self.db._get_connection() as conn:
                conn.execute('''INSERT OR IGNORE INTO outbound_reconciliation
                    (outbound_id, fingerprint, state, next_at, updated_at) VALUES (?, ?, 'pending', ?, ?)''',
                    (message.outbound_id, fingerprint, now, now))
                # New externally supplied receipt is new evidence, not permission to resend.
                conn.execute('''UPDATE outbound_reconciliation SET fingerprint=?, state='pending',
                    attempts=0, next_at=?, updated_at=? WHERE outbound_id=? AND fingerprint != ?''',
                    (fingerprint, now, now, message.outbound_id, fingerprint))
                claimed = conn.execute('''UPDATE outbound_reconciliation SET state='querying',
                    attempts=attempts+1, next_at=?, updated_at=? WHERE outbound_id=?
                    AND state IN ('pending','retry','querying') AND next_at<=?''',
                    (now + 60, now, message.outbound_id, now)).rowcount
                if not claimed:
                    continue
                attempts = conn.execute('SELECT attempts FROM outbound_reconciliation WHERE outbound_id=?',
                    (message.outbound_id,)).fetchone()[0]
            evidence = {'request_fingerprint': fingerprint, 'platform_id': message.platform_id,
                        'attempt': attempts, 'retry_allowed': False}
            state, reason = 'manual', 'missing_platform_id'
            if message.platform_id and callable(getattr(device, 'query_message', None)):
                try:
                    observed = device.query_message(message.platform_id, timeout_sec=3)
                    evidence['observation'] = observed
                    verified = verifies_message(observed, message_id=message.platform_id,
                        bot_account=device.config.bot_qq, content=message.content, target=message.contact_id)
                    if verified:
                        with self.db._get_connection() as conn:
                            changed = conn.execute('''UPDATE outbound_messages SET status='accepted',
                                failure_reason='platform_query_verified', updated_at=?
                                WHERE outbound_id=? AND status='unknown' AND platform_id=? AND content=?
                                    AND contact_id=? AND channel=? AND session_id=? AND source_event_id IS ?''',
                                (now, message.outbound_id, message.platform_id, message.content,
                                 message.contact_id, message.channel, message.session_id, message.source_event_id)).rowcount
                        state, reason = ('verified', 'platform_query_verified') if changed else ('manual', 'outbound_changed_during_query')
                    else:
                        state = 'manual' if attempts >= self.max_attempts or observed.get('status') == 'unsupported' else 'retry'
                        reason = 'platform_evidence_insufficient'
                except Exception as exc:
                    state = 'manual' if attempts >= self.max_attempts else 'retry'
                    reason = 'query_error:' + type(exc).__name__
            elif message.platform_id:
                reason = 'adapter_has_no_query_capability'
            evidence['reason'] = reason
            self.record(message.outbound_id, 'platform_query' if message.platform_id else 'automatic_disposition', state, evidence, now)
            with self.db._get_connection() as conn:
                conn.execute('''UPDATE outbound_reconciliation SET state=?, reason=?, evidence_json=?,
                    next_at=?, updated_at=? WHERE outbound_id=? AND fingerprint=?''',
                    (state, reason, json.dumps(evidence, ensure_ascii=False),
                     now + min(3600, 10 * 2 ** min(attempts, 8)), now, message.outbound_id, fingerprint))
            results.append({'outbound_id': message.outbound_id, 'state': state, 'reason': reason,
                            'retry_allowed': False})
        return results
