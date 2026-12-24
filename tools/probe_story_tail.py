"""Finish an interrupted story trial from the isolated SQLite checkpoint, without guessing a missing report."""
import argparse, io, json, os, sqlite3, sys, time, urllib.request
from pathlib import Path
from unittest.mock import patch
from tools.probe_five_turn_dialogue import billing
from tools.probe_llm_module_whitebox import assert_offline
from psyche_acceptance.paid_trial import PaidTrialTransport


def run(branch, source, out):
    root=Path.cwd(); live=assert_offline(root); source=source.resolve(); out.mkdir(parents=True,exist_ok=False)
    # Import the subject/engine from the selected release, not the working copy.
    import tools, psyche_acceptance
    tools.__path__=[str(source/'tools'),*tools.__path__]; sys.path.insert(0,str(source))
    from tools.blackbox_cognition import Subject,credential_environment
    import psyche.kernel_meaning as km
    assert Path(km.__file__).resolve().is_relative_to(source)
    inputs=json.loads((root/f'docs/verification/recordings_trial/{branch}.json').read_text(encoding='utf8'))['inputs']
    src=source/'runtime_data'/('recordings-'+branch); dst=out/'subject'; (dst/'db').mkdir(parents=True)
    db='psyche_history.db'; a=sqlite3.connect((src/'db'/db).resolve().as_uri()+'?mode=ro',uri=True); b=sqlite3.connect(dst/'db'/db); a.backup(b); a.close();b.close()
    (dst/'config').mkdir(); (dst/'config/psyche_config.json').write_bytes((src/'config/psyche_config.json').read_bytes())
    profile='language-listener-20261118'; guard=PaidTrialTransport(root/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',model='deepseek-flash',base_url=live['llm']['openai_base_url'],token_limit=6500000,call_limit=2500,authorized_profile=profile)
    calls=[]; report={'branch':branch,'source':str(source),'calls':calls,'admissions':[],'effects':[],'window_seconds':120,'initialization':'copy of baseline SQLite after third event; process-local state reinitialized'}
    def save():
        tmp=out/'tail.tmp';tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');tmp.replace(out/'tail.json')
    with credential_environment('G:/Hermes/.env'),guard:
        transport=urllib.request.urlopen
        def capture(req,*a,**kw):
            if req.full_url!=guard.endpoint or len(calls)>=12:raise RuntimeError('tail trial ceiling')
            item={'n':len(calls)+1};calls.append(item)
            try:
                with transport(req,*a,**kw) as res:body=res.read()
                item['usage']=json.loads(body).get('usage');return io.BytesIO(body)
            except Exception as e:item['error']=type(e).__name__;raise
        s=Subject(dst,card=json.loads((root/'psyche/psyche_state.json').read_bytes())['personality']);s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        try:
            with patch('urllib.request.urlopen',side_effect=capture),patch.object(s.orch.tools,'execute',side_effect=lambda *a,**kw:report['effects'].append(str(a[0])) or {'success':False}):
                with s.k.db._get_connection() as c:
                    history=[r[0] for r in c.execute('select content from inbound_events order by rowid')];assert history==inputs[:3], 'checkpoint does not match story'
                old={m['message_id'] for m in s.messages()};report['baseline_outputs']=s.messages();t=time.monotonic()
                for index in (3,4):
                    ev=s.orch.cognition.accept_web(inputs[index]);report['admissions'].append({'scene':index+1,'text':inputs[index],'id':ev['inbound_event_id']});save();s.turn()
                    if index==3:time.sleep(1)
                while time.monotonic()-t<120 and len(calls)<12 and sum('error' in x for x in calls)<3:
                    s.turn();time.sleep(.25)
                    with s.k.db._get_connection() as c:
                        x=c.execute('select status from kernel_inputs where source_id=?',(report['admissions'][-1]['id'],)).fetchone()
                    st=s.k.state(s.session)
                    if x and x[0]=='integrated' and any(n.get('source_id')==report['admissions'][-1]['id'] and n.get('expression_receipt') for n in st['needs']):break
                jobs=s.k.symbolizer.jobs
                if jobs and jobs.thread:jobs.thread.join(65)
                report['outputs']=[m for m in s.messages() if m['message_id'] not in old]
                with s.k.db._get_connection() as c:report['inputs_status']=[dict(r) for r in c.execute('SELECT source_id,status,offset,error FROM kernel_inputs')]
                report['billing']=billing(calls);save()
        finally:s.close()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('branch',choices=['voice','door']);p.add_argument('source',type=Path);p.add_argument('out',type=Path);args=p.parse_args();run(args.branch,args.source,args.out)
