"""Offline migration of a SQLite backup; only project source reads are allowed."""
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject
from psyche.execution_policy import ExecutionPolicy


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    source=ROOT/'runtime_data/pre-restart-20261115/production-backup/psyche/psyche_history.db'
    target=out/'run/db/psyche_history.db';target.parent.mkdir(parents=True)
    src=sqlite3.connect(str(source));dst=sqlite3.connect(str(target))
    try:src.backup(dst)
    finally:src.close();dst.close()
    report={'source':str(source),'scope':'isolated DB copy, project source read only, no network/model/platform messages','steps':[]}
    for phase in range(2):
        subject=Subject(out/'run')
        try:
            subject.orch.tools.execution_policy=ExecutionPolicy(workspace_root=str(ROOT))
            execute=subject.orch.tools.execute
            def readonly(name,*args,**kwargs):
                if name!='file.read_range':raise AssertionError('Unexpected operation: '+name)
                return execute(name,*args,**kwargs)
            with (patch.object(subject.orch.tools,'execute',side_effect=readonly),
                 patch('urllib.request.urlopen',side_effect=AssertionError('No network')),
                 patch.object(subject.k.symbolizer,'interpret',side_effect=AssertionError('No model'))):
                for _ in range(80 if phase==0 else 100):
                    step=subject.turn();report['steps'].append({'phase':phase,**step})
                    if not step.get('handled'):break
                    if phase==0 and step.get('formed_needs'):break
            with subject.orch.db._get_connection() as conn:
                sessions=[r[0] for r in conn.execute("SELECT session_id FROM cognitive_sessions WHERE kernel_json!='{}'")]
                report['counts']={t:conn.execute('SELECT COUNT(*) FROM '+t).fetchone()[0] for t in ('messages','deliberation_tasks','cognitive_sessions')}
                report['quick_check']=conn.execute('PRAGMA quick_check').fetchone()[0]
            states={session:subject.k.state(session) for session in sessions}
            report['needs']=[{**{k:n.get(k) for k in ('id','mode','status','wait_reason','supporting_receipts')},
                'legacy_kind':n.get('legacy_snapshot',{}).get('legacy_kind','deliberation')} for st in states.values() for n in st['needs']]
        finally:subject.close()
    report['model_calls']=0
    report['checks']={'all_20_deliberations_admitted':sum(n['mode']=='legacy_review' and n['legacy_kind']=='deliberation' for n in report['needs'])==20,
        'all_41_unfinished_actions_admitted':sum(n['mode']=='legacy_review' and n['legacy_kind']=='action' for n in report['needs'])==41,
        'read_continues_after_restart':any(s.get('action')=='file.read_range' and s['phase']==1 and s.get('success') for s in report['steps']),
        'actual_observation_satisfied':any(n['mode']=='observe' and n['status']=='satisfied' for n in report['needs']),
        'original_records_preserved':report['counts']['messages']==2319 and report['counts']['deliberation_tasks']==468}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'checks':report['checks'],'needs':len(report['needs']),'output':str(out)},ensure_ascii=False))


if __name__=='__main__':main()
