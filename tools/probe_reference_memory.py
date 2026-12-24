"""Metered local semantics around kernel referents; isolated data, no QQ send."""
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
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization
from psyche.local_cognitive_kernel import LocalCognitiveKernel


def run(out,reuse=None):
    out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=live['ego_model'],base_url=live['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'passed':False,'calls':[],'cases':{},'ledger_before':guard.summary(),
        'scope':'isolated fictional examples; real local language; no QQ or production state writes'}
    subject=None
    def save():(out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=12:raise RuntimeError('twelve-request experiment limit')
                row={'number':len(report['calls'])+1};report['calls'].append(row)
                (out/f"request-{row['number']}.json").write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f"response-{row['number']}.json").write_bytes(body)
                    row['usage']=json.loads(body).get('usage');return io.BytesIO(body)
                except Exception as exc:row['error']=type(exc).__name__;raise
                finally:save();print(json.dumps(row),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                if reuse:
                    import shutil
                    shutil.copytree(reuse/'individual',out/'individual')
                    report['prior_evidence']=str(reuse/'report.json')
                subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':False,
                    'ego_model':live['ego_model'],'openai_base_url':live['openai_base_url']})
                k=subject.k;s=subject.session;o=subject.orch
                o.ego.config.openai_api_key=live.get('openai_api_key') or os.environ['OPENAI_API_KEY']
                k.symbolizer=LocalSymbolization(o,background=False)
                def interpret(source,text):
                    k.ingest(s,source,text);o.ego.config.remote_calls_enabled=True
                    result=k.symbolizer.interpret(s,source,text)
                    if result['status']!='interpreted':result=k.symbolizer.interpret(s,source,text)
                    o.ego.config.remote_calls_enabled=False
                    report['cases'][source]={'text':text,'result':result};save()
                    if result['status']!='interpreted':raise RuntimeError('local interpretation failed: '+source)
                    k.adopt(s,source,text,result['proposal'],result['call_id'])
                    with o.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(source,))
                    return k.state(s)
                if reuse:
                    checks=[]
                    for source,text,original,dimension in [
                        ('condition-query','试验体甲受到蓝色光线照射的时候会排出氧气吗？','conditions','condition'),
                        ('fiction-query','《星园》里那位阿青有什么本领？','worlds','world')]:
                        state=interpret(source,text)
                        needs=[n for n in state['needs'] if n['source_id']==source and n.get('mode')=='answer']
                        frames=[k.meaning.frame(state,n) for n in needs]
                        passed=any(any(e['source_id']==original and e.get('context',{}).get(dimension) for e in f['evidence']) for f in frames)
                        checks.append(passed);report['cases'][source]['frames']=frames
                        if passed:
                            target=next(n for n,f in zip(needs,frames) if f['evidence']);o.ego.config.remote_calls_enabled=True
                            attempts=[];accepted=False
                            for _ in range(2):
                                state=k.state(s);need=next(n for n in state['needs'] if n['id']==target['id'])
                                frame=k.meaning.frame(state,need)
                                wording=k.symbolizer.realize(s,source,frame);entry={'wording':wording};attempts.append(entry)
                                if wording['status']!='interpreted':break
                                need.update(draft=wording['proposal']['text'],realization_call=wording['call_id'])
                                k.save(s,state,'actual_probe_wording_received',{'source_id':source})
                                entry['review_result']=k.expression.review(s,state,need,frame)
                                state=k.state(s);need=next(n for n in state['needs'] if n['id']==target['id'])
                                entry['selected_text']=need.get('draft');entry['phase']=need.get('phase')
                                if need.get('phase')=='ready_to_express':accepted=True;break
                            report['cases'][source]['expression_attempts']=attempts;checks.append(accepted)
                            o.ego.config.remote_calls_enabled=False
                    report['passed']=bool(checks) and all(checks)
                    return
                first=interpret('seed','光合作用是一种植物利用光能合成有机物的过程。它的作用是把光能转化为化学能。')
                known={a['subject'] for a in first.get('assertions',[]) if a.get('status')=='active'}
                state=interpret('paraphrase','刚才那个把阳光变成养分的过程，它有什么作用？')
                needs=[n for n in state['needs'] if n['source_id']=='paraphrase' and n.get('mode')=='answer']
                frames=[k.meaning.frame(state,n) for n in needs]
                report['paraphrase_same_referent']=any(n['subject'] in known for n in needs)
                report['paraphrase_recalled_evidence']=any(f['evidence'] for f in frames)
                report['frames']=frames
                remembered=k.state(s)
                k=o.local_kernel=LocalCognitiveKernel(o);k.symbolizer=LocalSymbolization(o,background=False)
                report['restart_exact_memory']=k.state(s)==remembered
                report['restart_same_evidence']=[k.meaning.frame(k.state(s),n)['evidence'] for n in needs]==[f['evidence'] for f in frames]
                state=interpret('conditions','在蓝光照射条件下，试验体甲会释放氧气；在黑暗条件下，试验体甲不会释放氧气。')
                claims=[a for a in state.get('assertions',[]) if a['source_id']=='conditions' and a['status']=='active']
                report['conditional_claims']=claims
                report['conditions_retained']=len(claims)>=2 and len({json.dumps(a.get('context',{}),sort_keys=True) for a in claims})>=2 and all(a.get('context',{}).get('condition') for a in claims)
                state=interpret('worlds','现实中的阿青是一位园艺师。小说《星园》里的同名角色阿青能制造恒星。')
                claims=[a for a in state.get('assertions',[]) if a['source_id']=='worlds' and a['status']=='active']
                report['world_claims']=claims
                report['worlds_distinguished']=len({a['subject'] for a in claims})>=2 and any(a.get('context',{}).get('world') for a in claims)
                if frames and any(f['evidence'] for f in frames):
                    frame=next(f for f in frames if f['evidence']);o.ego.config.remote_calls_enabled=True
                    report['realization']=k.symbolizer.realize(s,'paraphrase',frame)
                    o.ego.config.remote_calls_enabled=False
                report['passed']=all(report.get(name) for name in ('paraphrase_same_referent','paraphrase_recalled_evidence','restart_exact_memory','restart_same_evidence','conditions_retained','worlds_distinguished')) and report.get('realization',{}).get('status')=='interpreted'
    except Exception as exc:report['error']=type(exc).__name__+': '+str(exc)
    finally:
        if subject:subject.orch.ego.config.remote_calls_enabled=False;subject.close()
        report['ledger_after']=guard.summary()
        usage=[r.get('usage') or {} for r in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'requests':len(usage),'input_tokens':ins,'output_tokens':outs,'known_tokens':ins+outs,
            'unknown_usage_calls':sum(not u for u in usage),'estimated_cny':(ins*.35+outs*1.4)/1e6,'basis':'existing user-supplied trial rates; not provider invoice'}
        report['finished_at']=time.time();save()
        print(json.dumps({k:report.get(k) for k in ('passed','error','billing')},ensure_ascii=False),flush=True)


if __name__=='__main__':run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve() if len(sys.argv)>2 else None)
