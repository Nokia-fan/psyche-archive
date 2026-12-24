"""Kernel-owned, serializable projections for local language operations.

Compilation observes existing choices; it does not create affect or choose an
action. Background associations and parallel work are not selected speech.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from psyche.kernel_native_foundation import active_relation, legacy_persona


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def fields(value,names):
    return {key:deepcopy(value[key]) for key in names if key in value}


def plan_condition(content,nodes):
    """Bind one selected contingent plan; other discourse keeps its normal scope."""
    if len(content)!=1 or content[0]['kind']!='sourced_content':return None
    meaning=content[0]
    props=meaning.get('propositions',[])
    if props:
        if len(props)!=1 or props[0].get('state_scope')!='plan' or props[0].get('predicate')!='planned_action':return None
        condition=props[0].get('context',{}).get('condition')
    else:
        # Older and standalone packets can carry the explicit Chinese
        # conditional construction in a selected proposition without slots.
        names=[re.escape(n['name']) for n in nodes if n.get('role') in ('self','interlocutor') and n.get('name')]
        if not names:return None
        match=re.fullmatch('(?:'+'|'.join(names)+r')(?:打算|想|计划)在([^，,。！？；;]+?)的条件下[，,]?[^。！？；;]+[。]?',meaning.get('text',''))
        condition=match.group(1) if match else None
    if isinstance(condition,str) and condition.strip():
        return {'premise':condition.strip(),'meaning_id':meaning['id']}


def investment_basis(value):
    # The simulation replay contains entire alternative environments. The
    # language task needs the observed grounds and selected forecast, not a
    # duplicate executable copy of those environments or all historical traces.
    return fields(value,('actuator_id','investment','predicted_change','recalled','source_ids',
                         'selected_plan','process','epistemic_status'))


def compile_task(state,need,frame,*,investment_state=None):
    content=deepcopy(frame['speech_meanings'])
    person=next((e['id'] for e in state.get('entities',{}).values() if e.get('role')=='interlocutor'),None)
    refs={x for x in (state.get('self_id'),person,need.get('subject')) if x}
    refs.update(need.get('topic_ids',[]))
    for m in content:
        for p in m.get('propositions',[]):refs.update(x for x in (p.get('subject_id'),p.get('speaker_id')) if x)
    nodes=[fields(e,('id','name','kind','role','binding_role','source_id','context'))
           for eid,e in state.get('entities',{}).items() if eid in refs]
    names={}
    for claim in state.get('assertions',[]):
        if (claim.get('subject') in refs and claim.get('predicate')=='name' and claim.get('status')=='active'
                and claim.get('state_scope')=='current' and claim.get('mode')=='reported'
                and not claim.get('context') and isinstance(claim.get('value'),str) and claim['value'].strip()):
            names.setdefault(claim['subject'],set()).add(claim['value'])
    for node in nodes:
        current=names.get(node['id'],set())
        if len(current)==1 and not node.get('role'):
            node['name']=next(iter(current))
    relations=[deepcopy(r) for r in state.get('relations',[]) if active_relation(state, r)
               and r.get('subject') in refs and isinstance(r.get('value'),str) and r['value'] in refs]
    utterances=[]
    for meaning in content:
        for proposition in meaning.get('propositions',[]):
            if not proposition.get('quote') or not proposition.get('speaker_id'):continue
            utterance={'source_id':meaning['source_id'],'speaker_id':proposition['speaker_id'],
                       'text':proposition['quote']}
            if utterance not in utterances:utterances.append(utterance)
    associations=[]
    for concern in state.get('ongoing_attention',{}).values():
        for aid,item in concern.get('associations',{}).items():
            if aid in need.get('association_refs',[]):
                associations.append({'id':aid,**fields(item,('thought','evidence_refs'))})
    episode_id=need.get('primary_episode')
    primary=(investment_state if investment_state is not None else state).get('primary',{})
    episode=primary.get('episodes',{}).get(episode_id)
    dynamics={'episode_ref':episode_id,'available':episode is not None,
              'interpretation':'operational investment evidence; not an inferred human feeling'}
    if episode is not None:
        dynamics.update(owner_session=need.get('primary_home'),receptors=deepcopy(primary.get('receptors',[])),episode=fields(episode,
            ('kind','topic','person','actuator_id','before','predicted_change','after','outcome','receipt_id',
             'source_ids','experience_trace_ids')))
        if episode.get('investment'):dynamics['episode']['investment']=investment_basis(episode['investment'])
        if episode.get('alternatives'):
            dynamics['episode']['alternatives']=[{
                **fields(option,('need_id','topic','person','kind','subject','operation','decision')),
                'candidates':[investment_basis(candidate) for candidate in option.get('candidates',[])]}
                for option in episode['alternatives']]
    root=need.get('origin_concern') or need.get('origin_inquiry') or need.get('attention_concern')
    parallel=[]
    for other in state.get('needs',[]):
        if other.get('id')==need.get('id') or other.get('status') not in ('open','waiting'):continue
        linked=root and root in (other.get('id'),other.get('origin_concern'),other.get('origin_inquiry'),other.get('attention_concern'))
        shared=set(need.get('topic_ids',[])).intersection(other.get('topic_ids',[]))
        if linked or shared:
            parallel.append(fields(other,('id','mode','predicate','status','phase','subject','topic','topic_ids','quote','evidence_refs','depends_on')))
    task={'contract':'kernel_language_task_v3','owner':'kernel','operation':'realize_expression',
          'act':{**fields(need,('id','source_id','subject','motivation','expression_origin','response_kind')),
                 'recipient_id':person,'purpose':frame.get('intent'),
                 'allowed_acts':['statement','social']+[kind for kind in ('question','commitment','recommendation','self_appraisal') if any(m['kind']==kind for m in content)]},
          'scene':{'task_context':frame.get('question'),
                   'expression_speaker_id':state.get('self_id'),'recipient_id':person,
                   'source_utterances':utterances,
                   **fields(frame,('relationship_to_interlocutor','closed_topics','continuity','knowledge_scope'))},
          'referents':{'nodes':nodes,'relations':relations},
          'prelanguage':{'associations':associations,'investment':dynamics,
                         'affect':deepcopy(need.get('affective_basis')),
                         'appraisal':fields(need.get('appraisal',{}),('source_ids','new_claim_ids','new_topics',
                             'orientation_sources','meaning_keys','unshared_meanings','change','selected'))},
           'expression':{'content':content,'stance':frame.get('stance'),'vocabulary':deepcopy(frame.get('vocabulary')),
                        **fields(frame,('emotional_style','expression_preferences','expression_feedback','speech_rule'))},
          'parallel_activity':{'selected_for_speech':False,'intents':parallel}}
    persona = legacy_persona(state)
    card=persona.get('card',{})
    if any(p.get('context',{}).get('time') for m in content for p in m.get('propositions',[])):
        # Use the same UTC+8 calendar as concept_reference.prepare_contexts.
        task['scene']['utterance_date']=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    if 'emotional_style' in card:
        task['expression']['emotional_style']=card['emotional_style']
        if card['emotional_style'] and persona.get('voice_example'):
            task['expression']['voice_example']=persona['voice_example']
            if persona.get('recipient_form') in ('你','您'):
                task['expression']['recipient_form']=persona['recipient_form']
            if persona.get('voice_direction'):
                task['expression']['voice_direction']=persona['voice_direction']
            if persona.get('voice_lexicon') and any(m['kind']=='self_appraisal' for m in content):
                task['expression']['voice_lexicon']=deepcopy(persona['voice_lexicon'])
            condition=plan_condition(content,nodes)
            if condition:task['expression']['conditional_plan']=condition
    # Progress of another activity must not invalidate this selected act.
    # Changes in this act's evidence, referents or situated meaning do.
    task['basis_id']=digest({k:v for k,v in task.items() if k!='parallel_activity'})
    task['reference_basis']=digest([task['scene'],task['referents']])
    return task


def uses_selected_acknowledgment(task):
    expression=task.get('expression',{})
    content=expression.get('content',[])
    return (task['act'].get('purpose') in ('acknowledge_experience','continue_conversation')
            and expression.get('stance')=='supported' and bool(content)
            and all(m['kind'] in ('sourced_content','observation','self_appraisal') for m in content))


def joint_stance(task):
    content=task.get('expression',{}).get('content',[])
    return (len(content)==2 and uses_selected_acknowledgment(task)
            and any(m['kind']=='self_appraisal' and m.get('required') for m in content)
            and any(m['kind'] in ('sourced_content','observation') for m in content))


def readback_context(task):
    """Use the same utterance situation; don't ask the reader to infer drives."""
    if not task:return None
    scene=deepcopy(task['scene'])
    if uses_selected_acknowledgment(task):
        scene.pop('task_context',None)
    scene['outgoing_persons']={('我' if n['role']=='self' else '你／您'):n.get('name') or n['id']
                              for n in task['referents']['nodes'] if n.get('role') in ('self','interlocutor')}
    return {'act':fields(task['act'],('recipient_id','purpose','allowed_acts')),
            'scene':scene,
            'referents':{'nodes':[fields(n,('id','name','role')) for n in task['referents']['nodes']]}}


