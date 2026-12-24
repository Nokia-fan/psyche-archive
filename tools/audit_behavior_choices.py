"""Read-only comparison of lived-history choices against the same alternatives.

This is a within-recorded-candidate counterfactual, not replay of the whole
scheduler. Ties stay ties; a score difference alone is not a changed choice.
"""
import copy
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.primary_process import PrimaryProcess


def winners(items):
    eligible=[i for i in items if i['investment'] is not None and i['investment']>0]
    best=max((i['investment'] for i in eligible),default=None)
    return [i['need_id'] for i in eligible if abs(i['investment']-best)<1e-12]


def audit(output):
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.execute('BEGIN')
        states=[json.loads(r[0]) for r in c.execute("SELECT kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")]
        receipts={r[0] for r in c.execute("SELECT action_id FROM actions WHERE result_json IS NOT NULL AND result_json!='' AND status='success'")}
    rows=[]
    for state in states:
        p=state.get('primary',{})
        if p.get('binding')!='production_opportunities_v1':continue
        for e in p['episodes'].values():
            alternatives=e.get('alternatives',[])
            history=copy.deepcopy(p)
            history['traces']=[t for t in p['traces'] if t['sequence']<=e['history_sequence']]
            history['sequence']=e['history_sequence']
            empty={**history,'traces':[],'sequence':0}
            comparisons=[]
            for a in alternatives:
                if not a.get('candidates'):continue
                saved=a['candidates'][0];actuator=saved['actuator_id']
                experiences=[actuator]+[t['actuator_id'] for t in history['traces']
                    if a.get('person') is not None and t.get('person')==a['person'] and t.get('kind')==a['kind']]
                frame={'cue':a['cue'],'sensed':a['sensed'],'available':[actuator]}
                actions=[{'id':actuator,'experience_ids':list(dict.fromkeys(experiences)),'effort_cost':.02}]
                restored=PrimaryProcess.appraise(history,frame,actions)
                ablated=PrimaryProcess.appraise(empty,frame,actions)
                comparisons.append({'need_id':a['need_id'],'kind':a['kind'],'person':a.get('person'),
                    'topic':state['entities'].get(a['topic'],{}).get('name',a['topic']),
                    'investment':restored.get('selected',{}).get('investment'),
                    'without_history':ablated.get('selected',{}).get('investment'),
                    'replay_matches':restored.get('candidates')==a['candidates']})
            original=winners(comparisons)
            without=winners([{**a,'investment':a['without_history']} for a in comparisons])
            rows.append({'episode_id':e['action_id'],'created_at':e['created_at'],'selected_need':e['need_id'],
                'tool_action_id':e.get('tool_action_id'),'receipt_id':e.get('receipt_id'),
                'actual_tool_success':e.get('tool_action_id') in receipts,
                'actual_kind':e['kind'],'actual_topic':state['entities'].get(e['topic'],{}).get('name',e['topic']),
                'actual_person':e.get('person'),'alternatives':comparisons,
                'with_history_winners':original,'without_history_winners':without,
                'history_changes_winner':bool(comparisons and all(a['replay_matches'] for a in comparisons)
                    and e['need_id'] in original and e['need_id'] not in without)})
    report={'checked_at':time.time(),'scope':'recorded primary alternatives only; scheduler stages and unrecorded candidates excluded',
        'episodes':rows,'summary':{'recorded':len(rows),'replayed_comparisons':sum(len(r['alternatives']) for r in rows),
        'history_changes_winner':sum(r['history_changes_winner'] for r in rows),
        'changed_choice_with_tool_receipt':sum(r['history_changes_winner'] and r['actual_tool_success'] for r in rows)}}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report['summary']))


if __name__=='__main__':audit(Path(sys.argv[1]))
