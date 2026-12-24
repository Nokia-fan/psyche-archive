"""Record wall-clock service and business evidence without stimulating the agent."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from psyche.service_monitor import probe_services,request_json
from psyche.source_version import source_fingerprint


def observe(output, duration=28800, interval=15):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    started=time.time()
    clock_start=time.monotonic()
    source=source_fingerprint()
    count=0
    failures=0
    pids=set()
    sources=set()
    first_business=None
    last_business=None
    max_gap=0
    previous=0
    with (output/'samples.jsonl').open('x',encoding='utf-8') as stream:
        while True:
            elapsed=time.monotonic()-clock_start
            max_gap=max(max_gap,elapsed-previous)
            previous=elapsed
            sample={'elapsed_sec':elapsed,'health':probe_services()}
            try:
                business=request_json('http://127.0.0.1:8000/api/autonomy/acceptance/snapshot')['business']
                sample['business']=business
                first_business=first_business or business
                last_business=business
            except Exception as exc:
                sample['business_error']=type(exc).__name__
            count+=1
            failures+=int(sample['health']['state']!='ok' or 'business_error' in sample)
            live=sample['health']['services']['psyche']
            if live.get('pid'):
                pids.add(live['pid'])
            if live.get('loaded_source_fingerprint'):
                sources.add(live['loaded_source_fingerprint'])
            stream.write(json.dumps(sample,ensure_ascii=False)+'\n')
            stream.flush()
            elapsed=time.monotonic()-clock_start
            complete=elapsed>=duration
            report={'status':'OBSERVATION_COMPLETE' if complete else 'RUNNING',
                    'acceptance_status':'NOT_VERIFIED',
                    'scope':'read-only real-duration production observation; no synthetic user/model/tool activity',
                    'started_at':started,'updated_at':time.time(),'requested_duration_sec':duration,
                    'elapsed_sec':elapsed,'samples':count,'degraded_samples':failures,
                    'maximum_sample_gap_sec':max_gap,'pids':sorted(pids),
                    'source_at_start':source,'loaded_sources':sorted(sources),
                    'source_unchanged':source_fingerprint()==source and sources=={source},
                    'business_before':first_business,'business_latest':last_business,
                    'limitations':['No claim of learning transfer or full AV2 acceptance.',
                                   'Sleep, missing samples, rest and outages remain visible in evidence.']}
            temporary=output/'report.tmp'
            temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            temporary.replace(output/'report.json')
            if complete:
                return report
            time.sleep(min(interval,max(0,duration-elapsed)))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',required=True)
    parser.add_argument('--duration',type=float,default=28800)
    parser.add_argument('--interval',type=float,default=15)
    args=parser.parse_args()
    if args.duration<=0 or args.interval<=0:
        parser.error('duration and interval must be positive')
    print(json.dumps(observe(args.out,args.duration,args.interval),ensure_ascii=False))
