"""Read-only usage audit and optional offline context replay. No provider calls.

The replay copies production records into a temporary isolated runtime; it is
not a paid trial and never copies or changes the controlled trial spend ledger.
"""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def usage(database, now, hours=24):
    with sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row
        query=lambda sql:[dict(r) for r in conn.execute(sql,(now-hours*3600,))]
        return {'as_of':now,'hours':hours,'database_mode':'read_only',
            'model_calls':query('''SELECT caller,model_name,status,COUNT(*) calls,
                SUM(prompt_tokens) input_tokens,SUM(completion_tokens) output_tokens
                FROM model_calls WHERE timestamp>? GROUP BY caller,model_name,status
                ORDER BY input_tokens+output_tokens DESC'''),
            'reservations':query('''SELECT json_extract(actor_scope_json,'$.phase') phase,
                category,status,usage_known,COUNT(*) rows,
                SUM(COALESCE(actual_units,reserved_units)) accounted_units
                FROM budget_reservations WHERE created_at>?
                GROUP BY phase,category,status,usage_known ORDER BY accounted_units DESC'''),
            'limits':'Provider-reported usage is distinct from unknown/reserved estimates; not a billing invoice.'}


def replay(database):
    from api import PsycheAgentAPI
    from psyche.runtime_assembly import RuntimeResources
    from psyche.cognitive_context import context_metrics
    with tempfile.TemporaryDirectory(prefix='psyche-offline-consumption-') as temp:
        resources=RuntimeResources.resolve(temp,instance_id='consumption-replay')
        resources.prepare()
        with sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(resources.paths['db']) as dst:
            src.backup(dst)
        resources.paths['config'].write_text(json.dumps({'llm':{'run_mode':'mock','openai_api_key':'','gemini_api_key':''},
            'dynamics':{'enable_continuous_cognition':True,'enable_deliberation_worker':False,
                        'background_daily_token_limit':0,'background_hourly_call_limit':0}}),encoding='utf-8')
        with (patch('urllib.request.urlopen',side_effect=AssertionError('Offline replay must not access network')),
              contextlib.redirect_stdout(io.StringIO())):
            api=PsycheAgentAPI(run_root=temp,instance_id='consumption-replay',auto_load=False)
            try:
                orch=api.orchestrator
                with orch.db._get_connection() as conn:
                    row=conn.execute('SELECT * FROM cognitive_sessions LIMIT 1').fetchone()
                if not row:
                    return {'scope':'offline replay','reason':'no_cognitive_session'}
                orch.deliberation_engine.host_session_id=row['session_id']
                orch.cognition.state.ensure(row,time.time())
                task=orch.db.get_deliberation_task(row['active_task_id'])
                if not task:
                    return {'scope':'offline replay','reason':'no_active_task'}
                task.status='ready'
                task.claimed_by=None
                task.claim_expires_at=None
                orch.db.save_deliberation_task(task)
                captured={}
                def capture(turn_input):
                    captured.update(turn_input)
                    return {'action':'wait','judgment':'isolated measurement','review_after_sec':3600}
                result=orch.deliberation_engine.step_deliberation_turn(task.task_id,script_decision_fn=capture)
                return {'scope':'isolated snapshot replay; no model or external tool calls',
                        'result':result,**context_metrics(captured)}
            finally:
                api.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=ROOT/'psyche/psyche_history.db')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--as-of',type=float,default=None)
    parser.add_argument('--replay-context',action='store_true')
    args=parser.parse_args()
    report=usage(args.database,args.as_of or time.time())
    if args.replay_context:
        report['context_replay']=replay(args.database)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'report':str(args.output.resolve()),
                     'context_bytes':report.get('context_replay',{}).get('json_bytes')},ensure_ascii=False))


if __name__=='__main__':
    main()
