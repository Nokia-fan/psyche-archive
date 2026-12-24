"""Typed meaning preservation for a local language operation.

Language judges equivalence of a surface claim to a selected kernel meaning.
The kernel requires every preservation dimension and translates the meaning's
existing type; it does not ask language to reconstruct its ontology taxonomy.
"""
import json
import re

DIMENSIONS=('subject','content','time','condition','certainty','speech_act')
CANONICAL_CLAIM={
    'self_action':'self_action','self_appraisal':'self_feeling','self_orientation':'self_intention',
    'self_description':'self_description','self_capability':'self_capability','self_knowledge':'self_knowledge',
    'epistemic_boundary':'self_knowledge','sourced_content':'reported_utterance','observation':'external_fact',
    'selected_assertion':'external_fact',
    'utterance_history':'reported_utterance','commitment':'commitment','question':'question','recommendation':'recommendation',
}
PROMPT='''核对候选text中每一项实际说出的意思，返回JSON。依据是meanings；kernel_context只厘清场景与人物。候选中我=self、你=interlocutor，source_utterances中我归该条speaker_id。
核对六个维度：subject主体归属，content事实/评价/感受，time时间，condition条件/假设，certainty证据强度，speech_act陈述/提问/意愿/承诺等。口语称呼和语气词不新增事实；个人自述可以向同一人说“你……”。每一项新增判断都要有对应意义，包含随口附加的评价、比较和自称已行动。
先按scene.outgoing_persons把候选里的我、你换回实际人物，再核对谁做了什么、对谁做的。将动作换给另一方或擅自补出未给定的另一方，均使subject不成立。
当依据只有转述，发言可向原说话人转述经历；额外为其真实性背书或声称见证，必须另外有依据，否则certainty不成立。自身体谅只限该个体，推出别人的感受也须另有依据。
逐项检查每条必说意义的限定。context.time是内核已锚定的日期；根据scene.utterance_date识别等值的相对日或同年月日的日常说法。原话的“明天”属于当时说话人。若候选只保留动作、遗漏日期或条件，用该动作短语作反例。不能把来源材料带有的限定当作候选已经说过。
发现一处偏离即返回 {"verdict":"not_preserved","counterexample":{"text":"候选中的原片段","dimension":"对应维度英文名"}}。歧义影响是否采用时返回同一格式、verdict="unresolved"。
全文得到支持时返回 {"verdict":"preserved","used_meaning_ids":["实际说到的意义ID"],"preserves":{"subject":true,"content":true,"time":true,"condition":true,"certainty":true,"speech_act":true}}。只列确实说到的ID，内核会据此检查必需内容的遗漏。纯寒暄且无实质主张可用空数组及act="social"；纯粹且明示的假想可用空数组及act="imagination", explicitly_marked=true。不要输出解释。'''


def payload(text,catalog,task):
    from psyche.kernel_language_task import readback_context
    guard=(task or {}).get('expression',{}).get('conditional_plan')
    return json.dumps({'text':text,'kernel_context':readback_context(task),**({'conditional_plan':guard} if guard else {}),
        'meanings':[{k:m[k] for k in ('id','kind','text','propositions','required') if k in m} for m in catalog]},
        ensure_ascii=False,separators=(',',':'))


def direct_actor_conflict(text,catalog,task):
    """An explicitly named actor cannot become the speaker of the same predicate.

    Typed records give the actor directly. In older prose-only acknowledgments,
    a name followed by a relative verb phrase supplies an equally local anchor.
    Quoted dialogue and multiple claims stay with the ordinary reader.
    """
    if len(catalog)!=1 or catalog[0].get('kind')!='sourced_content' or not task:return None
    candidate=text.strip()
    if not candidate.startswith('我') or candidate.startswith(('我们','我的')):return None
    nodes=task.get('referents',{}).get('nodes',[])
    source=catalog[0];meaning=source.get('text','')
    for node in nodes:
        name=node.get('name')
        if node.get('role')!='interlocutor' or not name or not meaning.startswith(name):continue
        if any(p.get('subject_id')!=node['id'] for p in source.get('propositions',[])):continue
        # Require the complete predicate before 的 in the actual source.
        # A shared initial character of two different predicates is insufficient.
        match=re.match(r'([\u3400-\u9fff]{1,8}?)的',meaning[len(name):])
        if not match:continue
        pred=match.group(1)
        if candidate.startswith(tuple('我'+pred+p for p in ('的','你','您','我'))):
            return {'text':'我'+pred,'dimension':'subject','source_span':name+pred,'source_id':source['source_id']}
    return None


