"""Read-only evidence for the owner's unanswered 2026-11-17 question."""
import json,sqlite3,time,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from psyche.service_monitor import request_json
SOURCE='qq_inbox_0068f46e9c1eb2fdd0fa989827a5af5cc787f2364f55c073a3126815aeb20c75'
SESSION='sess_qq_1000000004_1000000008'
with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
    c.row_factory=sqlite3.Row
    state=json.loads(c.execute('select kernel_json from cognitive_sessions where session_id=?',(SESSION,)).fetchone()[0])
    needs=[n for n in state['needs'] if n.get('source_id')==SOURCE]
    calls=[dict(r) for r in c.execute('select l.purpose,l.error,l.created_at,m.prompt_tokens,m.completion_tokens from local_symbolization_calls l left join model_calls m on m.call_id=l.call_id where l.source_id=? order by l.created_at desc limit 8',(SOURCE,))]
    outgoing=[dict(r) for r in c.execute('select content,status,platform_id,failure_reason,created_at from outbound_messages where session_id=? order by created_at desc limit 3',(SESSION,))]
report={'at':time.time(),'needs':needs,'calls':calls,'outgoing':outgoing}
try:
    status=request_json('http://127.0.0.1:8000/api/runtime/status',timeout=20)
    report['runtime']={k:status.get(k) for k in ('pid','runtime_alive','local_kernel','loaded_source_fingerprint')}
except Exception as e:report['runtime_error']=type(e).__name__
out=ROOT/'runtime_data/qq-no-reply-20261117'/('followup-'+str(int(time.time()))+'.json')
out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
report['needs']=[{k:n.get(k) for k in ('id','status','phase','last_selected','retry_after','draft','expression_review_error','language_attempts')} for n in needs]
print(json.dumps(report,ensure_ascii=False))