def group_quoted_facets(content, originals):
    """One wording unit for facets literally grounded in a shared utterance."""
    quotes={}
    for meaning in originals:
        props=meaning.get('propositions',[])
        if meaning['kind']!='sourced_content' or len(props)!=1:continue
        p=props[0]
        if p.get('speaker_id') and p.get('quote'):
            quotes[meaning['id']]=(meaning['source_id'],p['speaker_id'],p['quote'])
    remaining={m['id']:m for m in content}
    for anchor in sorted(quotes,key=lambda i:len(quotes[i][2]),reverse=True):
        if anchor not in remaining:continue
        source,speaker,whole=quotes[anchor]
        members=[i for i,(s,p,q) in quotes.items()
                 if i!=anchor and i in remaining and s==source and p==speaker and q in whole]
        if not members:continue
        unit=remaining[anchor]
        facets=[remaining.pop(i) for i in members]
        unit['facets']=[fields(m,('id','text','propositions','required')) for m in facets]
        unit['required']=bool(unit.get('required') or any(m.get('required') for m in facets))
    return list(remaining.values())


def language_view(task):
    """Wire projection of one decision; full causal records remain in kernel."""
    result=deepcopy(task)
    result.pop('basis_id',None);result.pop('reference_basis',None)
    result.pop('parallel_activity',None)
    result['act']=fields(task['act'],('purpose','response_kind','recipient_id','allowed_acts'))
    result['scene']=fields(task['scene'],('task_context','expression_speaker_id','recipient_id','relationship_to_interlocutor','continuity','utterance_date'))
    if uses_selected_acknowledgment(task):
        # The adopted meanings already specify what to acknowledge. A verbatim
        # incoming "I" is in the opposite perspective from the outgoing voice.
        result['scene'].pop('task_context',None)
    result['referents']['nodes']=[fields(e,('id','name','role')) for e in task['referents']['nodes']]
    for node in result['referents']['nodes']:
        if node.get('role')=='interlocutor':
            node['utterance_person']='你／您'
        elif node.get('role')=='self':
            node['utterance_person']='我'
    result['referents'].pop('relations',None)
    subjects={node['id']:node.get('utterance_person') or node.get('name') for node in result['referents']['nodes']}
    affect=task['prelanguage'].get('affect')
    if affect:
        result['prelanguage']['affect']=fields(affect,('decision','after','disposition','relationships'))
        result['prelanguage']['affect']['after'].pop('last_updated_at',None)
    if not task['prelanguage']['investment'].get('available'):result['prelanguage'].pop('investment',None)
    result['prelanguage'].pop('appraisal',None)
    vocabulary=result['expression'].get('vocabulary')
    if vocabulary:
        result['expression']['vocabulary']={'units':[{k:u[k] for k in ('meaning_id','terms','function','dimensions','emphasis')} for u in vocabulary['units']]}
        # The already bound dimensions replace a second unbound affect dump.
        result['prelanguage'].pop('affect',None)
    for m in result['expression']['content']:
        m.pop('content_unit',None)
        if 'propositions' in m:
            propositions=[]
            for original in m['propositions']:
                p=fields(original,('subject_id','subject_role','speaker_id','predicate','state_scope','value','epistemic_status','context'))
                if subjects.get(p.get('subject_id')):
                    p['utterance_subject']=subjects[p['subject_id']]
                if (p.get('state_scope') in ('event','plan') or p.get('predicate')=='name') and original.get('quote') and p.get('speaker_id'):
                    p['source_quote']=original['quote']
                propositions.append(p)
            m['propositions']=propositions
    if uses_selected_acknowledgment(task):
        # Grounding and the speaker's reaction have different owners. A style
        # transformation may combine them but cannot turn a report into proof.
        selected=result['expression']['content']
        if task['expression'].get('voice_example'):
            selected=group_quoted_facets(selected,task['expression']['content'])
            if joint_stance(task):
                event=next(m for m in selected if m['kind']!='self_appraisal')
                appraisal=next(m for m in selected if m['kind']=='self_appraisal')
                event['speaker_stance']=fields(appraisal,('id','source_id','text','required'))
                selected=[event]
            result['expression']['content']=selected
        result['expression']['scope']={
            'attributed':[m['id'] for m in selected if m['kind']=='sourced_content'],
            'observed':[m['id'] for m in selected if m['kind']=='observation'],
            'own_appraisal':[m['id'] for m in task['expression']['content'] if m['kind']=='self_appraisal']}
    return result