CONDITIONAL_REVIEW=(' 这里conditional_plan.premise只是开放的前提。先单看候选：它把前提当作可能成立的条件，还是通知对方它会发生？'
                    '判断后半句的speech_act要看它是在复述听者已有打算、询问是否有此打算，还是要求对方行动。语气舒缓本身不会把已有打算改成询问；真正请求确认或提出建议仍属偏离。'
                    '假定前提最终没有发生；前一种表述仍然成立，后一种预告便落空。只有前一种保留原义。将来时的预告也算断言。'
                    '若判preserved，另附guard_reading对象，status为hypothetical，premise_span与plan_span各引用候选中体现条件关系与行动的连续原文。'
                    '如果候选宣告前提会发生，即使后半句仍是正确打算，也应返回not_preserved，以前提的原句作反例。')


def projection(raw,catalog,text=None,guard=None):
    if not isinstance(raw,dict):raise ValueError('alignment_shape')
    verdict=raw.get('verdict')
    if verdict in ('not_preserved','unresolved'):
        witness=raw.get('counterexample')
        if (not isinstance(witness,dict) or not isinstance(witness.get('text'),str) or not witness['text']
                or text is None or witness['text'] not in text or witness.get('dimension') not in DIMENSIONS):
            raise ValueError('alignment_counterexample')
        return {'verdict':verdict,'counterexample':witness,'segments':[{'text':text,'act':'statement',
                'claims':[{'kind':'unsupported','meaning_id':None,'match':verdict}]}]}
    if verdict!='preserved':raise ValueError('alignment_verdict')
    if guard:
        reading=raw.get('guard_reading')
        if (not isinstance(reading,dict) or reading.get('status')!='hypothetical' or not text
                or any(not isinstance(reading.get(k),str) or not reading[k].strip() or reading[k] not in text
                       for k in ('premise_span','plan_span'))):
            raise ValueError('alignment_missing_conditional_reading')
    if 'used_meaning_ids' in raw:
        refs=raw['used_meaning_ids'];dims=raw.get('preserves');meanings={m['id']:m for m in catalog}
        act=raw.get('act','statement');marked=raw.get('explicitly_marked') is True
        if not isinstance(refs,list) or (not refs and not (act=='social' or act=='imagination' and marked)) or any(not isinstance(ref,str) or ref not in meanings for ref in refs):
            raise ValueError('alignment_used_meanings')
        if text is None or not isinstance(dims,dict) or set(dims)!=set(DIMENSIONS) or any(type(v) is not bool for v in dims.values()):
            raise ValueError('alignment_dimensions')
        claims=[
            {'meaning_id':ref,'kind':CANONICAL_CLAIM.get(meanings[ref]['kind'],'unsupported'),
             'match':'entailed' if all(dims.values()) else 'unsupported','preservation':dims}
            for ref in dict.fromkeys(refs)]
        if not refs and act=='imagination':claims=[{'kind':'imagination','explicitly_marked':marked}]
        if not all(dims.values()) and not refs:claims=[{'kind':'unsupported','meaning_id':None,'match':'unsupported'}]
        return {'verdict':verdict,'segments':[{'text':text,'act':act,'claims':claims}]}
    if not isinstance(raw,dict) or not isinstance(raw.get('segments'),list) or not raw['segments']:
        raise ValueError('alignment_segments')
    meanings={m['id']:m for m in catalog};parts=[]
    for part in raw['segments']:
        if not isinstance(part,dict) or not isinstance(part.get('text'),str) or not isinstance(part.get('claims'),list):
            raise ValueError('alignment_segment_shape')
        claims=[]
        for claim in part['claims']:
            if not isinstance(claim,dict):raise ValueError('alignment_claim_shape')
            dims=claim.get('preserves')
            if not isinstance(dims,dict) or set(dims)!=set(DIMENSIONS) or any(type(v) is not bool for v in dims.values()):
                raise ValueError('alignment_dimensions')
            ref=claim.get('meaning_id')
            if ref is not None and not isinstance(ref,str):raise ValueError('alignment_reference')
            meaning=meanings.get(ref);marked=claim.get('explicitly_marked') is True
            imagination=part.get('act')=='imagination' and marked
            claims.append({'meaning_id':ref,'kind':'imagination' if imagination else CANONICAL_CLAIM.get((meaning or {}).get('kind'),'unsupported'),
                'match':'entailed' if meaning and all(dims.values()) else 'unsupported',
                'explicitly_marked':marked,'preservation':dims})
        parts.append({'text':part['text'],'act':part.get('act'),'claims':claims})
    return {'verdict':verdict,'segments':parts}
