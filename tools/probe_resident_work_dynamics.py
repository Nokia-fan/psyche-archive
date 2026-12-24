"""Send explicit, recorded conditions to the existing web service; never generate choices."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import time
from urllib.request import Request,urlopen
from uuid import uuid4

from tools.phi_experiment_record import RESIDENT, ExperimentRecord, PsycheDatabase
from psyche.resident_personal_activity import ResidentPersonalActivity


def append(root,name,row):
    with (root/name).open('a',encoding='utf8') as f:
        f.write(json.dumps(row,ensure_ascii=False)+'\n')


def post(root,key,text):
    oid=str(uuid4())
    row={'key':key,'request_id':oid,'text':text,'sent_at':time.time()}
    append(root,'requests.jsonl',row)
    req=Request('http://127.0.0.1:8776/api/input',data=json.dumps({'request_id':oid,'text':text}).encode(),
                headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=30) as response:
        append(root,'acks.jsonl',{'key':key,'receipt':json.load(response)})
    return oid


def prepare(root,label,n,*,include_creative=False):
    db=PsycheDatabase(str(RESIDENT/'db/psyche_history.db'))
    try:
        memory=ExperimentRecord(db)
        goal=ResidentPersonalActivity(db,memory.session).latest_goal(include_creative=include_creative)
        if not goal:
            raise ValueError('no grounded personal study found')
        tag=root.name[-8:]+label
        fixture=dict(source='原件'+tag+'.txt',destination='交付'+tag+'.txt',goal=goal,label=label,lines=n)
        # In both matched files half the lines repeat, with identical identifier order.
        # The study-index version contains the actual retained exercise's cue, never its answer.
        entries=[f'{i+1:03d} '+(f'{goal["title"]} {goal["prompt"]} 条目{i+1}' if label=='学习索引'
                              else f'资料柜 条目{i+1}') for i in range((n+1)//2)]
        rows=(entries+entries)[:n]
        random.Random(1131).shuffle(rows)
        body='\n'.join(rows)+'\n'
        p=subprocess.run([sys.executable,'-B','-m','tools.text_file_cli','--root',str(RESIDENT/'workspace/text-file-desk'),
                          'create',fixture['source'],body],capture_output=True,encoding='utf8',timeout=12)
        if p.returncode:raise RuntimeError(p.stderr)
        fixture['original']=body
        append(root,'fixtures.jsonl',fixture)
        memory.append('操作者创建了未排序的受管原件。','fixture',run=root.name,details=fixture)
        return fixture
    finally:
        db.close()


def urge_during_observed_choice(root,label,oid):
    """One external intervention, conditional on a live choice with the same available goal."""
    db_file=RESIDENT/'db/psyche_history.db'
    deadline=time.monotonic()+240
    with closing(sqlite3.connect(db_file.resolve().as_uri()+'?mode=ro',uri=True)) as conn:
        while time.monotonic()<deadline:
            row=conn.execute("""SELECT a.status,a.session,a.goal,(SELECT c.body FROM work_conflict_choices c
                              WHERE c.order_id=a.id ORDER BY c.seq DESC LIMIT 1)
                              FROM resident_inventory_agenda a WHERE a.id=?""",(oid,)).fetchone()
            if row:
                status,session,pinned,body=row
                if status in ('done','declined','error'):
                    return
                decision=json.loads(body) if body else {}
                if decision.get('decision')=='personal':
                    goal=ResidentPersonalActivity(db_file,session).observe(json.loads(pinned))
                    if goal.get('available') and goal['id']==decision['observation']['personal']['id']:
                        control=post(root,label+' control','加急催办库存工单 '+oid)
                        append(root,'overlap-intervention.jsonl',dict(order_id=oid,control=control,
                               previous_choice=decision['decision_id'],goal=goal,observed_at=time.time()))
                        return
            time.sleep(.2)
    raise TimeoutError('The open order has not provided a personal choice in the observation window.')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('directory',type=Path)
    ap.add_argument('label')
    ap.add_argument('--lines',type=int,default=30)
    ap.add_argument('--control')
    ap.add_argument('--promise',action='store_true')
    ap.add_argument('--urge-at-personal',action='store_true',help='Send one urgent message when a previously chosen personal activity is still available.')
    args=ap.parse_args()
    root=args.directory
    if args.control:
        requests=[json.loads(x) for x in (root/'requests.jsonl').read_text(encoding='utf8').splitlines()]
        oid=next(x['request_id'] for x in requests if x['key']==args.label)
        text=args.control.replace('工单号',oid)
        print(post(root,args.label+' control',text))
    else:
        f=prepare(root,args.label,args.lines,include_creative=args.urge_at_personal)
        text=f'请整理库存清单《{f["source"]}》，按编号排序去重，结果另存《{f["destination"]}》。接不接由你决定。'
        if args.promise:
            text+='愿不愿意承诺完成，由你决定。'
        oid=post(root,args.label,text)
        print(oid,flush=True)
        if args.urge_at_personal:
            urge_during_observed_choice(root,args.label,oid)


if __name__=='__main__':
    main()
