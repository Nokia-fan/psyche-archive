"""Isolated metered recovery of actual read-back and source-candidate material."""
import io,json,os,sqlite3,sys,time,urllib.request
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport
from psyche.local_symbolization import LocalSymbolization,language_units
from models.schemas import ModelCallRecord


def main():
 out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
 live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
 with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
  c.row_factory=sqlite3.Row
  failed=c.execute("SELECT l.*,m.prompt_tokens,m.completion_tokens FROM local_symbolization_calls l JOIN model_calls m ON l.call_id=m.call_id WHERE l.purpose='interpret_expression' AND l.error LIKE 'Expecting value:%' AND m.completion_tokens=500 ORDER BY l.created_at DESC LIMIT 1").fetchone()
  searches=c.execute("SELECT action_id,params_json,result_json FROM actions WHERE tool_name='web_fetch' AND status='success' ORDER BY timestamp DESC").fetchall()
  search=next(r for r in searches if parse_qs(urlsplit(json.loads(r['params_json']).get('url','')).query).get('srsearch')==['《罗小黑战记》原声带'])
  peer=c.execute("SELECT source_id,text FROM kernel_inputs WHERE origin='external' AND text LIKE '%我最近在循环《罗小黑战记》%' ORDER BY created_at DESC LIMIT 1").fetchone()
 guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
  model='deepseek-flash',base_url=live['llm']['openai_base_url'],authorized_profile='daily-dialogue-20261115-extension',token_limit=600000,call_limit=220)
 report={'started_at':time.time(),'scope':'isolated actual material; no QQ send; maximum five requests','calls':[],'results':[]}
 def save():
  ins=sum((r.get('usage') or {}).get('prompt_tokens',0) for r in report['calls']);outs=sum((r.get('usage') or {}).get('completion_tokens',0) for r in report['calls'])
  report['usage']={'calls':len(report['calls']),'input_tokens':ins,'output_tokens':outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,'unknown_usage':sum(not r.get('usage') and not r.get('blocked') for r in report['calls'])}
  (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
 subject=None
 try:
  with credential_environment('G:/Hermes/.env'),guard:
   transport=urllib.request.urlopen
   def metered(req,*args,**kwargs):
    if len(report['calls'])>=5:raise RuntimeError('isolated probe request scope completed')
    i=len(report['calls'])+1;entry={'number':i,'max_tokens':json.loads(req.data).get('max_tokens')};report['calls'].append(entry)
    (out/f'request-{i}.json').write_bytes(req.data)
    try:
     with transport(req,*args,**kwargs) as response:body=response.read()
     parsed=json.loads(body);entry.update(usage=parsed.get('usage'),finish_reason=parsed.get('choices',[{}])[0].get('finish_reason'))
     (out/f'response-{i}.json').write_bytes(body);return io.BytesIO(body)
    except Exception as e:entry.update(error=type(e).__name__,blocked=type(e).__name__=='TrialBudgetExceeded');raise
    finally:save();print(json.dumps(entry),flush=True)
   with patch('urllib.request.urlopen',side_effect=metered):
    subject=Subject(out/'individual',llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']})
    subject.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
    subject.k.symbolizer=LocalSymbolization(subject.orch)
    source='actual-stalled-readback';payload=json.loads(failed['input_json'])
    if '--unit' in sys.argv:
     payload['text']=language_units(payload['text'])[1]
     report['scope']='isolated difficult sentence from actual stalled draft plus actual search candidates; no QQ send'
    with subject.orch.db._get_connection() as c:c.execute('INSERT INTO local_symbolization_calls VALUES (?,?,?,?,?,?,?,?)',
     ('historical-capacity-evidence',subject.session,source,'interpret_expression',failed['input_json'],failed['output_text'],failed['error'],time.time()-1))
    subject.orch.db.record_model_call(ModelCallRecord(call_id='historical-capacity-evidence',caller='historical_fixture_not_new_charge',model_name='deepseek-flash',status='parse_error',prompt_tokens=failed['prompt_tokens'],completion_tokens=500))
    for _ in range(3):
     result=subject.k.symbolizer.interpret_expression(subject.session,source,payload['text'],payload['speech_meanings'])
     report['results'].append({'case':'actual_stalled_readback','result':result});save()
     if result['status']=='interpreted':break
    from psyche.experiential_continuity import Reading
    items=[]
    for i,item in enumerate(json.loads(json.loads(search['result_json'])['result']['body'])['query']['search']):
     parser=Reading();parser.feed(item.get('snippet',''));items.append({'resource_id':'candidate-'+str(i),'title':item['title'],'snippet':parser.text()[:400]})
    catalog={'receipt_id':search['action_id'],'query':'《罗小黑战记》原声带','focus':{'name':'《罗小黑战记》原声带',
      'grounds':[{'source_id':peer['source_id'],'quote':peer['text']}],'lived_links':[]},'items':items}
    while len(report['calls'])<5:
     result=subject.k.source_candidates.interpret(subject.session,'actual-search-candidates',json.dumps(catalog,ensure_ascii=False))
     report['results'].append({'case':'actual_search_candidates','material':catalog,'result':result});save()
     if result['status']=='interpreted' or any(r.get('blocked') for r in report['calls']):break
 finally:
  if subject:subject.close()
  report['finished_at']=time.time();report['ledger']=guard.summary();save()
 print(json.dumps({'usage':report['usage'],'results':[{'case':r['case'],'status':r['result']['status'],'error':r['result'].get('error')} for r in report['results']]},ensure_ascii=False))


if __name__=='__main__':main()
