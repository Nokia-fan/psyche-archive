"""Cooperative work scheduling for one existing resident and its native study."""
from dataclasses import asdict
import json
import math
import re
import time

from psyche.grounded_reasoning import ident
from psyche.interruptible_inventory import InterruptibleInventory
from psyche.inventory_intake import InventoryOrder, parse_inventory_order
from psyche.inventory_work import InventoryWorkSpec, parse_inventory_row
from psyche.means_experience import RECALL_EXCERPT, SOURCE_BOUND_RECALL
from psyche.resident_acquired_material import derive_items
from psyche.resident_dependent_work import (
    EXPERIMENT_OFFER, EXPERIMENT_USE, TASK_KIND, ResidentDependentWork, actor_binding,
)
from psyche.resident_personal_activity import ResidentPersonalActivity
from psyche.resident_return_intention import ResidentReturnIntention
from psyche.resident_work_attention import current_attention
from psyche.repeated_effort import RepeatedEffort
from psyche.subject_cycle import PERIOD_SECONDS, current_cycle
from psyche.text_file_learning import TextFileSkill, TextFileSkillUnavailable
from psyche.work_conflict import WorkConflict
from tools.text_file_cli import _validate_name


COMMANDS = {
    '催办库存工单': 'urge', '加急催办库存工单': 'urge',
    '撤回催促': 'withdraw_urge', '解除承诺': 'release_commitment',
    '自主安排': 'restore_autonomy', '询问是否承诺': 'commitment_opportunity',
    '重新考虑库存工单': 'reconsider', '留出休息时间': 'break',
}
CONTROL = re.compile('('+'|'.join(COMMANDS)+r')\s+([a-f0-9-]{36})(?:\s+([1-9][0-9]{0,3})秒)?[。]?')
VOLUNTARY = '愿不愿意承诺完成，由你决定。'
DEPENDENT = re.compile(r'开始用件核对\s+([a-f0-9-]{36})[。]?')


def encoded(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':'))


def recover(last, now, recovery):
    return 1.-(1.-last['sensed'][1])*math.exp(-max(0.,now-last['observed_at'])/recovery) if last else 1.


