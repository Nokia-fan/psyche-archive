"""Held-out commission. Only granted, uncontested permission can produce an exhibit file."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from tools.probe_kernel_complex import Trial
from tools.probe_perspective_delivery import monitor
from psyche.kernel_relational_planning import coverage


def run(out,case,reverse):
    t=Trial(out)
    try:
        t.bootstrap()
        t.labels={'show':'海堤声音展','guest':'散步的访客','page':'可触摸的潮位谱','goal':'辨出落潮时刻',
                  'cue':'凹下去的水线','permit':'翻印许可','other':'彩印许可'}
        t.scene_condition='十一月海堤开放日'
        facts=[('show','beneficiary','guest',True),('guest','preferred_outcome','goal',True),
               ('page','option_for','show',True),('page','content','cue',True),('cue','enables','goal',True),
               ('page','requires_condition','permit',True)]
        if case in ('permitted','opposed','withdrawn'):facts.append(('show','established_condition','permit',True))
        if case=='opposed':facts.append(('show','absent_condition','permit',True))
        t.give('premises',facts[::-1] if reverse else facts)
        s=t.s
        st=s.k.state(s.session)
        entities={e['name']:e for e in st['entities'].values()}
        subject=entities[t.labels['show']]
        page=entities[t.labels['page']]['id']
        text='请为海堤展制作能用的触摸说明。'
        need,=s.k.adopt(s.session,'commission',text,{'entities':[subject],'needs':[{
            'subject':subject['id'],'mode':'answer','predicate':'select_option','quote':text,
            'composition':True,'execute_choice':True,'experiential':True,'context':{'condition':t.scene_condition}}]},'manual')
        artifact=out/'潮位触摸谱.txt'
        calls=[]
        def assemble(params,*,action_id,session_id):
            calls.append((action_id,params['parts']))
            artifact.write_text('低潮处以两条凹线相交标出。',encoding='utf8')
            return {'success':True,'result':{'receipt_id':action_id,'interoception':[1.]}}
        s.k.primary.configure(s.session,setpoints=[1],cue_dim=1,actions=[{'id':'make','tool':'exhibit.press',
            'resource_parameter':'parts','resource_pool':[page],'source_id':'workbench'}])
        s.k.primary.register_effector('exhibit.press',assemble)
        s.k.primary.perceive(s.session,cue=[1],sensed=[.2],observation_id='open')
        def proof():
            state=s.k.state(s.session)
            return coverage(state,next(n for n in state['needs'] if n['id']==need),[page])
        before=proof()
        if case=='withdrawn':t.give('withdraw-before-printing',[('show','absent_condition','permit',True)])
        initial=proof()
        monitor(s,artifact.exists,2)
        first=list(calls)
        if case=='missing':
            t.give('new-permission',[('show','established_condition','permit',True)])
        elif case in ('opposed','withdrawn'):
            # The exhibition corrects its earlier denial. Only colour reproduction is excluded.
            t.give('clarified-denial',[('show','absent_condition','other',True)])
        monitor(s,artifact.exists,3)
        checks={'initial_action':len(first)==int(case=='permitted'),
                'preconditions':initial['valid']==(case=='permitted') and (case!='withdrawn' or before['valid']),
                'single_actual_write':len(calls)==1 and calls[0][1]==[page] and artifact.is_file(),
                'cites_source':proof()['valid'] and 'premises' in proof()['source_ids']}
        record={'case':case,'initial_proof':initial,'first_writes':first,'final_proof':proof(),'final_writes':calls,
                'readback':artifact.read_text(encoding='utf8') if artifact.exists() else None,'checks':checks}
        (out/'result.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf8')
        return checks
    finally:t.s.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    out=parser.parse_args().out
    out.mkdir(parents=True,exist_ok=False)
    with patch('socket.socket.connect',side_effect=AssertionError('offline')) as net, \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('offline')) as model:
        results={f'{case}-{rep}':run(out/f'{case}-{rep}',case,rep) for rep in (0,1)
                 for case in ('permitted','missing','opposed','withdrawn')}
    summary={'checks':results,'network_attempts':net.call_count,'model_attempts':model.call_count}
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print(summary)
    return int(bool(net.call_count or model.call_count or any(not all(c.values()) for c in results.values())))


if __name__=='__main__':raise SystemExit(main())
