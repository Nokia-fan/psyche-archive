"""Persistent, bounded QQ ingestion; model and platform I/O happen after ACK."""
import hashlib
import json
import os
import threading
import time
import uuid

from models.schemas import InboundEventRecord


def _process_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return True  # Unknown ownership is not permission to replay.
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # Invalid PID only; access denied stays alive.
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class DurableQQInbox:
    def __init__(self, gateway):
        self.gateway, self.db = gateway, gateway.db
        self.owner = uuid.uuid4().hex
        self.running = False
        self.thread = None
        self.wake = threading.Event()
        with self.db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS qq_inbox_jobs (
                event_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
                state TEXT NOT NULL, owner TEXT, owner_pid INTEGER,
                attempts INTEGER NOT NULL DEFAULT 0, result_json TEXT,
                error_type TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)''')
        from psyche.qq_history import QQHistoryReconciler
        self.history = QQHistoryReconciler(self)

    def accept(self, payload):
        device = self.gateway.device_registry.get_device('qq')
        if not device or not isinstance(payload, dict):
            return {'status': 'ignored'}
        config = device.config
        sender, bot, message_id = (str(payload.get(key, '')) for key in ('user_id', 'self_id', 'message_id'))
        if (payload.get('post_type') != 'message' or payload.get('message_type') != 'private'
                or bot != str(config.bot_qq) or not sender or sender == bot
                or not message_id or not device.is_user_allowed(sender)
                or not self.gateway.is_user_allowed(sender, channel='qq')):
            return {'status': 'ignored'}
        from psyche.channel_material import message_text
        content = message_text(payload)
        if isinstance(content, list):
            content = ''.join(part.get('data', {}).get('text', '') for part in content
                              if isinstance(part, dict) and part.get('type') == 'text')
        if not isinstance(content, str):
            return {'status': 'rejected', 'reason': 'invalid_message'}
        event_id = 'qq_inbox_' + hashlib.sha256(json.dumps([bot, message_id]).encode()).hexdigest()
        now = time.time()
        event = InboundEventRecord(event_id=event_id, channel='qq', bot_account=bot,
            sender_id=sender, platform_message_id=message_id, content=content.strip(),
            timestamp=float(payload.get('time', now)), raw_data=payload)
        # Both durable reception and queue admission commit before ACK.
        with self.db._get_connection() as conn:
            existing = conn.execute('SELECT event_id FROM inbound_events WHERE channel=? AND bot_account=? AND platform_message_id=?',
                                    ('qq', bot, message_id)).fetchone()
            if existing and existing[0] != event_id:
                return {'status': 'duplicate', 'inbound_event_id': existing[0]}
            conn.execute('''INSERT OR IGNORE INTO inbound_events
                (event_id, channel, bot_account, session_type, sender_id, platform_message_id,
                 content, timestamp, status, raw_data_json) VALUES (?, 'qq', ?, 'private', ?, ?, ?, ?, 'received', ?)''',
                (event_id, bot, sender, message_id, event.content, event.timestamp,
                 json.dumps({**payload, '_transport_origin': 'simulated' if config.is_mock else 'real_external'}, ensure_ascii=False)))
            created = conn.execute('''INSERT OR IGNORE INTO qq_inbox_jobs
                (event_id, payload_json, state, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?)''',
                (event_id, json.dumps(payload, ensure_ascii=False), now, now)).rowcount
            row = conn.execute('SELECT state FROM qq_inbox_jobs WHERE event_id=?', (event_id,)).fetchone()
        self.wake.set()
        return {'status': 'accepted' if created else 'duplicate', 'inbound_event_id': event_id,
                'queue_state': row[0], 'persisted': True}

    def run_once(self):
        now = time.time()
        with self.db._get_connection() as conn:
            # Recover only demonstrably dead owners, never a slow model call.
            for row in conn.execute("SELECT event_id, owner_pid FROM qq_inbox_jobs WHERE state='processing'").fetchall():
                if not _process_alive(row['owner_pid']):
                    conn.execute("UPDATE qq_inbox_jobs SET state='queued',owner=NULL WHERE event_id=? AND state='processing'", (row['event_id'],))
            row = conn.execute("SELECT event_id,payload_json FROM qq_inbox_jobs WHERE state='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return False
            claimed = conn.execute("UPDATE qq_inbox_jobs SET state='processing',owner=?,owner_pid=?,attempts=attempts+1,updated_at=? WHERE event_id=? AND state='queued'",
                (self.owner, os.getpid(), now, row['event_id'])).rowcount
        if not claimed:
            return False
        try:
            cognition = getattr(getattr(self.gateway, 'orchestrator', None), 'cognition', None)
            if cognition and cognition.enabled:
                response = cognition.accept_inbound(json.loads(row['payload_json']), row['event_id'])
            else:
                response = self.gateway.handle_inbound_message(json.loads(row['payload_json']),
                    channel='qq', _persisted_event_id=row['event_id'], _require_explicit_expression=True)
            with self.db._get_connection() as conn:
                conn.execute("UPDATE qq_inbox_jobs SET state='done',result_json=?,updated_at=? WHERE event_id=? AND owner=?",
                    (json.dumps(response, ensure_ascii=False, default=str), time.time(), row['event_id'], self.owner))
                conn.execute("UPDATE inbound_events SET status='processed' WHERE event_id=?", (row['event_id'],))
        except Exception as exc:
            # Unknown effects are retained for reconciliation, not blindly replayed.
            with self.db._get_connection() as conn:
                conn.execute("UPDATE qq_inbox_jobs SET state='blocked',error_type=?,updated_at=? WHERE event_id=? AND owner=?",
                    (type(exc).__name__, time.time(), row['event_id'], self.owner))
        return True

    def start(self):
        if self.running:
            return
        self.running = True
        def work():
            while self.running:
                try:
                    handled = self.run_once()
                except Exception:
                    handled = False
                if not handled:
                    self.wake.wait(0.5)
                    self.wake.clear()
        self.thread = threading.Thread(target=work, name='PsycheDurableQQInbox', daemon=True)
        self.thread.start()
        self.history.start()

    def stop(self, timeout=2):
        self.running = False
        self.wake.set()
        self.history.stop()
        if self.thread:
            self.thread.join(timeout)
