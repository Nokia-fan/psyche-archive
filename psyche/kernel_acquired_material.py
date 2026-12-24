"""Apply durable work receipts on the owning kernel's native turn."""

from contextlib import contextmanager
import logging
import sqlite3

from psyche.means_experience import record_usage

_LOG = logging.getLogger(__name__)
_BATCH = 3
_DELIVERY_METHOD = 'sort_and_verify_owned_text'
_DELIVERY_GOAL = 'deliver_requested_artifact'
_TABLES = ('resident_work_feedback', 'resident_work_decisions', 'resident_work_orders',
           'resident_inventory_agenda', 'interruptible_inventory')
_FROM = """FROM resident_work_feedback f
    JOIN resident_work_decisions d ON d.decision_id=f.decision_id AND d.choice='accept'
    JOIN resident_work_orders o ON o.order_id=d.order_id
    JOIN resident_inventory_agenda a ON a.id=o.order_id
    JOIN interruptible_inventory i ON i.work_id=o.order_id"""
_SCOPE = """a.session=? AND json_extract(o.body,'$.payload.session')=a.session
    AND json_extract(o.body,'$.work_kind')='numbered_inventory'
    AND json_extract(f.body,'$.order_id')=o.order_id"""


@contextmanager
def _defer_busy(db):
    # Keep the native lock available while the worker holds a write lock.
    conn = previous = None
    try:
        with db._get_connection() as conn:
            previous = conn.execute('PRAGMA busy_timeout').fetchone()[0]
            conn.execute('PRAGMA busy_timeout=0')
            yield conn
    finally:
        if previous is not None:
            conn.execute(f'PRAGMA busy_timeout={int(previous)}')


def _record_delivery_fact(state, order_id, receipt_id, fact):
    if not fact or fact.get('used') is not True:
        return False
    # A work receipt shares one identity across its indexing audit and the
    # method ledger. Present availability is deliberately kept in the audit.
    receipt = {**fact, 'id': receipt_id, 'receipt_id': receipt_id, 'work_receipt_id': receipt_id,
               'order_id': order_id}
    opportunity = fact.get('opportunity', not (fact['advanced'] is None and fact.get('verified') is True))
    return record_usage(state, method=_DELIVERY_METHOD, goal_kind=_DELIVERY_GOAL,
                        receipt=receipt, used=True, advanced=fact['advanced'],
                        attributable=fact['attributable'], opportunity=opportunity, source_group=order_id)


class KernelAcquiredMaterial:
    def __init__(self, kernel):
        self.kernel = kernel
        self.ready = False
        self._observed_max = {}
        self._retry_cursor = {}

    def consume(self, session, state):
        """Index at most one bounded batch under the native kernel lock."""
        try:
            return self._consume(session, state)
        except sqlite3.OperationalError as exc:
            _LOG.debug('Work delivery intake deferred for %s: %s', session, exc)
            return None

    def _consume(self, session, state):
        kernel = self.kernel
        ledger = state.get('acquired_materials', {})
        # The factual cursor replays legacy *indexed v2* receipts once without
        # re-importing material. The original indexing progress stays intact.
        cursor = ledger.get('inventory_fact_receipt_cursor', 0)
        pending = dict(ledger.get('inventory_pending_receipts', {}))
        with _defer_busy(kernel.db) as conn:
            if not self.ready:
                found = conn.execute(
                    'SELECT name FROM sqlite_master WHERE type=? AND name IN (?,?,?,?,?)',
                    ('table', *_TABLES)).fetchall()
                self.ready = len(found) == len(_TABLES)
                if not self.ready:
                    return None
            high = conn.execute('SELECT COALESCE(MAX(seq),0) FROM resident_work_feedback').fetchone()[0]
            fresh = []
            scans_exhausted = False
            if high > max(cursor, self._observed_max.get(session, 0)):
                limit = _BATCH - bool(pending)
                fresh = conn.execute(f"""SELECT f.seq,f.receipt_id,o.order_id,a.status {_FROM}
                    WHERE f.seq>? AND {_SCOPE} ORDER BY f.seq LIMIT ?""", (cursor, session, limit)).fetchall()
                scans_exhausted = len(fresh) < limit

            # Rotate unresolved deliveries so a temporary I/O issue cannot
            # keep a later receipt from reaching the owner.
            old_ids = list(pending)
            start = self._retry_cursor.get(session, 0)
            retry = (old_ids[start:] + old_ids[:start])[:_BATCH - len(fresh)]
            self._retry_cursor[session] = (start + len(retry)) % max(1, len(old_ids))
            candidates = {row[1]: row for row in fresh}
            if retry:
                marks = ','.join('?' for _ in retry)
                for row in conn.execute(f"""SELECT f.seq,f.receipt_id,o.order_id,a.status {_FROM}
                    WHERE f.receipt_id IN ({marks}) AND {_SCOPE}""", (*retry, session)):
                    candidates.setdefault(row[1], row)
            if not candidates:
                if scans_exhausted:
                    self._observed_max[session] = high
                return None
            next_cursor = fresh[-1][0] if fresh else cursor
            receipts = dict(ledger.get('receipts', {}))
            indexed = []
            items = dict(ledger.get('items', {}))
            artifacts = dict(ledger.get('artifacts', {}))
            revised = {**state, 'means_experience': dict(state.get('means_experience', {}))}
            from psyche.resident_acquired_material import inspect_delivery
            for _, receipt_id, order_id, status in candidates.values():
                if status != 'done':
                    pending[receipt_id] = order_id
                    continue
                try:
                    delivery = inspect_delivery(kernel, conn, session, order_id, receipt_id)
                except (OSError, sqlite3.OperationalError) as exc:
                    pending[receipt_id] = order_id
                    _LOG.debug('Delivery %s inspection deferred: %s', receipt_id, exc)
                    continue
                pending.pop(receipt_id, None)
                fact_recorded = _record_delivery_fact(revised, order_id, receipt_id, delivery.get('delivery_fact'))
                if receipt_id in receipts:
                    if fact_recorded:
                        receipts[receipt_id] = {**receipts[receipt_id], 'delivery_fact_recorded': True}
                        indexed.append(receipts[receipt_id])
                    continue
                artifact = delivery.get('artifact')
                if artifact is not None:
                    artifacts.setdefault(receipt_id, artifact)
                imported = []
                for item in delivery.get('items', ()):
                    if item['id'] not in items:
                        items[item['id']] = item
                        imported.append(item['id'])
                record = dict(order_id=order_id, receipt_id=receipt_id, reason=delivery['reason'],
                              artifact_indexed=artifact is not None, item_ids=imported,
                              delivery_fact_recorded=fact_recorded)
                receipts[receipt_id] = record
                indexed.append(record)
            if next_cursor == cursor and not indexed and pending == ledger.get('inventory_pending_receipts', {}):
                if scans_exhausted:
                    self._observed_max[session] = high
                return None
            updated = {**ledger, 'items': items, 'artifacts': artifacts, 'receipts': receipts,
                       'inventory_receipt_cursor': max(next_cursor, ledger.get('inventory_receipt_cursor', 0)),
                       'inventory_fact_receipt_cursor': next_cursor, 'inventory_pending_receipts': pending}
            revised['acquired_materials'] = updated
            detail = dict(receipts=indexed, cursor=next_cursor, pending_count=len(pending))
            kernel.save(session, revised, 'work_deliveries_indexed', detail, connection=conn)
        state.update(version=revised['version'], acquired_materials=updated, means_experience=revised['means_experience'])
        if scans_exhausted:
            self._observed_max[session] = high
        return detail
