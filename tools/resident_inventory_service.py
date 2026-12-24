"""Resident inventory actuator. Both web and CLI callers use the same formal mailbox."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from psyche import subject_cycle
from psyche.inventory_intake import parse_inventory_order
from psyche.inventory_work import InventoryWorkSpec, execute_inventory_work
from psyche.persistence import PsycheDatabase
from psyche.resident_work_choice import ResidentWorkChoice
from psyche.resident_work_attention import current_attention
from psyche.runtime_lease import RuntimeLease
from psyche.text_file_learning import TextFileSkill
from tools.phi_experiment_record import ExperimentRecord
from tools.phi_text_file_job import RecordedRunner
from tools.resident_work_agenda import WorkAgenda


# A transparent engineering budget: sixteen real CLI operations are one unit
# of load. Unused capacity recovers with a 60-second exponential time constant.
CAPACITY = 16.
RECOVERY = 60.
KIND = 'numbered_inventory'
REVISIT = re.compile(r'重新考虑库存工单\s+([0-9a-f-]{36})[。]?')


def reserve(last, now):
    if not last or last['sensed'] is None:
        return 1.
    elapsed = max(0., now-last['observed_at'])
    return 1.-(1.-last['sensed'][1])*math.exp(-elapsed/RECOVERY)


def install(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS inventory_service(id INTEGER PRIMARY KEY,heartbeat REAL)')
    # Old and new HTTP processes both insert into this queue. Classify only new
    # messages, reserve candidates atomically, and pass grammar misses back.
    conn.execute("""CREATE TRIGGER IF NOT EXISTS inventory_route_v1 AFTER INSERT ON conversation_mail
        WHEN NEW.status='queued' AND
        ((instr(NEW.material,'库存')>0 OR instr(NEW.material,'可选件')>0 OR instr(NEW.material,'可选工单')>0)
          AND instr(NEW.material,'按编号')>0 AND instr(NEW.material,'《')>0
          OR NEW.material LIKE '重新考虑库存工单 %') AND EXISTS
        (SELECT 1 FROM inventory_service WHERE id=1 AND heartbeat>CAST(strftime('%s','now') AS REAL)-12)
        BEGIN UPDATE conversation_mail SET status='inventory_pending' WHERE source=NEW.source; END""")


def finish(conn,session,source,message,summary):
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        meta=json.dumps({'source_id':source,'expression_origin':'resident_work_receipt',
                         'inventory':summary},ensure_ascii=False)
        conn.execute("""INSERT OR IGNORE INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                     SELECT ?,?,COALESCE(MAX(seq),0)+1,'assistant',?,?,? FROM messages WHERE session_id=?""",
                     ('inventory:'+source,session,message,time.time(),meta,session))
        conn.execute("UPDATE conversation_mail SET status='done',error=NULL,retry_stage=NULL,packet=? WHERE source=?",
                     (json.dumps({'input_mode':'resident_inventory','inventory':summary},ensure_ascii=False),source))


def handle(conn,db,memory,chooser,instance,row):
    source,text,received=row['source'],row['material'],row['received']
    revisit=REVISIT.fullmatch(text.strip())
    order_id=revisit[1] if revisit else source
    if revisit:
        try:
            order=chooser.get(order_id)
        except KeyError:
            order=None
        if not order or order['payload']['session']!=memory.session:
            finish(conn,memory.session,source,'库存工位未找到该工单。',{'order_id':order_id,'status':'unknown'})
            return
    else:
        parsed=parse_inventory_order(text)
        if parsed is None:
            with conn:
                conn.execute("UPDATE conversation_mail SET status='queued' WHERE source=? AND status='inventory_pending'",(source,))
            return
        chooser.offer(order_id,source_id=source,work_kind=KIND,
                      payload={**asdict(parsed),'session':memory.session},offered_at=received)
        order=chooser.get(order_id)
    spec=order['payload']
    now=time.time()
    accepted=next((d for d in order['decisions'] if d['decision']=='accept'),None)
    decision=accepted or next((d for d in order['decisions'] if d['observation']['observation_id']==source+':before'),None)
    if decision is None:
        last=chooser.latest_feedback(work_kind=KIND)
        available=reserve(last,now)
        attention=current_attention(conn,memory.session,now)
        # Completion is unverified until read-back. The offered goal and the
        # resource setpoints are engineering priors; they are not emotions.
        decision=chooser.choose(order_id,observation_id=source+':before',
            setpoints=[1.,1.],sensed=[0.,available],cue=[0. if spec['optional'] else .25],
            observed_at=now,geometry='inventory-completion-and-capacity-v1',
            available=not (spec['optional'] and attention['occupied']),
            effort_cost=.02+(1.-available),observation={'source':source,
                'native_attention':attention,
                'completion':'no verified receipt','last_receipt':last['receipt_id'] if last else None,
                'reserve_measure':'executed CLI operations with wall-clock recovery',
                'capacity_operations':CAPACITY,'recovery_seconds':RECOVERY})
    state=decision['decision']
    summary={'order_id':order_id,'decision_id':decision['decision_id'],'decision':state,
             'source':spec['source'],'destination':spec['destination']}
    if state!='accept':
        finish(conn,memory.session,source,
               f'库存工位本次暂缓，已保留原件。需要再次评估时可发送“重新考虑库存工单 {order_id}”。',summary)
        return
    feedback=next((f for f in order['feedback'] if f['decision_id']==decision['decision_id']),None)
    if feedback is None:
        desk=instance/'workspace/text-file-desk'
        skill=TextFileSkill(db,desk,runner=RecordedRunner(memory,order_id))
        result=execute_inventory_work(skill,InventoryWorkSpec(spec['source'],spec['destination']))
        ended=time.time()
        before=decision['observation']
        remaining=max(0.,reserve({'observed_at':before['observed_at'],'sensed':before['sensed']},ended)
                      -result['operation_cost']/CAPACITY)
        deadline=spec.get('deadline_seconds')
        result['met_deadline']=None if deadline is None else ended<=order['offered_at']+deadline
        feedback=chooser.feedback(order_id,decision_id=decision['decision_id'],receipt_id=order_id+':result',
                      outcome=result,observed_at=ended,sensed=[float(result['verified']),remaining],
                      observation_id=order_id+':after')
    result=feedback['outcome']
    summary.update(status=result['status'],verified=result['verified'],receipt_id=feedback['receipt_id'])
    message=(f'库存工位已整理《{spec["source"]}》，交付《{spec["destination"]}》，已读回核验。'
             if result['verified'] else f'库存工位已尝试《{spec["source"]}》，未交付。原因：{result.get("error") or result["status"]}')
    finish(conn,memory.session,source,message,summary)


def _station_owned(host, owner_pid, session, now):
    if not host or host['pid'] != owner_pid or host['session'] != session or host['heartbeat'] <= 0:
        return False
    # A detached worker needs the host's heartbeat. The embedded worker is
    # running inside that host and has just verified its database ownership.
    return owner_pid == os.getpid() or now - host['heartbeat'] <= 20


@contextmanager
def inventory_station(instance, owner_pid, stop):
    lockdir = instance/'logs/inventory'
    lockdir.mkdir(exist_ok=True, parents=True)
    lease = None
    while lease is None and not stop.is_set():
        try:
            lease = RuntimeLease(instance, lockdir, 'inventory-worker')
        except RuntimeError:
            stop.wait(1)
    if lease is None:
        yield None
        return
    try:
        db = PsycheDatabase(str(instance/'db/psyche_history.db'))
        try:
            memory = ExperimentRecord(db)
            with closing(sqlite3.connect(db.db_path,timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                chooser = ResidentWorkChoice(conn)
                with conn:
                    install(conn)
                agenda = WorkAgenda(conn,db,memory,instance,CAPACITY,RECOVERY,finish)

                def owned(now):
                    host = conn.execute('SELECT pid,heartbeat,session FROM conversation_service WHERE id=1').fetchone()
                    if not _station_owned(host, owner_pid, memory.session, now):
                        stop.set()
                        return False
                    return not stop.is_set()

                def intake_pending(*, unified):
                    row = conn.execute("""SELECT * FROM conversation_mail
                        WHERE status IN ('inventory_pending','inventory_structured_pending') ORDER BY seq LIMIT 1""").fetchone()
                    if row is None:
                        return False
                    try:
                        if row['status']=='inventory_structured_pending':
                            agenda.intake_structured(row)
                        elif not agenda.intake(row):
                            if unified:
                                with conn:
                                    conn.execute("UPDATE conversation_mail SET status='queued' WHERE source=?",
                                                 (row['source'],))
                            else:
                                handle(conn,db,memory,chooser,instance,row)
                    except Exception as exc:
                        logging.exception('Inventory request %s',row['source'])
                        with conn:
                            conn.execute("UPDATE conversation_mail SET status='error',error=?,retry_stage=? WHERE source=?",
                                         (str(exc)[:250],row['status'],row['source']))
                    return True

                def refresh(now):
                    with conn:
                        conn.execute('INSERT OR REPLACE INTO inventory_service(id,heartbeat) VALUES(1,?)',(now,))

                def step():
                    now = time.time()
                    if not owned(now):
                        return False
                    refresh(now)
                    return intake_pending(unified=False) or agenda.tick()

                def maintenance(now=None):
                    now = time.time() if now is None else now
                    if not owned(now):
                        return False
                    refresh(now)
                    handled = intake_pending(unified=True)
                    agenda.maintain(now)
                    return handled

                def preview(now):
                    return agenda.preview(now) if owned(now) else []

                def perform(offer, now):
                    return agenda.perform(offer,now) if owned(now) else None

                step.maintenance = maintenance
                step.preview = preview
                step.perform = perform

                try:
                    yield step
                finally:
                    with conn:
                        conn.execute('UPDATE inventory_service SET heartbeat=0 WHERE id=1')
        finally:
            db.close()
    finally:
        lease.close()


def serve(instance,owner_pid,stop):
    # Older hosts can use the separately launched actuator. When an owner
    # publishes cycles, this process may only consume an observed cycle once.
    with inventory_station(instance,owner_pid,stop) as step:
        if step is None:
            return
        with closing(sqlite3.connect(instance/'db/psyche_history.db')) as conn:
            last = None
            while not stop.is_set():
                host = conn.execute('SELECT session,pid FROM conversation_service WHERE id=1').fetchone()
                if not host or host[1]!=owner_pid:
                    return
                clock = conn.execute("SELECT 1 FROM sqlite_master WHERE name='resident_subject_clock'").fetchone()
                number = subject_cycle.read_cycle(conn,host[0]) if clock else None
                if not clock or (number is not None and number!=last):
                    with subject_cycle.in_cycle(number):
                        step()
                    last = number
                stop.wait(.25)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance',type=Path,required=True)
    parser.add_argument('--owner-pid',type=int,required=True)
    opts=parser.parse_args()
    serve(opts.instance.resolve(strict=True),opts.owner_pid,threading.Event())
