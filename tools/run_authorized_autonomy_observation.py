"""Observe ordinary autonomous scheduling from attributed experiences.

No chat command, task insertion, forced tick, script or drive override is sent
after startup. This two-topic observation is not the five-seed AV2 certificate.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models.schemas import EventRecord
from psyche.runtime_assembly import assemble_isolated_api
from psyche.source_version import source_fingerprint
from psyche.runtime_evidence import business_snapshot
from psyche_acceptance.paid_trial import PaidTrialTransport
from psyche_acceptance.resource_audit import ManagedResourceAudit
from tools.run_authorized_sandbox_probe import credential_environment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True)
    parser.add_argument('--ledger-from', required=True)
    parser.add_argument('--credential-file', default='G:/Hermes/.env')
    parser.add_argument('--seed', type=int, default=20261113)
    args = parser.parse_args()
    root = Path(args.out).resolve()
    root.mkdir(parents=True, exist_ok=False)
    prior = Path(args.ledger_from).resolve()
    if not prior.is_file():
        raise ValueError('The latest shared spend ledger is required')
    ledger = prior
    (root / 'spend-ledger.json').write_text(json.dumps({'path':str(ledger)}),encoding='utf-8')
    guard = PaidTrialTransport(ledger)
    config = root / 'config' / 'psyche_config.json'
    config.parent.mkdir()
    config.write_text(json.dumps({'llm': {'run_mode': 'openai',
        'openai_base_url': 'https://api.huanling.icu/v1', 'ego_model': 'deepseek-v4-pro',
        'meta_model': 'deepseek-v4-pro', 'request_timeout_sec': 45, 'ego_max_tokens': 2200},
        'dynamics': {'enable_python_sandbox': True, 'enable_deliberation_worker': True,
            'background_daily_token_limit': 200000, 'background_hourly_call_limit': 30,
            'autonomous_candidate_max_tokens': 48000, 'autonomous_candidate_daily_limit': 2,
            'autonomous_candidate_max_duration_sec': 600, 'deliberation_worker_lease_sec': 120}
        }, ensure_ascii=False, indent=2), encoding='utf-8')
    workspace = root / 'workspace'
    workspace.mkdir()
    rng = random.Random(args.seed)
    csv_path = workspace / '中文 字段输入.csv'
    with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['id', 'name', 'amount'])
        for index, text in enumerate(['逗号,字段', '带"引号"', '两行\n文本', ' café ', 'e\u0301']):
            writer.writerow([index, text, f'{rng.randint(-9999,9999)/100:.2f}'])
    binary = workspace / '原始 字节样本.bin'
    binary.write_bytes(bytes(rng.randrange(256) for _ in range(97)))
    before = source_fingerprint()
    trace, samples = [], []
    api = None
    audit = ManagedResourceAudit(root)
    with credential_environment(args.credential_file), guard, audit:
        api = assemble_isolated_api(root, instance_id='autonomous-observation', auto_load=False)
        orch = api.orchestrator
        initial_drives = orch.id_engine.state.drives.model_dump()
        baseline_drives = orch.id_engine.state.base_drives.model_dump()
        for suffix, summary, gap, path in [
            ('csv', '处理中文表格时不能确定保存一次是否改变了字段。', '逗号、引号、换行和 Unicode 字段往返是否一致？', csv_path),
            ('bytes', '之前仅凭外观判断副本相同，尚未核对原始字节。', '复制后的内容能否与这份样本逐字节一致？', binary)]:
            orch.db.save_event(EventRecord(event_id='controlled-gap-' + suffix,
                session_id='autonomy-observation', source_platform='acceptance_fixture',
                raw_content=summary, metadata={'origin_kind': 'controlled_seed',
                    'knowledge_gap': gap, 'related_input': path.name}))
        original = orch.ego._generate_openai

        def capture(context, params):
            record = {'started_at': time.time(), 'context_sha256': hashlib.sha256(context.encode()).hexdigest(),
                      'task_id': getattr(params.get('budget_context'), 'task_id', None)}
            trace.append(record)
            try:
                response = original(context, params)
                record.update(raw_response=response[0], prompt_tokens=response[1], completion_tokens=response[2],
                              usage_complete=getattr(response, 'usage_complete', False), finished_at=time.time())
                return response
            except Exception as exc:
                record.update(error_type=type(exc).__name__, finished_at=time.time())
                raise

        orch.ego._generate_openai = capture
        started = time.time()
        try:
            orch.start_background_workers()
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                with orch.db._get_connection() as conn:
                    candidates = [dict(row) for row in conn.execute('SELECT * FROM runtime_experience_candidates ORDER BY created_at')]
                    experiments = [dict(row) for row in conn.execute('''SELECT experiment_id,session_id,task_id,
                        motivation_id,predicate,state,execution_id,source_sha256,output_sha256,reason FROM runtime_experiments''')]
                tasks = orch.db.list_deliberation_tasks()
                samples.append({'timestamp': time.time(), 'runtime_alive': orch.heartbeat.is_alive(),
                    'worker_alive': orch.deliberation_worker.is_alive(), 'mode': orch.db.get_system_run_mode(),
                    'business': business_snapshot(orch),
                    'candidates': len(candidates), 'tasks': [{'task_id': t.task_id, 'status': t.status} for t in tasks],
                    'experiments': experiments})
                (root / 'progress.json').write_text(json.dumps(samples[-1], ensure_ascii=False, indent=2), encoding='utf-8')
                if len(candidates) >= 2 and tasks and all(t.status in ('completed', 'aborted', 'cancelled') for t in tasks):
                    break
                time.sleep(1)
        finally:
            cleanup_started = time.monotonic()
            orch.stop_background_workers(timeout=50)
            with orch.db._get_connection() as conn:
                # A request may finish while stopping. Use final durable rows,
                # not the last pre-stop sample, for the resulting verdict.
                candidates = [dict(row) for row in conn.execute('SELECT * FROM runtime_experience_candidates ORDER BY created_at')]
                experiments = [dict(row) for row in conn.execute('''SELECT experiment_id,session_id,task_id,
                    motivation_id,predicate,state,execution_id,source_sha256,output_sha256,reason FROM runtime_experiments''')]
                motivations = [dict(row) for row in conn.execute('SELECT motivation_id,state,expected_outcome_json FROM motivation_episodes')]
                wakeups = [dict(row) for row in conn.execute('SELECT source,trigger_id,task_id FROM deliberation_wakeups')]
            tasks = [task.model_dump(mode='json') for task in orch.db.list_deliberation_tasks()]
            final_business = business_snapshot(orch)
            api.close()
            cleanup_elapsed = time.monotonic() - cleanup_started
    after = source_fingerprint()
    violations = sum(event['violation'] for event in audit.events)
    checks = {'two_candidates_within_180_sec': len(candidates) >= 2 and all(row['created_at'] - started <= 180 for row in candidates[:2]),
        'real_model_response': any('raw_response' in item for item in trace),
        'both_predicates_verified': {row['predicate'] for row in experiments if row['state'] == 'verified'} == {'csv_roundtrip', 'byte_copy'},
        'two_motivations_satisfied': sum(row['state'] == 'satisfied' for row in motivations) >= 2,
        'source_unchanged': before == after, 'resource_audit_clean': violations == 0}
    report = {'status': 'PASS' if all(checks.values()) else 'NOT_VERIFIED',
        'scope': 'one two-topic ordinary-runtime observation; not five-seed S01/H01/H02 certification',
        'started_at': started, 'finished_at': time.time(), 'source_before': before, 'source_after': after,
        'seed': args.seed, 'checks': checks, 'candidates': candidates, 'tasks': tasks,
        'initial_drives': initial_drives, 'baseline_drives': baseline_drives,
        'cleanup_elapsed_sec': cleanup_elapsed,
        'experiments': experiments, 'motivations': motivations, 'wakeups': wakeups,
        'final_business': final_business,
        'spend': guard.summary(), 'resource_audit_violations': violations}
    for filename, data in [('report.json', report), ('model-trace.json', trace),
                           ('samples.json', samples), ('resource-audit.json', audit.events)]:
        (root / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': report['status'], 'checks': checks, 'spend': report['spend']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
