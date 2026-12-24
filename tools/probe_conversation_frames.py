"""Replay the resident scheduling loop on an isolated snapshot and record every frame."""
import argparse
from collections import Counter
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from tools.blackbox_cognition import Subject


def run(snapshot, output, start, seconds):
    output.mkdir(parents=True, exist_ok=False)
    target = output / 'db' / 'psyche_history.db'
    target.parent.mkdir()
    with closing(sqlite3.connect(snapshot.resolve().as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    subject = Subject(output)
    try:
        rt = ConversationRuntime(subject.k, subject.session, None, None)
        elapsed = 0.
        frames = []
        tick = rt.tick
        native = subject.k.native_dialogue.step
        cycle = rt.core.cycle.step
        def observed(fn, field, *args, **kwargs):
            result = fn(*args, **kwargs)
            frames[-1][field] = result.get('action') if result else None
            return result
        def frame():
            nonlocal elapsed
            frames.append(dict(at=round(elapsed,3)))
            result = tick()
            # Same nominal processing time on every pass in both implementations.
            elapsed += .02
            if elapsed >= seconds:
                rt.stop.set()
            return result
        def wait(delay):
            nonlocal elapsed
            frames[-1]['wait'] = round(delay,3)
            elapsed += delay
            if elapsed >= seconds:
                rt.stop.set()
            return False
        with rt.mail.connection() as db:
            marker = db.execute('select coalesce(max(rowid),0) from kernel_transitions').fetchone()[0]
            msg = db.execute('select coalesce(max(rowid),0) from messages').fetchone()[0]
        with ExitStack() as stack:
            for name, fn in [('time.time',lambda:start+elapsed),('time.monotonic',lambda:elapsed)]:
                stack.enter_context(patch(name,fn))
            rt.core.cycle.clock = lambda:start+elapsed
            stack.enter_context(patch.object(rt, '_run_language', lambda:None))
            stack.enter_context(patch.object(rt.wake, 'wait', wait))
            stack.enter_context(patch.object(rt, 'tick', frame))
            stack.enter_context(patch.object(subject.k.native_dialogue, 'step', lambda *a,**kw:observed(native,'dialogue',*a,**kw)))
            stack.enter_context(patch.object(rt.core.cycle, 'step', lambda **kw:observed(cycle,'reasoning',**kw)))
            rt.run()
        with rt.mail.connection() as db:
            transitions=[dict(at=round(row[0]-start,3),kind=row[1],detail=json.loads(row[2])) for row in db.execute(
                'select created_at,kind,detail_json from kernel_transitions where rowid>? order by rowid',(marker,))]
            messages=[dict(at=round(row[0]-start,3),text=row[1],metadata=json.loads(row[2])) for row in db.execute(
                "select timestamp,content,metadata_json from messages where rowid>? and role='assistant' order by rowid",(msg,))]
        counts = dict(frames=len(frames),empty=sum(not f.get('dialogue') and not f.get('reasoning') for f in frames),
                      reasoning_checks=sum('reasoning' in f for f in frames),messages=len(messages),
                      transitions=dict(Counter(t['kind'] for t in transitions)))
        report = dict(start=start,seconds=seconds,counts=counts,frames=frames,transitions=transitions,messages=messages)
        (output/'frames.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(counts)
    finally:
        subject.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshot',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--start',type=float,required=True)
    p.add_argument('--seconds',type=int,default=900)
    args=p.parse_args()
    run(args.snapshot,args.output,args.start,args.seconds)
