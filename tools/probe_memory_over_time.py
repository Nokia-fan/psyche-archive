"""Follow the native Web conversation across quiet days on a copied database."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from psyche.grounded_reasoning import reference_catalog
from tools.blackbox_cognition import Subject


def observe(source, folder, start, hours, *, attention_persistence=None):
    if attention_persistence is not None and not 0<=attention_persistence<=1:
        raise ValueError('attention_persistence must be between zero and one')
    folder.mkdir(parents=True, exist_ok=False)
    target = folder/'instance/db/psyche_history.db'
    target.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    subject = Subject(folder/'instance')
    try:
        if attention_persistence is not None:
            subject.orch.ego.personality.attention_persistence = attention_persistence
        rt = ConversationRuntime(subject.k, subject.session, None, None)
        wall = time.perf_counter()
        elapsed = 0
        with rt.mail.connection() as db:
            marker = db.execute('SELECT coalesce(max(rowid),0) FROM kernel_transitions').fetchone()[0]
            msg_marker = db.execute('SELECT coalesce(max(rowid),0) FROM messages').fetchone()[0]
        initial = rt.core.cycle.state(rt.session)
        with rt.mail.connection() as db:
            born = dict(db.execute('SELECT source,received FROM reasoning_inbox WHERE session=?',(rt.session,)))
        profiles = []
        with patch('time.time',lambda:start+elapsed), patch('time.monotonic',lambda:float(elapsed)), rt.mail.connection() as db:
            rt.core.cycle.clock = time.time
            for hour in range(1,hours+1):
                until = hour*3600
                while elapsed < until:
                    rt.tick()
                    elapsed = min(until,elapsed+(5 if hour==1 else 35))
                rows = db.execute('SELECT rowid,kind,detail_json,created_at FROM kernel_transitions WHERE rowid>? ORDER BY rowid',(marker,)).fetchall()
                messages = db.execute('SELECT rowid,role,content,metadata_json,timestamp FROM messages WHERE rowid>? ORDER BY rowid',(msg_marker,)).fetchall()
                marker = rows[-1][0] if rows else marker
                msg_marker = messages[-1][0] if messages else msg_marker
                focus = []
                for row in rows:
                    if row['kind']=='quiet_memory_shifted':
                        event = json.loads(row['detail_json']).get('focus')
                        if event:
                            event['elapsed']=round(event['at']-start,2)
                            ages=[(event['at']-born[s])/3600 for s in event['sources'] if s in born]
                            event['oldest_source_hours']=round(max(ages),3) if ages else None
                            focus.append(event)
                new = [{'elapsed':round(m['timestamp']-start,2),'role':m['role'],'text':m['content'],
                        'meta':json.loads(m['metadata_json'] or '{}')} for m in messages]
                profiles.append(dict(hour=hour, focus=focus,messages=new, transitions=dict(Counter(r['kind'] for r in rows))))
                if hour in (1,6,24,72,hours):
                    state = rt.core.cycle.state(rt.session)
                    report = dict(clock='controlled',start=start,hours=hour,source=str(source),
                                  wall_seconds=time.perf_counter()-wall,
                                  unchanged_archive=initial['memories']==state['memories'],
                                  initial_propositions=len(initial['memories']),
                                  new_reasoned_heads=sorted(set(state['expressions'])-set(initial['expressions'])),profile=profiles)
                    (folder/f'{hour}h.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
                    print(hour,'hours,',sum(len(p['focus']) for p in profiles),'recalls',flush=True)
    finally:
        subject.close()


def remind(source,folder,start):
    from tools.probe_repeated_memory import material

    folder.mkdir(parents=True,exist_ok=False)
    results={}
    for arm,label in [('related','石英钟'),('unrelated','橙盒'),('quiet',None)]:
        run=folder/arm
        p=run/'db/psyche_history.db'
        p.parent.mkdir(parents=True)
        with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(p)) as dst:
            src.backup(dst)
        s=Subject(run)
        try:
            rt=ConversationRuntime(s.k,s.session,None,None)
            cycle=rt.core.cycle
            archived=cycle.state(s.session)
            world='时间计量'
            with rt.mail.connection() as c:
                marker=c.execute('SELECT max(rowid) FROM kernel_transitions').fetchone()[0]
                receipt_count=c.execute("SELECT count(*) FROM actions WHERE status='success' AND tool_name='read_file'").fetchone()[0]
                anchor=c.execute("SELECT source_id FROM kernel_inputs WHERE session_id=? AND origin='external' ORDER BY created_at DESC LIMIT 1",(s.session,)).fetchone()[0]
            state=s.k.state(s.session)
            activity=s.k.recall.activity(state,dict(subject=state['self_id'],source_id=anchor))
            text=''
            graph={}
            if label:
                text,graph=material(label,'贴着','新标签',reference_catalog(archived,world,start))
            with patch('time.time',lambda:start+t),patch('time.monotonic',lambda:float(t)),patch(
                    'psyche.kernel_reasoning_cycle.read_information',return_value=dict(status='recorded',graph=graph)):
                t=0
                cycle.clock=time.time
                if label:
                    cycle.admit(s.session,'reminder-'+arm,text,'external','test-reader',world)
                for t in range(0,600,2):
                    rt.tick()
            with rt.mail.connection() as c:
                rows=c.execute("SELECT detail_json FROM kernel_transitions WHERE rowid>? AND kind='quiet_memory_shifted' ORDER BY rowid",(marker,)).fetchall()
            focus=[e for r in rows if (e:=json.loads(r[0]).get('focus'))]
            results[arm]=dict(material=text,focus=focus,old_memories_recalled=[e['quote'] for e in focus if e['id'] in archived['memories']],
                              receipts=receipt_count,activity_evidence=activity)
        finally:
            s.close()
    (folder/'report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--start',type=float,required=True)
    parser.add_argument('--hours',type=int,default=168)
    parser.add_argument('--remind',action='store_true')
    parser.add_argument('--attention-persistence',type=float)
    args=parser.parse_args()
    if args.remind:
        remind(args.source,args.folder,args.start)
    else:
        observe(args.source,args.folder,args.start,args.hours,attention_persistence=args.attention_persistence)