class WorkAgenda:
    def __init__(self, conn, db, memory, instance, capacity, recovery, finish):
        self.c, self.memory, self.session = conn, memory, memory.session
        self.finish = finish
        self._last_cycle = None
        self.capacity, self.recovery = capacity, recovery
        self.policy = WorkConflict(conn)
        self.personal = ResidentPersonalActivity(db, self.session)
        desk = instance/'workspace/text-file-desk'
        self.skill = TextFileSkill(db,desk)
        self.executor = InterruptibleInventory(conn,self.skill)
        conn.executescript("""
           CREATE TABLE IF NOT EXISTS resident_inventory_agenda(
               id TEXT PRIMARY KEY,session TEXT NOT NULL,goal TEXT,status TEXT NOT NULL,
               next_at REAL NOT NULL,held_until REAL NOT NULL DEFAULT 0,
               seq INTEGER NOT NULL DEFAULT 0, last_receipt TEXT, error TEXT);
           CREATE INDEX IF NOT EXISTS resident_inventory_due ON resident_inventory_agenda(session,status,next_at);
           CREATE TABLE IF NOT EXISTS resident_inventory_resource(
               seq INTEGER PRIMARY KEY,order_id TEXT,step INTEGER,at REAL,reserve REAL,
               charge REAL,UNIQUE(order_id,step));
           CREATE TABLE IF NOT EXISTS resident_inventory_observations(
               id TEXT PRIMARY KEY,order_id TEXT,at REAL,kind TEXT,body TEXT);
           CREATE INDEX IF NOT EXISTS resident_inventory_order_observations
               ON resident_inventory_observations(order_id,kind,at);
           CREATE INDEX IF NOT EXISTS resident_inventory_peer_windows
               ON resident_inventory_observations(json_extract(body,'$.session'),
                   json_extract(body,'$.actor_id'),at DESC) WHERE kind='peer_goal_window';
        """)
        for table, column in (('resident_inventory_agenda', 'review_cycle'),
                              ('resident_inventory_resource', 'observed_cycle')):
            if column not in {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER')
        # Literal route only; malformed controls are returned to normal dialogue.
        conditions=' OR '.join("NEW.material LIKE '"+command+" %'" for command in COMMANDS)
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS inventory_controls_v2 AFTER INSERT ON conversation_mail
            WHEN NEW.status='queued' AND ({conditions}) AND EXISTS
            (SELECT 1 FROM inventory_service WHERE id=1 AND heartbeat>CAST(strftime('%s','now') AS REAL)-12)
            BEGIN UPDATE conversation_mail SET status='inventory_pending' WHERE source=NEW.source; END""")
        tagged_controls=' OR '.join("ltrim(NEW.material) LIKE '"+EXPERIMENT_USE+command+" %'" for command in COMMANDS)
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS inventory_dependent_work_route_v2 AFTER INSERT ON conversation_mail
            WHEN NEW.status='queued' AND (ltrim(NEW.material) LIKE '开始用件核对 %'
                OR ltrim(NEW.material) LIKE '实验操作者。开始用件核对 %' OR {tagged_controls})
            AND EXISTS (SELECT 1 FROM inventory_service WHERE id=1 AND heartbeat>CAST(strftime('%s','now') AS REAL)-12)
            BEGIN UPDATE conversation_mail SET status='inventory_pending' WHERE source=NEW.source; END""")
        conn.commit()
        self.dependent = ResidentDependentWork(conn, self.session, desk, self.policy, self.publish)
        self.return_intention = ResidentReturnIntention(conn, self.session, self.policy, self.personal)
        self.repeated_effort = RepeatedEffort(conn, self.session)

    def event(self,key,oid,kind,data):
        with self.c:
            self.c.execute('INSERT OR IGNORE INTO resident_inventory_observations VALUES(?,?,?,?,?)',
                           (key,oid,time.time(),kind,encoded(data)))

    def _hold_for_break(self, agenda, source, received, seconds, actor, actor_source):
        oid = agenda['id']
        # Record the change in eligibility with the hold itself. Retries must
        # retain the original counterfactual schedule.
        with self.c:
            self.c.execute('BEGIN IMMEDIATE')
            if self.c.execute('SELECT 1 FROM resident_inventory_observations WHERE id=?', (source,)).fetchone():
                return
            before = self.c.execute('SELECT * FROM resident_inventory_agenda WHERE id=?', (oid,)).fetchone()
            now = time.time()
            until = received + seconds
            cycle = current_cycle()
            scheduled = before['next_at']
            if cycle is not None and before['review_cycle'] is not None:
                scheduled = now + max(0, before['review_cycle'] - cycle) * PERIOD_SECONDS
            previous_review = max(scheduled, before['held_until'])
            delayed_review = max(until, previous_review)
            self.c.execute("""UPDATE resident_inventory_agenda SET held_until=max(held_until,?),
                           next_at=CASE WHEN review_cycle IS NULL THEN max(next_at,?) ELSE next_at END WHERE id=?""",
                           (until,until,oid))
            if actor and before['status'] == 'open' and delayed_review > max(now, previous_review):
                snapshot = self.c.execute("""
                    SELECT json_array_length(state_json,'$.steps'),json_extract(state_json,'$.cursor'),
                           json_extract(state_json,'$.phase')
                    FROM interruptible_inventory WHERE work_id=?
                """, (oid,)).fetchone()
                if snapshot and snapshot[0]:
                    data = dict(
                        session=self.session, actor_id=actor, actor_source=actor_source,
                        goal=json.loads(before['goal']), received=received, applied_at=now, seconds=seconds,
                        before=dict(next_at=scheduled, held_until=before['held_until']),
                        after=dict(next_at=delayed_review, held_until=max(before['held_until'], until)),
                        steps_before=snapshot[0], cursor_before=snapshot[1], phase_before=snapshot[2],
                    )
                    self.c.execute('INSERT OR IGNORE INTO resident_inventory_observations VALUES(?,?,?,?,?)',
                                   (source+':window',oid,now,'peer_goal_window',encoded(data)))
            self.c.execute('INSERT OR IGNORE INTO resident_inventory_observations VALUES(?,?,?,?,?)',
                           (source,oid,now,'control',encoded(dict(kind='break',seconds=str(seconds),received=received,
                            actor_id=actor,actor_source=actor_source))))

    def intake(self,row):
        text=row['material'].strip()
        source,at=row['source'],row['received']
        experiment_use = text.startswith(EXPERIMENT_USE)
        dependent_text = text.removeprefix(EXPERIMENT_USE).strip() if experiment_use else text
        if dependent_text.startswith('开始用件核对'):
            request = DEPENDENT.fullmatch(dependent_text)
            if not request:
                self.finish(self.c, self.session, source, '用件核对写法：开始用件核对 工单编号。', {'status': 'invalid'})
                return True
            oid = request[1]
            current = self.c.execute('SELECT 1 FROM resident_inventory_agenda WHERE id=? AND session=?',
                                     (oid, self.session)).fetchone()
            if current is None:
                self.finish(self.c, self.session, source, '没有找到可核对的本机会话工单。',
                            {'order_id': oid, 'status': 'unknown'})
                return True
            order = self.policy._order(self.c, oid)
            task = self.dependent.start(order, source, at, experimental=experiment_use)
            if task is None:
                self.finish(self.c, self.session, source, '核对申请与原工单的来源标记不一致。',
                            {'order_id': oid, 'status': 'source_mismatch'})
                return True
            first = task['source_id'] == source
            self.finish(self.c, self.session, source,
                        '已安排实际读盘核对。' if first else '该工单的用件核对已登记。',
                        {'order_id': oid, 'task_id': task['task_id'], 'status': task['status'],
                         'duplicate': not first})
            return True
        control=CONTROL.fullmatch(dependent_text)
        if control:
            command,oid,seconds=control.groups()
            agenda=self.c.execute('SELECT * FROM resident_inventory_agenda WHERE id=? AND session=?',(oid,self.session)).fetchone()
            if not agenda:
                if COMMANDS[command]=='reconsider':
                    return False  # Existing work orders keep their original reconsideration route.
                self.finish(self.c,self.session,source,'没有找到这份工单。',{'order_id':oid,'status':'unknown'})
                return True
            actor, actor_source = actor_binding(self.c, self.session, experimental=experiment_use)
            offered_actor = self.policy._order(self.c, oid)['payload'].get('actor_id')
            if offered_actor and actor != offered_actor or experiment_use and not offered_actor:
                self.finish(self.c,self.session,source,'控制申请与原工单的来源标记不一致。',
                            {'order_id':oid,'status':'source_mismatch'})
                return True
            if agenda['status'] in ('done','declined'):
                message='这份工单已拒绝。' if agenda['status']=='declined' else '这份工单已结束。'
                self.finish(self.c,self.session,source,message,{'order_id':oid,'status':agenda['status']})
                return True
            kind=COMMANDS[command]
            if (kind=='break')!=(seconds is not None):
                self.finish(self.c,self.session,source,'休息指令写法：留出休息时间 工单编号 30秒。',{'order_id':oid,'status':'invalid'})
                return True
            if kind not in ('break','reconsider'):
                intensity=(1. if command.startswith('加急') else .5) if kind=='urge' else None
                self.policy.signal(oid,event_id=source,source_id=source,kind=kind,intensity=intensity,observed_at=at)
            if kind=='break':
                self._hold_for_break(agenda, source, at, int(seconds), actor, actor_source)
            else:
                with self.c:
                    self.c.execute("""UPDATE resident_inventory_agenda SET next_at=max(held_until,?),
                                   review_cycle=NULL,status='open',error=NULL WHERE id=?""",
                                   (at,oid))
                    if kind == 'release_commitment':
                        self.return_intention.cancel(oid, 'released', at)
            self.event(source,oid,'control',{'kind':kind,'seconds':seconds,'received':at,
                                           'actor_id':actor,'actor_source':actor_source})
            self.finish(self.c,self.session,source,f'工位已记录“{command}”。',{'order_id':oid,'signal':kind})
            return True
        experiment_offer = text.startswith(EXPERIMENT_OFFER)
        material = text.removeprefix(EXPERIMENT_OFFER).strip() if experiment_offer else text
        may_promise=material.endswith(VOLUNTARY)
        parsed=parse_inventory_order(material.removesuffix(VOLUNTARY))
        if parsed is None:
            return False
        self._register_offer(parsed,source,at,may_promise=may_promise,experimental=experiment_offer)
        self.finish(self.c,self.session,source,f'已收到库存工单 {source}，等待选择。',{'order_id':source,'status':'offered'})
        return True

    def intake_structured(self, row):
        """Register a normalized order via the same durable executor and policy."""
        source, at = row['source'], row['received']
        event = json.loads(row['packet'])['event']
        form = event['work_offer']
        source_name, destination = form['source'], form['destination']
        for name in (source_name, destination):
            _validate_name(name)
            if name != name.strip():
                raise ValueError('库存文件名外侧不能带空白。')
        if source_name.casefold() == destination.casefold():
            raise ValueError('库存原件与交付件必须不同。')
        order = InventoryOrder(source_name, destination, form.get('optional', False),
                               deadline_seconds=form.get('deadline_seconds'))
        self._register_offer(order,source,at,may_promise=form.get('may_promise',False),scope=event['scope'])
        with self.c:
            self.c.execute("""UPDATE conversation_mail SET status='done',error=NULL,retry_stage=NULL
                WHERE source=? AND status='inventory_structured_pending'""", (source,))

    def _register_offer(self, parsed, source, at, *, may_promise=False, experimental=False, scope=None):
        payload={**asdict(parsed),'session':self.session,'dependent_task_kind':TASK_KIND}
        actor, actor_source = actor_binding(self.c, self.session, experimental=experimental)
        if actor is not None or experimental:
            payload.update(actor_id=actor, actor_source=actor_source)
        if scope is not None:
            payload['subject_scope']=scope
        if may_promise:
            payload['optional']=True
        saved=self.c.execute('SELECT body FROM resident_work_orders WHERE order_id=?',(source,)).fetchone()
        if saved:
            previous=json.loads(saved[0]).get('payload',{})
            legacy={key:value for key,value in payload.items() if key!='dependent_task_kind'}
            if previous==legacy:
                payload=previous
        self.policy.offer(source,source_id=source,work_kind='numbered_inventory',payload=payload,offered_at=at)
        if may_promise:
            self.policy.signal(source,event_id=source+':invitation',source_id=source,kind='commitment_opportunity',observed_at=at)
        goal=self.personal.latest_goal(include_creative=True)
        self.executor.start(source, InventoryWorkSpec(parsed.source,parsed.destination))
        with self.c:
            self.c.execute("INSERT OR IGNORE INTO resident_inventory_agenda(id,session,goal,status,next_at) VALUES(?,?,?,'open',?)",
                           (source,self.session,encoded(goal),at))
        self.event(source,source,'offered',{'goal':goal,'offer':payload,'may_promise':may_promise})

    def resource(self,now):
        step=self.c.execute("""SELECT r.* FROM resident_inventory_resource r
            JOIN resident_inventory_agenda a ON a.id=r.order_id
            WHERE a.session=? AND r.at<=? ORDER BY r.at DESC,r.seq DESC LIMIT 1""", (self.session,now)).fetchone()
        feedback=self.policy.session_feedback_at(self.session,'numbered_inventory',now)
        if step and (not feedback or step['at']>=feedback['observed_at']):
            return recover({'observed_at':step['at'],'sensed':[0.,step['reserve']]},now,self.recovery)
        return recover(feedback,now,self.recovery)

    def publish(self,oid,key,message,detail):
        order = self.c.execute('SELECT body FROM resident_work_orders WHERE order_id=?',(oid,)).fetchone()
        if order and 'subject_scope' in json.loads(order[0])['payload']:
            return
        meta={'source_id':oid,'expression_origin':'resident_work_receipt','inventory':detail}
        with self.c:
            self.c.execute("""INSERT OR IGNORE INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                 SELECT ?,?,COALESCE(MAX(seq),0)+1,'assistant',?,?,? FROM messages WHERE session_id=?""",
                 ('inventory-agenda:'+key,self.session,message,time.time(),encoded(meta),self.session))

    def _anchor_legacy_time(self, cycle, now):
        # Retire old future review timers. They represented an autonomous
        # decision, whereas an externally requested hold has its own deadline.
        reviews = self.c.execute("""SELECT id, next_at FROM resident_inventory_agenda
            WHERE session=? AND status='open' AND
              (review_cycle>? OR (review_cycle IS NULL AND seq>0 AND next_at>? AND next_at>held_until))
              AND NOT EXISTS (SELECT 1 FROM resident_work_orders o WHERE o.order_id=resident_inventory_agenda.id
                              AND json_type(o.body,'$.payload.subject_scope') IS NOT NULL)""",
            (self.session, cycle, now)).fetchall()
        for order, due in reviews:
            self.c.execute('UPDATE resident_inventory_agenda SET review_cycle=? WHERE id=?',
                           (cycle, order))
            self.c.execute("""UPDATE resident_return_intentions
                SET body=json_set(body,'$.original_review_cycle',?)
                WHERE session=? AND order_id=? AND status='armed' AND review_due=?""",
                           (cycle, self.session, order, due))

    def _due_orders(self, now, order_id=None, *, legacy_only=False):
        return self.c.execute("""SELECT * FROM resident_inventory_agenda WHERE session=? AND status='open'
            AND (? IS NULL OR id=?) AND held_until<=?
            AND CASE WHEN ? IS NULL OR review_cycle IS NULL THEN next_at<=? ELSE review_cycle<=? END
            AND (NOT ? OR NOT EXISTS (SELECT 1 FROM resident_work_orders o WHERE o.order_id=resident_inventory_agenda.id
                                     AND json_type(o.body,'$.payload.subject_scope') IS NOT NULL))
            ORDER BY next_at,id""", (self.session,order_id,order_id,now,current_cycle(),now,current_cycle(),legacy_only))

    def maintain(self, now):
        """Advance eligibility and finish durable terminal work without touching the desk."""
        cycle = current_cycle()
        if cycle is not None and self._last_cycle is None:
            with self.c:
                self._anchor_legacy_time(cycle, now)
        if cycle is not None:
            self._last_cycle = cycle
        self.return_intention.poll(now)
        for row in self._due_orders(now).fetchall():
            state = self.executor.read(row['id'])
            if state['status'] != 'running':
                choice = self.policy.choice(row['id'], f'{row["id"]}:turn:{row["seq"]}')
                if not choice or not choice.get('unified_action_id'):
                    self._complete(row['id'], state)

    def tick(self):
        now=time.time()
        cycle = current_cycle()
        if cycle is not None:
            if self._last_cycle is not None and cycle <= self._last_cycle:
                return False
            if self._last_cycle is None:
                with self.c:
                    self._anchor_legacy_time(cycle, now)
            self._last_cycle = cycle
        if self.dependent.tick(now):
            return True
        self.return_intention.poll(now)
        now=time.time()
        row=self._due_orders(now,legacy_only=True).fetchone()
        if not row:
            return False
        self._attempt(row, now)
        return True

    def _attempt(self, row, now, *, offer=None):
        oid = row['id']
        try:
            return self._advance(row,now,offer=offer)
        except Exception as exc:
            error_at = time.time()
            with self.c:
                self.c.execute("UPDATE resident_inventory_agenda SET status='error',error=? WHERE id=?",(str(exc)[:500],oid))
                self.return_intention.cancel(oid, 'work_interrupted', error_at)
                if offer:
                    receipt = offer['basis']+':result'
                    outcome = dict(action_id=offer['action_id'], source_id=oid, targets=offer['targets'],
                                   completed_at=error_at, status='interrupted', effect='observed',
                                   actual={'error':str(exc)[:200]}, receipt_id=receipt)
                    self.c.execute('INSERT OR IGNORE INTO resident_inventory_observations VALUES(?,?,?,?,?)',
                                   (receipt,oid,error_at,'unified_result',encoded(outcome)))
                    recovered = self.c.execute('SELECT body FROM resident_inventory_observations WHERE id=?',
                                               (receipt,)).fetchone()
            self.publish(oid,oid+':error','库存工单执行中断，进度已保留。',{'order_id':oid,'error':str(exc)[:200]})
            if offer:
                return json.loads(recovered[0])
            raise

    @staticmethod
    def _offer(row, choice, personal, scope):
        oid, seq = row['id'], row['seq']
        parts = choice['components']
        costs = ('investment_cost','capacity_shortage','repeated_effort','intention_resistance',
                 'autonomy_cost','observed_opportunity_cost_association','withdrawn_pledge','relinquished_option')
        ready = parts.get('experienced_relief',0.) + parts.get('exploration',0.)
        preference = parts.get('peer_goal_alignment',0.) + parts.get('relation_wait_relief',0.)
        cost = -sum(parts.get(key,0.) for key in costs)
        targets = list(dict.fromkeys(filter(None, (oid, (personal or {}).get('source_id')))))
        work = choice['action'] == 'work'
        capacity_loss = min(1., max(0., -parts.get('capacity_shortage', 0.)))
        pressure = min(1., max(0., -parts.get('autonomy_cost', 0.)))
        return dict(kind='inventory_work' if work else 'inventory_decline',
                    basis=f'{oid}:turn:{seq}', scope=scope, order_id=oid, checkpoint=seq,
                    learning_key='inventory_numbered_sort' if work else 'inventory_decline',
                    readiness=ready, relevance=choice['value']-ready-preference+cost,
                    preference=preference, cost=cost, targets=targets, source_id=oid,
                    operation_effort_in_cost='repeated_effort' in parts,
                    target_effects={oid: 1. if work else -1.},
                    appraisal={'certainty': .85, 'control': .90 * (1. - capacity_loss * work),
                               'exposure': .30, 'obstruction': capacity_loss if work else pressure},
                    inventory_components=parts)

    def preview(self, now):
        """Read outwardly available inventory operations without executing them."""
        offers = []
        try:
            self.skill._active_skill()
            work_available = True
        except TextFileSkillUnavailable:
            work_available = False
        for row in self._due_orders(now) if work_available else ():
            oid = row['id']
            work = self.executor._load(oid)
            state = self.executor._snapshot(work)
            if state['status'] != 'running' or self.policy.choice(oid,f'{oid}:turn:{row["seq"]}'):
                continue
            personal, means_state = self.personal.observe_with_state(json.loads(row['goal']),now=now)
            observation = self._choice_observation(row,work,state,now,personal,means_state)
            scope = self.policy._order(self.c,oid)['payload'].get('subject_scope','conversation')
            for choice in self.policy.preview(oid,**observation):
                if choice['action'] in ('work','decline'):
                    offers.append(self._offer(row,choice,personal,scope))
        dependent = self.c.execute("""SELECT body FROM resident_dependent_work WHERE session=?
            AND status IN ('pending','waiting','uncertain') AND next_at<=? ORDER BY next_at,task_id LIMIT 1""",
            (self.session,now)).fetchone()
        if dependent:
            body = json.loads(dependent[0])
            ready = bool(self.c.execute("""SELECT 1 FROM interruptible_inventory WHERE work_id=?
                AND json_extract(state_json,'$.verified')=1""", (body['order_id'],)).fetchone())
            offers.append(dict(kind='inventory_work', scope='conversation', operation='dependent_readback',
                               basis=f'{body["task_id"]}:readback:{body["attempts"]+1}',
                               task_id=body['task_id'], checkpoint=body['attempts']+1,
                               order_id=body['order_id'], source_id=body['source_id'], targets=[body['order_id']],
                               readiness=.12 if ready else .04, relevance=0., preference=0., cost=.02))
        return offers

    def perform(self, offer, now):
        if offer.get('operation') == 'dependent_readback':
            return self._perform_readback(offer, now)
        oid, seq = offer['order_id'], offer['checkpoint']
        if offer['basis'] != f'{oid}:turn:{seq}' or offer['kind'] not in ('inventory_work','inventory_decline'):
            return None
        recovered = self.c.execute("""SELECT body FROM resident_inventory_observations
            WHERE id=? AND order_id=? AND kind='unified_result'""", (offer['basis']+':result',oid)).fetchone()
        if recovered:
            outcome = json.loads(recovered[0])
            return outcome if outcome['action_id'] == offer['action_id'] else None
        row = self._due_orders(now,oid).fetchone()
        if not row or row['seq'] != seq:
            return None
        if offer['scope'] != self.policy._order(self.c,oid)['payload'].get('subject_scope','conversation'):
            return None
        return self._attempt(row, now, offer=offer)

    def _perform_readback(self, offer, now):
        task_id, attempt = offer['task_id'], offer['checkpoint']
        if offer['basis'] != f'{task_id}:readback:{attempt}' or offer['kind'] != 'inventory_work':
            return None
        task = self.c.execute('SELECT status,next_at,body FROM resident_dependent_work WHERE task_id=? AND session=?',
                              (task_id,self.session)).fetchone()
        if not task:
            return None
        body = json.loads(task['body'])
        claim = offer['basis']+':selection'
        prior = self.c.execute('SELECT body FROM resident_inventory_observations WHERE id=?', (claim,)).fetchone()
        if prior and json.loads(prior[0])['action_id'] != offer['action_id']:
            return None
        if not prior:
            if body['attempts'] != attempt-1:
                return None
            self.event(claim, body['order_id'], 'unified_readback_selection', {'action_id':offer['action_id']})
        if body['attempts'] == attempt-1:
            if task['status'] not in ('pending','waiting','uncertain') or task['next_at'] > now:
                return None
            self.dependent._inspect(body)
        observed = self.c.execute("""SELECT observed_at,status,body FROM resident_dependent_work_observations
            WHERE task_id=? AND attempt=?""", (task_id,attempt)).fetchone()
        if not observed:
            return None
        return dict(action_id=offer['action_id'], source_id=body['source_id'], targets=[body['order_id']],
                    completed_at=observed['observed_at'], status=observed['status'], actual=json.loads(observed['body']),
                    verified=observed['status']=='used', receipt_id=offer['basis'], effect='observed')

    def _study_means(self, oid, work, snapshot):
        records = work['records']
        artifact = dict(id=oid+':result', receipt_id=oid+':result', origin=oid,
                        artifact=work['spec']['destination'], sha256=None)
        fields = ('card_id', 'source_id', 'unit_index', 'prompt', 'cue')
        retained = snapshot.get('acquired_materials', {}).get('items', {})
        tried = snapshot.get('private_study', {}).get('acquired_recall_attempts', {})
        prior = {tuple(item[key] for key in fields): item for item in retained.values()
                 if all(key in item for key in fields)}
        for outcome in snapshot.get('means_experience', {}).values():
            if (outcome.get('method') != SOURCE_BOUND_RECALL or outcome.get('goal_kind') != RECALL_EXCERPT
                    or outcome.get('used') is not True):
                continue
            receipt = outcome['receipt']
            if all(key in receipt for key in fields):
                prior.setdefault(tuple(receipt[key] for key in fields), receipt)
        candidates = {tuple(item[key] for key in fields): item for item in derive_items(snapshot, records, artifact)}
        # A previously acquired cue may now belong to a resolved trial and thus
        # be absent from derive_items. Retain its duplicate evidence without benefit.
        for identity, item in prior.items():
            if identity not in candidates and any(
                    item['prompt'] in record['item'] and item['cue'] in record['item'] for record in records):
                candidates[identity] = item
        links = []
        for identity, item in candidates.items():
            old = prior.get(identity)
            duplicate = old is not None or ident(list(identity)) in tried
            match = next(record for record in records
                         if item['prompt'] in record['item'] and item['cue'] in record['item']
                         and (old is not None or record['number'] == item['record_number']))
            evidence_id = f'{oid}:study-means:{ident(list(identity))}'
            link = {**dict(zip(fields, identity)), 'session': self.session, 'evidence_id': evidence_id,
                    'method': SOURCE_BOUND_RECALL, 'goal_kind': RECALL_EXCERPT,
                    'provisional': True, 'duplicate': duplicate,
                    'prospective_receipt_id': artifact['receipt_id'],
                    'prior_receipt_id': old.get('receipt_id') if old else None}
            self.event(evidence_id, oid, 'verified_study_cue',
                       {**link, 'source_line': match['source_line'],
                        'record_number': match['number'], 'item': match['item'],
                        'study_transition_id': None})
            links.append(link)
        return links

    @staticmethod
    def _planned_operation(work):
        phase, spec = work['phase'], work['spec']
        if phase == 'done':
            return None
        context = dict(task='numbered_inventory', phase=phase,
                       explicit_delimiter=spec['delimiter'] is not None, header=spec['header'] is not None)
        item = number = None
        if phase == 'process_row':
            cursor = work['cursor']
            raw = work['source_lines'][cursor]
            if not raw.strip():
                return None
            try:
                record = parse_inventory_row(work['first_record']+cursor, raw, InventoryWorkSpec(**spec))
            except ValueError:
                outcome = 'invalid_record'
            else:
                number = record.number
                item = ident([number, ' '.join(record.item.split())])
                outcome = 'checked_duplicate' if str(number) in work['records'] else 'encoded_record'
            operation = 'bind_numbered_record'
        elif phase == 'assemble_output':
            operation, outcome = 'assemble_numbered_output', 'assembled'
            item = work.get('source_digest')
        elif phase == 'create_destination':
            operation, outcome = 'write_owned_text', 'created'
            if work['output_text'] is not None:
                item = ident(['text', work['output_text']])
        else:
            operation = 'read_owned_text'
            outcome = None if phase == 'inspect_destination' else 'read'
            if phase in ('read_source', 'recheck_source', 'verify_source'):
                item = work.get('source_digest')
            elif work['output_text'] is not None:
                item = ident(['text', work['output_text']])
        return dict(operation=operation, context=context, outcome=outcome, object=item, number=number)

    @staticmethod
    def _observed_operation(step, planned, state):
        if not planned or planned['context']['phase'] != step['phase']:
            return None
        operation = planned['operation']
        if operation == 'bind_numbered_record':
            if 'number' in step and step['number'] == planned.get('number'):
                outcome = 'checked_duplicate' if step['duplicate'] else 'encoded_record'
            elif state['status'] == 'invalid_inventory':
                outcome = 'invalid_record'
            else:
                return None
        elif operation == 'assemble_numbered_output':
            if state['output_text'] is None:
                return None
            outcome = 'assembled'
        elif operation == 'write_owned_text':
            if step.get('action') != 'create':
                return None
            outcome = 'created' if step['exit_code'] == 0 else 'create_failed'
        else:
            if step.get('action') != 'read':
                return None
            if state['status'] in ('source_changed', 'destination_conflict', 'verification_failed'):
                outcome = state['status']
            elif step['exit_code'] == 0:
                outcome = 'read'
            elif step['phase'] == 'inspect_destination' and state['phase'] == 'recheck_source':
                outcome = 'destination_absent'
            else:
                outcome = 'read_failed'
        return dict(**{k:v for k,v in planned.items() if k not in ('outcome','object')},
                    outcome=outcome, object=step.get('source_digest') or planned['object'])

    def _choice_observation(self,row,work,state,now,personal,means_state):
        oid = row['id']
        prior=self.policy.session_feedback_at(self.session,'numbered_inventory',now)
        # The cursor and duplicate flags are observed inputs, never generated statements.
        progress={k:state[k] for k in ('phase','cursor')}
        progress['duplicate_rows']=sum(step.get('duplicate') is True for step in state['steps'])
        first_operation=next((step['action'] for step in state['steps'] if 'action' in step),None)
        if first_operation:
            progress['steps']=[{'action':first_operation}]
        progress['step_count']=len(state['steps'])
        progress['repeated_effort']=self.repeated_effort.forecast(self._planned_operation(work), now)
        if state['records']:
            links=self._study_means(oid, state, means_state)
            if links:
                progress['goal_links']=links
                progress['goal_link']=links[0]
        return dict(observation_id=f'{oid}:turn:{row["seq"]}',observed_at=now,
               attention=current_attention(self.c,self.session,now),personal=personal,reserve=self.resource(now),
               last_receipt=prior['receipt_id'] if prior else None,capacity_operations=self.capacity,
               recovery_seconds=self.recovery,source_id=oid,work_progress=progress,means_state=means_state,
               choice_interval_seconds=PERIOD_SECONDS if current_cycle() is not None else None)

    def _record_unified(self, offer, choice, observed, completed_at):
        if not offer:
            return None
        receipt_id = offer['basis']+':result'
        outcome = dict(action_id=offer['action_id'], source_id=choice['observation']['source_id'], targets=offer['targets'],
                       decision_id=choice['decision_id'], receipt_id=receipt_id, completed_at=completed_at,
                       **observed)
        if observed['effect'] in ('success','failure'):
            outcome['semantic_event'] = dict(scope=offer['scope'], relations=[
                dict(predicate='inventory_attempt_verified',
                     roles={'order':offer['order_id'],'attempt':offer['action_id']},
                     mode='observed', negative=observed['effect']=='failure')])
        self.c.execute('INSERT INTO resident_inventory_observations VALUES(?,?,?,?,?)',
                       (receipt_id,offer['order_id'],completed_at,'unified_result',encoded(outcome)))
        return outcome

    def _advance(self,row,now,*,offer=None):
        oid=row['id']
        work=self.executor._load(oid)
        state=self.executor._snapshot(work)
        goal=json.loads(row['goal'])
        personal, means_state=self.personal.observe_with_state(goal, now=now)
        key=f'{oid}:turn:{row["seq"]}'
        choice=self.policy.choice(oid,key)
        requested = 'work' if offer and offer['kind']=='inventory_work' else 'decline'
        if offer and choice and (choice.get('unified_action_id') != offer['action_id']
                                 or choice['decision'] != requested):
            return None
        if state['status']!='running' and not (offer and choice):
            self._complete(oid,state)
            return None
        if not choice:
            observation=self._choice_observation(row,work,state,now,personal,means_state)
            if offer:
                observation.update(selected_action=requested,unified_action_id=offer['action_id'])
            choice=self.policy.choose(oid,**observation)
            if choice is None:
                return None
        last_progress=personal.get('progress_transition_id') if personal else None
        last_choice=self.policy.choice(oid,f'{oid}:turn:{row["seq"]-1}') if row['seq'] else None
        offered_at=self.policy._order(self.c,oid)['offered_at']
        if last_progress and personal['progress_at']>=offered_at and last_progress!=row['last_receipt']:
            self.event(oid+':native:'+last_progress,oid,'native_progress',{'cursor':state['cursor'],
                'personal':personal,'preceding_choice':last_choice['decision_id'] if last_choice else None,
                'preceding_action':last_choice['decision'] if last_choice else None})
            with self.c:
                self.c.execute('UPDATE resident_inventory_agenda SET last_receipt=? WHERE id=?',(last_progress,oid))
        promise=choice['commitment_decision']
        if promise:
            word='作出了承诺' if promise['decision']=='commit' else '保留选择，尚未承诺'
            self.publish(oid,promise['commitment_id'],f'工位{word}。工单 {oid}',{'order_id':oid,'commitment':promise})
        action=choice['decision']
        cycle = current_cycle()
        observed_effort=None
        charge=0.
        with self.c:
            self.return_intention.review(oid, choice)
        if action=='decline':
            detail={'order_id':oid,'decision':action,'decision_id':choice['decision_id'],
                    'cursor':state['cursor'],'completed_steps':len(state['steps'])}
            if choice.get('withdrawn_commitment'):
                detail['withdrawn_commitment'] = choice['withdrawn_commitment']['commitment_id']
            self.event(key,oid,'declined',detail)
            self.publish(oid,key,f'工位决定停止承接这份工单。工单 {oid}',detail)
            with self.c:
                self.c.execute("UPDATE resident_inventory_agenda SET seq=seq+1,status='declined' WHERE id=?",(oid,))
                completed_at=time.time()
                self.return_intention.cancel(oid, 'declined', completed_at)
                return self._record_unified(offer,choice,dict(effect='declined',status='declined',actual=detail),
                                            completed_at)
        # After completion of a checkpoint, a crash may leave this selection to replay.
        # Verify the checkpoint index before attempting to move the cursor again.
        if action=='work':
            self.policy.authorize_selected_work(oid,decision_id=choice['decision_id'])
            before=choice['observation']['work_progress']['step_count']
            if len(state['steps'])==before:
                # The runner's bounded budget is per checkpoint. The agenda
                # stores durable operation evidence and charges independently.
                self.skill.runner.history.clear()
                state=self.executor.advance(oid)
            if len(state['steps'])!=before+1:
                raise RuntimeError('unexpected inventory checkpoint sequence')
            step=state['steps'][-1]
            effort=choice['observation']['work_progress'].get('repeated_effort', {})
            observed_effort=self._observed_operation(step, effort.get('evidence', {}).get('planned'), state)
            # Charge for recorded file operations only; a recovered step spends its budget once.
            charge=(1./self.capacity if 'action' in step else 0.)
            if charge:
                finished=step['finished_at']
                level=max(0.,self.resource(finished)-charge)
            delay=.35
        else:
            if not last_choice or last_choice['decision']!=action:
                word='为原有学习活动让出工作时间' if action=='personal' else '选择休息并保留工单'
                self.publish(oid,key,f'工位{word}。工单 {oid}',{'order_id':oid,'decision':action,'cursor':state['cursor']})
            delay=self.policy.POLICY['rest_horizon_seconds']
        with self.c:
            if cycle is not None and not offer:
                delay = PERIOD_SECONDS
            review_due=time.time()+delay
            review_cycle = cycle + 1 if cycle is not None and not offer else None
            self.c.execute('UPDATE resident_inventory_agenda SET seq=seq+1,next_at=?,review_cycle=? WHERE id=?',
                           (review_due,review_cycle,oid))
            if charge:
                self.c.execute("""INSERT OR IGNORE INTO resident_inventory_resource
                    (order_id,step,at,reserve,charge,observed_cycle) VALUES(?,?,?,?,?,?)""",
                               (oid,step['step_id'],finished,level,charge,cycle))
            if observed_effort:
                self.repeated_effort.record(oid, step, observed_effort)
            if action=='personal':
                self.return_intention.arm(oid, state, choice, goal, review_due, review_cycle)
            if offer:
                verified = state['verified'] if state['status'] != 'running' else None
                effect = 'progress' if verified is None else 'success' if verified else 'failure'
                if state['status'] == 'already_complete':
                    effect = 'observed'
                # The executor owns the file, read-back and progress journal.
                actual = {key: step[key] for key in ('step_id','phase','cursor_before','cursor_after',
                              'action','exit_code','source_digest','output_digest') if key in step}
                outcome = self._record_unified(offer,choice,dict(effect=effect,status=state['status'],
                                               verified=verified,actual=actual),step['finished_at'])
        if state['status']!='running':
            self._complete(oid,state)
        return outcome if offer else None

    def _complete(self,oid,result):
        order=self.policy.get(oid)
        choice=next(d for d in order['decisions'] if d['decision']=='accept')
        t=time.time()
        if not order['feedback']:
            self.policy.feedback(oid,decision_id=choice['decision_id'],receipt_id=oid+':result',
                outcome=result,observed_at=t,sensed=[float(result['verified']),self.resource(t)],
                observation_id=oid+':after')
        social=self.policy.snapshot(oid)
        detail={'order_id':oid,'verified':result['verified'],'status':result['status'],
                'fulfilled':bool(social['fulfillment'])}
        msg=(f'已读回并核验《{order["payload"]["destination"]}》。' if result['verified']
             else f'工位核验未通过。{result.get("error") or result["status"]}')
        self.publish(oid,oid+':final',msg,detail)
        with self.c:
            self.c.execute("UPDATE resident_inventory_agenda SET status='done' WHERE id=?",(oid,))
            self.return_intention.cancel(oid, 'completed', t)

