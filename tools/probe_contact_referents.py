"""Four metered local referent interpretations; no QQ send or live mutation."""
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.request
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        dog=c.execute('SELECT source_id,text FROM kernel_inputs WHERE source_id=?',('kernel_action_0838eb00edce4fc2afe682507f48d26b',)).fetchone()
        book=c.execute("SELECT i.source_id,i.text FROM kernel_inputs i JOIN outbound_messages o ON o.source_event_id=i.source_id WHERE o.platform_id='514531202'").fetchone()
        origin=c.execute('SELECT source_id,text FROM kernel_inputs WHERE source_id=?',('qq_inbox_d2cec7922cac48fcf7b20a0638e4ecc9c322ab1f259952cc16ff66894e1463ae',)).fetchone()
        peer=c.execute("SELECT source_id,text FROM kernel_inputs WHERE origin='external' AND text='耳朵像蝴蝶翅膀一样展开，超可爱' ORDER BY created_at DESC LIMIT 1").fetchone()
        prior=c.execute("SELECT source_id,text FROM kernel_inputs WHERE origin='external' AND text='诶，蝴蝶犬我见过！' ORDER BY created_at DESC LIMIT 1").fetchone()
        habitat=c.execute("SELECT source_id,text FROM kernel_inputs WHERE source_id LIKE 'kernel_action_%' AND text LIKE '来源标题：香港蝴蝶列表%' ORDER BY created_at DESC LIMIT 1").fetchone()
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=live['llm']['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
    report={'started_at':time.time(),'scope':'isolated real local language; actual historical excerpts; no QQ send','calls':[],'cases':[]}
    def save():
        usage=[r.get('usage') or {} for r in report['calls']]
        ins=sum(u.get('prompt_tokens',0) for u in usage);outs=sum(u.get('completion_tokens',0) for u in usage)
        report['billing']={'calls':len(usage),'input_tokens':ins,'output_tokens':outs,
            'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'unknown_usage':sum(not r.get('usage') and not r.get('blocked_before_send') for r in report['calls'])}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    subject=None
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            transport=urllib.request.urlopen
            def metered(req,*args,**kwargs):
                if len(report['calls'])>=4:raise RuntimeError('four local cases completed')
                i=len(report['calls'])+1;entry={'number':i};report['calls'].append(entry)
                (out/f'request-{i}.json').write_bytes(req.data)
                try:
                    with transport(req,*args,**kwargs) as response:body=response.read()
                    (out/f'response-{i}.json').write_bytes(body);entry['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                except Exception as exc:entry.update(error=type(exc).__name__,blocked_before_send=type(exc).__name__=='TrialBudgetExceeded');raise
                finally:save();print(json.dumps(entry),flush=True)
            with patch('urllib.request.urlopen',side_effect=metered):
                subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']})
                subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
                subject.k.symbolizer=LocalSymbolization(subject.orch)
                for label,row,links,expected in [('dog_without_bridge',dog,[],'different_object'),
                    ('dog_after_actual_peer_analogy',dog,[{'source_id':peer['source_id'],'quote':peer['text'],'objects':['耳朵','蝴蝶翅膀'],
                        'preceding_context':[{'source_id':prior['source_id'],'quote':prior['text']}]}],'analogy'),
                    ('book_title_is_not_insect',book,[],'different_object'),
                    ('butterfly_habitat_is_related_not_identical',habitat,[],'related')]:
                    payload={'receipt_id':row['source_id'],'source':{'source_id':row['source_id'],'title':row['text'].splitlines()[0].removeprefix('来源标题：').rstrip('。'),'text':row['text']},
                        'focus':{'id':'insect-butterfly','name':'蝴蝶','grounds':[{'source_id':origin['source_id'],'quote':origin['text']}],'lived_links':links},'known_attributes':[],'named_objects':[]}
                    result=subject.k.referents.interpret(subject.session,label,json.dumps(payload,ensure_ascii=False,separators=(',',':')))
                    proposal=result.get('proposal') or {}
                    relation='analogy' if proposal.get('analogy') else 'related' if proposal.get('focus_relation') else proposal.get('relation')
                    report['cases'].append({'name':label,'expected':expected,'result':result,'effective_relation':relation,
                        'passed':result['status']=='interpreted' and relation==expected})
                    save()
                    if any(r.get('blocked_before_send') for r in report['calls']):break
    finally:
        if subject:subject.close()
        report['finished_at']=time.time();report['ledger']=guard.summary();save()
    print(json.dumps({'checks':[{'case':r['name'],'passed':r['passed']} for r in report['cases']],'billing':report['billing']},ensure_ascii=False))


if __name__=='__main__':main()
