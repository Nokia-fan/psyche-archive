"""Authorized one-request probe; never starts a service or changes live config."""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import time
import urllib.request
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import PsycheAgentAPI
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche_acceptance.paid_trial import PaidTrialTransport
from tools.run_authorized_sandbox_probe import credential_environment


def main():
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    out=ROOT/'runtime_data'/('local-kernel-probe-'+time.strftime('%Y%m%d-%H%M%S'))
    out.mkdir()
    run=out/'isolated-run';workspace=run/'workspace';workspace.mkdir(parents=True)
    source='独立证据 '+uuid.uuid4().hex
    (workspace/'source.txt').write_text(source,encoding='utf-8')
    (workspace/'target.txt').write_text('待修正的旧内容',encoding='utf-8')
    cfg=run/'config/psyche_config.json';cfg.parent.mkdir()
    cfg.write_text(json.dumps({'llm':{'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':'deepseek-flash','meta_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},
        'dynamics':{'enable_continuous_cognition':True,'enable_local_cognitive_kernel':True,
            'enable_deliberation_worker':False,'background_daily_token_limit':0,'background_hourly_call_limit':0}}),encoding='utf-8')
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    assert ledger.is_file()
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'ledger_before':guard.summary(),'steps':[],'scope':'isolated file task, exactly one model request; no services'}
    requests=[]
    with credential_environment('G:/Hermes/.env'):
        with contextlib.redirect_stdout(io.StringIO()):
            api=PsycheAgentAPI(run_root=str(run),instance_id='local-kernel-probe',auto_load=False)
        try:
            orch=api.orchestrator
            orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            orch.budget_ledger.model_call_control.resume()
            admitted=orch.cognition.accept_web('请让 target.txt 文件的内容与 source.txt 文件的内容一致。')
            session=admitted['session_id']
            with guard:
                bounded=urllib.request.urlopen
                def once(req,*args,**kwargs):
                    assert not requests,'This probe allows only one HTTP request'
                    requests.append(time.time())
                    (out/'request-body.json').write_bytes(req.data)
                    response=bounded(req,*args,**kwargs)
                    class CaptureResponse:
                        def __enter__(self):response.__enter__();return self
                        def __exit__(self,*args):return response.__exit__(*args)
                        def read(self):
                            body=response.read();(out/'response-body.json').write_bytes(body);return body
                    return CaptureResponse()
                with patch('urllib.request.urlopen',side_effect=once):
                    report['symbolization']=orch.deliberation_worker.run_single_turn()
            orch.ego.config.remote_calls_enabled=False
            report['formed_before_actions']=orch.local_kernel.state(session)
            with patch('urllib.request.urlopen',side_effect=AssertionError('Continuation cannot call a model')):
                for index in range(12):
                    if index==1:
                        # Reload the canonical representation from SQLite.
                        orch.local_kernel=LocalCognitiveKernel(orch)
                        report['kernel_reconstructed_after_step']=index
                    step=orch.deliberation_worker.run_single_turn();report['steps'].append(step)
                    if not step['handled']:break
            report['final_state']=orch.local_kernel.state(session)
            report['target_matches_unseen_source']=(workspace/'target.txt').read_text(encoding='utf-8')==source
            report['http_attempts']=len(requests)
            report['success']=bool(report['target_matches_unseen_source'] and
                report['final_state']['needs'] and all(n['status']=='satisfied' for n in report['final_state']['needs']) and len(requests)==1)
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()
    report['ledger_after']=guard.summary()
    ports={}
    for port in (8000,8765,3000,5099):
        with socket.socket() as sock:
            sock.settimeout(.2);ports[str(port)]=sock.connect_ex(('127.0.0.1',port))==0
    report['production_ports_listening']=ports
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'success':report['success'],'symbolization':report['symbolization'],
        'steps':report['steps'],'production_ports_listening':ports},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
