"""Read-only live primary choice/feedback audit and deterministic replay."""
import argparse
import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from psyche.primary_process import PrimaryProcess


def sample(out,since,recent_only=False):
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'psyche/psyche_history.db').as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('BEGIN')
        states={r['session_id']:json.loads(r['kernel_json']) for r in c.execute("SELECT session_id,kernel_json FROM cognitive_sessions WHERE kernel_json!='{}'")}
        transitions=[{**dict(r),'detail':json.loads(r['detail_json'])} for r in c.execute("SELECT session_id,kind,detail_json,created_at FROM kernel_transitions WHERE created_at>=? AND (kind LIKE 'primary_%' OR kind='expression_selected') ORDER BY created_at",(since,))]
        calls=[dict(r) for r in c.execute('SELECT call_id,prompt_tokens,completion_tokens FROM model_calls WHERE timestamp>=?',(since,))]
        outgoing=[dict(r) for r in c.execute('SELECT source_event_id,session_id,content,status,platform_id,created_at FROM outbound_messages WHERE created_at>=? ORDER BY created_at',(since,))]
    individuals=[]
    for session,state in states.items():
        p=state.get('primary',{})
        if p.get('binding')!='production_opportunities_v1':continue
        episodes=[]
        for eid,e in p['episodes'].items():
            if recent_only and e['created_at']<since:continue
            replay=copy.deepcopy(p)
            replay['traces']=[t for t in p['traces'] if t['sequence']<=e['history_sequence']]
            replay['sequence']=e['history_sequence']
            frame={'cue':e['cue'],'sensed':e['before'],'available':[e['actuator_id']]}
            actions=[{'id':e['actuator_id'],'effort_cost':.02,
                'experience_ids':e.get('experience_ids',[e['actuator_id']])}]
            actual=PrimaryProcess.appraise(replay,frame,actions)
            replay['traces']=[];replay['sequence']=0
            ablated=PrimaryProcess.appraise(replay,frame,actions)
            if e['investment'].get('process')=='persistent_concern_v1':
                from psyche.production_concern import ProductionConcern
                actual={'selected':ProductionConcern.replay(p,e['investment'])}
                ablated={'selected':ProductionConcern.replay(p,e['investment'],ablate=True)}
            episodes.append({'id':eid,'session':e['session'],'need_id':e['need_id'],'kind':e['kind'],
                'topic':state['entities'].get(e['topic'],{}).get('name',e['topic']),
                'person':e.get('person'),'status':e['status'],'outcome':e.get('outcome'),
                'receipt_id':e.get('receipt_id'),'tool_action_id':e.get('tool_action_id'),
                'created_at':e['created_at'],'source_ids':e['source_ids'],
                'replay_matches_saved_choice':actual.get('selected')==e['investment'],
                'experienced_investment':e['investment']['investment'],
                'without_experience_investment':ablated.get('selected',{}).get('investment'),
                'recalled_receipts':[r['receipt_id'] for r in e['investment']['recalled']]})
        individuals.append({'home':session,'sequence':p['sequence'],'receptors':p['receptors'],
            'episodes':episodes,'traces':p['traces']})
    ins=sum(c['prompt_tokens'] or 0 for c in calls);outs=sum(c['completion_tokens'] or 0 for c in calls)
    report={'checked_at':time.time(),'since':since,'recent_episodes_only':recent_only,'observer_pid':os.getpid(),'individuals':individuals,
        'transitions':transitions,'outgoing':outgoing,'usage':{'calls':len(calls),'input_tokens':ins,
            'output_tokens':outs,'known_estimated_cny':(ins*.35+outs*1.4)/1e6,
            'unknown_usage':sum(not (c['prompt_tokens'] or c['completion_tokens']) for c in calls)}}
    lines=['# 前语言生产接线观察','','只读、无模型调用、无消息发送。数值是声明的操作反馈指标，不是身体或主观感受测量。','',
        '记录时间：'+time.strftime('%Y-%m-%d %H:%M:%S'),'',
        '## 实际选择与反事实回放','']
    for individual in individuals:
        for e in individual['episodes']:
            lines.extend(['- '+json.dumps(e,ensure_ascii=False)])
    lines.extend(['','## 已知模型消耗','',json.dumps(report['usage'],ensure_ascii=False),
        '', '按历史输入 ¥0.35/百万、输出 ¥1.40/百万估算，非提供方账单；未知用量不能按零计算。'])
    for name,body in [('report.json',json.dumps(report,ensure_ascii=False,indent=2)),('LOG.md','\n'.join(lines))]:
        tmp=out/(name+'.tmp');tmp.write_text(body,encoding='utf-8');tmp.replace(out/name)
    summary={'checked_at':report['checked_at'],'observer_pid':os.getpid(),'individuals':len(individuals),
        'episodes':sum(len(i['episodes']) for i in individuals),'traces':sum(i['sequence'] for i in individuals),'usage':report['usage']}
    (out/'status.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output');parser.add_argument('--since',type=float,required=True)
    parser.add_argument('--watch',action='store_true');parser.add_argument('--recent-only',action='store_true');args=parser.parse_args()
    while True:
        try:sample(Path(args.output).resolve(),args.since,args.recent_only)
        except Exception as exc:
            print(type(exc).__name__+': '+str(exc),flush=True)
            if not args.watch:raise
        if not args.watch:break
        time.sleep(30)
