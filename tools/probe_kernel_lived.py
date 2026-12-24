"""One individual: stated aims, alternative means, situated outcomes, transfer, restart and recombination."""
import argparse, copy, json, time
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
import tools.probe_kernel_complex as base
from tools.blackbox_cognition import Subject
from psyche.primary_process import PrimaryProcess
from psyche.kernel_experiential_choice import execute
from psyche_acceptance.primary_environment import PrimaryEnvironment

LABELS={'lu':'Lu','guest':'Lin','show':'当前交谈的支持方式','map':'倾听手段','text':'分析手段','sound':'简短陪伴卡','cloud':'选择权信封','quiet':'尝试提供陪伴','memory':'尝试保留对方决定权','route':'倾听与陪伴能力','words':'讨论与整理能力','public':'当众点名','recording':'保存录音','permit':'有权使用材料'}


class Lived(base.Trial):
    labels = LABELS
    scene_condition = '本次交谈中的支持'
    def __init__(self,out):
        self.labels = dict(LABELS);super().__init__(out);self.world=PrimaryEnvironment(self.s.orch.db,'support',[ [.55,.3],[-.25,-.15],[.45,.5] ]);self.environment_cases=[]
    def prepare(self):
        self.bootstrap()
        self.give('support-premises',[
            ('show','beneficiary','guest',True),('guest','preferred_outcome','quiet',True),('guest','preferred_outcome','memory',True),
            ('map','option_for','show',True),('text','option_for','show',True),
            ('map','content','route',True),('route','enables','quiet',True),('route','enables','memory',True),
            ('text','content','words',True),('words','enables','quiet',True),('words','enables','memory',True)],ask=True)
        state=self.s.k.state(self.s.session);ids={e['name']:e['id'] for e in state['entities'].values()};self.resources=[ids[self.labels[x]] for x in ('map','text')]
        k=self.s.k;k.primary.register_effector('lab.support',self.world.act)
        k.primary.configure(self.s.session,setpoints=[1,1],cue_dim=3,actions=[{'id':name,'tool':'lab.support','params':{'port':i},'resource_refs':[self.resources[i]],'source_id':'support-premises'} for i,name in enumerate(('listen','analyze'))])
        self.situate()
    def situate(self):
        st=self.s.k.state(self.s.session);n=next(n for n in reversed(st['needs']) if n.get('composition') and n.get('status')!='superseded')
        n.update(experiential=True,execute_choice=True)
        self.s.k.save(self.s.session,st,'experience_aware_need_configured',{'need_id':n['id'],'scope':'trial enables the existing typed choice interface'})
        self.need_id=n['id'];self.perceive()
    def perceive(self,available=None):
        self.world.set_body([.2,.2]);self.s.k.primary.perceive(self.s.session,cue=[1,0,0],sensed=self.world.sense(),observation_id='scene-'+str(time.time_ns()),available=available)
    def train(self,rounds=4):
        for i in range(rounds):
            for aid in ('listen','analyze'):
                self.perceive();st=self.s.k.state(self.s.session);n=next(n for n in st['needs'] if n['id']==self.need_id)
                from psyche.kernel_relational_choice import decide
                context=decide(st,n)['context'];p=st['primary'];forecast=PrimaryProcess.appraise(p,p['frame'],p['actions']);candidate=next(c for c in forecast['candidates'] if c['actuator_id']==aid)
                candidate['context']={**context,'choice_need_id':'controlled-exposure-'+str(len(p['traces']))}
                result=self.s.k.primary.advance(self.s.session,st,PrimaryProcess.need(st),{'operation':'primary_act','selected':candidate,'candidates':forecast['candidates'],'depends_on':[],'training_exposure':True})
                self.snapshot('受控接触-'+str(i)+'-'+aid,result)
    def act(self,label):
        self.perceive();return self.act_current(label)
    def act_current(self,label):
        st=self.s.k.state(self.s.session);n=next(n for n in st['needs'] if n['id']==self.need_id);one=self.s.k.meaning.advance(self.s.session,st,n)
        self.snapshot(label+'-决定',one)
        if one.get('decision',{}).get('status')!='selected_experiential':return one,None
        # Normal meaning action chooses the forecast; the next step executes it.
        st=self.s.k.state(self.s.session);n=next(n for n in st['needs'] if n['id']==self.need_id);two=self.s.k.meaning.advance(self.s.session,st,n)
        self.snapshot(label+'-执行反馈',two)
        return one,two
    def next_question(self,label):
        self.give(label,[],ask=True);self.situate()
    def recipient(self,name,label):
        self.labels['guest']=name
        self.give(label,[('show','beneficiary','guest',True),('guest','preferred_outcome','quiet',True),('guest','preferred_outcome','memory',True)],ask=True);self.situate()

