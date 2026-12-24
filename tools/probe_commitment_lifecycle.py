"""Real local language admission; due-time execution in another offline process."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    if sys.argv[1]=='--child':
        s=Subject(Path(sys.argv[2]));due=float(sys.argv[4])
        with patch('time.time',return_value=due+1),patch.object(s.orch.ego,'_try_model',side_effect=AssertionError('No model after restart')):
            steps=[s.turn() for _ in range(3)]
        result={'pid':os.getpid(),'steps':steps,'messages':s.messages()};s.close()
        Path(sys.argv[3]).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'calls':[],'runs':[],'ledger_before':guard.summary(),'parent_pid':os.getpid(),
        'clock':'Child clock advances to persisted due_at + 1; no need or evidence edited'}
    s=Subject(out/'run',llm={'run_mode':'openai','remote_calls_enabled':False,
        'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']})
    try:
        s.orch.ego.config.remote_calls_enabled=True;s.orch.budget_ledger.model_call_control.resume()
        s.k.bind_interlocutor(s.session,'Lu','experiment-participant')
        with credential_environment('G:/Hermes/.env'),guard:
            s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(report['calls'])>=4:raise RuntimeError('four-request experiment exhausted')
                n=len(report['calls'])+1;entry={};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                for text in ('十分钟后提醒我起来喝水。','取消刚才的喝水提醒。','十分钟后提醒我伸展一下。'):
                    run=s.say(text);report['runs'].append(run)
                    if any(x.get('action')=='symbolization_failed' for x in run['steps']):break
        needs=[n for n in s.k.state(s.session)['needs'] if n.get('mode')=='commitment'];report['commitments']=needs
        active=[n for n in needs if n['status']=='waiting'];report['before_restart']=s.messages()
        s.orch.ego.config.remote_calls_enabled=False;s.close();s=None
        if active:
            child=subprocess.run([sys.executable,'-X','utf8',__file__,'--child',str(out/'run'),str(out/'child.json'),str(max(n['due_at'] for n in active))],
                cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=40)
            report['child_exit']=child.returncode
            if child.returncode:report['child_error']=child.stderr[-1500:]
            else:report['child']=json.loads((out/'child.json').read_text(encoding='utf-8'))
        messages=report.get('child',{}).get('messages',[])
        report['passed']=bool(len(needs)==2 and sum(n['status']=='superseded' for n in needs)==1
            and report.get('child',{}).get('pid')!=os.getpid() and len(messages)==1 and '伸展' in messages[0]['content'])
    finally:
        if s:s.close()
        report['ledger_after']=guard.summary();usage=[x.get('usage') or {} for x in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usage),'estimated_cny':(ins*.35+outs*1.4)/1e6}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('passed','billing')},ensure_ascii=False))


if __name__=='__main__':main()
