"""One explicitly authorized paid DG03 probe; preserve the shared spend ledger.

Configuration artifacts never contain the API key. This is one observation,
not a full AV2 certificate or a production launcher.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from psyche.source_version import source_fingerprint
from psyche_acceptance.action_loop import run_action_loop
from psyche_acceptance.paid_trial import PaidTrialTransport


@contextmanager
def credential_environment(path):
    key = None
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        name, sep, value = line.partition('=')
        if sep and name.strip() == 'HERMES_HUANLING_DEEPSEEK_035_KEY':
            key = value.strip().strip('"\'')
            break
    if not key:
        raise ValueError('Authorized trial credential is unavailable')
    previous = os.environ.get('OPENAI_API_KEY')
    os.environ['OPENAI_API_KEY'] = key
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop('OPENAI_API_KEY', None)
        else:
            os.environ['OPENAI_API_KEY'] = previous


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True)
    parser.add_argument('--ledger-from', required=True)
    parser.add_argument('--credential-file', default='G:/Hermes/.env')
    parser.add_argument('--seed', type=int, default=20261113)
    args = parser.parse_args()
    root = Path(args.out).resolve()
    root.mkdir(parents=True, exist_ok=False)
    source = Path(args.ledger_from).resolve()
    if not source.is_file():
        raise ValueError('Prior shared ledger is required; counters must not reset')
    ledger = root / 'shared-spend.sqlite3'
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src, sqlite3.connect(ledger) as dst:
        src.backup(dst)
    guard = PaidTrialTransport(ledger)
    config = root / 'config' / 'psyche_config.json'
    config.parent.mkdir()
    config.write_text(json.dumps({'llm': {
        'run_mode': 'openai', 'openai_base_url': 'https://api.huanling.icu/v1',
        'ego_model': 'deepseek-v4-pro', 'meta_model': 'deepseek-v4-pro',
        'request_timeout_sec': 45, 'ego_max_tokens': 1800,
    }, 'dynamics': {
        'enable_deliberation_worker': False, 'enable_python_sandbox': True,
        'max_task_tokens': 80000, 'max_task_tool_calls': 7, 'max_generation_rounds': 8,
        'max_task_duration_sec': 300, 'foreground_action_budget_sec': 220,
        'final_response_budget_sec': 50,
    }}, ensure_ascii=False, indent=2), encoding='utf-8')
    before = source_fingerprint()
    with credential_environment(args.credential_file), guard:
        result = run_action_loop(root, seed=args.seed)
    after = source_fingerprint()
    report = {'scope': 'one real-model DG03 observation with AppContainer execution',
        'source_before': before, 'source_after': after, 'source_unchanged': before == after,
        'result': result, 'spend': guard.summary()}
    if before != after:
        report['result']['status'] = 'FAIL'
        report['source_change_invalidates_frozen_version'] = True
    (root / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': report['result']['status'], 'spend': report['spend']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
