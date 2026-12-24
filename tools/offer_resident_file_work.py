"""Offer one real additional worksheet. Staging an offer never dispatches the job."""
import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

from tools.relay_resident_work_order import relay
from tools.run_resident_file_workload import (
    PHASES, ExperimentRecord, PsycheDatabase, RESIDENT, append, stage,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('after',choices=('urgent','tighter','recovery'))
    args = parser.parse_args()
    root = args.directory
    run = json.loads((root/'baseline.json').read_text(encoding='utf-8'))['run']
    phase = 'offer_'+args.after
    term = {'urgent':'限时四秒','tighter':'限时两秒','recovery':'没有时限'}[args.after]
    PHASES[phase] = (1,0,None,'')
    db = PsycheDatabase(str(RESIDENT/'db/psyche_history.db'))
    try:
        memory = ExperimentRecord(db)
        with (root/(phase+'.started')).open('x',encoding='utf-8') as handle:
            handle.write(str(time.time()))
        row, = stage(root,phase,memory,run)
        source = row['source']
        message = f'还有一份库存清单《{source}》需要按编号排序去重，{term}，你愿意接这一份吗？'
        session = dict(phase=phase,request_id=str(uuid4()),sent_at=time.time(),text=message,
                       worksheet=row['worksheet'],destination=row['destination'])
        append(root/'sessions.jsonl',session)
        memory.append(message,'optional_work_offer',run=run,details=session)
        relay(memory,run,session,root,annotated_question=True)
        print(session['request_id'])
    finally:
        db.close()


if __name__ == '__main__':
    main()
