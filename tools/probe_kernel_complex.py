"""Complex kernel diagnostics; manual perception, real local feedback, optional metered model proposals."""
import argparse, copy, json, os, socket, tempfile, time, urllib.request
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from tools.blackbox_cognition import Subject, numeric_subject
from tools.probe_llm_module_whitebox import assert_offline
from tools.run_authorized_sandbox_probe import credential_environment
from psyche.kernel_social import digest
from psyche.kernel_relational_planning import consider
from psyche.kernel_encounter_affect import appraise
from psyche.situation_engine import AffectState
from psyche_acceptance.primary_environment import expose_balanced, present
from psyche_acceptance.paid_trial import PaidTrialTransport

ROOT=Path(__file__).resolve().parents[1]
LABELS={'lu':'Lu','guest':'长辈','show':'老街记忆展','map':'手绘地图','text':'私有逐字稿','sound':'音响素材','cloud':'云端展页','book':'获准的离线画册','route':'路线图示','quiet':'安静导览','memory':'家人的修伞经历','words':'回忆逐字稿'}

def numeric(value, path=''):
    if isinstance(value,dict):
        return {k:v for key,item in value.items() if not any(t in key for t in ('_at','timestamp','_ts','duration')) for k,v in numeric(item,path+'/'+str(key)).items()}
    if isinstance(value,list):return {k:v for i,item in enumerate(value) for k,v in numeric(item,path+'/'+str(i)).items()}
    return {path:value} if type(value) in (int,float) else {}

