"""Metered daily conversation experiment on an isolated persistent individual."""
import io
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport,primary_tests
from models.schemas import InboundEventRecord


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    authorized={'authorized_profile':'daily-dialogue-20261115','token_limit':500000,'call_limit':200} if '--approved-extended-window' in sys.argv else {}
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
                            model='deepseek-flash',base_url=live['llm']['openai_base_url'],**authorized)
    report={'calls':[],'runs':[],'checks':{},'ledger_before':guard.summary(),'started_at':time.time()}
    s=None
    def save():
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    def opened():
        subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,
            'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},card=card)
        subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
        subject.k.bind_interlocutor(subject.session,'Lu','experiment-participant')
        return subject
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def counted(req,*args,**kwargs):
                if len(report['calls'])>=36:raise RuntimeError('isolated experiment call budget exhausted')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{n}.json').write_bytes(body)
                    entry['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                except Exception as exc:
                    entry['error']=type(exc).__name__
                    entry['blocked_before_send']=type(exc).__name__=='TrialBudgetExceeded'
                    raise
                finally:
                    save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=counted):
                s=opened()
                def say(text):
                    result=s.say(text)
                    deadline=time.time()+90
                    while time.time()<deadline and not any(c.get('blocked_before_send') for c in report['calls']):
                        status=s.k.status()
                        if not status['pending_inputs'] and not status['pending_realizations']:break
                        time.sleep(.5);step=s.turn();result['steps'].append(step)
                    if any(c.get('blocked_before_send') for c in report['calls']):
                        report['runs'].append(result);save();raise RuntimeError('Shared trial window unavailable; no further paid attempts')
                    event=result['admission']['inbound_event_id']
                    with s.orch.db._get_connection() as c:
                        result['new_messages']=[dict(r) for r in c.execute("SELECT message_id,content FROM messages WHERE session_id=? AND role='assistant' AND timestamp>=(SELECT timestamp FROM inbound_events WHERE event_id=?) ORDER BY timestamp",(s.session,event))]
                    report['runs'].append(result);save()
                    print(json.dumps({'input':text,'replies':[m['content'] for m in result['new_messages']]},ensure_ascii=False),flush=True)
                    return '\n'.join(m['content'] for m in result['new_messages'])
                now=time.time()
                for eid,content,stamp in [('peer-1','我最近开始练吉他。',now-90),('peer-2','手指有点疼，不过能弹出第一首曲子了。',now-80)]:
                    s.orch.db.save_inbound_event(InboundEventRecord(event_id=eid,channel='web',bot_account='local_bot',
                        sender_id='peer-ahe',platform_message_id=eid,content=content,timestamp=stamp,
                        raw_data={'sender':{'nickname':'阿禾','user_id':'peer-ahe'}}))
                progress=say('你们刚才聊得怎么样？')
                report['checks']['progress_clarifies_without_fabricating']=bool(progress) and not any(x in progress for x in ('还没聊','没聊什么','刚接上话'))
                s.close();s=opened()
                named=say('阿禾')
                report['checks']['ellipsis_after_restart_retrieves_actual_experience']='吉他' in named
                say('我们随便聊一会儿吧。')
                day=say('今天排练终于没弹错，挺开心的。')
                report['checks']['daily_experience_answered']=bool(day) and any(x in day for x in ('排练','弹','练')) and '什么好事' not in day
                feedback=say('别像写报告那样分析我，随便聊两句就好。')
                s.close();s=opened()
                next_reply=say('我准备周末再练一首。')
                report['checks']['feedback_acknowledged_and_conversation_continues']=bool(feedback and next_reply)
                say('我平时更喜欢喝茶。')
                before=say('那我练完你觉得喝点什么合适？')
                say('不过最近喝茶睡不着，我现在改喝温牛奶了。')
                s.close();s=opened()
                after=say('我现在平时更喜欢喝什么？')
                report['checks']['correction_changes_later_answer_after_restart']='牛奶' in after
                appearance=say('你那个大耳机平时拿来干嘛？')
                report['checks']['persona_question_answered']=bool(appearance)
                # Single symbolization followed by independent local work and read-back.
                target=s.path/'workspace'/'practice-note.txt';target.parent.mkdir(parents=True,exist_ok=True)
                text=f'把文件 {target.as_posix()} 的完整内容写成「周末练琴，喝温牛奶」。'
                admission=s.orch.cognition.accept_web(text);steps=[]
                for _ in range(8):
                    step=s.turn();steps.append(step)
                    if step.get('action')=='symbolize_local_material' or 'failed' in step.get('action',''):break
                calls=len(report['calls']);s.close();s=opened();s.orch.ego.config.remote_calls_enabled=False
                for _ in range(12):
                    step=s.turn();steps.append(step)
                    if not step.get('handled'):break
                report['runs'].append({'input':text,'admission':admission,'steps':steps})
                report['checks']['local_action_after_restart_without_llm']=target.exists() and target.read_text(encoding='utf-8')=='周末练琴，喝温牛奶' and calls==len(report['calls'])
                report['messages']=s.messages()
                with s.orch.db._get_connection() as c:
                    report['language_errors']=[dict(r) for r in c.execute('SELECT purpose,error FROM local_symbolization_calls WHERE error IS NOT NULL')]
                    report['selected_frames']=[json.loads(r[0]) for r in c.execute("SELECT input_json FROM local_symbolization_calls WHERE purpose='realize_kernel_expression'")]
                s.close();s=None
        report['primary']=primary_tests(out/'primary')
        report['checks']['experience_changes_free_choice']=all(r['passed'] for r in report['primary']['normal']+report['primary']['boundary'])
        report['passed']=all(report['checks'].values())
    finally:
        if s:s.close()
        report['ledger_after']=guard.summary()
        usages=[c.get('usage') or {} for c in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usages);outs=sum(u.get('completion_tokens',0) for u in usages)
        report['billing']={'attempts':len(usages),'input_tokens':ins,'output_tokens':outs,'total_tokens':ins+outs,
            'unknown_usage_calls':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls']),
            'blocked_before_send':sum(bool(c.get('blocked_before_send')) for c in report['calls']),
            'estimated_cny':(ins*.35+outs*1.4)/1e6,
            'basis':'historical user rates .35/M input, 1.4/M output; not invoice'}
        save()
    print(json.dumps({k:report.get(k) for k in ('checks','billing','passed')},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
