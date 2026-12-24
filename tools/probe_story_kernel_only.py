"""Manual translation at both boundaries. Exercise the real adopt, decide and storage paths, offline."""
import json, socket, tempfile, urllib.request
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from tools.blackbox_cognition import Subject
from psyche.kernel_social import digest
from psyche.kernel_relational_choice import decide

ROOT=Path(__file__).resolve().parents[1]
NAMES={'lu':'Lu','grandma':'外婆','group':'这次可播放的两条录音','a':'甲带','b':'乙带','lesson':'教 Lu 收伞的声音','door':'卷帘门落下的声音'}
CONTEXT={'condition':'这次选录音'}

def proposal(text,claims=(),ask=False):
    assertions=[]; keys={'lu'}
    for subject,attr,value,quote,ref,scope in claims:
        assert quote in text
        keys.add(subject)
        if ref: keys.add(ref)
        assertions.append(dict(subject=subject,predicate=attr,value=value,quote=quote,object_refs=[ref] if ref else [],
            mode='reported',state_scope=scope,context=CONTEXT))
    if ask:keys.add('group')
    return {'entities':[dict(id=k,kind='person' if k in ('lu','grandma') else 'concept',name=NAMES[k],**({'role':'interlocutor'} if k=='lu' else {})) for k in sorted(keys)],
        'assertions':assertions,'needs':[dict(subject='group',predicate='select_option',mode='answer',quote='你觉得先放哪一条？',context=CONTEXT)] if ask else []}

def link(s,p,r,q):return (s,p,NAMES[r],q,r,'current')

def run_case(case,folder,card):
    s=Subject(folder,card=card); transcript=[]
    def add(key,text,p):
        s.k.adopt(s.session,key,text,p,'manual:'+key); st=s.k.state(s.session)
        transcript.append({'scene':key,'text':text,'translation':p,'adopted':[{'id':a['id'],'owner':st['entities'][a['subject']]['name'],'predicate':a['predicate'],'value':a['value'],'source':a['source_id'],'attributed_to':a['attribution'],'status':a['status']} for a in st['assertions'] if a['source_id']==key]})
    def decision():
        st=s.k.state(s.session); n=next(n for n in st['needs'] if n['predicate']=='select_option'); step=s.k.meaning.advance(s.session,st,n); assert step['action']=='evaluate_relational_choice',step
        d=step['decision']; return {**d,'selected_name':st['entities'][d['selected']]['name'] if 'selected'in d else None,'criterion_name':st['entities'][d['criterion']]['name'] if 'criterion' in d else None}
    inputs=json.loads((ROOT/'docs/verification/recordings_trial/voice.json').read_text(encoding='utf8'))['inputs']
    try:
        s.k.prepare_session(s.session); s.k.bind_interlocutor(s.session,'Lu','configured_local_owner'); pcard=s.k.social.persona();s.k.adopt(s.session,'persona_'+digest(pcard),pcard['self_concept'],{'entities':[{'id':'me','name':'phi','kind':'person','role':'self'},{'id':'owner','kind':'person','name':'Lu','role':'interlocutor'}],
            'relations':[{'subject':'me','predicate':pred,'value':value,'quote':quote,'source':'personality_card','mode':'reported',**extra}
                for pred,value,quote,extra in [('relationship','owner','我的主人是 Lu',{'label':'主人'}),('values','connection','倾听、思考与陪伴',{}),
                                               ('values','understanding','头脑理智清晰',{})]]},'manual-card',configured_card=True)
        q=inputs[0];add('1',q,proposal(q,[link('group','beneficiary','grandma','给外婆听听'),link('a','option_for','group','甲带'),link('b','option_for','group','乙带'),link('a','content','door','甲带是收卷帘门'),link('b','content','lesson','乙带是外公教我收伞')]))
        q=inputs[1];add('2',q,proposal(q,[link('a','content','lesson','甲带才是外公教我收伞'),link('b','content','door','乙带是卷帘门落下'),('lu','checked_files','逐条听过','我刚逐条听过',None,'event')]))
        q3='外婆让我转告你：“我想听你外公教你收伞那段。”' if case!='door' else '外婆让我转告你：“我想听铺子卷帘门落下那段。”'
        if case=='no_preference':q3='我还不知道外婆想听哪段。'; add('3',q3,proposal(q3))
        else:add('3',q3,proposal(q3,[link('grandma','preferred_outcome','door' if case=='door' else 'lesson',q3)]))
        q=inputs[3];add('4',q,proposal(q,[('lu','activity','去接杯水','我去接杯水',None,'event')]))
        s.close();s=Subject(folder,card=card)
        q=inputs[4];add('5',q,proposal(q,ask=True));d=decision();revised=None
        if case=='voice':
            q='外婆后来改了主意：“这次先给我听卷帘门吧。”';add('6',q,proposal(q,[link('grandma','preferred_outcome','door',q)]));revised=decision()
        st=s.k.state(s.session);choices=[a for a in st['assertions'] if a['predicate']=='content'];
        with s.k.db._get_connection() as c:
            calls=c.execute('select count(*) from local_symbolization_calls').fetchone()[0];receipts=[dict(r) for r in c.execute("select kind,detail_json from kernel_transitions where kind='relational_choice_evaluated' order by rowid")]
        return {'case':case,'scenes':transcript,'decision':d,'after_feedback':revised,'restarted_after_scene':4,'persona_digest':st['persona_source']['digest'],'content_history':[{k:a[k] for k in ('subject','value','status','source_id')} for a in choices],'decision_receipts':receipts,'module_calls':calls}
    finally:s.close()

def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--out',required=True,type=Path);args=p.parse_args();card=json.loads((ROOT/'psyche/psyche_state.json').read_bytes())['personality'];results=[]
    with ExitStack() as stack:
        for target in ('urllib.request.urlopen','socket.socket.connect','psyche.ego_agent.EgoAgent._try_model'):
            stack.enter_context(patch(target,side_effect=AssertionError('offline kernel trial')))
        with tempfile.TemporaryDirectory() as t:
            for group in ('voice','door','no_preference'):results.append(run_case(group,Path(t)/group,card))
    assert [r['decision']['selected_name'] for r in results]==['甲带','乙带',None]
    assert results[2]['decision']['status']=='preference_unresolved' and results[0]['after_feedback']['selected_name']=='乙带'
    assert all(r['module_calls']==0 and r['decision_receipts'] for r in results)
    args.out.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8');print([(r['case'],r['decision']['selected_name'],r['decision']['status'],r['module_calls']) for r in results])

if __name__=='__main__':main()
