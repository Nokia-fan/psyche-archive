"""Verify the running kernel can finish two inputs with its HTTP console offline."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen

from psyche.conversation_runtime import ConversationMailbox
from tools.calibration_workbench import WorkbenchServer
from tools.live_conversation import LiveConversation

ROOT=Path(__file__).resolve().parents[1]


@contextmanager
def http(root):
    with WorkbenchServer(0,LiveConversation(root)) as server:
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


def wait_for(fn, timeout):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        result=fn()
        if result:
            return result
        time.sleep(.25)
    raise RuntimeError('Timed out waiting for '+fn.__name__)


def verify(root):
    proc=subprocess.Popen([sys.executable,'-B','-X','utf8','-m','tools.conversation_kernel_host',
                           '--root',str(root)],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        mail=ConversationMailbox(root/'instance/db/psyche_history.db')
        def ready():
            if proc.poll() is not None:
                raise RuntimeError('Kernel stopped during start')
            if not mail.path.exists():
                return False
            with mail.connection() as c:
                return c.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_service'").fetchone()
        wait_for(ready,35)
        receipts=[]
        with http(root) as url:
            for material in ('你感觉怎么样','说出你的想法'):
                data=json.dumps(dict(text=material,request_id=str(uuid.uuid4()))).encode()
                req=Request(url+'/api/input',data=data,headers={'Content-Type':'application/json'})
                start=time.monotonic()
                with urlopen(req,timeout=8) as res:
                    assert res.status==202
                    receipt=json.load(res)
                receipts.append(dict(source=receipt['id'],material=material,status=receipt['status'],
                                     ack_ms=round((time.monotonic()-start)*1000,1)))
        disconnected=time.time()
        def completed():
            with mail.connection() as c:
                rows=c.execute('SELECT status,error FROM conversation_mail ORDER BY seq').fetchall()
                if any(r['status']=='error' for r in rows):
                    raise RuntimeError(str([dict(r) for r in rows]))
                return len(rows)==2 and all(r['status']=='done' for r in rows)
        wait_for(completed,240)
        before_reconnect=time.time()
        with http(root) as url:
            state=json.load(urlopen(url+'/api/state',timeout=12))
            trace=json.load(urlopen(url+'/api/trace?after=0&limit=500',timeout=12))
        events=state['events']
        assert {e['source_id'] for e in events}=={r['source'] for r in receipts}
        assert all(disconnected<e['created_at']<before_reconnect for e in events)
        assert all(e['metadata'].get('expression_origin')=='kernel_native_dialogue' for e in events)
        assert len({e['id'] for e in events})==len(events)
        assert trace['events'] and any(e['terms'] for e in trace['events'])
        return dict(receipts=receipts, http_offline_seconds=round(before_reconnect-disconnected,2),
                    expressions=[dict(text=e['text'],id=e['id'],source=e['source_id'],created_at=e['created_at'],
                                     stance=e['metadata'].get('stance')) for e in events],
                    expressions_stored_while_http_offline=True, kernel_pid_unchanged=proc.poll() is None,
                    retained_trace_events=trace['latest']-trace['oldest']+1,
                    trace_example=next(e for e in trace['events'] if e['terms']))
    finally:
        proc.terminate()
        proc.wait(timeout=12)


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='conversation-acceptance-') as work:
        result=verify(Path(work))
    report=ROOT/'docs/verification/resident_conversation_20261125.json'
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))