WORDING_OUTPUT='输出JSON {"text":"自然的中文发言","evidence_ids":["采用意义的source_id"]}。'
REALIZE_PROMPT='局部自然语言符号化。把内核已经选好的意思说给act.recipient_id。'+WORDING_OUTPUT+'''
先选expression.content中要说的意义，覆盖全部required=true。每一个有实义的分句都须能单独对应其中一项。只需一个分句时就收句；不要例行追加评价、自己的感受、复述、记忆声明或追问。若这些正是已选的意义，就自然表达。被拒绝的分句按previous_meaning_mismatch改正其含义。
按propositions保留经历者subject_id、消息来源speaker_id、属性、否定、时间、条件及确定性。区分当下、旧说法、意向和完成。计划的执行者和承受变化的对象有不同角色。表达对象的预定去向时，优先取同次已选的行动者和计划一起成句，意愿动词的主语须是意愿的持有人。对同一人可以直接说“你”；转述第三人的话须保留归属。scene和prelanguage帮助消解指代，背景不能补作内容。
scene.task_context可能直接引用了对话者的来话，发言时按expression.content和referents的utterance_person落实人称。即使没有propositions，语义文本里的人名和角色也必须保留，不把对方的经历说成自己的。每个动作的施事与对象保留原位；未知角色留空。act没有question时，确认信息也用陈述句。
必说意义中的context.time或condition限定了该事件，成句时也要带出相同期限或前提。只掌握日期时可以直说月日。叙述命名时可用原有类别或代词指代刚被命名的对象，避免用新名解释新名。回顾多条由同一人报告的旧事时，可以在开头交代一次共同来源，涵盖随后的各项，不把其中任何一项说成自己核实的结果。
在act.allowed_acts内用人物风格措辞。vocabulary.terms和emphasis提示表达重心。function=content的情感维度只影响已有分句里的节奏、语气和称呼；单独陈述情感、强弱变化、联想或各自原因都需要相应意义。不要朗读内部标签。'''

