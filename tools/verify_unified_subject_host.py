"""Exercise the actual resident executable using a new local test directory."""

from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from uuid import uuid4

from psyche.persistence import PsycheDatabase
from psyche.text_file_learning import TextFileSkill
from tools.calibration_workbench import WorkbenchServer
from tools.live_conversation import LiveConversation
from tools.text_file_cli import initialize_root


def wait_for_host(process, database):
    until = time.monotonic() + 20.
    while time.monotonic() < until and process.poll() is None:
        if database.exists():
            try:
                with closing(sqlite3.connect(database)) as conn:
                    row = conn.execute('SELECT pid FROM conversation_service WHERE id=1 AND heartbeat>0').fetchone()
                    if row and row[0] == process.pid:
                        return
            except sqlite3.Error:
                pass  # The test owner is still initializing the schema.
        time.sleep(.15)
    raise RuntimeError('测试宿主未就绪。')


def prepare_desk(instance, database):
    desk = instance / 'workspace' / 'text-file-desk'
    initialize_root(desk)
    project = Path(__file__).resolve().parents[1]
    db = PsycheDatabase(str(database))
    try:
        skill = TextFileSkill(db, desk)
        skill.train(project / 'tools' / 'text_file_cli.py')
        result = skill.execute('create', 'live-source.txt', '019 fan\n004 lamp\n019 fan\n')
        if result.exit_code != 0:
            raise RuntimeError('未能创建测试工位的真实输入文件。')
    finally:
        db.close()
    return desk


def post(port, source, event):
    with closing(HTTPConnection('127.0.0.1', port, timeout=5)) as http:
        body = json.dumps({'event': event, 'request_id': source})
        http.request('POST', '/api/subject-input', body, {'Content-Type': 'application/json'})
        response = http.getresponse()
        receipt = json.loads(response.read())
        if response.status != 202 or receipt.get('input_model_calls') != 0:
            raise RuntimeError(receipt)


def observe(live, process):
    until = time.monotonic() + 120.
    while True:
        with live.mail.connection() as conn:
            decisions = [json.loads(row[0]) for row in conn.execute(
                "SELECT detail_json FROM kernel_transitions WHERE kind='subject_behavior_selected' ORDER BY rowid")]
            outcomes = [json.loads(row[0]) for row in conn.execute(
                "SELECT detail_json FROM kernel_transitions WHERE kind='subject_activity_resolved' ORDER BY rowid")]
        kinds = {row['kind'] for row in outcomes}
        verified = any(row['kind'] == 'inventory_work' and row.get('effect') == 'success' for row in outcomes)
        if ({'study_reading', 'study_composition'} <= kinds and verified
                or time.monotonic() >= until or process.poll() is not None):
            return decisions, outcomes, verified
        time.sleep(.6)


def exercise(root, process, log_path):
    instance = root / 'instance'
    database = instance / 'db' / 'psyche_history.db'
    wait_for_host(process, database)
    desk = prepare_desk(instance, database)
    live = LiveConversation(root)
    source, question = str(uuid4()), str(uuid4())
    with WorkbenchServer(0, live) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            post(server.server_port, source, {
                'cues': ['music-string-2'],
                'work_offer': {'source': 'live-source.txt', 'destination': 'live-result.txt', 'optional': True},
            })
            post(server.server_port, question, {
                'relations': [{'predicate': 'located', 'roles': {'object': 'coin', 'location': 'cedar'}}],
                'objects': [{'id': 'cedar', 'label': 'cedar drawer'}],
                'inquiry': {'predicate': 'located', 'roles': {'object': 'coin'}, 'ask_for': 'location'},
            })
            decisions, outcomes, verified = observe(live, process)
        finally:
            server.shutdown()
            thread.join(5)
    mixed = [row for row in decisions if {'inventory_work', 'study_composition'} <= {
        option['kind'] for option in row['alternatives']}]
    state = live.snapshot('SVO')
    artifact = desk / 'live-result.txt'
    answer = next((row['intent_output'] for row in state['events']
                   if row['source_id'] == question and 'intent_output' in row), {})
    summary = {
        'decisions': dict(Counter(row['choice']['kind'] for row in decisions)),
        'outcomes': dict(Counter(row['kind'] + ' ' + row.get('effect', 'none') for row in outcomes)),
        'mixed_comparisons': len(mixed),
        'mixed_winners': sorted({row['choice']['kind'] for row in mixed}),
        'mail_status': [turn['status'] for turn in state['turns'] if turn['id'] in (source, question)],
        'answer': answer,
        'artifact': artifact.read_text('utf-8') if artifact.is_file() else None,
        'host_errors': log_path.read_text('utf-8', errors='replace').count('ERROR:'),
    }
    print(json.dumps(summary, ensure_ascii=True), flush=True)
    if (not verified or {'study_reading', 'study_composition'} - {row['kind'] for row in outcomes}
            or {'study_composition', 'inventory_work'} - set(summary['mixed_winners'])
            or summary['artifact'] != '004 lamp\n019 fan\n' or answer.get('stance') != 'supported'
            or not any(row['predicate'] == 'located' and row['roles'] == {'object': 'coin', 'location': 'cedar'}
                       and question in row['sources'] for row in answer.get('relations', ()))
            or summary['mail_status'] != ['done', 'done'] or summary['host_errors']):
        raise RuntimeError('实际宿主未满足所有混合行为验收项。')


def main():
    with TemporaryDirectory(prefix='phi-unified-daemon-') as folder:
        root = Path(folder)
        log_path = root / 'test-host.log'
        with log_path.open('ab') as log, subprocess.Popen(
                [sys.executable, '-B', '-m', 'tools.conversation_kernel_host', '--root', str(root)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            try:
                exercise(root, process, log_path)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(8)


if __name__ == '__main__':
    main()
