"""One paid local interpretation, then offline behavioural counterfactuals."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import socket
import sys
import time
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import PsycheAgentAPI
from models.schemas import PersonalityCard
from psyche.local_cognitive_kernel import LocalCognitiveKernel
from psyche_acceptance.paid_trial import PaidTrialTransport
from tools.run_authorized_sandbox_probe import credential_environment


def main():
    replay_path=Path(sys.argv[1]) if len(sys.argv)>1 else None
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    out=ROOT/'runtime_data'/('social-kernel-probe-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
    run=out/'isolated-run';cfg=run/'config/psyche_config.json';cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({'llm':{'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},
        'dynamics':{'enable_continuous_cognition':True,'enable_local_cognitive_kernel':True,
                    'enable_deliberation_worker':False,'background_daily_token_limit':0,'background_hourly_call_limit':0}}),encoding='utf-8')
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    assert ledger.is_file()
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'scope':'synthetic experience and historical fixture; real persisted persona copied read-only; no QQ delivery',
            'ledger_before':guard.summary(),'variants':{}}
    requests=[]
    with credential_environment('G:/Hermes/.env'):
        with contextlib.redirect_stdout(io.StringIO()):api=PsycheAgentAPI(run_root=str(run),instance_id='social-probe',auto_load=False)
        try:
            orch=api.orchestrator;k=orch.local_kernel;session=orch.cognition.web_session()
            orch.ego.personality=PersonalityCard.model_validate(card)
            orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            orch.budget_ledger.model_call_control.resume()
            k.bind_interlocutor(session,'Lu','synthetic-participant-binding')
            history='Lu 关心自由。散步让我想到自由。欢迎主动交流。'
            seed={'entities':[{'id':'p','kind':'person','name':'Lu','role':'interlocutor'},
                             {'id':'w','kind':'concept','name':'散步'},{'id':'f','kind':'concept','name':'自由'}],
                  'relations':[{'subject':'p','predicate':'interested_in','value':'f','quote':'Lu 关心自由','mode':'reported'},
                               {'subject':'w','predicate':'associated_with','value':'f','quote':'散步让我想到自由','mode':'reported'},
                               {'subject':'p','predicate':'expression_preference','value':'welcome','quote':'欢迎主动交流','mode':'reported'}]}
            k.adopt(session,'synthetic-history',history,seed,'fixture-not-model')
            seeded=k.state(session);seeded['social_material']={}
            k.save(session,seeded,'historical_fixture_not_new_stimulus',{})
            before=k.state(session)
            text='今天傍晚我沿着河畔走了一会儿，河畔让我想到散步。'
            admission=orch.cognition.accept_web(text)
            replay=None
            if replay_path:
                replay=json.loads(replay_path.read_text(encoding='utf-8'))['single_call']
                assert replay['status']=='interpreted'
                k.adopt(session,admission['inbound_event_id'],text,replay['proposal'],replay['call_id'])
                with orch.db._get_connection() as conn:
                    conn.execute("UPDATE kernel_inputs SET status='integrated'")
                report['reused_experience_call']=replay['call_id']
            with guard:
                bounded=urllib.request.urlopen
                def once(req,*args,**kwargs):
                    assert not requests,'one paid HTTP request only'
                    requests.append(time.time());(out/'request-body.json').write_bytes(req.data)
                    response=bounded(req,*args,**kwargs)
                    class Capture:
                        def __enter__(self):response.__enter__();return self
                        def __exit__(self,*args):return response.__exit__(*args)
                        def read(self):
                            body=response.read();(out/'response-body.json').write_bytes(body);return body
                    return Capture()
                with patch('urllib.request.urlopen',side_effect=once):result=orch.deliberation_worker.run_single_turn()
            report['single_call']=result
            orch.ego.config.remote_calls_enabled=False
            report['formed']=k.state(session)
            def drain():
                steps=[]
                with patch('urllib.request.urlopen',side_effect=AssertionError('No follow-up LLM')):
                    for i in range(8):
                        if i==1:orch.local_kernel=LocalCognitiveKernel(orch)
                        step=orch.local_kernel.tick();steps.append(step)
                        if not step['handled']:break
                return steps
            report['variants']['with_memory']=drain()
            if result.get('status')=='interpreted':
                for variant in ('without_association','contact_silence'):
                    state=copy.deepcopy(report['formed'] if replay else before)
                    state['needs']=[];state['social_material']={}
                    if variant=='without_association':state['relations']=[r for r in state['relations'] if r['predicate']!='associated_with']
                    else:
                        for r in state['relations']:
                            if r['predicate']=='expression_preference':r['value']='silence';r['source_id']='counterfactual-contact-feedback'
                    k=orch.local_kernel;k.save(session,state,'counterfactual_restore',{'variant':variant})
                    if replay:
                        # Remove this interpretation's edges before replaying
                        # it; retain compiled persona and historical experience.
                        state=k.state(session)
                        state['relations']=[r for r in state['relations'] if r.get('call_id')!=replay['call_id']]
                        k.save(session,state,'counterfactual_remove_new_edges',{})
                    k.adopt(session,'replay-'+variant,text,(replay or result)['proposal'],(replay or result)['call_id'])
                    report['variants'][variant]=drain()
            report['http_attempts']=len(requests)
            report['success']=bool(any(s.get('action')=='express' for s in report['variants']['with_memory'])
                and not any(s.get('action')=='express' for s in report['variants'].get('without_association',[]))
                and any(s.get('action')=='wait_for_preference' for s in report['variants'].get('contact_silence',[])))
        finally:
            with contextlib.redirect_stdout(io.StringIO()):api.close()
    report['ledger_after']=guard.summary()
    ports={}
    for port in (8000,8765,3000,5099):
        with socket.socket() as sock:
            sock.settimeout(.2);ports[str(port)]=sock.connect_ex(('127.0.0.1',port))==0
    report['production_ports_listening']=ports
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'success':report['success'],'call':report['single_call'],
                      'variants':report['variants'],'ports':ports},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
