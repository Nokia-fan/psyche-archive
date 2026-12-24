"""Observe live cognition without making model calls or mutating product state.

This records evidence for later review; it does not certify feelings or growth.
Independent of the product process, so ordinary product reloads do not stop it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.service_monitor import request_json


def atomic(path,value):
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


def sample(out):
    checkpoint=out/'cursor.json'
    prior=json.loads(checkpoint.read_text(encoding='utf-8')) if checkpoint.exists() else {}
    cursor={**prior};events=[]
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        for table in ('kernel_transitions','inbound_events','outbound_messages','local_symbolization_calls'):
            last=cursor.get(table)
            if last is None:
                cursor[table]=c.execute('SELECT COALESCE(MAX(rowid),0) FROM '+table).fetchone()[0];continue
            columns={'kernel_transitions':'rowid,*','inbound_events':'rowid,event_id,sender_id,content,timestamp',
                'outbound_messages':'rowid,outbound_id,session_id,contact_id,content,status,platform_id,created_at',
                'local_symbolization_calls':'rowid,call_id,session_id,source_id,purpose,error,created_at'}[table]
            rows=c.execute('SELECT '+columns+' FROM '+table+' WHERE rowid>? ORDER BY rowid',(last,)).fetchall()
            events.extend({'table':table,**dict(row)} for row in rows)
            if rows:cursor[table]=rows[-1][0]
        states={r['session_id']:json.loads(r['kernel_json'] or '{}') for r in c.execute(
            "SELECT session_id,kernel_json FROM cognitive_sessions WHERE session_id LIKE 'sess_qq_1000000004_%'")}
        pending=[dict(r) for r in c.execute("SELECT source_id,session_id,text,error,attempts,retry_after FROM kernel_inputs WHERE status='pending'")]
        receipts=[dict(r) for r in c.execute("SELECT outbound_id,status,platform_id FROM outbound_messages WHERE updated_at>?",(prior.get('receipt_at',time.time()),))]
        cursor['receipt_at']=time.time()
    state_file=out/'latest-kernel.json'
    old=json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
    if not old:atomic(out/'baseline-kernel.json',states)
    changes={}
    for session,state in states.items():
        previous=old.get(session,{})
        if state==previous:continue
        delta={}
        for field in ('assertions','relations','needs','contact_experiences'):
            before=previous.get(field,[]);after=state.get(field,[])
            delta[field]={'before_count':len(before),'after_count':len(after),
                'added_or_changed':[v for v in after if v not in before]}
        for field in ('self_id','persona_source','dialogue','dialogue_closures','ongoing_attention','primary'):
            if previous.get(field)!=state.get(field):delta[field]={'before':previous.get(field),'after':state.get(field)}
        changes[session]=delta
    runtime=request_json('http://127.0.0.1:8000/api/runtime/status')
    live=request_json('http://127.0.0.1:8000/api/state')['state']
    record={'observed_at':time.time(),'pid':runtime['pid'],'loaded_source_fingerprint':runtime['loaded_source_fingerprint'],
        'events':events,'kernel_changes':changes,'receipt_updates':receipts,'pending_inputs':pending,
        'live_affect':{k:live.get(k) for k in ('id_state','superego_state','memory_vault')},
        'primary_configured':{s:bool(v.get('primary')) for s,v in states.items()}}
    encoded=json.dumps(record,ensure_ascii=False,separators=(',',':'))
    # Evidence is written first. Interrupted checkpoints can duplicate a sample;
    # source IDs and transition IDs remain available for deduplication.
    with (out/'observations.jsonl').open('a',encoding='utf-8') as f:f.write(encoded+'\n')
    atomic(state_file,states);atomic(checkpoint,cursor)
    atomic(out/'status.json',{'pid':os.getpid(),'checked_at':time.time(),'product_pid':runtime['pid'],
        'last_error':None,'events':len(events),'changed_sessions':list(changes),
        'model_calls_enabled':runtime.get('model_calls'),'model_calls_by_observer':0,
        'product_writes_by_observer':0,'record_sha256':hashlib.sha256(encoded.encode()).hexdigest()})
    return {'events':len(events),'changed_sessions':list(changes)}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--watch',action='store_true')
    args=parser.parse_args();out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=True)
    while True:
        try:
            result=sample(out);print(json.dumps(result),flush=True)
        except Exception as exc:
            atomic(out/'status.json',{'pid':os.getpid(),'checked_at':time.time(),'last_error':type(exc).__name__+':'+str(exc)})
            if not args.watch:raise
        if not args.watch:break
        time.sleep(30)


if __name__=='__main__':main()
