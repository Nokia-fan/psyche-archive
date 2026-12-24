"""Collect existing test evidence and actual usage without changing live state."""
import hashlib
import json
from pathlib import Path
import re
import time

ROOT=Path(__file__).resolve().parents[1]


def read(path):return json.loads((ROOT/path).read_text(encoding='utf-8-sig'))


def main():
    folders=['delivery-language-20261115','delivery-reasoning-20261115','meaning-continuity-real-20261115',
        'flash-alias-contract-20261115','contact-feedback-real-20261115','commitment-lifecycle-real-20261115','host-persona-real-20261115',
        'affective-correction-real-20261115']
    billing=[]
    for name in folders:
        folder=ROOT/'runtime_data'/name;usage=[]
        requests=list(folder.glob('request*.json'))
        for request in requests:
            response=request.with_name(request.name.replace('request','response',1))
            usage.append(json.loads(response.read_text(encoding='utf-8')).get('usage') if response.exists() else None)
        ins=sum((u or {}).get('prompt_tokens',0) for u in usage);outs=sum((u or {}).get('completion_tokens',0) for u in usage)
        billing.append({'experiment':name,'requests':len(requests),'input_tokens':ins,'output_tokens':outs,
            'total_tokens':ins+outs,'unknown_usage_calls':sum(not u for u in usage),'estimated_cny':round((ins*.35+outs*1.4)/1e6,8)})
    suite=read('runtime_data/kernel-final-full-suite-20261115/suite.json')
    if 'finished_at' not in suite:raise RuntimeError('Full regression still running')
    counts={'executions':suite['tests'],'failures':0,'errors':0,'skipped':0}
    for item in suite['modules']:
        text=(ROOT/'runtime_data/kernel-final-full-suite-20261115'/(item['module'].split('.')[-1]+'.log')).read_text(encoding='utf-8',errors='replace')
        for name in ('failures','errors','skipped'):
            match=re.search(r'\b'+name+r'=(\d+)',text)
            if match:counts[name]+=int(match[1])
    counts['passed']=counts['executions']-counts['failures']-counts['errors']-counts['skipped']
    gate_folder='runtime_data/kernel-queued-delivery-gates-20261115'
    gates=read(gate_folder+'/suite.json')
    if 'finished_at' not in gates:raise RuntimeError('Current gates still running')
    backup=ROOT/'runtime_data/pre-restart-20261115/production-backup';hashes=[]
    for name in ('psyche_live_config.json','psyche/psyche_state.json','psyche/hebbian_w.npy','psyche/distributional_lexicon.json'):
        current=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        original=hashlib.sha256((backup/name).read_bytes()).hexdigest()
        hashes.append({'path':name,'sha256':current,'matches_preserved_backup':current==original})
    report={'created_at':time.time(),'production_restarted':False,
        'live_remote_calls_enabled':read('psyche_live_config.json')['llm']['remote_calls_enabled'],
        'live_local_kernel_enabled':read('psyche_live_config.json')['dynamics'].get('enable_local_cognitive_kernel',False),
        'activation':read('runtime_data/kernel-activation-applied-20261115.json'),
        'new_runtime_gates':{'evidence':gate_folder+'/suite.json','modules':len(gates['modules']),'tests':gates['tests'],'failures':gates['failures']},
        'full_regression':{**counts,'modules':len(suite['modules']),'failed_modules':[x['module'] for x in suite['failures']]},
        'billing':{'basis':'user supplied historical rates: input/cache 0.35 and output 1.4 RMB/M; not provider invoice',
            'experiments':billing,'total':{key:round(sum(row[key] for row in billing),8) for key in billing[0] if key!='experiment'},
            'this_continuation':{key:round(sum(row[key] for row in billing[2:]),8) for key in billing[0] if key!='experiment'}},
        'production_files':hashes,
        'observations':{'meaning_continuity':read('runtime_data/meaning-continuity-real-20261115/report.json')['passed'],
            'real_web_contact':read('runtime_data/interest-discovery-real-20261115/report.json')['passed'],
            'timed_commitment_process_restart':read('runtime_data/commitment-lifecycle-real-20261115/report.json')['passed'],
            'host_persona_cold_start':read('runtime_data/host-persona-real-20261115/report.json')['passed'],
            'affective_correction':read('runtime_data/affective-correction-real-20261115/validation.json')['corrected_oracle_passed'],
            'background_two_process_soak':read('runtime_data/kernel-background-soak-20261115/report.json')['passed'],
            'migration':read('runtime_data/kernel-all-history-migration-20261115/report.json')['checks']},
        'unverified':['production QQ delivery after activation','long-duration unattended production operation'],
        'known_limitations':['legacy full regression is not green','relay ignores reasoning/output controls',
            'web search was demonstrated on Wikipedia; observed source text and associations are not verified world knowledge']}
    source_files=['config.py','psyche/local_cognitive_kernel.py','psyche/local_symbolization.py','psyche/kernel_meaning.py',
        'psyche/kernel_commitments.py','psyche/kernel_migration.py','psyche/kernel_social.py','psyche/experiential_continuity.py',
        'psyche/continuous_runtime.py','psyche/external_gateway.py']
    report['source_sha256']={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in source_files}
    tested=ROOT/gate_folder/'source'
    report['tested_source_matches']={name:hashlib.sha256((tested/name).read_bytes()).hexdigest()==digest
        for name,digest in report['source_sha256'].items()}
    (ROOT/'runtime_data/kernel-delivery-evidence-20261115.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('new_runtime_gates','full_regression','billing')},ensure_ascii=False))


if __name__=='__main__':main()
