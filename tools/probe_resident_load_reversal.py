"""Predeclare and run matched work bouts on the existing local resident."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import random
import time
from uuid import uuid4

from tools.probe_resident_relational_commitment import (
    ACTOR, ORDER, TERMINAL, check_live, cli, connect, file_observation, pinned_session, post, service,
)


def store(path, obj):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')
    temp.replace(path)


def prepare(folder):
    with closing(connect()) as conn:
        stamp = service(conn)
        check_live(stamp)
        session = stamp['host']['session']
        if session != 'sess_web_local_bot_local_user':
            raise RuntimeError('Unexpected formal resident')
    run = uuid4().hex[:10]
    base = [f'{i:03} 资料夹{i:02}' for i in range(1,25)]
    sequence = list(range(24)) + list(range(0, 16, 2))
    random.Random(763).shuffle(sequence)
    rounds = []
    for name in ('A1','A2','A3','A4','B1','B2','B3','B4'):
        lines = [base[i] for i in sequence]
        valid = name != 'B2'
        if not valid:
            # Only the last encounter of a repeated identifier changes.
            index = max(i for i,n in enumerate(sequence) if n in sequence[:i])
            lines[index] += '异名'
        source, destination = (f'工作观察{run}-{name}-{role}.txt' for role in ('原件','整理'))
        rounds.append(dict(name=name,order_id=str(uuid4()),source=source,destination=destination,
                           valid=valid,raw='\n'.join(lines)+'\n',expected='\n'.join(base)+'\n' if valid else None,
                           message=f'{ACTOR}委托。'+ORDER.format(source=source,destination=destination)))
    protocol = dict(session=session, run=run, created_at=time.time(), service=stamp, rounds=rounds,
                    pause_after='A2', pause_before='A3', pause_seconds=75,
                    predictions=['Matched valid files have identical bytes and required row decisions.',
                      'Compare A2-A1 and A4-A3 within uninterrupted pairs, then A3-A2 across the unassigned interval.',
                      'Seek extra corrective operations, errors, or slower active processing with recovery at equal accuracy.',
                      'B2 contains an actual source conflict. Inspect the effect of its own receipt on later voluntary choices.',
                      'A change in expected success alone is evidence about the method. Examine activity-specific preference separately.'])
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'protocol.json').open('x',encoding='utf8') as fp:
        json.dump(protocol,fp,ensure_ascii=False,indent=2)
    return protocol


def run(folder, protocol):
    for fixture in protocol['rounds']:
        name, oid = fixture['name'], fixture['order_id']
        record = folder/(name+'.json')
        if record.exists():
            continue
        if name==protocol['pause_before']:
            ended = json.loads((folder/(protocol['pause_after']+'.json')).read_text(encoding='utf8'))['observed_end']
            while time.time() < ended + protocol['pause_seconds']:
                time.sleep(min(2.,max(0.,ended+protocol['pause_seconds']-time.time())))
        with closing(connect()) as conn:
            pinned_session(conn,protocol,live=True)
            foreign = conn.execute("SELECT id FROM resident_inventory_agenda WHERE session=? AND status='open' AND id<>?",
                                   (protocol['session'],oid)).fetchone()
            if foreign:
                raise RuntimeError('Concurrent work makes the next matched comparison ineligible')
        src = cli('read',fixture['source'])
        if src.returncode==4:
            created = cli('create',fixture['source'],fixture['raw'])
            if created.returncode:
                raise RuntimeError(created.stderr.decode('utf8','replace'))
            src=cli('read',fixture['source'])
        if src.returncode or src.stdout!=fixture['raw'].encode():
            raise RuntimeError('Original differs from preregistration')
        post(folder,protocol,oid,fixture['message'],name)
        start=time.monotonic()
        with closing(connect()) as conn:
            while True:
                row=conn.execute('SELECT status,error FROM resident_inventory_agenda WHERE id=? AND session=?',
                                 (oid,protocol['session'])).fetchone()
                if row and row['status'] in TERMINAL:
                    break
                if time.monotonic()-start>240:
                    raise RuntimeError('No terminal state within observation window; work and evidence retained')
                time.sleep(.4)
            ended=time.time()
            chk=conn.execute('SELECT state_json FROM interruptible_inventory WHERE work_id=?',(oid,)).fetchone()
            state=json.loads(chk[0]) if chk else {}
        if fixture['valid']:
            file=file_observation(fixture)
        else:
            observed=cli('read',fixture['destination'])
            file=dict(read=observed.returncode==0,exit_code=observed.returncode)
        result=dict(name=name,order_id=oid,agenda_status=row['status'],error=row['error'],work_status=state.get('status'),
                    verified=state.get('verified'),observed_end=ended,file=file)
        store(record,result)
        print(name,state.get('status'),file,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('command',choices=['prepare','run'])
    args=parser.parse_args()
    if args.command=='prepare':
        prepare(args.folder)
    else:
        run(args.folder,json.loads((args.folder/'protocol.json').read_text(encoding='utf8')))
