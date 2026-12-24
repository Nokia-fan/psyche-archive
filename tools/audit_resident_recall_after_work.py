"""Look for matched native recall trials across observed recent inventory loads."""
from argparse import ArgumentParser
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path

from tools.probe_resident_relational_commitment import connect


def audit(session):
    with closing(connect()) as db:
        db.execute('BEGIN')
        steps = sorted(row[0] for row in db.execute("""
            SELECT json_extract(s.value,'$.finished_at')
            FROM resident_inventory_agenda a JOIN interruptible_inventory i ON i.work_id=a.id
            JOIN json_each(i.state_json,'$.steps') s
            WHERE a.session=? AND json_extract(s.value,'$.phase')='process_row'
            AND json_type(s.value,'$.number')='integer'""", (session,)))
        trials = db.execute("""SELECT id,created_at,detail_json FROM kernel_transitions
            WHERE session_id=? AND kind='private_study_advanced'
            AND json_extract(detail_json,'$.kind')='test_reading' ORDER BY created_at,id""",(session,)).fetchall()
    evidence = []
    matched = defaultdict(set)
    for tid, at, body in trials:
        if not steps or at < steps[0]+75:
            continue
        detail = json.loads(body)
        load = bisect_right(steps,at)-bisect_right(steps,at-75)
        condition = 'no_recent_rows' if load==0 else 'at_least_16_rows' if load>=16 else 'intermediate'
        key = (detail['source'],detail['prompt'])
        matched[key].add(condition)
        evidence.append(dict(transition_id=tid,at=at,source=key[0],prompt=key[1],condition=condition,
                             nonempty_rows_previous_75s=load,correct=detail['correct']))
    return dict(session=session, window_seconds=75, loaded_minimum_rows=16,
                observed_recall_trials=len(trials), eligible_trials=evidence,
                matched_questions=[dict(source=s,prompt=p) for (s,p),conditions in matched.items()
                                   if {'no_recent_rows','at_least_16_rows'}<=conditions])


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args=parser.parse_args()
    data=json.loads((args.directory/'protocol.json').read_text(encoding='utf8'))
    result=audit(data['session'])
    (args.directory/'cross_activity_recall.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print('eligible',len(result['eligible_trials']),'matched questions',len(result['matched_questions']))
