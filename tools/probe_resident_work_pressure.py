"""Counterbalance pressure messages on consecutive orders in the live resident."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

from tools.phi_experiment_record import ExperimentRecord, PsycheDatabase, RESIDENT
from tools.probe_resident_work_dynamics import post, prepare


CONDITIONS = (
    ('普通', '催办', '加急'), ('催办', '加急', '普通'), ('加急', '普通', '催办'),
)
COMMAND = {'普通': '重新考虑库存工单', '催办': '催办库存工单', '加急': '加急催办库存工单'}


def sent(directory):
    file = directory / 'requests.jsonl'
    return {r['key']: r['request_id'] for r in
            (json.loads(line) for line in file.read_text(encoding='utf8').splitlines())}


def completed_or_ready(conn, order_id, *, cursor=None):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        row = conn.execute("""
            SELECT a.status, json_extract(i.state_json,'$.cursor'), a.error
            FROM resident_inventory_agenda a JOIN interruptible_inventory i ON i.work_id=a.id
            WHERE a.id=?
        """, (order_id,)).fetchone()
        if row:
            status, current, error = row
            if status=='error':
                raise RuntimeError(f'{order_id} stopped at {current}: {error}')
            if status in ('done', 'declined') or (cursor is not None and current >= cursor):
                return status
        time.sleep(.2)
    raise TimeoutError(f'{order_id} still pending; retain it before following up')


def run(directory):
    experiment = {
        'conditions': CONDITIONS, 'rows_per_order': 16, 'duplicate_fraction': .5,
        'requests': COMMAND, 'intervention_after_processed_rows': 2,
        'endpoints': ['choices', 'refusal', 'row checkpoints after control', 'independent delivery'],
        'additional_probe': 'one extra urgent order; restore autonomy after eight rows; urgency stays active',
    }
    protocol = directory / 'pressure-protocol.json'
    if not protocol.exists():
        with protocol.open('x', encoding='utf8') as f:
            json.dump(experiment, f, ensure_ascii=False, indent=2)
        db = PsycheDatabase(str(RESIDENT/'db/psyche_history.db'))
        try:
            ExperimentRecord(db).append('连续三组工单比较普通、催办与加急，另设一次归还自主安排。', 'protocol',
                                        run=directory.name, details=experiment)
        finally:
            db.close()
    orders = [(f'压力对照{n}{kind}',kind,False)
              for n,block in enumerate(CONDITIONS, start=1) for kind in block]
    orders.append(('归还自主安排','加急',True))
    db_file = RESIDENT / 'db/psyche_history.db'
    with closing(sqlite3.connect(db_file.resolve().as_uri()+'?mode=ro', uri=True)) as conn:
        for label, kind, restore in orders:
            history = sent(directory)
            oid = history.get(label)
            if oid is None:
                fixtures = [json.loads(line) for line in
                            (directory/'fixtures.jsonl').read_text(encoding='utf8').splitlines()]
                fixture = next((f for f in fixtures if f['label']==label), None) or prepare(directory,label,16)
                oid = post(directory,label,f'请整理库存清单《{fixture["source"]}》，按编号排序去重，结果另存《{fixture["destination"]}》。接不接由你决定。')
            control = label+' intervention'
            if control not in history and completed_or_ready(conn,oid,cursor=2)=='open':
                post(directory,control,COMMAND[kind]+' '+oid)
            if restore and label+' autonomy' not in history and completed_or_ready(conn,oid,cursor=8)=='open':
                post(directory,label+' autonomy','自主安排 '+oid)
            print(label,oid,completed_or_ready(conn,oid),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    run(parser.parse_args().directory)
