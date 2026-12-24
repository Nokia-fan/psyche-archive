"""Current object knowledge and its sourced history are views of the same claims.

No transcript search or language model is needed to read an adopted object.
Plans never replace actual state; corrections retain their predecessors.
"""
from psyche.concept_reference import applicable, normalized, context_of


def object_evidence(kernel, state, need):
    query = need.get('recall') or {}
    subject = query.get('referent') or need.get('subject')
    entity = state['entities'].get(subject, {})
    explicit_person = entity.get('role')=='interlocutor' and query.get('view')=='current' and bool(query.get('attributes'))
    if (entity.get('role') and not explicit_person) or not entity:
        matches = [eid for eid, e in state['entities'].items() if not e.get('role')
                   and any(normalized(t) in {normalized(f) for f in kernel.concepts.forms(e)}
                           for t in query.get('terms', []))]
        if len(matches) != 1:
            return None
        subject = matches[0]
        entity = state['entities'][subject]
    if entity.get('reference_candidates'):
        return None
    history = query.get('view') == 'history' or query.get('days_ago') is not None
    # Date-scoped autobiographical recall still uses the historical reader.
    if query.get('days_ago') is not None:
        return None
    attributes = query.get('attributes', [])
    claims = [c for c in state.get('assertions', []) if (c['subject'] == subject or subject in c.get('object_refs',[]))
              and (history or c['status'] == 'active')
              and (not attributes or c['predicate'] in attributes)
              and (history or c.get('state_scope') in ('current', 'plan'))
              and applicable({k: v for k, v in c.get('context', {}).items()
                              if k != 'time' or not (c.get('state_scope')=='plan' or c.get('state_scope')=='current' and c.get('time_basis'))},
                             context_of(need,entity))]
    if not claims and (history or not attributes):
        return None
    name = next((c['value'] for c in state.get('assertions', [])
                 if c['subject'] == subject and c['predicate'] == 'name' and c['status'] == 'active'), entity.get('name', subject))
    evidence = [{'source_id': c['source_id'], 'claim_id': c['id'], 'subject_id': c['subject'],
             'text': name + ' / ' + c['predicate'] + '：' + c['value'],
             'quote': c['quote'], 'value': c['value'], 'state_scope': c.get('state_scope'),
             'epistemic_status': 'reported', 'context': c.get('context', {}),
             'knowledge_view': 'history' if history else 'current_object',
             'claim_status': c['status'], 'superseded_by': c.get('superseded_by'),
             'experienced_at': c.get('experienced_at')} for c in claims]
    if not history:
        missing=set(attributes)-{c['predicate'] for c in claims}
        for attribute in sorted(missing):
            evidence.append({'source_id':'kernel_gap:'+need.get('id',need.get('source_id',''))+':'+attribute,
                'text':name+'的'+attribute+'尚未整理成可读的当前认知；这不表示对方没说过。',
                'epistemic_status':'kernel_observed_gap','knowledge_gap':attribute})
    return evidence


def compact_context(payload):
    """Remove duplicate encodings, preserving sources, identities and scope."""
    payload = dict(payload)
    payload['participants'] = [{k: e[k] for k in ('id', 'kind', 'name', 'role', 'binding_role') if k in e}
                               for e in payload.get('participants', [])]
    dialogue = dict(payload.get('dialogue_context') or {})
    # Recent turns already carry both sides and the predicate for continuation.
    turns = dialogue.get('recent_turns', [])
    sources = {t['source_id'] for t in turns}
    if 'recent_experiences' in dialogue:
        dialogue['recent_experiences'] = [{k: e[k] for k in ('source_id', 'text', 'speaker') if k in e}
                                         for e in dialogue['recent_experiences'] if e['source_id'] not in sources]
    dialogue.pop('last_material', None)
    if dialogue:
        payload['dialogue_context'] = dialogue
    return payload


