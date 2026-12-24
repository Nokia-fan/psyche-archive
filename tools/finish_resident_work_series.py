"""One plain-web choice and a subsequent quiet observation on the same resident."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from tools.observe_resident_file_workload import DATABASE, read_request
from tools.grade_resident_file_workload import score
from tools.resident_series_offer import classify
from tools.run_resident_file_workload import ExperimentRecord, PHASES, PsycheDatabase, RESIDENT, stage
from tools.run_resident_work_series import perform


def save(path, result):
    with path.open('x',encoding='utf-8') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2)


def plain_choice(root, memory):
    phase='plain-choice'
    PHASES[phase]=(1,0,None,'')
    row,=stage(root,phase,memory,root.name)
    text=(f'库存清单《{row["source"]}》需要按编号排序去重，结果另存《{row["destination"]}》。'
          '现在由你决定，接这份工作、继续自己的活动，或先休息都可以。你想怎么做？')
    request = dict(request_id=str(uuid4()),phase=phase,sent_at=time.time(),text=text)
    save(root/'plain-request.json',request)
    memory.append(text,'plain_choice_submitted',run=root.name,details=request)
    payload = json.dumps({'text':text,'request_id':request['request_id']}).encode()
    with urlopen(Request('http://127.0.0.1:8776/api/input', data=payload,
                         headers={'Content-Type':'application/json'}),timeout=10) as response:
        receipt=json.load(response)
    with closing(sqlite3.connect(DATABASE.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        until=time.monotonic()+180
        while True:
            obs=read_request(db,memory.session,request,request['sent_at'])
            if obs['status'] in ('done','error') or time.monotonic()>=until:
                break
            time.sleep(.5)
    texts=[e['text'] for e in obs['expressions']]
    choice=classify(texts,row['source'],row['destination'])
    result=dict(receipt=receipt,observation=obs,classification=choice)
    if choice=='accepted':
        result['delivery']=perform(root,memory,root.name,0,'normal',-1,row,text,request['request_id'])
    result['disk_evidence']=score(row, RESIDENT/'workspace/text-file-desk')
    save(root/'plain-result.json',result)
    memory.append('自由文字选择观察。','plain_choice_observed',run=root.name,details=result)
    print(obs['status'],choice,texts,flush=True)


def desk_snapshot():
    desk=RESIDENT/'workspace/text-file-desk'
    return {p.name:(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
            for p in desk.glob('*.txt') if p.is_file() and not p.is_symlink()}


def quiet(root,memory):
    before=desk_snapshot()
    start=time.time()
    time.sleep(120)
    end=time.time()
    after=desk_snapshot()
    with closing(sqlite3.connect(DATABASE.resolve().as_uri()+'?mode=ro',uri=True)) as c:
        kinds=dict(c.execute('SELECT kind,count(*) FROM kernel_transitions WHERE session_id=? AND created_at '
                             'BETWEEN ? AND ? GROUP BY kind',(memory.session,start,end)))
        incoming=c.execute('SELECT count(*) FROM conversation_mail WHERE received BETWEEN ? AND ?',
                           (start,end)).fetchone()[0]
        service=c.execute('SELECT pid,heartbeat FROM conversation_service WHERE id=1').fetchone()
    result=dict(start=start,end=end,duration=end-start,service_pid=service[0],heartbeat=service[1],
                transitions=kinds,incoming=incoming,
                files_changed=sorted(k for k in before.keys() | after.keys() if before.get(k)!=after.get(k)))
    save(root/'withdrawal.json',result)
    memory.append('撤下派工后的两分钟观察。','withdrawal_observed',run=root.name,details=result)
    print(result,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('mode',choices=('plain','quiet'))
    args=parser.parse_args()
    db=PsycheDatabase(str(DATABASE))
    try:
        memory=ExperimentRecord(db)
        with (args.directory/(args.mode+'.started')).open('x') as handle:
            handle.write(str(time.time()))
        (plain_choice if args.mode=='plain' else quiet)(args.directory,memory)
    finally:
        db.close()
