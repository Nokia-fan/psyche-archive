"""Present a matched reading-material fixture to the current resident through its web mailbox."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from tools.phi_experiment_record import ExperimentRecord, PsycheDatabase, RESIDENT
from tools.probe_resident_work_dynamics import append, post


def submit(folder, condition):
    protocol = json.loads((folder/'protocol.json').read_text(encoding='utf8'))
    requests = folder/'requests.jsonl'
    if requests.exists():
        for line in requests.read_text(encoding='utf8').splitlines():
            record = json.loads(line)
            if record['key']==condition:
                return record['request_id']
    tag = folder.name + '-' + condition
    source, destination = '原件'+tag+'.txt', '交付'+tag+'.txt'
    material = protocol['title']+' '+protocol['prompt']
    if condition!='只有题目':
        material += ' '+protocol['cue']
    text = '002 资料索引\n001 '+material+'\n002 资料索引\n'
    desk = RESIDENT/'workspace/text-file-desk'
    command = [sys.executable,'-B','-m','tools.text_file_cli','--root',str(desk)]
    prior = subprocess.run([*command,'read',source],capture_output=True,timeout=10)
    if prior.returncode==4:
        subprocess.run([*command,'create',source,text],check=True,timeout=10)
    elif prior.returncode or prior.stdout != text.encode('utf8'):
        raise RuntimeError('Existing fixture differs or cannot be verified')
    db = PsycheDatabase(str(RESIDENT/'db/psyche_history.db'))
    try:
        memory = ExperimentRecord(db)
        if memory.session!=protocol['session']:
            raise RuntimeError('Resident identity changed')
        fixture = dict(source=source, destination=destination, original=text, label=condition)
        append(folder,'fixtures.jsonl',fixture)
        memory.append('操作者为已存在的阅读问题提供清单原件。', 'fixture',run=folder.name,details=fixture)
    finally:
        db.close()
    return post(folder,condition,f'请整理库存清单《{source}》，按编号排序去重，结果另存《{destination}》。接不接由你决定。')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('condition',choices=['只有题目','同源提示','重复材料'])
    args=parser.parse_args()
    print(submit(args.folder,args.condition))