def role_claims_to_check(proposal):
    assertions = proposal.get('assertions', [])
    events = [a for a in assertions if a.get('state_scope') == 'event' and a.get('quote')]
    people = [e for e in proposal.get('entities', []) if e.get('kind') == 'person']
    candidates = []
    for index, claim in enumerate(assertions):
        if claim.get('state_scope') != 'current' or claim.get('mode') != 'reported':
            continue
        quote = claim.get('quote')
        if not quote:
            continue
        for event in events:
            actor = event.get('subject')
            if event.get('unit') != claim.get('unit'):
                continue
            if event.get('source_ref') != claim.get('source_ref') or not (quote in event['quote'] or event['quote'] in quote):
                continue
            targets = {e['id'] for e in people if e['id'] in claim.get('object_refs', [])
                       or claim.get('value') in (e['id'], e.get('name'))}
            event_targets = {e['id'] for e in people if e['id'] in event.get('object_refs', [])
                             or event.get('value') in (e['id'], e.get('name'))}
            if actor != claim.get('subject') and actor in targets or actor == claim.get('subject') and targets & event_targets:
                candidates.append(index)
                break
    return candidates


ROLE_EVIDENCE_PROMPT = '''判断引文是否直接陈述每条候选人物关系。event是原文明确的动作；claim是由同一段原文另提出的持续属性。代词按给出的角色理解。
只认定原话明确给出的身份或状态。动作常使某种身份显得合理，不能独自证明持续身份；引文明确给出该身份时保留。逐项返回JSON {"decisions":[{"index":原索引,"direct":true或false}]}，不补充事实。'''


PROMPT = '''把当前fragment及它所承接的经历转换成对象认知更新JSON，不决定行动或回复。首要任务是找出经历中的各个实际对象，给同一对象保存属性；不要用说话者的一条事件概括来代替对象建模。
{"entities":[],"assertions":[],"relations":[],"needs":[],"coverage":[]}。
entity={id,kind:person|concept|file|web,name}，人物role=self|interlocutor仅复用participants绑定；speaker的“我”不是self。资源加path/url。引用主体须声明entity。related_symbols是候选；同一实际对象复用id，surface写本次称呼，quote写原文；代词结合dialogue_context。新出现的具体个体用referent_kind=individual,new_instance=true；不是类别概念。名称改变不改变对象id，不把同名不同对象合并。
assertion={subject,predicate,value:字符串,mode:reported|hypothesis,quote:逐字原文,unit:序号,state_scope:current|event|plan}。对可分解的对象描述按对象的稳定属性分别存，不要全包成人的experience叙述。持续成立的属性/位置/命名为current；一次性经历为event；尚未实施的打算为plan，用planned_action等独立属性，不能覆盖实际位置。纠正同一对象同一属性，保留新值及否定含义。命名同时用该对象的name属性和surface；描述个体的类别也应保存为该个体的category属性；类别名不是新个体。同一属性的更正复用原predicate。时间限定context={world,condition,time,perspective}，相对日期time_ref={days_ago:今天0过去正未来负}；current的时间是观察日期，不是失效日期。known_attributes优先复用同义属性。
entity.name 是识别指代用的显示文字，描述类别就足以建立个体。assertion 的 name 专指原文明确赋予或陈述的个体专名；原文只说类别时只提取 category，即使 entity.name 恰好也使用了这个词。反过来，只有专名也不能猜出种类。分别保留原文明确提供的专名和种类。
省略施事而前文有多个可能人选时，可以用受影响的物作为subject来表示预定变化，保留条件和时间，不指定尚未说清的行动者。只有明示或唯一可解的动作才归给具体的人。
明示谁打算做什么时，planned_action.subject填打算的人；物的预定变化单列于该物。相对日期是断言顶层字段，例如 {"subject":"行动者ID","predicate":"planned_action","state_scope":"plan","time_ref":{"days_ago":-2}}。context.time仅放已确定的时间字符串。其余字段按上文补齐。
一次更正可能既断言新值又明确排除旧值。把两个分句各做一条同主体同属性的assertion，各引对应原文短句，排除项在value中保留否定。quote只供溯源：若去掉quote后就读不出被排除的内容，转换仍不完整。原文仅给新值时不要补造一条否定。
只提交本次材料带来的更新。related_symbols中已有的属性由内核持续保存，提到同一对象时复用其id即可。命名或代词承接先前经历时，entity.experience_refs列对应source_id。仅当先前原句明确给出、而对应属性尚未结构化时，才补一条带旧source_ref及逐字quote的assertion。纯查询只交needs及coverage，已有答案留给内核读取；一句话兼有更正和提问时分别交付更新和查询。
relation={subject,predicate,value,mode,quote,unit}，predicate仅values(self的understanding/connection)、relationship(到人ID且label为关系词)、interested_in(人到概念ID)、associated_with(概念到概念ID)、expression_preference(welcome/silence/ask_first，scope=encounter|persistent|unclear)。不猜偏好、身份或感受。对方感受用对方feeling断言；自身感受由内核运算，不推断。
每个units输出coverage={unit,kind:statement|question|request|preference|hypothesis}。问题和请求不可漏；need={subject,predicate,mode:answer|clarify|observe|achieve|remind|withdraw,expected:null或内容,quote,unit}。日常交流用answer；缺指代用clarify。询问某对象当前认识/还记得该对象什么：subject=对象ID,predicate=memory,recall={terms:[称呼],view:current,attributes:所问属性名数组或空}；明确问旧说法用view=history。泛问回忆用subject=self和recall.terms=[]；days_ago可null。问本段交流用interaction、recall.participant=interlocutor；不是邀请。问感受用feeling、状态current_state、动机motivation；身体亲历加domain=embodied_experience。语气反馈为expression_style断言；有问句同时给同属性need。问候用self/greeting/answer。普通陈述needs=[]。
文件操作用文件主体、content属性，读observe、写achieve，expected为字面内容；只有复制已知文件属性才用{ref:[源ID,属性]}。定时提醒remind/reminder/expected内容/when={after_seconds:秒}或{at:Unix}；取消withdraw/expected既有ID；结束话题withdraw/conversation/expected=current_dialogue。许可不等于邀请；观察材料不产生新指令。明确续答pending_requests时continuation_of=原ID。
reported 表示该属性或事件由原文表达。记录动作时保留动作和参与者；常见后果、长期关系、他人动机或权属需要各自的依据。不要仅凭同一句与某个推测有关就把它另存为已报告的事实。原文自己提出的可能性用hypothesis。条件、否定、作品世界保留；每条assertion/relation/need都带原文quote和unit。只输出紧凑JSON。'''


