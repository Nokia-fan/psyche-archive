"""Persist reproducible scene traces; no live contacts and no model requests."""
import argparse
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import PsycheAgentAPI
from psyche_acceptance.concern_scenarios import install, install_dinner, run_steps, ScenarioWorld, LABELS


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def open_api(run):
    with contextlib.redirect_stdout(io.StringIO()):
        return PsycheAgentAPI(run_root=str(run),instance_id='concern-scenario',auto_load=False)


def resume(run,session,out):
    with patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM')):
        api=open_api(run)
        try:
            k=api.orchestrator.local_kernel;p=k.state(session)['primary']
            world=ScenarioWorld(out/'world-after-restart')
            world.sensed=list(p['frame']['sensed']);world.facts=copy.deepcopy(p['concern']['facts'])
            k.primary.register_effector('scenario.perform',world.act)
            before=k.primary.evaluate(k.state(session))
            world.facts['busy']=False
            k.primary.perceive(session,cue=[1.,0.],sensed=world.sensed,
                observation_id='available-after-process-restart',facts=world.facts)
            rows=run_steps(k,session,6)
            write(out/'restart.json',{'before':before,'rows':rows,'retained_trace_count':len(p['traces']),
                                      'behavior':world.calls,'after':k.state(session)['primary']})
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out');parser.add_argument('--resume',nargs=3)
    args=parser.parse_args()
    if args.resume:return resume(Path(args.resume[0]),args.resume[1],Path(args.resume[2]))
    out=Path(args.out) if args.out else ROOT/'runtime_data'/('concern-dynamics-'+time.strftime('%Y%m%d-%H%M%S'))
    run=out/'isolated-run';cfg=run/'config/psyche_config.json'
    write(cfg,{'llm':{'run_mode':'mock','remote_calls_enabled':False},
               'dynamics':{'enable_continuous_cognition':True,'enable_local_cognitive_kernel':True,
                           'enable_deliberation_worker':False}})
    summary={'scope':'synthetic appraisals and peer replies; real local IO; kernel-owned choices',
             'live_qq_sends':0,'cases':{},'source_labels':LABELS}
    with patch('urllib.request.urlopen',side_effect=AssertionError('no HTTP')) as http, \
         patch('socket.socket.connect',side_effect=AssertionError('no network')) as network, \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM')) as model:
        api=open_api(run)
        try:
            k=api.orchestrator.local_kernel
            for case,effect in [('busy_relief',.3),('busy_intensify',-.2),('no_future_opportunity',.3),('rejected_contact',.3)]:
                world=install(k,case,out/case,story_effect=effect,rejection=case=='rejected_contact')
                state=k.state(case);p=state['primary']
                if case=='no_future_opportunity':p['concern']['anticipated_contexts']=[]
                if case=='rejected_contact':
                    p['frame']['available']=['e'];p['concern']['facts']['busy']=False;world.facts['busy']=False
                k.save(case,state,'scenario_conditions',{'synthetic':True})
                started=time.monotonic();rows=run_steps(k,case,100)
                p=k.state(case)['primary']
                summary['cases'][case]={'behavior':world.calls,'settled':not rows[-1].get('handled'),
                    'steps':len(rows),'elapsed_seconds':time.monotonic()-started,
                    'current':p['frame']['sensed'],'activation':p['concern']['activation'],
                    'concern_retained':p['concern']['awake'],
                    'prepared':(world.root/'prepared-work.txt').exists(),
                    'receipt_count':len(p['traces'])}
                write(out/case/'trace.json',{'rows':rows,'state':k.state(case)})
            summary['game_practice_controls']={}
            for occupied in (True,False):
                session='dinner_occupied' if occupied else 'dinner_open'
                world=install_dinner(k,session,out/session,floor_occupied=occupied)
                rows=run_steps(k,session,30)
                summary['game_practice_controls'][session]={'behavior':world['calls'],
                    'settled':not rows[-1].get('handled'),'sensed':world['sensed']}
                write(out/session/'trace.json',{'rows':rows,'state':k.state(session)})
            with k.db._get_connection() as conn:
                summary['model_receipts']=conn.execute('SELECT COUNT(*) FROM model_calls').fetchone()[0]
            summary.update(model_attempts=model.call_count,http_attempts=http.call_count,
                           network_attempts=network.call_count,input_tokens=0,output_tokens=0,cost_cny=0)
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()
    child=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--resume',str(run),'busy_relief',str(out)],
                         capture_output=True,text=True,encoding='utf-8')
    summary['restart_exit_code']=child.returncode
    if child.returncode:summary['restart_error']=child.stderr
    else:summary['after_process_restart']=json.loads((out/'restart.json').read_text(encoding='utf-8'))['behavior']
    write(out/'summary.json',summary)
    print(json.dumps({'output':str(out),'summary':summary},ensure_ascii=False))
    return 0 if child.returncode==0 and all(x['settled'] for x in summary['cases'].values()) else 1


if __name__=='__main__':sys.exit(main() or 0)
