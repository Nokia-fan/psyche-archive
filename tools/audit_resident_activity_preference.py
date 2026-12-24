"""Read-only audit of native activity and outcome-linked preference in resident Phi."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from tools.phi_experiment_record import RESIDENT


SOURCES = {
    'native_activity': """SELECT id,kind,created_at,detail_json FROM kernel_transitions
        WHERE session_id=? AND kind IN ('private_study_advanced','native_interest_contact_selected')
        ORDER BY created_at,id""",
    'work_feedback': """SELECT f.body FROM resident_work_feedback f
        JOIN resident_work_orders o ON o.order_id=json_extract(f.body,'$.order_id')
        WHERE json_extract(o.body,'$.payload.session')=? ORDER BY f.seq""",
    'work_preferences': """SELECT d.body FROM resident_work_decisions d
        JOIN resident_work_orders o ON o.order_id=d.order_id
        WHERE json_extract(o.body,'$.payload.session')=? ORDER BY d.seq""",
    'work_conflict': """SELECT d.body FROM work_conflict_choices d
        JOIN resident_work_orders o ON o.order_id=d.order_id
        WHERE json_extract(o.body,'$.payload.session')=? ORDER BY d.seq""",
    'personal_progress': """SELECT i.id,i.order_id,i.at,i.body,k.id AS transition_id
        FROM resident_inventory_observations i JOIN resident_inventory_agenda a ON a.id=i.order_id
        LEFT JOIN kernel_transitions k ON k.id=json_extract(i.body,'$.personal.progress_transition_id')
          AND k.session_id=a.session
        WHERE i.kind='native_progress' AND a.session=? ORDER BY i.at""",
}


def activity_counts(rows):
    return dict(Counter(row['detail'].get('kind', row['kind']) for row in rows))


def opposition(rows, outcome):
    groups = {}
    for row in rows:
        obj, value = outcome(row)
        if obj:
            groups.setdefault(obj, Counter())['positive' if value > 0 else 'negative' if value < 0 else 'zero'] += 1
    return {key: dict(value) for key, value in groups.items()}


def collect():
    path = (RESIDENT / 'db/psyche_history.db').resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as c:
        c.row_factory = sqlite3.Row
        c.execute('BEGIN')
        stamp = datetime.now(timezone.utc).isoformat()
        row, = c.execute("""SELECT c.session_id,c.state_version,c.kernel_json
            FROM cognitive_sessions c JOIN session_bindings b ON c.session_id=b.internal_session_id
            WHERE b.channel='web' AND b.bot_account='local_bot' AND b.sender_id='local_user' AND b.enabled=1""")
        session = row['session_id']
        state = json.loads(row['kernel_json'])
        sources = {name: list(c.execute(sql, (session,))) for name, sql in SOURCES.items()}
        counts = {name: c.execute('SELECT count(*) FROM ' + name).fetchone()[0] for name in (
            'preference_observations', 'preference_state', 'preference_decisions', 'kernel_feedback_jobs',
            'relation_feedbacks', 'kernel_relational_affect',
        )}
        counters = [dict(e) for e in c.execute("""SELECT receipt_id,kind FROM (
          SELECT source_event_id AS receipt_id,event_type AS kind FROM affect_event_ledger
        ) ORDER BY receipt_id""")]
    activity = [dict(id=e['id'], kind=e['kind'], created_at=e['created_at'],
                     detail=json.loads(e['detail_json'])) for e in sources['native_activity']]
    alternative = [row for row in activity if row['detail'].get('natural_choice')
                   or any(entry.get('natural_appraisal', {}).get('kind')
                          for entry in row['detail'].get('acquired_material_rejections', []))]
    work = [json.loads(e['body']) for e in sources['work_feedback']]
    decision = [json.loads(e['body']) for e in sources['work_preferences']]
    appraisals = []
    for entry in decision:
        for candidate in entry['appraisal'].get('candidates', ()):
            evidence = candidate.get('object_appraisal')
            if evidence:
                appraisals.append(dict(id=entry['decision_id'], selection=entry['decision'],
                                       at=entry['observation']['observed_at'], candidate=candidate['actuator_id'],
                                       appraisal=evidence))
    negative_ids = {receipt['receipt_id'] for receipt in work if receipt.get('trace', {}).get('relief', 0) < 0}
    recalled_negative = []
    choices = []
    for family, entries in (
        ('resident_work', decision), ('conflict', [json.loads(e['body']) for e in sources['work_conflict']]),
    ):
        for entry in entries:
            activated = [e for e in entry.get('appraisal', {}).get('awakened', ()) if e['receipt_id'] in negative_ids]
            if activated:
                recalled_negative.append(dict(family=family, id=entry['decision_id'], order_id=entry['order_id'],
                                              decision=entry['decision'], activated=activated))
    for e in sources['work_conflict']:
        entry = json.loads(e['body'])
        offered = {candidate['action'] for candidate in entry['candidates']}
        if 'personal' in offered and 'work' in offered:
            choices.append(dict(id=entry['decision_id'], order_id=entry['order_id'], selected=entry['decision'],
                                candidates=entry['candidates'], observation=entry['observation'],
                                evidence=entry['evaluation_evidence']))
    return dict(
        captured_at=stamp, database=str(path), session=session, version=state.get('version'), db_state_version=row['state_version'],
        sql=SOURCES, preference_table_counts=counts, affect_events=counters,
        raw_state={key: state.get(key) for key in ('object_preference','private_study','means_experience',
                                                  'operator_experience','relational_action_experience')},
        activity_counts=activity_counts(activity), native_activity=activity,
        two_native_alternatives=alternative,
        work_outcome_signs=opposition(work, lambda e: (e.get('trace', {}).get('preference_object'),
                                                      e.get('trace', {}).get('relief', 0))),
        work_feedback=work, work_preference_appraisals=appraisals, recalled_negative=recalled_negative,
        work_and_personal_choices=choices,
        personal_progress=[{**dict(e), 'body':json.loads(e['body'])} for e in sources['personal_progress']],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('stage', choices=('before', 'after'))
    args = parser.parse_args()
    result = collect()
    args.directory.mkdir(parents=True, exist_ok=True)
    target = args.directory / (args.stage + '.json')
    with target.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(target)


if __name__ == '__main__':
    main()

