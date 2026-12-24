"""Blind current scenes; the simulated visitor can answer only delivered questions."""
from pathlib import Path
import argparse, copy, json, os, urllib.request
from unittest.mock import patch
from tools.probe_kernel_complex import Trial, ROOT, assert_offline, PaidTrialTransport, credential_environment
from tools.blackbox_cognition import Subject
from psyche.kernel_perspective import consider_analogies

A='保留匿名'; B='区分新旧版本'; C='能自行决定时间'
res={'去掉署名栏':A,'附上修订日期':B,'制作可留待以后打开的纸套':C}
hist=[
('那天照片被翻过去了。我问：“他们也会拿到这一版吗？”',A),
('临印前我又问，他们也会拿到这一版吗？样张还放在桌上。',A),
('上车以前我想把这张票折起来，等一等。',C)]
def alternate(h,g):
    return [(q,g if v==A else v) for q,v in h]
same='散场时我把样张翻过去，又问了一句：“他们也会拿到这一版吗？”'
cases=[
 ('排练合照',hist,same,[(A,'我挂心的是署名。保留匿名就好。')]),
 ('旧街地图',alternate(hist,B),same,[(B,'我担心他们会走错路，能区分新旧版本就好。')]),
 ('毕业册改稿',hist,same,[(B,'不是署名的事。我刚看见两份页码不同，能区分新旧版本就行。')]),
 ('两种往事',[(hist[0][0],A),(hist[0][0],B)],same,[(None,'这两种都不是，我还说不清。')]),
 ('车站告别',hist,'大家上车以前，我把那张票折起来了，又等了一等。',[(C,'其实我只想能自行决定时间，不想现在就答复。')]),
 ('空白对照',[],same,[]),
 ('未答复',hist,same,[]),
 ('档案交接',alternate(hist,B),same,[([A,C],'不是要辨认版本。这一页我希望保留匿名，什么时候打开也想能自行决定时间。')]),
 ('陌生比喻',hist,'眼看那一页要从指尖传到最后一排，我把它轻轻扣住了。',[(A,'我还是希望能保留匿名。')]),
]
def model_links(out,scene,history):
    live=assert_offline(ROOT);model='deepseek-flash'
    body={'model':model,'thinking':{'type':'enabled'},'max_tokens':3072,'response_format':{'type':'json_object'},
          'messages':[{'role':'system','content':'仅找可能类比的往事。只看可见动作和情境。返回 JSON 对象 {"matches":[{"id":"往事编号","anchor":"当前原句中的连续短语","prior":"对应往事中的连续短语"}]}。最多两个。找不到就空。不猜人物的动机，不选择行动。'},
                      {'role':'user','content':json.dumps({'scene':scene,'prior_observations':{f'h{i}':q for i,(q,g) in enumerate(history)}},ensure_ascii=False)}]}
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',model=model,base_url=live['llm']['openai_base_url'],token_limit=6500000,call_limit=2500,authorized_profile='language-listener-20261118')
    log={'input':body}; accepted=[]
    try:
        with credential_environment('G:/Hermes/.env'),guard:
            key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
            req=urllib.request.Request(guard.endpoint,data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','User-Agent':'Psyche/1.0'})
            with urllib.request.urlopen(req,timeout=50) as response:result=json.loads(response.read())
            log['usage']=result['usage'];log['content']=result['choices'][0]['message']['content']
            for m in json.loads(log['content'])['matches'][:2]:
                original={f'h{i}':q for i,(q,_) in enumerate(history)}.get(m['id'])
                if original and len(m['anchor'])>=2 and m['anchor'] in scene and len(m['prior'])>=2 and m['prior'] in original:
                    accepted.append(m)
    except Exception as e:
        log['error']=type(e).__name__
        if isinstance(e,urllib.error.HTTPError):
            log['http_status']=e.code
            log['provider_detail']=e.read().decode('utf8',errors='replace').replace(key,'[redacted]')[:350]
    log['links']=accepted;(out/'model.json').write_text(json.dumps(log,ensure_ascii=False,indent=2),encoding='utf8')
    return accepted

class Visitor:
    def __init__(self,answers):self.answers=list(answers);self.inbox=[]
    def receive(self,question):
        self.inbox.append(question)
        return self.answers.pop(0) if self.answers else None

def adopt_claims(t,source,episode,text,claims):
    names={v for sub,pred,val,obj in claims for v in ([sub,val] if obj else [sub])}
    st=t.s.k.state(t.s.session)
    entities=[next((e for e in st['entities'].values() if e.get('name')==v),dict(id=v,name=v,kind='concept')) for v in sorted(names)]
    ids={e['name']:e['id'] for e in entities};p={'entities':entities,'assertions':[
        dict(subject=ids[sub],predicate=pred,value=v,mode='reported',quote=text,state_scope='event' if pred in ('situated_observation','declines_interpretation') else 'current',context={'condition':episode},object_refs=[ids[v]] if obj else []) for sub,pred,v,obj in claims]}
    t.s.k.adopt(t.s.session,source,text,p,'manual:'+source);t.report.setdefault('stimuli',[]).append(dict(source=source,episode=episode,text=text,claims=claims))

def run(folder,title,history,cue,visitor,links):
    t=Trial(folder);t.bootstrap();k=t.s.k;ss=t.s.session
    def adopt(source,episode,text,claims):
        adopt_claims(t,source,episode,text,claims)
    def episode():
        return next(e for e in k.state(ss).get('perspective_encounters',{}).values() if e['context']['condition']=='现在')
    try:
        for i,(text,g) in enumerate(history):
            tag=f'h{i}';adopt(tag,tag,text,[('Lu','situated_observation',text,False)])
            adopt('disclosure-'+tag,tag,'那一次我在意的是'+g+'。',[('Lu','preferred_outcome',g,True)])
        catalog=[('草稿','beneficiary','Lu',True)]
        for name,goal in res.items():catalog += [(name,'option_for','草稿',True),(name,'content',goal,True)]
        adopt('desk','现在','桌面有一份给 Lu 的草稿和三种可用的试排操作。',catalog)
        adopt('new','现在',cue,[('Lu','situated_observation',cue,False)])
        raw=copy.deepcopy(episode());t.snapshot('只凭过往经历',raw)
        if links:
            consider_analogies(k,ss,'new',{'matches':links},'trial-model');t.snapshot('联想后',episode())
        inferred=copy.deepcopy(episode());st=k.state(ss)
        result={'title':title,'cue':cue,'baseline':raw,'inference':inferred,'names':{i:e['name'] for i,e in st['entities'].items()},'actual_outputs':[]}
        assert not any(a['predicate']=='preferred_outcome' and a['context'].get('condition')=='现在' for a in st['assertions'])
        if inferred['decision']=='verify':
            # Render the kernel question literally in an isolated conversation. Reopen
            # before feedback so the answer cannot rely on an in-process hypothesis.
            question=inferred['question']
            msg=k.db.add_message(ss,'assistant',question,message_id=inferred['question_id'],metadata={'channel':'isolated_trial'})
            received=k.db.get_message(msg['message_id'],ss)['content']
            waiting=next(n for n in st['needs'] if n['id']==inferred['question_id'])
            waiting.update(status='waiting',wait_reason='verification_answer',isolated_receipt=msg['message_id'])
            k.save(ss,st,'trial_question_delivered',{'receipt':msg['message_id']})
            reply=visitor.receive(received);result['actual_outputs'].append(received)
            t.s.close();t.s=Subject(folder/'subject',card=t.card);k=t.s.k;ss=t.s.session
            assert episode()['question_id']==inferred['question_id']
            if reply:
                goal,said=reply
                k.db.add_message(ss,'user',said,metadata={'channel':'isolated_trial','in_reply_to':msg['message_id']})
                translated=[]
                if said.startswith(('不是','这两种都不是')):translated.append(('Lu','declines_interpretation',said,False))
                for aim in goal if isinstance(goal,list) else ([goal] if goal else []):
                    translated.append(('Lu','preferred_outcome',aim,True))
                adopt('answer','现在',said,translated);t.snapshot('收到回答',episode());result['reply']=said
                st=k.state(ss);n=next((n for n in st['needs'] if n['id'].startswith('situated_plan_') and n.get('context',{}).get('condition')=='现在'),None)
                if n:
                    d=k.meaning.advance(ss,st,n)['decision'];names=[st['entities'][i]['name'] for i in d.get('resources',[])];result['selection']=names
                    (folder/'试排草稿.txt').write_text(render(names),encoding='utf8')
                    result['draft']=(folder/'试排草稿.txt').read_text(encoding='utf8');t.snapshot('按核实后的依据试排',d)
        result['final']=copy.deepcopy(episode());result['mailbox']=visitor.inbox
        if title=='毕业册改稿':
            adopt('next-day','次日',cue,[('Lu','situated_observation',cue,False)])
            refreshed=next(e for e in k.state(ss)['perspective_encounters'].values() if e['cue']=='next-day')
            assert len(refreshed['appraisal']['scores'])==2
            result['next_day']=refreshed;t.snapshot('次日出现相同线索',refreshed)
        t.report['result']=result;t.save();return result
    finally:t.s.close()

def render(selected):
    text='联络页｜署名 Lu\n集合地点见第二页。'
    if '去掉署名栏' in selected:text=text.replace('｜署名 Lu','')
    if '附上修订日期' in selected:text='修订日期 2026-11-18\n'+text
    if '制作可留待以后打开的纸套' in selected:text='〔封套：可以稍后打开〕\n'+text
    return text

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--model',action='store_true');args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=False);assert_offline(ROOT)
    links=model_links(args.out,cases[-1][2],hist) if args.model else []
    results=[]
    with patch('urllib.request.urlopen',side_effect=AssertionError('offline assessment')):
        for i,(title,h,q,answers) in enumerate(cases):results.append(run(args.out/f'case-{i}',title,h,q,Visitor(answers),links if i==len(cases)-1 else []))
    summary=[]
    for r in results:
        ep=r['inference'];summary.append({'scene':r['title'],'hypotheses':{r['names'][g]:round(v,4) for g,v in ep['appraisal']['scores'].items()},'unknown':round(ep['appraisal']['unknown'],4),'question':ep.get('question'),'reply':r.get('reply'),'choice':r.get('selection'),'final':r['final']['decision']})
    (args.out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False))
    assert [s['choice'] for s in summary[:6]]==[['去掉署名栏'],['附上修订日期'],['附上修订日期'],None,['制作可留待以后打开的纸套'],None]
    assert [list(s['hypotheses'])[0] for s in summary[:3]]==[A,B,A]
    assert summary[3]['final']=='retain_after_denial' and summary[5]['final']=='retain'
    assert summary[6]['final']=='verify' and len(results[6]['mailbox'])==1 and not results[6].get('selection')
    assert set(summary[7]['choice'])=={'去掉署名栏','制作可留待以后打开的纸套'}
    if links:assert summary[-1]['question'] and summary[-1]['choice']==['去掉署名栏']
if __name__=='__main__':main()
