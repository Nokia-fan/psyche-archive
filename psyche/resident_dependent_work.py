"""Observed downstream use of a resident order, independent of its delivery claim."""

from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time

from psyche.grounded_reasoning import ident
from psyche.inventory_work import InventoryWorkSpec, inventory_lines, parse_inventory_row
from tools import text_file_cli


EXPERIMENT_ACTOR = 'local_experiment_operator'
EXPERIMENT_OFFER = '实验操作者委托。'
EXPERIMENT_USE = '实验操作者。'
TASK_KIND = 'inventory_artifact_crosscheck'
_RECHECK_SECONDS = 1.25


def actor_binding(conn, session, *, experimental):
    if experimental:
        return EXPERIMENT_ACTOR, {'kind': 'explicit_experiment_operator'}
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_bindings'").fetchone():
        return None, {'kind': 'not_supplied'}
    rows = conn.execute("""SELECT binding_key,sender_id FROM session_bindings
        WHERE internal_session_id=? AND channel='web' AND enabled=1""", (session,)).fetchall()
    # A shared browser slot is not evidence for the identity of a human.
    if len(rows) != 1 or rows[0][1] in (None, '', 'local_user'):
        return None, {'kind': 'not_supplied'}
    return 'local_web:' + rows[0][0], {'kind': 'local_web_binding', 'binding_key': rows[0][0]}


def _wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _derive_source(material, spec):
    first, rows = inventory_lines(material.decode('utf-8'), spec)
    unique = {}
    for line, raw in enumerate(rows, first):
        item = parse_inventory_row(line, raw, spec)
        if not item:
            continue
        previous = unique.setdefault(item.number, item)
        if previous.item != item.item:
            raise ValueError('conflicting source inventory entries')
    expected = ([spec.header] if spec.header is not None else [])
    expected.extend(unique[number].text for number in sorted(unique))
    return dict(source_sha256=sha256(material).hexdigest(), row_count=len(unique),
                last_number=max(unique, default=None),
                expected_sha256=sha256(''.join(line + '\n' for line in expected).encode('utf-8')).hexdigest())


def _check_destination(material, spec, expected):
    first, lines = inventory_lines(material.decode('utf-8'), spec)
    observed = [item.number for index, line in enumerate(lines, first)
                if (item := parse_inventory_row(index, line, spec)) is not None]
    digest = sha256(material).hexdigest()
    actual = dict(destination_sha256=digest, row_count=len(observed), last_number=observed[-1] if observed else None)
    valid = (observed == sorted(set(observed)) and actual['row_count'] == expected['row_count']
             and actual['last_number'] == expected['last_number'] and digest == expected['expected_sha256'])
    return actual, valid


