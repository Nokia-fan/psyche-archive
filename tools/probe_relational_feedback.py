"""Zero-model causal contrast and optional read-only production projection."""
import argparse
import copy
import json
from pathlib import Path
import sqlite3
import sys
import time
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.test_relational_feedback import RelationalFeedbackTests
from psyche.relational_feedback import RelationalFeedback


def run(out,audit_live=False):
    out.mkdir(parents=True,exist_ok=True)
    case=RelationalFeedbackTests();case.setUp()
    try:
        case.test_peer_feedback_changes_real_selection_without_language()
        evidence=case.behavior_evidence
        with case.f.orch.db._get_connection() as c:
            evidence['actual_receipts']=[dict(r) for r in c.execute('SELECT action_id,tool_name,status,params_json,result_json FROM actions')]
        evidence['final_primary']=case.f.p()
        (out/'contrast.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    finally:case.doCleanups()
    print(json.dumps({'model_calls':evidence['model_calls'],'actual_tool_receipts':len(evidence['actual_receipts']),
        'initial':evidence['initial']['operation'],'after_declines':evidence['after_declines']['operation'],
        'after_repair':evidence['after_repair']['operation'],'repair_score':evidence['repair_score'],
        'before_repair_score':evidence['before_repair_score']},ensure_ascii=False))
    if not audit_live:return
    class ReadOnlyDB:
        def _get_connection(self):
            c=sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True)
            c.row_factory=sqlite3.Row;return c
    class Projection:
        db=ReadOnlyDB()
        def __init__(self):
            with self.db._get_connection() as c:
                self.states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute('SELECT session_id,kernel_json FROM cognitive_sessions')}
        def state(self,session):return copy.deepcopy(self.states[session])
        def save(self,session,state,*args):self.states[session]=state
    projected=Projection();feedback=RelationalFeedback(projected);changes=[]
    start=time.time()
    for home,state in projected.states.items():
        p=state.get('primary',{})
        if p.get('binding')=='production_opportunities_v1':changes.extend(feedback.reconcile(home,state,p))
    report={'checked_at':time.time(),'elapsed':time.time()-start,'production_mutated':False,
        'projection_only':True,'feedback_if_candidate_loaded':changes}
    (out/'production-projection.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'projected_feedback':len(changes),'elapsed':report['elapsed'],'production_mutated':False}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--audit-live',action='store_true')
    args=parser.parse_args();run(Path(args.output),args.audit_live)
