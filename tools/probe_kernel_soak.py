"""Two real background-worker processes, continued experience and quiet idle."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject
from tools.probe_experience_chain import persona,offer


def child(path,phase,output):
    s=Subject(path);samples=[]
    if phase==0:persona(s)
    offer(s,f'phase-{phase}.txt',f'植物第 {phase} 次实际接触有新的观察。','controlled-source')
    s.orch.deliberation_worker.enabled=True
    report={'pid':os.getpid(),'phase':phase,'model_calls':0,'samples':samples}
    try:
        with patch.object(s.orch.ego,'_try_model',side_effect=AssertionError('No LLM')),patch('urllib.request.urlopen',side_effect=AssertionError('Offline experiment')):
            s.orch.start_background_workers();start=time.monotonic();cpu=time.process_time()
            for index in range(5):
                time.sleep(12)
                state=s.k.state(s.session)
                inquiry=next(n for n in state['needs'] if n.get('mode')=='inquiry')
                sample={'elapsed':round(time.monotonic()-start,2),'state_version':state['version'],
                    'contacts':len(inquiry['contacts']),'knowledge':len(inquiry['knowledge']),
                    'worker_alive':s.orch.deliberation_worker.is_alive(),'errors':s.orch.deliberation_worker.errors_count}
                samples.append(sample);output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                print(json.dumps(sample),flush=True)
            report['cpu_seconds']=round(time.process_time()-cpu,3)
            report['identity']=state['self_id'];report['receipts']=[c['receipt_id'] for c in inquiry['contacts']]
            report['passed']=all(x['worker_alive'] and x['errors']==0 and x['contacts']==phase+1 for x in samples)
            report['quiet_state_stable']=len({x['state_version'] for x in samples[1:]})==1
    finally:
        s.close();report['worker_stopped']=not s.orch.deliberation_worker.is_alive()
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


def main():
    if sys.argv[1]=='--child':return child(Path(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]))
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False);phases=[]
    for phase in range(2):
        output=out/f'phase-{phase}.json'
        process=subprocess.run([sys.executable,'-X','utf8',__file__,'--child',str(out/'run'),str(phase),str(output)],cwd=ROOT,timeout=85)
        if process.returncode:raise RuntimeError('Background child failed')
        phases.append(json.loads(output.read_text(encoding='utf-8')))
    report={'scope':'two 60-second real worker runs; fixture persona; actual files; no model/network/QQ',
        'phases':phases,'passed':all(p['passed'] and p['quiet_state_stable'] and p['worker_stopped'] for p in phases)
            and phases[0]['pid']!=phases[1]['pid'] and phases[0]['identity']==phases[1]['identity']
            and set(phases[0]['receipts']).issubset(phases[1]['receipts'])}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':report['passed']},ensure_ascii=False))


if __name__=='__main__':main()
