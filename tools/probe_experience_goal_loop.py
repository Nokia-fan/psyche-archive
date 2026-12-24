"""Bounded real symbolization around a kernel-owned new-question/read loop."""
import io,json,os,sys,time,urllib.request
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization
from psyche.kernel_social import digest


def run(out,reuse=None,resume_expression=False,scope_cases=False):
    out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=live['ego_model'],base_url=live['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'passed':False,'calls':[],'scope':'fictional participant; real language and local IO; no QQ send','ledger_before':guard.summary()}
    def save():(out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    subject=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=8:raise RuntimeError('eight-request experiment limit')
                row={'number':len(report['calls'])+1};report['calls'].append(row)
                (out/f"request-{row['number']}.json").write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f"response-{row['number']}.json").write_bytes(body)
                    row['usage']=json.loads(body).get('usage');return io.BytesIO(body)
                except Exception as exc:
                    row.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(row),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                if reuse:
                    import shutil
                    shutil.copytree(Path(reuse)/'individual',out/'individual')
                    report['reused_actual_individual']=str(Path(reuse).resolve())
                subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,
                    'ego_model':live['ego_model'],'openai_base_url':live['openai_base_url']})
                k=subject.k;s=subject.session;o=subject.orch
                o.ego.config.openai_api_key=live.get('openai_api_key') or os.environ['OPENAI_API_KEY']
                o.ego.self_concept='我是 phi。我重视理解，也珍惜与人的联系。'
                k.symbolizer=LocalSymbolization(o,background=False);k.prepare_session(s);k.bind_interlocutor(s,'小岚','fictional-participant')
                with o.db._get_connection() as c:c.execute("UPDATE session_bindings SET channel='qq',bot_account='test-bot',sender_id='fictional-peer' WHERE internal_session_id=?",(s,))
                persona=json.dumps(k.social.local_persona(s),ensure_ascii=False);source='persona_'+digest(k.social.persona())
                if scope_cases:
                    report['scope_cases']=[]
                    for index,(text,expected) in enumerate([
                        ('那我说点别的，你听着就行','encounter'),
                        ('以后不要主动联系我，直到我明确说可以恢复。','persistent')]):
                        decoded=k.social.interpret_preference_scope(s,'scope-case-'+str(index),json.dumps(
                            {'source_id':'scope-case-'+str(index),'text':text,'quote':text,'preference':'silence'},ensure_ascii=False))
                        report['scope_cases'].append({'text':text,'expected':expected,'result':decoded})
                    report['passed']=all(r['result'].get('status')=='interpreted' and r['result']['proposal']['scope']==r['expected'] for r in report['scope_cases'])
                    return
                if resume_expression:
                    prior=json.loads((Path(reuse)/'report.json').read_text(encoding='utf-8'))
                    receipt=prior['frame']['evidence'][0]['source_id']
                    state=k.state(s);need=next(n for n in state['needs'] if n.get('response_kind')=='share_learning' and n['source_id']==receipt)
                    frame=k.meaning.frame(state,need)
                    assert frame['speech_meanings']==prior['frame']['speech_meanings'],'Selected meanings changed; wording needs a new experiment'
                    report.update(formed_questions=prior['formed_questions'],local_steps=prior['local_steps'],frame=frame,
                        wording=prior['wording'],reused_expression_from=str(Path(reuse).resolve()))
                    text=prior['wording']['proposal']['text']
                    decoded=k.symbolizer.interpret_expression(s,need['source_id'],text,frame['speech_meanings'],source_kind='background')
                    errors=k.expression.check(text,decoded.get('proposal'),frame['speech_meanings'])
                    report.update(readback=decoded,meaning_errors=errors,passed=decoded['status']=='interpreted' and not errors)
                    return
                if not reuse:
                    result=k.symbolizer.interpret(s,source,persona,purpose='compile_persona')
                    report['persona']=result
                    if result['status']!='interpreted':return
                    k.adopt(s,source,persona,result['proposal'],result['call_id']);k.desire.ensure(s)
                for source,text in ([] if reuse else [('first','我在照料一盆绿萝，昨天给它浇了水。'),('second','今天我看到那盆绿萝又长了一片新叶。')]):
                    o.ego.config.remote_calls_enabled=True;k.ingest(s,source,text)
                    decoded=k.symbolizer.interpret(s,source,text);report[source]=decoded;save()
                    if decoded['status']!='interpreted':return
                    k.adopt(s,source,text,decoded['proposal'],decoded['call_id'])
                    with o.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
                    o.ego.config.remote_calls_enabled=False
                    for _ in range(20):
                        step=k.advance(s,local_only=True)
                        if not step['handled']:break
                state=k.state(s);inquiries=[n for n in state['needs'] if n.get('origin')=='own_question_from_encounter']
                report['formed_questions']=inquiries;save()
                if not inquiries:return
                inquiry=inquiries[0];topic=state['entities'][inquiry['topic']]['name']
                o.ego.config.remote_calls_enabled=False
                path=Path(o.tools.workspace_root)/'public-reading.txt';path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(topic+'的叶片参与光合作用，叶片增长也受环境条件影响。',encoding='utf-8')
                resource=k.continuity.encounter(s,kind='file',location=str(path.resolve()),topic_names=[topic],source_id='public-laboratory-reading')
                state=k.state(s);state['entities'][resource]['sharing_scope']='public_web';k.save(s,state,'declared_public_experiment_material',{})
                from psyche.local_cognitive_kernel import LocalCognitiveKernel
                k=o.local_kernel=LocalCognitiveKernel(o);k.symbolizer=LocalSymbolization(o,background=False)
                steps=[]
                for _ in range(30):
                    step=k.advance(s,local_only=True);steps.append(step)
                    if step.get('action')=='inquiry_contact':break
                report['local_steps']=steps;save()
                if steps[-1].get('resource')!=resource or not steps[-1].get('success'):return
                receipt=steps[-1]['receipt_id'];state=k.state(s)
                record=next(r for r in state['contact_understandings'].values() if r['receipt_id']==receipt)
                with o.db._get_connection() as c:text=c.execute('select text from kernel_inputs where source_id=?',(record['request_id'],)).fetchone()[0]
                o.ego.config.remote_calls_enabled=True
                decoded=k.referents.interpret(s,record['request_id'],text);report['reading_meaning']=decoded;save()
                if decoded['status']!='interpreted':return
                k.referents.adopt(s,record['request_id'],decoded['proposal'],decoded['call_id'])
                k.attention.reconcile(s);state=k.state(s)
                needs=[n for n in state['needs'] if n.get('response_kind')=='share_learning' and n['source_id']==receipt]
                if not needs:return
                need=needs[-1];frame=k.meaning.frame(state,need);report['frame']=frame
                wording=k.symbolizer.realize(s,need['source_id'],frame,source_kind='background');report['wording']=wording;save()
                if wording['status']!='interpreted':return
                text=wording['proposal']['text'];decoded=k.symbolizer.interpret_expression(s,need['source_id'],text,frame['speech_meanings'],source_kind='background')
                errors=k.expression.check(text,decoded.get('proposal'),frame['speech_meanings'])
                report.update(readback=decoded,meaning_errors=errors,passed=decoded['status']=='interpreted' and not errors)
    finally:
        if subject:subject.close()
        usage=[v.get('usage') or {} for v in report['calls']]
        ins=sum(v.get('prompt_tokens',0) for v in usage);outs=sum(v.get('completion_tokens',0) for v in usage)
        report['billing']={'input_tokens':ins,'output_tokens':outs,'known_tokens':ins+outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not v.get('usage') and not v.get('blocked_before_send') for v in report['calls']), 'basis':'historical assumed rates, not invoice'}
        report['ledger_after']=guard.summary();save();print(json.dumps({'passed':report['passed'],'billing':report['billing']}),flush=True)


if __name__=='__main__':run(Path(sys.argv[1]).resolve(),sys.argv[2] if len(sys.argv)>2 and not sys.argv[2].startswith('--') else None,'--resume-expression' in sys.argv,'--scope-cases' in sys.argv)
