"""Observe a resident phi snapshot with available books and a responsive reader."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time
import uuid
from unittest.mock import patch

from psyche import kernel_reasoning_cycle
from psyche.conversation_runtime import ConversationRuntime
from tools.blackbox_cognition import ROOT, Subject
from tools.calibration_input import translate
from tools.calibration_social_input import translate_social
from tools.conversation_kernel_host import load_persona
from tools.observe_native_hour import write
from tools.observe_translated_shelf import ShelfIntake, expose, load_json, now


def observe(folder, source_db, reading, seconds):
    folder.mkdir(parents=True, exist_ok=False)
    inbox = folder / 'observer-inbox'
    inbox.mkdir()
    instance = folder / 'instance'
    db = instance / 'db/psyche_history.db'
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source_db.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(db)) as dst:
        src.backup(dst)
    subject = Subject(instance)
    try:
        kernel, session = subject.k, subject.session
        load_persona(kernel, session)
        subject.orch.tools.config.allow_filesystem = True
        subject.orch.tools.config.allow_web = False
        packets = {}

        def language(text, catalog, **kwargs):
            return packets[text]['graph'] if text in packets else translate(text, catalog, **kwargs)

        def social(text, **kwargs):
            return packets[text]['social'] if text in packets else translate_social(text, **kwargs)

        runtime = ConversationRuntime(kernel, session, language, social)
        with kernel.db._get_connection() as conn:
            cursor = conn.execute('SELECT coalesce(max(rowid),0) FROM messages').fetchone()[0]
            first_transition = conn.execute('SELECT coalesce(max(rowid),0) FROM kernel_transitions').fetchone()[0]
        cards = load_json(ROOT / 'tools/data/phi_open_reading_shelf.json')['cards']
        catalog = expose(subject, cards)
        intake = ShelfIntake(subject, catalog)
        standard_read = kernel_reasoning_cycle.read_information

        def interpret(symbolizer, sid, source, body, origin, speaker, world, **kwargs):
            reader = intake.read if source in intake.receipts else standard_read
            return reader(symbolizer, sid, source, body, origin, speaker, world, **kwargs)

        start = time.monotonic()
        counts, steps = Counter(), Counter()
        received, books, messages = [], [], []
        write(folder/'catalog.json', {rid:{key:c[key] for key in ('id','title','topic','url')} for rid,c in catalog.items()})

        def log(kind, **fields):
            item = dict(at=now(), elapsed=round(time.monotonic()-start, 2), kind=kind, **fields)
            with (folder/'events.jsonl').open('a', encoding='utf-8') as out:
                out.write(json.dumps(item,ensure_ascii=False)+'\n')
            return item

        def status(finished=False):
            write(folder/'status.json', dict(at=now(), elapsed=time.monotonic()-start,
                 duration=seconds, reading_worker=reading, counts=counts, worker_steps=steps,
                 received=received, reads=books, expressions=messages, finished=finished))

        log('start',reading_worker=reading,session=session,baseline_message_row=cursor)
        status()
        next_poll = next_worker = next_status = start
        with patch.object(kernel_reasoning_cycle, 'read_information', side_effect=interpret):
            while time.monotonic()-start < seconds:
                current = time.monotonic()
                if current >= next_poll:
                    next_poll=current+1.
                    for path in sorted(inbox.glob('*.json')):
                        if path.name in received:
                            continue
                        item=load_json(path)
                        if 'graph' in item:
                            packets[item['text']] = item
                        source=str(uuid.uuid5(uuid.NAMESPACE_URL, path.name))
                        runtime.mail.receive(item['text'], source)
                        received.append(path.name)
                        log('observer_message', source=source,text=item['text'],in_reply_to=item.get('in_reply_to'))
                runtime.language_step()
                runtime.tick()
                counts['conversation_polls']+=1
                if reading and current >= next_worker:
                    step=subject.turn()
                    key=step.get('action') or step.get('reason','unknown')
                    steps[key]+=1
                    next_worker=current+(.15 if step.get('handled') else 4.)
                    opened=intake.offer_receipt(step)
                    if opened:
                        card=intake.receipts[opened['receipt_id']]
                        books.append(log('read',title=card['title'],**opened))
                with kernel.db._get_connection() as conn:
                    rows=conn.execute("""SELECT rowid,message_id,content,metadata_json FROM messages
                        WHERE session_id=? AND role='assistant' AND rowid>? ORDER BY rowid""",(session,cursor)).fetchall()
                for row in rows:
                    cursor=row['rowid']
                    meta=json.loads(row['metadata_json'] or '{}')
                    messages.append(log('phi_message',id=row['message_id'],text=row['content'],meta=meta))
                if current>=next_status or rows:
                    status()
                    next_status=current+10
                time.sleep(.35)
        with kernel.db._get_connection() as conn:
            transitions=[dict(row) for row in conn.execute('''SELECT kind,count(*) AS count,
                min(created_at) AS first,max(created_at) AS last FROM kernel_transitions
                WHERE session_id=? AND rowid>? GROUP BY kind''',(session,first_transition))]
            errors=[dict(r) for r in conn.execute('SELECT source,status,error FROM conversation_mail WHERE error IS NOT NULL')]
            integrated={r[0] for r in conn.execute("SELECT source FROM reasoning_inbox WHERE session=? AND status='integrated'",(session,))}
        write(folder/'audit.json',dict(transitions=transitions,mail_errors=errors,
            integrated_read_receipts=[b['receipt_id'] for b in books if b['receipt_id'] in integrated]))
        log('end')
        status(finished=True)
    finally:
        subject.close()


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('source_db',type=Path)
    parser.add_argument('--reading',action='store_true')
    parser.add_argument('--seconds',type=float,default=3600)
    args=parser.parse_args()
    observe(args.folder.resolve(), args.source_db.resolve(), args.reading, args.seconds)