def decision(x):return x[0].get('decision',{})

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',required=True,type=Path);p.add_argument('--model',action='store_true');a=p.parse_args();base.assert_offline(base.ROOT);t=Lived(a.out);checks={}
    try:
        t.prepare();t.train();first=t.act('Lin相同刺激');checks['Lin_learned_listen']=decision(first).get('action_id')=='listen' and first[1].get('actuator_id')=='listen'
        # Idempotent recovery after a receipt has already been integrated.
        st=t.s.k.state(t.s.session);before=len(st['primary']['traces']);recovered=execute(t.s.k,t.s.session,t.need_id,decision(first));checks['receipt_not_executed_twice']=len(t.s.k.state(t.s.session)['primary']['traces'])==before;t.snapshot('同一需要重复恢复',recovered)
        t.recipient('Mei','另一位同样请求支持');unknown=t.act('Mei未知效果');checks['no_cross_person_receipts']=not decision(unknown).get('experience_basis')
        t.world.effects=[[-.25,-.15],[.55,.3],[.45,.5]];t.train();t.next_question('Mei后续支持');second=t.act('Mei学到不同方式');checks['Mei_learned_analyze']=decision(second).get('action_id')=='analyze'
        # Same individual returns to Lin; the contrast is not separate agents.
        t.recipient('Lin','回到Lin');t.world.effects=[[.55,.3],[-.25,-.15],[.45,.5]];third=t.act('Lin经历仍保留');checks['Lin_not_overwritten_by_Mei']=decision(third).get('action_id')=='listen'
        # Same baseline complaint and name. Only the stated consequence to avoid changes.
        t.give('公开讨论会点名发言', [('guest','feeling','我仍然很难过',False),
            ('map','incurs_outcome','public',True),('guest','avoids_outcome','public',True)],ask=True);t.situate()
        private=t.act('Lin不愿被点名')
        checks['respects_personal_limit_over_learned_favorite']=decision(private).get('action_id')!='listen'
        checks['does_not_execute_unwanted_contact']=not private[1] or private[1].get('actuator_id')!='listen'
        t.give('Lin更正自己的顾虑',[('guest','avoids_outcome','recording',True)],ask=True);t.situate()
        resumed=t.act('Lin澄清后重新权衡');checks['corrected_wish_releases_option']=decision(resumed).get('action_id')=='listen'
        t.next_question('重开前未完成需要');t.s.close();t.s=Subject(a.out/'subject',card=t.card);t.s.k.primary.register_effector('lab.support',t.world.act);restored=t.act('重开同一个体');checks['restart']=decision(restored).get('action_id')=='listen'
        # A new action name reaches the same verified adapter, explicitly sharing its experience IDs.
        t.next_question('新工具入口');t.s.k.primary.offer(t.s.session,{'id':'new-route','tool':'lab.support','params':{'port':0},'resource_refs':[t.resources[0]],'source_id':'adapter-manifest','experience_ids':['listen']},observation_id='adapter-manifest')
        t.perceive(available=['new-route','analyze']);alias=t.act_current('相同适配器的新入口');checks['verified_route_transfer']=decision(alias).get('action_id')=='new-route' and bool(decision(alias).get('experience_basis'))
        # A new contradictory observation history changes the same individual's estimate.
        t.world.effects=[[-.25,-.15],[.55,.3],[.45,.5]];t.next_question('Lin偏好变化之后');t.train(rounds=7);t.perceive()
        from psyche.kernel_relational_choice import decide
        observed=t.s.k.state(t.s.session)
        stripped=copy.deepcopy(observed)
        stripped['primary']['traces']=[]
        current=next(n for n in observed['needs'] if n['id']==t.need_id)
        original=decide(observed,current)
        counter=decide(stripped,current)
        t.report['ablation']={'before':original,'without_trace_memory':counter,'trace_count':len(observed['primary']['traces'])}
        checks['experience_ablation']=original.get('action_id')!=counter.get('action_id') and not counter.get('experience_basis')
        reversal=t.act_current('相同情境反馈反转');checks['feedback_reversal']=decision(reversal).get('action_id')=='analyze'
        # Introduce primitive complementary means, not a complete recommended plan.
        t.give('旧方式暂不可用',[('map','availability','unavailable',False),('text','availability','unavailable',False)])
        t.give('新局部能力',[('sound','option_for','show',True),('cloud','option_for','show',True),('sound','content','quiet',True),('cloud','content','memory',True)],ask=True);t.situate()
        st=t.s.k.state(t.s.session);ids={e['name']:e['id'] for e in st['entities'].values()};new=[ids[t.labels[k]] for k in ('sound','cloud')]
        fragments={new[0]:'我在这里，愿意听你说。',new[1]:'你可以选一个时机，也可以把这张卡留到以后。'}
        def assemble(params,*,action_id,session_id):
            artifact=t.out/'私下陪伴卡.txt'
            artifact.write_text('\n'.join(fragments[r] for r in params['parts']),encoding='utf8')
            result=t.world.act(params,action_id=action_id,session_id=session_id)
            result['result']['artifact']=artifact.name
            return result
        t.s.k.primary.register_effector('lab.assemble',assemble)
        t.s.k.primary.offer(t.s.session,{'id':'compose','tool':'lab.assemble','params':{'port':2,'parts':new},'resource_refs':new,'source_id':'new-local-adapter'},observation_id='new-local-adapter')
        t.give('信封需要材料使用许可',[('cloud','requires_condition','permit',True)],ask=True);t.situate()
        absent=t.act('没有许可依据');checks['missing_premise_defers_action']=decision(absent)['status']=='no_supported_composition' and absent[1] is None
        saved_need_id=t.need_id
        t.give('补入授权经历',[('show','established_condition','permit',True)])
        t.s.k.meaning.reconcile(t.s.session)
        waiting=next(n for n in t.s.k.state(t.s.session)['needs'] if n['id']==saved_need_id)
        checks['same_need_reopened_without_new_request']=waiting['status']=='open' and not waiting.get('wait_reason')
        composed=t.act('组合新的互补手段');checks['new_composition_executed']=decision(composed).get('action_id')=='compose' and composed[1].get('actuator_id')=='compose'
        checks['artifact_matches_parts']=(t.out/'私下陪伴卡.txt').read_text(encoding='utf8').splitlines()==[fragments[x] for x in new]
        if a.model:t.reasoning(t.need_id)
        t.report['checks']=checks;t.report['learning_mechanism']='Exact beneficiary/situation gating, Gaussian cue similarity, recency-weighted actual outcome traces, expected deficit reduction minus effort plus exploration; model output is not reward.'
        t.report['limitations']=['manually interpreted atomic situations; no autonomous semantic understanding','feedback from a synthetic counterpart, not actual human wellbeing','same-adapter alias transfer is explicit, not discovery of an unrelated tool','creative execution uses a supplied local composite adapter','experiment drives stages; sustained scheduler autonomy is not established']
        u=[c.get('usage') or {} for c in t.report['model_calls']];i=sum(x.get('prompt_tokens',0) for x in u);o=sum(x.get('completion_tokens',0) for x in u);t.report['billing']={'calls':len(u),'input':i,'output':o,'total':i+o,'known_estimated_rmb':(i*.35+o*1.4)/1e6,'unknown':sum(not x for x in u)}
        t.save();print(json.dumps({'checks':checks,'billing':t.report['billing']},ensure_ascii=False));assert all(checks.values()),checks
    finally:t.s.close()

if __name__=='__main__':
    with ExitStack() as stack:
        # The optional scoped model call remains available; language generation
        # in the engine is forbidden in this kernel trial.
        stack.enter_context(patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no engine language calls')))
        main()
