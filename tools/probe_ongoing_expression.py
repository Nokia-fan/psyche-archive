"""Small paid end-to-end probe: encounter, own work, later chosen expression."""
import io,json,os,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    card['self_concept']+='\n【隔离实验兴趣】我喜欢植物，想理解植物。'
    model='deepseek-flash';guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=model,base_url=live['openai_base_url'],authorized_profile='daily-dialogue-20261115',token_limit=500000,call_limit=200)
    report={'started_at':time.time(),'calls':[],'checks':{},'steps':[]};s=None
    def save():(out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    def opened():
        s=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':model,'openai_base_url':live['openai_base_url']},card=card)
        s.orch.ego.config.openai_api_key=live.get('openai_api_key') or os.environ['OPENAI_API_KEY'];s.k.bind_interlocutor(s.session,'Lu','experiment-participant')
        return s
    def settle():
        end=time.time()+180
        while time.time()<end and len(report['calls'])<18:
            if any(c.get('blocked_before_send') for c in report['calls']):break
            step=s.turn();report['steps'].append({k:v for k,v in step.items() if k!='proposal'});save()
            status=s.k.status()
            if not step.get('handled') and not any(status.get(k,0) for k in ('pending_inputs','pending_realizations','pending_persona','runnable_needs')):break
            if not step.get('handled'):time.sleep(.5)
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=18:raise RuntimeError('experiment request cap reached')
                n=len(report['calls'])+1;entry={'number':n};report['calls'].append(entry)
                (out/f'request-{n}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{n}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage');return io.BytesIO(body)
                except Exception as exc:entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                s=opened();report['admission']=s.orch.cognition.accept_web('我今天观察了一盆植物，叶片变绿了。');settle()
                report['initial_messages']=s.messages();report['checks']['initial_encounter_expressed']=bool(s.messages())
                target=s.path/'workspace'/'plant-observation.txt';target.parent.mkdir(exist_ok=True)
                target.write_text('植物叶片含有叶绿素，植物需要适当的水。',encoding='utf-8')
                s.k.continuity.encounter(s.session,kind='file',location=str(target),topic_names=['植物'],source_id='experiment_environment')
                s.orch.ego.config.remote_calls_enabled=False;before=len(report['calls']);local=[]
                for _ in range(8):local.append(s.turn())
                state=s.k.state(s.session);reflections=[n for n in state['needs'] if n.get('response_kind')=='share_learning']
                report['local_steps']=local;report['formed_without_language']=reflections
                report['checks']['own_read_and_followup_selected_without_llm']=any(x.get('action')=='inquiry_contact' for x in local) and bool(reflections) and before==len(report['calls'])
                with s.orch.db._get_connection() as c:inbound=c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0]
                s.close();s=opened();settle();report['messages']=s.messages()
                with s.orch.db._get_connection() as c:
                    report['checks']['later_expression_without_new_message']=len(report['messages'])>len(report['initial_messages']) and c.execute('SELECT COUNT(*) FROM inbound_events').fetchone()[0]==inbound
                    report['model_errors']=[dict(r) for r in c.execute('SELECT purpose,error FROM local_symbolization_calls WHERE error IS NOT NULL')]
                report['checks']['later_expression_uses_actual_reading']=any('叶绿素' in m['content'] or '适当的水' in m['content'] for m in report['messages'][len(report['initial_messages']):])
                total=len(s.messages());s.close();s=opened();s.orch.ego.config.remote_calls_enabled=False
                for _ in range(5):s.turn()
                report['checks']['restart_does_not_replay_completed_expression']=len(s.messages())==total
                report['passed']=all(report['checks'].values())
    finally:
        if s:s.close()
        usage=[c.get('usage',{}) for c in report['calls']];ins=sum(x.get('prompt_tokens',0) for x in usage);outs=sum(x.get('completion_tokens',0) for x in usage)
        report['billing']={'calls':len(usage),'input_tokens':ins,'output_tokens':outs,'estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not c.get('usage') and not c.get('blocked_before_send') for c in report['calls'])}
        report['ledger']=guard.summary();save()
    print(json.dumps({k:report.get(k) for k in ('checks','billing','passed')},ensure_ascii=False))


if __name__=='__main__':main()
