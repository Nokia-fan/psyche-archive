"""Reconcile the bridge's read-only history with the durable inbox.

Push and history share message IDs and queue admission. A timestamp is never
used as a unique cursor: overlapping pages retain every message in that second.
"""
import json
import threading
import time
import urllib.request


class QQHistoryReconciler:
    def __init__(self, inbox):
        self.inbox, self.db = inbox, inbox.db
        self.stop_event = threading.Event()
        self.thread = None
        self.last_error = None
        with self.db._get_connection() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS qq_history_cursors (
                bot TEXT, contact TEXT, covered_until REAL NOT NULL, anchor TEXT,
                scan_max REAL, checked_at REAL, error TEXT, recovered INTEGER DEFAULT 0,
                PRIMARY KEY(bot,contact))''')
            c.execute('''CREATE TABLE IF NOT EXISTS qq_history_scan (
                bot TEXT, contact TEXT, message_id TEXT, payload TEXT,
                PRIMARY KEY(bot,contact,message_id))''')
            columns={r[1] for r in c.execute('PRAGMA table_info(qq_history_cursors)')}
            if 'bootstrap_floor' not in columns:
                c.execute('ALTER TABLE qq_history_cursors ADD COLUMN bootstrap_floor REAL')
                c.execute('UPDATE qq_history_cursors SET bootstrap_floor=covered_until')
            if 'scan_page' not in columns:c.execute('ALTER TABLE qq_history_cursors ADD COLUMN scan_page INTEGER NOT NULL DEFAULT 0')

    def call(self, device, contact, anchor):
        headers = {'Content-Type': 'application/json'}
        if device.config.access_token:
            headers['Authorization'] = 'Bearer ' + device.config.access_token
        request = urllib.request.Request(device.config.onebot_http_url.rstrip('/') + '/get_friend_msg_history',
            data=json.dumps({'user_id': int(contact), 'count': 100,
                             'message_id': int(anchor or 0), 'reverse_order': True}).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.load(response)
        if result.get('status') != 'ok' or not isinstance(result.get('data', {}).get('messages'), list):
            raise RuntimeError('history_unavailable')
        return result['data']['messages']

    def contacts(self, device):
        bot = str(device.config.bot_qq)
        with self.db._get_connection() as c:
            rows = c.execute("SELECT sender_id FROM session_bindings WHERE channel='qq' AND bot_account=? AND enabled=1",
                             (bot,)).fetchall()
            rows += c.execute("SELECT DISTINCT contact_id FROM outbound_messages WHERE channel='qq'").fetchall()
        candidates = {str(r[0]) for r in rows} | set(getattr(device.config, 'allowed_users', []) or [])
        return sorted(p for p in candidates if p.isdigit() and p != bot and device.is_user_allowed(p)
                      and self.inbox.gateway.is_user_allowed(p, channel='qq'))

    def reconcile(self, device, contact):
        bot, now = str(device.config.bot_qq), time.time()
        with self.db._get_connection() as c:
            # Bootstrap currently relevant conversations; do not replay years of chat.
            floor = now - 86400
            c.execute('INSERT OR IGNORE INTO qq_history_cursors(bot,contact,covered_until,bootstrap_floor) VALUES(?,?,?,?)', (bot, contact, floor, floor))
            cursor = dict(c.execute('SELECT * FROM qq_history_cursors WHERE bot=? AND contact=?', (bot, contact)).fetchone())
        rows = self.call(device, contact, cursor['anchor'])
        # SnowLuma returns conversation NT sequence order. Preserve it for
        # equal timestamps; platform message IDs are random signed integers.
        ordered = sorted(rows, key=lambda r: float(r.get('time', 0)))
        floor = cursor['covered_until'] - 300
        with self.db._get_connection() as c:
            for index,row in enumerate(ordered):
                if row.get('message_id') is None or float(row.get('time', 0)) < cursor['bootstrap_floor']:
                    continue
                c.execute('INSERT OR IGNORE INTO qq_history_scan VALUES(?,?,?,?)',
                          (bot, contact, str(row['message_id']), json.dumps({**row,'_history_page':cursor['scan_page'],'_history_index':index}, ensure_ascii=False)))
        complete = len(rows) < 100 or (ordered and float(ordered[0].get('time', 0)) < floor)
        maximum = max([cursor['scan_max'] or cursor['covered_until']] + [float(r.get('time', 0)) for r in rows])
        if not complete:
            anchor = str(ordered[0]['message_id'])
            if anchor == cursor['anchor']:
                raise RuntimeError('history_page_did_not_advance')
            with self.db._get_connection() as c:
                c.execute('UPDATE qq_history_cursors SET anchor=?,scan_max=?,scan_page=scan_page+1,error=NULL WHERE bot=? AND contact=?',
                          (anchor, maximum, bot, contact))
            return 0
        with self.db._get_connection() as c:
            staged = [json.loads(r[0]) for r in c.execute('SELECT payload FROM qq_history_scan WHERE bot=? AND contact=?', (bot, contact))]
        recovered = 0
        for row in sorted(staged, key=lambda r: (float(r.get('time', 0)), -r.get('_history_page',0), r.get('_history_index',0))):
            sender = str(row.get('sender', {}).get('user_id', row.get('user_id', '')))
            if sender != contact:
                continue
            result = self.inbox.accept({**row, 'self_id': bot, 'user_id': contact,
                'post_type': 'message', 'message_type': 'private', '_reception_path': 'history_reconciliation'})
            if result['status'] not in ('accepted', 'duplicate'):
                raise RuntimeError('history_admission_' + result['status'])
            recovered += result['status'] == 'accepted'
        with self.db._get_connection() as c:
            c.execute('UPDATE qq_history_cursors SET covered_until=?,anchor=NULL,scan_max=NULL,scan_page=0,checked_at=?,error=NULL,recovered=recovered+? WHERE bot=? AND contact=?',
                      (maximum, now, recovered, bot, contact))
            c.execute('DELETE FROM qq_history_scan WHERE bot=? AND contact=?', (bot, contact))
        return recovered

    def run_once(self):
        device = self.inbox.gateway.device_registry.get_device('qq')
        if not device or device.config.is_mock or not device.config.onebot_http_url:
            return
        for contact in self.contacts(device):
            if self.stop_event.is_set(): break
            try:
                self.reconcile(device, contact)
            except Exception as exc:
                with self.db._get_connection() as c:
                    c.execute('UPDATE qq_history_cursors SET error=? WHERE bot=? AND contact=?',
                              (type(exc).__name__ + ':' + str(exc)[:120] if isinstance(exc, RuntimeError) else type(exc).__name__, str(device.config.bot_qq), contact))

    def status(self):
        with self.db._get_connection() as c:
            rows = [dict(r) for r in c.execute('SELECT contact,covered_until,checked_at,error,recovered,anchor FROM qq_history_cursors')]
        return {'worker_alive': bool(self.thread and self.thread.is_alive()), 'interval_seconds': 30, 'last_error': self.last_error,
                'scope': 'bound_and_contacted_private_conversations', 'contacts': rows}

    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.stop_event.clear()
        def work():
            while not self.stop_event.is_set():
                try:
                    self.run_once()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = type(exc).__name__
                self.stop_event.wait(30)
        self.thread = threading.Thread(target=work, name='PsycheQQHistory', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join(9)