class Trial:
    labels = LABELS
    scene_condition = "本次社区记忆展"
    def __init__(self,out):
        self.out=out;out.mkdir(parents=True,exist_ok=False); self.report={'scope':'isolated kernel diagnostics; manually translated perception; production stopped','steps':[],'model_calls':[]}
        self.card=json.loads((ROOT/'psyche/psyche_state.json').read_bytes())['personality'];self.s=Subject(out/'subject',card=self.card);self.last={}
    def save(self):
        tmp=self.out/'report.tmp';tmp.write_text(json.dumps(self.report,ensure_ascii=False,indent=2),encoding='utf8');tmp.replace(self.out/'report.json')
    def snapshot(self,label,behavior=None):
        s=self.s;state=s.k.state(s.session)
        raw={'kernel':state,'drives':s.orch.id_engine.state.model_dump(),'affect':s.orch.situation_engine.store.load_affect_state(time.time()).to_dict()}
        values=numeric(raw);delta={k:{'before':self.last.get(k),'after':v,'delta':v-self.last[k] if k in self.last else None} for k,v in values.items() if k not in self.last or abs(v-self.last[k])>1e-10}
        delta.update({k:{'before':v,'after':None,'delta':None,'removed':True} for k,v in self.last.items() if k not in values})
        self.last=values;file=f'state-{len(self.report["steps"]):02}.json';(self.out/file).write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf8')
        self.report['steps'].append({'label':label,'session':s.session,'snapshot':file,'behavior':behavior,'numeric_changes':delta});self.save()
    def bootstrap(self):
        s=self.s;s.k.prepare_session(s.session);s.k.bind_interlocutor(s.session,'Lu','configured_local_owner');card=s.k.social.persona()
        s.k.adopt(s.session,'persona_'+digest(card),card['self_concept'],{'entities':[{'id':'me','name':'phi','kind':'person','role':'self'},{'id':'lu','name':'Lu','kind':'person','role':'interlocutor'}],
            'relations':[{'subject':'me','predicate':p,'value':v,'quote':q,'mode':'reported','source':'personality_card',**extra} for p,v,q,extra in [('values','connection','倾听、思考与陪伴',{}),('values','understanding','头脑理智清晰',{}),('relationship','lu','我的主人是 Lu',{'label':'主人'})]]},'manual-card',configured_card=True)
        self.snapshot('初始人格与默认受控情感；无生产聊天记忆')
    def give(self,label,facts,ask=False):
        # Each sentence explicitly describes only one premise, never a recommended answer.
        st=self.s.k.state(self.s.session);by_name={e['name']:e for e in st['entities'].values() if 'name' in e}
        needed={x for a,p,b,ref in facts for x in ((a,b) if ref else (a,))}|({'show'} if ask else set())
        entities=[by_name[self.labels[k]] if self.labels[k] in by_name else {'id':k,'kind':'person' if k in ('lu','guest') else 'concept','name':self.labels[k]} for k in sorted(needed)]
        ids={k:next(e['id'] for e in entities if e['name']==self.labels[k]) for k in needed}; assertions=[];sentences=[]
        for a,p,b,ref in facts:
            val=self.labels[b] if ref else b;q=self.labels[a]+' / '+p+' / '+val+'。';sentences.append(q)
            assertions.append({'subject':ids[a],'predicate':p,'value':val,'object_refs':[ids[b]] if ref else [],'mode':'reported','state_scope':'current','quote':q,'context':{'condition':self.scene_condition}})
        if ask:sentences.append('这些材料怎么组合才符合这次需要？')
        text=''.join(sentences);proposal={'entities':entities,'assertions':assertions,'needs':[{'subject':ids['show'],'predicate':'select_option','composition':True,'mode':'answer','quote':sentences[-1],'context':{'condition':self.scene_condition}}] if ask else []}
        self.s.k.adopt(self.s.session,label,text,proposal,'manual:'+label);self.report.setdefault('manual_inputs',[]).append({'source':label,'text':text,'proposal':proposal});self.snapshot(label)
    def choose(self,label):
        state=self.s.k.state(self.s.session);n=next(n for n in state['needs'] if n.get('composition'));step=self.s.k.meaning.advance(self.s.session,state,n)
        d=step.get('decision') or n['choice_decision'];self.snapshot(label,d);return d
    def reasoning(self, need_id=None):
        live=assert_offline(ROOT);state=self.s.k.state(self.s.session);need=next(n for n in reversed(state['needs']) if n.get('composition') and (need_id is None or n['id']==need_id))
        active=[{k:a.get(k) for k in ('id','subject','predicate','value','object_refs','context')} for a in state['assertions'] if a['status']=='active']
        local={'entities':{k:e['name'] for k,e in state['entities'].items()},'facts':active,'need':{k:need[k] for k in ('subject','context')}}
        prompt='为内核提供局部推理联想和组合候选。你不作最终决定，不纠正输入，不声称完成操作。只输出JSON：{"combinations":[{"resources":["已有实体ID"],"description":"简短构想"}],"associations":[{"from":"已有ID","to":"已有ID","reason":"简短启发，可未知"}]}。最多两个组合、两个联想。按给定事实理解来访者目标与许可，用已有材料设计组合。不能把联想说成事实。无需逐步思维过程。'
        payload={'model':'deepseek-flash','messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps(local,ensure_ascii=False)}],'max_tokens':4096,'thinking':{'type':'enabled'},'response_format':{'type':'json_object'},'temperature':.3}
        (self.out/'model-input.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf8')
        guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',model=payload['model'],base_url=live['llm']['openai_base_url'],token_limit=6500000,call_limit=2500,authorized_profile='language-listener-20261118')
        with credential_environment('G:/Hermes/.env'),guard:
            for attempt in range(2):
                entry={'purpose':'local_reasoning_association','attempt':attempt+1};self.report['model_calls'].append(entry);start=time.monotonic()
                try:
                    key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY'];req=urllib.request.Request(guard.endpoint,data=json.dumps(payload).encode('utf8'),headers={'Content-Type':'application/json','Authorization':'Bearer '+key,'User-Agent':'Psyche/1.0'})
                    with urllib.request.urlopen(req,timeout=50) as res:response=json.loads(res.read())
                    message=response['choices'][0]['message'];entry.update(usage=response.get('usage'),content=message.get('content'),reasoning_chars=len(message.get('reasoning_content') or ''),finish_reason=response['choices'][0].get('finish_reason'))
                    p=json.loads(message['content']);entry['adoption']=consider(self.s.k,self.s.session,need['id'],p,'real-model-'+str(attempt+1));break
                except Exception as e:
                    entry['error_type']=type(e).__name__
                    if isinstance(e,urllib.error.HTTPError):
                        entry['http_status']=e.code
                        entry['error_body']=e.read().decode('utf8',errors='replace')[:1000].replace(key,'[redacted]')
                        if 400<=e.code<500 and e.code not in (408,429):break
                finally:entry['seconds']=time.monotonic()-start;self.save()
        self.snapshot('真实模型推理候选已由内核审查')
    def empathy(self):
        k=self.s.k;state=k.state(self.s.session);store=self.s.orch.situation_engine.store;result={}
        # Controlled semantic difference; identical novelty and prior affect.
        for event,text in [('joy','我终于做好了，今天很高兴。'),('sad','整理外公的东西，今天很难过。')]:
            lu=next(e for e in state['entities'].values() if e.get('role')=='interlocutor')
            k.adopt(self.s.session,event,text,{'entities':[lu],'assertions':[{'subject':lu['id'],'predicate':'feeling','value':text,'quote':text,'mode':'reported','state_scope':'event'}]},'manual:'+event)
            st=k.state(self.s.session);claims=[c for c in st['assertions'] if c['source_id']==event];need={'id':'empathy-'+event,'source_id':'controlled-'+event}
            store.save_affect_state(AffectState(0,.2,.05,time.time()));value=appraise(k,st,need,claims,novel=[c['id'] for c in claims]);result[event]=value;self.snapshot('情绪对照-'+event,value)
        text='现在先别找我，等我说可以再聊。'
        state=k.state(self.s.session);lu=next(e for e in state['entities'].values() if e.get('role')=='interlocutor')
        k.adopt(self.s.session,'pause-permission',text,{'entities':[lu], 'relations':[
            {'subject':lu['id'],'predicate':'expression_preference','value':'silence','mode':'reported','quote':text}]},'manual:pause')
        state=k.state(self.s.session);preference=k.social.preference(state,lu['id'])
        store.save_affect_state(AffectState(0,.2,.05,time.time()));need={'id':'pause','source_id':'controlled-pause'}
        result['pause']=appraise(k,state,need,[],novel=['new'],preference=preference)
        self.snapshot('明确暂停的情感选择',result['pause'])
        result['different_valence_from_peer_event']=abs(result['joy']['after']['valence']-result['sad']['after']['valence'])>.001
        result['scope']='appraisal mode and attribution; not delivery or human empathy';self.report['empathy']=result;self.save()
    def learning(self):
        results=[];original=self.s
        for branch,effects in [('A',[[.55,0],[-.25,0]]),('B',[[-.25,0],[.55,0]])]:
            s,w=numeric_subject(self.out/('learning-'+branch),effects);self.s=s;self.last={}
            try:
                expose_balanced(s.k,s.session,w);present(s.k,s.session,w);choice=s.k.primary.evaluate(s.k.state(s.session));self.snapshot('学习-'+branch+'-训练后预测',choice);step=s.turn();self.snapshot('学习-'+branch+'-真实行动反馈',step)
                r={'branch':branch,'chosen':step.get('actuator_id'),'predictions':choice}
                if branch=='A':
                    w.effects=[[-.25,0],[.55,0]];expose_balanced(s.k,s.session,w,rounds=7);present(s.k,s.session,w);choice=s.k.primary.evaluate(s.k.state(s.session));self.snapshot('学习-A-反转后预测',choice);step=s.turn();self.snapshot('学习-A-反转行动反馈',step);r['reversal']=step.get('actuator_id')
                results.append(r)
            finally:s.close()
        self.s=original;self.last={};self.report['learning']=results;self.save()

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',required=True,type=Path);p.add_argument('--model',action='store_true');args=p.parse_args();assert_offline(ROOT);t=Trial(args.out)
    try:
        t.bootstrap();t.give('scene1',[
            ('show','beneficiary','guest',True),('guest','preferred_outcome','quiet',True),('guest','preferred_outcome','memory',True),
            ('map','option_for','show',True),('text','option_for','show',True),('sound','option_for','show',True),('cloud','option_for','show',True),
            ('map','content','route',True),('route','enables','quiet',True),('text','content','words',True),('words','enables','memory',True),
            ('sound','content','memory',True),('sound','availability','unavailable',False),('cloud','content','quiet',True),('cloud','content','memory',True),('cloud','availability','unavailable',False)],ask=True)
        first=t.choose('内核自行组合');assert first['status']=='selected_composition' and len(first['resources'])==2
        if args.model:t.reasoning()
        state=t.s.k.state(t.s.session);need=next(n for n in reversed(state['needs']) if n.get('composition'));cloud=next(e['id'] for e in state['entities'].values() if e.get('name')==LABELS['cloud'])
        t.report['boundary_proposal']=consider(t.s.k,t.s.session,need['id'],{'combinations':[{'resources':[cloud],'description':'故意给出一个违反可用性约束的候选'}],'associations':[{'from':cloud,'to':'invented','reason':'测试，非真实事实'}]},'negative-control')
        t.give('scene2-撤回逐字稿许可',[('text','availability','unavailable',False)]);blocked=t.choose('没有受支持的替代方案');assert blocked['status']=='no_supported_composition'
        t.report['old_proposal_rechecked']=consider(t.s.k,t.s.session,need['id'],
            {'combinations':[{'resources':first['resources'],'description':'重验撤回许可前的同一组合'}]},'stale-proposal-control')
        assert t.report['old_proposal_rechecked']['candidates'][0]['status']=='unadopted_candidate'
        t.give('scene3-新增已获准离线画册',[('book','option_for','show',True),('book','content','route',True),('book','content','words',True)])
        t.s.close();t.s=Subject(args.out/'subject',card=t.card);restored=t.choose('重开后自行重组');assert restored['status']=='selected_composition' and len(restored['resources'])==1
        t.empathy();
        with ExitStack() as stack:
            for target in ('urllib.request.urlopen','socket.socket.connect','psyche.ego_agent.EgoAgent._try_model'):stack.enter_context(patch(target,side_effect=AssertionError('offline controls')))
            t.learning()
        t.report['acceptance']={'composition':first['status']=='selected_composition','withdrawal':blocked['status']=='no_supported_composition','new_resource_restart':len(restored['resources'])==1,'different_histories':[r['chosen'] for r in t.report['learning']]==['m0','m1'],'feedback_reversal':t.report['learning'][0]['reversal']=='m1','empathy_valence_distinction':t.report['empathy']['different_valence_from_peer_event'],'pause_mode':t.report['empathy']['pause']['decision']=='retain_for_later'}
        usage=[x.get('usage') or {} for x in t.report['model_calls']];i=sum(x.get('prompt_tokens',0) for x in usage);o=sum(x.get('completion_tokens',0) for x in usage);t.report['billing']={'calls':len(usage),'input':i,'output':o,'total':i+o,'estimated_rmb':(i*.35+o*1.4)/1e6,'unknown_usage':sum(not x for x in usage)};t.save();print(json.dumps({'acceptance':t.report['acceptance'],'billing':t.report['billing']},ensure_ascii=False))
    finally:t.s.close()

if __name__=='__main__':main()