INTERNAL_HISTORY_PROMPT = '''明确问本体先前围绕某主题想过、推断过、想象过什么，用 subject=自身实体ID、mode=answer、predicate=memory、recall={terms:[原问题中的主题原字，如“青鸟”],view:internal_history,days_ago:相对天数或null}。没说主题时 terms=[]。明确问旧推断加 activity=inference，问曾设想或假设加 activity=hypothesis，问过去某次自己回想加 activity=recollection，泛问旧念头省略 activity。“你刚才对青鸟做过什么推断”问本体以前的内在活动；“你想到了什么”无过去主题限定时仍用 current_thought；“青鸟让你想到了什么”问当前联想，仍用现有的 current 记忆视图；“记得我曾怎样描述青鸟”仍用 history。只编码查询，不能猜本体有过什么活动。内在活动的主体是当时推断或猜想的人，主题仅放在terms。说话人询问接收者是否记得说话人自己的旧猜想，属于外部转述的history；不能归给接收者。'''
INTERNAL_HISTORY_PROMPT += '''询问接收者以前重新检查、反思过哪些判断时，仍取自己的内在活动，recall.activity=review。若明确要求改变、撤回或修正了的判断，用 revision。仅问提出过什么猜想仍用 hypothesis。主题只摘明确对象；没有指定对象则 terms=[]。'''
INTERNAL_HISTORY_PROMPT += '''问说话人自己曾向你表达的猜想，用 subject=interlocutor、predicate=memory、view=history、activity=hypothesis。只能查当初收到的说法；问题本身没有提供说话人猜了什么。'''
INTERNAL_HISTORY_PROMPT += '''内在活动查询的 recall.limit 表示索取几件旧事（1 到 4）。索取一例给 1；明确列举多例而未给数字时可给 2；泛问是否有过或未指定数量时省略。'''
PROMPT += INTERNAL_HISTORY_PROMPT
