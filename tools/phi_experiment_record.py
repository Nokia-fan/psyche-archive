"""Append and retrieve experiments in the resident Phi session's existing event memory."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from models.schemas import EventRecord
from psyche.persistence import PsycheDatabase


RESIDENT = Path(__file__).resolve().parents[1] / 'runtime_data/language-calibration/instance'
SOURCE = 'phi_experiment'


class ExperimentRecord:
    def __init__(self, db):
        self.db = db
        self.session = db.get_or_create_session_binding(
            channel='web', bot_account='local_bot', sender_id='local_user', timezone='Asia/Ulaanbaatar'
        ).internal_session_id

    def append(self, text, kind, *, actor='operator', run=None, details=None):
        event_id = 'experiment_' + uuid4().hex
        event = EventRecord(event_id=event_id, session_id=self.session, source_platform=SOURCE,
                            source_account=actor, target_object_id=run or event_id, raw_content=text,
                            metadata={'kind':kind, 'details':details or {}})
        self.db.save_event(event)
        return event_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    note = commands.add_parser('note')
    note.add_argument('text')
    note.add_argument('--run', help='link to an existing experiment')
    history = commands.add_parser('history')
    history.add_argument('--run')
    history.add_argument('--limit', type=int, default=30)
    args = parser.parse_args()
    path = RESIDENT / 'db/psyche_history.db'
    if not path.is_file():
        parser.error('the resident Phi database is missing')
    db = PsycheDatabase(str(path))
    try:
        memory = ExperimentRecord(db)
        if args.command == 'note':
            print(memory.append(args.text, 'operator_note', run=args.run))
        else:
            if args.limit < 1:
                parser.error('--limit must be positive')
            events = db.list_events(session_id=memory.session, source_platform=SOURCE,
                                    target_object_id=args.run, limit=args.limit)
            print(json.dumps([e.model_dump() for e in events], ensure_ascii=False, indent=2))
    finally:
        db.close()


if __name__ == '__main__':
    main()
