"""Metered, isolated request/clarification/recall experiment; no QQ sends."""
import io
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
    guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
    report={'calls':[],'runs':[],'checks':{},'ledger_before':guard.summary(),
        'scope':'isolated web session, own database and file, real model; no production input or QQ sends'}
    subject=None
    def opened():
        s=Subject(out/'run',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
            'openai_base_url':live['llm']['openai_base_url']},card=card)
        s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        return s
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(report['calls'])>=18:raise RuntimeError('eighteen-request experiment exhausted')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                with transport(req,*args,**kwargs) as response:body=response.read()
                (out/f'response-{n}.json').write_bytes(body)
                entry['usage']=json.loads(body).get('usage')
                print(json.dumps({'call':n,'usage':entry['usage']}),flush=True)
                return io.BytesIO(body)
            with patch('urllib.request.urlopen',side_effect=counted):
                subject=opened();subject.k.bind_interlocutor(subject.session,'Lu','experiment-participant')
                def say(text):
                    r=subject.say(text);report['runs'].append(r);return r
                invitation=say('我们聊聊天。')
                subject.close();subject=opened()
                statement=say('我今天看了一部电影。')
                report['checks']['conversation_after_restart']=bool(invitation['new_messages'] and statement['new_messages'])
                vague=say('帮我改一下。')
                state=subject.k.state(subject.session)
                pending=subject.k.requests.context(state)
                report['checks']['clarification']=bool(vague['new_messages'] and any(p['state']=='awaiting_clarification' for p in pending))
                original=next((p['id'] for p in pending if p['state']=='awaiting_clarification'),None)
                subject.close();subject=opened()
                target=subject.path/'workspace'/'request-result.txt';target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text('旧内容',encoding='utf-8')
                text=f'刚才说要改的是文件 {target.as_posix()}，请把它的完整内容改成「验证 B」。'
                admission=subject.orch.cognition.accept_web(text);steps=[]
                for _ in range(8):
                    step=subject.turn();steps.append(step)
                    if step.get('action')=='symbolize_local_material' or 'failed' in step.get('action',''):break
                count=len(report['calls']);subject.orch.ego.config.remote_calls_enabled=False
                for _ in range(12):
                    step=subject.turn();steps.append(step)
                    if not step.get('handled'):break
                state=subject.k.state(subject.session)
                report['runs'].append({'input':text,'admission':admission,'steps':steps})
                report['file_content']=target.read_text(encoding='utf-8')
                report['checks']['clarification_continues_offline']=bool(original and target.read_text(encoding='utf-8')=='验证 B'
                    and subject.k.requests.outcome(state,state['requests'][original])['state']=='completed' and count==len(report['calls']))
                subject.orch.ego.config.remote_calls_enabled=True
                gap=say('请把外部设备 desk-speaker-17 的 volume 属性设置为字符串 5。')
                state=subject.k.state(subject.session)
                report['checks']['operation_gap_retained']=bool(gap['new_messages'] and any(
                    subject.k.requests.outcome(state,r)['state']=='blocked' for r in state['requests'].values()))
                recall=say('我刚才说今天看了什么？')
                report['checks']['recall']=any('电影' in m['content'] for m in recall['new_messages'])
                from models.schemas import InboundEventRecord
                import time
                subject.orch.db.save_inbound_event(InboundEventRecord(event_id='yesterday-contact',channel='web',
                    bot_account='local_bot',sender_id='local_user',platform_message_id='yesterday-contact',
                    content='你列表里有个联系人叫小麦，你看看。',timestamp=time.time()-86400))
                say('昨天的事情你还记得吗')
                topic=say('小麦')
                report['checks']['elliptical_followup']=any('小麦' in m['content'] for m in topic['new_messages'])
                report['messages']=subject.messages()
                report['requests']=state.get('requests',{})
                with subject.orch.db._get_connection() as conn:
                    report['language_errors']=[dict(r) for r in conn.execute('SELECT purpose,error FROM local_symbolization_calls WHERE error IS NOT NULL')]
                report['passed']=all(report['checks'].values())
    finally:
        if subject:subject.close()
        report['ledger_after']=guard.summary()
        usage=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'attempts':len(usage),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usage),'known_usage_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'basis':'previous user supplied rates; not invoice'}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('passed','checks','billing','language_errors','messages')},ensure_ascii=False))


if __name__=='__main__':main()
