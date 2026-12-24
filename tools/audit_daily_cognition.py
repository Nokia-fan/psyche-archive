"""Read-only, source-linked audit of live conversation and persisted cognition."""
import json
from pathlib import Path
import sqlite3
import sys
import time
from collections import Counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.service_monitor import request_json


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def state_rows(conn):
    return {r['session_id']:json.loads(r['kernel_json'] or '{}') for r in conn.execute(
        "SELECT session_id,kernel_json FROM cognitive_sessions WHERE session_id LIKE 'sess_qq_1000000004_%'")}


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    baseline=Path(sys.argv[2]).resolve()
    start=read(ROOT/'runtime_data/daily-dialogue-deployment/before.json')['started_at']
    # A SQLite read transaction gives all database reads the same WAL snapshot.
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c,sqlite3.connect(baseline.as_uri()+'?mode=ro',uri=True) as b:
        c.row_factory=b.row_factory=sqlite3.Row;c.execute('BEGIN')
        before=state_rows(b);after=state_rows(c);changes={}
        for session,state in after.items():
            prior=before.get(session,{})
            delta={}
            for name in ('assertions','relations','needs','contact_experiences'):
                old=prior.get(name,[]);new=state.get(name,[])
                delta[name]={'before_count':len(old),'after_count':len(new),
                    'added_or_changed':[v for v in new if v not in old]}
            delta['identity']={'before':prior.get('self_id'),'after':state.get('self_id'),
                'persona_unchanged':prior.get('persona_source')==state.get('persona_source')}
            delta['primary']={'configured_before':bool(prior.get('primary')),'configured_after':bool(state.get('primary')),
                'traces_before':len(prior.get('primary',{}).get('traces',[])),
                'traces_after':len(state.get('primary',{}).get('traces',[]))}
            delta['dialogue']={'before':prior.get('dialogue'),'after':state.get('dialogue')}
            changes[session]=delta
        incoming=[dict(r) for r in c.execute('SELECT event_id,sender_id,content,timestamp FROM inbound_events WHERE timestamp>=? ORDER BY timestamp',(start,))]
        outgoing=[dict(r) for r in c.execute('SELECT outbound_id,session_id,contact_id,content,status,platform_id,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(start,))]
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute('SELECT * FROM kernel_transitions WHERE created_at>=? ORDER BY created_at',(start,))]
        for t in transitions:t.pop('detail_json',None)
        calls=[dict(r) for r in c.execute('SELECT call_id,caller,status,prompt_tokens,completion_tokens,error_message,timestamp FROM model_calls WHERE timestamp>=?',(start,))]
        chains=[]
        for event in incoming:
            eid=event['event_id'];needs=[n for s in after.values() for n in s.get('needs',[]) if n.get('source_id')==eid]
            selected=[t for t in transitions if t['kind']=='meaning_expression_selected' and t['detail'].get('need_id') in {n['id'] for n in needs}]
            chains.append({**event,'claims':[a for s in after.values() for a in s.get('assertions',[]) if a.get('source_id')==eid],
                'needs':needs,'selected_frames':selected,'attachment_observations':[s['attachments'][eid] for s in after.values() if eid in s.get('attachments',{})]})
    legacy_before=read(baseline.parent/'psyche_state.json');legacy_after=read(ROOT/'psyche/psyche_state.json')
    legacy={k:{'changed':legacy_before.get(k)!=legacy_after.get(k),'before':legacy_before.get(k),'after':legacy_after.get(k)}
        for k in ('personality','id_state','superego_state','memory_vault','objet_petit_a','signifier_graph')}
    inputs=sum(r['prompt_tokens'] or 0 for r in calls);outputs=sum(r['completion_tokens'] or 0 for r in calls)
    report={'captured_at':time.time(),'since':start,'baseline':str(baseline),'runtime':request_json('http://127.0.0.1:8000/api/runtime/status'),
        'live_state':request_json('http://127.0.0.1:8000/api/state')['state'],
        'sessions':changes,'legacy_state':legacy,'transition_counts':dict(Counter(t['kind'] for t in transitions)),
        'billing':{'calls':len(calls),'input_tokens':inputs,'output_tokens':outputs,'total_tokens':inputs+outputs,
            'estimated_cny':(inputs*.35+outputs*1.4)/1e6,'basis':'historical user rates; not provider invoice',
            'zero_usage_records':[r for r in calls if not r['prompt_tokens'] and not r['completion_tokens']]},
        'claim_limits':['State additions alone do not establish growth; inspect source, subsequent frame and actual receipt.',
            'Absent primary configuration means no live preverbal learning evidence, regardless of isolated test results.',
            'Legacy JSON and DB are read separately; their timestamps may differ.']}
    for name,value in [('report',report),('chains',chains),('outgoing',outgoing),('transitions',transitions),('kernel-before',before),('kernel-after',after)]:
        (out/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'incoming':len(incoming),'outgoing':len(outgoing),'billing':report['billing'],
        'primary':{s:d['primary'] for s,d in changes.items()}},ensure_ascii=False))


if __name__=='__main__':main()