# Same semantic claims and kernel adoption rules as the legacy reader. The
# local task makes the perspective explicit rather than asking the model to
# reconstruct who is speaking from an unlabelled incoming "I" sentence.
READBACK_PROMPT='''对齐候选text与speech_meanings的语义，输出JSON：
{"segments":[{"text":"原文连续片段","act":"social|statement|question|imagination","claims":[{"kind":"实际主张类型","meaning_id":"对应ID或null","match":"entailed|unsupported|contradicted","explicitly_marked":false}]}]}
片段依序完整还原text，逐项列出实质主张，包括附加感受、评价、问题和承诺。只有纯寒暄无实质主张才是social。
text是本体对对话者的发言，我=self、你=interlocutor。scene.task_context仅为任务背景；source_utterances中的我归各自speaker_id，不能归给本体。
先判断语义，再分类。entailed须保留主体、动作/状态、时间、否定、条件、可能性和来源性质；相关不等于蕴含，找不到依据用null/unsupported。claim_kinds是允许对应的类型，不是判断成立的依据。
当propositions明确是对话者自述自身经历时，对同一人说“你……”可为reported_utterance，无须机械加“你说”；仍不支持自身亲历、普遍结论或独立核实。
自身实际操作=self_action，亲历=self_history，当下感受=self_feeling，意愿=self_intention，持续取向=self_disposition，形象=self_description，能力=self_capability，已知范围=self_knowledge，外部事实=external_fact；承诺=commitment，问题=question，建议=recommendation。说过不是做过，意愿不是完成，建议不是承诺，持续兴趣不是当下感受。
explicit_inference与imagination的explicitly_marked仅在原文明示推断或假想时为true。不补原文没有的限定，不省略不支持的尾句。
执行次序：先判断有没有蕴含依据。没有时直接标kind="unsupported",meaning_id=null,match="unsupported"，无需继续争论它属于感受、推断还是事实；这个结果不会被采用。只有找到蕴含依据才分类；多个兼容类型都成立时选一个贴合原句的即可，不要求唯一的分类答案。只给标注结果。'''