class ResidentDependentWork:
    def __init__(self, conn, session, root, policy, publish):
        self.c, self.session = conn, session
        self.root, self.policy, self.publish = Path(root), policy, publish
        self.c.executescript("""CREATE TABLE IF NOT EXISTS resident_dependent_work(
            task_id TEXT PRIMARY KEY, order_id TEXT NOT NULL, session TEXT NOT NULL,
            actor_id TEXT, source_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
            next_at REAL NOT NULL, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS resident_dependent_work_due
              ON resident_dependent_work(session,status,next_at);
            CREATE TABLE IF NOT EXISTS resident_dependent_work_observations(
              task_id TEXT NOT NULL, attempt INTEGER NOT NULL, observed_at REAL NOT NULL,
              status TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(task_id,attempt));""")

    def start(self, order, source_id, requested_at, *, experimental):
        payload = order['payload']
        actor, actor_source = actor_binding(self.c, self.session, experimental=experimental)
        offered = payload.get('actor_id')
        if (offered == EXPERIMENT_ACTOR) != experimental or (actor and offered and actor != offered):
            return None
        peer = actor if actor is not None and actor == offered else None
        oid = order['order_id']
        task_id = 'dependent_' + ident([self.session, oid, actor])
        body = dict(task_id=task_id, order_id=oid, order_source_id=order['source_id'], session=self.session,
                    actor_id=actor, peer_id=peer, source_id=source_id, task_kind=TASK_KIND,
                    actor_source=actor_source, experimental=experimental, started_at=None,
                    requested_at=requested_at, status='pending', attempts=0, commitment_id=None,
                    commitment_active=False, released=False, urge_active=False,
                    first_not_ready_at=None, last_not_ready_at=None, unavailable_at=None,
                    first_readable_at=None, first_ready_at=None, ready_at=None, used_at=None,
                    completed_at=None, blocked_lower_bound_seconds=None, checkpoint_seconds=None,
                    row_count=None, evidence={'kind': 'local_artifact_read_and_crosscheck', 'human_rating': None})
        with self.c:
            self.c.execute('INSERT OR IGNORE INTO resident_dependent_work VALUES(?,?,?,?,?,?,?,?)',
                           (task_id, oid, self.session, actor, source_id, 'pending', requested_at, _wire(body)))
        row = self.c.execute('SELECT body FROM resident_dependent_work WHERE task_id=?', (task_id,)).fetchone()
        return json.loads(row[0])

    def tick(self, now):
        row = self.c.execute("""SELECT body FROM resident_dependent_work WHERE session=?
            AND status IN ('pending','waiting','uncertain') AND next_at<=? ORDER BY next_at,task_id LIMIT 1""",
            (self.session, now)).fetchone()
        if row is None:
            return False
        body = json.loads(row[0])
        self._inspect(body)
        return True

    def _work_context(self, body, at):
        oid = body['order_id']
        row = self.c.execute("""SELECT a.status,i.state_json FROM resident_inventory_agenda a
            JOIN interruptible_inventory i ON i.work_id=a.id WHERE a.id=? AND a.session=?""",
            (oid, self.session)).fetchone()
        if row is None:
            return None, None
        state = json.loads(row[1])
        body['commitment_currently_active'] = False
        if body['peer_id'] is not None:
            snapshot = self.policy._snapshot(self.c, oid, at)
            commit = snapshot['active_commitment']
            peer = body['peer_id']
            promises = []
            for entry in snapshot['commitment_decisions']:
                if (entry['decision'] != 'commit' or entry['order_id'] != oid
                        or entry.get('peer_id', peer) != peer):
                    continue
                if entry['source_id'] != body['order_source_id']:
                    sourced = self.c.execute("""SELECT 1 FROM resident_inventory_observations
                        WHERE id=? AND order_id=? AND kind='control'
                        AND json_extract(body,'$.actor_id')=? AND json_extract(body,'$.kind')='commitment_opportunity'
                        """, (entry['source_id'], oid, peer)).fetchone()
                    if not sourced:
                        continue
                promises.append(entry)
            original = body['commitment_id']
            active_id = commit['commitment_id'] if commit else None
            preferred = original or active_id
            identified = [entry for entry in promises if entry['commitment_id'] == preferred]
            if not preferred and len(promises) == 1:
                identified = promises
            if len(identified) == 1:
                promise = identified[0]
                body['commitment_id'] = promise['commitment_id']
                body['commitment_currently_active'] = bool(commit and commit['commitment_id'] == body['commitment_id'])
                body['released'] = bool(snapshot['release'] and snapshot['release']['observed_at'] >= promise['observed_at'])
                body['commitment_observation'] = {'commitment_id': promise['commitment_id'],
                                                  'choice_id': promise['decision_id'],
                                                  'opportunity_id': promise['opportunity_id'],
                                                  'source_id': promise['source_id']}
            body['urge_active'] = bool(snapshot['urge'])
        body['checkpoint_seconds'] = sum(max(0., step['finished_at'] - step['started_at'])
                                         for step in state['steps'] if step['finished_at'] <= at)
        return row[0], state

    def _inspect(self, body):
        began = time.time()
        body['started_at'] = began if body['started_at'] is None else body['started_at']
        agenda, state = self._work_context(body, began)
        observation = dict(started_at=began, status='invalid', reason='work_checkpoint_unavailable')
        if state is not None:
            observation = self._read_and_compare(body, state, agenda, began)
        observation.update(commitment_id=body['commitment_id'],
                           commitment_active=body.get('commitment_currently_active', False),
                           released=body['released'], urge_active=body['urge_active'],
                           checkpoint_seconds=body['checkpoint_seconds'])
        observed_at = time.time()
        status = observation['status']
        body['attempts'] += 1
        if observation.get('destination_readable') and body['first_readable_at'] is None:
            body['first_readable_at'] = observation['read_at']
        if status in ('waiting', 'unavailable'):
            if body['first_not_ready_at'] is None:
                body['first_not_ready_at'] = observed_at
                body['unavailable_at'] = observed_at
            body['last_not_ready_at'] = observed_at
            body['blocked_lower_bound_seconds'] = max(0., observed_at - body['first_not_ready_at'])
            body['commitment_active'] |= observation['commitment_active']
            body['urge_was_active_while_unavailable'] = (
                body.get('urge_was_active_while_unavailable', False) or observation['urge_active']
            )
        if status == 'used':
            body['first_ready_at'] = observation['read_at']
            body['ready_at'] = observation['read_at']
            body['used_at'] = observed_at
            body['row_count'] = observation['actual']['row_count']
            body['last_number'] = observation['actual']['last_number']
        terminal = status in ('used', 'invalid', 'unavailable')
        body.update(status=status, last_observed_at=observed_at, result=observation)
        if terminal:
            body['completed_at'] = observed_at
        with self.c:
            self.c.execute('INSERT INTO resident_dependent_work_observations VALUES(?,?,?,?,?)',
                           (body['task_id'], body['attempts'], observed_at, status, _wire(observation)))
            self.c.execute('UPDATE resident_dependent_work SET status=?,next_at=?,body=? WHERE task_id=?',
                           (status, observed_at + _RECHECK_SECONDS, _wire(body), body['task_id']))
            if terminal:
                summary = (f'用件核对完成：{body["row_count"]} 条，末编号 {body["last_number"]}。' if status == 'used'
                           else '用件核对未完成，已记录实际读盘结果。')
                self.publish(body['source_id'], body['task_id'], summary, body)

    def _read_and_compare(self, body, checkpoint, agenda, began):
        spec = InventoryWorkSpec(**checkpoint['spec'])
        result = dict(started_at=began, status='uncertain', reason='read_not_observed')
        try:
            root = text_file_cli._root_path(self.root)
            try:
                destination = text_file_cli._operate(root, 'read', spec.destination, None)
            except text_file_cli.TextFileError as error:
                if error.code != 4:
                    raise
                destination = None
            result.update(destination_readable=destination is not None, read_at=time.time())
            expected = body.get('expected')
            if expected is None or destination is not None:
                source = text_file_cli._operate(root, 'read', spec.source, None)
                current = _derive_source(source, spec)
                result['expected'] = current
                if expected is not None and current != expected:
                    return dict(result, status='invalid', reason='source_changed_during_dependent_task')
                body['expected'] = current
                expected = current
            if destination is None:
                terminal = agenda in ('done', 'error', 'declined')
                return dict(result, status='unavailable' if terminal else 'waiting', reason='destination_missing')
            if checkpoint.get('source_digest') and checkpoint['source_digest'] != expected['source_sha256']:
                return dict(result, status='invalid', reason='source_differs_from_order_checkpoint')
            actual, valid = _check_destination(destination, spec, expected)
            return dict(result, actual=actual, status='used' if valid else 'invalid',
                        reason='independent_inventory_match' if valid else 'destination_conflict')
        except text_file_cli.TextFileError as error:
            return dict(result, status='invalid', reason='unavailable_source_or_ownership', read_error=str(error))
        except (ValueError, UnicodeError) as error:
            return dict(result, status='invalid', reason='invalid_inventory_material', read_error=str(error))
        except (OSError, sqlite3.Error) as error:
            return dict(result, status='uncertain', reason='read_temporarily_unverifiable', read_error=str(error))
