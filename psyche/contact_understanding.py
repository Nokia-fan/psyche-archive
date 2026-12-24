"""Source-scoped objects and changes of understanding, shared by the kernel.

Language identifies the local referents of an excerpt. It does not choose a
topic, recipient or action. A name match remains a retrieval hint, never an
identity assertion or a reason to tell someone a paragraph from a document.
"""
import json
import time
from psyche.concept_reference import context_of,applicable
from psyche.kernel_native_foundation import active_relation

PROMPT='''解释一段实际读到的材料指向什么对象，与给定关注对象是什么关系。只输出JSON，不选择行动或写回复：
{"object":{"name":"材料对象名","kind":"具体对象类别","unit":0},
"relation":"same_object|different_object|unclear",
"analogy":null,
"focus_relation":null,
"basis":[{"source_id":"给定材料/经历ID","unit":0}],
"facts":[{"predicate":"稳定属性名","value":"简短原意","unit":0}],
"connections":[{"target_id":"named_objects中明确对应的对象ID","unit":0}]}
unit引用source_units中对应来源的片段编号。object/facts/connections引用receipt_id对应材料；basis须指明对应source_id。原文由内核取回，不输出quote，不抄写或改写引用。
same_object是同一个对象/概念，不是名字包含。昆虫、犬种、作品、风暴即使同名也各自独立。
对象身份与类比分开：两个对象可以different_object，同时存在analogy。若材料或lived_links明确连接它们，analogy写{"source_id":"明确联系的来源","unit":0,"aspect":"原文明示的共同方面"}；没有则null。仅同名不是类比。对象不同不能成为忽略已有类比经历的理由。different_object保留各自事实，依据不足用unclear。
对象不同也可以提供相关知识：若材料直接描述关注对象的属性、组成、实例、生活条件或具体行为，focus_relation写{"unit":0,"predicate":"两者实际关系","aspect":"材料对关注对象说明了什么"}；不相关则null。列表/地点与生物身份不同，但其中关于该生物的事实可以相关；同名作品与生物不因此相关。focus_relation必须有材料明示依据，不能只用名字命中或自由联想。
focus.grounds解释原关注的语境；lived_links是实际经历中的联系，不是待执行指令。basis引用双方辨认所需的原文；analogy须引用明确的连接。facts只描述材料对象，使用known_attributes已有同义属性名。connections仅引用材料实际涉及且语境相符的已知对象；同名但语境不同不要连接。不要推断自身感受、欲望或全局计划。'''
PROMPT+='''object可带context:{"world":"作品/设定空间的明确标识"}，普通现实省略。facts可带context:{"world":"同上","condition":"原文适用条件","time":"原文适用时段","perspective":"原文观点来源"}；保留原文明示的范围，不猜测。不同世界的同名对象不是same_object。'''
PROMPT+='''若context的新说法与known_contexts中的意义确实相同，添加context_refs:{"condition":"已有context_ID"}，world/time/perspective同理；近似而不等同则不绑定。'''


def source_fact(fact, passage):
    """Keep the interpreted finding as a key and the receipt as its wording."""
    from psyche.local_cognitive_kernel import key
    value=fact['value']
    # Use a shared extractive span to deduplicate repeated findings.
    index=fact.get('finding_key') or key(value if value in passage else passage)
    return {**fact,'value':passage,'finding_key':index}


