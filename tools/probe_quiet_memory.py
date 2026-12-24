"""Compare quiet native Web turns from a single read-only snapshot. No new input."""
import argparse
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from tools.blackbox_cognition import Subject


def run(source, folder, seconds, realtime=False, silence=False, start_at=None):
    folder.mkdir(parents=True, exist_ok=False)
    reports = {}
    runtimes = {}
    with ExitStack() as stack:
        for arm in ('baseline', 'recollection'):
            instance = folder / arm
            db = instance / 'db/psyche_history.db'
            db.parent.mkdir(parents=True)
            with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(db)) as dest:
                src.backup(dest)
            subject = Subject(instance)
            stack.callback(subject.close)
            runtime = ConversationRuntime(subject.k, subject.session, None, None)
            if silence:
                statement = '请保持安静，等我主动找你。'
                subject.k.adopt(subject.session,'probe-peer-silence',statement,{
                    'entities':[{'id':'p','role':'interlocutor','kind':'person','name':'local_user'}],
                    'relations':[{'subject':'p','predicate':'expression_preference','value':'silence',
                                  'scope':'persistent','mode':'reported','quote':statement}]},'probe-input')
                state = subject.k.state(subject.session)
                peer = next(e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor')
                assert subject.k.social.preference(state,peer) == 'silence'
            if arm == 'baseline':
                subject.k.native_dialogue.next_recollection[subject.session] = float('inf')
            with runtime.mail.connection() as conn:
                start_transition = conn.execute('SELECT coalesce(max(rowid),0) FROM kernel_transitions').fetchone()[0]
                start_message = conn.execute('SELECT coalesce(max(rowid),0) FROM messages').fetchone()[0]
            runtimes[arm] = runtime, start_transition, start_message
        elapsed = 0.
        start = time.time() if start_at is None else start_at
        real_now = time.perf_counter
        wall = real_now()
        if not realtime:
            stack.enter_context(patch('time.time', lambda: start+elapsed))
            stack.enter_context(patch('time.monotonic', lambda: elapsed))
            for rt, _, _ in runtimes.values():
                rt.core.cycle.clock = time.time
        while elapsed <= seconds:
            for rt, _, _ in runtimes.values():
                rt.tick()
            if realtime:
                time.sleep(.35)
                elapsed = real_now()-wall
            else:
                elapsed += 2.
        for arm, (rt, first_t, first_m) in runtimes.items():
            with rt.mail.connection() as c:
                transitions = [dict(r) for r in c.execute('SELECT kind,detail_json,created_at FROM kernel_transitions WHERE rowid>? ORDER BY rowid',(first_t,))]
                messages = [dict(r) for r in c.execute('SELECT content,metadata_json FROM messages WHERE rowid>? AND role=\'assistant\'',(first_m,))]
                reports[arm] = dict(
                    private=[json.loads(t['detail_json']) for t in transitions if t['kind']=='quiet_memory_shifted'],
                    messages=[{'text':m['content'], **json.loads(m['metadata_json'])} for m in messages],
                    new_inputs=c.execute("SELECT count(*) FROM messages WHERE rowid>? AND role='user'",(first_m,)).fetchone()[0],
                    memory_count=len(rt.core.cycle.state(rt.session)['memories']))
        report = dict(clock='wall' if realtime else 'controlled', start_at=start, seconds=seconds, wall_seconds=real_now()-wall,
                      source=str(source), peer_silence=silence, arms=reports)
        (folder/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    for arm, values in reports.items():
        print(arm, len(values['private']), [m['text'] for m in values['messages']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--seconds', type=int, default=3600)
    parser.add_argument('--realtime', action='store_true')
    parser.add_argument('--silence', action='store_true', help='adopt a persistent quiet preference before observation')
    parser.add_argument('--start-at', type=float, help='Unix timestamp for a repeatable controlled replay')
    args = parser.parse_args()
    if args.realtime and args.start_at is not None:
        parser.error('--start-at requires the controlled clock')
    run(args.source, args.folder, args.seconds, args.realtime, args.silence, args.start_at)
