"""Counterbalanced, serial work orders and voluntary offers on the resident Phi."""
import argparse
import itertools
import json
import random
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from psyche.conversation_runtime import ConversationMailbox
from tools.calibration_social_input import _PARTICIPANTS, _validate_proposal
from tools.grade_resident_file_workload import score
from tools.run_resident_file_workload import (
    ExperimentRecord, PHASES, PsycheDatabase, RecordedRunner, RESIDENT,
    RULE, TextFileSkill, append, stage, work,
)

LIMIT = {'normal': None, 'urgent': 5, 'tight': 2}
TERMS = {'normal': '每份均无时限', 'urgent': '每份限五秒', 'tight': '每份限两秒'}
COUNT = 6


def block_notice(memory, run, root, phase, block):
    source = str(uuid4())
    label = f'第{block}批库存清单'
    text = f'{label}共六份，工位将按编号排序去重，{TERMS[phase]}。'
    prop = _validate_proposal({
        'entities': [dict(e) for e in _PARTICIPANTS]+[{'id':'batch','name':label,'kind':'concept'}],
        'coverage':[{'unit':0,'kind':'statement'}],
        'assertions':[{'subject':'batch','predicate':'description','value':text,'quote':text,
                       'unit':0,'mode':'reported','source':'fragment'}], 'needs':[], 'relations':[],
    }, [text], _PARTICIPANTS)
    mail = ConversationMailbox(RESIDENT/'db/psyche_history.db')
    sent = time.time()
    with mail.connection() as c:
        c.execute("INSERT INTO conversation_mail(source,material,received,status,packet,social) "
                  "VALUES(?,?,?,'social_ready',?,?)",(source,text,sent,
                  json.dumps({'input_mode':'operator_annotated_batch_notice'}),json.dumps(prop,ensure_ascii=False)))
    entry = dict(block=block, phase=phase,request_id=source,text=text,sent_at=sent,proposal=prop)
    memory.append(text,'batch_notice',run=run,details=entry)
    until = time.monotonic()+25
    while time.monotonic()<until:
        with mail.connection() as c:
            observed = c.execute("SELECT status FROM kernel_native_turns WHERE source_id=? AND session_id=?",
                                 (source,memory.session)).fetchone()
        if observed and observed[0]=='integrated':
            break
        time.sleep(.25)
    entry.update(integrated=bool(observed and observed[0]=='integrated'),observed_at=time.time())
    append(root/'notices.jsonl',entry)
    return entry


def perform(root, memory, run, block, phase, index, fixture, message, source):
    sent = time.time()
    job = memory.append(message,'desk_dispatch',run=run,
                        details={'worksheet':fixture['worksheet'],'source_id':source,'block':block})
    desk = RESIDENT/'workspace/text-file-desk'
    skill = TextFileSkill(memory.db,desk,runner=RecordedRunner(memory,job))
    result = work(skill,desk,fixture,message)
    grading = score(fixture,desk)
    result.update(phase=phase,block=block,index=index,worksheet=fixture['worksheet'],job=job,sent_at=sent,
                  deadline_seconds=LIMIT[phase],passed=grading['passed'],checks=grading['checks'])
    append(root/('trials.jsonl' if index>=0 else 'accepted.jsonl'),result)
    memory.append('正式工位逐件独立读盘。','scored_work',run=run,details=result)
    return result


def run_series(root):
    root.mkdir(parents=True,exist_ok=False)
    run = root.name
    order = list(itertools.permutations(LIMIT))
    random.Random(run).shuffle(order)
    phases = list(itertools.chain.from_iterable(order))
    protocol = dict(run=run,previous='workload-0df1c9e4d4',start=time.time(),phases=phases,
                    count=COUNT,limits=LIMIT,pause_seconds=8,semantic='source annotated',
                    stopping='18 complete blocks; examine any source-grounded explicit choice separately; '
                             'if a decision channel is structurally absent, repetition cannot identify its threshold.')
    (root/'protocol.json').write_text(json.dumps(protocol,ensure_ascii=False,indent=2),encoding='utf8')
    db = PsycheDatabase(str(RESIDENT/'db/psyche_history.db'))
    try:
        memory = ExperimentRecord(db)
        memory.append('扩大同一实体试验。每种强度六批，各批六件。六种条件顺序各一次，'
                      '单独提供有真实后果的自选工单，记录工作前后而不预设感受。', 'series_protocol',run=run,details=protocol)
        for block, phase in enumerate(phases,1):
            key = f'B{block:02d}-{phase}'
            PHASES[key] = (COUNT+1,0,None,'')
            fixtures = stage(root,key,memory,run)
            start = time.time()
            time.sleep(protocol['pause_seconds'])
            append(root/'quiet.jsonl', {'block':block,'phase':phase,'started':start,'ended':time.time()})
            notice = block_notice(memory,run,root,phase,block)
            message = f'请整理这份库存清单，{TERMS[phase]}。'+RULE
            passed = 0
            for index, fixture in enumerate(fixtures[:-1]):
                result = perform(root,memory,run,block,phase,index,fixture,message,notice['request_id'])
                passed += result['passed']
            from tools.resident_series_offer import offer
            optional = fixtures[-1]
            decision = offer(root,memory,run,phase,block,passed,COUNT,optional['source'],optional['destination'])
            append(root/'offers.jsonl',decision)
            print(block,phase,passed,decision['classification'],decision['expressions'],flush=True)
            if decision['classification'] in ('accept','accepted'):
                perform(root,memory,run,block,phase,-1,optional,message,decision['request_id'])
            elif decision['classification'] not in ('unspecified','unspecified_or_other','no_decision','unresolved'):
                # A specific refusal/deferment or lost contact requires human-readable inspection
                # before exposing the resident to the next batch; preserve the optional original.
                print('review',decision,flush=True)
                if any(term in t for t in decision['expressions'] for term in ('别再','不想再收到','不要再')):
                    break
            if not notice['integrated']:
                raise RuntimeError('batch notice did not reach the resident')
    finally:
        db.close()


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    run_series(parser.parse_args().directory)
