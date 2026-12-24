"""Offline matched-history experiment. Neither model calls nor networking allowed."""
import contextlib
import io
import json
import math
from pathlib import Path
import random
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import PsycheAgentAPI
from psyche_acceptance.primary_environment import PrimaryEnvironment,configure_subject,present,expose_balanced


def offline_api(run):
    with contextlib.redirect_stdout(io.StringIO()):
        return PsycheAgentAPI(run_root=str(run),instance_id='primary-process-probe',auto_load=False)


def resume(run,session,destination):
    with patch('urllib.request.urlopen',side_effect=AssertionError('No HTTP')), \
         patch('socket.socket.connect',side_effect=AssertionError('No sockets')), \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('No LLM')) as model:
        api=offline_api(run)
        try:
            k=api.orchestrator.local_kernel;state=k.state(session)
            result={'session_id':session,'choice':k.primary.evaluate(state),
                    'retained_experiences':len(state['primary']['traces']),'model_attempts':model.call_count}
            Path(destination).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()


def main():
    if len(sys.argv)>1 and sys.argv[1]=='--resume':
        return resume(Path(sys.argv[2]),sys.argv[3],sys.argv[4])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    out=ROOT/'runtime_data'/('primary-process-'+datetime.now(ZoneInfo('Asia/Ulaanbaatar')).strftime('%Y%m%d-%H%M%S'))
    run=out/'isolated-run';cfg=run/'config/psyche_config.json';cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({'llm':{'run_mode':'mock','remote_calls_enabled':False},
        'dynamics':{'enable_continuous_cognition':True,'enable_local_cognitive_kernel':True,'enable_deliberation_worker':False}}),encoding='utf-8')
    report={'scope':'synthetic numerical environment; no human affect inference',
            'training':'controlled, balanced actuator contacts; probe choices are autonomous',
            'conditions':[],'controls':{}}
    with patch('urllib.request.urlopen',side_effect=AssertionError('No HTTP')) as http, \
         patch('socket.socket.connect',side_effect=AssertionError('No sockets')) as network, \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('No LLM')) as model:
        api=offline_api(run)
        try:
            k=api.orchestrator.local_kernel
            for seed in range(12):
                rng=random.Random(seed)
                cue=[rng.uniform(-1,1) for _ in range(3)];length=math.sqrt(sum(v*v for v in cue));cue=[v/length for v in cue]
                ids=tuple('actuator_'+str(rng.getrandbits(64)) for _ in range(2))
                gain=rng.uniform(.4,.65);loss=rng.uniform(.15,.3)
                worlds={};choices={}
                for label,effects in [('A',[[gain,0],[-loss,0]]),('B',[[-loss,0],[gain,0]])]:
                    session=f'{seed}_{label}'
                    world=PrimaryEnvironment(k.db,session,effects);worlds[label]=world
                    configure_subject(k,session,world,ids)
                    order=ids if seed%2==0 else tuple(reversed(ids))
                    expose_balanced(k,session,world,actuator_ids=order,cue=cue)
                    present(k,session,world,cue=cue)
                    choices[label]=k.advance(session)
                world=worlds['A'];world.effects=[[-loss,0],[gain,0]]
                expose_balanced(k,f'{seed}_A',world,rounds=7,actuator_ids=ids,cue=cue)
                present(k,f'{seed}_A',world,cue=cue)
                reversed_choice=k.advance(f'{seed}_A')
                report['conditions'].append({'seed':seed,'cue':cue,'actuator_ids':ids,'gain':gain,'loss':loss,
                    'initial_choices':choices,'later_opposite_experience_choice':reversed_choice,
                    'different_histories_different_choices':choices['A'].get('actuator_id')==ids[0] and choices['B'].get('actuator_id')==ids[1],
                    'reversed_by_later_experience':reversed_choice.get('actuator_id')==ids[1]})
            # Same learned history, different present need: valuation must change.
            world=PrimaryEnvironment(k.db,'need-control',[[.55,0],[0,.55]])
            configure_subject(k,'need-control',world)
            expose_balanced(k,'need-control',world,body=(.2,.2))
            values=[]
            for body in ((.2,1.),(1.,.2),(1.,1.)):
                present(k,'need-control',world,body=body)
                values.append(k.primary.evaluate(k.state('need-control')))
            report['controls']['present_need']=values
            # Remove only learned traces; same stimulus then loses the between-subject difference.
            ablated=[]
            for label in ('A','B'):
                session='0_'+label;state=k.state(session);state['primary']['traces']=[]
                k.save(session,state,'experimental_trace_ablation',{})
                world=PrimaryEnvironment(k.db,session,[[.5,0],[-.2,0]])
                present(k,session,world)
                ablated.append(k.primary.evaluate(k.state(session))['selected']['actuator_id'])
            report['controls']['without_experience']=ablated
            # Prepare a live learned state for an independent Python-process restart.
            resume_session='11_A';world=worlds['A']
            present(k,resume_session,world,cue=report['conditions'][-1]['cue'])
            report['before_process_restart']=k.primary.evaluate(k.state(resume_session))
            with k.db._get_connection() as conn:
                report['model_call_records']=conn.execute('SELECT COUNT(*) FROM model_calls').fetchone()[0]
                report['actual_environment_contacts']=conn.execute('SELECT COUNT(*) FROM primary_lab_receipts').fetchone()[0]
            report.update(model_attempts=model.call_count,http_attempts=http.call_count,socket_attempts=network.call_count)
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()
    child=subprocess.run([sys.executable,'-X','utf8',str(Path(__file__).resolve()),'--resume',str(run),resume_session,str(out/'restart.json')],
                         cwd=ROOT,capture_output=True,text=True,timeout=45)
    (out/'restart-process.log').write_text(child.stdout+child.stderr,encoding='utf-8')
    if child.returncode:raise RuntimeError('isolated restart failed; see restart-process.log')
    report['after_process_restart']=json.loads((out/'restart.json').read_text(encoding='utf-8'))
    report['summary']={
        'history_differentiation_passed':sum(r['different_histories_different_choices'] for r in report['conditions']),
        'later_reversal_passed':sum(r['reversed_by_later_experience'] for r in report['conditions']),
        'conditions':len(report['conditions']),
        'need_changes_choice':[c.get('selected',{}).get('actuator_id') for c in values[:2]]==['m0','m1'],
        'satiation_rests':values[2]['operation']=='primary_rest',
        'ablation_removes_difference':len(set(ablated))==1,
        'restart_preserves_choice':report['before_process_restart']['selected']['actuator_id']==report['after_process_restart']['choice']['selected']['actuator_id'],
        'no_model_or_network':not any(report[x] for x in ('model_attempts','http_attempts','socket_attempts','model_call_records'))}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'summary':report['summary'],
                      'actual_environment_contacts':report['actual_environment_contacts']},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