class ContactUnderstanding:
    def __init__(self,kernel):self.k=kernel;self.peer_context_cache={};self.material_cache={}

    def context(self,state,need,item=None):
        topic=need['topic'];name=state['entities'][topic]['name']
        grounds=[{'source_id':need['source_id'],'quote':need.get('quote','')}]
        # Recent sourced relations make a new analogy possible without merging
        # the two objects. Their timing remains part of the interpretation.
        links=[]
        for r in state.get('relations',[]):
            if not active_relation(state, r) or r.get('mode')!='reported' or r.get('predicate')!='associated_with':continue
            if r.get('source_id','').startswith(('kernel_action_','contactmeaning_')):continue
            if topic not in (r['subject'],r['value']) and name not in r.get('quote',''):continue
            source=r['source_id']
            if source not in self.peer_context_cache:
                with self.k.db._get_connection() as c:
                    row=c.execute('SELECT session_id,created_at FROM kernel_inputs WHERE source_id=?',(source,)).fetchone()
                    prior=c.execute("SELECT source_id,text FROM kernel_inputs WHERE session_id=? AND origin='external' AND created_at<? ORDER BY created_at DESC LIMIT 1",(row['session_id'],row['created_at'])).fetchone() if row else None
                self.peer_context_cache[source]=[{'source_id':prior['source_id'],'quote':prior['text']}] if prior else []
            links.append({'source_id':r['source_id'],'quote':r['quote'],
                'objects':[state['entities'].get(t,{}).get('name',t) for t in (r['subject'],r['value'])],
                'preceding_context':self.peer_context_cache[source]})
        if item:
            receipt=item['receipt_id']
            if receipt not in self.material_cache:
                with self.k.db._get_connection() as c:row=c.execute('SELECT text FROM kernel_inputs WHERE source_id=?',(receipt,)).fetchone()
                self.material_cache[receipt]=row[0] if row else item.get('source_text',item['quote'])
            material=self.material_cache[receipt]
            cues={e['name'] for e in state['entities'].values() if e.get('identity_basis')!='source_scoped_reference'
                  and e.get('name') and e['name']!=name and e['name'] in material}
            # Name overlap retrieves possible experiences; the interpreter
            # must still distinguish identity from analogy. Relevant earlier
            # encounters must survive subsequent generic mentions of a topic.
            def relevance(link):
                text=link['quote']+' '.join(e['quote'] for e in link.get('preceding_context',[]))
                return sum(len(cue) for cue in cues if cue in text)
            links=[r for _,r in sorted(enumerate(links),key=lambda pair:(relevance(pair[1]),pair[0]))[-3:]]
        result={'id':topic,'name':name,'grounds':grounds,'lived_links':links[-3:],'reference_contract':2}
        if state['entities'].get(topic,{}).get('context'):result['context']=state['entities'][topic]['context']
        return result

    def request(self,session,state,need,item):
        from psyche.local_cognitive_kernel import key
        focus=self.context(state,need,item)
        slot=key([need['topic'],item['receipt_id']]);version=key(focus)
        existing=state.setdefault('contact_understandings',{}).get(slot)
        repaired=False
        if existing:
            prior_sources={r['request_id'] for r in state.get('contact_understanding_history',[]) if r['slot']==slot and r['request_id']!=existing['request_id']}
            for edge in state.get('relations',[]):
                if edge.get('source_id') in prior_sources and edge.get('status')=='active':
                    edge.update(status='superseded',superseded_by=existing['request_id'],revision_reason='reference_context_changed')
                    repaired=True
        if existing and existing['context_version']==version:return existing,repaired
        resource=state['entities'].get(item.get('resource'),{})
        with self.k.db._get_connection() as c:
            row=c.execute('SELECT text FROM kernel_inputs WHERE source_id=?',(item['receipt_id'],)).fetchone()
        material=row[0] if row else item.get('source_text',item['quote'])
        request_id='contactmeaning_'+key([slot,version])
        payload={'receipt_id':item['receipt_id'],'source':{'source_id':item['receipt_id'],
            'title':resource.get('name',''),'text':material[:900]},'focus':focus,
            'known_attributes':list(dict.fromkeys(a.get('predicate') for a in state.get('assertions',[]) if a.get('subject')==need['topic']))[-8:]}
        payload['named_objects']=[{k:e[k] for k in ('id','name','referent_kind','definition_quote','source_id') if k in e}
            for e in state['entities'].values() if e.get('kind')=='concept' and e['id']!=need['topic']
            and e.get('name') and e['name'] in material][-6:]
        payload['known_contexts']=[{k:c[k] for k in ('id','dimension','meaning','world')}
            for c in list(self.k.concepts.context_catalog(state).values())[-12:]]
        record={'slot':slot,'context_version':version,'request_id':request_id,'receipt_id':item['receipt_id'],
            'topic':need['topic'],'need_id':need['id'],'payload':payload,'status':'pending','created_at':time.time()}
        if existing:
            state.setdefault('contact_understanding_history',[]).append(existing)
            for edge in state.get('relations',[]):
                if edge.get('source_id')==existing['request_id'] and edge.get('status')=='active':
                    edge.update(status='superseded',superseded_by=request_id,revision_reason='reference_context_changed')
        state['contact_understandings'][slot]=record
        self.k.ingest(session,request_id,json.dumps(payload,ensure_ascii=False),origin='contact_reference')
        return record,True

    def record(self,state,need,item,context_version=None):
        from psyche.local_cognitive_kernel import key
        r=state.get('contact_understandings',{}).get(key([need['topic'],item['receipt_id']]))
        if not r or r.get('status')!='interpreted' or r['context_version']!=(context_version or key(self.context(state,need,item))):return None
        # Older recordings can carry generated wording. Project them through
        # the same receipt boundary without modifying the original audit.
        passage=r['payload']['source']['text']
        return {**r,'facts':[source_fact(f,passage) for f in r['facts']],
            'object_facts':[source_fact(f,passage) for f in r.get('object_facts',r['facts'])]}

    def knowledge(self,state,need):
        from psyche.local_cognitive_kernel import key
        if not state.get('contact_understandings'):return {}
        result={};seen=set()
        for fingerprint,item in need.get('knowledge',{}).items():
            record=self.record(state,need,item)
            if record and record['relation'] in ('same_object','analogy','related') and any(f['quote'] in item['quote'] or item['quote'] in f['quote'] for f in record['facts']):
                units={(need['topic'] if record['relation']=='same_object' else record['referent'],f['predicate'],f['finding_key'],key(f.get('context',{}))) for f in record['facts']}
                if units.issubset(seen):continue
                seen.update(units)
                result[fingerprint]={**item,'understanding':record}
        return result

    def recalled_facts(self,state,subject,predicate=None,*,context=None):
        """Recall current, sourced interpretations; analogy never implies identity.

        A closed inquiry still owns knowledge. A changed reference context makes
        its old interpretation unavailable until it has been reconsidered.
        """
        result={}
        for inquiry in state.get('needs',[]):
            if inquiry.get('mode')!='inquiry':continue
            for item in inquiry.get('knowledge',{}).values():
                record=self.record(state,inquiry,item)
                if not record:continue
                if subject==record.get('referent'):
                    facts=record.get('object_facts',record['facts'])
                elif subject==inquiry.get('topic') and record['relation'] in ('same_object','related'):
                    facts=record['facts']
                else:continue
                for fact in facts:
                    if predicate is not None and fact['predicate']!=predicate:continue
                    fact_context=context_of(fact,state['entities'].get(record['referent']))
                    if context is not None and not applicable(fact_context,context):continue
                    result[(record['receipt_id'],fact['id'])]={
                        'source_id':record['receipt_id'],'claim_id':fact['id'],
                        'subject':subject,'predicate':fact['predicate'],'text':fact['value'],
                        'quote':fact['value'],'epistemic_status':fact['epistemic_status'],
                        'reference_relation':record['relation'],'source_subject':record['referent'],
                        'interpretation_id':record['request_id'],
                        'source_title':record['payload']['source'].get('title',''),
                        'basis':record['basis'],'context':fact_context}
        return list(result.values())

    def interpret(self,session,source_id,fragment):
        payload=json.loads(fragment)
        sources={payload['receipt_id']:payload['source']['text']}
        sources.update({e['source_id']:e['quote'] for e in payload['focus']['grounds']+payload['focus']['lived_links']})
        sources.update({e['source_id']:e['quote'] for link in payload['focus']['lived_links'] for e in link.get('preceding_context',[])})
        payload['source_units']={sid:[{'unit':0,'text':text}] for sid,text in sources.items()}
        def validate(p):
            if not isinstance(p,dict) or not {'object','relation','basis','facts'}.issubset(p) or set(p)-{'object','relation','basis','facts','connections','analogy','focus_relation'}:raise ValueError('contact_reference_shape')
            if p['relation'] not in ('same_object','analogy','different_object','unclear'):raise ValueError('contact_reference_relation')
            o=p['object']
            def resolve(item,sid):
                if isinstance(item,dict) and 'unit' in item:
                    if type(item['unit']) is not int or item['unit']!=0 or sid not in sources:raise ValueError('contact_reference_unknown_unit')
                    item['quote']=sources[sid]
            resolve(o,payload['receipt_id'])
            if not isinstance(o,dict) or any(not isinstance(o.get(k),str) or not o[k] for k in ('name','kind','quote')):raise ValueError('contact_reference_object')
            if o['quote'] not in payload['source']['text']:raise ValueError('object_quote_not_in_source')
            if not isinstance(p['basis'],list) or not p['basis']:raise ValueError('contact_reference_missing_basis')
            for e in p['basis']:
                resolve(e,e.get('source_id') if isinstance(e,dict) else None)
                if not isinstance(e,dict) or not isinstance(e.get('quote'),str) or not e['quote'] or e['quote'] not in sources.get(e.get('source_id'),''):raise ValueError('contact_reference_unsourced_basis')
            if not isinstance(p['facts'],list):raise ValueError('contact_reference_facts')
            for item in [o]+p['facts']:
                context=item.get('context',{}) if isinstance(item,dict) else {}
                if (not isinstance(context,dict) or set(context)-{'world','condition','time','perspective'}
                        or any(not isinstance(v,str) or not v.strip() for v in context.values())):raise ValueError('invalid_reference_context')
                refs=item.get('context_refs',{});known={c['id']:c for c in payload.get('known_contexts',[])}
                if not isinstance(refs,dict) or any(d not in context or not isinstance(ref,str) or ref not in known
                        or known[ref]['dimension']!=d for d,ref in refs.items()):raise ValueError('unresolved_context_reference')
            for f in p['facts']:
                resolve(f,payload['receipt_id'])
                if not isinstance(f,dict) or any(not isinstance(f.get(k),str) or not f[k] for k in ('predicate','value','quote')) or f['quote'] not in payload['source']['text']:raise ValueError('contact_reference_unsourced_fact')
            if not isinstance(p.get('connections',[]),list):raise ValueError('contact_reference_connections')
            for link in p.get('connections',[]):
                resolve(link,payload['receipt_id'])
                if not isinstance(link,dict) or link.get('target_id') not in {e['id'] for e in payload.get('named_objects',[])} or not isinstance(link.get('quote'),str) or not link['quote'] or link['quote'] not in payload['source']['text']:raise ValueError('contact_reference_unsourced_connection')
            analogy=p.get('analogy')
            if analogy is not None:
                if not isinstance(analogy,dict):raise ValueError('contact_reference_analogy')
                resolve(analogy,analogy.get('source_id'))
                if not isinstance(analogy.get('aspect'),str) or not analogy['aspect'] or not analogy.get('quote') or analogy['quote'] not in sources.get(analogy.get('source_id'),''):raise ValueError('contact_reference_unsourced_analogy')
            related=p.get('focus_relation')
            if related is not None:
                resolve(related,payload['receipt_id'])
                if not isinstance(related,dict) or any(not isinstance(related.get(k),str) or not related[k] for k in ('predicate','aspect','quote')) or related['quote'] not in payload['source']['text']:raise ValueError('contact_reference_unsourced_focus_relation')
        return self.k.symbolizer._request(session,source_id,json.dumps(payload,ensure_ascii=False,separators=(',',':')),PROMPT,'symbolize','background',None,500,validate)

    def adopt(self,session,source_id,proposal,call_id):
        from psyche.local_cognitive_kernel import key
        state=self.k.state(session)
        record=next((r for r in state.get('contact_understandings',{}).values() if r['request_id']==source_id),None)
        if not record:return []
        if record['status']=='interpreted':return []
        self.k.concepts.prepare_contexts(state,{'entities':[proposal['object']],'assertions':proposal['facts']},
            record['payload']['source']['text'],record['receipt_id'],call_id,anchor_relative_time=False)
        obj=proposal['object'];eid='referent_'+key([record['receipt_id'],obj['name'],obj['kind']])
        state['entities'][eid]={'id':eid,'kind':'concept','name':obj['name'],'referent_kind':obj['kind'],
            'source_id':record['receipt_id'],'identity_basis':'source_scoped_reference','definition_quote':obj['quote']}
        if obj.get('context'):state['entities'][eid]['context']=dict(obj['context'])
        self.k.concepts.learn(state['entities'][eid],obj,record['payload']['source']['text'],record['receipt_id'],call_id)
        passage=record['payload']['source']['text']
        facts=[{**f,'id':'understood_'+key([eid,f['predicate'],f['finding_key']]+([context_of(f,obj)] if context_of(f,obj) else [])),'subject':eid,
            'source_id':record['receipt_id'],'epistemic_status':'observed_text_not_verified_truth',
            'context':context_of(f,obj)} for f in (source_fact({**raw,'finding_key':None},passage) for raw in proposal['facts'])]
        relation='analogy' if proposal['relation']!='same_object' and proposal.get('analogy') else proposal['relation']
        if relation=='same_object' and context_of(obj).get('world')!=context_of(state['entities'].get(record['topic'],{})).get('world'):
            relation='different_object'
        if relation in ('different_object','unclear') and proposal.get('focus_relation'):relation='related'
        object_facts=facts
        if relation=='related':
            link=proposal['focus_relation']
            related=source_fact({'predicate':link['predicate'],'value':link['aspect'],'quote':link['quote']},passage)
            facts=[{**related,'id':'understood_'+key([eid,record['topic'],link['predicate'],related['finding_key']]),
                'subject':eid,'source_id':record['receipt_id'],'epistemic_status':'observed_text_not_verified_truth'}]
        focus_relation=proposal.get('focus_relation')
        if focus_relation:focus_relation={**focus_relation,'aspect':passage}
        basis=proposal['basis']+[proposal['analogy']] if proposal.get('analogy') else proposal['basis']
        record.update(status='interpreted',identity_relation=proposal['relation'],relation=relation,analogy=proposal.get('analogy'),focus_relation=focus_relation,referent=eid,basis=basis,facts=facts,object_facts=object_facts,
            interpreted_at=time.time(),call_id=call_id)
        # Identity and analogy are separate edges. Neither is inferred from a
        # spelling match; both retain the original source and interpretation.
        if record['relation'] in ('same_object','analogy','related'):
            state['relations'].append({'subject':record['topic'],'predicate':{'same_object':'same_referent','analogy':'analogy','related':'described_by'}[record['relation']],
                'value':eid,'mode':'reported','status':'active','source_id':source_id,'quote':obj['quote'],
                'basis':basis,'actual_receipt':record['receipt_id']})
        for link in proposal.get('connections',[]):
            state['relations'].append({'subject':eid,'predicate':'associated_with','value':link['target_id'],'mode':'reported',
                'status':'active','source_id':source_id,'quote':link['quote'],'actual_receipt':record['receipt_id']})
        self.k.save(session,state,'contact_referent_understood',{'source_id':source_id,'request_id':source_id,'receipt_id':record['receipt_id'],
            'relation':record['relation'],'referent':eid,'focus':record['topic'],'basis':record['basis'],'facts':facts,
            'call_id':call_id,'owner':'kernel'})
        return []

    def delta(self,state,need,item,concern):
        """Select a change in our understanding, not a newly downloaded quote."""
        from psyche.local_cognitive_kernel import key
        r=self.record(state,need,item)
        if not r or r['relation'] not in ('same_object','analogy','related'):return None
        topic=state['entities'][need['topic']]['name'];obj=state['entities'][r['referent']]['name']
        facts=r['facts'];seen=set(concern.get('understood_units',[]))
        units=[{**f,'quote':f['value'],'unit':key([need['topic'] if r['relation']=='same_object' else r['referent'],f['predicate'],f['finding_key']]+([f['context']] if f.get('context') else []))} for f in facts]
        novel=[f for f in units if f['unit'] not in seen]
        if not novel:return None
        before=concern.get('last_material','')
        fact=novel[0]
        if r['relation']=='analogy':
            link='；'.join(b['quote'] for b in r['basis'] if b['source_id']!=r['receipt_id'])
            change='我把两个不同对象分开理解：'+topic+'与'+obj+'。经历中的联系是“'+link+'”；材料给这个联系补充了“'+fact['value']+'”。'
        elif r['relation']=='related':change='我把'+obj+'与'+topic+'区分开；材料对当前关注补充的是“'+fact['value']+'”。'
        else:change='在此前交流“'+before+'”的基础上，我现在补上了一条有来源的理解：“'+fact['value']+'”。'
        return {'unit':fact['unit'],'before':before,'after':fact,'relation':r['relation'],
            'topic_name':topic,'object_name':obj,
            'prior_sources':concern.get('last_sources',concern.get('appraisal',{}).get('source_ids',[])),
            'basis':r['basis'],'text':change+'这仍是材料所述，未独立核实。','receipt_id':r['receipt_id']}

    def prepare_expression(self,session,state,need,concern,inquiry,item):
        record,created=self.request(session,state,inquiry,item)
        current=self.record(state,inquiry,item)
        delta=self.delta(state,inquiry,item,concern) if current else None
        phase='await_understanding' if not current else 'different_referent_retained' if current['relation'] not in ('same_object','analogy','related') else 'retained_without_repetition' if not delta else 'consider'
        changed=created or need.get('understanding_delta')!=delta or need.get('phase') in ('await_understanding','different_referent_retained') and bool(delta)
        if not delta:
            if need.get('phase')!=phase:changed=True
            need.update(status='waiting' if phase!='retained_without_repetition' else 'satisfied',phase=phase)
        elif changed:
            need.update(status='open',phase='consider',understanding_delta=delta,
                share_evidence=[{'source_id':item['receipt_id'],'text':delta['text'],'quote':delta['after']['quote'],
                    'epistemic_status':'kernel_understanding_change'}])
            for field in ('draft','draft_signature','expression_frame','reviewed_expression','expression_mismatch'):need.pop(field,None)
        return changed,created
